"""`kit dash [--port N] [--every SECONDS] [--once]`: a read-only dashboard of the repo on a localhost page.

Panels are commands. The built-ins (worktrees, recent origin/main, the state-file log) need no config; `[dash] panels` in
`.kit.toml` adds shell commands run in the repo toplevel. A panel reruns when its last result is older than its interval;
panels run one after another, each under a timeout. A failing or timed-out panel shows its exit code and stderr tail.
"""

from __future__ import annotations

import html
import json
import os
import signal
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from kit_cli import gitrun
from kit_cli.cli import Verb
from kit_cli.config import DEFAULT_STATE_DIR, PROJECT_FILE, load_project
from kit_cli.errors import USAGE, KitError
from kit_cli.verbs import dash_md, dash_service
from kit_cli.verbs.state import HEADING, STATE_FILE

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from kit_cli.config import Context

DEFAULT_PORT = 8765
DEFAULT_EVERY = 180
PORT_TRIES = 50
PANEL_TIMEOUT = 60
LOG_LINES = 25
TIMED_OUT = 124
TAIL_LINES = 15
SECONDS_LIMIT = 90  # below this an age is shown in seconds
MINUTES_LIMIT = 5400  # below this, in minutes; else hours
STYLE = (
    "body{font:14px sans-serif;background:#111;color:#ddd;margin:1em}"
    "h1{font-size:1.1em}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(40em,1fr));gap:1em}"
    ".panel{background:#1b1b1b;border:1px solid #333;padding:.5em 1em;overflow:auto}"
    "h2{font-size:1em;margin:.2em 0}.meta{color:#888;font-size:.85em}.bad{color:#f66}"
    "table{border-collapse:collapse}td,th{border:1px solid #333;padding:2px 8px;text-align:left}"
    "pre{white-space:pre-wrap;margin:.3em 0}"
)


class Result(NamedTuple):
    code: int
    out: str
    err: str
    took: float
    at: float


class Panel(NamedTuple):
    title: str
    every: float | None
    fn: Callable[[], tuple[int, str, str]]
    format: str = "text"


def shell(command: str, cwd: Path, timeout: float) -> tuple[int, str, str]:
    """COMMAND run by the shell in CWD; a timeout kills its process group and gives code 124."""
    proc = subprocess.Popen(  # noqa: S602 -- a project panel is a shell command by design
        command, shell=True, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        out, err = proc.communicate()
        return TIMED_OUT, out, f"{err}\ntimed out after {timeout:g} s"
    return proc.returncode, out, err


def _git_text(root: Path, *args: str) -> tuple[int, str, str]:
    done = gitrun.run(["git", *args], root)
    return done.returncode, done.stdout, done.stderr


def _worktree_row(path: str, branch: str) -> dict[str, str]:
    where = Path(path)
    last = gitrun.run(["git", "log", "-1", "--format=%cr%x09%s"], where).stdout.strip().partition("\t")
    ahead = gitrun.run(["git", "rev-list", "--count", "origin/main..HEAD"], where)
    return {
        "path": path,
        "branch": branch,
        "last commit": last[0],
        "subject": last[2],
        "ahead of origin/main": ahead.stdout.strip() if ahead.returncode == 0 else "?",
    }


def worktrees(root: Path) -> tuple[int, str, str]:
    code, out, err = _git_text(root, "worktree", "list", "--porcelain")
    if code != 0:
        return code, out, err
    rows = []
    for block in out.strip().split("\n\n"):
        fields = dict(line.partition(" ")[::2] for line in block.splitlines())
        branch = fields.get("branch", "(detached)").removeprefix("refs/heads/")
        rows.append(_worktree_row(fields["worktree"], branch))
    return 0, json.dumps(rows), ""


def state_log(path: Path) -> tuple[int, str, str]:
    """The first LOG_LINES lines under HEADING in the state file at PATH."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if HEADING not in lines:
        return 0, f"{path.name} has no {HEADING!r} heading", ""
    body = []
    for line in lines[lines.index(HEADING) + 1 :]:
        if line.startswith("## "):
            break
        body.append(line)
    text = "\n".join(body[:LOG_LINES])
    return 0, text if text.strip() else f"{path.name}: the {HEADING!r} section is empty", ""


def builtin_panels(root: Path, state_dir: Path | None) -> list[Panel]:
    panels = [
        Panel("worktrees", None, lambda: worktrees(root)),
        Panel("origin/main", None, lambda: _git_text(root, "log", "origin/main", "-20", "--format=%h %cr  %s")),
    ]
    state = None if state_dir is None else state_dir / STATE_FILE
    if state is not None and state.is_file():
        panels.append(Panel("state log", None, lambda: state_log(state)))
    return panels


def project_panels(root: Path, rows: list[dict[str, object]], timeout: float) -> list[Panel]:
    return [Panel(str(row["title"]), row.get("every"), _runner(str(row["run"]), root, timeout), str(row.get("format", "text"))) for row in rows]  # ty: ignore[invalid-argument-type] -- every is validated as a number or absent


def _runner(command: str, root: Path, timeout: float) -> Callable[[], tuple[int, str, str]]:
    return lambda: shell(command, root, timeout)


def table(rows: list[dict[str, object]]) -> str:
    columns = list(dict.fromkeys(key for row in rows for key in row))
    head = "".join(f"<th>{html.escape(str(c))}</th>" for c in columns)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(_cell(row.get(c)))}</td>" for c in columns) + "</tr>" for row in rows)
    return f"<table><tr>{head}</tr>{body}</table>"


def _cell(value: object) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value)


def body_html(out: str, fmt: str = "text") -> str:
    """OUT as HTML from Markdown when FMT is "md"; else as a table when it parses as a non-empty JSON list of objects, else as preformatted text."""
    if fmt == "md":
        return dash_md.render(out)
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    if isinstance(data, list) and data and all(isinstance(row, dict) for row in data):
        return table(data)
    return f"<pre>{html.escape(out.rstrip())}</pre>"


def age(seconds: float) -> str:
    if seconds < SECONDS_LIMIT:
        return f"{seconds:.0f} s"
    return f"{seconds / 60:.0f} min" if seconds < MINUTES_LIMIT else f"{seconds / 3600:.1f} h"


def panel_html(panel: Panel, result: Result, now: float) -> str:
    meta = f"updated {age(now - result.at)} ago, ran {result.took:.1f} s"
    if result.code == 0:
        content = body_html(result.out, panel.format)
    else:
        tail = "\n".join(result.err.rstrip().splitlines()[-TAIL_LINES:])
        content = f'<p class="bad">exit code {result.code}</p><pre>{html.escape(tail)}</pre>'
    return f'<div class="panel"><h2>{html.escape(panel.title)}</h2><div class="meta">{meta}</div>{content}</div>'


class Dash:
    """The panels and the one cache of their last results."""

    def __init__(self, make_panels: Callable[[], list[Panel]], every: float, clock: Callable[[], float] = time.time, name: str = "repo") -> None:
        self.name = html.escape(name)
        self.make_panels = make_panels
        self.every = every
        self.clock = clock
        self.cache: dict[str, Result] = {}

    def result(self, panel: Panel) -> Result:
        last = self.cache.get(panel.title)
        if last is not None and self.clock() - last.at < (panel.every or self.every):
            return last
        start = self.clock()
        try:
            code, out, err = panel.fn()
        except (OSError, ValueError) as error:
            code, out, err = 1, "", str(error)
        self.cache[panel.title] = last = Result(code, out, err, self.clock() - start, start)
        return last

    def page(self) -> str:
        parts = [panel_html(panel, self.result(panel), self.clock()) for panel in self.make_panels()]
        return (
            f'<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="{self.every:g}">'
            f"<title>{self.name} - kit dash</title><style>{STYLE}</style></head><body><h1>{self.name} - kit dash</h1>"
            f'<div class="grid">{"".join(parts)}</div></body></html>\n'
        )


def allowed_hosts(port: int) -> set[str]:
    """The Host header values of a browser on this machine, which stops a page on another name from reading the dashboard."""
    names = ("localhost", "127.0.0.1")
    return {*names, *(f"{name}:{port}" for name in names)}


def make_server(dash: Dash, port: int | None = None) -> HTTPServer:
    """A single-threaded server on 127.0.0.1, so panels run one at a time.

    PORT given: exactly that port, refused (exit 1) when taken. Else the first free port from DEFAULT_PORT, up to PORT_TRIES ports.
    """

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.headers.get("Host") not in allowed_hosts(self.connection.getsockname()[1]):
                self.send_error(403, "Host not allowed")
                return
            if self.path != "/":
                self.send_error(404)
                return
            data = dash.page().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the http.server signature
            pass

    candidates = [port] if port is not None else range(DEFAULT_PORT, DEFAULT_PORT + PORT_TRIES)
    for candidate in candidates:
        try:
            return HTTPServer(("127.0.0.1", candidate), Handler)
        except OSError as error:
            last = error
    where = f"port {port} is taken" if port is not None else f"no free port from {DEFAULT_PORT} to {DEFAULT_PORT + PORT_TRIES - 1}"
    raise KitError(f"{where}: {last}") from last


def _setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--port", type=int, default=None, help=f"exactly this port (default: [dash] port, else the first free from {DEFAULT_PORT})")
    parser.add_argument("--every", type=int, default=DEFAULT_EVERY, help=f"seconds between reruns and page refreshes (default {DEFAULT_EVERY})")
    parser.add_argument(
        "--install", action="store_true", help="install and start a systemd user unit that runs this dashboard (use --dry-run to only print)"
    )
    parser.add_argument("--uninstall", action="store_true", help="stop and remove that unit")
    parser.add_argument("--dry-run", action="store_true", help="with --install or --uninstall: print what would be done and run nothing")
    parser.add_argument("--once", action="store_true", help="print the page to stdout and exit")


def _say(text: str) -> None:
    sys.stdout.write(text + "\n")


def _service(namespace: argparse.Namespace, root: Path) -> int:
    if namespace.install and namespace.uninstall:
        raise KitError("--install and --uninstall are exclusive", USAGE)
    act = dash_service.install if namespace.install else dash_service.uninstall
    return act(root, dry=namespace.dry_run, say=_say)


def _run(namespace: argparse.Namespace, ctx: Context) -> int:
    if namespace.dry_run and not (namespace.install or namespace.uninstall):
        raise KitError("--dry-run goes with --install or --uninstall", USAGE)
    if namespace.port is not None and not 1 <= namespace.port <= 65535:  # noqa: PLR2004 -- the port range
        raise KitError(f"--port {namespace.port} is not a port (1-65535)", USAGE)
    if namespace.every < 1:
        raise KitError(f"--every {namespace.every} must be at least 1 second", USAGE)
    root = ctx.toplevel()
    if namespace.install or namespace.uninstall:
        return _service(namespace, root)
    project = load_project(root) if (root / PROJECT_FILE).is_file() else None
    rows = [] if project is None else project.get("dash.panels", [])
    state_dir = None if project is None else root / str(project.get("state_dir", DEFAULT_STATE_DIR))
    dash = Dash(lambda: [*builtin_panels(root, state_dir), *project_panels(root, rows, PANEL_TIMEOUT)], namespace.every, name=root.name)
    if namespace.once:
        sys.stdout.write(dash.page())
        return 0
    configured = None if project is None else project.get("dash.port")
    server = make_server(dash, namespace.port if namespace.port is not None else configured)
    sys.stdout.write(f"kit dash: {root.name} at http://localhost:{server.server_port}/\n")
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()
    return 0


VERBS = {
    "": Verb("a localhost dashboard of the repo: kit dash [--port N] [--every SECONDS] [--once] | --install | --uninstall [--dry-run]", _setup, _run)
}
