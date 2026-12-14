"""One row per subagent job, per workflow run (its agents summed) and, on request, per main session: tokens, USD, wall and time shares.

Time rules: a tool interval runs from the line holding a `tool_use` to the line holding its `tool_result`; a model interval from
the previous user line to an assistant line. Tool time is the union of the tool intervals; model time is the union of both
sets minus the tool time, so parallel calls and streamed blocks never count twice and the two shares never add up past 100.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, NamedTuple

from kit_cli.usagelib.prices import cost
from kit_cli.usagelib.scan import dedupe, load, project_label, row_of

if TYPE_CHECKING:
    from pathlib import Path

    from kit_cli.usagelib.prices import Row

Span = tuple[float, float]


class Trace(NamedTuple):
    rows: list[Row]
    model: list[Span]
    tool: list[Span]
    tools: set[str]
    efforts: list[str]
    stamps: list[float]


def union(spans: list[Span]) -> list[Span]:
    merged: list[Span] = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def length(spans: list[Span]) -> float:
    return sum(b - a for a, b in union(spans))


def trace_of(paths: list[Path]) -> Trace:
    """The rows, intervals, tool ids, efforts and timestamps of the transcripts PATHS, read as one job."""
    out = Trace([], [], [], set(), [], [])
    uses: dict[str, float] = {}
    for path in paths:
        prev = None
        with path.open(encoding="utf-8", errors="replace") as fh:
            for number, text in enumerate(fh, 1):
                rec = load(text, path, number)
                if "timestamp" not in rec:
                    continue
                at = datetime.fromisoformat(rec["timestamp"]).timestamp()
                out.stamps.append(at)
                content = (rec.get("message") or {}).get("content")
                blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
                if rec.get("type") == "assistant":
                    if prev is not None:
                        out.model.append((prev, at))
                    out.efforts.extend(filter(None, [rec.get("effort")]))
                    out.rows.extend(filter(None, [row_of(rec)]))
                    for b in blocks:
                        if b.get("type") == "tool_use":
                            uses.setdefault(b["id"], at)
                            out.tools.add(b["id"])
                elif rec.get("type") == "user":
                    prev = at
                    out.tool.extend((uses[b["tool_use_id"]], at) for b in blocks if b.get("type") == "tool_result" and b.get("tool_use_id") in uses)
    return out


def row_for(paths: list[Path], head: dict[str, Any], wall: float | None = None) -> dict[str, Any] | None:
    """The job row of PATHS under HEAD (project, session, type, description, effort); None for a job with no timestamp."""
    trace = trace_of(paths)
    if not trace.stamps:
        return None
    rows = dedupe(trace.rows)
    usd: dict[str, float] = defaultdict(float)
    for r in rows:
        usd[r[2]] += cost(r)
    span = max(trace.stamps) - min(trace.stamps)
    tool = length(trace.tool)
    model = length(trace.model + trace.tool) - tool
    shown = span if wall is None else wall
    effort = head.pop("effort", None) or next(iter(Counter(trace.efforts).most_common(1)), ("",))[0]
    return {
        "start": datetime.fromtimestamp(min(trace.stamps), UTC).isoformat(),
        **head,
        "model": max(usd, key=usd.__getitem__) if usd else "",
        "effort": effort,
        "input": sum(r[3] for r in rows),
        "cache_write": sum(r[4] + r[5] for r in rows),
        "cache_read": sum(r[6] for r in rows),
        "output": sum(r[7] for r in rows),
        "usd": sum(usd.values()),
        "wall_s": shown,
        "tools": len(trace.tools),
        "model_pct": round(100 * model / max(shown, span, 1e-9)),
        "tool_pct": round(100 * tool / max(shown, span, 1e-9)),
        "last": max(trace.stamps),
    }


def _meta(path: Path) -> dict[str, Any]:
    meta = path.with_name(f"{path.stem}.meta.json")
    return json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else {}


def _fresh(paths: list[Path], cutoff: float) -> bool:
    return any(p.stat().st_mtime >= cutoff for p in paths)


def jobs(root: Path, cutoff: float, *, sessions: bool = False) -> list[dict[str, Any]]:
    """Job rows of the transcripts under ROOT whose last line is at or after CUTOFF (epoch s), sorted by start."""
    found: list[dict[str, Any] | None] = []
    for path in root.glob("*/*/subagents/agent-*.jsonl"):
        slug, uuid = path.relative_to(root).parts[:2]
        meta = _meta(path)
        head = {
            "project": project_label(slug),
            "session": uuid[:8],
            "type": meta.get("agentType", ""),
            "description": meta.get("description", ""),
            "effort": meta.get("effort"),
        }
        found.extend([row_for([path], head)] if _fresh([path], cutoff) else [])
    for folder in root.glob("*/*/subagents/workflows/wf_*"):
        slug, uuid = folder.relative_to(root).parts[:2]
        files = sorted(folder.glob("agent-*.jsonl"))
        record = folder.parents[2] / "workflows" / f"{folder.name}.json"
        info = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else {}
        name = f"{info['workflowName']} " if "workflowName" in info else ""
        head = {"project": project_label(slug), "session": uuid[:8], "type": "workflow", "description": f"{name}{folder.name} ({len(files)} agents)"}
        found.extend([row_for(files, head, info["durationMs"] / 1000 if "durationMs" in info else None)] if _fresh(files, cutoff) else [])
    for path in root.glob("*/*.jsonl") if sessions else []:
        head = {"project": project_label(path.parent.name), "session": path.stem[:8], "type": "session", "description": ""}
        found.extend([row_for([path], head)] if _fresh([path], cutoff) else [])
    return sorted((r for r in found if r and r["last"] >= cutoff), key=lambda r: r["start"])
