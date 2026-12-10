"""What a push leaves out of the mirror, by class, and the report of it (no silent skip, Z3).

Classes: `cache` (a top-level state folder that matches a cache glob), `bulk` (a name or a path under the
folder that matches a bulk glob), `old` (a state file older than `note_days`, durable records excepted) and
`big` (a state file over `max_bytes`), `link` (a link that points outside the clone) and `transcript` (a file of
an auto-memory folder outside its `memory/`).
A memory folder of a scratchpad session or of a project that is no listed clone is
class `scratch-memory` or `other-memory`. Every class prints its reason. A file that matches a `keep` glob is never skipped.
"""

from __future__ import annotations

import fnmatch
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Callable

REASONS = {
    "cache": "a state cache folder; it is rebuilt",
    "bulk": "a bulk file type (build output, image, patch, bundle)",
    "old": "older than note_days; a durable record or a keep glob would be copied",
    "big": "larger than max_bytes",
    "link": "a link that points outside the clone",
    "scratch-memory": "a scratchpad session holds nothing to keep",
    "other-memory": "the project is not one of the listed clones",
    "transcript": "session transcripts are not backed up",
}
Skips = dict[str, list[tuple[Path, int]]]


class Rules(NamedTuple):
    """How one source folder is filtered; `state` adds the cache, old and big classes."""

    top: Path
    inside: Path
    state: bool
    now: float
    note_days: int
    max_bytes: int
    bulk: tuple[str, ...]
    caches: tuple[str, ...]
    durable: tuple[str, ...]
    keep: tuple[str, ...]


def _matches(patterns: tuple[str, ...], name: str, rel: str) -> bool:
    return any(fnmatch.fnmatch(rel if "/" in pattern else name, pattern) for pattern in patterns)


def _state_class(rules: Rules, path: Path) -> str | None:
    rel = path.relative_to(rules.top).as_posix()
    at_top = path.parent == rules.top
    if path.is_dir():
        return "cache" if at_top and _matches(rules.caches, path.name, rel) else None
    if not path.is_file() or (at_top and _matches(rules.durable, path.name, rel)):
        return None
    status = path.stat()
    if rules.max_bytes and status.st_size > rules.max_bytes:
        return "big"
    return "old" if status.st_mtime < rules.now - rules.note_days * 86400 else None


def classify(rules: Rules, path: Path) -> str | None:
    """The skip class of PATH, or None when it is mirrored."""
    rel = path.relative_to(rules.top).as_posix()
    if path.is_file() and _matches(rules.keep, path.name, rel):
        return None
    if _matches(rules.bulk, path.name, rel):
        return "bulk"
    if path.is_symlink() and not Path(os.path.realpath(path)).is_relative_to(Path(os.path.realpath(rules.inside))):
        return "link"
    return _state_class(rules, path) if rules.state else None


def files_of(path: Path) -> list[tuple[Path, int]]:
    """Every file under PATH, a link to a folder included: `os.walk` lists that under the folders and never enters it."""
    if not path.is_dir() or path.is_symlink():
        return [(path, path.lstat().st_size)]
    found = []
    for folder, dirs, names in os.walk(path):
        for name in [*dirs, *names]:
            entry = Path(folder) / name
            if not (entry.is_dir() and not entry.is_symlink()):
                found.append((entry, entry.lstat().st_size))
    return found


def ignore_for(rules: Rules, skips: Skips) -> Callable[[str, list[str]], set[str]]:
    """A `copytree` ignore hook that records each skipped file under its class in SKIPS."""

    def ignore(folder: str, names: list[str]) -> set[str]:
        skipped: set[str] = set()
        for name in names:
            cls = classify(rules, Path(folder) / name)
            if cls is not None:
                skipped.add(name)
                skips.setdefault(cls, []).extend(files_of(Path(folder) / name))
        return skipped

    return ignore


def scan(src: Path, ignore: Callable[[str, list[str]], set[str]]) -> None:
    """Walk SRC as `copytree` would, calling IGNORE, and copy nothing (the dry run and `--check`)."""
    for folder, dirs, files in os.walk(src):
        skipped = ignore(folder, [*dirs, *files])
        dirs[:] = [name for name in dirs if name not in skipped]


def report(skips: Skips, *, listing: bool) -> None:
    """One line per skipped class, with its file count and size; with LISTING, every skipped file too."""
    for cls, files in sorted(skips.items()):
        size = sum(item[1] for item in files)
        sys.stdout.write(f"skipped: {cls} {len(files)} files {size / 1e6:.1f} MB ({REASONS[cls]})\n")
    if listing:
        for cls, files in sorted(skips.items()):
            for path, size in sorted(files):
                sys.stdout.write(f"skip    {cls} {path} ({size} bytes)\n")
    if not skips:
        sys.stdout.write("skipped: nothing\n")
