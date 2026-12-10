"""The guards and path rules every `kit wt` verb shares."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from kit_cli.errors import USAGE, KitError
from kit_cli.gitrun import git, git_ok

NAME_RE = re.compile(r"[a-z][a-z0-9-]*")
SCRATCH = "scratch-"  # the folder prefix of a `wt add NAME --at REV` worktree, the only kind that is detached


def worktree_parent(primary: Path) -> Path:
    """The sibling folder that holds PRIMARY's worktrees: `<clone name>-wt`."""
    return primary.parent / f"{primary.name}-wt"


def check_name(label: str, value: str) -> None:
    """Refuse (usage) a NAME or AREA that is not a lower-case, dash-separated word."""
    if NAME_RE.fullmatch(value) is None:
        raise KitError(f"{label} must match {NAME_RE.pattern!r} (got {value!r})", USAGE)


def primary_of(cwd: Path) -> Path:
    """The primary checkout of the repo that CWD is in, from any worktree."""
    return Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=cwd).strip()).parent


def in_worktree(cwd: Path) -> bool:
    """CWD is inside a linked worktree (git dir differs from the common dir)."""
    git_dir = git("rev-parse", "--path-format=absolute", "--git-dir", cwd=cwd).strip()
    return git_dir != git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=cwd).strip()


def current_branch(cwd: Path) -> str:
    return git("branch", "--show-current", cwd=cwd).strip()


def has_ref(cwd: Path, ref: str) -> bool:
    return bool(git("for-each-ref", "--format=x", ref, cwd=cwd).strip())


def is_ancestor(cwd: Path, rev: str, of: str) -> bool:
    return git_ok("merge-base", "--is-ancestor", rev, of, cwd=cwd)


def state_name(project_root: Path, state_dir: Path) -> str:
    """The state directory's name relative to the repo root, the same in every worktree."""
    return str(state_dir.relative_to(project_root))


def guard_work_worktree(cwd: Path, *, clean: bool = True, detached_ok: bool = False, paths: tuple[str, ...] = ()) -> None:
    """Refuse the primary checkout, a detached HEAD, `main` and (CLEAN) edits, in PATHS only when given."""
    if not in_worktree(cwd):
        raise KitError("in the primary checkout; run it inside a work worktree")
    branch = current_branch(cwd)
    if not branch and not detached_ok:
        raise KitError("detached HEAD; switch to a branch first")
    if branch == "main":
        raise KitError("on branch main; run it in a work worktree (kit wt add NAME)")
    status = git("status", "--porcelain=v1", *(("--", *paths) if paths else ()), cwd=cwd)
    if clean and status.strip():
        raise KitError(f"uncommitted changes; commit them or run kit wt restore first:\n{status}")


def worktree_branches(primary: Path) -> set[str]:
    """The branches checked out in any worktree of PRIMARY."""
    out = git("worktree", "list", "--porcelain", cwd=primary)
    return {line.removeprefix("branch refs/heads/") for line in out.splitlines() if line.startswith("branch refs/heads/")}


def is_listed(primary: Path, target: Path) -> bool:
    """Whether `git worktree list` of PRIMARY lists TARGET."""
    out = git("worktree", "list", "--porcelain", cwd=primary)
    listed = (line.removeprefix("worktree ") for line in out.splitlines() if line.startswith("worktree "))
    return any(Path(line).resolve() == target.resolve() for line in listed)


def git_or_refuse(*args: str, cwd: Path) -> str:
    """`git ARGS`, a failure refused with git's own message."""
    try:
        return git(*args, cwd=cwd)
    except subprocess.CalledProcessError as error:
        raise KitError(f"git {' '.join(args)} failed: {(error.stderr or '').strip()}") from error
