"""`kit wt retire --branch --discard`: keep an unmerged branch (bundle, archive ref, log line) before it is deleted."""

from __future__ import annotations

import subprocess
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


def _refresh(repo: Path, branch: str) -> None:
    """Fetch origin's BRANCH so the tip kept is the tip deleted; a missing origin or branch leaves the refs as they are."""
    subprocess.run(["git", "fetch", "-q", "origin", branch], cwd=repo, capture_output=True, check=False)


def _tips(repo: Path, branch: str, *, remote: bool) -> list[tuple[str, str, str]]:
    """(ref, label, sha) of every ref the retire deletes: the local branch, and origin's when REMOTE."""
    wanted = [(f"refs/heads/{branch}", branch)] + ([(f"refs/remotes/origin/{branch}", f"origin/{branch}")] if remote else [])
    return [(ref, label, git("rev-parse", "--verify", ref, cwd=repo).strip()) for ref, label in wanted if has_ref(repo, ref)]


def _day() -> str:
    return datetime.now().strftime("%Y%m%d")  # noqa: DTZ005 -- local stamp names an archive folder


def bundle_path(repo: Path, state: str, branch: str, day: str) -> Path:
    """`<state>/archive/<day>/<BRANCH with / as ->.bundle`."""
    return repo / state / "archive" / day / f"{branch.replace('/', '-')}.bundle"


def plan(repo: Path, state: str, branch: str, reason: str) -> str:
    """What `keep` would write, one line, no write."""
    return f"bundle {bundle_path(repo, state, branch, _day())} and archive.git ref, log line `{reason}`"


def keep(repo: Path, state: str, branch: str, reason: str, *, remote: bool = False) -> str:
    """Bundle every ref a retire of BRANCH deletes, archive its tips, log day, ref, tip and REASON; returns the bundle path, tips and restore command."""
    if remote:
        _refresh(repo, branch)
    day = _day()
    tips = _tips(repo, branch, remote=remote)
    bundle = bundle_path(repo, state, branch, day)
    bundle.parent.mkdir(parents=True, exist_ok=True)
    git("bundle", "create", "-q", str(bundle), *(ref for ref, _, _ in tips), cwd=repo)
    store = repo / state / "archive.git"
    if has_ref(repo, f"refs/heads/{branch}"):
        archive_branch(repo, branch, store, day)
    else:
        archive_commit(repo, tips[0][2], branch, store, day)
    with (repo / state / "archive" / "log").open("a", encoding="utf-8") as log:
        for _, label, sha in tips:
            log.write(f"{day}\t{label}\t{sha}\t{reason}\n")
    lines = [f"bundle: {bundle}", *(f"tip {label}: {sha}" for _, label, sha in tips)]
    return "\n".join([*lines, f"restore: kit wt restore-archive {repo} {branch} {day}"])
