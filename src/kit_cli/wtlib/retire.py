"""`kit wt retire`: archive, then remove a worktree and its branch; or delete one merged branch of any repo."""

from __future__ import annotations

import shutil
import subprocess
from datetime import datetime
from typing import TYPE_CHECKING

from kit_cli.config import PROJECT_FILE, load_project
from kit_cli.errors import KitError
from kit_cli.gitrun import git
from kit_cli.wtlib.archive import archive_branch, archive_commit, archive_state, write_discard
from kit_cli.wtlib.guards import (
    check_name,
    current_branch,
    has_ref,
    is_ancestor,
    is_listed,
    primary_of,
    state_name,
    worktree_branches,
    worktree_parent,
)
from kit_cli.wtlib.proof import safe_to_remove

if TYPE_CHECKING:
    from pathlib import Path

    from kit_cli.config import Project


def _refuse_main_and_tags(repo: Path, branch: str) -> None:
    if branch == "main":
        raise KitError("refusing to retire main")
    if has_ref(repo, f"refs/tags/{branch}"):
        raise KitError(f"{branch} is also a tag; refusing")


def _check_remote(repo: Path, branch: str, *, remote: bool) -> None:
    """Z2: a remote branch goes only on --remote and only when origin/main contains it."""
    if remote and has_ref(repo, f"refs/remotes/origin/{branch}") and not is_ancestor(repo, f"origin/{branch}", "origin/main"):
        raise KitError(f"origin/{branch} is not contained in origin/main; the remote branch stays")


def _delete_branch(primary: Path, branch: str, *, remote: bool) -> None:
    steps = [("branch", "-D", branch)]
    if remote and has_ref(primary, f"refs/remotes/origin/{branch}"):
        steps.append(("push", "origin", "--delete", branch))
    for step in steps:
        try:
            git(*step, cwd=primary)
        except subprocess.CalledProcessError as error:
            raise KitError(
                f"git {' '.join(step)} failed for {branch} ({error.stderr.strip()}); worktree already removed, delete it by hand"
            ) from error


def _clear_left_behind(primary: Path, target: Path, state: str) -> str:
    """The folder `git worktree remove` left behind: archive its state, delete it, prune git's side."""
    done, count = archive_state(target, primary, state)
    shutil.rmtree(target)
    git("worktree", "prune", cwd=primary)
    return f"archived {count} files to {done}"


def retire(cwd: Path, project: Project, name: str, *, discard: bool, remote: bool) -> str:
    """Archive and remove worktree NAME (or a folder git no longer lists); returns the archive line; refuses before removing anything."""
    check_name("NAME", name)
    primary = primary_of(cwd)
    target = worktree_parent(primary) / name
    state = state_name(project.root, project.state_dir)
    if not target.is_dir():
        raise KitError(f"{target} is not a worktree folder")
    if not is_listed(primary, target):
        return _clear_left_behind(primary, target, state)
    safe_to_remove(target, project, discard=discard)
    branch = current_branch(target)
    if branch:
        _refuse_main_and_tags(primary, branch)
        _check_remote(primary, branch, remote=remote)
    if discard:
        write_discard(primary, target, state)
    store, day = primary / state / "archive.git", datetime.now().strftime("%Y%m%d")  # noqa: DTZ005 -- local stamp names an archive ref
    if branch:
        archive_branch(primary, branch, store, day)
    else:
        archive_commit(primary, git("rev-parse", "HEAD", cwd=target).strip(), name, store, day)
    done, count = archive_state(target, primary, state)
    git("worktree", "remove", "--force", str(target), cwd=primary)
    if branch:
        _delete_branch(primary, branch, remote=remote)
    return f"archived {count} files to {done}"


def retire_branch(repo: Path, branch: str, *, remote: bool) -> str:
    """Delete BRANCH of REPO: local only when merged into origin/main (else main) and on no worktree; remote only with REMOTE and contained."""
    _refuse_main_and_tags(repo, branch)
    base = "origin/main" if has_ref(repo, "refs/remotes/origin/main") else "main"
    local = has_ref(repo, f"refs/heads/{branch}")
    if not local and not (remote and has_ref(repo, f"refs/remotes/origin/{branch}")):
        raise KitError(f"no branch {branch} in {repo}")
    if local and branch in worktree_branches(repo):
        raise KitError(f"{branch} is checked out in a worktree; retire that worktree first")
    if local and not is_ancestor(repo, branch, base):
        raise KitError(f"{branch} is not merged into {base}; nothing deleted")
    _check_remote(repo, branch, remote=remote)
    note = "no archive (no .kit.toml in the repo)"
    if (repo / PROJECT_FILE).is_file() and local:
        state = state_name(repo, load_project(repo).state_dir)
        archive_branch(repo, branch, repo / state / "archive.git")
        note = f"archived the tip in {state}/archive.git"
    if local:
        _delete_branch(repo, branch, remote=remote)
    else:
        git("push", "origin", "--delete", branch, cwd=repo)
    return f"retired {branch}: {note}"
