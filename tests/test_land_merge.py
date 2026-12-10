"""`kit land run`: conflicts of goldens (--regen, --golden) and of listed paths (--resolve), and `kit land archive`."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from landenv import STATE, Env, git, make_env

if TYPE_CHECKING:
    from pathlib import Path

    from landenv import Done

env = pytest.fixture(make_env)

REGEN = "sh -c 'cat src_a.txt src_b.txt > golds/g.txt; cp extra.txt golds/h.txt'"
GEN = "sh -c 'cat src_a.txt src_b.txt > golds/g.txt'"


def golden_env(env: Env, branch_files: dict[str, str], main_files: dict[str, str]) -> Path:
    """Base holds src_a, src_b, extra and golds/g, golds/h; the branch and main each edit some."""
    base = {"src_a.txt": "a0\n", "src_b.txt": "b0\n", "extra.txt": "h0\n", "golds/g.txt": "a0\nb0\n", "golds/h.txt": "h0\n"}
    for path, text in base.items():
        (env.primary / path).parent.mkdir(exist_ok=True)
        (env.primary / path).write_text(text)
    env.commit(env.primary, *base, msg="goldens")
    git(env.primary, "push", "-q", "origin", "main")
    wt = env.rider("a", branch_files)
    env.other_push(main_files)
    return wt


def conflict_env(env: Env, extra_branch: dict[str, str], extra_main: dict[str, str]) -> None:
    golden_env(
        env,
        {"src_a.txt": "a1\n", "golds/g.txt": "a1\nb0\n", **extra_branch},
        {"src_b.txt": "b1\n", "golds/g.txt": "a0\nb1\n", **extra_main},
    )


def land_golden(env: Env, regen: str = REGEN) -> Done:
    return env.land("r/a", extra=("--regen", regen, "--golden", "golds/*"))


def test_all_golden_conflict_is_regenerated(env: Env) -> None:
    conflict_env(env, {}, {})
    done = land_golden(env)
    assert done.returncode == 0, done.stdout
    assert "GOLDEN-CONFLICT regenerated ['golds/g.txt']" in done.stdout
    assert git(env.origin, "show", "main:golds/g.txt") == "a1\nb1"
    assert "merge fix: goldens regenerated" in git(env.origin, "log", "--format=%s", "main")


def test_regen_and_golden_default_from_config(env: Env) -> None:
    env.set_config(env.config(extra=f'[land]\nregen = "{REGEN}"\ngolden = ["golds/*"]\n', pre_gate=None))
    conflict_env(env, {}, {})
    done = env.land("r/a")
    assert done.returncode == 0, done.stdout
    assert "GOLDEN-CONFLICT regenerated" in done.stdout


def test_regen_without_golden_exits_2(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    done = env.land("r/a", extra=("--regen", REGEN))
    assert done.returncode == 2
    assert "go together" in done.stdout


def test_mixed_conflict_exits_3(env: Env) -> None:
    conflict_env(env, {"shared.txt": "branch\n"}, {"shared.txt": "main\n"})
    done = land_golden(env)
    assert done.returncode == 3, done.stdout
    assert "shared.txt" in done.stdout
    assert "GOLDEN-CONFLICT" not in done.stdout


def test_golden_moved_by_neither_side_exits_3(env: Env) -> None:
    conflict_env(env, {}, {})
    env.other_push({"extra.txt": "drift\n"})  # REGEN copies it into golds/h.txt
    done = land_golden(env)
    assert done.returncode == 3, done.stdout
    assert "golds/h.txt" in done.stdout
    assert "drift" not in git(env.origin, "show", "main:golds/h.txt")


def test_failing_regen_exits_3(env: Env) -> None:
    conflict_env(env, {}, {})
    done = land_golden(env, "sh -c 'exit 5'")
    assert done.returncode == 3, done.stdout
    assert "regen failed (exit 5)" in done.stdout


def resolve_args(cmd: str = GEN) -> tuple[str, ...]:
    return ("--resolve", f"golds/g.txt={cmd}")


def test_resolve_listed_conflict_lands_single(env: Env) -> None:
    conflict_env(env, {}, {})
    done = env.land("r/a", extra=resolve_args())
    assert done.returncode == 0, done.stdout
    assert "RESOLVED r/a: ['golds/g.txt']" in done.stdout
    assert git(env.origin, "show", "main:golds/g.txt") == "a1\nb1"


def test_resolve_listed_conflict_lands_in_batch(env: Env) -> None:
    conflict_env(env, {}, {})
    env.rider("b", {"b.txt": "b"})
    done = env.land("r/a", "r/b", extra=resolve_args())
    assert done.returncode == 0, done.stdout
    assert "RESOLVED r/a" in done.stdout
    assert "DROPPED" not in done.stdout
    assert git(env.origin, "show", "main:golds/g.txt") == "a1\nb1"


def test_resolve_plus_unlisted_conflict_exits_3(env: Env) -> None:
    conflict_env(env, {"shared.txt": "branch\n"}, {"shared.txt": "main\n"})
    done = env.land("r/a", extra=resolve_args())
    assert done.returncode == 3, done.stdout
    assert "RESOLVED" not in done.stdout


def test_resolve_plus_unlisted_conflict_drops_in_batch(env: Env) -> None:
    conflict_env(env, {"shared.txt": "branch\n"}, {"shared.txt": "main\n"})
    env.rider("b", {"b.txt": "b"})
    done = env.land("r/a", "r/b", extra=resolve_args())
    assert "DROPPED r/a" in done.stdout
    assert "RESOLVED" not in done.stdout
    assert "b.txt" in env.origin_files()
    assert "r/a" in env.branches()


def test_failing_resolve_cmd_exits_3(env: Env) -> None:
    conflict_env(env, {}, {})
    done = env.land("r/a", extra=resolve_args("sh -c 'exit 5'"))
    assert done.returncode == 3, done.stdout
    assert "failed (exit 5)" in done.stdout
    assert not (env.root / "wt" / "a" / ".git" / "MERGE_HEAD").exists()


def test_failing_resolve_cmd_drops_in_batch(env: Env) -> None:
    conflict_env(env, {}, {})
    env.rider("b", {"b.txt": "b"})
    done = env.land("r/a", "r/b", extra=resolve_args("sh -c 'exit 5'"))
    assert "DROPPED r/a" in done.stdout
    assert "failed (exit 5)" in done.stdout
    assert "b.txt" in env.origin_files()


def test_resolve_without_a_command_exits_2(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    assert env.land("r/a", extra=("--resolve", "nocommand")).returncode == 2


def test_archive_skips_venv_sqlite_and_nested_repositories(env: Env) -> None:
    wt = env.rider("a", {"a.txt": "a\n"})
    (wt / STATE / ".venv" / "lib").mkdir(parents=True)
    (wt / STATE / ".venv" / "lib" / "x.py").write_text("x")
    (wt / STATE / "db.sqlite").write_text("x")
    (wt / STATE / "note.md").write_text("n")
    (wt / STATE / "clone" / ".git").mkdir(parents=True)
    (wt / STATE / "clone" / "f.txt").write_text("f")
    done = env.kit("land", "archive", str(wt))
    assert done.returncode == 0, done.stdout
    kept = sorted(p.name for p in (env.primary / STATE / "done" / "a").rglob("*") if p.is_file())
    assert kept == ["note.md", "note.txt"]
    assert "archived 2 files" in done.stdout


def test_archive_copies_state_and_changes_nothing_else(env: Env) -> None:
    wt = env.rider("a", {"a.txt": "a\n"})
    done = env.kit("land", "archive", "--state", STATE, str(wt))
    assert done.returncode == 0, done.stdout
    assert "archived 1 files" in done.stdout
    assert (env.primary / STATE / "done" / "a" / "note.txt").read_text() == "a"
    assert wt.exists()
    assert "r/a" in env.branches()


def test_archive_refuses_in_a_linked_worktree(env: Env) -> None:
    wt = env.rider("a", {"a.txt": "a\n"})
    done = env.kit("land", "archive", "--state", STATE, str(wt), cwd=wt)
    assert done.returncode == 1
    assert not (env.primary / STATE / "done").exists()


def test_archive_dash_name_exits_2(env: Env) -> None:
    assert env.kit("land", "archive", "--", "-x").returncode == 2


@pytest.mark.parametrize("args", [["land", "archive"]])
def test_archive_without_kit_toml_exits_2(env: Env, args: list[str]) -> None:
    (env.primary / ".kit.toml").unlink()
    done = env.kit(*args, "--", str(env.root))
    assert done.returncode == 2
    assert ".kit.toml" in done.stdout
