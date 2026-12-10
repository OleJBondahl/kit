"""The one subprocess runner of kit."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def run(argv: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """`argv` run in CWD, output captured, never raising on a non-zero exit."""
    return subprocess.run(argv, cwd=cwd, text=True, capture_output=True, check=False)


def git(*args: str, cwd: Path | None = None) -> str:
    """Stdout of `git ARGS`; raises CalledProcessError on a non-zero exit."""
    return subprocess.run(["git", *args], cwd=cwd, check=True, text=True, capture_output=True).stdout


def git_ok(*args: str, cwd: Path | None = None) -> bool:
    """True when `git ARGS` exits 0."""
    return run(["git", *args], cwd).returncode == 0
