"""`kit state log LINE`: prepend one timestamped line to the orchestrator's state-file log.

Writes `- YYYY-MM-DD HH:MM LINE` directly under the heading `## LOG (newest first)` of
`ORCHESTRATOR-STATE.md` in the project's state directory. LINE is one argument, or stdin when the
argument is `-` or absent. Every other byte of the file is kept. The write is atomic (temp file in
the same folder, `os.replace`). Refuses, exit 1, from a linked worktree, a blank LINE, a LINE over
400 characters, a LINE with a newline, a missing state file, or a heading missing or present twice.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from kit_cli import gitrun
from kit_cli.cli import Verb
from kit_cli.errors import KitError

if TYPE_CHECKING:
    import argparse

    from kit_cli.config import Context

STATE_FILE = "ORCHESTRATOR-STATE.md"
HEADING = "## LOG (newest first)"
MAX_LINE = 400


def _check_primary_checkout(root: Path) -> None:
    """Refuse in a linked worktree, where `--git-dir` differs from `--git-common-dir`."""
    git_dir = gitrun.git("rev-parse", "--path-format=absolute", "--git-dir", cwd=root).strip()
    common_dir = gitrun.git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=root).strip()
    if git_dir != common_dir:
        raise KitError("run from the primary checkout, not a linked worktree")


def _check_line(line: str) -> None:
    """Refuse a LINE that is blank, over `MAX_LINE` characters, or holds a newline."""
    if not line.strip():
        raise KitError("LINE is empty or blank")
    if len(line) > MAX_LINE:
        raise KitError(f"LINE is {len(line)} characters, over the {MAX_LINE} limit")
    if "\n" in line or "\r" in line:
        raise KitError("LINE contains a newline")


def insert_line(text: str, entry: str) -> str:
    """`text` with `entry` as the line directly under the one heading; nothing else changes."""
    lines = text.splitlines(keepends=True)
    indexes = [i for i, row in enumerate(lines) if row.rstrip("\r\n") == HEADING]
    if not indexes:
        raise KitError(f"heading line {HEADING!r} not found")
    if len(indexes) > 1:
        raise KitError(f"heading line {HEADING!r} appears {len(indexes)} times")
    at = indexes[0]
    heading = lines[at]
    stripped = heading.rstrip("\r\n")
    ending = heading[len(stripped) :] or "\n"
    lines[at : at + 1] = [stripped + ending, entry + ending]
    return "".join(lines)


def write_atomic(path: Path, text: str) -> None:
    """Replace `path` with `text` through a temp file in the same folder."""
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
        shutil.copymode(path, temp)
        Path(temp).replace(path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _line_text(line: str | None) -> str:
    """LINE as given, or stdin (one trailing newline dropped) when it is `-` or absent."""
    if line is None or line == "-":
        return sys.stdin.read().removesuffix("\n")
    return line


def _setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("line", nargs="?", default=None, metavar="LINE", help="the log text; `-` or no argument reads stdin")


def _run(namespace: argparse.Namespace, ctx: Context) -> int:
    root = ctx.toplevel()
    _check_primary_checkout(root)
    line = _line_text(namespace.line)
    _check_line(line)
    path = ctx.project().state_dir / STATE_FILE
    if not path.is_file():
        raise KitError(f"state file {path} is missing")
    entry = f"- {datetime.now().astimezone():%Y-%m-%d %H:%M} {line}"
    write_atomic(path, insert_line(path.read_bytes().decode("utf-8"), entry))
    sys.stdout.write(f"logged: {entry}\n")
    return 0


VERBS = {"log": Verb(summary="prepend one timestamped line to the orchestrator's state-file log", setup=_setup, run=_run)}
