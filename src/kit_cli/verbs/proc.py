"""`kit proc stop [--tree] [--check] [--force-after N] PID...`: stop our own processes, by PID only.

SIGTERM each PID, wait up to 3 s, and print the survivors. `--check` sends only signal 0 and
reports alive or gone. `--tree` adds every descendant of each PID. `--force-after N` sends SIGKILL
to the survivors after N seconds; it is the only way this verb sends SIGKILL.

Refused, with exit 1 and nothing signalled, when:
  (a) an argument is not a decimal PID (a name, a pattern, `-9`, `-KILL`): pass PIDs only;
  (b) a PID is <= 1;
  (c) a PID is this process or one of its ancestors (own shell and parent chain);
  (d) a PID's real uid is not ours;
  (e) a PID's cwd is unreadable or outside the allowed root: the parent of the git toplevel,
      or the parent of the cwd when it is not inside a repository (the clones and their worktrees);
  (f) `--force-after N` has N < 5.
With `--tree`, (b) to (e) apply to every resulting PID before any signal is sent, so one refusal
refuses the whole call. A PID that is not running is reported as gone and needs no guard; (e) also
skips a PID that is exiting, which has released its cwd but is not yet a zombie.
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from kit_cli.cli import Verb
from kit_cli.config import toplevel
from kit_cli.errors import REFUSED, KitError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from kit_cli.config import Context

PROC = Path("/proc")
_MIN_PID = 2  # PID 1 and below are never ours to stop
_MIN_FORCE_AFTER = 5
PF_EXITING = 0x4  # include/linux/sched.h: set in the stat flags before an exiting process releases its cwd
_GRACE_SECONDS = 3.0
_POLL_SECONDS = 0.1
_KILL_SETTLE_SECONDS = 2.0


class Options(NamedTuple):
    """The parsed command line."""

    pids: tuple[int, ...]
    tree: bool
    check: bool
    force_after: int | None


def _decimal(arg: str) -> bool:
    return arg.isascii() and arg.isdecimal()


def _whole_seconds(value: str) -> int:
    if not _decimal(value):
        msg = f"needs a whole number of seconds, got {value!r}"
        raise argparse.ArgumentTypeError(msg)
    return int(value)


def _pids(args: Sequence[str]) -> tuple[int, ...]:
    for arg in args:
        if not _decimal(arg):
            msg = f"refused: {arg!r} is not a PID; pass PIDs only (no names, patterns or signal flags)"
            raise KitError(msg)
    return tuple(int(arg) for arg in args)


def check_force_after(force_after: int | None) -> None:
    """Refuse a `--force-after` below the minimum: SIGKILL only comes after a real wait."""
    if force_after is not None and force_after < _MIN_FORCE_AFTER:
        msg = f"refused: --force-after {force_after} is below {_MIN_FORCE_AFTER} seconds"
        raise KitError(msg)


def check_pid_floor(pids: Sequence[int]) -> None:
    """Refuse PID 1 and below (init, the kernel's process group, `kill -1` style broadcasts)."""
    for pid in pids:
        if pid < _MIN_PID:
            msg = f"refused: PID {pid} is never stopped"
            raise KitError(msg)


def _stat_fields(pid: int, proc: Path) -> list[str] | None:
    """The fields of `/proc/PID/stat` after the command name: `[state, ppid, ...]`."""
    try:
        text = (proc / str(pid) / "stat").read_text(encoding="utf-8")
    except OSError:
        return None
    return text.rpartition(")")[2].split()


def _parent(pid: int, proc: Path) -> int | None:
    fields = _stat_fields(pid, proc)
    if fields is None or len(fields) < 2:  # noqa: PLR2004 -- state and ppid are the first two fields
        return None
    return int(fields[1])


def ancestors(pid: int, proc: Path) -> set[int]:
    """Every ancestor of `pid`, read from the ppid chain in `proc`."""
    found: set[int] = set()
    parent = _parent(pid, proc)
    while parent is not None and parent > 0 and parent not in found:
        found.add(parent)
        parent = _parent(parent, proc)
    return found


def check_not_self(pids: Sequence[int], own_pid: int, proc: Path) -> None:
    """Refuse this process's own PID and every ancestor of it."""
    protected = {own_pid, *ancestors(own_pid, proc)}
    for pid in pids:
        if pid in protected:
            msg = f"refused: PID {pid} is this process or one of its ancestors"
            raise KitError(msg)


def _real_uid(pid: int, proc: Path) -> int | None:
    """The real uid of `pid`; None when it exited meanwhile."""
    try:
        for line in (proc / str(pid) / "status").read_text(encoding="utf-8").splitlines():
            if line.startswith("Uid:"):
                return int(line.split()[1])
    except OSError:
        if not is_alive(pid, proc):
            return None
    msg = f"refused: cannot read the owner of PID {pid}"
    raise KitError(msg)


def check_same_uid(pids: Sequence[int], proc: Path, uid: int) -> None:
    """Refuse a PID whose real uid is not ours; skip one that exited."""
    for pid in pids:
        owner = _real_uid(pid, proc)
        if owner is not None and owner != uid:
            msg = f"refused: PID {pid} belongs to another user"
            raise KitError(msg)


def _inside(path: Path, roots: Sequence[Path]) -> bool:
    resolved = path.resolve()
    return any(resolved.is_relative_to(root.resolve()) for root in roots)


def check_in_roots(pids: Sequence[int], proc: Path, roots: Sequence[Path]) -> None:
    """Refuse a live PID with an unreadable cwd, or a cwd outside every root; skip one that exited or is exiting."""
    for pid in pids:
        try:
            cwd = (proc / str(pid) / "cwd").readlink()
        except OSError as error:
            if _is_exiting(pid, proc) or not is_alive(pid, proc):  # this order: a reaped PID is not alive
                continue
            msg = f"refused: cannot read the cwd of PID {pid}"
            raise KitError(msg) from error
        if not _inside(cwd, roots):
            msg = f"refused: PID {pid} has cwd {cwd}, outside {', '.join(str(r) for r in roots)}"
            raise KitError(msg)


def is_alive(pid: int, proc: Path) -> bool:
    """True when `pid` runs: signal 0 succeeds and it is not a zombie."""
    fields = _stat_fields(pid, proc)
    if not fields or fields[0] == "Z":
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # another user's live process
        return True
    return True


def _is_exiting(pid: int, proc: Path) -> bool:
    """True when the kernel is tearing `pid` down; False when its stat is gone."""
    fields = _stat_fields(pid, proc)
    return fields is not None and bool(int(fields[6]) & PF_EXITING)


def descendants(pids: Sequence[int], proc: Path) -> list[int]:
    """`pids` plus every descendant, in discovery order, from the ppid of each `proc/*/stat`."""
    children: dict[int, list[int]] = {}
    for entry in sorted(proc.iterdir(), key=lambda p: p.name):
        if _decimal(entry.name) and (parent := _parent(int(entry.name), proc)) is not None:
            children.setdefault(parent, []).append(int(entry.name))
    found = dict.fromkeys(pids)
    queue = list(pids)
    while queue:
        for child in children.get(queue.pop(0), []):
            if child not in found:
                found[child] = None
                queue.append(child)
    return list(found)


def plan(options: Options, proc: Path, roots: Sequence[Path], own_pid: int, uid: int) -> tuple[list[int], list[int]]:
    """Run every guard; return `(targets, gone)`, or raise `KitError` (exit 1)."""
    check_force_after(options.force_after)
    check_pid_floor(options.pids)
    live = [pid for pid in options.pids if is_alive(pid, proc)]
    gone = [pid for pid in options.pids if pid not in live]
    targets = descendants(live, proc) if options.tree else live
    check_not_self(targets, own_pid, proc)
    check_same_uid(targets, proc, uid)
    check_in_roots(targets, proc, roots)
    return targets, gone


def _signal(pids: Sequence[int], sig: int) -> None:
    for pid in pids:
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            continue


def _wait_until_gone(pids: Sequence[int], proc: Path, seconds: float) -> list[int]:
    deadline = time.monotonic() + seconds
    alive: list[int] = [pid for pid in pids if is_alive(pid, proc)]
    while alive and time.monotonic() < deadline:
        time.sleep(_POLL_SECONDS)
        alive = [pid for pid in alive if is_alive(pid, proc)]
    return alive


def stop(targets: Sequence[int], proc: Path, force_after: int | None) -> list[int]:
    """SIGTERM `targets`, wait; after `force_after` seconds SIGKILL the survivors. Returns survivors."""
    _signal(targets, signal.SIGTERM)
    survivors = _wait_until_gone(targets, proc, _GRACE_SECONDS)
    if survivors and force_after is not None:
        survivors = _wait_until_gone(survivors, proc, force_after - _GRACE_SECONDS)
        _signal(survivors, signal.SIGKILL)
        survivors = _wait_until_gone(survivors, proc, _KILL_SETTLE_SECONDS)
    return survivors


def _join(pids: Sequence[int]) -> str:
    return " ".join(str(pid) for pid in pids)


def _allowed_root(cwd: Path) -> Path:
    """The parent of the git toplevel, or of `cwd` outside a repository: where the clones and their worktrees sit."""
    return (toplevel(cwd) or cwd).parent


def _run(namespace: argparse.Namespace, ctx: Context) -> int:
    options = Options(_pids(namespace.pids), namespace.tree, namespace.check, namespace.force_after)
    targets, gone = plan(options, PROC, (_allowed_root(ctx.cwd),), os.getpid(), os.getuid())
    if options.check:
        for pid in [*targets, *gone]:
            sys.stdout.write(f"{pid} {'alive' if is_alive(pid, PROC) else 'gone'}\n")
        return 0
    survivors = stop(targets, PROC, options.force_after)
    if survivors:
        sys.stdout.write(f"still running: {_join(survivors)}\n")
        return REFUSED
    sys.stdout.write(f"stopped: {_join([*targets, *gone])}\n")
    return 0


def _setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("pids", nargs="+", metavar="PID", help="process IDs to stop; names and patterns are refused")
    parser.add_argument("--tree", action="store_true", help="also stop every descendant of each PID")
    parser.add_argument("--check", action="store_true", help="send signal 0 only and report alive or gone")
    parser.add_argument("--force-after", type=_whole_seconds, metavar="N", help="SIGKILL the survivors after N seconds (N >= 5)")


VERBS = {"stop": Verb("stop our own processes, by PID only", _setup, _run)}
