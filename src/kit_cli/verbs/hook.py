"""`kit hook deny`: a PreToolUse hook on Bash that explains which segment of a command the deny list refuses.

It reads the hook JSON on stdin and prints a deny decision for the first denied segment, or nothing (the
command then goes on to the normal permission checks). The general denies work anywhere; a kit verb is named,
and the raw forms of a kit job are denied, only where a `.kit.toml` sits at the git toplevel of the command's
cwd (C3). A project's own rows come from `.kit.toml [hook.verbs]` (raw-form substring -> text); kit keeps none.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kit_cli.cli import Verb
from kit_cli.config import PROJECT_FILE, Project, load_project, toplevel
from kit_cli.errors import KitError
from kit_cli.hooklib.rules import HINT, RERUN, VERBS_TABLE, Row, explain, segments

if TYPE_CHECKING:
    import argparse

    from kit_cli.config import Context

__all__ = ["VERBS", "VERBS_TABLE", "deny_decision", "message"]


def message(key: str, *, kit: bool, table: dict[str, Row] | None = None) -> str | None:
    """The text for a table row; its kit route only where `kit` is true. None when the row is absent."""
    row = (VERBS_TABLE if table is None else table).get(key)
    if row is None:
        return None
    if row.kit_only and not kit:
        return None
    text = row.head
    if kit:
        text += (" " + row.route if row.route else "") + HINT
    return text + RERUN


def project_at(cwd: str) -> Project | None:
    """The project of the command's cwd, or None: no cwd, no git toplevel, no `.kit.toml`, or an unreadable one."""
    if not cwd or not Path(cwd).is_dir():
        return None
    top = toplevel(Path(cwd))
    if top is None or not (top / PROJECT_FILE).is_file():
        return None
    try:
        return load_project(top)
    except KitError:
        return None


def project_rows(project: Project | None) -> dict[str, str]:
    rows: Any = project.get("hook.verbs", {}) if project else {}
    return {str(k): str(v) for k, v in rows.items()} if isinstance(rows, dict) else {}


def deny_decision(data: dict[str, Any], table: dict[str, Row] | None = None) -> dict[str, Any] | None:
    """The hook's output object for the first denied segment of the hook input, or None."""
    command = data.get("tool_input", {}).get("command", "")
    project = project_at(data.get("cwd", ""))
    extra = project_rows(project)
    state_name = project.state_dir.name if project else ""
    for segment in segments(command):
        why = next((text + RERUN for sub, text in extra.items() if sub in segment), None)
        why = why or explain(
            segment,
            kit=project is not None,
            state_name=state_name,
            cwd=data.get("cwd", ""),
            message=lambda key, kit: message(key, kit=kit, table=table),
        )
        if why:
            reason = f"Denied segment: `{segment}`. {why}"
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}
    return None


def _setup(parser: argparse.ArgumentParser) -> None:  # noqa: ARG001 -- the hook takes its input on stdin only
    return


def _run(namespace: argparse.Namespace, ctx: Context) -> int:  # noqa: ARG001 -- the hook takes its input on stdin only
    decision = deny_decision(json.load(sys.stdin))
    if decision:
        sys.stdout.write(json.dumps(decision) + "\n")
    return 0


VERBS = {"deny": Verb("PreToolUse hook: read the hook JSON on stdin, print a deny decision for the first denied segment", _setup, _run)}
