"""The gate and the pre-gate: running them, reading their output, and the GATE line."""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from typing import TYPE_CHECKING

from kit_cli.landlib.claim import claimed
from kit_cli.landlib.gitops import git
from kit_cli.landlib.stop import Opts, say, stop

if TYPE_CHECKING:
    from pathlib import Path

NOT_RUN = (75, 77, 78)
VERDICT = "CLOUD-RUN:"
_STATUS_RE = re.compile(r"^([\w.-]+):\s+(passed|failed|not run|unknown\b.*)$", re.IGNORECASE)
_FLOORS_RE = re.compile(r"^(coverage floors: \d+ packages?|FAIL \S+: .+)$")


def last_line(text: str) -> str:
    """The last nonblank line of TEXT."""
    return next((line.strip() for line in reversed(text.splitlines()) if line.strip()), "")


def pytest_summary_line(text: str) -> str:
    """The last pytest summary line in TEXT, or its tail when there is none."""
    lines = text.splitlines()
    hits = [line for line in lines if " passed" in line or " failed" in line or " error" in line]
    return hits[-1].strip() if hits else (lines[-1].strip() if lines else "(no output)")


def passed_record(primary: Path, state: str, tree: str) -> dict[str, str] | None:
    """The last green-gate record for TREE in <primary>/STATE/gate-passed.jsonl, or None."""
    path = primary / state / "gate-passed.jsonl"
    if not path.is_file():
        return None
    hit = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("tree") == tree:
            hit = entry
    return hit


def gate_line(output: str, returncode: int, log_text: str = "") -> str:
    """`GATE <green|red> (exit N): <name: status lines>; <floors lines>; <the pytest summary line>`."""
    lines = output.splitlines()
    statuses = [line.strip() for line in lines if _STATUS_RE.match(line.strip())]
    rest = "\n".join(line for line in lines if not _STATUS_RE.match(line.strip()))
    floors = list(dict.fromkeys(line.strip() for line in (*lines, *log_text.splitlines()) if _FLOORS_RE.match(line.strip())))
    parts = [part for part in (*statuses, *floors, pytest_summary_line(rest)) if part]
    return f"GATE {'green' if returncode == 0 else 'red'} (exit {returncode}): {'; '.join(parts)}"


def fresh_log(log: Path) -> Path:
    """LOG when no file is there yet, else the first free LOG-stem + "-1", "-2", ...: a retry never overwrites a red cause."""
    candidate, n = log, 0
    while candidate.exists():
        n += 1
        candidate = log.with_name(f"{log.stem}-{n}{log.suffix}")
    return candidate


def run_gate(gates: list[str], log: Path, cwd: Path, env: dict[str, str]) -> tuple[int, str]:
    """Run the gates in order, stopping at the first failure; return (exit code, the text to scan).

    A "{log}" gate is run as-is (it writes LOG itself) and its stdout+stderr is scanned; any other gate
    has stdout+stderr appended to LOG, whose contents are scanned. LOG skips shlex: "{log}" is
    substituted per token after the split. ENV is the gate commands' environment.
    """
    output, code = "", 0
    for index, gate in enumerate(gates):
        tokens = [token.replace("{log}", str(log)) for token in shlex.split(gate)]
        if "{log}" in gate:
            done = subprocess.run(tokens, cwd=cwd, env=env, capture_output=True, text=True, check=False)
            output += done.stdout + done.stderr
        else:
            with log.open("wb" if index == 0 else "ab") as sink:
                done = subprocess.run(tokens, cwd=cwd, env=env, stdout=sink, stderr=subprocess.STDOUT, check=False)
            output = log.read_text(encoding="utf-8", errors="replace")
        code = done.returncode
        if code:
            break
    return code, output


def cloud_gate_without_verdict(text: str) -> bool:
    """True when TEXT shows a cloud gate (a `CLOUD-RUN:` line) whose last line is no verdict, or says NOT RUN."""
    if not any(line.startswith(VERDICT) for line in text.splitlines()):
        return False
    last = last_line(text)
    return not last.startswith(VERDICT) or last.removeprefix(VERDICT).strip().upper() == "NOT RUN"


def base_note(prior: dict[str, str]) -> str:
    """' on base <sha>' when the record names the base its tree was gated on."""
    return f" on base {prior['base']}" if prior.get("base") else ""


def gate_tree(opts: Opts, primary: Path, wt: Path, log: Path) -> None:
    """Gate WT's tree, or skip on a recorded green tree; stop 4 (red) or 7 (not run)."""
    tree = git(wt, "rev-parse", "HEAD^{tree}").stdout.strip()
    prior = passed_record(primary, opts.state, tree)  # --no-gate never skips an unrecorded tree
    if prior:
        say(f"GATE skipped: tree {tree} passed at {prior.get('worktree')} {prior.get('time')} ({prior.get('log')}){base_note(prior)}")
        return
    log = fresh_log(log)
    with claimed(primary, opts.state) as env:
        code, output = run_gate(opts.gates, log, wt, env)
    log_file = wt / log
    log_text = log_file.read_text(encoding="utf-8", errors="replace") if log_file.is_file() else ""
    if code not in (0, *NOT_RUN) and cloud_gate_without_verdict(output if VERDICT in output else log_text):
        code = 75  # a cloud gate that printed no verdict did not run
    if code in NOT_RUN:
        say(f"GATE not run (exit {code}): {last_line(output)}")
        stop(7, "gate not run; branch and worktree left as they are")
    say(f"{gate_line(output, code, log_text)} [log: {log}]")
    if code != 0:
        stop(4, f"gate red (exit {code}); see {log}")


def run_pre_gate(opts: Opts, wt: Path) -> None:
    """Run each pre-gate in WT in order; the first non-zero exit stops with 10, a 75, 77 or 78 with 7 (not run)."""
    for command in opts.pre_gates:
        done = subprocess.run(shlex.split(command), cwd=wt, capture_output=True, text=True, check=False)
        if done.returncode:
            tail = "\n".join((done.stdout + done.stderr).strip().splitlines()[-20:])
            if done.returncode in NOT_RUN:
                stop(7, f"pre-gate not run (exit {done.returncode}): {command}\n{tail}\nrerun when capacity returns")
            stop(10, f"pre-gate refused (exit {done.returncode}): {command}\n{tail}")


def check_pre_gate(configured: list[str], given: list[str]) -> list[str]:
    """The pre-gate commands to run: the configured ones when none is given, else GIVEN, which must match them (exit 12).

    A given command matches when it starts with the configured one's tokens; extra arguments may follow. With none configured, GIVEN is free-form.
    """
    if not configured or not given:
        return given or configured
    matches = len(given) == len(configured) and all(
        shlex.split(have)[: len(shlex.split(want))] == shlex.split(want) for have, want in zip(given, configured, strict=True)
    )
    if not matches:
        stop(12, f"--pre-gate must be the configured land.pre_gate {configured} (extra arguments allowed after it); got {given}")
    return given
