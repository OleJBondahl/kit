"""One `kit web render` at a time: two runs would fight over the one persistent browser profile."""

from __future__ import annotations

import contextlib
import os
from typing import TYPE_CHECKING

from kit_cli.errors import KitError

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@contextlib.contextmanager
def profile_lock(path: Path) -> Generator[None]:
    """Hold `path` (holding this process's pid) while the browser runs; a lock of a dead process is taken over."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        held = int(path.read_text(encoding="utf-8").strip() or 0)
    except FileNotFoundError, ValueError:
        held = 0
    if held and held != os.getpid() and _alive(held):
        raise KitError(f"another kit web render (pid {held}) is using the browser profile; wait for it to finish, then run this again")
    path.write_text(f"{os.getpid()}\n", encoding="utf-8")
    try:
        yield
    finally:
        path.unlink(missing_ok=True)
