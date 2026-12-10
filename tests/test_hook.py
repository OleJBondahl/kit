import io
import json
import subprocess
from pathlib import Path

import pytest

from kit_cli import cli
from kit_cli.config import Context
from kit_cli.errors import USAGE
from kit_cli.hooklib.rules import VERBS_TABLE
from kit_cli.verbs import hook


@pytest.fixture
def kit_repo(repo: Path) -> Path:
    (repo / ".kit.toml").write_text('kit = "0.1.0"\n')
    return repo


@pytest.fixture
def bare_repo(tmp_path: Path) -> Path:
    root = tmp_path / "bare"
    root.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    return root


def decide(command: str, cwd: Path, table=None) -> str:
    out = hook.deny_decision({"tool_input": {"command": command}, "cwd": str(cwd)}, table)
    return out["hookSpecificOutput"]["permissionDecisionReason"] if out else ""


def test_forced_worktree_remove_names_retire_under_kit_toml(kit_repo) -> None:
    why = decide("git worktree remove --force x", kit_repo)
    assert "kit wt retire" in why
    assert why.startswith("Denied segment: `git worktree remove --force x`.")


def test_no_kit_toml_names_no_kit_verb_but_general_denies_hold(bare_repo) -> None:
    assert decide("git worktree remove --force x", bare_repo) == ""
    for command in ("git stash", "git -C . reset --hard", "git push --force", "git checkout -- a.txt"):
        why = decide(command, bare_repo)
        assert why.startswith("Denied segment:")
        assert "kit " not in why.replace("kit hook", "")


def test_kit_verbs_named_only_under_kit_toml(kit_repo, bare_repo) -> None:
    assert "kit wt take" in decide("git checkout main -- a.txt", kit_repo)
    assert "kit wt restore" in decide("git restore a.txt", kit_repo)
    assert "kit wait" in decide("until grep -q x log; do sleep 1; done", kit_repo)
    assert "kit git show" in decide("git show origin/main:a.txt", kit_repo)
    assert "kit git contains" in decide("git merge-base --is-ancestor abc origin/main", kit_repo)
    assert "kit proc stop" in decide("kill 123", kit_repo)
    assert decide("kill 123", bare_repo) == ""
    assert decide("git show origin/main:a.txt", bare_repo) == ""


def test_allowed_forms_pass(kit_repo) -> None:
    for command in ("git stash list", "git restore --staged -- a.txt", "git status", "uv run python x.py", "echo hi"):
        assert decide(command, kit_repo) == ""


def test_no_cwd_keeps_general_denies() -> None:
    out = hook.deny_decision({"tool_input": {"command": "echo a; git stash"}})
    assert out is not None
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "`git stash`" in out["hookSpecificOutput"]["permissionDecisionReason"]


def test_project_rows_from_kit_toml(kit_repo) -> None:
    (kit_repo / ".kit.toml").write_text('kit = "0.1.0"\n[hook.verbs]\n"rm -rf staged" = "use `just unstage`."\n')
    assert "just unstage" in decide("rm -rf staged", kit_repo)
    assert "just unstage" not in decide("rm -rf other", kit_repo)


def test_project_rows_ignored_without_kit_toml(bare_repo) -> None:
    assert decide("rm -rf staged", bare_repo) == ""


def test_state_dir_removal_names_scratch_rm(kit_repo) -> None:
    assert "kit scratch rm" in decide("rm -rf .kit-state/x", kit_repo)
    assert decide("rm -rf build", kit_repo) == ""


def test_deleting_a_table_row_is_caught(kit_repo) -> None:
    """Probe: the real table names the verb; a copy without the row does not, so the assertion above can fail."""
    without = {k: v for k, v in VERBS_TABLE.items() if k != "wt-remove"}
    assert "kit wt retire" in decide("git worktree remove --force x", kit_repo)
    assert "kit wt retire" not in decide("git worktree remove --force x", kit_repo, without)


def test_run_reads_stdin_and_prints_decision(kit_repo, monkeypatch, capsys) -> None:
    payload = {"tool_input": {"command": "git stash"}, "cwd": str(kit_repo)}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert cli.main(["hook", "deny"], ctx=Context(cwd=kit_repo)) == 0
    out = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert out["hookEventName"] == "PreToolUse"
    assert out["permissionDecision"] == "deny"


def test_run_prints_nothing_when_allowed(bare_repo, monkeypatch, capsys) -> None:
    payload = {"tool_input": {"command": "ls"}, "cwd": str(bare_repo)}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert cli.main(["hook", "deny"], ctx=Context(cwd=bare_repo)) == 0
    assert capsys.readouterr().out == ""


def test_unknown_verb_exits_2(capsys) -> None:
    assert cli.main(["hook", "nope"]) == USAGE


def test_segments_split_quotes_and_heredoc() -> None:
    from kit_cli.hooklib.rules import segments

    assert segments("echo 'a; b' && ls") == ["echo 'a; b'", "ls"]
    assert segments("cat <<EOF\ngit stash\nEOF\nls") == ["cat", "ls"]
    assert segments("P=$(git stash)") == ["P=$", "git stash"]


def test_subprocess_cli_smoke(kit_repo) -> None:
    payload = json.dumps({"tool_input": {"command": "git worktree remove -f x"}, "cwd": str(kit_repo)})
    done = subprocess.run(
        ["uv", "run", "kit", "hook", "deny"], input=payload, text=True, capture_output=True, check=False, cwd=Path(__file__).parent.parent
    )
    assert done.returncode == 0
    assert "kit wt retire" in done.stdout
