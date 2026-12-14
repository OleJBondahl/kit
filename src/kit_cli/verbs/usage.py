"""`kit usage plan [--since 24h] [--reading N] [--json]` and `kit usage jobs [--since 24h] [--project NAME] [--sessions] [--json]`.

`plan` is the plan % estimated from transcript tokens at API prices; `jobs` is one row of tokens, USD and time per subagent job and workflow run.

`--reading N` records the % the owner reads now as an anchor (`usage-anchors.toml` in the state directory); k (plan % per USD)
is the least-squares fit through the origin of the pct step per USD between consecutive anchors. Every project folder under the
transcripts root counts (the plan is account-wide). Parsed rows are cached per file in `usage-cache.json`, keyed on (size, mtime).
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kit_cli.cli import Verb, refuse_dash
from kit_cli.errors import USAGE, KitError
from kit_cli.usagelib import jobs, plan
from kit_cli.usagelib.scan import scan

if TYPE_CHECKING:
    import argparse

    from kit_cli.config import Context

ROOT = Path.home() / ".claude" / "projects"
LABELS = ("1h", "6h", "24h")


def _state_dir(args: argparse.Namespace, ctx: Context) -> Path:
    if args.state:
        return Path(args.state)
    try:
        return ctx.project().state_dir
    except KitError as error:
        raise KitError(f"{error}; or pass --state DIR", USAGE) from error


def _plan_setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--since", default="24h", help="window to report, Nh or Nd (default 24h)")
    parser.add_argument("--reading", type=float, help="the plan %% the owner reads now; recorded as an anchor to calibrate k")
    parser.add_argument("--json", action="store_true", help="print k, k_source, plan_now, windows and one [epoch, project, usd] row per message")
    parser.add_argument("--state", help="the folder of usage-anchors.toml and usage-cache.json (default: the repo's state_dir)")
    parser.add_argument("--root", type=Path, default=ROOT, help="the transcripts folder (default ~/.claude/projects)")


def _plan_run(args: argparse.Namespace, ctx: Context) -> int:
    span = plan.span_of(args.since)
    state, now = _state_dir(args, ctx), datetime.now(UTC)
    anchors = plan.load_anchors(state / "usage-anchors.toml")
    first = min([datetime.fromisoformat(a["time"]) for a in anchors] + [now - span])
    rows = scan(args.root, first.timestamp(), state / "usage-cache.json")
    if args.reading is not None:
        plan.add_anchor(state / "usage-anchors.toml", now, args.reading)
        anchors = plan.load_anchors(state / "usage-anchors.toml")
    summary = plan.summarize(rows, anchors, now, span)
    if args.json:
        summary["windows"] = [{"label": label, **w} for label, w in zip((*LABELS, args.since), summary["windows"], strict=True)]
        sys.stdout.write(json.dumps(summary) + "\n")
    else:
        sys.stdout.write("\n".join(plan.report(summary, span)) + "\n")
    return 0


COLUMNS = (
    "start",
    "project",
    "session",
    "type",
    "description",
    "model",
    "effort",
    "input",
    "cache_write",
    "cache_read",
    "output",
    "usd",
    "wall",
    "tools",
    "model%",
    "tool%",
)


def _jobs_setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--since", default="24h", help="jobs whose last line is within this window, Nh or Nd (default 24h)")
    parser.add_argument("--project", metavar="NAME", help="only this project label (the ~/code folder, a -wt worktree folded into its repo)")
    parser.add_argument("--sessions", action="store_true", help="add one row per main session (its own transcript, not its agents')")
    parser.add_argument("--json", action="store_true", help="print the rows as a JSON list, start in ISO UTC and wall in seconds")
    parser.add_argument("--root", type=Path, default=ROOT, help="the transcripts folder (default ~/.claude/projects)")


def _table(rows: list[dict[str, Any]]) -> str:
    cells = [COLUMNS]
    for r in rows:
        start = datetime.fromisoformat(r["start"]).astimezone().strftime("%H:%M")
        wall = f"{int(r['wall_s']) // 60}m{int(r['wall_s']) % 60:02d}" if r["wall_s"] >= 60 else f"{r['wall_s']:.0f}s"  # noqa: PLR2004 -- seconds per minute
        text = (
            start,
            r["project"],
            r["session"],
            r["type"],
            r["description"][:40],
            r["model"],
            r["effort"],
            r["input"],
            r["cache_write"],
            r["cache_read"],
            r["output"],
        )
        cells.append((*map(str, text), f"{r['usd']:.2f}", wall, str(r["tools"]), str(r["model_pct"]), str(r["tool_pct"])))
    widths = [max(len(row[i]) for row in cells) for i in range(len(COLUMNS))]
    return "".join("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip() + "\n" for row in cells)


def _jobs_run(args: argparse.Namespace, ctx: Context) -> int:  # noqa: ARG001 -- every verb takes the context; jobs reads no repo
    refuse_dash(*([args.project] if args.project else []))
    cutoff = (datetime.now(UTC) - plan.span_of(args.since)).timestamp()
    if not args.root.is_dir():
        raise KitError(f"MISSING SOURCE {args.root}: the Claude session transcripts are missing (pass --root DIR)")
    rows = [r for r in jobs.jobs(args.root, cutoff, sessions=args.sessions) if args.project in (None, r["project"])]
    for row in rows:
        del row["last"]
    sys.stdout.write(json.dumps(rows) + "\n" if args.json else _table(rows))
    return 0


VERBS = {
    "plan": Verb("plan % estimated from transcript tokens: kit usage plan [--since 24h] [--reading N] [--json]", _plan_setup, _plan_run),
    "jobs": Verb(
        "tokens, USD and time per subagent job and workflow run: kit usage jobs [--since 24h] [--project NAME] [--sessions] [--json]",
        _jobs_setup,
        _jobs_run,
    ),
}
