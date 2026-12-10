import re
import threading
from pathlib import Path

from kit_cli import cli
from kit_cli.config import Context
from kit_cli.errors import USAGE
from kit_cli.verbs import wait


def test_returns_the_matching_line_at_once(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    log.write_text("start\nCLOUD-RUN: GREEN\n")
    assert wait.wait(log, re.compile("CLOUD-RUN"), 1) == (0, "CLOUD-RUN: GREEN")


def test_times_out_with_exit_1(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    log.write_text("start\n")
    code, text = wait.wait(log, re.compile("never"), 0.0, poll=0.01)
    assert code == 1
    assert "timed out" in text


def test_missing_log_is_exit_2(tmp_path: Path) -> None:
    assert wait.wait(tmp_path / "none.log", re.compile("x"), 1)[0] == 2


def test_sees_a_line_written_while_it_waits(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    log.write_text("start\n")
    writer = threading.Timer(0.1, lambda: log.write_text("start\ndone\n"))
    writer.start()
    try:
        assert wait.wait(log, re.compile("done"), 1, poll=0.02) == (0, "done")
    finally:
        writer.join()


def test_cli_prints_the_match_and_runs_without_a_project_file(tmp_path: Path, capsys) -> None:
    (tmp_path / "x.log").write_text("ok\n")
    assert cli.main(["wait", "x.log", "ok", "--minutes", "0.1"], ctx=Context(cwd=tmp_path)) == 0
    assert capsys.readouterr().out == "ok\n"


def test_cli_timeout_is_a_refusal_with_exit_1(tmp_path: Path, capsys) -> None:
    (tmp_path / "x.log").write_text("ok\n")
    assert cli.main(["wait", "x.log", "never", "--minutes", "0"], ctx=Context(cwd=tmp_path)) == 1
    assert "timed out" in capsys.readouterr().err


def test_cli_missing_log_is_exit_2(tmp_path: Path, capsys) -> None:
    assert cli.main(["wait", "none.log", "x"], ctx=Context(cwd=tmp_path)) == 2
    assert "no such log" in capsys.readouterr().err


def test_cli_refuses_a_bad_pattern(tmp_path: Path, capsys) -> None:
    (tmp_path / "x.log").write_text("ok\n")
    assert cli.main(["wait", "x.log", "("], ctx=Context(cwd=tmp_path)) == USAGE
    assert "bad PATTERN" in capsys.readouterr().err


def test_a_log_name_starting_with_a_dash_is_refused_with_exit_2(tmp_path: Path, capsys) -> None:
    assert cli.main(["wait", "--", "-x.log", "x"], ctx=Context(cwd=tmp_path)) == USAGE
    assert "looks like an option" in capsys.readouterr().err
