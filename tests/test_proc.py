"""`kit proc stop`: each refusal leaves a real `sleep` alive; the stop paths end it.

Targets are real processes started with their cwd under the test's tmp folder. The allowed root is
the parent of the test repository (the tmp folder), so nothing outside the test is ever signalled.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from kit_cli import cli
from kit_cli.config import Context
from kit_cli.errors import KitError
from kit_cli.verbs import proc

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

REAL = Path("/proc")
_FAKE_OWN = 99999991
_OUTSIDE = Path("/")  # never under the tmp folder, so never inside the allowed root


@pytest.fixture
def spawn() -> Iterator[Callable[..., subprocess.Popen[str]]]:
    started: list[subprocess.Popen[str]] = []

    def start(cwd: Path, argv: tuple[str, ...] = ("sleep", "30")) -> subprocess.Popen[str]:
        process = subprocess.Popen(argv, cwd=cwd, start_new_session=True, stdout=subprocess.PIPE, text=True)
        started.append(process)
        return process

    try:
        yield start
    finally:
        for process in started:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()


def _fake_pid(proc_dir: Path, pid: int, *, ppid: int = 1, uid: int | None = None, cwd: Path | None = None) -> None:
    folder = proc_dir / str(pid)
    folder.mkdir(parents=True)
    (folder / "stat").write_text(f"{pid} (fake) S {ppid} 0 0 0 -1 0\n", encoding="utf-8")
    real = os.getuid() if uid is None else uid
    (folder / "status").write_text(f"Name:\tfake\nUid:\t{real}\t{real}\t{real}\t{real}\n", encoding="utf-8")
    if cwd is not None:
        (folder / "cwd").symlink_to(cwd)


def _stop(repo: Path, capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    """Run `kit proc stop ARGV` in REPO; return (exit code, stderr)."""
    code = cli.main(["proc", "stop", *argv], ctx=Context(cwd=repo))
    return code, capsys.readouterr().err


def _refused(repo: Path, capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    code, err = _stop(repo, capsys, *argv)
    assert code == 1
    return err


# --- PIDs only ---------------------------------------------------------------------------------


def test_a_name_instead_of_a_pid_is_refused(repo, spawn, capsys):
    target = spawn(repo)
    assert "pass PIDs only" in _refused(repo, capsys, "sleep")
    assert target.poll() is None


@pytest.mark.parametrize("flag", ["-9", "-KILL"])
def test_a_signal_flag_after_separator_is_refused(repo, spawn, capsys, flag):
    target = spawn(repo)
    assert "pass PIDs only" in _refused(repo, capsys, "--", flag, str(target.pid))
    assert target.poll() is None


# --- the PID floor -----------------------------------------------------------------------------


def test_pid_1_is_refused_and_a_listed_process_survives(repo, spawn, capsys):
    target = spawn(repo)
    assert "never stopped" in _refused(repo, capsys, str(target.pid), "1")
    assert target.poll() is None


# --- this process and its ancestors ------------------------------------------------------------


def test_own_pid_is_refused(repo, capsys):
    assert "ancestors" in _refused(repo, capsys, str(os.getpid()))


def test_own_parent_is_refused(repo, capsys):
    assert "ancestors" in _refused(repo, capsys, str(os.getppid()))


# --- real uid ----------------------------------------------------------------------------------


def test_another_users_process_is_refused(spawn, repo, tmp_path):
    target = spawn(repo)
    fake = tmp_path / "fakeproc"
    _fake_pid(fake, target.pid, uid=os.getuid() + 1, cwd=repo)
    with pytest.raises(KitError, match="another user"):
        proc.check_same_uid([target.pid], fake, os.getuid())
    assert target.poll() is None


# --- cwd inside the allowed root ---------------------------------------------------------------


def test_a_cwd_outside_the_root_is_refused(repo, spawn, capsys):
    target = spawn(_OUTSIDE)
    assert "outside" in _refused(repo, capsys, str(target.pid))
    assert target.poll() is None


def test_an_unreadable_cwd_is_refused(spawn, repo, tmp_path):
    target = spawn(repo)
    fake = tmp_path / "fakeproc"
    _fake_pid(fake, target.pid, cwd=None)
    with pytest.raises(KitError, match="cannot read the cwd"):
        proc.check_in_roots([target.pid], fake, (tmp_path,))
    assert target.poll() is None


def test_a_sibling_worktree_of_the_repo_is_allowed(repo, spawn, tmp_path, capsys):
    sibling = tmp_path / "proj-wt"
    sibling.mkdir()
    target = spawn(sibling)
    assert cli.main(["proc", "stop", str(target.pid)], ctx=Context(cwd=repo)) == 0
    assert target.wait(timeout=5) == -signal.SIGTERM


def test_run_outside_any_repository_uses_the_cwd_parent(tmp_path, spawn, capsys):
    loose = tmp_path / "loose"
    loose.mkdir()
    target = spawn(loose)
    assert cli.main(["proc", "stop", str(target.pid)], ctx=Context(cwd=loose)) == 0
    assert target.wait(timeout=5) == -signal.SIGTERM


# --- --force-after -----------------------------------------------------------------------------


def test_force_after_below_five_is_refused(repo, spawn, capsys):
    target = spawn(repo)
    assert "--force-after 3" in _refused(repo, capsys, "--force-after", "3", str(target.pid))
    assert target.poll() is None


def test_force_after_that_is_not_a_whole_number_is_a_usage_error(repo, spawn, capsys):
    target = spawn(repo)
    with pytest.raises(SystemExit) as info:
        cli.main(["proc", "stop", "--force-after", "soon", str(target.pid)], ctx=Context(cwd=repo))
    assert info.value.code == 2
    assert target.poll() is None


# --- --tree: one refused descendant refuses the whole call -------------------------------------


def _wait_for_child(pid: int) -> int:
    for _ in range(100):
        found = [p for p in proc.descendants([pid], REAL) if p != pid]
        if found:
            return int(found[0])
        time.sleep(0.05)
    msg = f"no child of {pid} appeared"
    raise AssertionError(msg)


def test_tree_with_one_descendant_outside_the_root_signals_nothing(repo, spawn, capsys):
    parent = spawn(repo, ("sh", "-c", "(cd / && exec sleep 30) & wait"))
    child = _wait_for_child(parent.pid)
    assert "outside" in _refused(repo, capsys, "--tree", str(parent.pid))
    assert parent.poll() is None
    assert proc.is_alive(child, REAL)


# --- stop paths --------------------------------------------------------------------------------


def test_an_allowed_pid_is_stopped(repo, spawn, capsys):
    target = spawn(repo)
    assert cli.main(["proc", "stop", str(target.pid)], ctx=Context(cwd=repo)) == 0
    assert f"stopped: {target.pid}" in capsys.readouterr().out
    assert target.wait(timeout=5) == -signal.SIGTERM


def test_check_leaves_the_process_alive(repo, spawn, capsys):
    target = spawn(repo)
    assert cli.main(["proc", "stop", "--check", str(target.pid)], ctx=Context(cwd=repo)) == 0
    assert f"{target.pid} alive" in capsys.readouterr().out
    assert target.poll() is None


def test_tree_stops_the_child(repo, spawn):
    parent = spawn(repo, ("sh", "-c", "sleep 30 & wait"))
    child = _wait_for_child(parent.pid)
    assert cli.main(["proc", "stop", "--tree", str(parent.pid)], ctx=Context(cwd=repo)) == 0
    assert parent.wait(timeout=5) is not None
    assert not proc.is_alive(child, REAL)


def test_force_after_kills_a_process_that_ignores_sigterm(repo, spawn, capsys):
    target = spawn(repo, ("sh", "-c", 'trap "" TERM; echo ready; while :; do sleep 1; done'))
    assert target.stdout is not None
    assert target.stdout.readline().strip() == "ready"
    assert cli.main(["proc", "stop", "--force-after", "5", str(target.pid)], ctx=Context(cwd=repo)) == 0
    assert target.wait(timeout=5) == -signal.SIGKILL
    assert "stopped" in capsys.readouterr().out


# --- a PID that exits between the listing and the checks ----------------------------------------


def test_a_pid_that_vanished_before_the_cwd_read_is_skipped(repo, tmp_path):
    fake = tmp_path / "fakeproc"
    fake.mkdir()
    proc.check_in_roots([2_000_000_000], fake, (repo,))


def test_a_pid_that_vanished_before_the_uid_read_is_skipped(tmp_path):
    fake = tmp_path / "fakeproc"
    fake.mkdir()
    proc.check_same_uid([2_000_000_000], fake, os.getuid())


def test_a_live_pid_with_an_unreadable_uid_is_still_refused(spawn, tmp_path):
    target = spawn(tmp_path)
    fake = tmp_path / "fakeproc"
    _fake_pid(fake, target.pid, cwd=tmp_path)
    (fake / str(target.pid) / "status").unlink()
    with pytest.raises(KitError, match="cannot read the owner"):
        proc.check_same_uid([target.pid], fake, os.getuid())


def test_a_live_pid_with_an_unreadable_cwd_is_still_refused_by_the_roots_check(spawn, tmp_path):
    target = spawn(tmp_path)
    fake = tmp_path / "fakeproc"
    _fake_pid(fake, target.pid)
    with pytest.raises(KitError, match="cannot read the cwd"):
        proc.check_in_roots([target.pid], fake, (tmp_path,))


def test_an_exiting_pid_that_released_its_cwd_is_skipped(spawn, tmp_path):
    target = spawn(tmp_path)
    fake = tmp_path / "fakeproc"
    _fake_pid(fake, target.pid)
    (fake / str(target.pid) / "stat").write_text(f"{target.pid} (fake) R 1 0 0 0 -1 4\n", encoding="utf-8")  # 4: PF_EXITING
    proc.check_in_roots([target.pid], fake, (tmp_path,))


def test_another_users_live_pid_counts_as_alive(tmp_path, monkeypatch):
    fake = tmp_path / "fakeproc"
    _fake_pid(fake, 4242)

    def deny(pid: int, sig: int) -> None:
        raise PermissionError

    monkeypatch.setattr(os, "kill", deny)
    assert proc.is_alive(4242, fake)
