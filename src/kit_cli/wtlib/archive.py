"""What `kit wt retire` keeps: branch tips in a bare archive repo, the state folder, a discard record."""

from __future__ import annotations

import re
import shutil
import subprocess
from datetime import datetime
from typing import TYPE_CHECKING

from kit_cli.errors import USAGE, KitError
from kit_cli.gitrun import git
from kit_cli.wtlib.guards import has_ref

if TYPE_CHECKING:
    from pathlib import Path

SKIP = ("__pycache__", ".venv", ".pytest_cache", ".ruff_cache", ".mypy_cache", "node_modules", "*.so", "*.sqlite", "*.pyc")


def _dest_ref(archive: Path, destref: str, sha: str, stamp: str) -> str:
    """DESTREF itself when free or already at SHA, else with `.HHMMSS` appended: an archive ref is never overwritten."""
    held = git("for-each-ref", "--format=%(objectname)", destref, cwd=archive).strip()
    return destref if held in {"", sha} else f"{destref}.{stamp}"


def archive_commit(repo: Path, sha: str, dest: str, archive: Path, day: str) -> str:
    """Push commit SHA of REPO into the bare repo ARCHIVE as `refs/archive/<DAY>/<DEST>`, verified; returns the ref."""
    stamp = datetime.now().strftime("%H%M%S")  # noqa: DTZ005 -- local stamp names an archive ref
    try:
        if not archive.is_dir():
            git("init", "--bare", "-q", str(archive))
        ref = _dest_ref(archive, f"refs/archive/{day}/{dest}", sha, stamp)
        git("push", "-q", str(archive), f"{sha}:{ref}", cwd=repo)
        if git("rev-parse", "--verify", "-q", ref, cwd=archive).strip() != sha:
            raise OSError(f"{ref} is not at {sha}")  # noqa: TRY301 -- one refusal path below
    except (OSError, subprocess.CalledProcessError) as error:
        cause = str(getattr(error, "stderr", None) or error).strip()
        raise KitError(f"archive of {dest} failed ({cause}); nothing deleted, fix the cause in {archive}") from error
    return ref


def archive_branch(repo: Path, name: str, archive: Path, day: str | None = None) -> list[str]:
    """Archive the local and origin tips of branch NAME as `<name>` and `<name>@origin`."""
    day = day or datetime.now().strftime("%Y%m%d")  # noqa: DTZ005 -- local stamp names an archive ref
    sources = ((f"refs/heads/{name}", ""), (f"refs/remotes/origin/{name}", "@origin"))
    found = [(ref, suffix) for ref, suffix in sources if has_ref(repo, ref)]
    if not found:
        raise KitError(f"archive of {name} failed (no local or origin ref of {name}); nothing deleted")
    return [archive_commit(repo, git("rev-parse", "--verify", ref, cwd=repo).strip(), f"{name}{suffix}", archive, day) for ref, suffix in found]


def restore_branch(repo: Path, branch: str, archive: Path, date: str | None = None) -> str:
    """Fetch the newest archived tip of BRANCH (of DATE, `YYYYMMDD`) into a new local branch of REPO; returns its sha."""
    if date is not None and re.fullmatch(r"\d{8}", date) is None:
        raise KitError(f"DATE must be YYYYMMDD (got {date!r})", USAGE)
    pattern = re.compile(rf"refs/archive/{date or r'\d{8}'}/{re.escape(branch)}(\.\d{{6}})?")
    refs = git("for-each-ref", "--format=%(refname)", "refs/archive", cwd=archive).split() if archive.is_dir() else []
    found = sorted(ref for ref in refs if pattern.fullmatch(ref))
    if not found:
        raise KitError(f"no archive of {branch}{f' on {date}' if date else ''} in {archive}")
    if has_ref(repo, f"refs/heads/{branch}"):
        raise KitError(f"branch {branch} already exists in {repo}; nothing restored")
    git("fetch", "-q", str(archive), f"{found[-1]}:refs/heads/{branch}", cwd=repo)
    return git("rev-parse", f"refs/heads/{branch}", cwd=repo).strip()


def archive_state(worktree: Path, primary: Path, state: str) -> tuple[Path, int]:
    """Copy the worktree's STATE folder to `<primary>/<state>/done/<name>`; returns the folder and its file count."""
    source = worktree / state
    done = primary / state / "done" / worktree.name
    if not source.is_dir():
        return done, 0
    shutil.copytree(source, done, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*SKIP))
    return done, sum(1 for path in done.rglob("*") if path.is_file())


def write_discard(primary: Path, target: Path, state: str) -> Path:
    """Write `git diff HEAD` and the untracked file list of TARGET to `<primary>/<state>/archive/<day>/<name>.diff`."""
    day = datetime.now().strftime("%Y%m%d")  # noqa: DTZ005 -- local stamp names an archive folder
    out = primary / state / "archive" / day / f"{target.name}.diff"
    diff = git("diff", "HEAD", cwd=target)
    untracked = git("ls-files", "--others", "--exclude-standard", cwd=target)
    out.parent.mkdir(parents=True, exist_ok=True)
    head = git("rev-parse", "HEAD", cwd=target).strip()
    out.write_text(f"HEAD {head}\n{diff}\nuntracked:\n{untracked}" if diff or untracked else f"HEAD {head}\nno changes\n", encoding="utf-8")
    return out
