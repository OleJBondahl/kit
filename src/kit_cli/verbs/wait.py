"""`kit wait LOG PATTERN [--minutes M]`: wait until PATTERN (a regex) appears in LOG.

Exit 0 and the matching line when found, 1 when the minutes pass first (default 30), 2 when LOG does not exist.
It polls every 5 s, so it replaces the raw `until grep ...; do sleep` loops.
"""

from __future__ import annotations

import re
import sys
import time
from typing import TYPE_CHECKING

from kit_cli.cli import Verb, refuse_dash
from kit_cli.errors import USAGE, KitError

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

    from kit_cli.config import Context

POLL_SECONDS = 5
DEFAULT_MINUTES = 30.0


def first_match(log: Path, pattern: re.Pattern[str]) -> str | None:
    """The first line of LOG that PATTERN matches, or None."""
    return next((line for line in log.read_text(errors="replace").splitlines() if pattern.search(line)), None)


def wait(log: Path, pattern: re.Pattern[str], minutes: float, poll: float = POLL_SECONDS) -> tuple[int, str]:
    """`(exit code, text)`: 0 with the matching line, 1 timed out, 2 no such log."""
    if not log.is_file():
        return 2, f"wait: no such log: {log}"
    deadline = time.monotonic() + minutes * 60
    while True:
        found = first_match(log, pattern)
        if found is not None:
            return 0, found
        if time.monotonic() >= deadline:
            return 1, f"wait: timed out after {minutes:g} min waiting for {pattern.pattern!r} in {log}"
        time.sleep(poll)


def _setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("log", help="the log file to watch, relative to the working directory")
    parser.add_argument("pattern", help="a regular expression; the first line it matches ends the wait")
    parser.add_argument("--minutes", type=float, default=DEFAULT_MINUTES, help=f"give up after this many minutes (default {DEFAULT_MINUTES:g})")


def _run(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(namespace.log)
    try:
        pattern = re.compile(namespace.pattern)
    except re.error as error:
        raise KitError(f"wait: bad PATTERN: {error}", USAGE) from error
    code, text = wait(ctx.cwd / namespace.log, pattern, namespace.minutes)
    if code != 0:
        raise KitError(text, code)
    sys.stdout.write(text + "\n")
    return 0


VERBS = {"": Verb("wait until a regex appears in a log: kit wait LOG PATTERN [--minutes M]", _setup, _run)}
