"""`kit web get|render|part`: three ways to fetch from the web. The caller chooses where the result goes."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

from kit_cli.cli import Verb, refuse_dash
from kit_cli.config import machine_path
from kit_cli.errors import REFUSED, USAGE, KitError
from kit_cli.weblib import clicks, fetch, parts
from kit_cli.weblib.lock import profile_lock

if TYPE_CHECKING:
    from kit_cli.config import Context

PLAYWRIGHT = "playwright==1.66.0"
SCRIPT = Path(__file__).parent.parent / "weblib" / "browser.py"


def _get_setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("url")
    parser.add_argument("file", help="where to save it; a .pdf name refuses anything that is not a PDF")
    parser.add_argument("--force", action="store_true", help="replace a file that is already there")


def _get(args: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(args.url, args.file)
    dest = ctx.cwd / args.file
    fetch.check_free(dest, force=args.force)
    reply = fetch.send(args.url, retry=True)
    fetch.judge(args.url, reply, dest)
    fetch.save(dest, reply.body, args.url, reply.final_url, "get")
    sys.stdout.write(f"{dest}  {len(reply.body)} bytes  {reply.content_type}\n")
    return 0


class _Step(argparse.Action):
    """Collect click, click-once, load-more and press in the order they are written."""

    def __call__(self, parser, namespace, values, option_string=None):  # noqa: ANN001, ANN204, ARG002
        namespace.steps = [*namespace.steps, f"{self.const}={values}"]


def _render_setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "paths",
        nargs="+",
        metavar="URL FILE",
        help="URL and FILE (.txt the visible text, .html the page, .pdf the file at the address); with --urls just OUTDIR",
    )
    parser.set_defaults(steps=[])
    for flag, kind, text in [
        ("--click", "click", "click this text again while the page grows, e.g. 'Load more' (TEXT::exact::last: see docs)"),
        ("--click-once", "click-once", "click this text once (a tab or a group label)"),
        ("--load-more", "load-more", "click this text until it is gone (see --max-clicks, --step-seconds)"),
        ("--press", "press", "press a key, e.g. Escape to close an overlay"),
    ]:
        parser.add_argument(flag, action=_Step, const=kind, metavar="TEXT", default=argparse.SUPPRESS, help=f"{text}; steps run in the order written")
    parser.add_argument("--max-clicks", type=int, default=clicks.MAX_CLICKS, help="most clicks of one --load-more (default 100)")
    parser.add_argument("--step-seconds", type=float, default=clicks.LOAD_MORE_SECONDS, help="longest one --load-more runs (default 120)")
    parser.add_argument(
        "--capture-json", metavar="PART", help="save the page's own JSON responses whose URL contains PART, one file each, beside FILE"
    )
    parser.add_argument("--urls", metavar="LIST", help="a file of URLs, one per line (# comments); run one at a time into OUTDIR")
    parser.add_argument("--delay", type=float, default=8.0, help="seconds between URLs of --urls (default 8)")
    parser.add_argument("--wait", type=float, default=8.0, help="seconds before reading, also time to answer a check in the window (default 8)")
    parser.add_argument("--headless", action="store_true", help="open no window (some sites refuse this; a check cannot be answered)")
    parser.add_argument("--force", action="store_true", help="replace a file that is already there")


def run_browser(argv: list[str], env: dict[str, str] | None = None) -> tuple[int, str, str]:
    done = subprocess.run(argv, text=True, capture_output=True, check=False, env={**os.environ, **env} if env else None)
    return done.returncode, done.stdout, done.stderr


def _render_one(args: argparse.Namespace, url: str, dest: Path, profile: Path) -> None:
    env = {"KIT_RENDER_MAX_CLICKS": str(args.max_clicks), "KIT_RENDER_STEP_SECONDS": str(args.step_seconds)}
    if args.headless:
        env["KIT_RENDER_HEADLESS"] = "1"
    if args.capture_json:
        folder = dest.with_name(f"{dest.stem}-json")
        clicks.clear_capture(folder)
        env |= {"KIT_RENDER_CAPTURE": args.capture_json, "KIT_RENDER_CAPTURE_DIR": str(folder)}
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / f"page{dest.suffix}"
        argv = ["uvx", "--from", PLAYWRIGHT, "python", str(SCRIPT), url, str(out), str(profile), str(args.wait), *args.steps]
        code, stdout, stderr = run_browser(argv, env)
        if code != 0:
            hint = f"; install the browser once: uvx --from {PLAYWRIGHT} playwright install chromium" if "playwright install" in stderr else ""
            last = stderr.strip().splitlines()[-1:] or ["the browser failed"]
            raise KitError(f"{url}: {last[0]}{hint}", REFUSED if hint else fetch.UNREACHABLE)
        status, final_url, title = [*stdout.strip().splitlines()[-1].split("\t"), "", ""][:3]
        body = out.read_bytes()
    head = f"<title>{title}</title>".encode()
    fetch.judge(url, fetch.Reply(int(status or 200), final_url, "text/html", body if dest.suffix.lower() == ".pdf" else head + body), dest)
    fetch.save(dest, body, url, final_url, "render")
    sys.stdout.write(f"{dest}  {len(body)} bytes  {title}\n")


def _jobs(args: argparse.Namespace, ctx: Context) -> list[tuple[str, Path]]:
    if not args.urls:
        if len(args.paths) != 2:  # noqa: PLR2004
            raise KitError("render takes URL FILE (or --urls LIST OUTDIR)", USAGE)
        url, file = args.paths
        refuse_dash(url, file)
        return [(url, ctx.cwd / file)]
    if len(args.paths) != 1:
        raise KitError("with --urls, render takes only OUTDIR", USAGE)
    refuse_dash(args.paths[0])
    lines = (ctx.cwd / args.urls).read_text(encoding="utf-8").splitlines()
    urls = [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]
    if not urls:
        raise KitError(f"{args.urls} has no URLs", USAGE)
    return [(url, ctx.cwd / args.paths[0] / f"{number:03d}-{clicks.capture_name(number, url)[4:-5]}.txt") for number, url in enumerate(urls, 1)]


def _render(args: argparse.Namespace, ctx: Context) -> int:
    jobs = _jobs(args, ctx)
    for url, dest in jobs:
        fetch.check_url(url)
        fetch.check_free(dest, force=args.force)
    profile = machine_path(ctx.env).parent / "browser-profile"
    with profile_lock(profile.with_name("browser-profile.lock")):
        for number, (url, dest) in enumerate(jobs):
            if number:
                time.sleep(args.delay)
            _render_one(args, url, dest, profile)
    return 0


def _part_setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("number", help="a maker's or distributor's part number")


def _part(args: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(args.number)
    found = parts.search(args.number, ctx.machine().get("web", {}))
    sys.stdout.write(json.dumps(found, indent=2) + "\n")
    return 0


VERBS = {
    "get": Verb("download a page or file, refusing block pages; notes the source beside it", _get_setup, _get),
    "render": Verb("read a JavaScript page in a visible browser window", _render_setup, _render),
    "part": Verb("part data and datasheet links from the distributor APIs, as JSON", _part_setup, _part),
}
