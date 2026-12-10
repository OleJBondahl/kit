"""Merging BASE into a branch, or a rider into the landing tree; conflicts of goldens or listed paths are resolved."""

from __future__ import annotations

import fnmatch
import shlex
import subprocess
from typing import TYPE_CHECKING

from kit_cli.landlib.gitops import git
from kit_cli.landlib.stop import Opts, say, stop

if TYPE_CHECKING:
    from pathlib import Path


def is_golden(path: str, globs: list[str]) -> bool:
    """True when PATH matches a golden glob (fnmatch over the POSIX path; `*` crosses `/`)."""
    return any(fnmatch.fnmatchcase(path, glob) for glob in globs)


def moved_goldens(wt: Path, base_ref: str, globs: list[str]) -> set[str]:
    """Goldens that differ from BASE_REF in the working tree (staged or not)."""
    return {name for name in git(wt, "diff", "--name-only", base_ref).stdout.split() if is_golden(name, globs)}


def regen_goldens(opts: Opts, wt: Path, base_ref: str, files: list[str]) -> None:
    """Resolve a conflict made only of goldens: take BASE's side, regenerate, commit the merge.

    Exit 3 (merge left in progress) when the regen fails, touches a non-golden file, or a
    golden moved that neither the branch nor BASE moved since their merge base.
    """
    for name in files:
        shown = git(wt, "show", f"{base_ref}:{name}", check=False)
        if shown.returncode != 0:
            stop(3, f"golden {name} is missing on {base_ref}; resolve by hand")
        (wt / name).write_text(shown.stdout, encoding="utf-8")
    git(wt, "add", "--", *files)
    done = subprocess.run(shlex.split(opts.regen or ""), cwd=wt, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        stop(3, f"regen failed (exit {done.returncode}): {(done.stderr.strip() or done.stdout.strip())[-300:]}")
    dirty = git(wt, "ls-files", "-m", "-o", "--exclude-standard").stdout.split()
    stray = [name for name in dirty if not is_golden(name, opts.goldens)]
    if stray:
        stop(3, f"regen changed non-golden files {stray}; resolve by hand")
    if dirty:
        git(wt, "add", "--", *dirty)
    fork = git(wt, "merge-base", "HEAD", base_ref).stdout.strip()
    allowed: set[str] = set()
    for side in ("HEAD", base_ref):
        allowed |= {name for name in git(wt, "diff", "--name-only", fork, side).stdout.split() if is_golden(name, opts.goldens)}
    unexpected = sorted(moved_goldens(wt, base_ref, opts.goldens) - allowed)
    if unexpected:
        stop(3, f"regen moved goldens neither side changed: {unexpected}; resolve by hand")
    git(wt, "commit", "-q", "-m", "merge fix: goldens regenerated")


def resolve_listed(opts: Opts, wt: Path, branch: str, files: list[str]) -> str | None:
    """Resolve a conflict made only of --resolve paths; None when resolved, else the reason.

    On a failing CMD the merge is aborted. A conflict with any other path is left untouched.
    """
    cmds = dict(opts.resolves)
    if not files or not all(name in cmds for name in files):
        return "not all conflicted paths are --resolve paths"
    git(wt, "checkout", "--ours", "--", *files)
    for name in files:
        done = subprocess.run(cmds[name], shell=True, cwd=wt, capture_output=True, text=True, check=False)  # noqa: S602 -- the command is the caller's own, given by --resolve
        if done.returncode != 0:
            git(wt, "merge", "--abort")
            return f"--resolve command {cmds[name]!r} failed (exit {done.returncode})"
    git(wt, "add", "--", *files)
    git(wt, "commit", "-q", "--no-edit")
    say(f"RESOLVED {branch}: {files}")
    return None


def merge_base_in(opts: Opts, wt: Path, base_ref: str, branch: str) -> None:
    """Merge BASE into the branch; a conflict of goldens only is regenerated, else exit 3."""
    if git(wt, "merge", "--no-edit", base_ref, check=False).returncode == 0:
        return
    files = git(wt, "diff", "--name-only", "--diff-filter=U").stdout.split()
    if opts.resolves:
        why = resolve_listed(opts, wt, branch, files)
        if why is None:
            return
        if "failed" in why:
            stop(3, f"merge conflict in {files}; {why}")
    if opts.regen and opts.goldens and files and all(is_golden(name, opts.goldens) for name in files):
        regen_goldens(opts, wt, base_ref, files)
        say(f"GOLDEN-CONFLICT regenerated {files}")
        return
    stop(3, f"merge conflict in {files}; resolve, commit, rerun")


def merge_riders(opts: Opts, lwt: Path, branches: list[str]) -> list[str]:
    """Merge each rider into the landing worktree in order; return the ones that merged.

    A rider whose merge conflicts is aborted and dropped; it lands alone later.
    """
    merged = []
    for branch in branches:
        if git(lwt, "merge", "--no-ff", "--no-edit", branch, check=False).returncode == 0:
            merged.append(branch)
            continue
        files = git(lwt, "diff", "--name-only", "--diff-filter=U").stdout.split()
        if opts.resolves:
            why = resolve_listed(opts, lwt, branch, files)
            if why is None:
                merged.append(branch)
                continue
            if "failed" in why:
                say(f"DROPPED {branch}: merge conflict in {files}; {why}; it lands alone")
                continue
        git(lwt, "merge", "--abort")
        say(f"DROPPED {branch}: merge conflict in {files}; it lands alone")
    return merged
