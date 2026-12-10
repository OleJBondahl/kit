"""Git steps shared by the landing flows; a failed git command stops with 9."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from kit_cli import gitrun
from kit_cli.landlib.stop import stop

if TYPE_CHECKING:
    import subprocess


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run git in REPO; with CHECK a non-zero exit stops with 9."""
    result = gitrun.run(["git", "-C", str(repo), *args])
    if check and result.returncode != 0:
        stop(9, f"git {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result


def is_ancestor(repo: Path, ancestor: str, descendant: str) -> bool:
    return git(repo, "merge-base", "--is-ancestor", ancestor, descendant, check=False).returncode == 0


def refuse_empty_commits(wt: Path, base_ref: str, branch: str) -> None:
    """Exit 11 when a commit in BASE_REF..BRANCH has the same tree as its first parent."""
    for row in git(wt, "log", "--format=%H %T %P", f"{base_ref}..{branch}").stdout.splitlines():
        sha, tree, *parents = row.split()
        if parents and git(wt, "rev-parse", f"{parents[0]}^{{tree}}").stdout.strip() == tree:
            subject = git(wt, "log", "-1", "--format=%s", sha).stdout.strip()
            stop(11, f'empty commit {sha[:8]} "{subject}" in the landing range; an empty or marker commit never lands')


def refuse_linked_worktree(primary: Path) -> None:
    """Exit 1 when PRIMARY is a linked worktree, not the primary checkout."""
    git_dir = Path(git(primary, "rev-parse", "--git-dir").stdout.strip())
    common = Path(git(primary, "rev-parse", "--git-common-dir").stdout.strip())
    if (primary / git_dir).resolve() != (primary / common).resolve():
        stop(1, f"{primary} is a linked worktree; run from the primary checkout")


def checkout_on(primary: Path, branch: str) -> Path | None:
    """The checkout (primary or linked) that has BRANCH checked out, or None."""
    for block in git(primary, "worktree", "list", "--porcelain").stdout.split("\n\n"):
        lines = block.splitlines()
        wt_line = next((line for line in lines if line.startswith("worktree ")), None)
        if wt_line and f"branch refs/heads/{branch}" in lines:
            return Path(wt_line[len("worktree ") :])
    return None


def worktree_for_branch(primary: Path, branch: str) -> Path:
    """The linked worktree on BRANCH; exit 1 for none, or for the primary itself."""
    wt = checkout_on(primary, branch)
    if wt is None:
        stop(1, f"no worktree is on {branch}")
    if wt.resolve() == primary.resolve():
        stop(1, f"{branch} is checked out in the primary, not a worktree")
    return wt


def tracked_edits(holder: Path) -> list[tuple[str, str]]:
    """(status, path) for each tracked file `git status` lists as changed."""
    lines = git(holder, "status", "--porcelain").stdout.splitlines()
    return [(line[:2], line[3:]) for line in lines if not line.startswith("??")]


def same_as_base(holder: Path, base: str, status: str, path: str) -> bool:
    """True when a plain edit (' M') holds the same raw bytes as origin/BASE at PATH."""
    if status != " M":
        return False
    worktree = git(holder, "hash-object", "--no-filters", "--", path).stdout.strip()
    at_base = git(holder, "rev-parse", "--verify", "-q", f"origin/{base}:{path}", check=False)
    return at_base.returncode == 0 and at_base.stdout.strip() == worktree


def pull_base(primary: Path, base: str) -> str:
    """Pull BASE in the checkout that HOLDS it; return the words for the LANDED line.

    Never pulls on another branch. A refused pull drops local edits byte-equal to origin/BASE and pulls again; any other edit is named and kept.
    """
    holder = checkout_on(primary, base)
    if holder is None:
        return f"not pulled (no checkout holds {base})"
    pull = git(holder, "pull", "-q", "--ff-only", "origin", base, check=False)
    where = "primary" if holder.resolve() == primary.resolve() else str(holder)
    if pull.returncode == 0:
        return f"{where} pulled"
    edits = tracked_edits(holder)
    if not edits:
        return f"{where} NOT PULLED: {pull.stderr.strip()}"
    git(holder, "fetch", "-q", "origin", base, check=False)
    same = [path for status, path in edits if same_as_base(holder, base, status, path)]
    differ = [path for _, path in edits if path not in same]
    if differ:
        return f"{where} NOT PULLED: local edits differ from origin/{base}: {', '.join(differ)}"
    git(holder, "checkout", "--", *same)
    again = git(holder, "pull", "-q", "--ff-only", "origin", base, check=False)
    if again.returncode == 0:
        return f"{where} pulled (dropped {len(same)} byte-equal local edits: {', '.join(same)})"
    return f"{where} NOT PULLED: {again.stderr.strip()}"
