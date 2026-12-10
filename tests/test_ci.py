from pathlib import Path

from kit_cli import cli
from kit_cli.config import Context
from kit_cli.errors import USAGE
from kit_cli.verbs import ci

GREEN = "echo ok-marker"
RED = "sh red.sh"


def _project(repo: Path, body: str) -> None:
    """A .kit.toml with BODY, and red.sh: a gate that prints a `just` failure line and exits 3."""
    (repo / ".kit.toml").write_text(f'kit = "0.1.0"\n{body}')
    (repo / "red.sh").write_text("echo 'error: Recipe `check` failed'\nexit 3\n")


def test_run_writes_gate_output_to_log_and_passes(repo: Path, capsys) -> None:
    _project(repo, f'gate = "{GREEN}"\n')
    assert cli.main(["ci", "log", "run.log"], ctx=Context(cwd=repo)) == 0
    assert "ok-marker" in (repo / "run.log").read_text()
    assert capsys.readouterr().out.splitlines()[0] == "ci: passed"


def test_failing_gate_exits_with_its_code_and_names_the_recipe(repo: Path, capsys) -> None:
    _project(repo, f'gate = "{RED}"\n[ci]\ngates = ["check", "test"]\n')
    assert cli.main(["ci", "log", "run.log"], ctx=Context(cwd=repo)) == 3
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "ci: failed in `check`"
    assert out[1:3] == ["check: failed", "test: not run"]


def test_gate_list_runs_in_order_and_stops_at_first_failure(repo: Path) -> None:
    _project(repo, f'gate = ["{GREEN}", "{RED}", "echo after-marker"]\n')
    assert cli.main(["ci", "log", "run.log"], ctx=Context(cwd=repo)) == 3
    text = (repo / "run.log").read_text()
    assert "ok-marker" in text
    assert "after-marker" not in text


def test_log_placeholder_is_substituted(repo: Path) -> None:
    _project(repo, "gate = \"sh -c 'echo done > {log}.marker'\"\n")
    assert cli.main(["ci", "log", "run.log"], ctx=Context(cwd=repo)) == 0
    assert (repo / "run.log.marker").read_text() == "done\n"


def test_pytest_summary_is_printed(repo: Path, capsys) -> None:
    _project(repo, 'gate = "sh -c \'echo \\"=== 1 failed, 2 passed in 0.12s ===\\"\'"\n')
    cli.main(["ci", "log", "run.log"], ctx=Context(cwd=repo))
    assert capsys.readouterr().out.splitlines()[-1] == "=== 1 failed, 2 passed in 0.12s ==="


def test_run_without_gate_refuses_naming_it(repo: Path) -> None:
    _project(repo, "")
    assert cli.main(["ci", "log", "run.log"], ctx=Context(cwd=repo)) == USAGE


def test_run_without_kit_toml_names_it(repo: Path) -> None:
    assert cli.main(["ci", "log", "run.log"], ctx=Context(cwd=repo)) == USAGE


def test_digest_reads_existing_log_without_kit_toml(repo: Path, capsys) -> None:
    (repo / "old.log").write_text("CLOUD-RUN: RED\nerror: x\nFAILED tests/test_a.py::test_b - boom\n")
    assert cli.main(["ci", "log", "old.log", "--digest"], ctx=Context(cwd=repo)) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "CLOUD-RUN: RED"
    assert "failed nodes: 1" in out
    assert "  tests/test_a.py::test_b" in out


def test_digest_missing_log_is_usage(repo: Path) -> None:
    assert cli.main(["ci", "log", "none.log", "--digest"], ctx=Context(cwd=repo)) == USAGE


def test_dash_log_is_refused(repo: Path) -> None:
    _project(repo, f'gate = "{GREEN}"\n')
    assert cli.main(["ci", "log", "--", "-x"], ctx=Context(cwd=repo)) == USAGE


def test_gate_statuses_before_and_after_the_failure() -> None:
    log = "error: Recipe `dead-code` failed\n"
    assert ci.gate_statuses(log, 1, ["check", "dead-code", "cov"]) == [
        ("check", "passed"),
        ("dead-code", "failed"),
        ("cov", "not run"),
    ]


def test_gate_statuses_without_a_failure_line_are_unknown() -> None:
    assert ci.gate_statuses("nothing\n", 1, ["check"]) == [("check", "unknown (no `just` failure line found in the log)")]


def test_digest_caps_failed_nodes_and_tail() -> None:
    text = "\n".join(f"FAILED tests/t_{n}.py::test_{n}" for n in range(12)) + "\n"
    lines = ci.digest(text).splitlines()
    assert lines[2] == "failed nodes: 12"
    assert lines[-1] == "  FAILED tests/t_11.py::test_11"
    assert "  ... 2 more" in lines
