"""The plan estimate: plan % from priced transcript tokens, calibrated by the readings (anchors) the owner records."""

from __future__ import annotations

import tomllib
from datetime import datetime, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any

from kit_cli.errors import USAGE, KitError
from kit_cli.usagelib.prices import cost

if TYPE_CHECKING:
    from pathlib import Path

    from kit_cli.usagelib.prices import Row

DEFAULT_K = 0.0487  # plan % per USD; `--reading` recalibrates
WARN_RESID = 1.5  # pts
Anchor = dict[str, Any]


def usd_between(rows: list[Row], a: float, b: float) -> float:
    return sum(cost(r) for r in rows if a <= r[1] < b)


def stamp(anchor: Anchor) -> float:
    return datetime.fromisoformat(anchor["time"]).timestamp()


def windows(anchors: list[Anchor]) -> list[tuple[Anchor, Anchor]]:
    """Consecutive anchor pairs, leaving out a weekly reset (pct falls)."""
    return [(a, b) for a, b in pairwise(anchors) if b["pct"] >= a["pct"]]


def fit_k(anchors: list[Anchor], rows: list[Row]) -> tuple[float, list[float]]:
    """Fit k by least squares through the origin of pct step against USD per window; plus each window's residual in pts."""
    x = [usd_between(rows, stamp(a), stamp(b)) for a, b in windows(anchors)]
    y = [b["pct"] - a["pct"] for a, b in windows(anchors)]
    k = float(sum(a * b for a, b in zip(x, y, strict=True)) / sum(a * a for a in x))
    return k, [yy - k * xx for xx, yy in zip(x, y, strict=True)]


def load_anchors(path: Path) -> list[Anchor]:
    return tomllib.loads(path.read_text(encoding="utf-8")).get("anchor", []) if path.exists() else []


def add_anchor(path: Path, when: datetime, pct: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f'[[anchor]]\ntime = "{when.isoformat()}"\npct = {pct}\n\n')


def span_of(text: str) -> timedelta:
    if text[-1:] not in ("h", "d") or not text[:-1].isdigit():
        raise KitError(f"BAD --since {text}: use Nh or Nd, e.g. 24h", USAGE)
    num = int(text[:-1])
    return timedelta(hours=num) if text[-1] == "h" else timedelta(days=num)


def calibrate(rows: list[Row], anchors: list[Anchor], t: float) -> tuple[float, list[str]]:
    """K and the lines that say where it came from."""
    if len(anchors) < 2 or not usd_between(rows, stamp(anchors[0]), t):  # noqa: PLR2004 -- two anchors make one window
        return DEFAULT_K, ["k: default (fewer than two anchors)"]
    if not windows(anchors):
        return DEFAULT_K, ["k: default (no window left after weekly resets)"]
    k, res = fit_k(anchors, rows)
    notes = [f"k: fitted over {len(res)} windows, residuals {[round(r, 2) for r in res]} pts"]
    return k, notes + [f"WARNING residual {r:.2f} pts over {WARN_RESID}" for r in res if abs(r) > WARN_RESID]


def summarize(rows: list[Row], anchors: list[Anchor], now: datetime, span: timedelta) -> dict[str, Any]:
    """k, where it came from, the plan now (None without an anchor) and USD and points over 1h, 6h, 24h and SPAN, in that order."""
    t = now.timestamp()
    k, notes = calibrate(rows, anchors, t)
    plan = None
    if anchors:
        usd = usd_between(rows, stamp(anchors[-1]), t)
        plan = {"pct": anchors[-1]["pct"] + k * usd, "anchor_pct": anchors[-1]["pct"], "usd_since": usd}
    spans = (timedelta(hours=1), timedelta(hours=6), timedelta(hours=24), span)
    wins = [{"usd": u, "pts": u * k} for u in (usd_between(rows, t - d.total_seconds(), t) for d in spans)]
    return {"k": k, "k_source": notes, "plan_now": plan, "windows": wins, "rows": [[r[1], r[9], cost(r)] for r in rows]}


def report(s: dict[str, Any], span: timedelta) -> list[str]:
    out = [f"k = {s['k']:.4f} %/USD, 100% = {100 / s['k']:.0f} USD", *s["k_source"]]
    plan = s["plan_now"]
    if plan:
        out.append(f"plan now: {plan['pct']:.1f}% (anchor {plan['anchor_pct']}% + {plan['usd_since']:.0f} USD since)")
    else:
        out.append("plan now: unknown, record a reading with `kit usage plan --reading N`")
    out.extend(
        f"last {label}: {w['usd']:.0f} USD = {w['pts']:.1f} pts" for label, w in zip(("1h", "6h", "24h", f"{span}"), s["windows"], strict=True)
    )
    return out
