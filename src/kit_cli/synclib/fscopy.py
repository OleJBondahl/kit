"""Long-path safe copies, and the removal of a tree whose files are read-only (git objects)."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable


def long_path(path: Path) -> Path:
    r"""On Windows, the absolute `\\?\` form that lifts the 260-character MAX_PATH limit."""
    if os.name != "nt":
        return path
    text = str(path.absolute())
    return path if text.startswith("\\\\?\\") else Path("\\\\?\\" + text)


def force_rmtree(path: Path) -> None:
    """Remove a tree, clearing read-only bits that block Windows deletes."""

    def clear(func: Callable[[str], object], target: str, _error: BaseException) -> None:
        Path(target).chmod(stat.S_IRWXU)
        if func is os.open:  # Python 3.15: a directory that could not be opened
            shutil.rmtree(target, onexc=clear)
        else:
            func(target)

    shutil.rmtree(long_path(path), onexc=clear)


def _unlink_place(place: Path) -> None:
    """Unlink a link or a file at a destination place, so no write follows a link out of the target or fails on a read-only file."""
    if place.is_symlink() or place.is_file():
        place.unlink()


def _clear_link_places(src: Path, dst: Path) -> None:
    """Unlink what sits at each destination place a copy would write."""
    for folder, dirs, files in os.walk(src):
        for name in [*dirs, *files]:
            _unlink_place(dst / (Path(folder) / name).relative_to(src))


def copy_tree(src: Path, dst: Path, *, ignore: Callable[[str, list[str]], set[str]] | None = None, merge: bool = False) -> None:
    """Copy a folder tree; `merge` writes into an existing `dst`.

    Links are copied as links: a dangling one (a retired worktree's .venv) must not stop a push. A merge replaces
    a link or file already at a place, read-only or not, so a second restore succeeds.
    """
    if merge:
        _clear_link_places(src, dst)
    shutil.copytree(long_path(src), long_path(dst), ignore=ignore, dirs_exist_ok=merge, symlinks=True)


def copy_file(src: Path, dst: Path) -> None:
    """Copy one file, creating its folder."""
    long_path(dst.parent).mkdir(parents=True, exist_ok=True)
    _unlink_place(dst)
    shutil.copy2(long_path(src), long_path(dst))
