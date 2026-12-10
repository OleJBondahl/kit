"""`kit git show` and `kit git contains` on a clone with an origin: run from the clone, with no `.kit.toml`."""

from __future__ import annotations

import os
import subprocess
import time
from typing import TYPE_CHECKING

import pytest

from kit_cli.cli import main
from kit_cli.config import Context

if TYPE_CHECKING:
    from pathlib import Path


def _git(cwd: Path, *args: str) -> str:
    # fixed git argv; the test passes only literal arguments
    return subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        check=True,
        text=True,
        capture_output=True,
    ).stdout


def _commit(cwd: Path, name: str, text: str) -> None:
    (cwd / name).write_text(text)
    _git(cwd, "add", name)
    _git(cwd, "commit", "-qm", name)


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone whose origin/main holds a.txt and whose HEAD adds b.txt on top."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _commit(origin, "a.txt", "a\n")
    clone_dir = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", str(origin), str(clone_dir))
    _commit(clone_dir, "b.txt", "b\n")
    return clone_dir


def _kit(clone: Path, *args: str) -> int:
    return main(["git", *args], ctx=Context(cwd=clone))


# --- show --------------------------------------------------------------------------------------


def test_show_prints_the_blob_at_a_ref(clone: Path, capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    assert _kit(clone, "show", "a.txt", "origin/main") == 0
    assert capsysbinary.readouterr().out == b"a\n"


def test_show_defaults_the_ref_to_origin_main(clone: Path, capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    assert _kit(clone, "show", "a.txt") == 0
    assert capsysbinary.readouterr().out == b"a\n"
    assert _kit(clone, "show", "b.txt") == 1


def test_show_says_absent_with_exit_1_for_a_path_the_ref_lacks(clone: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _kit(clone, "show", "b.txt", "origin/main") == 1
    assert capsys.readouterr().out == "absent\n"


def test_show_refuses_a_bad_ref_with_exit_2_not_absent(clone: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _kit(clone, "show", "a.txt", "origin/mian") == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "origin/mian" in captured.err
    assert "fetch it, or check the name" in captured.err


def test_show_writes_to_out_inside_the_default_state_directory_only(clone: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _kit(clone, "show", "b.txt", "HEAD", ".kit-state/probe/b.txt") == 0
    assert (clone / ".kit-state" / "probe" / "b.txt").read_text() == "b\n"
    assert capsys.readouterr().out.strip() == str(clone / ".kit-state" / "probe" / "b.txt")
    assert _kit(clone, "show", "b.txt", "HEAD", "../escape.txt") == 2
    assert not (clone.parent / "escape.txt").exists()


def test_show_uses_the_state_dir_of_kit_toml(clone: Path) -> None:
    (clone / ".kit.toml").write_text("state_dir = 'scratch'\n")
    assert _kit(clone, "show", "b.txt", "HEAD", "scratch/b.txt") == 0
    assert (clone / "scratch" / "b.txt").read_text() == "b\n"
    assert _kit(clone, "show", "b.txt", "HEAD", ".kit-state/b.txt") == 2


def test_show_notes_an_origin_main_fetched_over_ten_minutes_ago(clone: Path, capsys: pytest.CaptureFixture[str]) -> None:
    marker = clone / ".git" / "FETCH_HEAD"
    marker.write_text("")
    old = time.time() - 3600
    os.utime(marker, (old, old))
    _kit(clone, "show", "a.txt", "origin/main")
    assert "fetched 60 min ago" in capsys.readouterr().err
    marker.touch()
    _kit(clone, "show", "a.txt", "origin/main")
    assert capsys.readouterr().err == ""
    _kit(clone, "show", "a.txt", "HEAD")
    assert capsys.readouterr().err == ""


def test_show_refuses_a_name_that_starts_with_a_dash(clone: Path) -> None:
    assert main(["git", "show", "--", "-x"], ctx=Context(cwd=clone)) == 2


def test_show_help_names_the_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["git", "show", "--help"])
    assert stopped.value.code == 0
    assert "exit codes" in capsys.readouterr().out


# --- contains ----------------------------------------------------------------------------------


def test_contains_tells_an_ancestor_from_a_commit_off_the_ref(clone: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = _git(clone, "rev-parse", "origin/main").strip()
    head = _git(clone, "rev-parse", "HEAD").strip()
    assert _kit(clone, "contains", base) == 0
    assert capsys.readouterr().out == "contained\n"
    assert _kit(clone, "contains", head) == 1
    assert capsys.readouterr().out == "not contained\n"
    assert _kit(clone, "contains", base, "HEAD") == 0
    assert _kit(clone, "contains", "nonsense") == 2


def test_contains_refuses_a_name_that_starts_with_a_dash(clone: Path) -> None:
    assert main(["git", "contains", "--", "-x"], ctx=Context(cwd=clone)) == 2
