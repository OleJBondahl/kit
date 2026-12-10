"""`kit git show PATH [REF] [OUT]` and `kit git contains SHA [REF]`: read-only questions about a ref of the repo at the working directory.

Nothing is fetched, so a stale origin/main may give an old answer; `show` says so on stderr.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from kit_cli import gitrun
from kit_cli.cli import Verb, refuse_dash
from kit_cli.config import DEFAULT_STATE_DIR, PROJECT_FILE
from kit_cli.errors import USAGE, KitError

if TYPE_CHECKING:
    import argparse

    from kit_cli.config import Context

DEFAULT_REF = "origin/main"
STALE_SECONDS = 600
ABSENT = 1


def _fetch_age(cwd: Path) -> float | None:
    """Seconds since the last fetch of the repo of CWD (its FETCH_HEAD), or None when it never fetched."""
    common = Path(gitrun.git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=cwd).strip())
    marker = common / "FETCH_HEAD"
    return time.time() - marker.stat().st_mtime if marker.exists() else None


def _stale_note(ref: str, cwd: Path) -> str:
    """A note line when REF is origin/main and its last fetch is over 10 minutes old, else an empty text."""
    if ref != DEFAULT_REF:
        return ""
    age = _fetch_age(cwd)
    if age is None:
        return f"note: {ref} was never fetched here; run `git fetch` for a current answer\n"
    if age > STALE_SECONDS:
        return f"note: {ref} was fetched {age / 60:.0f} min ago; run `git fetch` for a current answer\n"
    return ""


def _scratch(ctx: Context) -> Path:
    """The project's state directory, or the default one when the repo has no `.kit.toml`."""
    top = ctx.toplevel()
    return (ctx.project().state_dir if (top / PROJECT_FILE).is_file() else top / DEFAULT_STATE_DIR).resolve()


def _out_path(ctx: Context, out: str) -> Path:
    """OUT, relative to the repo top, inside the state directory; a path outside it is refused."""
    scratch = _scratch(ctx)
    target = (ctx.toplevel() / out).resolve()
    if not target.is_relative_to(scratch):
        msg = f"OUT {out} leaves the scratch directory {scratch}"
        raise KitError(msg, USAGE)
    return target


def _blob(ref: str, path: str, cwd: Path) -> subprocess.CompletedProcess[bytes]:
    """`git show REF:PATH` as bytes, so a binary file is written exactly."""
    return subprocess.run(["git", "show", f"{ref}:{path}"], cwd=cwd, capture_output=True, check=False)


def _show(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(*(name for name in (namespace.path, namespace.ref, namespace.out) if name is not None))
    resolved = gitrun.run(["git", "rev-parse", "--verify", "--quiet", f"{namespace.ref}^{{commit}}"], ctx.cwd)
    if resolved.returncode != 0:
        msg = f"show: {namespace.ref} is not a commit of this repo; fetch it, or check the name"
        raise KitError(msg, USAGE)
    sys.stderr.write(_stale_note(namespace.ref, ctx.cwd))
    done = _blob(namespace.ref, namespace.path, ctx.cwd)
    if done.returncode != 0:
        sys.stdout.write("absent\n")
        return ABSENT
    if namespace.out is None:
        sys.stdout.buffer.write(done.stdout)
        return 0
    target = _out_path(ctx, namespace.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(done.stdout)
    sys.stdout.write(f"{target}\n")
    return 0


def _contains(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(namespace.sha, namespace.ref)
    done = gitrun.run(["git", "merge-base", "--is-ancestor", namespace.sha, namespace.ref], ctx.cwd)
    if done.returncode > 1:
        raise KitError(done.stderr.strip(), USAGE)
    sys.stdout.write("contained\n" if done.returncode == 0 else "not contained\n")
    return done.returncode


def _setup_show(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("path", help="the file as the repo names it, e.g. scripts/x.py")
    parser.add_argument("ref", nargs="?", default=DEFAULT_REF, help=f"a commit (default {DEFAULT_REF})")
    parser.add_argument("out", nargs="?", help="write the file here, inside the state directory, instead of stdout")
    parser.epilog = (
        "exit codes: 0 the file was printed or written; 1 absent (REF has no such path; prints `absent`); "
        "2 REF is not a commit, OUT leaves the state directory, or a NAME starts with `-`. Nothing is fetched."
    )


def _setup_contains(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("sha", help="the commit to look for")
    parser.add_argument("ref", nargs="?", default=DEFAULT_REF, help=f"the ref to search (default {DEFAULT_REF})")
    parser.epilog = "exit codes: 0 contained (SHA is an ancestor of REF); 1 not contained; 2 SHA or REF is not a valid name. Nothing is fetched."


VERBS = {
    "show": Verb("print a file at a ref (origin/main by default), or write it under the state directory", _setup_show, _show),
    "contains": Verb("say whether a commit is an ancestor of a ref (origin/main by default)", _setup_contains, _contains),
}
