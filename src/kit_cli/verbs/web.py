"""`kit web get|render|part`: three ways to fetch from the web. The caller chooses where the result goes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from kit_cli.cli import Verb, refuse_dash
from kit_cli.config import machine_path
from kit_cli.errors import REFUSED, KitError
from kit_cli.weblib import fetch, parts

if TYPE_CHECKING:
    import argparse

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


def _render_setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("url")
    parser.add_argument("file", help=".txt (the visible text), .html (the page) or .pdf (the file at the address)")
    parser.add_argument("--click", action="append", default=[], help="click this text until it is gone, e.g. 'Load more'")
    parser.add_argument("--wait", type=float, default=8.0, help="seconds before reading, also time to answer a check in the window (default 8)")
    parser.add_argument("--headless", action="store_true", help="open no window (some sites refuse this; a check cannot be answered)")
    parser.add_argument("--force", action="store_true", help="replace a file that is already there")


def run_browser(argv: list[str], env: dict[str, str] | None = None) -> tuple[int, str, str]:
    done = subprocess.run(argv, text=True, capture_output=True, check=False, env={**os.environ, **env} if env else None)
    return done.returncode, done.stdout, done.stderr


def _render(args: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(args.url, args.file)
    fetch.check_url(args.url)
    dest = ctx.cwd / args.file
    fetch.check_free(dest, force=args.force)
    profile = machine_path(ctx.env).parent / "browser-profile"
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / f"page{dest.suffix}"
        argv = ["uvx", "--from", PLAYWRIGHT, "python", str(SCRIPT), args.url, str(out), str(profile), str(args.wait), *args.click]
        code, stdout, stderr = run_browser(argv, {"KIT_RENDER_HEADLESS": "1"} if args.headless else None)
        if code != 0:
            hint = f"; install the browser once: uvx --from {PLAYWRIGHT} playwright install chromium" if "playwright install" in stderr else ""
            last = stderr.strip().splitlines()[-1:] or ["the browser failed"]
            raise KitError(f"{args.url}: {last[0]}{hint}", REFUSED if hint else fetch.UNREACHABLE)
        status, final_url, title = [*stdout.strip().splitlines()[-1].split("\t"), "", ""][:3]
        body = out.read_bytes()
    head = f"<title>{title}</title>".encode()
    fetch.judge(args.url, fetch.Reply(int(status or 200), final_url, "text/html", body if dest.suffix.lower() == ".pdf" else head + body), dest)
    fetch.save(dest, body, args.url, final_url, "render")
    sys.stdout.write(f"{dest}  {len(body)} bytes  {title}\n")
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
