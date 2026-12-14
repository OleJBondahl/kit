"""The one transcript reader: assistant messages with usage, deduped by message id, and the project label of a folder."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kit_cli.errors import KitError

if TYPE_CHECKING:
    from collections.abc import Iterable

    from kit_cli.usagelib.prices import Row

CACHE_VERSION = 1  # bump when the cached row shape changes; an older cache is dropped and rebuilt
OTHER = "other"  # the label of every folder outside ~/code
WORKTREE = re.compile(r"-wt(?:-|$)")


def project_label(slug: str) -> str:
    """The `~/code/<name>` part of a project folder's slug, a `-wt` worktree folded into its repo; OTHER outside ~/code."""
    code = re.sub(r"[^A-Za-z0-9]", "-", str(Path.home() / "code")) + "-"
    return WORKTREE.split(slug[len(code) :])[0] or OTHER if slug.startswith(code) else OTHER


def row_of(rec: dict[str, Any]) -> Row | None:
    """One transcript record as a row, or None when it is not an assistant message with usage."""
    msg = rec.get("message")
    if rec.get("type") != "assistant" or not isinstance(msg, dict) or not msg.get("usage"):
        return None
    u = msg["usage"]
    cc = u.get("cache_creation") or {}
    c5, c1 = cc.get("ephemeral_5m_input_tokens"), cc.get("ephemeral_1h_input_tokens")
    if c5 is None and c1 is None:
        c5, c1 = u.get("cache_creation_input_tokens", 0), 0
    adv = [(x["model"], x.get("input_tokens") or 0, x.get("output_tokens") or 0) for x in u.get("iterations") or [] if x.get("type") != "message"]
    when = datetime.fromisoformat(rec["timestamp"]).timestamp()
    return [
        msg.get("id") or rec["uuid"],
        when,
        msg["model"],
        u.get("input_tokens", 0),
        c5 or 0,
        c1 or 0,
        u.get("cache_read_input_tokens", 0),
        u.get("output_tokens", 0),
        adv,
    ]


def load(text: str, path: Path, number: int) -> dict[str, Any]:
    """One transcript line as JSON; a cut-off or garbled line names its file and line number."""
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise KitError(f"BAD TRANSCRIPT {path}:{number}: {error.msg}; remove that line or move the file out of the root") from error


def parse_line(line: str, path: Path, number: int) -> Row | None:
    return row_of(load(line, path, number)) if '"usage"' in line else None


def parse_file(path: Path) -> list[Row]:
    with path.open(encoding="utf-8", errors="replace") as fh:
        return [r for number, line in enumerate(fh, 1) if (r := parse_line(line, path, number))]


def dedupe(rows: Iterable[Row], since: float = 0.0) -> list[Row]:
    """Rows from `since` (epoch s), one per message id with the max output (a streamed message repeats)."""
    best: dict[str, Row] = {}
    for r in rows:
        if r[1] >= since and (r[0] not in best or r[7] > best[r[0]][7]):
            best[r[0]] = r
    return list(best.values())


def scan(root: Path, since: float, cache: Path) -> list[Row]:
    """Deduped rows since `since` from every transcript under root, each ending with its project label (added here, not cached)."""
    if not root.is_dir():
        raise KitError(f"MISSING SOURCE {root}: the Claude session transcripts are missing (pass --root DIR)")
    stored = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    old = stored.get("files", {}) if stored.get("version") == CACHE_VERSION else {}
    new: dict[str, dict[str, Any]] = {}
    rows: list[Row] = []
    for p in root.glob("**/*.jsonl"):
        st = p.stat()
        if st.st_mtime < since:
            continue
        hit: dict[str, Any] = old.get(str(p)) or {}
        if (hit.get("size"), hit.get("mtime")) != (st.st_size, st.st_mtime):
            hit = {"size": st.st_size, "mtime": st.st_mtime, "rows": parse_file(p)}
        new[str(p)] = hit
        project = project_label(p.relative_to(root).parts[0])
        rows += [[*r, project] for r in hit["rows"]]
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": CACHE_VERSION, "files": new}), encoding="utf-8")
    tmp.replace(cache)
    return dedupe(rows, since)
