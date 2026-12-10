"""`kit land run [--base B] BRANCH... LOG` and `kit land archive WT`: land reviewed branches on BASE through a gate.

Run from the primary checkout. Settings default from `.kit.toml`: `gate` (a command or a list run in order),
`land.pre_gate`, `land.regen`, `land.golden`, `land.root_lines` (all optional) and `state_dir`.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from kit_cli.cli import Verb, refuse_dash
from kit_cli.config import DEFAULT_STATE_DIR
from kit_cli.errors import USAGE, KitError
from kit_cli.landlib.archive import archive_state
from kit_cli.landlib.flow import land_batch, land_single
from kit_cli.landlib.gate import check_pre_gate
from kit_cli.landlib.gitops import git, refuse_linked_worktree
from kit_cli.landlib.stop import LandStopError, Opts, say

if TYPE_CHECKING:
    from kit_cli.config import Context, Project

EXIT_TABLE = """\
exit codes:
  0   landed (every rider landed, for a batch)
  1   refused: linked worktree, no worktree on BRANCH, dirty worktree, --no-gate on a merge or a batch, missing root line
  2   usage or config error (no .kit.toml, no gate, a NAME that starts with "-")
  3   merge conflict, left in progress (or a failed regen or resolve)
  4   gate red
  5   BASE moved during the gate: rerun
  6   BRANCH is not contained in origin/BASE after the push: worktree kept
  7   gate or pre-gate did not run (it exited 75, 77 or 78, or a cloud gate printed no CLOUD-RUN verdict): nothing pushed
  8   batch: at least one rider is left for a later landing
  9   a git command failed
  10  pre-gate refused
  11  an empty or marker commit is in the landing range
  12  --pre-gate differs from the configured land.pre_gate
  75, 77, 78 are the gate's own "did not run" codes; kit land run maps them to 7 and never returns them.
"""


def _pair(text: str) -> tuple[str, str]:
    path, sep, cmd = text.partition("=")
    if not sep:
        raise KitError(f"--resolve needs PATH=CMD: {text}", USAGE)
    return path, cmd


def _setup_run(parser: argparse.ArgumentParser) -> None:
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    parser.epilog = EXIT_TABLE
    parser.add_argument("--base", default="main", help="integration branch (default main)")
    parser.add_argument("--state", help="state directory name (default: state_dir of .kit.toml)")
    parser.add_argument("--gate", action="append", help="gate command, repeatable; {log} is replaced by LOG (default: gate of .kit.toml)")
    parser.add_argument("--pre-gate", action="append", help="must equal land.pre_gate when that is set (extra arguments may follow); else free-form")
    parser.add_argument("--regen", help="golden regeneration command (default: land.regen)")
    parser.add_argument("--golden", action="append", metavar="GLOB", help="golden path glob, repeatable (default: land.golden)")
    parser.add_argument(
        "--resolve", action="append", default=[], metavar="PATH=CMD", help="on a conflict in only such paths keep our side, run CMD, commit"
    )
    parser.add_argument(
        "--root-lines",
        metavar="FILE",
        help="required root lines, one per line (default: land.root_lines); each must be a message line in every branch",
    )
    parser.add_argument("--no-gate", action="store_true", help="skip the gate on a recorded tree only; refused on a merge or a batch")
    parser.add_argument("names", nargs="+", metavar="BRANCH... LOG", help="the branches to land (several = a batch), then the gate log path")


def _list(value: str | list[str] | None) -> list[str]:
    return [value] if isinstance(value, str) else [str(item) for item in value or ()]


def _options(args: argparse.Namespace, project: Project) -> Opts:
    gates = args.gate or project.commands("gate")
    if not gates:
        raise KitError("no gate: pass --gate or set `gate` in .kit.toml", USAGE)
    regen = args.regen or project.get("land.regen")
    goldens = args.golden or _list(project.get("land.golden"))
    if bool(regen) != bool(goldens):
        raise KitError("--regen and --golden (land.regen and land.golden) go together", USAGE)
    pre_gates = check_pre_gate(project.commands("land.pre_gate"), args.pre_gate or [])
    state = args.state or str(project.get("state_dir", DEFAULT_STATE_DIR))
    return Opts(args.base, state, gates, pre_gates, regen, goldens, tuple(_pair(text) for text in args.resolve), args.no_gate)


def _refuse_missing_root_lines(primary: Path, args: argparse.Namespace, project: Project, branches: list[str]) -> None:
    source = args.root_lines or project.get("land.root_lines")
    if not source:
        return
    file = primary / str(source)
    if not file.is_file():
        raise KitError(f"root lines file {file} does not exist", USAGE)
    wanted = [line.strip() for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]
    for branch in branches:
        messages = git(primary, "log", "--format=%B", f"origin/{args.base}..{branch}").stdout.splitlines()
        missing = [line for line in wanted if line not in (message.strip() for message in messages)]
        if missing:
            raise KitError(f"{branch} lacks root lines: {missing}")


def _run(args: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(*args.names, args.base)
    *branches, log = args.names
    if not branches:
        raise KitError("the following arguments are required: LOG after the BRANCH names", USAGE)
    primary = ctx.toplevel()
    project = ctx.project()
    opts = _options(args, project)
    refuse_linked_worktree(primary)
    git(primary, "fetch", "-q", "origin")
    _refuse_missing_root_lines(primary, args, project, branches)
    logfile = Path(log).resolve()
    try:
        if len(branches) == 1:
            land_single(opts, primary, branches[0], logfile)
            return 0
        return land_batch(opts, primary, branches, logfile)
    except LandStopError as stopped:
        say(f"STOP {stopped.code}: {stopped}")
        return stopped.code


def _setup_archive(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--state", help="state directory name (default: state_dir of .kit.toml)")
    parser.add_argument("wt", metavar="WT", help="the worktree whose state directory is copied to <primary>/<state>/done/<name>")


def _archive(args: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(args.wt)
    primary = ctx.toplevel()
    state = args.state or str(ctx.project().get("state_dir", DEFAULT_STATE_DIR))
    refuse_linked_worktree(primary)
    done, count = archive_state(Path(args.wt).resolve(), primary, state)
    sys.stdout.write(f"archived {count} files to {done}\n")
    return 0


VERBS = {
    "run": Verb("land reviewed branches on BASE through the gate (exit codes in --help)", _setup_run, _run),
    "archive": Verb("copy a worktree's state directory to <primary>/<state>/done/<name>", _setup_archive, _archive),
}
