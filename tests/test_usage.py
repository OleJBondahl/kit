import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from kit_cli import cli
from kit_cli.config import Context
from kit_cli.usagelib import plan, scan
from kit_cli.usagelib.jobs import trace_of
from kit_cli.usagelib.prices import cost

T0 = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
CODE = re.sub(r"[^A-Za-z0-9]", "-", str(Path.home() / "code")) + "-"
OPUS, SONNET = "claude-opus-5-5", "claude-sonnet-5-5"


def line(mid: str, out: int, *, model: str = SONNET, at: datetime = T0, **extra: int) -> str:
    usage = {"input_tokens": 0, "output_tokens": out, "cache_read_input_tokens": 0, **extra}
    rec = {"type": "assistant", "timestamp": at.isoformat(), "uuid": "u" + mid, "message": {"id": mid, "model": model, "usage": usage}}
    return json.dumps(rec) + "\n"


def write(path: Path, *lines: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(lines), encoding="utf-8")
    return path


def golden_root(tmp_path: Path) -> Path:
    root = tmp_path / "projects"
    mins = timedelta(minutes=1)
    write(root / (CODE + "proj") / "s.jsonl", line("a", 1_000_000, model=OPUS, at=T0 + 30 * mins), line("a", 10, model=OPUS, at=T0 + 31 * mins))
    write(
        root / (CODE + "proj-wt-x") / "s.jsonl",
        line("b", 3_000_000, model=OPUS, at=T0 + 90 * mins),
        line("c", 500_000, input_tokens=200_000, cache_creation_input_tokens=40_000, at=T0 + 150 * mins),
    )
    return root


ANCHORS = [{"time": (T0 + timedelta(minutes=m)).isoformat(), "pct": p} for m, p in ((0, 10.0), (60, 11.0), (120, 14.0))]
GOLDEN = """k = 0.0500 %/USD, 100% = 2000 USD
k: fitted over 2 windows, residuals [0.0, 0.0] pts
plan now: 14.3% (anchor 14.0% + 6 USD since)
last 1h: 6 USD = 0.3 pts
last 6h: 86 USD = 4.3 pts
last 24h: 86 USD = 4.3 pts
last 1 day, 0:00:00: 86 USD = 4.3 pts"""  # the old `just usage` text on golden_root; only the reading hint differs


def test_streamed_message_counts_once_with_its_max_output_across_folders(tmp_path):
    root = tmp_path / "projects"
    write(root / "a" / "s.jsonl", line("m1", 10), line("m1", 400), line("m1", 50))
    write(root / "b" / "s.jsonl", line("m1", 100), line("m2", 100))
    rows = scan.scan(root, 0, tmp_path / "cache.json")
    assert sorted(r[7] for r in rows) == [100, 400]
    assert cost(next(r for r in rows if r[7] == 400)) == pytest.approx(400 * 10 / 1e6)


def test_plan_report_and_json_equal_the_old_script_on_the_same_fixture(tmp_path):
    rows = scan.scan(golden_root(tmp_path), 0, tmp_path / "cache.json")
    now, span = T0 + timedelta(hours=3), timedelta(hours=24)
    summary = plan.summarize(rows, ANCHORS, now, span)
    assert "\n".join(plan.report(summary, span)) == GOLDEN
    assert summary["plan_now"]["usd_since"] == pytest.approx(sum(r[2] for r in summary["rows"] if r[0] >= T0.timestamp() + 7200))
    assert summary["windows"][2]["usd"] == pytest.approx(sum(r[2] for r in summary["rows"]))
    assert sorted(r[1] for r in summary["rows"]) == ["proj", "proj", "proj"]
    assert "`kit usage plan --reading N`" in plan.report(plan.summarize(rows, [], now, span), span)[2]


def run(tmp_path: Path, *args: str) -> int:
    return cli.main(["usage", "plan", "--root", str(tmp_path / "projects"), "--state", str(tmp_path / "st"), *args], ctx=Context(cwd=tmp_path))


def test_json_verb_with_a_reading_and_an_anchor_before_since_scans_back_to_it(tmp_path, capsys):
    now = datetime.now(UTC)
    write(tmp_path / "projects" / "-x" / "s.jsonl", line("a", 1_000_000, model=OPUS, at=now - timedelta(days=2)))
    plan.add_anchor(tmp_path / "st" / "usage-anchors.toml", now - timedelta(days=3), 10.0)
    plan.add_anchor(tmp_path / "st" / "usage-anchors.toml", now - timedelta(days=1), 11.0)
    assert run(tmp_path, "--since", "1h", "--json", "--reading", "12") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["k_source"][0].startswith("k: fitted over 2 windows")
    assert out["plan_now"]["anchor_pct"] == 12.0
    assert [w["label"] for w in out["windows"]] == ["1h", "6h", "24h", "1h"]
    assert [r[1] for r in out["rows"]] == ["other"]


@pytest.mark.parametrize(("args", "code", "text"), [(["--since", "3x"], 2, "BAD --since"), ([], 1, "UNKNOWN MODEL claude-new-9.*usage_prices.toml")])
def test_refusals(tmp_path, capsys, args, code, text):
    write(tmp_path / "projects" / "s.jsonl", line("m1", 1, model="claude-new-9", at=datetime.now(UTC)))
    assert run(tmp_path, *args) == code
    assert re.search(text, capsys.readouterr().err)


def test_missing_root_and_no_repo_without_state(tmp_path, capsys):
    assert run(tmp_path) == 1
    assert "MISSING SOURCE" in capsys.readouterr().err
    assert cli.main(["usage", "plan"], ctx=Context(cwd=tmp_path)) == 2
    assert "--state DIR" in capsys.readouterr().err


def test_cache_is_reused_on_an_unchanged_file_and_refreshed_on_a_changed_one(tmp_path, monkeypatch):
    root, cache = tmp_path / "projects", tmp_path / "cache.json"
    f = write(root / "s.jsonl", line("m1", 100))
    assert len(scan.scan(root, 0, cache)) == 1
    monkeypatch.setattr(scan, "parse_file", lambda _: pytest.fail("reparsed an unchanged file"))
    assert len(scan.scan(root, 0, cache)) == 1
    monkeypatch.undo()
    stat = f.stat()
    write(f, line("m1", 100), line("m2", 100))
    os.utime(f, (stat.st_atime, stat.st_mtime))  # same mtime: only the size tells
    assert len(scan.scan(root, 0, cache)) == 2


def test_project_label_folds_worktrees_and_leaves_the_rest_other():
    assert [scan.project_label(CODE + s) for s in ("proj", "proj-wt-x", "proj-wt", "acme-dev-wt-a-b")] == ["proj", "proj", "proj", "acme-dev"]
    assert scan.project_label("-elsewhere-proj") == "other"


def test_calibration_leaves_a_weekly_reset_pair_out_of_the_fit():
    row = lambda m: [str(m), (T0 + timedelta(minutes=m)).timestamp(), OPUS, 0, 0, 0, 0, 1_000_000, []]  # noqa: E731 -- one-line fixture
    anchors = [{"time": (T0 + timedelta(minutes=m)).isoformat(), "pct": p} for m, p in ((0, 10.0), (60, 11.0), (120, 0.0))]
    k, _ = plan.fit_k(anchors, [row(30), row(90)])
    assert k == pytest.approx(0.05)
    assert plan.calibrate([row(30)], anchors[1:], T0.timestamp() + 7200)[0] == plan.DEFAULT_K


BASE = datetime.now(UTC) - timedelta(minutes=10)


def convo(path: Path, *events: tuple, base: datetime = BASE) -> Path:
    """Events: ("u", t) a prompt; ("r", t, tool id) a tool result; ("a", t, msg id, out, *tool ids) an assistant line; t in seconds."""
    recs = []
    for kind, t, *rest in events:
        at = base + timedelta(seconds=t)
        if kind == "a":
            rec = json.loads(line(rest[0], rest[1], at=at))
            rec["message"]["content"] = [{"type": "tool_use", "id": i} for i in rest[2:]]
        else:
            content = "go" if kind == "u" else [{"type": "tool_result", "tool_use_id": rest[0]}]
            rec = {"type": "user", "timestamp": at.isoformat(), "message": {"content": content}}
        recs.append(json.dumps(rec) + "\n")
    return write(path, *recs)


SESSION = "5e55105a-0000"
GAP = (("u", 0), ("a", 9, "m1", 5), ("a", 10, "m1", 20, "t1"), ("r", 40, "t1"), ("a", 50, "m2", 7))  # m1 streamed twice; a 30 s tool gap


def jobs_root(tmp_path: Path) -> Path:
    root, sub = tmp_path / "projects", tmp_path / "projects" / (CODE + "proj") / SESSION / "subagents"
    convo(sub / "agent-a1.jsonl", *GAP)
    (sub / "agent-a1.meta.json").write_text('{"agentType": "reviewer", "description": "d1", "effort": "high"}')
    convo(sub / "agent-a2.jsonl", ("u", 0), ("a", 20, "m3", 1))  # no meta file
    for name in "xy":
        convo(sub / "workflows" / "wf_r1-abc" / f"agent-{name}.jsonl", ("u", 0), ("a", 30, f"w{name}", 100))
    (sub.parent / "workflows").mkdir()
    (sub.parent / "workflows" / "wf_r1-abc.json").write_text('{"workflowName": "flow", "durationMs": 60000}')
    convo(root / (CODE + "proj") / f"{SESSION}.jsonl", ("u", 0), ("a", 5, "s1", 3))
    convo(root / (CODE + "acme") / "u2" / "subagents" / "agent-z.jsonl", ("u", 0), ("a", 5, "z1", 1))
    return root


def jobs(tmp_path: Path, capsys, *args: str) -> list[dict]:
    assert cli.main(["usage", "jobs", "--json", "--root", str(tmp_path / "projects"), *args], ctx=Context(cwd=tmp_path)) == 0
    return json.loads(capsys.readouterr().out)


def test_agent_row_counts_a_streamed_message_once_and_splits_the_wall_into_tool_and_model_time(tmp_path, capsys):
    jobs_root(tmp_path)
    row = next(r for r in jobs(tmp_path, capsys, "--project", "proj") if r["description"] == "d1")
    assert (row["type"], row["effort"], row["session"], row["output"], row["tools"], row["wall_s"]) == ("reviewer", "high", "5e55105a", 27, 1, 50)
    assert (row["tool_pct"], row["model_pct"]) == (60, 40)  # 30 s of 50 s in the tool; model 0-10 and 40-50
    assert row["usd"] == pytest.approx(27 * 10 / 1e6)
    assert {"start", "project", "model", "input", "cache_write", "cache_read"} <= set(row)


def test_parallel_tool_calls_never_push_the_shares_past_100(tmp_path, capsys):
    convo(
        tmp_path / "projects" / "-x" / "u" / "subagents" / "agent-p.jsonl",
        ("u", 0),
        ("a", 10, "m", 1, "t1"),
        ("a", 11, "m", 1, "t2"),
        ("r", 40, "t1"),
        ("r", 45, "t2"),
        ("a", 50, "n", 1),
    )
    row = jobs(tmp_path, capsys)[0]
    assert (row["tool_pct"], row["model_pct"], row["tools"]) == (70, 30, 2)  # tool 10-45 of 50 s, counted once


def test_a_workflow_run_is_one_row_with_its_agents_summed_and_the_run_record_wall(tmp_path, capsys):
    jobs_root(tmp_path)
    runs = [r for r in jobs(tmp_path, capsys) if r["type"] == "workflow"]
    assert [(r["description"], r["output"], r["wall_s"]) for r in runs] == [("flow wf_r1-abc (2 agents)", 200, 60)]


def test_sessions_are_added_on_request_with_their_own_tokens_only(tmp_path, capsys):
    jobs_root(tmp_path)
    assert not [r for r in jobs(tmp_path, capsys) if r["type"] == "session"]
    sessions = [r for r in jobs(tmp_path, capsys, "--sessions") if r["type"] == "session"]
    assert [(r["project"], r["output"]) for r in sessions] == [("proj", 3)]
    assert [r["project"] for r in jobs(tmp_path, capsys, "--project", "acme")] == ["acme"]


def test_a_job_whose_last_line_is_before_the_window_is_left_out(tmp_path, capsys):
    convo(tmp_path / "projects" / "-x" / "u" / "subagents" / "agent-old.jsonl", *GAP, base=BASE - timedelta(hours=5))
    assert jobs(tmp_path, capsys, "--since", "1h") == []
    assert len(jobs(tmp_path, capsys, "--since", "6h")) == 1


def test_jobs_table_and_refusals(tmp_path, capsys):
    jobs_root(tmp_path)
    args = ["usage", "jobs", "--root", str(tmp_path / "projects")]
    assert cli.main(args, ctx=Context(cwd=tmp_path)) == 0
    assert re.search(r"reviewer\s+d1\s+claude-sonnet-5-5\s+high", capsys.readouterr().out)
    for bad, text in (
        (["--since", "x"], "BAD --since"),
        (["--project=-x"], "looks like an option"),
        (["--root", str(tmp_path / "none")], "MISSING SOURCE"),
    ):
        assert cli.main([*args, *bad], ctx=Context(cwd=tmp_path)) in (1, 2)
        assert text in capsys.readouterr().err


def test_a_garbled_line_is_skipped_with_one_warning_per_file_in_both_readers(tmp_path, capsys):
    root = tmp_path / "projects"
    f = write(root / "s.jsonl", line("m1", 1_000_000), '{"usage": cut off\n', line("m2", 1_000_000), '{"usage": again\n')
    assert (
        cli.main(["usage", "plan", "--root", str(root), "--state", str(tmp_path / "st"), "--since", "9999d", "--json"], ctx=Context(cwd=tmp_path))
        == 0
    )
    out, err = capsys.readouterr()
    assert len(json.loads(out)["rows"]) == 2  # stdout stays clean JSON
    assert err == f"skipped 2 unreadable line(s) in {f} (first at line 2)\n"
    assert cli.main(["usage", "plan", "--root", str(root), "--state", str(tmp_path / "st")], ctx=Context(cwd=tmp_path)) == 0
    assert f"skipped 2 unreadable line(s) in {f} (first at line 2)" in capsys.readouterr().err  # a cache hit warns too
    g = write(tmp_path / "t.jsonl", line("m1", 1), "{\n")
    assert len(trace_of([g]).rows) == 1
    assert capsys.readouterr().err == f"skipped 1 unreadable line(s) in {g} (first at line 2)\n"


def test_an_old_format_cache_is_dropped_and_the_new_one_is_written_whole(tmp_path):
    root, cache = tmp_path / "projects", tmp_path / "cache.json"
    f = write(root / "s.jsonl", line("m1", 100))
    cache.write_text(json.dumps({str(f): {"size": f.stat().st_size, "mtime": f.stat().st_mtime, "rows": []}}), encoding="utf-8")
    assert len(scan.scan(root, 0, cache)) == 1  # the unversioned cache said no rows; it was not trusted
    assert json.loads(cache.read_text(encoding="utf-8"))["version"] == scan.CACHE_VERSION
    assert not cache.with_suffix(".tmp").exists()
