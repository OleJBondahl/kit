"""`kit land drop BATCH RIDER`: a batch branch rebuilt without one --no-ff rider."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest
from landenv import Env, git, make_env

from kit_cli import cli

if TYPE_CHECKING:
    from pathlib import Path

    from landenv import Done

env = pytest.fixture(make_env)


def stack(env: Env, *riders: tuple[str, dict[str, str]], later: dict[str, str] | None = None) -> Path:
    """A work worktree on branch `batch` holding each rider as a --no-ff merge, then an optional plain commit."""
    for name, files in riders:
        env.rider(name, files)
    wt = env.root / "wt" / "batch"
    git(env.primary, "worktree", "add", "-q", "-b", "batch", str(wt), "main")
    for name, _ in riders:
        git(wt, "merge", "-q", "--no-ff", "-m", f"merge {name}", f"r/{name}")
    for path, text in (later or {}).items():
        (wt / path).write_text(text)
        env.commit(wt, path, msg="later")
    return wt


def drop(env: Env, wt: Path, rider: str, batch: str = "batch") -> Done:
    return env.kit("land", "drop", "--base", "main", batch, rider, cwd=wt)


def three(env: Env, later: dict[str, str] | None = None) -> Path:
    return stack(env, ("a", {"a.txt": "a\n"}), ("b", {"b.txt": "b\n"}), ("c", {"c.txt": "c\n"}), later=later)


def test_drops_the_middle_rider(env: Env) -> None:
    wt = three(env)
    done = drop(env, wt, "r/b")
    assert done.returncode == 0, done.stdout
    assert done.stdout.strip() == "batch-drop-r-b"
    assert git(wt, "branch", "--show-current") == "batch-drop-r-b"
    assert (wt / "a.txt").exists()
    assert (wt / "c.txt").exists()
    assert not (wt / "b.txt").exists()
    parents = git(wt, "log", "-1", "--format=%P").split()
    assert parents == [git(wt, "rev-parse", "HEAD^1"), git(wt, "rev-parse", "r/c")]
    assert git(wt, "rev-parse", "HEAD^1^2") == git(wt, "rev-parse", "r/a")
    assert git(wt, "rev-parse", "batch") != git(wt, "rev-parse", "HEAD")


def test_later_plain_commit_is_cherry_picked(env: Env) -> None:
    wt = three(env, later={"z.txt": "z\n"})
    assert drop(env, wt, "r/b").returncode == 0
    assert (wt / "z.txt").exists()
    assert not (wt / "b.txt").exists()


def test_refuses_a_rider_not_merged_no_ff(env: Env) -> None:
    wt = three(env)
    env.rider("d", {"d.txt": "d\n"})
    done = drop(env, wt, "r/d")
    assert done.returncode == 1
    assert "no --no-ff merge" in done.stdout
    assert "batch-drop-r-d" not in env.branches()


def test_refuses_when_a_later_commit_touches_the_riders_files(env: Env) -> None:
    wt = three(env, later={"b.txt": "b2\n"})
    done = drop(env, wt, "r/b")
    assert done.returncode == 1
    assert "b.txt" in done.stdout
    assert "batch-drop-r-b" not in env.branches()


def test_refuses_when_the_target_branch_exists(env: Env) -> None:
    wt = three(env)
    git(env.primary, "branch", "batch-drop-r-b", "main")
    done = drop(env, wt, "r/b")
    assert done.returncode == 1
    assert "already exists" in done.stdout


def test_conflict_in_a_replayed_merge_exits_3(env: Env) -> None:
    """a and c edit one line differently and c's merge was resolved by hand: replaying it without b conflicts again."""
    env.rider("a", {"shared.txt": "base\na\n"})
    env.rider("b", {"b.txt": "b\n"})
    env.rider("c", {"shared.txt": "base\nc\n"})
    wt = env.root / "wt" / "batch"
    git(env.primary, "worktree", "add", "-q", "-b", "batch", str(wt), "main")
    git(wt, "merge", "-q", "--no-ff", "-m", "merge a", "r/a")
    git(wt, "merge", "-q", "--no-ff", "-m", "merge b", "r/b")
    assert subprocess.run(["git", "-C", str(wt), "merge", "--no-ff", "-m", "merge c", "r/c"], capture_output=True, check=False).returncode == 1
    (wt / "shared.txt").write_text("base\nac\n")
    env.commit(wt, "shared.txt", msg="merge c")  # commit during a merge records both parents
    done = drop(env, wt, "r/b")
    assert done.returncode == 3, done.stdout
    assert "shared.txt" in done.stdout
    assert (wt / ".git").exists()
    assert git(wt, "ls-files", "--unmerged")


def test_replay_failing_without_a_conflict_is_refused_and_aborted(env: Env) -> None:
    """A later empty commit cannot be cherry-picked: exit 1, nothing left in progress."""
    wt = three(env)
    git(wt, "commit", "-q", "--allow-empty", "-m", "empty")
    done = drop(env, wt, "r/b")
    assert done.returncode == 1
    assert not git(wt, "ls-files", "--unmerged")
    assert git(wt, "status", "--porcelain") == ""


def test_dash_name_exits_2(env: Env) -> None:
    wt = three(env)
    assert env.kit("land", "drop", "--base", "main", "batch", "--", "-x", cwd=wt).returncode == 2
    assert env.kit("land", "drop", "--base", "main", "--", "-b", "r/b", cwd=wt).returncode == 2


def test_refuses_the_primary_checkout(env: Env) -> None:
    three(env)
    done = env.kit("land", "drop", "--base", "main", "batch", "r/b")
    assert done.returncode == 1


def test_help_works(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["land", "drop", "--help"])
    assert stopped.value.code == 0
    assert "BATCH" in capsys.readouterr().out
