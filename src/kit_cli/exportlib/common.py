"""Shared pieces of the export steps: refusals, timed steps, subprocess runs and the `public.toml` keys.

`public.toml` keys read here (all optional unless the step needing them says so):
  [public] trailer           the commit trailer key naming an export (`<key>: <name> X.Y.Z`); absent: no trailer, no head guard
  [public] release_exit_dir  folder (relative to REPO) of `release-*.exit` files, for the "since_release_exit" log; absent: the state dir
  [public] examples_root     folder of the example folders inside the public clone; absent: `examples`
  [scan] names_command       the names scan, `{path}` is the staged clone, run from REPO; absent: the names scan is not run
  [scan] gitleaks            path of the gitleaks binary (relative to REPO or the primary checkout); absent: `<state dir>/tools/gitleaks`
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, NoReturn

from kit_cli.errors import REFUSED, USAGE, KitError

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

EXCLUDE_KEYS = {"basenames", "files", "globs"}
SCAN_KEYS = {"names_command", "gitleaks", "allow"}
USAGE_STEP = 10


def refusal(code: int, reason: str) -> KitError:
    """The step's code in the message; step code 10 is a usage error (exit 2), every other one a refusal (exit 1)."""
    return KitError(f"STOP[{code}]: {reason}", USAGE if code == USAGE_STEP else REFUSED)


def stop(code: int, reason: str) -> NoReturn:
    raise refusal(code, reason)


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def say(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


@contextlib.contextmanager
def timed(name: str) -> Generator[None]:
    """A UTC start line and an end line with the elapsed seconds around one sub-step."""
    say(f"STEP {name} start {now_iso()}")
    began = time.monotonic()
    try:
        yield
    finally:
        say(f"STEP {name} end {now_iso()} elapsed={time.monotonic() - began:.1f}s")


def since_release_exit(folder: Path) -> str:
    """The gap from the newest release-*.exit write in FOLDER to now, or "" when none exists."""
    exits = list(folder.glob("release-*.exit"))
    if not exits:
        return ""
    newest = max(exits, key=lambda p: p.stat().st_mtime)
    return f" since_release_exit={time.time() - newest.stat().st_mtime:.1f}s"


def run(args: list[str], cwd: Path, log: Path | None = None) -> int:
    """Run a command; with `log`, its output goes there, else it is shown."""
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    if log is None:
        return subprocess.run(args, cwd=cwd, env=env, check=False).returncode
    with log.open("wb") as out:
        return subprocess.run(args, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT, check=False).returncode


def git(repo: Path, *args: str, code: int = 11) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        stop(code, f"git {' '.join(args)}: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def trailer_key(config: dict) -> str | None:
    """`[public] trailer`, or None when the export carries no trailer."""
    return config["public"].get("trailer") or None


def check_keys(config: dict) -> None:
    """Refuse a misspelt `[exclude]` or `[scan]` key: it would silently export, or skip the scan of, what it meant to hold back."""
    for table, known in (("exclude", EXCLUDE_KEYS), ("scan", SCAN_KEYS)):
        unknown = sorted(config.get(table, {}).keys() - known)
        if unknown:
            stop(10, f"[{table}] has unknown key(s) {unknown}; known: {sorted(known)}")
