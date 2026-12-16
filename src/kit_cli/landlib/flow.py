"""The landing flows: one branch, or a batch of riders gated once."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from kit_cli.errors import KitError
from kit_cli.landlib.archive import archive_state, remove_landed
from kit_cli.landlib.gate import gate_tree, run_pre_gate
from kit_cli.landlib.gitops import checkout_on, git, is_ancestor, pull_base, refuse_empty_commits, worktree_for_branch
from kit_cli.landlib.merge import merge_base_in, merge_riders
from kit_cli.landlib.stop import Opts, say, stop

if TYPE_CHECKING:
    from pathlib import Path


RED = 4


def refuse_dirty(wt: Path) -> None:
    if git(wt, "status", "--porcelain").stdout.strip():
        stop(1, f"worktree {wt.name} is dirty: commit or report first")


def announce(opts: Opts, primary: Path, wt: Path, branch: str, landed: str) -> None:
    done, n_files = archive_state(wt, primary, opts.state)
    remove_landed(primary, wt, branch, f"origin/{opts.base}")
    say(f"LANDED {branch} as {opts.base} {landed}; archived {n_files} files to {done}; worktree + branch removed")


def land_single(opts: Opts, primary: Path, branch: str, log: Path) -> None:
    """Land one branch: merge BASE in, gate, push, pull, archive, clean up."""
    wt = worktree_for_branch(primary, branch)
    refuse_dirty(wt)
    git(wt, "fetch", "-q", "origin")
    base_ref = f"origin/{opts.base}"
    refuse_empty_commits(wt, base_ref, branch)
    merged_base = not is_ancestor(wt, base_ref, "HEAD")
    if merged_base:
        merge_base_in(opts, wt, base_ref, branch)
    if opts.no_gate and merged_base:
        stop(1, f"--no-gate refused: {opts.base} was merged in, the merge needs a gate")
    run_pre_gate(opts, wt)
    gate_tree(opts, primary, wt, log)
    git(wt, "fetch", "-q", "origin")
    if not is_ancestor(wt, base_ref, "HEAD"):
        stop(5, f"{opts.base} moved during the gate; rerun to merge it and gate again")
    tip = git(wt, "rev-parse", "--short=8", "HEAD").stdout.strip()
    git(wt, "push", "-q", "origin", branch)
    git(wt, "push", "-q", "origin", f"{branch}:{opts.base}")
    announce(opts, primary, wt, branch, f"{tip}; {pull_base(primary, opts.base)}")


def push_batch(opts: Opts, primary: Path, lwt: Path, riders: dict[str, Path]) -> None:
    """Push the landing tree to BASE, then archive and remove each rider."""
    git(lwt, "fetch", "-q", "origin")
    if not is_ancestor(lwt, f"origin/{opts.base}", "HEAD"):
        stop(5, f"{opts.base} moved during the gate; rerun to merge it and gate again")
    tip = git(lwt, "rev-parse", "--short=8", "HEAD").stdout.strip()
    git(lwt, "push", "-q", "origin", f"HEAD:{opts.base}")
    pulled = pull_base(primary, opts.base)
    for branch, wt in riders.items():
        announce(opts, primary, wt, branch, f"{tip}; {pulled}")


def batch_gate(opts: Opts, primary: Path, lwt: Path, log: Path) -> bool:
    """Gate the merged tree: True green; False red; any other stop (not run) propagates."""
    try:
        gate_tree(opts, primary, lwt, log)
    except KitError as stopped:
        if stopped.code != RED:
            raise
        return False
    return True


def land_batch(opts: Opts, primary: Path, branches: list[str], log: Path) -> int:
    """Merge the riders into one landing branch, gate once, push all; else land them one by one.

    Returns 0 when every rider landed, else 8. Nothing is pushed on a red batch gate.
    """
    if opts.no_gate:
        stop(1, "--no-gate refused: a batch merges riders, the merge needs a gate")
    riders = {branch: worktree_for_branch(primary, branch) for branch in branches}
    for wt in riders.values():
        refuse_dirty(wt)
    git(primary, "fetch", "-q", "origin")
    for branch in branches:
        refuse_empty_commits(primary, f"origin/{opts.base}", branch)
    lbranch = f"land-batch-{os.getpid()}"
    lwt = primary.parent / f"{primary.name}-wt" / lbranch
    git(primary, "worktree", "add", "-q", "-b", lbranch, str(lwt), f"origin/{opts.base}")
    try:
        merged = merge_riders(opts, lwt, branches)
        run_pre_gate(opts, lwt)
        if merged and batch_gate(opts, primary, lwt, log):
            push_batch(opts, primary, lwt, {branch: riders[branch] for branch in merged})
            merged = []
    finally:
        git(primary, "worktree", "remove", "--force", str(lwt), check=False)
        git(primary, "branch", "-D", lbranch, check=False)
    for branch in merged if len(merged) > 1 else []:  # a red batch of several: one at a time; a red lone rider is the same tree
        try:
            land_single(opts, primary, branch, log.with_name(f"{log.stem}-{riders[branch].name}{log.suffix}"))
        except KitError as stopped:
            say(f"(rider {branch} did not land: exit {stopped.code})")
    left = [branch for branch in branches if checkout_on(primary, branch) is not None]
    say(f"BATCH {len(branches) - len(left)}/{len(branches)} landed; left: {left or 'none'}")
    return 8 if left else 0
