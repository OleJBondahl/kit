"""The retire safety proof: the git half lives here, row facts and liveness come from optional `.kit.toml` commands."""

from __future__ import annotations

import json
import shlex
import subprocess
from typing import TYPE_CHECKING

from kit_cli.errors import USAGE, KitError
from kit_cli.gitrun import git
from kit_cli.wtlib.guards import current_branch, guard_work_worktree

if TYPE_CHECKING:
    from pathlib import Path

    from kit_cli.config import Project


def branch_content_on_main(cwd: Path, rev: str, base: str = "origin/main") -> bool:
    """What REV changed since its merge base with BASE is on BASE: the same paths, or every commit's patch-id (`git cherry`)."""
    merge_base = git("merge-base", rev, base, cwd=cwd).strip()
    paths = [p for p in git("diff", "--no-renames", "--name-only", "-z", merge_base, rev, cwd=cwd).split("\0") if p]
    if not paths or not git("--literal-pathspecs", "diff", "--no-renames", "--name-only", base, rev, "--", *paths, cwd=cwd).strip():
        return True
    return all(line.startswith("- ") for line in git("cherry", base, rev, cwd=cwd).splitlines())


def content_on_main(cwd: Path) -> bool:
    """What HEAD changed since the merge base is on origin/main."""
    return branch_content_on_main(cwd, "HEAD")


def on_main(cwd: Path) -> bool:
    """HEAD's commits are on origin/main: an ancestor of it, or content-equal."""
    return not git("rev-list", "-1", "HEAD", "^origin/main", cwd=cwd).strip() or content_on_main(cwd)


def run_hook(project: Path, template: str, branch: str) -> subprocess.CompletedProcess[str]:
    """A `.kit.toml` command with `{branch}` substituted (shell-quoted), run at the repo root."""
    command = template.replace("{branch}", shlex.quote(branch))
    return subprocess.run(command, shell=True, cwd=project, text=True, capture_output=True, check=False)  # noqa: S602 -- the repo's own configured command


def check_not_live(project: Project, branch: str) -> None:
    """Refuse when the optional `wt.live` command exits 0 for BRANCH."""
    for template in project.commands("wt.live"):
        if run_hook(project.root, template, branch).returncode == 0:
            raise KitError(f"{branch} is live work (`wt.live` exited 0)")


def row_proof(project: Project, branch: str) -> str:
    """The reason `wt.proof` gives that BRANCH landed, else the empty text.

    The command prints JSON; a non-empty `landed_at` or `assembled_at` proves it. No command, no proof.
    """
    for template in project.commands("wt.proof"):
        done = run_hook(project.root, template, branch)
        if done.returncode != 0:
            continue
        try:
            facts = json.loads(done.stdout)
        except json.JSONDecodeError as error:
            raise KitError(f"`wt.proof` printed no JSON: {error}", USAGE) from error
        for key in ("landed_at", "assembled_at"):
            if isinstance(facts, dict) and facts.get(key):
                return f"{key} {facts[key]}"
    return ""


def safe_to_remove(worktree: Path, project: Project, *, discard: bool, unlanded_ok: bool = False) -> str:
    """Raise a refusal unless nobody works in WORKTREE and its work is on origin/main; returns how it was proved.

    DISCARD skips the clean check only, never the live check nor the proof that the commits landed.
    UNLANDED_OK returns "" for unlanded commits instead of refusing; the live check still refuses first.
    """
    guard_work_worktree(worktree, clean=not discard, detached_ok=True)
    branch = current_branch(worktree)
    check_not_live(project, branch or worktree.name)
    if on_main(worktree):
        return "on origin/main"
    reason = row_proof(project, branch)
    if reason:
        return reason
    if unlanded_ok:
        return ""
    raise KitError(
        f"{branch or 'HEAD'} has commits that are not on origin/main and no `wt.proof` shows them landed; "
        "to archive it and remove it anyway: `kit wt retire NAME --discard --reason TEXT`"
    )
