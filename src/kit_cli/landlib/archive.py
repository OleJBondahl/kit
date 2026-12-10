"""Archiving a worktree's state directory and removing a landed worktree."""

from __future__ import annotations

import shutil
from pathlib import Path

from kit_cli.landlib.gitops import git, is_ancestor
from kit_cli.landlib.stop import stop

# Regenerable bulk never enters done/: venvs, caches, compiled libraries, databases.
ARCHIVE_SKIP = ("__pycache__", ".venv", ".pytest_cache", ".ruff_cache", ".mypy_cache", "node_modules", "*.so", "*.sqlite", "*.pyc")
_PATTERNS = shutil.ignore_patterns(*ARCHIVE_SKIP)


def _ignore(directory: str, names: list[str]) -> set[str]:
    """The skip patterns, plus any subdirectory that holds its own `.git` (a nested repository)."""
    nested = {name for name in names if (Path(directory) / name / ".git").exists()}
    return set(_PATTERNS(directory, names)) | nested


def archive_state(wt: Path, primary: Path, state: str) -> tuple[Path, int]:
    """Copy the worktree's STATE dir to <primary>/STATE/done/<name>; return (dir, file count)."""
    source = wt / state
    done = primary / state / "done" / wt.name
    if not source.is_dir():
        return done, 0
    shutil.copytree(source, done, dirs_exist_ok=True, ignore=_ignore)
    return done, sum(1 for path in done.rglob("*") if path.is_file())


def remove_landed(primary: Path, wt: Path, branch: str, base_ref: str) -> None:
    """Remove the worktree, delete the branch locally and on origin; exit 6 if BASE_REF lacks it."""
    if not is_ancestor(primary, branch, base_ref):
        stop(6, f"{branch} not contained in {base_ref}; worktree kept")
    git(primary, "worktree", "remove", "--force", str(wt))
    git(primary, "branch", "-D", branch)
    git(primary, "push", "-q", "origin", "--delete", branch, check=False)
