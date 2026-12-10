"""`kit scratch rm [--apply] PATH...`: remove scratch and state paths, and nothing else.

A dry run unless `--apply`: it prints each target and its byte total (an apparent-size walk that
follows no link) and removes nothing. With `--apply` it removes with `shutil.rmtree` (folders, no
link followed) or `unlink` (files and links) and prints `removed: PATH (N bytes)`.

Allowed roots (a PATH must lie STRICTLY inside one; the root itself never goes):
  - a session scratchpad, `/tmp/claude-<uid>/*/*/scratchpad`;
  - the state folder (`state_dir` of `.kit.toml`) of this repo root and of every `<primary>-wt/*`
    worktree. This holds `done` and `dig*`, whose children are therefore allowed.

Refuses with exit 1, and removes nothing at all (every PATH is checked first) when a PATH:
  (a) does not exist (`check_exists`);
  (b) is a protected folder: a repo root, the primary checkout, a worktree, a state folder or its
      `done` folder itself (`check_not_protected`);
  (c) lies outside every root, after `..` is collapsed and its parent resolved (`check_inside_root`);
  (d) is a link whose target leaves the roots; a link that points inside goes as the link only
      (`check_link_stays_inside`);
  (e) is, or holds, a file `git ls-files` lists (`check_not_tracked`);
  (f) is empty (`check_not_empty`);
  (g) is live state of the primary checkout's state folder: BOARD.toml, ORCHESTRATOR-STATE.md,
      RULINGS-*.md, HANDBACK-*, WORK-ORDER-*, BRIEF-* and PREMISES-* files, or a folder holding one
      (`check_not_live`). Those archive through `kit wt retire`, never through this verb.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from kit_cli.cli import Verb, refuse_dash
from kit_cli.errors import KitError
from kit_cli.gitrun import git

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Sequence

    from kit_cli.config import Context

_GIT_NOT_A_REPO = 128  # `git` exit code outside any repository (a scratchpad under /tmp)
_LIVE_PATTERNS = ("BOARD.toml", "ORCHESTRATOR-STATE.md", "RULINGS-*.md", "HANDBACK-*", "WORK-ORDER-*", "BRIEF-*", "PREMISES-*")


def check_exists(target: Path) -> None:
    """Refuse a path that does not exist (a dangling link counts as existing)."""
    if not os.path.lexists(target):
        raise KitError(f"refused: {target} does not exist")


def check_not_empty(raw: str) -> None:
    """Refuse an empty PATH, which `abspath` would turn into the working directory."""
    if not raw.strip():
        raise KitError("refused: an empty path")


def check_not_live(target: Path, live_dirs: Sequence[Path]) -> None:
    """Refuse a live state file directly inside a `live_dirs` folder, or a folder holding one."""
    for live_dir in live_dirs:
        for pattern in _LIVE_PATTERNS:
            for live in live_dir.glob(pattern):
                if target == live or target in live.parents:
                    raise KitError(f"refused: {target} is, or holds, live state ({live.name}); archive it with `kit wt retire`")


def check_not_protected(target: Path, protected: Sequence[Path]) -> None:
    """Refuse a folder that is itself protected (repo roots, the state folder, its `done` folder)."""
    if target in protected:
        raise KitError(f"refused: {target} is a protected folder; only its contents may go")


def check_inside_root(target: Path, roots: Sequence[Path]) -> None:
    """Refuse a target that is not strictly inside one of the roots."""
    if not any(root in target.parents for root in roots):
        raise KitError(f"refused: {target} is not strictly inside an allowed root")


def check_link_stays_inside(target: Path, roots: Sequence[Path]) -> None:
    """Refuse a link whose resolved target leaves the roots; a link that stays inside goes as the link only."""
    if target.is_symlink():
        resolved = target.resolve()
        if not any(root == resolved or root in resolved.parents for root in roots):
            raise KitError(f"refused: link {target} points outside the allowed roots")


def check_not_tracked(target: Path, runner: Callable[[list[str], Path], str]) -> None:
    """Refuse `target` when it is, or holds, a file that `git ls-files` lists."""
    try:
        listed = runner(["ls-files", "-z", "--", f":(literal){target.name}"], target.parent)
    except subprocess.CalledProcessError as error:
        if error.returncode != _GIT_NOT_A_REPO:
            raise
        return
    if listed:
        first = listed.split("\0", 1)[0]
        raise KitError(f"refused: {target} is tracked by git ({first})")


def to_target(raw: str, cwd: Path) -> Path:
    """The path to remove: relative to CWD, `..` collapsed, the parent resolved, the last part kept as a link."""
    collapsed = Path(os.path.abspath(cwd / raw))  # noqa: PTH100 -- collapses '..' without following links
    return collapsed.parent.resolve() / collapsed.name


def plan(  # noqa: PLR0913, PLR0917 -- six distinct guard inputs, each a value the caller already has
    raw_paths: Sequence[str],
    cwd: Path,
    roots: Sequence[Path],
    protected: Sequence[Path],
    runner: Callable[[list[str], Path], str],
    live_dirs: Sequence[Path] = (),
) -> list[Path]:
    """Run every guard on every PATH; return the targets, or raise on the first refusal."""
    for raw in raw_paths:
        check_not_empty(raw)
    targets = [to_target(raw, cwd) for raw in raw_paths]
    for target in targets:
        check_exists(target)
        check_not_live(target, live_dirs)
        check_not_protected(target, protected)
        check_inside_root(target, roots)
        check_link_stays_inside(target, roots)
        check_not_tracked(target, runner)
    return targets


def tree_bytes(path: Path) -> int:
    """Apparent size of `path` and everything under it, following no link."""
    total = 0
    if path.is_symlink() or not path.is_dir():
        return path.lstat().st_size
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        for name in (*dirnames, *filenames):
            info = (Path(dirpath) / name).lstat()
            if not stat.S_ISDIR(info.st_mode):
                total += info.st_size
    return total


def remove(target: Path) -> None:
    """Remove a folder (no link followed), or unlink a file or link."""
    if target.is_dir() and not target.is_symlink():
        shutil.rmtree(target)
    else:
        target.unlink()


def default_roots(
    repo_root: Path,
    primary: Path,
    tmp_base: Path,
    state_name: Path,
) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """`(roots, protected)` for this repo root, its primary checkout, the scratch base and the state folder name."""
    wt_parent = primary.parent / f"{primary.name}-wt"
    worktrees = sorted(wt_parent.glob("*")) if wt_parent.is_dir() else []
    state_roots = [repo_root / state_name, *(wt / state_name for wt in worktrees)]
    scratch = sorted(tmp_base.glob("*/*/scratchpad"))
    roots = tuple(p.resolve() for p in (*scratch, *state_roots))
    folders = [repo_root, primary, *worktrees, *state_roots, *(f / "done" for f in state_roots)]
    return roots, tuple(p.resolve() for p in folders)


def run_targets(targets: Sequence[Path], *, apply: bool) -> list[str]:
    """Print (dry run) or remove each planned target; return the output lines."""
    lines = []
    for target in targets:
        size = tree_bytes(target)
        if apply:
            remove(target)
            lines.append(f"removed: {target} ({size} bytes)")
        else:
            lines.append(f"would remove: {target} ({size} bytes)")
    return lines


def _git(args: list[str], cwd: Path) -> str:
    """Stdout of `git ARGS` in CWD; raises CalledProcessError on a non-zero exit."""
    return git(*args, cwd=cwd)


def _primary_checkout(repo_root: Path) -> Path:
    """The primary checkout: the parent of the shared git dir."""
    common = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], repo_root).strip()
    return Path(common).parent


def run(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(*namespace.paths)
    project = ctx.project()
    state_name = project.state_dir.relative_to(project.root)
    primary = _primary_checkout(project.root)
    scratch_base = Path(f"/tmp/claude-{os.getuid()}")  # noqa: S108 -- the session scratch base, not a shared temp file
    roots, protected = default_roots(project.root, primary, scratch_base, state_name)
    targets = plan(namespace.paths, ctx.cwd, roots, protected, _git, [(primary / state_name).resolve()])
    sys.stdout.write("".join(f"{line}\n" for line in run_targets(targets, apply=namespace.apply)))
    return 0


def _setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--apply", action="store_true", help="remove; without it only print")
    parser.add_argument("paths", nargs="+", metavar="PATH")


VERBS = {"rm": Verb(summary="remove scratch and state paths (a dry run unless --apply)", setup=_setup, run=run)}
