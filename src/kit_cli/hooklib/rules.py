"""The deny rules of `kit hook deny`: the table of texts (VERBS_TABLE) and the parse of a command into a row key."""

from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Callable

RERUN = " Only this segment is denied: rerunning the other segments of your command without it is allowed and is not a retry."
HINT = (
    " Before another form: run `kit --help`; a recurring git job (taking files from a ref, discarding "
    "edits, removing a worktree) may have a verb that does it safely. No verb: report the job, never redo it another way."
)


class Row(NamedTuple):
    """One table row.

    head: the denial, said anywhere. route: the kit verb that does the job, named only under a `.kit.toml`.
    kit_only: the raw form is denied only under a `.kit.toml`.
    """

    head: str
    route: str = ""
    kit_only: bool = False


STASH = "git stash is denied: the stash stack is shared across worktrees; use a WIP commit."
DISCARD = (
    "git discards (reset, restore, clean, checkout --) are denied: undo a probe with Edit or in a "
    "scratch copy, and commit verified work before probing. To unstage a path, use "
    "`git restore --staged -- <path>`: it leaves the file on disk."
)
KILL = (
    "killing processes by name is denied: it kills every session's processes. Stop a runaway test with its "
    "own timeout (pytest --timeout, or the Bash tool's timeout)."
)

VERBS_TABLE: dict[str, Row] = {
    "python": Row("bare python/python3 is denied: use `uv run python`."),
    "stash": Row(STASH),
    "discard": Row(DISCARD),
    "discard-take": Row(
        DISCARD, "Taking files from a ref is `kit wt take REF PATH...` (refused in the primary checkout, on main and over uncommitted edits)."
    ),
    "discard-soft": Row(DISCARD, "A moved base is `kit wt sync`."),
    "discard-edits": Row(
        DISCARD, "Discarding edits is `kit wt restore PATH...` (work worktree only); retiring a worktree is `kit wt retire NAME [--discard]`."
    ),
    "push": Row("force-push, mirror push, and deleting main or v* tags/refs are denied: ask the owner."),
    "branch": Row(
        "deleting a remote branch by hand is denied.",
        "Use `kit wt retire --branch REPO BRANCH` (it verifies, then deletes; refuses main and tags).",
    ),
    "kill": Row(KILL, "Or stop the PID you started with `kit proc stop PID`. A timer such as `sleep 600` ends by itself."),
    "proc": Row(
        "stopping a process by hand is denied here:",
        "use `kit proc stop PID...` (only PIDs started from this workspace; `--tree` takes children, `--check` only tests that it lives).",
        kit_only=True,
    ),
    "state-log": Row(
        "a LOG line in the state file is not edited by hand:",
        'use `kit state log "LINE"` (dated, inserted under the LOG heading).',
        kit_only=True,
    ),
    "scratch": Row(
        "removing state or scratch trees by hand is denied:",
        "use `kit scratch rm PATH...` (dry run; `--apply` removes; refuses tracked files, live state and the state root).",
        kit_only=True,
    ),
    "wait": Row(
        "a raw `until grep` / `while ! grep` wait loop is denied:",
        "use `kit wait LOG PATTERN [--minutes M]` (polls, prints the matching line, exit 0 found, 1 timed out, 2 no such log).",
        kit_only=True,
    ),
    "show": Row(
        "reading a file or listing a tree at origin/main by hand is denied:",
        "use `kit git show PATH [REF] [OUT]` (REF defaults to origin/main; `absent` and exit 1 for a missing path; it fetches nothing).",
        kit_only=True,
    ),
    "contains": Row(
        "an ancestry test against origin/main by hand is denied:",
        "use `kit git contains SHA [REF]` (prints `contained` or `not contained`; REF defaults to origin/main).",
        kit_only=True,
    ),
    "take-copy": Row(
        "copying a file from another ref or checkout is denied:",
        "taking files from another ref or checkout is `kit wt take REF PATH...` here, with its refusals.",
        kit_only=True,
    ),
    "wt-remove": Row(
        "a forced worktree removal is denied:",
        "use `kit wt retire NAME` (archives state, removes worktree and branch; `--discard` for unpushed work).",
        kit_only=True,
    ),
}

WAIT_LOOP = re.compile(r"^(until|while\s+!)\s+(grep|rg|egrep|fgrep)\b")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?^\s*\2\s*$", re.DOTALL | re.MULTILINE)
SHOW_TO_FILE = re.compile(r"^git\s+(-C\s+\S+\s+)?(show|cat-file\s+-p)\s+\S+:\S+.*\s>{1,2}\s*\S")
COPY_TOOLS = {"cp", "rsync", "install", "copy-item"}
CLAUDE_SCRATCH = "/tmp/claude-"  # noqa: S108 -- matched as text in a command, never opened


def segments(command: str) -> list[str]:
    """Split on unquoted ; & | ( ) ` and newlines, honouring quotes and backslashes; heredoc bodies are dropped.

    Parentheses and backticks split too, so the command inside an unquoted `$(...)` is its own segment.
    """
    command = HEREDOC.sub("", command)
    out, cur, quote, i = [], [], None, 0
    while i < len(command):
        ch = command[i]
        if quote:
            cur.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < len(command):
                cur.append(command[i + 1])
                i += 1
            elif ch == quote:
                quote = None
        elif ch == "\\" and i + 1 < len(command):
            cur += [ch, command[i + 1]]
            i += 1
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif ch in ";&|\n()`":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    out.append("".join(cur))
    return [s.strip() for s in out if s.strip()]


def words(segment: str) -> list[str]:
    try:
        tokens = shlex.split(segment)
    except ValueError:
        tokens = segment.split()
    while tokens and (tokens[0] in {"(", "{", "!", "then", "do", "else"} or re.match(r"^\w+=", tokens[0])):
        tokens = tokens[1:]
    return [t.lstrip("({") for t in tokens]


def git_sub(w: list[str]) -> tuple[str, list[str]]:
    """The git subcommand and its args, after any leading `-C PATH` / `-c KEY=VAL`."""
    rest = w[1:]
    while rest and rest[0] in {"-C", "-c"}:
        rest = rest[2:]
    return (rest[0], rest[1:]) if rest else ("", [])


def push_denied(args: list[str]) -> bool:
    for n, arg in enumerate(args):
        nxt = args[n + 1] if n + 1 < len(args) else ""
        if arg.startswith(("--force", "--mirror", "+")) or arg == "-f":
            return True
        if arg.startswith((":main", ":refs/heads/main", ":v", ":refs/tags/")):
            return True
        if arg in {"--delete", "-d"} and nxt.startswith(("main", "v", "refs/tags/", "tag")):
            return True
    return False


def branch_delete(args: list[str]) -> bool:
    """A push that deletes a branch other than main or a tag (those are `push`)."""
    return any(a in {"--delete", "-d"} for a in args) or any(a.startswith(":") and len(a) > 1 for a in args)


def unstage_only(args: list[str]) -> bool:
    """`git restore --staged` that leaves the worktree alone: it only unstages."""
    flags = {a.split("=")[0] for a in args if a.startswith("-")}
    return bool(flags & {"--staged", "-S"}) and not flags & {"--worktree", "-W", "-SW", "-WS"}


def discard_key(sub: str, args: list[str]) -> str:
    if sub == "checkout" and "--" in args and args.index("--") > 0 and not args[0].startswith("-"):
        return "discard-take"
    if sub == "reset" and "--soft" in args:
        return "discard-soft"
    return "discard-edits" if sub in {"checkout", "restore", "reset"} else "discard"


GENERAL_KILLERS = {"pkill", "killall"}


def kills_by_name(w: list[str]) -> bool:
    head = w[0].lower().removesuffix(".exe")
    flags = [a.lower().lstrip("/-") for a in w[1:]]
    if head == "taskkill":
        return "im" in flags or "fi" in flags
    if head in {"stop-process", "spps"}:
        return "id" not in flags
    return head in GENERAL_KILLERS


def git_key(w: list[str]) -> str | None:
    sub, args = git_sub(w)
    if sub == "stash":
        return None if args[:1] in (["list"], ["show"]) else "stash"
    if sub == "restore" and unstage_only(args):
        return None
    if sub in {"reset", "restore", "clean"} or (sub == "checkout" and ("--" in args or args[-1:] == ["."])):
        return discard_key(sub, args)
    if sub == "push" and push_denied(args):
        return "push"
    return "branch" if sub == "push" and branch_delete(args) else None


def general_key(w: list[str]) -> str | None:
    """The key of a deny that holds anywhere."""
    if w[0] in {"python", "python3"} or w[0].endswith("/bin/python"):
        return "python"
    if kills_by_name(w):
        return "kill"
    return git_key(w) if w[0] == "git" else None


def run(args: list[str], cwd: str) -> str:
    try:
        return subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=4, check=False).stdout.strip()
    except OSError, subprocess.SubprocessError:
        return ""


def copies_tracked_from_primary(w: list[str], cwd: str) -> bool:
    """A copy run inside a linked worktree whose source is a tracked file of the primary checkout."""
    common = run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd)
    top = run(["git", "rev-parse", "--show-toplevel"], cwd)
    primary = str(Path(common).parent) if common.endswith(".git") else ""
    if not primary or not top or top == primary:
        return False
    absolute = [Path(cwd, a).resolve() for a in w[1:-1] if not a.startswith("-")]
    rels = [str(p.relative_to(primary)) for p in absolute if p.is_relative_to(primary)]
    return any(run(["git", "ls-files", "--", r], primary) for r in rels)


def origin_main_key(segment: str, w: list[str]) -> str | None:
    """A raw wait loop or a raw read of origin/main."""
    if WAIT_LOOP.match(segment):
        return "wait"
    if w[0] != "git":
        return None
    sub, args = git_sub(w)
    if sub == "show" and any(a.startswith("origin/main:") for a in args):
        return "show"
    if sub == "ls-tree" and "-r" not in args and any(a == "origin/main" or a.startswith("origin/main:") for a in args):
        return "show"  # a recursive listing has no verb
    return "contains" if sub == "merge-base" and "--is-ancestor" in args and "origin/main" in args else None


def raw_key(w: list[str], state_name: str) -> str | None:
    """A raw process stop, state LOG edit or state-tree removal."""
    head = w[0].lower()
    if head in {"pkill", "killall", "kill"} or (head == "xargs" and "kill" in w[1:]):
        return "proc"
    if head == "sed" and any(a.startswith("-i") for a in w[1:]) and any(a.endswith("ORCHESTRATOR-STATE.md") for a in w):
        return "state-log" if any("LOG" in a for a in w[1:]) else None
    if head == "rm" and any(a.startswith("-") and "r" in a.lower() for a in w[1:]):
        targets = [a for a in w[1:] if not a.startswith("-")]
        if any((state_name and state_name in a) or CLAUDE_SCRATCH in a for a in targets):
            return "scratch"
    return None


def kit_key(segment: str, w: list[str], state_name: str, cwd: str) -> str | None:
    """The key of a raw form of a job a kit verb covers; only asked under a `.kit.toml`."""
    key = raw_key(w, state_name) or origin_main_key(segment, w)
    if key:
        return key
    if SHOW_TO_FILE.match(segment) or (w[0].lower() in COPY_TOOLS and copies_tracked_from_primary(w, cwd)):
        return "take-copy"
    sub, args = git_sub(w) if w[0] == "git" else ("", [])
    forced = w[0] == "git" and {"--force", "-f"} & set(w[1:])
    return "wt-remove" if sub == "worktree" and args[:1] == ["remove"] and forced else None


def explain(segment: str, *, kit: bool, state_name: str, cwd: str, message: Callable[..., str | None]) -> str | None:
    """The text denying this segment, or None. `kit`: a `.kit.toml` exists at the cwd's git toplevel."""
    w = words(segment)
    if not w:
        return None
    key = general_key(w) or (kit_key(segment, w, state_name, cwd) if kit else None)
    return message(key, kit=kit) if key else None
