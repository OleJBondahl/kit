"""A small Markdown subset as HTML for `kit dash` panels with `format = "md"`.

Every text run is escaped first; headings, pipe tables, one-level bullet lists, fenced blocks, `code`, **bold** and paragraphs
are recognised, anything else stays literal text. No link, image or raw HTML is passed through.
"""

from __future__ import annotations

import html
import re

HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
BULLET = re.compile(r"^\s*[-*]\s+(.*)$")
SEPARATOR = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")
BOLD = re.compile(r"\*\*(.+?)\*\*")
FENCE = "```"
FIRST_LEVEL = 3  # h2 is the panel title
LAST_LEVEL = 6


def inline(text: str) -> str:
    """TEXT escaped, with `code` and **bold** marked up (no bold inside code)."""
    parts = re.split(r"(`[^`]+`)", html.escape(text, quote=False))
    return "".join(f"<code>{p[1:-1]}</code>" if i % 2 else BOLD.sub(r"<strong>\1</strong>", p) for i, p in enumerate(parts))


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().removeprefix("|").removesuffix("|").split("|")]


def _is_table_start(lines: list[str], i: int) -> bool:
    return "|" in lines[i] and i + 1 < len(lines) and "-" in lines[i + 1] and bool(SEPARATOR.match(lines[i + 1]))


def _starts_block(lines: list[str], i: int) -> bool:
    line = lines[i]
    return not line.strip() or line.lstrip().startswith(FENCE) or bool(HEADING.match(line) or BULLET.match(line)) or _is_table_start(lines, i)


def _table(lines: list[str], i: int) -> tuple[str, int]:
    head = _cells(lines[i])
    width = len(head)
    i += 2
    rows = []
    while i < len(lines) and lines[i].strip() and "|" in lines[i]:
        cells = _cells(lines[i])[:width]
        rows.append(cells + [""] * (width - len(cells)))
        i += 1
    th = "".join(f"<th>{inline(c)}</th>" for c in head)
    body = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table><tr>{th}</tr>{body}</table>", i


def _fence(lines: list[str], i: int) -> tuple[str, int]:
    i += 1
    body = []
    while i < len(lines) and not lines[i].lstrip().startswith(FENCE):
        body.append(lines[i])
        i += 1
    return f"<pre>{html.escape(chr(10).join(body))}</pre>", i + 1


def _bullets(lines: list[str], i: int) -> tuple[str, int]:
    items = []
    while i < len(lines) and (match := BULLET.match(lines[i])):
        items.append(f"<li>{inline(match[1])}</li>")
        i += 1
    return f"<ul>{''.join(items)}</ul>", i


def _paragraph(lines: list[str], i: int) -> tuple[str, int]:
    first = i
    i += 1
    while i < len(lines) and not _starts_block(lines, i):
        i += 1
    return "<p>" + "<br>".join(inline(line.strip()) for line in lines[first:i]) + "</p>", i


def _block(lines: list[str], i: int) -> tuple[str, int]:
    heading = HEADING.match(lines[i])
    if lines[i].lstrip().startswith(FENCE):
        return _fence(lines, i)
    if heading:
        level = min(len(heading[1]) + FIRST_LEVEL - 1, LAST_LEVEL)
        return f"<h{level}>{inline(heading[2])}</h{level}>", i + 1
    if _is_table_start(lines, i):
        return _table(lines, i)
    if BULLET.match(lines[i]):
        return _bullets(lines, i)
    return _paragraph(lines, i)


def render(text: str) -> str:
    """TEXT as HTML."""
    lines = text.splitlines()
    out = []
    i = 0
    while i < len(lines):
        if not lines[i].strip():
            i += 1
            continue
        piece, i = _block(lines, i)
        out.append(piece)
    return "".join(out)
