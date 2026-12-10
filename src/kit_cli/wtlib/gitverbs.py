"""The guarded git calls of a work worktree: pick, sync, take, restore. A conflict exits 3 and leaves its state."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from kit_cli.errors import KitError
from kit_cli.gitrun import git, git_ok, run
from kit_cli.wtlib.guards import guard_work_worktree, is_ancestor

if TYPE_CHECKING:
    from pathlib import Path

CONFLICT = 3


def _expand(cwd: Path, rev: str) -> list[str]:
    """The commits REV names, oldest first: an `A..B` range, else the one commit."""
    try:
        if ".." in rev:
            return git("rev-list", "--reverse", rev, cwd=cwd).split()
        return [git("rev-parse", "--verify", f"{rev}^{{commit}}", cwd=cwd).strip()]
    except subprocess.CalledProcessError as error:
        raise KitError(f"{rev!r} is not a commit or range") from error


def _pick_commits(cwd: Path, revs: list[str]) -> list[str]:
    commits = [c for rev in revs for c in _expand(cwd, rev)]
    if not commits:
        raise KitError("nothing to pick (empty range)")
    merges = [c for c in commits if len(git("rev-list", "--parents", "-n1", c, cwd=cwd).split()) > 2]  # noqa: PLR2004 -- sha + two parents
    if merges:
        raise KitError(f"merge commits cannot be picked: {' '.join(merges)}")
    return commits


def _run_stopping_on_conflict(cwd: Path, *args: str) -> None:
    """Run `git ARGS`; a conflict raises an exit-3 error listing the files, state left in place."""
    done = run(["git", *args], cwd)
    if done.returncode == 0:
        return
    files = git("diff", "--name-only", "--diff-filter=U", cwd=cwd)
    if not files.strip():
        run(["git", args[0], "--abort"], cwd)
        raise KitError(f"git {' '.join(args)} failed with no conflict (empty or already applied?); aborted:\n{done.stderr}")
    raise KitError(f"conflict in:\n{files}state left in place; resolve, or abort with git {args[0]} --abort", CONFLICT)


def pick(cwd: Path, revs: list[str]) -> str:
    guard_work_worktree(cwd)
    commits = _pick_commits(cwd, revs)
    _run_stopping_on_conflict(cwd, "cherry-pick", *commits)
    return f"picked {len(commits)} commit(s); HEAD {git('rev-parse', '--short', 'HEAD', cwd=cwd).strip()}\n"


def sync(cwd: Path) -> str:
    """Fetch origin/main and merge it into this work worktree."""
    guard_work_worktree(cwd)
    try:
        git("fetch", "origin", "main", cwd=cwd)
    except subprocess.CalledProcessError as error:
        raise KitError(f"git fetch origin main failed: {error.stderr.strip()}") from error
    if is_ancestor(cwd, "origin/main", "HEAD"):
        return "already up to date\n"
    _run_stopping_on_conflict(cwd, "merge", "--no-edit", "origin/main")
    return git("diff", "--shortstat", "ORIG_HEAD", "HEAD", cwd=cwd)


def restore_from(cwd: Path, source: str, paths: list[str]) -> str:
    """`git restore --source=SOURCE` of PATHS (index and tree); returns their short status."""
    if not git_ok("rev-parse", "--verify", "-q", f"{source}^{{commit}}", cwd=cwd):
        raise KitError(f"{source!r} is not a commit")
    try:
        git("restore", f"--source={source}", "--staged", "--worktree", "--", *paths, cwd=cwd)
    except subprocess.CalledProcessError as error:
        raise KitError(f"git restore failed: {error.stderr.strip()}") from error
    return git("status", "-s", "--", *paths, cwd=cwd)


def take(cwd: Path, ref: str, paths: list[str]) -> str:
    guard_work_worktree(cwd, paths=tuple(paths))
    return restore_from(cwd, ref, paths)


def restore(cwd: Path, paths: list[str]) -> str:
    guard_work_worktree(cwd, clean=False)
    return restore_from(cwd, "HEAD", paths)
