"""`kit ci log LOG [--digest]`: run the project gate into LOG, or digest an existing LOG.

Without `--digest`: runs each `gate` command of `.kit.toml` in order from the toplevel, both its output going straight into LOG
(no pipe, so the exit code is the command's own). `{log}` in a command is replaced by LOG's path. The first failing command
stops the list and the verb exits with its code. Then it prints `ci: passed` or `ci: failed in ...`, one `NAME: status` line per
name in `ci.gates` (run order; after the first failure the later names read `not run`), and pytest's summary when LOG has one.

With `--digest`: reads LOG only, prints at most 30 lines and never judges; exit 2 when LOG is missing. It needs no `.kit.toml`.
"""

from __future__ import annotations

import re
import shlex
import subprocess
import sys
from typing import TYPE_CHECKING

from kit_cli.cli import Verb, refuse_dash
from kit_cli.errors import USAGE, KitError

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

    from kit_cli.config import Context

_JUST_FAILURE_RE = re.compile(r"^error: Recipe `([\w-]+)` failed", re.MULTILINE | re.IGNORECASE)
_PYTEST_FINAL_LINE_RE = re.compile(r"^=+ .* in \d+\.\d+s.*=+$", re.MULTILINE)
_SHORT_SUMMARY_HEADER_RE = re.compile(r"^=+ short test summary info =+$", re.MULTILINE)
_CLOUD_RUN_RE = re.compile(r"^CLOUD-RUN: .*$", re.MULTILINE)
_EXIT_LINE_RE = re.compile(r"^(?:EXIT[ =]|exit=|rc=)\d+\s*$", re.MULTILINE | re.IGNORECASE)
_FAILED_NODE_RE = re.compile(r"^(?:FAILED|ERROR) (\S+\.py::\S+)", re.MULTILINE)
_TIMEOUT_RE = re.compile(r"Timeout >\d")
_PYTEST_COUNTS_RE = re.compile(r"^=* ?(\d+ (?:failed|passed|skipped|error|xfailed).* in \d+\.\d+s(?: \([\d:]+\))?)(?: =*)?$", re.MULTILINE)
_SECTION_NODE_RE = re.compile(r"^_{3,} (test\w*(?:\[[^\n]*\])?) _{3,}$\n(?:(?!_{3,} ).*\n)*?(\S+\.py):\d+: \w+", re.MULTILINE)
_STOPPING_RE = re.compile(r"^!+ (stopping after \d+ failures?) !+$", re.MULTILINE)
_DIGEST_TAIL = 5
_NODE_CAP = 10


def run_gate(commands: list[str], log: Path, cwd: Path) -> int:
    """Run each command (argv split, no shell) with its output written to LOG; stop at the first non-zero exit; return it."""
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("wb") as log_file:
        for command in commands:
            argv = [part.replace("{log}", str(log)) for part in shlex.split(command)]
            code = subprocess.run(argv, cwd=cwd, stdout=log_file, stderr=subprocess.STDOUT, check=False).returncode
            if code != 0:
                return code
    return 0


def gate_statuses(log_text: str, returncode: int, gates: list[str]) -> list[tuple[str, str]]:
    """`(name, status)` for each of `gates`, in run order: passed, failed, or not run after the first failure."""
    if returncode == 0:
        return [(gate, "passed") for gate in gates]
    failed_names = _JUST_FAILURE_RE.findall(log_text)
    failed = next((gate for gate in gates if gate in failed_names), None)
    if failed is None:
        return [(gate, "unknown (no `just` failure line found in the log)") for gate in gates]
    statuses = []
    seen_failure = False
    for gate in gates:
        if seen_failure:
            statuses.append((gate, "not run"))
        elif gate == failed:
            statuses.append((gate, "failed"))
            seen_failure = True
        else:
            statuses.append((gate, "passed"))
    return statuses


def extract_pytest_summary(log_text: str) -> str | None:
    """The pytest summary: its final `=== ... in N.NNs ===` line, plus any failure list above it; `None` if there is none."""
    final_line_matches = list(_PYTEST_FINAL_LINE_RE.finditer(log_text))
    if not final_line_matches:
        return None
    final_match = final_line_matches[-1]
    header_matches_before_final = [match for match in _SHORT_SUMMARY_HEADER_RE.finditer(log_text) if match.start() < final_match.start()]
    start = header_matches_before_final[-1].start() if header_matches_before_final else final_match.start()
    return log_text[start : final_match.end()].strip()


def _headline_counts(counts: list[str]) -> str:
    """The last counts line that reports a failure or error, else the last counts line: a green preflight may follow a red run."""
    bad = [count for count in counts if re.match(r"\d+ (?:failed|error)", count)]
    return (bad or counts or ["(no summary line)"])[-1]


def digest(log_text: str) -> str:
    """A read-only digest of any run's LOG, at most 30 lines.

    It shows the CLOUD-RUN line, the last exit-code line, deduplicated FAILED/ERROR
    node ids (first `_NODE_CAP`), the pytest-timeout count, the pytest counts line and the last `_DIGEST_TAIL` lines.
    """
    lines = log_text.splitlines()
    cloud = _CLOUD_RUN_RE.findall(log_text)
    exits = [match.group(0).strip() for match in _EXIT_LINE_RE.finditer(log_text)]
    sections = [f"{path}::{name}" for name, path in _SECTION_NODE_RE.findall(log_text)]
    nodes = list(dict.fromkeys(_FAILED_NODE_RE.findall(log_text) + sections))
    stopping = _STOPPING_RE.findall(log_text)
    counts = _PYTEST_COUNTS_RE.findall(log_text)
    out = [cloud[-1] if cloud else "CLOUD-RUN: (none)", f"exit: {exits[-1] if exits else '(none)'}", f"failed nodes: {len(nodes)}"]
    out.extend(f"  {node[:140]}" for node in nodes[:_NODE_CAP])
    if len(nodes) > _NODE_CAP:
        out.append(f"  ... {len(nodes) - _NODE_CAP} more")
    if stopping:
        out.append(stopping[-1])
    out.extend([f"timeouts: {len(_TIMEOUT_RE.findall(log_text))}", f"pytest: {_headline_counts(counts)}", "tail:"])
    out.extend(f"  {line[:140]}" for line in [line for line in lines if line.strip()][-_DIGEST_TAIL:])
    return "\n".join(out)


def _setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("log", metavar="LOG", help="the gate's log file: written by the run, read by --digest; relative to the working directory")
    parser.add_argument("--digest", action="store_true", help="print at most 30 lines digesting the existing LOG; no gate is run")


def _run_gate_and_summarise(namespace: argparse.Namespace, ctx: Context) -> int:
    project = ctx.project()
    commands = project.commands("gate")
    if not commands:
        raise KitError("ci log: no `gate` in .kit.toml; add the gate command, or pass --digest to read an existing LOG", USAGE)
    gates = [str(name) for name in project.get("ci.gates", [])]
    log = ctx.cwd / namespace.log
    code = run_gate(commands, log, project.root)
    log_text = log.read_text(encoding="utf-8", errors="replace")
    first_failed = _JUST_FAILURE_RE.search(log_text)
    head = "ci: passed" if code == 0 else "ci: failed" + (f" in `{first_failed.group(1)}`" if first_failed else " (no just failure line)")
    sys.stdout.write(head + "\n")
    for name, status in gate_statuses(log_text, code, gates):
        sys.stdout.write(f"{name}: {status}\n")
    summary = extract_pytest_summary(log_text)
    if summary is not None:
        sys.stdout.write(summary + "\n")
    return code


def _run(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(namespace.log)
    if not namespace.digest:
        return _run_gate_and_summarise(namespace, ctx)
    log = ctx.cwd / namespace.log
    if not log.is_file():
        raise KitError(f"ci log: no such log: {log}", USAGE)
    sys.stdout.write(digest(log.read_text(encoding="utf-8", errors="replace")) + "\n")
    return 0


VERBS = {
    "log": Verb(
        "run the gate into LOG and summarise it, or --digest an existing LOG: kit ci log LOG [--digest]",
        _setup,
        _run,
    ),
}
