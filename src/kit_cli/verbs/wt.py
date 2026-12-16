"""`kit wt`: work worktrees beside the repo as `<repo>-wt/NAME`: add, retire, take, sync, pick, restore."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from kit_cli.cli import Verb, refuse_dash
from kit_cli.config import Project, load_project, toplevel
from kit_cli.errors import USAGE, KitError
from kit_cli.wtlib import archive, create, gitverbs, retire
from kit_cli.wtlib.guards import check_name, primary_of, state_name

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

    from kit_cli.config import Context


def _project_at(ctx: Context, repo: str | None) -> tuple[Path, Project]:
    """The git toplevel of REPO (default: the working directory) and its `.kit.toml`."""
    path = ctx.cwd / repo if repo else ctx.cwd
    top = toplevel(path) if path.is_dir() else None
    if top is None:
        raise KitError(f"{path} is not inside a git repository", USAGE)
    return top, load_project(top)


def _setup_add(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("words", nargs="+", metavar="[AREA] NAME", help="NAME; AREA first only when `wt.branch` in .kit.toml has {area}")
    where = parser.add_mutually_exclusive_group()
    where.add_argument(
        "--base", default="origin/main", help="commit to branch from (default origin/main); the local `main` must be clean and equal origin/main"
    )
    where.add_argument("--at", metavar="REV", help="a detached, read-only scratch worktree `scratch-NAME` at REV: no branch, no push")
    parser.add_argument("--push", action="store_true", help="push the new branch to origin with upstream (default: no push, or `wt.push = true`)")
    parser.add_argument("--repo", metavar="PATH", help="another clone (a path); default is the working directory")
    parser.description = (
        "Add a worktree `<repo>-wt/NAME` on branch `wt.branch` (default NAME), pushed with upstream only with --push or `wt.push = true`. "
        "Refuses inside a worktree. No fetch is run: origin/main is as last fetched."
    )


def _run_add(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(*namespace.words)
    top, project = _project_at(ctx, namespace.repo)
    template = str(project.get("wt.branch", create.DEFAULT_TEMPLATE))
    area, name = (namespace.words[0], namespace.words[1]) if len(namespace.words) == 2 else (None, namespace.words[0])  # noqa: PLR2004 -- AREA NAME
    state = state_name(top, project.state_dir)
    push = project.get("wt.push", False)
    if not isinstance(push, bool):
        raise KitError("wt.push must be true or false", USAGE)
    if namespace.at:
        if namespace.push:
            raise KitError("--at pushes nothing: drop --push", USAGE)
        if area is not None and "{area}" not in template:
            raise KitError(f"wt.branch is {template!r}: it has no {{area}}, give NAME only", USAGE)
        check_name("NAME", name)
        target = create.add_scratch(top, name, namespace.at, state)
    else:
        branch = create.branch_name(template, area, name)
        target = create.add(top, branch, name, namespace.base, state)
        if namespace.push or push:
            create.push_upstream(target, branch)
    sys.stdout.write(f"path: {target}\n")
    return 0


def _setup_retire(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("words", nargs="+", metavar="NAME | REPO BRANCH", help="NAME of a worktree; with --branch, REPO (a path) and BRANCH")
    parser.add_argument("--branch", action="store_true", help="delete BRANCH of REPO only when merged and on no worktree; needs no .kit.toml")
    parser.add_argument(
        "--discard",
        action="store_true",
        help="remove a dirty worktree too, after its diff is written (live and landed checks stay); with --branch: an unmerged BRANCH, bundled first",
    )
    parser.add_argument(
        "--reason", metavar="TEXT", help="with --discard: why unlanded work goes (required for it; bundled first, goes into the archive log)"
    )
    parser.add_argument("--remote", action="store_true", help="also delete origin/BRANCH, only when origin/main contains it")
    parser.add_argument(
        "--dry-run", action="store_true", help="print what would be removed and archived, change nothing; every refusal still applies"
    )


def _run_retire(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(*namespace.words)
    if namespace.branch:
        if len(namespace.words) != 2 or (namespace.reason is not None and not namespace.discard):  # noqa: PLR2004 -- REPO BRANCH
            raise KitError("usage: kit wt retire --branch REPO BRANCH [--remote] [--discard --reason TEXT]", USAGE)
        top = toplevel(ctx.cwd / namespace.words[0])
        if top is None:
            raise KitError(f"{namespace.words[0]} is not inside a git repository", USAGE)
        done = retire.retire_branch(
            primary_of(top),
            namespace.words[1],
            remote=namespace.remote,
            dry_run=namespace.dry_run,
            discard=namespace.discard,
            reason=namespace.reason,
        )
        sys.stdout.write(done + "\n")
        return 0
    if len(namespace.words) != 1 or (namespace.reason is not None and not namespace.discard):
        raise KitError("usage: kit wt retire NAME [--discard [--reason TEXT]] [--remote]", USAGE)
    _top, project = _project_at(ctx, None)
    line = retire.retire(
        ctx.cwd, project, namespace.words[0], discard=namespace.discard, remote=namespace.remote, dry_run=namespace.dry_run, reason=namespace.reason
    )
    sys.stdout.write(f"{'would retire' if namespace.dry_run else 'retired'} {namespace.words[0]}: {line}\n")
    return 0


def _setup_take(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("ref", help="the commit to take from")
    parser.add_argument("paths", nargs="+", metavar="PATH")


def _run_take(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(namespace.ref, *namespace.paths)
    ctx.project()
    sys.stdout.write(gitverbs.take(ctx.cwd, namespace.ref, namespace.paths))
    return 0


def _setup_sync(parser: argparse.ArgumentParser) -> None:
    parser.description = "Fetch and merge origin/main into this work worktree (a conflict lists its files, exit 3)."


def _run_sync(namespace: argparse.Namespace, ctx: Context) -> int:  # noqa: ARG001 -- the verb has no arguments
    ctx.project()
    sys.stdout.write(gitverbs.sync(ctx.cwd))
    return 0


def _setup_pick(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("revs", nargs="+", metavar="REV", help="a sha or A..B; no merge commits")


def _run_pick(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(*namespace.revs)
    ctx.project()
    sys.stdout.write(gitverbs.pick(ctx.cwd, namespace.revs))
    return 0


def _setup_restore(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("paths", nargs="+", metavar="PATH")


def _run_restore(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(*namespace.paths)
    ctx.project()
    sys.stdout.write(gitverbs.restore(ctx.cwd, namespace.paths))
    return 0


def _setup_restore_archive(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("repo", metavar="REPO", help="a path inside the repo whose `<state>/archive.git` holds the archive")
    parser.add_argument("branch", metavar="BRANCH")
    parser.add_argument("date", nargs="?", metavar="DATE", help="YYYYMMDD of the archive; default the most recent")


def _run_restore_archive(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(namespace.repo, namespace.branch, *([namespace.date] if namespace.date else []))
    top, project = _project_at(ctx, namespace.repo)
    primary = primary_of(top)
    store = primary / state_name(project.root, project.state_dir) / "archive.git"
    sha = archive.restore_branch(primary, namespace.branch, store, namespace.date)
    sys.stdout.write(f"restored {namespace.branch} at {sha} from {store}\n")
    return 0


VERBS: dict[str, Verb] = {
    "add": Verb("a worktree on its own branch beside the repo, or a scratch one at REV", _setup_add, _run_add),
    "retire": Verb("archive, then remove a worktree and its branch; or delete one merged branch", _setup_retire, _run_retire),
    "restore-archive": Verb("restore an archived branch tip (written by retire) as a local branch", _setup_restore_archive, _run_restore_archive),
    "take": Verb("take PATHs from REF into this work worktree", _setup_take, _run_take),
    "sync": Verb("fetch and merge origin/main into this work worktree", _setup_sync, _run_sync),
    "pick": Verb("cherry-pick REVs in this work worktree", _setup_pick, _run_pick),
    "restore": Verb("discard uncommitted edits to PATHs in this work worktree", _setup_restore, _run_restore),
}
