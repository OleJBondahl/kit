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
    (repo / ".kit.toml").write_text('kit = "0.1.2"\n')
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
    (kit_repo / ".kit.toml").write_text('kit = "0.1.2"\n[hook.verbs]\n"rm -rf staged" = "use `just unstage`."\n')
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


def test_segments_honour_quotes_escapes_and_heredocs() -> None:
    from kit_cli.hooklib.rules import segments

    assert segments('echo "a;b" && ls') == ['echo "a;b"', "ls"]
    assert segments('echo "a\\"b;c"; ls') == ['echo "a\\"b;c"', "ls"]
    assert segments(r"echo a\;b; ls") == [r"echo a\;b", "ls"]
    assert segments("cat <<EOF\nx; y\nEOF\nls") == ["cat", "ls"]
    assert segments("echo $(ls)") == ["echo $", "ls"]


def test_words_strip_prefixes_and_survive_unbalanced_quotes() -> None:
    from kit_cli.hooklib.rules import words

    assert words("FOO=1 BAR=2 git status") == ["git", "status"]
    assert words("! (git stash") == ["git", "stash"]
    assert words("echo 'open") == ["echo", "'open"]


def test_git_sub_skips_dash_c_and_dash_big_c() -> None:
    from kit_cli.hooklib.rules import git_sub

    assert git_sub(["git", "-C", "x", "-c", "a=b", "push", "-f"]) == ("push", ["-f"])
    assert git_sub(["git"]) == ("", [])


@pytest.mark.parametrize(
    ("argv", "key"),
    [
        (["git", "push", "origin", "+main"], "push"),
        (["git", "push", "-f"], "push"),
        (["git", "push", "origin", ":main"], "push"),
        (["git", "push", "--delete", "v1"], "push"),
        (["git", "push", "--delete", "origin", "topic"], "branch"),
        (["git", "push", "origin", ":topic"], "branch"),
        (["git", "push", "origin", "topic"], None),
        (["git", "stash", "list"], None),
        (["git", "stash", "show"], None),
        (["git", "stash", "pop"], "stash"),
        (["git", "restore", "--staged", "a"], None),
        (["git", "restore", "a"], "discard-edits"),
        (["git", "reset", "--soft", "HEAD~1"], "discard-soft"),
        (["git", "checkout", "main", "--", "a"], "discard-take"),
        (["git", "clean", "-fd"], "discard"),
        (["git", "checkout", "."], "discard-edits"),
        (["pkill", "x"], "kill"),
        (["taskkill", "/IM", "x.exe"], "kill"),
        (["taskkill", "/PID", "4"], None),
        (["Stop-Process", "-Name", "x"], "kill"),
        (["Stop-Process", "-Id", "4"], None),
        (["python3", "x.py"], "python"),
        (["/usr/bin/python", "x.py"], "python"),
        (["ls"], None),
    ],
)
def test_general_key(argv, key) -> None:
    from kit_cli.hooklib.rules import general_key

    assert general_key(argv) == key


@pytest.mark.parametrize(
    ("segment", "key"),
    [
        ("until grep -q x f", "wait"),
        ("git show origin/main:a.txt", "show"),
        ("git ls-tree origin/main", "show"),
        ("git ls-tree -r origin/main", None),
        ("git merge-base --is-ancestor a origin/main", "contains"),
        ("git log", None),
        ("ls", None),
    ],
)
def test_origin_main_key(segment, key) -> None:
    from kit_cli.hooklib.rules import origin_main_key, words

    assert origin_main_key(segment, words(segment)) == key


def test_raw_key_forms() -> None:
    from kit_cli.hooklib.rules import raw_key, words

    def key(command: str) -> str | None:
        return raw_key(words(command), ".state")

    assert key("kill 5") == "proc"
    assert key("xargs kill") == "proc"
    assert key("sed -i s/a/b/ X/ORCHESTRATOR-STATE.md") is None
    assert key("sed -i /LOG/d X/ORCHESTRATOR-STATE.md") == "state-log"
    assert key("rm -rf .state/x") == "scratch"
    assert key("rm -rf /tmp/claude-1/x") == "scratch"
    assert key("rm -rf build") is None
    assert key("rm a") is None


def test_kit_key_take_copy_and_show_to_file(kit_repo) -> None:
    from kit_cli.hooklib.rules import kit_key, words

    show = "git show main:a.txt > out.txt"
    assert kit_key(show, words(show), ".state", str(kit_repo)) == "take-copy"
    plain = "git status"
    assert kit_key(plain, words(plain), ".state", str(kit_repo)) is None


def test_copy_from_primary_inside_a_linked_worktree(kit_repo, tmp_path) -> None:
    from kit_cli.hooklib.rules import copies_tracked_from_primary

    linked = tmp_path / "linked"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "side", str(linked)], cwd=kit_repo, check=True)
    assert copies_tracked_from_primary(["cp", str(kit_repo / "a.txt"), "."], str(linked))
    assert not copies_tracked_from_primary(["cp", str(kit_repo / "new.txt"), "."], str(linked))
    assert not copies_tracked_from_primary(["cp", "a.txt", "b.txt"], str(kit_repo))
    (linked / ".kit.toml").write_text('kit = "0.1.2"\n')
    assert "kit wt take" in decide(f"cp {kit_repo / 'a.txt'} .", linked)


def test_run_returns_empty_when_the_tool_is_missing(tmp_path) -> None:
    from kit_cli.hooklib.rules import run

    assert run(["kit-no-such-tool"], str(tmp_path)) == ""
    assert run(["git", "--version"], str(tmp_path)).startswith("git version")
