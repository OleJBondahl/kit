"""`kit usage plan [--since 24h] [--reading N] [--json]`: the plan % estimated from transcript tokens at API prices.

`--reading N` records the % the owner reads now as an anchor (`usage-anchors.toml` in the state directory); k (plan % per USD)
is the least-squares fit through the origin of the pct step per USD between consecutive anchors. Every project folder under the
transcripts root counts (the plan is account-wide). Parsed rows are cached per file in `usage-cache.json`, keyed on (size, mtime).
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from kit_cli.cli import Verb
from kit_cli.errors import USAGE, KitError
from kit_cli.usagelib import plan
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
        summary["windows"] = dict(zip((*LABELS, args.since), summary["windows"], strict=True))
        sys.stdout.write(json.dumps(summary) + "\n")
    else:
        sys.stdout.write("\n".join(plan.report(summary, span)) + "\n")
    return 0


VERBS = {"plan": Verb("plan % estimated from transcript tokens: kit usage plan [--since 24h] [--reading N] [--json]", _plan_setup, _plan_run)}
