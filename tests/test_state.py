import io
import re
import subprocess
from pathlib import Path

import pytest

from kit_cli import cli
from kit_cli.config import Context
from kit_cli.errors import USAGE

HEADING = "## LOG (newest first)"
BODY = f"# State\n\nintro\n\n{HEADING}\n- 2026-01-01 09:00 old\n- 2026-01-01 08:00 older\n\n## Other\ntail\n"
STAMP = r"- \d{4}-\d{2}-\d{2} \d{2}:\d{2} "


def _state(repo: Path, body: str | None = BODY, state_dir: str = ".kit-state") -> Path:
    """Write `.kit.toml` and the state file under its state directory; return the file."""
    (repo / ".kit.toml").write_text(f'kit = "0.2.0"\nstate_dir = "{state_dir}"\n')
    path = repo / state_dir / "ORCHESTRATOR-STATE.md"
    if body is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body.encode())
    return path


def _log(repo: Path, *args: str) -> int:
    return cli.main(["state", "log", *args], ctx=Context(cwd=repo))


def test_insert_goes_first_under_heading_and_keeps_every_other_byte(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _state(repo)
    assert _log(repo, "did a thing") == 0
    new = path.read_bytes().decode()
    stamped = new.split(f"{HEADING}\n", 1)[1].splitlines()[0]
    assert re.fullmatch(STAMP + "did a thing", stamped)
    assert new == BODY.replace(f"{HEADING}\n", f"{HEADING}\n{stamped}\n")
    assert capsys.readouterr().out == f"logged: {stamped}\n"


def test_insert_keeps_crlf_endings(repo: Path) -> None:
    path = _state(repo, BODY.replace("\n", "\r\n"))
    assert _log(repo, "x") == 0
    new = path.read_bytes().decode()
    assert re.search(f"{re.escape(HEADING)}\r\n{STAMP}x\r\n- 2026-01-01 09:00 old\r\n", new)


def test_custom_state_dir_is_read_from_project_file(repo: Path) -> None:
    path = _state(repo, state_dir="notes")
    assert _log(repo, "x") == 0
    assert re.search(STAMP + "x", path.read_text())


def test_line_of_exactly_400_characters_is_accepted(repo: Path) -> None:
    path = _state(repo)
    assert _log(repo, "x" * 400) == 0
    assert "x" * 400 in path.read_text()


def test_line_over_400_characters_is_refused(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _state(repo)
    assert _log(repo, "x" * 401) == 1
    assert "over the 400 limit" in capsys.readouterr().err
    assert path.read_bytes().decode() == BODY


@pytest.mark.parametrize("line", ["", "   ", "\t"])
def test_refuses_blank_line(repo: Path, line: str, capsys: pytest.CaptureFixture[str]) -> None:
    path = _state(repo)
    assert _log(repo, line) == 1
    assert "empty or blank" in capsys.readouterr().err
    assert path.read_bytes().decode() == BODY


@pytest.mark.parametrize("line", ["a\nb", "a\rb"])
def test_refuses_line_with_a_newline(repo: Path, line: str, capsys: pytest.CaptureFixture[str]) -> None:
    path = _state(repo)
    assert _log(repo, line) == 1
    assert "contains a newline" in capsys.readouterr().err
    assert path.read_bytes().decode() == BODY


def test_refuses_missing_state_file(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _state(repo, body=None)
    assert _log(repo, "x") == 1
    assert "is missing" in capsys.readouterr().err
    assert not path.exists()


def test_refuses_missing_heading(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _state(repo, BODY.replace(HEADING, "## LOG"))
    assert _log(repo, "x") == 1
    assert "not found" in capsys.readouterr().err
    assert path.read_bytes().decode() == BODY.replace(HEADING, "## LOG")


def test_refuses_heading_present_twice(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _state(repo, BODY + f"{HEADING}\n")
    assert _log(repo, "x") == 1
    assert "appears 2 times" in capsys.readouterr().err
    assert path.read_bytes().decode() == BODY + f"{HEADING}\n"


def test_refuses_in_a_linked_worktree(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _state(repo)
    linked = tmp_path / "linked"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "other", str(linked)], cwd=repo, check=True)
    assert _log(linked, "x") == 1
    assert "primary checkout" in capsys.readouterr().err
    assert (repo / ".kit-state" / "ORCHESTRATOR-STATE.md").read_bytes().decode() == BODY


def test_dash_reads_the_line_from_stdin(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _state(repo)
    monkeypatch.setattr("sys.stdin", io.StringIO("from stdin\n"))
    assert _log(repo, "-") == 0
    assert re.search(STAMP + "from stdin\n", path.read_text())


def test_missing_project_file_exits_2_naming_it(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _log(repo, "x") == USAGE
    assert ".kit.toml" in capsys.readouterr().err
