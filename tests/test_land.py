"""`kit land run`: single and batch landings, the gate, the pre-gate and the stops."""

from __future__ import annotations

import json
import os
import re

import pytest
from landenv import PRE_GATE, STATE, Env, git, make_env

from kit_cli import cli

env = pytest.fixture(make_env)


def test_single_lands_and_cleans_up(env: Env) -> None:
    wt = env.rider("a", {"a.txt": "a\n"})
    done = env.land("r/a")
    assert done.returncode == 0, done.stdout
    assert "GATE green (exit 0)" in done.stdout
    assert "LANDED r/a as main " in done.stdout
    assert "primary pulled" in done.stdout
    assert "a.txt" in env.origin_files()
    assert (env.primary / "a.txt").exists()
    assert (env.primary / STATE / "done" / "a" / "note.txt").read_text() == "a"
    assert not wt.exists()
    assert "r/a" not in env.branches()
    assert "r/a" not in git(env.origin, "branch", "--format=%(refname:short)").split()
    assert env.gate_runs() == 1


def test_gate_and_state_default_from_config(env: Env) -> None:
    env.set_config(env.config(extra=f"gate = {json.dumps(env.gate)}\n"))
    env.rider("a", {"a.txt": "a\n"})
    done = env.land("r/a", gate=False)
    assert done.returncode == 0, done.stdout
    assert env.gate_runs() == 1
    assert (env.primary / STATE / "done" / "a" / "note.txt").exists()


def test_gate_list_runs_in_order_and_stops_at_the_first_failure(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    first = f"sh -c 'echo one >> {env.mark}; exit 3'"
    done = env.land("r/a", extra=("--gate", first), gate=False)
    assert done.returncode == 4, done.stdout
    assert env.mark.read_text().split() == ["one"]
    ok = env.land("r/a", extra=("--gate", f"sh -c 'echo two >> {env.mark}'", "--gate", env.gate), gate=False)
    assert ok.returncode == 0, ok.stdout
    assert env.mark.read_text().split() == ["one", "two", "gate"]


def test_no_gate_anywhere_exits_2(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    done = env.land("r/a", gate=False)
    assert done.returncode == 2
    assert "no gate" in done.stdout


def test_primary_edit_byte_equal_to_landed_is_dropped_and_pulled(env: Env) -> None:
    env.rider("a", {"shared.txt": "landed\n"})
    (env.primary / "shared.txt").write_text("landed\n")
    done = env.land("r/a")
    assert done.returncode == 0, done.stdout
    assert "primary pulled (dropped 1" in done.stdout
    assert git(env.primary, "status", "--porcelain") == ""
    assert git(env.primary, "rev-parse", "HEAD") == git(env.origin, "rev-parse", "main")


def test_primary_edit_differing_from_landed_is_kept_not_pulled(env: Env) -> None:
    env.rider("a", {"shared.txt": "landed\n"})
    (env.primary / "shared.txt").write_text("mine\n")
    done = env.land("r/a")
    assert "NOT PULLED" in done.stdout
    assert "shared.txt" in done.stdout
    assert (env.primary / "shared.txt").read_text() == "mine\n"
    assert git(env.primary, "rev-parse", "HEAD") != git(env.origin, "rev-parse", "main")


def test_single_red_pushes_nothing(env: Env) -> None:
    wt = env.rider("a", {"BAD": "x\n"})
    done = env.land("r/a")
    assert done.returncode == 4, done.stdout
    assert "GATE red (exit 1)" in done.stdout
    assert "BAD" not in env.origin_files()
    assert wt.exists()
    assert "r/a" in env.branches()


def test_no_gate_fast_forward_still_gates_an_unrecorded_tree(env: Env) -> None:
    """--no-gate on a fast-forward once landed an untested tree."""
    wt = env.rider("a", {"BAD": "x\n"})
    done = env.land("r/a", extra=("--no-gate",))
    assert done.returncode == 4, done.stdout
    assert "BAD" not in env.origin_files()
    assert wt.exists()
    assert env.gate_runs() == 1


def test_no_gate_refused_on_a_merge_and_on_a_batch(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    env.other_push({"o.txt": "o\n"})
    assert env.land("r/a", extra=("--no-gate",)).returncode == 1
    env.rider("b", {"b.txt": "b\n"})
    assert env.land("r/a", "r/b", extra=("--no-gate",)).returncode == 1
    assert env.gate_runs() == 0


def test_dirty_worktree_is_refused(env: Env) -> None:
    wt = env.rider("a", {"a.txt": "a\n"})
    (wt / "a.txt").write_text("dirty\n")
    done = env.land("r/a")
    assert done.returncode == 1
    assert "dirty" in done.stdout
    assert env.gate_runs() == 0


def test_no_worktree_on_branch_is_refused(env: Env) -> None:
    done = env.land("r/none")
    assert done.returncode == 1
    assert "no worktree is on r/none" in done.stdout


def test_single_merges_moved_base(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    env.other_push({"o.txt": "o\n"})
    done = env.land("r/a")
    assert done.returncode == 0, done.stdout
    assert {"a.txt", "o.txt"} <= env.origin_files()


def test_batch_lands_all_in_one_gate(env: Env) -> None:
    for name in "abc":
        env.rider(name, {f"{name}.txt": name})
    done = env.land("r/a", "r/b", "r/c")
    assert done.returncode == 0, done.stdout
    assert {"a.txt", "b.txt", "c.txt"} <= env.origin_files()
    assert env.gate_runs() == 1
    assert done.stdout.count("LANDED ") == 3
    assert "BATCH 3/3 landed" in done.stdout
    assert not {"r/a", "r/b", "r/c"} & env.branches()
    for name in "abc":
        assert (env.primary / STATE / "done" / name / "note.txt").exists()
        assert not (env.root / "wt" / name).exists()
    assert len(git(env.origin, "log", "--merges", "--format=%s", "main").splitlines()) == 3


def test_batch_red_pushes_nothing_and_lands_good_riders_alone(env: Env) -> None:
    env.rider("a", {"a.txt": "a"})
    bad = env.rider("b", {"BAD": "x"})
    env.rider("c", {"c.txt": "c"})
    done = env.land("r/a", "r/b", "r/c")
    assert done.returncode == 8, done.stdout
    files = env.origin_files()
    assert "BAD" not in files
    assert {"a.txt", "c.txt"} <= files
    assert env.gate_runs() == 4  # one batch gate, then one per rider
    assert bad.exists()
    assert "r/b" in env.branches()
    assert not {"r/a", "r/c"} & env.branches()


def test_batch_conflicting_rider_drops_out(env: Env) -> None:
    env.rider("a", {"shared.txt": "from a\n"})
    env.rider("b", {"b.txt": "b"})
    c = env.rider("c", {"shared.txt": "from c\n"})
    done = env.land("r/a", "r/b", "r/c")
    assert done.returncode == 8, done.stdout
    assert "DROPPED r/c" in done.stdout
    assert env.gate_runs() == 1
    assert "b.txt" in env.origin_files()
    assert git(env.origin, "show", "main:shared.txt") == "from a"
    assert c.exists()
    assert "r/c" in env.branches()
    assert not {"r/a", "r/b"} & env.branches()


def test_each_attempt_writes_its_own_log(env: Env) -> None:
    env.rider("a", {"BAD": "x\n"})
    first = env.land("r/a")
    second = env.land("r/a")
    assert first.returncode == second.returncode == 4
    assert f"[log: {env.root / 'land.log'}]" in first.stdout
    assert f"[log: {env.root / 'land-1.log'}]" in second.stdout
    assert (env.root / "land.log").exists()
    assert (env.root / "land-1.log").exists()


@pytest.mark.parametrize("code", [75, 77, 78])
def test_a_pre_gate_that_did_not_run_stops_with_7_naming_the_gate(env: Env, code: int) -> None:
    env.rider("a", {"a.txt": "a\n"})
    env.pre_gate(code, "no capacity")
    done = env.land("r/a")
    assert done.returncode == 7, done.stdout
    assert f"pre-gate not run (exit {code})" in done.stdout
    assert "no capacity" in done.stdout
    assert env.gate_runs() == 0
    assert "a.txt" not in env.origin_files()


def test_failing_pre_gate_stops_with_10_before_the_gate(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    env.pre_gate(1, "no root line")
    done = env.land("r/a")
    assert done.returncode == 10, done.stdout
    assert "pre-gate refused (exit 1)" in done.stdout
    assert "no root line" in done.stdout
    assert env.gate_runs() == 0
    assert "a.txt" not in env.origin_files()


def test_configured_pre_gate_runs_once_then_gates(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    done = env.land("r/a")
    assert done.returncode == 0, done.stdout
    assert env.gate_runs() == 1
    assert env.pre_gate_runs() == 1


def test_pre_gate_accepts_extra_args_after_the_configured_command(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    done = env.land("r/a", pre_gates=(f"{PRE_GATE} --admit NODE",))
    assert done.returncode == 0, done.stdout
    assert env.pre_ran.read_text().strip() == "pre-gates origin/main --admit NODE"


@pytest.mark.parametrize(
    "pre_gates",
    [(PRE_GATE, PRE_GATE), ("true",), ("just pre-gates origin/other",), ("just pre-gates",)],
    ids=["two", "other-command", "wrong-base", "no-base"],
)
def test_pre_gate_other_than_the_configured_one_exits_12(env: Env, pre_gates: tuple[str, ...]) -> None:
    """A8: land.pre_gate is set and the caller passes another."""
    env.rider("a", {"a.txt": "a\n"})
    done = env.land("r/a", pre_gates=pre_gates)
    assert done.returncode == 12, done.stdout
    assert "land.pre_gate" in done.stdout
    assert env.pre_gate_runs() == env.gate_runs() == 0
    assert "a.txt" not in env.origin_files()


@pytest.mark.parametrize("pre_gates", [(), ("true",), ("just pre-gates origin/other",)], ids=["none", "other-command", "wrong-base"])
def test_without_a_configured_pre_gate_nothing_is_refused(env: Env, pre_gates: tuple[str, ...]) -> None:
    env.set_config(env.config(pre_gate=None))
    env.rider("a", {"a.txt": "a\n"})
    done = env.land("r/a", pre_gates=pre_gates)
    assert done.returncode == 0, done.stdout
    assert "a.txt" in env.origin_files()


def test_a_batch_runs_the_configured_pre_gate_once(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    env.rider("b", {"b.txt": "b\n"})
    done = env.land("r/a", "r/b")
    assert done.returncode == 0, done.stdout
    assert env.pre_gate_runs() == 1


def test_a_batch_with_a_different_pre_gate_exits_12(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    env.rider("b", {"b.txt": "b\n"})
    done = env.land("r/a", "r/b", pre_gates=("true",))
    assert done.returncode == 12, done.stdout
    assert env.gate_runs() == 0


def test_a_batch_of_one_surviving_rider_runs_the_pre_gate_in_the_batch(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    env.rider("b", {"a.txt": "other\n"})  # conflicts with a: dropped, one survivor
    env.pre_gate(1, "refused")
    done = env.land("r/a", "r/b")
    assert done.returncode == 10, done.stdout
    assert env.pre_gate_runs() == 1
    assert env.gate_runs() == 0


def test_empty_commit_in_range_exits_11_before_gate(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    git(env.root / "wt" / "a", "commit", "-q", "--allow-empty", "-m", "marker")
    done = env.land("r/a")
    assert done.returncode == 11, done.stdout
    assert "empty commit" in done.stdout
    assert '"marker"' in done.stdout
    assert env.gate_runs() == 0
    assert "a.txt" not in env.origin_files()


def test_empty_commit_in_a_batch_rider_exits_11(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    env.rider("b", {"b.txt": "b\n"})
    git(env.root / "wt" / "b", "commit", "-q", "--allow-empty", "-m", "marker")
    done = env.land("r/a", "r/b")
    assert done.returncode == 11, done.stdout
    assert env.gate_runs() == 0


def test_normal_range_and_changing_merge_commit_pass(env: Env) -> None:
    wt = env.rider("a", {"a.txt": "a\n"})
    git(wt, "checkout", "-q", "-b", "side", "main")
    (wt / "s.txt").write_text("s\n")
    env.commit(wt, "s.txt", msg="side")
    git(wt, "checkout", "-q", "r/a")
    git(wt, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    done = env.land("r/a")
    assert done.returncode == 0, done.stdout
    assert {"a.txt", "s.txt"} <= env.origin_files()


@pytest.mark.parametrize(
    ("gate", "code"),
    [
        ("sh -c 'echo CLOUD-RUN: start; echo partial; exit 137'", 7),
        ("sh -c 'echo CLOUD-RUN: start; echo CLOUD-RUN: NOT RUN; exit 1'", 7),
        ("sh -c 'echo CLOUD-RUN: start; echo CLOUD-RUN: RED; exit 1'", 4),
        ("sh -c 'echo plain failure; exit 137'", 4),
        ("sh -c 'echo CLOUD-RUN: start; exit 75'", 7),
    ],
    ids=["killed-no-verdict", "not-run-verdict", "red-verdict", "plain-gate-is-red", "exit-75"],
)
def test_a_cloud_gate_is_judged_by_its_verdict_line(env: Env, gate: str, code: int) -> None:
    """A killed runner (137) leaves no `CLOUD-RUN:` verdict last line, which is not red."""
    env.rider("a", {"a.txt": "a\n"})
    done = env.land("r/a", extra=("--gate", gate), gate=False)
    assert done.returncode == code, done.stdout
    assert "a.txt" not in env.origin_files()


def test_a_recorded_green_tree_skips_the_gate(env: Env) -> None:
    wt = env.rider("a", {"a.txt": "a\n"})
    tree = git(wt, "rev-parse", "HEAD^{tree}")
    (env.primary / STATE / "gate-passed.jsonl").parent.mkdir(exist_ok=True)
    (env.primary / STATE / "gate-passed.jsonl").write_text(f'{{"tree": "{tree}", "worktree": "a", "time": "t", "log": "l"}}\n')
    done = env.land("r/a")
    assert done.returncode == 0, done.stdout
    assert "GATE skipped" in done.stdout
    assert env.gate_runs() == 0


def test_help_documents_every_exit_code(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["land", "run", "--help"])
    text = capsys.readouterr().out
    for code in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12):
        assert f"\n  {code} " in text, code
    assert "75, 77, 78" in text


def test_dash_name_after_double_dash_exits_2(env: Env) -> None:
    done = env.kit("land", "run", "--gate", env.gate, "--", "-x", "log")
    assert done.returncode == 2


def test_without_kit_toml_exits_2_naming_it(env: Env) -> None:
    git(env.primary, "rm", "-q", "--cached", ".kit.toml")
    (env.primary / ".kit.toml").unlink()
    done = env.land("r/a")
    assert done.returncode == 2
    assert ".kit.toml" in done.stdout


def test_run_in_a_linked_worktree_is_refused(env: Env) -> None:
    wt = env.rider("a", {"a.txt": "a\n"})
    done = env.kit("land", "run", "--gate", env.gate, "r/a", str(env.root / "l.log"), cwd=wt)
    assert done.returncode == 1
    assert "linked worktree" in done.stdout


def claim_gate(env: Env, code: int = 0) -> str:
    """A gate that records the claim files and KIT_LAND_CLAIM it sees, then exits CODE."""
    seen = env.root / "claim-seen"
    claims = env.primary / STATE / "land-claims"
    return f"sh -c 'echo \"$KIT_LAND_CLAIM\" >> {seen}; cat {claims}/*.json >> {seen}; exit {code}'"


def claim_dir(env: Env) -> list[str]:
    folder = env.primary / STATE / "land-claims"
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def test_gate_sees_its_claim_file_and_variable(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    done = env.land("r/a", gate=False, extra=("--gate", claim_gate(env)))
    assert done.returncode == 0, done.stdout
    pid, body = (env.root / "claim-seen").read_text().split("\n", 1)
    claim = json.loads(body)
    assert claim["pid"] == int(pid) == os.getpid()
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", claim["started_at"])
    assert claim_dir(env) == []


def test_red_gate_removes_the_claim(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    done = env.land("r/a", gate=False, extra=("--gate", claim_gate(env, 4)))
    assert done.returncode == 4, done.stdout
    assert (env.root / "claim-seen").read_text().splitlines()[0] == str(os.getpid())
    assert claim_dir(env) == []


def test_not_run_gate_removes_the_claim(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    done = env.land("r/a", gate=False, extra=("--gate", claim_gate(env, 75)))
    assert done.returncode == 7, done.stdout
    assert (env.root / "claim-seen").exists()
    assert claim_dir(env) == []


def test_recorded_green_tree_writes_no_claim(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    assert env.land("r/a", gate=False, extra=("--gate", claim_gate(env, 4))).returncode == 4
    (env.primary / STATE / "land-claims").rmdir()
    tree = git(env.root / "wt" / "a", "rev-parse", "HEAD^{tree}")
    record = {"tree": tree, "worktree": "wt", "time": "t", "log": "l"}
    (env.primary / STATE / "gate-passed.jsonl").write_text(json.dumps(record) + "\n")
    done = env.land("r/a", gate=False, extra=("--gate", claim_gate(env, 4)))
    assert "GATE skipped" in done.stdout
    assert not (env.primary / STATE / "land-claims").exists()


def test_pre_gate_does_not_see_the_claim_variable(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KIT_LAND_CLAIM", raising=False)  # `kit land run` sets it for the gate that runs this suite
    env.rider("a", {"a.txt": "a\n"})
    assert env.land("r/a").returncode == 0
    assert (env.root / "pregate-env").read_text().split() == ["unset"]


def test_say_leads_with_the_wall_clock_time(capsys: pytest.CaptureFixture[str]) -> None:
    from kit_cli.landlib.stop import say

    say("GATE x")
    assert re.fullmatch(r"\d\d:\d\d:\d\d GATE x\n", capsys.readouterr().out)


def test_a_batch_whose_other_riders_dropped_gates_the_lone_survivor_once_in_the_batch(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    env.rider("b", {"a.txt": "other\n"})  # conflicts with a: dropped, one survivor
    done = env.land("r/a", "r/b")
    assert done.returncode == 8, done.stdout
    assert env.gate_runs() == 1
    assert "BATCH 1/2 landed" in done.stdout
    assert len(git(env.origin, "log", "--merges", "--format=%s", "main").splitlines()) == 1


def test_a_red_lone_batch_rider_is_not_gated_again_alone(env: Env) -> None:
    env.rider("a", {"BAD": "x"})
    env.rider("b", {"BAD": "y"})  # conflicts with a: dropped, one red survivor
    done = env.land("r/a", "r/b")
    assert done.returncode == 8, done.stdout
    assert env.gate_runs() == 1
    assert "BAD" not in env.origin_files()


def test_a_moved_base_is_merged_once_and_the_merged_tree_gated_once(env: Env) -> None:
    env.rider("a", {"a.txt": "a\n"})
    env.other_push({"o.txt": "o\n"})
    done = env.land("r/a")
    assert done.returncode == 0, done.stdout
    assert env.gate_runs() == 1


def test_a_recorded_tree_names_its_base_when_it_skips(env: Env) -> None:
    wt = env.rider("a", {"a.txt": "a\n"})
    tree = git(wt, "rev-parse", "HEAD^{tree}")
    (env.primary / STATE / "gate-passed.jsonl").parent.mkdir(exist_ok=True)
    (env.primary / STATE / "gate-passed.jsonl").write_text(f'{{"tree": "{tree}", "base": "abc123", "worktree": "a", "time": "t", "log": "l"}}\n')
    done = env.land("r/a")
    assert "GATE skipped" in done.stdout
    assert "on base abc123" in done.stdout
