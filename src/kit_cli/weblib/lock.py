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


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _create(path: Path) -> bool:
    """Create `path` holding this pid in one atomic step (a hard link of a finished file); False if it exists."""
    mine = path.with_name(f"{path.name}.{os.getpid()}")
    mine.write_text(f"{os.getpid()}\n", encoding="utf-8")
    try:
        os.link(mine, path)
    except FileExistsError:
        return False
    finally:
        mine.unlink(missing_ok=True)
    return True


@contextlib.contextmanager
def profile_lock(path: Path) -> Generator[None]:
    """Hold `path` (holding this pid) while the browser runs; a lock of a dead process is taken over.

    The create fails if the file exists, so two runs started together cannot both pass. A stale lock is removed
    only if it still holds what was judged dead, then the create is tried again.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        if _create(path):
            break
        text = _read(path)
        try:
            held = int(text.strip() or 0)
        except ValueError:
            held = 0
        if held and _alive(held):
            raise KitError(f"another kit web render (pid {held}) is using the browser profile; wait for it to finish, then run this again")
        if _read(path) == text:
            path.unlink(missing_ok=True)
    else:
        raise KitError("another kit web render is taking the browser profile; wait for it to finish, then run this again")
    try:
        yield
    finally:
        path.unlink(missing_ok=True)
