"""`kit wt retire`: archive, then remove a worktree and its branch; or delete one merged branch of any repo."""

from __future__ import annotations

import shutil
import subprocess
from datetime import datetime
from typing import TYPE_CHECKING

from kit_cli.config import PROJECT_FILE, load_project
from kit_cli.errors import KitError
from kit_cli.gitrun import git, run
from kit_cli.wtlib import discard as keepsake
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
from kit_cli.wtlib.proof import branch_content_on_main, check_not_live, row_proof, safe_to_remove

if TYPE_CHECKING:
    from pathlib import Path

    from kit_cli.config import Project


def _refuse_main_and_tags(repo: Path, branch: str) -> None:
    if branch == "main":
        raise KitError("refusing to retire main")
    if has_ref(repo, f"refs/tags/{branch}"):
        raise KitError(f"{branch} is also a tag; refusing")


def _contained(repo: Path, project: Project | None, rev: str, branch: str, base: str) -> bool:
    """REV is an ancestor of BASE; with a PROJECT also when its content is on BASE or `wt.proof` shows BRANCH landed."""
    if is_ancestor(repo, rev, base):
        return True
    return project is not None and (branch_content_on_main(repo, rev, base) or bool(row_proof(project, branch)))


def _check_remote(repo: Path, branch: str, project: Project | None, *, remote: bool) -> None:
    """Z2: a remote branch goes only on --remote and only when origin/main contains it (by ancestry, content or proof)."""
    if remote and has_ref(repo, f"refs/remotes/origin/{branch}") and not _contained(repo, project, f"origin/{branch}", branch, "origin/main"):
        raise KitError(f"origin/{branch} is not contained in origin/main; the remote branch stays")


def _unasked(repo: Path, project: Project | None, branch: str, *, asked: bool, dry_run: bool = False) -> str:
    """With `wt.push`, delete origin's BRANCH without --remote when contained and unmoved; returns what to say."""
    ref = f"refs/remotes/origin/{branch}"
    if asked or not (project and project.get("wt.push") is True and has_ref(repo, ref)):
        return ""
    if not _contained(repo, project, ref, branch, "origin/main"):
        return f"; origin/{branch} kept: not contained in origin/main"
    if dry_run:
        return f"; delete origin/{branch}"
    done = run(["git", "push", f"--force-with-lease={branch}:{git('rev-parse', ref, cwd=repo).strip()}", "origin", f":{branch}"], repo)
    return f"; origin/{branch} not deleted: {done.stderr.strip()}" if done.returncode else f"; deleted origin/{branch}"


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


def _plan(target: Path, branch: str, store: Path, *, remote: bool) -> str:
    """What a retire of TARGET would remove and archive, one line each."""
    lines = [f"remove worktree {target}", f"archive {branch or 'the detached HEAD'} in {store}"]
    if branch:
        lines.append(f"delete branch {branch}" + (f" and origin/{branch}" if remote else ""))
    return "would do:\n  " + "\n  ".join(lines)


def retire(  # noqa: PLR0913 -- the flags of one verb
    cwd: Path, project: Project, name: str, *, discard: bool, remote: bool, dry_run: bool = False, reason: str | None = None
) -> str:
    """Archive and remove worktree NAME (or a folder git no longer lists); returns the archive line; refuses before removing anything.

    DISCARD with a REASON also retires a branch whose commits are not on origin/main: it is bundled and archived first.
    DRY_RUN runs every check, changes nothing and returns what it would do.
    """
    check_name("NAME", name)
    primary = primary_of(cwd)
    target = worktree_parent(primary) / name
    state = state_name(project.root, project.state_dir)
    if not target.is_dir():
        raise KitError(f"{target} is not a worktree folder")
    if not is_listed(primary, target):
        return f"would archive {state} files and delete {target}" if dry_run else _clear_left_behind(primary, target, state)
    branch = current_branch(target)
    unlanded = safe_to_remove(target, project, discard=discard, unlanded_ok=discard and reason is not None and bool(branch)) == ""
    why = keepsake.one_line(reason) if unlanded else ""
    if branch:
        _refuse_main_and_tags(primary, branch)
        if not why:
            _check_remote(primary, branch, project, remote=remote)
    store = primary / state / "archive.git"
    if dry_run:
        extra = f"; {keepsake.plan(primary, state, branch, why)}" if why else ""
        plan = _plan(target, branch, store, remote=remote and has_ref(primary, f"refs/remotes/origin/{branch}"))
        return plan + extra + _unasked(primary, project, branch, asked=remote or discard, dry_run=True)
    if discard:
        write_discard(primary, target, state)
    day = datetime.now().strftime("%Y%m%d")  # noqa: DTZ005 -- local stamp names an archive ref
    if why:
        keepsake.keep(primary, state, branch, why, remote=remote)
    elif branch:
        archive_branch(primary, branch, store, day)
    else:
        archive_commit(primary, git("rev-parse", "HEAD", cwd=target).strip(), name, store, day)
    done, count = archive_state(target, primary, state)
    git("worktree", "remove", "--force", str(target), cwd=primary)
    if branch:
        _delete_branch(primary, branch, remote=remote)
    return f"archived {count} files to {done}{_unasked(primary, project, branch, asked=remote or discard or not branch)}"


def _plan_branch(repo: Path, project: Project | None, branch: str, *, local: bool, remote: bool) -> str:
    """What `retire_branch` would do: the archive store (or its absence) and the deletions."""
    steps = [f"delete {branch}"] if local else []
    if remote and has_ref(repo, f"refs/remotes/origin/{branch}"):
        steps.append(f"delete origin/{branch}")
    store = f"archive in {state_name(repo, project.state_dir)}/archive.git" if project and local else "no archive (no .kit.toml in the repo)"
    return f"{', '.join(steps)}; {store}"


def _gate(repo: Path, project: Project | None, branch: str, *, remote: bool, reason: str | None, discard: bool) -> tuple[bool, str]:  # noqa: PLR0913 -- the flags of one verb
    """Refuse what may not be retired; returns whether BRANCH is local and the REASON to log (empty unless an unmerged one is kept)."""
    base = "origin/main" if has_ref(repo, "refs/remotes/origin/main") else "main"
    local = has_ref(repo, f"refs/heads/{branch}")
    remote_ref = remote and has_ref(repo, f"refs/remotes/origin/{branch}")
    if not local and not remote_ref:
        raise KitError(f"no branch {branch} in {repo}")
    if local and branch in worktree_branches(repo):
        raise KitError(f"{branch} is checked out in a worktree; retire that worktree first")
    local_open = local and not _contained(repo, project, branch, branch, base)
    remote_open = remote_ref and not _contained(repo, project, f"origin/{branch}", branch, "origin/main")
    if discard and (local_open or remote_open):
        return local, keepsake.one_line(reason)
    if local_open:
        raise KitError(
            f"{branch} is not merged into {base}, nor its content on it; land it, or give a `wt.proof` command in .kit.toml; nothing deleted"
        )
    _check_remote(repo, branch, project, remote=remote)
    return local, ""


def retire_branch(repo: Path, branch: str, *, remote: bool, dry_run: bool = False, discard: bool = False, reason: str | None = None) -> str:  # noqa: PLR0913 -- flags of one verb
    """Delete BRANCH of REPO: only when contained in origin/main (else main) and on no worktree; remote only with REMOTE and contained.

    With a `.kit.toml` the `wt.live` check runs first and content-landed work (or a `wt.proof`) counts as contained.
    DISCARD with a REASON also retires an unmerged branch (and its remote with REMOTE): it is bundled and archived first.
    DRY_RUN runs every check, changes nothing and returns what it would do.
    """
    _refuse_main_and_tags(repo, branch)
    project = load_project(repo) if (repo / PROJECT_FILE).is_file() else None
    if discard and project is None:
        raise KitError(f"--discard keeps the branch in the state folder; add a {PROJECT_FILE} to {repo}")
    if project:
        check_not_live(project, branch)
    local, why = _gate(repo, project, branch, remote=remote, reason=reason, discard=discard)
    state = state_name(repo, project.state_dir) if project else ""
    note = "no archive (no .kit.toml in the repo)"
    if dry_run:
        extra = f"; {keepsake.plan(repo, state, branch, why)}" if why else ""
        extra += _unasked(repo, project, branch, asked=remote or discard, dry_run=True)
        return f"would retire {branch}: {_plan_branch(repo, project, branch, local=local, remote=remote)}{extra}"
    if why:
        note = keepsake.keep(repo, state, branch, why, remote=remote)
    elif project and local:
        archive_branch(repo, branch, repo / state / "archive.git")
        note = f"archived the tip in {state}/archive.git"
    if local:
        _delete_branch(repo, branch, remote=remote)
    else:
        git("push", "origin", "--delete", branch, cwd=repo)
    return f"retired {branch}: {note}{_unasked(repo, project, branch, asked=remote or discard)}"
