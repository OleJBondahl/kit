"""`kit wt add`: a worktree beside the repo, as `<repo>-wt/NAME`. No fetch is run: staleness is the caller's problem."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from kit_cli.errors import USAGE, KitError
from kit_cli.gitrun import git, git_ok
from kit_cli.wtlib.guards import SCRATCH, check_name, in_worktree, primary_of, worktree_parent

if TYPE_CHECKING:
    from pathlib import Path

DEFAULT_TEMPLATE = "{name}"


def branch_name(template: str, area: str | None, name: str) -> str:
    """The branch for NAME from the `wt.branch` TEMPLATE; AREA is required exactly when the template has `{area}`."""
    if ("{area}" in template) != (area is not None):
        raise KitError(f"wt.branch is {template!r}: AREA is given exactly when the template has {{area}}", USAGE)
    if area is not None:
        check_name("AREA", area)
    check_name("NAME", name)
    branch = template.format(area=area, name=name)
    if not git_ok("check-ref-format", "--branch", branch):
        raise KitError(f"{branch!r} is not a valid branch name", USAGE)
    return branch


def _resolve(cwd: Path, rev: str) -> str:
    try:
        return git("rev-parse", "--verify", f"{rev}^{{commit}}", cwd=cwd).strip()
    except subprocess.CalledProcessError as error:
        raise KitError(f"{rev!r} is not a commit") from error


def _check_local_main(primary: Path) -> None:
    status = git("status", "--porcelain=v1", cwd=primary)
    if status.strip():
        raise KitError(f"main has uncommitted changes:\n{status}")
    main, origin = git("rev-parse", "main", cwd=primary).strip(), git("rev-parse", "origin/main", cwd=primary).strip()
    if main != origin:
        raise KitError(f"main ({main}) differs from origin/main ({origin})")


def _make(primary: Path, target: Path, state: str, *args: str) -> Path:
    if target.exists():
        raise KitError(f"{target} already exists")
    git("worktree", "add", *args, cwd=primary)
    (target / state).mkdir(exist_ok=True)
    return target


def push_upstream(target: Path, branch: str) -> None:
    """Push BRANCH of the worktree TARGET to origin with upstream."""
    git("push", "-q", "-u", "origin", branch, cwd=target)


def add(cwd: Path, branch: str, name: str, base: str, state: str) -> Path:
    """Branch BRANCH at BASE in `<repo>-wt/NAME`, not pushed; refuses a taken name, a bad BASE, a dirty or stale local `main`."""
    primary = primary_of(cwd)
    if in_worktree(cwd):
        raise KitError("inside a worktree; run `kit wt add` in the primary checkout")
    sha = _resolve(cwd, base)
    if base == "main":
        _check_local_main(primary)
    if git("branch", "--list", branch, cwd=primary).strip():
        raise KitError(f"branch {branch!r} already exists")
    target = worktree_parent(primary) / name
    _make(primary, target, state, "--no-track", "-b", branch, str(target), sha)
    return target


def add_scratch(cwd: Path, name: str, rev: str, state: str) -> Path:
    """A detached scratch worktree `scratch-NAME` at REV: no branch, no push."""
    primary = primary_of(cwd)
    if in_worktree(cwd):
        raise KitError("inside a worktree; run `kit wt add` in the primary checkout")
    target = worktree_parent(primary) / f"{SCRATCH}{name}"
    return _make(primary, target, state, "--detach", str(target), _resolve(cwd, rev))
