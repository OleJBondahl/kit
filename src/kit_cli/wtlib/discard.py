"""`kit wt retire --branch --discard`: keep an unmerged branch (bundle, archive ref, log line) before it is deleted."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from kit_cli.errors import KitError
from kit_cli.gitrun import git
from kit_cli.wtlib.archive import archive_branch, archive_commit
from kit_cli.wtlib.guards import has_ref

if TYPE_CHECKING:
    from pathlib import Path


def one_line(reason: str | None) -> str:
    """REASON on one line; refuses a missing or blank one, naming the fix."""
    text = " ".join((reason or "").split())
    if not text:
        raise KitError("the branch is not merged; --discard needs the fix `--reason TEXT` (it goes into the archive log); nothing deleted")
    return text


def _tip(repo: Path, branch: str) -> tuple[str, str]:
    """The ref to keep (the local branch, else origin's) and its sha."""
    ref = f"refs/heads/{branch}" if has_ref(repo, f"refs/heads/{branch}") else f"refs/remotes/origin/{branch}"
    return ref, git("rev-parse", "--verify", ref, cwd=repo).strip()


def _day() -> str:
    return datetime.now().strftime("%Y%m%d")  # noqa: DTZ005 -- local stamp names an archive folder


def bundle_path(repo: Path, state: str, branch: str, day: str) -> Path:
    """`<state>/archive/<day>/<BRANCH with / as ->.bundle`."""
    return repo / state / "archive" / day / f"{branch.replace('/', '-')}.bundle"


def plan(repo: Path, state: str, branch: str, reason: str) -> str:
    """What `keep` would write, one line, no write."""
    return f"bundle {bundle_path(repo, state, branch, _day())} and archive.git ref, log line `{reason}`"


def keep(repo: Path, state: str, branch: str, reason: str) -> str:
    """Bundle BRANCH, archive its tips, log day, branch, tip and REASON; returns the bundle path, tip and restore command."""
    day = _day()
    ref, sha = _tip(repo, branch)
    bundle = bundle_path(repo, state, branch, day)
    bundle.parent.mkdir(parents=True, exist_ok=True)
    git("bundle", "create", "-q", str(bundle), ref, cwd=repo)
    store = repo / state / "archive.git"
    if has_ref(repo, f"refs/heads/{branch}"):
        archive_branch(repo, branch, store, day)
    else:
        archive_commit(repo, sha, branch, store, day)
    with (repo / state / "archive" / "log").open("a", encoding="utf-8") as log:
        log.write(f"{day}\t{branch}\t{sha}\t{reason}\n")
    return f"bundle: {bundle}\ntip: {sha}\nrestore: kit wt restore-archive {repo} {branch} {day}"
