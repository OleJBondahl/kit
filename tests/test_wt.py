"""`kit wt`: every verb on hermetic repos (a clone of a non-bare origin), through `cli.main`."""

import subprocess
from pathlib import Path

import pytest

from kit_cli import cli
from kit_cli.config import Context
from kit_cli.errors import USAGE
from kit_cli.verbs import wt

KIT_TOML = 'kit = "0.7.2"\n'


def sh(cwd: Path, *argv: str) -> str:
    return subprocess.run(argv, cwd=cwd, check=True, text=True, capture_output=True).stdout


def commit(cwd: Path, name: str, text: str = "x\n", message: str = "work") -> None:
    (cwd / name).write_text(text)
    sh(cwd, "git", "add", name)
    sh(cwd, "git", "commit", "-qm", message)


@pytest.fixture(autouse=True)
def identity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "registry", lambda: {"wt": wt.VERBS})  # only this noun: other steps' modules may be half-written
    for key, value in (("NAME", "t"), ("EMAIL", "t@example.org")):
        for who in ("AUTHOR", "COMMITTER"):
            monkeypatch.setenv(f"GIT_{who}_{key}", value)


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """The primary checkout `tmp/acme` of `tmp/origin`; its worktrees go to `tmp/acme-wt`."""
    origin = tmp_path / "origin"
    origin.mkdir()
    sh(origin, "git", "init", "-q", "-b", "main")
    sh(origin, "git", "config", "receive.denyCurrentBranch", "ignore")
    (origin / ".gitignore").write_text(".kit-state/\n")
    (origin / ".kit.toml").write_text(KIT_TOML)
    commit(origin, "a.txt", "a\n", "init")
    sh(origin, "git", "add", ".gitignore", ".kit.toml")
    sh(origin, "git", "commit", "-qm", "config")
    sh(tmp_path, "git", "clone", "-q", str(origin), "acme")
    return tmp_path / "acme"


def kit(cwd: Path, *argv: str, capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    capsys.readouterr()
    code = cli.main(["wt", *argv], ctx=Context(cwd=cwd, env={}))
    out = capsys.readouterr()
    return code, out.out, out.err


def wt_dir(clone: Path, name: str) -> Path:
    return clone.parent / "acme-wt" / name


def land(clone: Path, branch: str) -> None:
    """Merge BRANCH into main and push, so origin/main contains it."""
    sh(clone, "git", "merge", "-q", "--no-edit", branch)
    sh(clone, "git", "push", "-q", "origin", "main")


def set_config(clone: Path, text: str) -> None:
    (clone / ".kit.toml").write_text(KIT_TOML + text)


def made(clone: Path, name: str, capsys: pytest.CaptureFixture[str], *extra: str) -> Path:
    assert kit(clone, "add", name, *extra, capsys=capsys)[0] == 0
    return wt_dir(clone, name)


# --- add --------------------------------------------------------------------------------------------


def test_add_makes_a_worktree_with_state_dir_and_pushes_nothing_by_default(clone: Path, capsys) -> None:
    code, out, _ = kit(clone, "add", "box-fix", capsys=capsys)
    target = wt_dir(clone, "box-fix")
    assert (code, out) == (0, f"path: {target}\n")
    assert sh(target, "git", "branch", "--show-current").strip() == "box-fix"
    assert (target / ".kit-state").is_dir()
    assert sh(clone, "git", "ls-remote", "--heads", "origin", "box-fix").strip() == ""
    assert subprocess.run(["git", "config", "--get", "branch.box-fix.merge"], cwd=clone, check=False).returncode == 1


def test_add_push_flag_pushes_with_upstream_to_a_bare_remote(clone: Path, tmp_path: Path, capsys) -> None:
    remote = tmp_path / "remote.git"
    sh(tmp_path, "git", "init", "-q", "--bare", str(remote))
    sh(clone, "git", "remote", "set-url", "origin", str(remote))
    sh(clone, "git", "push", "-q", "origin", "main")
    assert kit(clone, "add", "box-fix", "--push", capsys=capsys)[0] == 0
    assert sh(clone, "git", "ls-remote", "--heads", str(remote), "box-fix").strip() != ""
    assert sh(clone, "git", "rev-parse", "--abbrev-ref", "box-fix@{upstream}").strip() == "origin/box-fix"


def test_wt_push_key_pushes_without_the_flag(clone: Path, capsys) -> None:
    set_config(clone, "[wt]\npush = true\n")
    made(clone, "box-fix", capsys)
    assert sh(clone, "git", "rev-parse", "--abbrev-ref", "box-fix@{upstream}").strip() == "origin/box-fix"


def test_push_key_must_be_a_boolean_and_push_flag_is_refused_with_at(clone: Path, capsys) -> None:
    set_config(clone, '[wt]\npush = "yes"\n')
    code, _, err = kit(clone, "add", "box-fix", capsys=capsys)
    assert (code, "wt.push must be true or false" in err) == (USAGE, True)
    set_config(clone, "")
    code, _, err = kit(clone, "add", "look", "--at", "HEAD", "--push", capsys=capsys)
    assert (code, "--at pushes nothing" in err) == (USAGE, True)


def test_add_uses_the_branch_template_with_an_area(clone: Path, capsys) -> None:
    set_config(clone, '[wt]\nbranch = "{area}/{name}"\n')
    assert kit(clone, "add", "pump", "box-fix", capsys=capsys)[0] == 0
    assert sh(wt_dir(clone, "box-fix"), "git", "branch", "--show-current").strip() == "pump/box-fix"


def test_add_needs_an_area_exactly_when_the_template_has_one(clone: Path, capsys) -> None:
    assert kit(clone, "add", "pump", "box-fix", capsys=capsys)[0] == USAGE
    set_config(clone, '[wt]\nbranch = "{area}/{name}"\n')
    assert kit(clone, "add", "box-fix", capsys=capsys)[0] == USAGE


def test_add_at_makes_a_detached_scratch_worktree_and_pushes_nothing(clone: Path, capsys) -> None:
    assert kit(clone, "add", "look", "--at", "HEAD", capsys=capsys)[0] == 0
    target = wt_dir(clone, "scratch-look")
    assert sh(target, "git", "branch", "--show-current").strip() == ""
    assert sh(clone, "git", "branch", "-r", "--list", "origin/look").strip() == ""


def test_add_from_a_path_works_in_another_repo(clone: Path, tmp_path: Path, capsys) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert kit(elsewhere, "add", "box-fix", "--repo", str(clone), capsys=capsys)[0] == 0
    assert wt_dir(clone, "box-fix").is_dir()


def test_add_refuses_a_taken_name_a_bad_base_and_a_worktree(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    code, _, err = kit(clone, "add", "box-fix", capsys=capsys)
    assert code == 1
    assert "already" in err
    assert kit(clone, "add", "other", "--base", "nope", capsys=capsys)[0] == 1
    code, _, err = kit(target, "add", "third", capsys=capsys)
    assert (code, "inside a worktree" in err) == (1, True)


def test_add_on_local_main_refuses_a_dirty_main_and_a_main_that_differs(clone: Path, capsys) -> None:
    (clone / "a.txt").write_text("changed\n")
    code, _, err = kit(clone, "add", "one", "--base", "main", capsys=capsys)
    assert (code, "uncommitted" in err) == (1, True)
    sh(clone, "git", "checkout", "-q", "a.txt")
    commit(clone, "b.txt")
    code, _, err = kit(clone, "add", "one", "--base", "main", capsys=capsys)
    assert (code, "differs from origin/main" in err) == (1, True)


def test_add_refuses_a_name_that_starts_with_a_dash_and_a_missing_config(clone: Path, repo: Path, capsys) -> None:
    assert kit(clone, "add", "--", "-x", capsys=capsys)[0] == USAGE
    code, _, err = kit(repo, "add", "one", capsys=capsys)
    assert (code, ".kit.toml" in err) == (USAGE, True)


# --- retire -----------------------------------------------------------------------------------------


def test_retire_archives_then_removes_worktree_and_local_branch(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys, "--push")
    (target / ".kit-state" / "notes.txt").write_text("keep\n")
    commit(target, "b.txt")
    sh(target, "git", "push", "-q")
    land(clone, "box-fix")
    code, out, _ = kit(clone, "retire", "box-fix", capsys=capsys)
    assert code == 0
    assert "retired box-fix: archived 1 files" in out
    assert not target.exists()
    assert sh(clone, "git", "branch", "--list", "box-fix").strip() == ""
    assert (clone / ".kit-state" / "done" / "box-fix" / "notes.txt").read_text() == "keep\n"
    refs = sh(clone / ".kit-state" / "archive.git", "git", "for-each-ref", "refs/archive")
    assert "/box-fix\n" in refs
    assert "/box-fix@origin\n" in refs
    assert sh(clone, "git", "branch", "-r", "--list", "origin/box-fix").strip() != ""


def test_retire_remote_deletes_origin_branch_only_when_contained(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys, "--push")
    commit(target, "b.txt")
    sh(target, "git", "push", "-q")
    land(clone, "box-fix")
    assert kit(clone, "retire", "box-fix", "--remote", capsys=capsys)[0] == 0
    assert sh(clone, "git", "ls-remote", "--heads", "origin", "box-fix").strip() == ""


def test_retire_refuses_a_remote_delete_when_origin_main_lacks_the_branch(clone: Path, tmp_path: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys, "--push")
    land(clone, "box-fix")
    elsewhere = tmp_path / "elsewhere"
    sh(tmp_path, "git", "clone", "-q", "-b", "box-fix", str(tmp_path / "origin"), str(elsewhere))
    commit(elsewhere, "b.txt")
    sh(elsewhere, "git", "push", "-q", "origin", "box-fix")
    sh(clone, "git", "fetch", "-q")
    code, _, err = kit(clone, "retire", "box-fix", "--remote", capsys=capsys)
    assert (code, "not contained in origin/main" in err) == (1, True)
    assert target.is_dir()


@pytest.mark.parametrize(("moved", "said"), [("", "; deleted origin/box-fix"), ("fetched", "kept: not contained"), ("unfetched", "not deleted:")])
def test_retire_with_wt_push_deletes_origin_branch_only_when_contained(clone: Path, tmp_path: Path, capsys, moved: str, said: str) -> None:
    set_config(clone, "[wt]\npush = true\n")
    sh(clone, "git", "commit", "-qam", "push")
    sh(clone, "git", "push", "-q", "origin", "main")
    target = made(clone, "box-fix", capsys)
    commit(target, "b.txt")
    sh(target, "git", "push", "-q")
    land(clone, "box-fix")
    if moved:
        elsewhere = tmp_path / "elsewhere"
        sh(tmp_path, "git", "clone", "-q", "-b", "box-fix", str(tmp_path / "origin"), str(elsewhere))
        commit(elsewhere, "c.txt")
        sh(elsewhere, "git", "push", "-q", "origin", "box-fix")
        if moved == "fetched":
            sh(clone, "git", "fetch", "-q")
    code, out, _ = kit(clone, "retire", "box-fix", capsys=capsys)
    assert (code, said in out) == (0, True)
    assert bool(sh(clone, "git", "ls-remote", "--heads", "origin", "box-fix").strip()) == bool(moved)


@pytest.mark.parametrize("form", ["name", "branch"])
def test_retire_discard_with_wt_push_keeps_origins_branch(clone: Path, tmp_path: Path, capsys, form: str) -> None:
    set_config(clone, "[wt]\npush = true\n")
    sh(clone, "git", "commit", "-qam", "push")
    sh(clone, "git", "push", "-q", "origin", "main")
    target = made(clone, "box-fix", capsys)
    commit(target, "b.txt")
    sh(target, "git", "push", "-q")
    land(clone, "box-fix")
    where, args = clone, ("retire", "box-fix", "--discard")
    if form == "branch":
        sh(clone, "git", "worktree", "remove", str(target))
        where, args = tmp_path, ("retire", "--branch", str(clone), "box-fix", "--discard", "--reason", "r")
    for extra in (("--dry-run",), ()):
        code, out, _ = kit(where, *args, *extra, capsys=capsys)
        assert (code, "origin/box-fix" in out) == (0, False)
    assert sh(clone, "git", "ls-remote", "--heads", "origin", "box-fix").strip()


def test_retire_refuses_commits_that_are_not_on_origin_main(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    commit(target, "b.txt")
    code, _, err = kit(clone, "retire", "box-fix", capsys=capsys)
    assert (code, "not on origin/main" in err) == (1, True)
    assert target.is_dir()


def test_retire_refuses_a_dirty_tree_and_untracked_files_unless_discard(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    (target / "a.txt").write_text("edit\n")
    code, _, err = kit(clone, "retire", "box-fix", capsys=capsys)
    assert (code, "uncommitted changes" in err) == (1, True)
    sh(target, "git", "checkout", "-q", "a.txt")
    (target / "new.txt").write_text("n\n")
    assert kit(clone, "retire", "box-fix", capsys=capsys)[0] == 1
    (target / "new.txt").unlink()
    (target / ".kit-state" / "ignored.txt").write_text("i\n")
    assert kit(clone, "retire", "box-fix", capsys=capsys)[0] == 0


def test_retire_discard_writes_the_diff_before_removing(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    (target / "a.txt").write_text("edit\n")
    (target / "new.txt").write_text("n\n")
    assert kit(clone, "retire", "box-fix", "--discard", capsys=capsys)[0] == 0
    record = next((clone / ".kit-state" / "archive").glob("*/box-fix.diff")).read_text()
    assert "+edit" in record
    assert "new.txt" in record
    assert not target.exists()


def test_retire_refuses_a_live_worktree(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    set_config(clone, '[wt]\nlive = "test {branch} = box-fix"\n')
    code, _, err = kit(clone, "retire", "box-fix", capsys=capsys)
    assert (code, "live work" in err) == (1, True)
    assert target.is_dir()
    set_config(clone, '[wt]\nlive = "false"\n')
    assert kit(clone, "retire", "box-fix", capsys=capsys)[0] == 0


def test_retire_takes_the_proof_from_the_wt_proof_command(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    commit(target, "b.txt")
    set_config(clone, "[wt]\nproof = \"echo '{}'\"\n")
    assert kit(clone, "retire", "box-fix", capsys=capsys)[0] == 1
    set_config(clone, '[wt]\nproof = "printf \'{\\"assembled_at\\": \\"%s\\"}\' {branch}"\n')
    assert kit(clone, "retire", "box-fix", capsys=capsys)[0] == 0
    assert not target.exists()


def test_retire_a_scratch_worktree_and_a_folder_git_no_longer_lists(clone: Path, capsys) -> None:
    assert kit(clone, "add", "look", "--at", "HEAD", capsys=capsys)[0] == 0
    assert kit(clone, "retire", "scratch-look", capsys=capsys)[0] == 0
    ghost = wt_dir(clone, "ghost")
    (ghost / ".kit-state").mkdir(parents=True)
    (ghost / ".kit-state" / "n.txt").write_text("n\n")
    code, out, _ = kit(clone, "retire", "ghost", capsys=capsys)
    assert (code, ghost.exists(), (clone / ".kit-state" / "done" / "ghost" / "n.txt").is_file()) == (0, False, True)
    assert "retired ghost" in out


def test_retire_works_from_inside_another_worktree_and_refuses_an_unknown_folder(clone: Path, capsys) -> None:
    made(clone, "one", capsys)
    other = made(clone, "two", capsys)
    assert kit(other, "retire", "one", capsys=capsys)[0] == 0
    code, _, err = kit(clone, "retire", "nothing", capsys=capsys)
    assert (code, "not a worktree folder" in err) == (1, True)


def test_retire_refuses_a_dash_name_a_bad_name_and_a_missing_config(clone: Path, repo: Path, capsys) -> None:
    assert kit(clone, "retire", "--", "-x", capsys=capsys)[0] == USAGE
    assert kit(clone, "retire", "Bad_Name", capsys=capsys)[0] == USAGE
    code, _, err = kit(repo, "retire", "one", capsys=capsys)
    assert (code, ".kit.toml" in err) == (USAGE, True)


# --- retire --branch --------------------------------------------------------------------------------


def test_retire_branch_deletes_a_merged_branch_anywhere_without_a_config(repo: Path, tmp_path: Path, capsys) -> None:
    sh(repo, "git", "branch", "done")
    code, out, _ = kit(tmp_path, "retire", "--branch", str(repo), "done", capsys=capsys)
    assert (code, "no .kit.toml" in out) == (0, True)
    assert sh(repo, "git", "branch", "--list", "done").strip() == ""


def test_retire_branch_archives_the_tip_when_the_repo_has_a_config(clone: Path, tmp_path: Path, capsys) -> None:
    sh(clone, "git", "branch", "done")
    code, out, _ = kit(tmp_path, "retire", "--branch", str(clone), "done", capsys=capsys)
    assert (code, "archive.git" in out) == (0, True)
    assert "refs/archive" in sh(clone / ".kit-state" / "archive.git", "git", "for-each-ref")


def test_retire_branch_refuses_unmerged_checked_out_main_and_tags(clone: Path, tmp_path: Path, capsys) -> None:
    sh(clone, "git", "switch", "-q", "-c", "ahead")
    commit(clone, "b.txt")
    sh(clone, "git", "switch", "-q", "main")
    assert kit(tmp_path, "retire", "--branch", str(clone), "ahead", capsys=capsys)[0] == 1
    target = made(clone, "box-fix", capsys)
    code, _, err = kit(tmp_path, "retire", "--branch", str(clone), "box-fix", capsys=capsys)
    assert (code, "worktree" in err) == (1, True)
    assert target.is_dir()
    assert kit(tmp_path, "retire", "--branch", str(clone), "main", capsys=capsys)[0] == 1
    sh(clone, "git", "tag", "v1")
    sh(clone, "git", "branch", "v1")
    assert kit(tmp_path, "retire", "--branch", str(clone), "v1", capsys=capsys)[0] == 1


def test_retire_branch_remote_needs_the_flag_and_containment(clone: Path, tmp_path: Path, capsys) -> None:
    sh(clone, "git", "branch", "done")
    sh(clone, "git", "push", "-q", "origin", "done")
    assert kit(tmp_path, "retire", "--branch", str(clone), "done", capsys=capsys)[0] == 0
    assert sh(clone, "git", "ls-remote", "--heads", "origin", "done").strip() != ""
    assert kit(tmp_path, "retire", "--branch", str(clone), "done", "--remote", capsys=capsys)[0] == 0
    assert sh(clone, "git", "ls-remote", "--heads", "origin", "done").strip() == ""
    sh(clone, "git", "switch", "-q", "-c", "ahead")
    commit(clone, "b.txt")
    sh(clone, "git", "push", "-q", "origin", "ahead")
    sh(clone, "git", "switch", "-q", "main")
    sh(clone, "git", "branch", "-D", "ahead")
    code, _, err = kit(tmp_path, "retire", "--branch", str(clone), "ahead", "--remote", capsys=capsys)
    assert (code, "not contained" in err) == (1, True)


def test_retire_branch_refuses_a_dash_name(clone: Path, capsys) -> None:
    assert kit(clone, "retire", "--branch", "--", str(clone), "-x", capsys=capsys)[0] == USAGE


# --- take, restore, pick, sync ----------------------------------------------------------------------


def other_branch(clone: Path, name: str, file: str, text: str) -> str:
    sh(clone, "git", "switch", "-q", "-c", name)
    commit(clone, file, text, name)
    sha = sh(clone, "git", "rev-parse", "HEAD").strip()
    sh(clone, "git", "switch", "-q", "main")
    return sha


def test_take_restores_paths_from_a_ref_and_restore_discards_edits(clone: Path, capsys) -> None:
    other_branch(clone, "src", "a.txt", "from src\n")
    target = made(clone, "box-fix", capsys)
    code, out, _ = kit(target, "take", "src", "a.txt", capsys=capsys)
    assert (code, out) == (0, "M  a.txt\n")
    assert (target / "a.txt").read_text() == "from src\n"
    code, out, _ = kit(target, "restore", "a.txt", capsys=capsys)
    assert (code, out, (target / "a.txt").read_text()) == (0, "", "a\n")


def test_take_and_restore_refuse_the_primary_checkout_main_and_edits_over_the_paths(clone: Path, capsys) -> None:
    other_branch(clone, "src", "a.txt", "from src\n")
    code, _, err = kit(clone, "take", "src", "a.txt", capsys=capsys)
    assert (code, "primary checkout" in err) == (1, True)
    assert kit(clone, "restore", "a.txt", capsys=capsys)[0] == 1
    target = made(clone, "box-fix", capsys)
    (target / "a.txt").write_text("edit\n")
    code, _, err = kit(target, "take", "src", "a.txt", capsys=capsys)
    assert (code, "uncommitted" in err) == (1, True)
    assert kit(target, "take", "nope", "b.txt", capsys=capsys)[0] == 1
    sh(target, "git", "checkout", "-q", "a.txt")
    sh(target, "git", "switch", "-q", "--detach", "HEAD")
    assert kit(target, "restore", "a.txt", capsys=capsys)[0] == 1


def test_pick_applies_commits_and_a_conflict_exits_3_with_the_files(clone: Path, capsys) -> None:
    sha = other_branch(clone, "src", "b.txt", "b\n")
    target = made(clone, "box-fix", capsys)
    code, out, _ = kit(target, "pick", sha, capsys=capsys)
    assert (code, "picked 1 commit(s)" in out) == (0, True)
    clash = other_branch(clone, "clash", "b.txt", "other\n")
    code, _, err = kit(target, "pick", clash, capsys=capsys)
    assert (code, "b.txt" in err) == (3, True)


def test_pick_refuses_merges_empty_ranges_the_primary_and_a_bad_rev(clone: Path, capsys) -> None:
    other_branch(clone, "src", "b.txt", "b\n")
    sh(clone, "git", "merge", "-q", "--no-ff", "-m", "merge", "src")
    target = made(clone, "box-fix", capsys)
    code, _, err = kit(target, "pick", "HEAD..HEAD", capsys=capsys)
    assert (code, "empty range" in err) == (1, True)
    assert kit(target, "pick", "nope", capsys=capsys)[0] == 1
    merge = sh(clone, "git", "rev-parse", "main").strip()
    assert "merge commits" in kit(target, "pick", merge, capsys=capsys)[2]
    assert kit(clone, "pick", "HEAD", capsys=capsys)[0] == 1


def test_sync_merges_origin_main_and_reports_a_conflict_with_exit_3(clone: Path, tmp_path: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    assert kit(target, "sync", capsys=capsys)[1] == "already up to date\n"
    elsewhere = tmp_path / "elsewhere"
    sh(tmp_path, "git", "clone", "-q", str(tmp_path / "origin"), str(elsewhere))
    commit(elsewhere, "c.txt")
    sh(elsewhere, "git", "push", "-q", "origin", "main")
    code, out, _ = kit(target, "sync", capsys=capsys)
    assert (code, "1 file changed" in out, (target / "c.txt").is_file()) == (0, True, True)
    commit(elsewhere, "d.txt", "theirs\n")
    sh(elsewhere, "git", "push", "-q", "origin", "main")
    commit(target, "d.txt", "ours\n")
    code, _, err = kit(target, "sync", capsys=capsys)
    assert (code, "d.txt" in err) == (3, True)


def test_sync_refuses_the_primary_checkout(clone: Path, capsys) -> None:
    assert kit(clone, "sync", capsys=capsys)[0] == 1


@pytest.mark.parametrize("argv", [("take", "HEAD", "a.txt"), ("sync",), ("pick", "HEAD"), ("restore", "a.txt")])
def test_every_git_verb_needs_a_config_and_refuses_a_dash_name(argv: tuple[str, ...], clone: Path, repo: Path, capsys) -> None:
    code, _, err = kit(repo, *argv, capsys=capsys)
    assert (code, ".kit.toml" in err) == (USAGE, True)
    if argv[0] != "sync":
        assert kit(clone, argv[0], "--", *(["-x"] if argv[0] != "take" else ["HEAD", "-x"]), capsys=capsys)[0] == USAGE


# --- library edges ------------------------------------------------------------------------------------


def test_pick_of_an_already_applied_commit_aborts_and_says_so(clone: Path, capsys) -> None:
    sha = other_branch(clone, "src", "b.txt", "b\n")
    target = made(clone, "box-fix", capsys)
    assert kit(target, "pick", sha, capsys=capsys)[0] == 0
    code, _, err = kit(target, "pick", sha, capsys=capsys)
    assert (code, "no conflict" in err) == (1, True)
    assert sh(target, "git", "status", "--porcelain") == ""


def test_sync_refuses_when_origin_cannot_be_fetched(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    sh(target, "git", "remote", "set-url", "origin", str(clone.parent / "missing"))
    code, _, err = kit(target, "sync", capsys=capsys)
    assert (code, "fetch origin main failed" in err) == (1, True)


def test_restore_from_a_source_git_cannot_read_is_refused(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    code, _, err = kit(target, "take", "HEAD", "nothere.txt", capsys=capsys)
    assert (code, "git restore failed" in err) == (1, True)


def test_a_worktree_on_main_is_not_a_work_worktree(clone: Path) -> None:
    from kit_cli.errors import KitError
    from kit_cli.wtlib import guards

    side = clone.parent / "side"
    sh(clone, "git", "switch", "-q", "-c", "other")
    sh(clone, "git", "worktree", "add", "-q", str(side), "main")
    with pytest.raises(KitError, match="on branch main"):
        guards.guard_work_worktree(side)


def test_git_or_refuse_names_the_failed_command(clone: Path) -> None:
    from kit_cli.errors import KitError
    from kit_cli.wtlib import guards

    assert guards.git_or_refuse("rev-parse", "HEAD", cwd=clone).strip()
    with pytest.raises(KitError, match=r"git rev-parse --verify nope failed"):
        guards.git_or_refuse("rev-parse", "--verify", "nope", cwd=clone)


def test_archive_refusals_leave_nothing_deleted(clone: Path, tmp_path: Path) -> None:
    from kit_cli.errors import KitError
    from kit_cli.wtlib import archive

    with pytest.raises(KitError, match="no local or origin ref"):
        archive.archive_branch(clone, "ghost", tmp_path / "arch")
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder")
    sha = sh(clone, "git", "rev-parse", "HEAD").strip()
    with pytest.raises(KitError, match="nothing deleted"):
        archive.archive_commit(clone, sha, "x", blocker / "arch", "20260101")
    refs = archive.archive_branch(clone, "main", tmp_path / "arch", "20260101")
    assert refs == ["refs/archive/20260101/main", "refs/archive/20260101/main@origin"]
    again = archive.archive_commit(clone, sha, "main", tmp_path / "arch", "20260101")
    assert again == "refs/archive/20260101/main"


def test_archive_state_of_a_worktree_without_a_state_folder_copies_nothing(tmp_path: Path) -> None:
    from kit_cli.wtlib import archive

    work = tmp_path / "w"
    work.mkdir()
    done, count = archive.archive_state(work, tmp_path / "primary", ".kit-state")
    assert (done, count) == (tmp_path / "primary" / ".kit-state" / "done" / "w", 0)


# --- retire --branch: live check and content proof ----------------------------------------------------


def squash_landed(clone: Path, name: str) -> str:
    """Branch NAME with one commit whose content reaches origin/main as a different commit; returns its tip."""
    sha = other_branch(clone, name, "b.txt", "b\n")
    commit(clone, "b.txt", "b\n", "squashed")
    sh(clone, "git", "push", "-q", "origin", "main")
    return sha


def test_retire_branch_deletes_a_branch_whose_content_landed_by_squash(clone: Path, tmp_path: Path, capsys) -> None:
    squash_landed(clone, "sq")
    code, _, _ = kit(tmp_path, "retire", "--branch", str(clone), "sq", capsys=capsys)
    assert (code, sh(clone, "git", "branch", "--list", "sq").strip()) == (0, "")


def test_retire_branch_deletes_an_unlanded_branch_when_wt_proof_proves_it(clone: Path, tmp_path: Path, capsys) -> None:
    other_branch(clone, "ahead", "b.txt", "b\n")
    set_config(clone, "[wt]\nproof = \"echo '{}'\"\n")
    assert kit(tmp_path, "retire", "--branch", str(clone), "ahead", capsys=capsys)[0] == 1
    set_config(clone, '[wt]\nproof = "printf \'{\\"landed_at\\": \\"%s\\"}\' {branch}"\n')
    assert kit(tmp_path, "retire", "--branch", str(clone), "ahead", capsys=capsys)[0] == 0
    assert sh(clone, "git", "branch", "--list", "ahead").strip() == ""


def test_retire_branch_refuses_unlanded_work_and_names_the_fix(clone: Path, tmp_path: Path, capsys) -> None:
    other_branch(clone, "ahead", "b.txt", "b\n")
    code, _, err = kit(tmp_path, "retire", "--branch", str(clone), "ahead", capsys=capsys)
    assert (code, "land it" in err, "wt.proof" in err) == (1, True, True)
    assert sh(clone, "git", "branch", "--list", "ahead").strip() == "ahead"


def test_retire_branch_refuses_a_live_branch_even_when_merged(clone: Path, tmp_path: Path, capsys) -> None:
    sh(clone, "git", "branch", "done")
    set_config(clone, '[wt]\nlive = "test {branch} = done"\n')
    code, _, err = kit(tmp_path, "retire", "--branch", str(clone), "done", capsys=capsys)
    assert (code, "live work" in err) == (1, True)
    assert sh(clone, "git", "branch", "--list", "done").strip() == "done"


def test_retire_branch_remote_accepts_content_landed_and_refuses_otherwise(clone: Path, tmp_path: Path, capsys) -> None:
    squash_landed(clone, "sq")
    sh(clone, "git", "push", "-q", "origin", "sq")
    other_branch(clone, "ahead", "c.txt", "c\n")
    sh(clone, "git", "push", "-q", "origin", "ahead")
    assert kit(tmp_path, "retire", "--branch", str(clone), "ahead", "--remote", capsys=capsys)[0] == 1
    assert kit(tmp_path, "retire", "--branch", str(clone), "sq", "--remote", capsys=capsys)[0] == 0
    assert sh(clone, "git", "ls-remote", "--heads", "origin", "sq").strip() == ""


# --- retire --dry-run -------------------------------------------------------------------------------


def snapshot(clone: Path) -> tuple[str, ...]:
    state = sorted(str(p.relative_to(clone)) for p in (clone / ".kit-state").rglob("*"))
    return (
        sh(clone, "git", "status", "--porcelain"),
        sh(clone, "git", "worktree", "list"),
        sh(clone, "git", "for-each-ref"),
        "\n".join(state),
        "\n".join(sorted(p.name for p in clone.parent.iterdir())),
    )


def test_dry_run_changes_nothing_and_names_what_it_would_do(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    before = snapshot(clone)
    code, out, _ = kit(clone, "retire", "box-fix", "--dry-run", capsys=capsys)
    assert (code, "box-fix" in out, "archive.git" in out, str(target) in out) == (0, True, True, True)
    assert snapshot(clone) == before
    assert target.is_dir()


def test_dry_run_of_the_branch_form_changes_nothing(clone: Path, tmp_path: Path, capsys) -> None:
    sh(clone, "git", "branch", "done")
    before = snapshot(clone)
    code, out, _ = kit(tmp_path, "retire", "--branch", str(clone), "done", "--remote", "--dry-run", capsys=capsys)
    assert (code, "done" in out, "archive.git" in out) == (0, True, True)
    assert snapshot(clone) == before


def test_dry_run_refuses_what_the_real_run_refuses(clone: Path, tmp_path: Path, capsys) -> None:
    made(clone, "box-fix", capsys)
    set_config(clone, '[wt]\nlive = "test {branch} = box-fix"\n')
    code, _, err = kit(clone, "retire", "box-fix", "--dry-run", capsys=capsys)
    assert (code, "live work" in err) == (1, True)
    sh(clone, "git", "branch", "done")
    code, _, err = kit(tmp_path, "retire", "--branch", str(clone), "done", "--dry-run", capsys=capsys)
    assert code == 0
    set_config(clone, '[wt]\nlive = "true"\n')
    assert kit(tmp_path, "retire", "--branch", str(clone), "done", "--dry-run", capsys=capsys)[0] == 1


# --- restore-archive --------------------------------------------------------------------------------


def test_restore_archive_brings_back_a_retired_branch_at_its_sha(clone: Path, tmp_path: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    sha = sh(target, "git", "rev-parse", "HEAD").strip()
    assert kit(clone, "retire", "box-fix", capsys=capsys)[0] == 0
    assert sh(clone, "git", "branch", "--list", "box-fix").strip() == ""
    code, out, _ = kit(tmp_path, "restore-archive", str(clone), "box-fix", capsys=capsys)
    assert (code, sha in out, sh(clone, "git", "rev-parse", "box-fix").strip()) == (0, True, sha)


def test_restore_archive_takes_the_dated_archive_and_refuses_the_rest(clone: Path, tmp_path: Path, capsys) -> None:
    made(clone, "box-fix", capsys)
    assert kit(clone, "retire", "box-fix", capsys=capsys)[0] == 0
    assert kit(tmp_path, "restore-archive", str(clone), "box-fix", "20000101", capsys=capsys)[0] == 1
    assert kit(tmp_path, "restore-archive", str(clone), "nope", capsys=capsys)[0] == 1
    assert kit(tmp_path, "restore-archive", str(clone), "box-fix", "today", capsys=capsys)[0] == USAGE
    day = sh(clone / ".kit-state" / "archive.git", "git", "for-each-ref", "--format=%(refname)").split("/")[2]
    assert kit(tmp_path, "restore-archive", str(clone), "box-fix", day, capsys=capsys)[0] == 0
    code, _, err = kit(tmp_path, "restore-archive", str(clone), "box-fix", capsys=capsys)
    assert (code, "already exists" in err) == (1, True)


def test_restore_archive_refuses_a_dash_name_and_a_repo_without_a_config(clone: Path, repo: Path, tmp_path: Path, capsys) -> None:
    assert kit(tmp_path, "restore-archive", "--", str(clone), "-x", capsys=capsys)[0] == USAGE
    assert kit(tmp_path, "restore-archive", str(repo), "x", capsys=capsys)[0] == USAGE


# --- retire --branch --discard: an unmerged branch on purpose ---------------------------------------------


def discard(clone: Path, tmp_path: Path, capsys, branch: str, *extra: str) -> tuple[int, str, str]:
    return kit(tmp_path, "retire", "--branch", str(clone), branch, "--discard", *extra, capsys=capsys)


def test_discard_retires_an_unmerged_branch_with_bundle_log_and_restore(clone: Path, tmp_path: Path, capsys) -> None:
    sha = other_branch(clone, "ahead", "b.txt", "b\n")
    code, out, _ = discard(clone, tmp_path, capsys, "ahead", "--reason", "dead end\nsecond line")
    assert code == 0
    assert sh(clone, "git", "branch", "--list", "ahead").strip() == ""
    bundle = next((clone / ".kit-state" / "archive").glob("*/ahead.bundle"))
    sh(clone, "git", "bundle", "verify", str(bundle))
    assert (str(bundle) in out, sha in out, "kit wt restore-archive" in out) == (True, True, True)
    log = (clone / ".kit-state" / "archive" / "log").read_text().splitlines()
    assert (len(log), sha in log[0], "dead end second line" in log[0]) == (1, True, True)
    assert kit(tmp_path, "restore-archive", str(clone), "ahead", capsys=capsys)[0] == 0
    assert sh(clone, "git", "rev-parse", "ahead").strip() == sha


def test_discard_an_unmerged_branch_needs_a_reason_and_keeps_the_branch(clone: Path, tmp_path: Path, capsys) -> None:
    other_branch(clone, "ahead", "b.txt", "b\n")
    code, _, err = discard(clone, tmp_path, capsys, "ahead")
    assert (code, "--reason TEXT" in err) == (1, True)
    assert discard(clone, tmp_path, capsys, "ahead", "--reason", "  ")[0] == 1
    assert sh(clone, "git", "branch", "--list", "ahead").strip() == "ahead"
    assert not (clone / ".kit-state" / "archive").exists()


def test_discard_refuses_main_a_tag_a_live_row_and_a_worktree_even_with_a_reason(clone: Path, tmp_path: Path, capsys) -> None:
    other_branch(clone, "ahead", "b.txt", "b\n")
    assert discard(clone, tmp_path, capsys, "main", "--reason", "r")[0] == 1
    sh(clone, "git", "tag", "v1")
    sh(clone, "git", "branch", "v1")
    assert discard(clone, tmp_path, capsys, "v1", "--reason", "r")[0] == 1
    set_config(clone, '[wt]\nlive = "test {branch} = ahead"\n')
    code, _, err = discard(clone, tmp_path, capsys, "ahead", "--reason", "r")
    assert (code, "live" in err) == (1, True)
    set_config(clone, "")
    made(clone, "box-fix", capsys)
    assert discard(clone, tmp_path, capsys, "box-fix", "--reason", "r")[0] == 1
    assert sh(clone, "git", "branch", "--list", "ahead").strip() == "ahead"


def test_discard_remote_waives_the_containment_check_and_deletes_both(clone: Path, tmp_path: Path, capsys) -> None:
    sha = other_branch(clone, "ahead", "b.txt", "b\n")
    sh(clone, "git", "push", "-q", "origin", "ahead")
    assert kit(tmp_path, "retire", "--branch", str(clone), "ahead", "--remote", capsys=capsys)[0] == 1
    assert discard(clone, tmp_path, capsys, "ahead", "--remote", "--reason", "r")[0] == 0
    assert sh(clone, "git", "ls-remote", "--heads", "origin", "ahead").strip() == ""
    assert sh(clone, "git", "branch", "--list", "ahead").strip() == ""
    assert kit(tmp_path, "restore-archive", str(clone), "ahead", capsys=capsys)[0] == 0
    assert sh(clone, "git", "rev-parse", "ahead").strip() == sha


def test_discard_remote_only_branch_is_bundled_and_restorable(clone: Path, tmp_path: Path, capsys) -> None:
    sha = other_branch(clone, "ahead", "b.txt", "b\n")
    sh(clone, "git", "push", "-q", "origin", "ahead")
    sh(clone, "git", "branch", "-D", "ahead")
    assert discard(clone, tmp_path, capsys, "ahead", "--reason", "r")[0] == 1
    assert discard(clone, tmp_path, capsys, "ahead", "--remote", "--reason", "r")[0] == 0
    assert sh(clone, "git", "ls-remote", "--heads", "origin", "ahead").strip() == ""
    assert kit(tmp_path, "restore-archive", str(clone), "ahead", capsys=capsys)[0] == 0
    assert sh(clone, "git", "rev-parse", "ahead").strip() == sha


def test_discard_remote_bundles_both_tips_when_local_and_origin_differ(clone: Path, tmp_path: Path, capsys) -> None:
    remote_sha = other_branch(clone, "ahead", "b.txt", "b\n")
    sh(clone, "git", "push", "-q", "origin", "ahead")
    sh(clone, "git", "switch", "-q", "ahead")
    commit(clone, "c.txt", "c\n", "local only")
    local_sha = sh(clone, "git", "rev-parse", "HEAD").strip()
    sh(clone, "git", "switch", "-q", "main")
    code, out, _ = discard(clone, tmp_path, capsys, "ahead", "--remote", "--reason", "r")
    assert (code, local_sha in out, remote_sha in out) == (0, True, True)
    bundle = next((clone / ".kit-state" / "archive").glob("*/ahead.bundle"))
    heads = sh(clone, "git", "bundle", "list-heads", str(bundle))
    assert (local_sha in heads, remote_sha in heads) == (True, True)
    assert kit(tmp_path, "restore-archive", str(clone), "ahead", capsys=capsys)[0] == 0
    assert sh(clone, "git", "rev-parse", "ahead").strip() == local_sha
    assert kit(tmp_path, "restore-archive", str(clone), "ahead@origin", capsys=capsys)[0] == 0
    assert sh(clone, "git", "rev-parse", "ahead@origin").strip() == remote_sha


def test_discard_remote_fetches_so_the_tip_kept_is_the_tip_deleted(clone: Path, tmp_path: Path, capsys) -> None:
    other_branch(clone, "ahead", "b.txt", "b\n")
    sh(clone, "git", "push", "-q", "origin", "ahead")
    other = tmp_path / "other"
    sh(tmp_path, "git", "clone", "-q", sh(clone, "git", "remote", "get-url", "origin").strip(), str(other))
    sh(other, "git", "switch", "-q", "ahead")
    commit(other, "d.txt", "d\n", "pushed elsewhere")
    sh(other, "git", "push", "-q", "origin", "ahead")
    newest = sh(other, "git", "rev-parse", "HEAD").strip()
    code, out, _ = discard(clone, tmp_path, capsys, "ahead", "--remote", "--reason", "r")
    assert (code, newest in out) == (0, True)
    bundle = next((clone / ".kit-state" / "archive").glob("*/ahead.bundle"))
    assert newest in sh(clone, "git", "bundle", "list-heads", str(bundle))


def test_discard_without_remote_leaves_origin_and_dry_run_writes_nothing(clone: Path, tmp_path: Path, capsys) -> None:
    other_branch(clone, "ahead", "b.txt", "b\n")
    sh(clone, "git", "push", "-q", "origin", "ahead")
    code, out, _ = discard(clone, tmp_path, capsys, "ahead", "--reason", "r", "--dry-run")
    assert (code, "bundle" in out) == (0, True)
    assert sh(clone, "git", "branch", "--list", "ahead").strip() == "ahead"
    assert not (clone / ".kit-state").exists()
    assert discard(clone, tmp_path, capsys, "ahead", "--dry-run")[0] == 1
    assert discard(clone, tmp_path, capsys, "ahead", "--reason", "r")[0] == 0
    assert sh(clone, "git", "ls-remote", "--heads", "origin", "ahead").strip() != ""


def test_discard_of_a_merged_branch_needs_no_reason_and_reason_needs_discard(clone: Path, tmp_path: Path, capsys) -> None:
    sh(clone, "git", "branch", "done")
    assert kit(tmp_path, "retire", "--branch", str(clone), "done", "--reason", "r", capsys=capsys)[0] == USAGE
    assert discard(clone, tmp_path, capsys, "done")[0] == 0
    assert not (clone / ".kit-state" / "archive").exists()


def test_discard_an_unmerged_branch_needs_a_kit_toml_and_the_name_form_refuses_reason(clone: Path, repo: Path, tmp_path: Path, capsys) -> None:
    other_branch(repo, "ahead", "b.txt", "b\n")
    code, _, err = discard(repo, tmp_path, capsys, "ahead", "--reason", "r")
    assert (code, ".kit.toml" in err) == (1, True)
    assert sh(repo, "git", "branch", "--list", "ahead").strip() == "ahead"
    made(clone, "box-fix", capsys)
    assert kit(clone, "retire", "box-fix", "--reason", "r", capsys=capsys)[0] == USAGE


# --- retire NAME --discard --reason: unlanded work on purpose -----------------------------------------------


def test_retire_name_discard_reason_keeps_an_unlanded_branch_then_removes_it(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    commit(target, "b.txt")
    sha = sh(target, "git", "rev-parse", "HEAD").strip()
    code, _, _ = kit(clone, "retire", "box-fix", "--discard", "--reason", "dead end", capsys=capsys)
    assert code == 0
    assert not target.exists()
    assert sh(clone, "git", "branch", "--list", "box-fix").strip() == ""
    bundle = next((clone / ".kit-state" / "archive").glob("*/box-fix.bundle"))
    sh(clone, "git", "bundle", "verify", str(bundle))
    log = (clone / ".kit-state" / "archive" / "log").read_text().splitlines()
    assert (len(log), "dead end" in log[0], sha in log[0]) == (1, True, True)


def test_retire_name_discard_reason_dry_run_plans_the_bundle_and_changes_nothing(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    commit(target, "b.txt")
    code, out, _ = kit(clone, "retire", "box-fix", "--discard", "--reason", "r", "--dry-run", capsys=capsys)
    assert (code, "bundle" in out, target.is_dir()) == (0, True, True)
    assert not (clone / ".kit-state" / "archive").exists()


def test_retire_name_discard_reason_still_refuses_a_live_job(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    commit(target, "b.txt")
    set_config(clone, '[wt]\nlive = "test {branch} = box-fix"\n')
    code, _, err = kit(clone, "retire", "box-fix", "--discard", "--reason", "r", capsys=capsys)
    assert (code, "live work" in err, target.is_dir()) == (1, True, True)
    assert not (clone / ".kit-state" / "archive").exists()


def test_retire_name_unlanded_without_a_reason_names_the_fix(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys)
    commit(target, "b.txt")
    code, _, err = kit(clone, "retire", "box-fix", capsys=capsys)
    assert (code, "--discard --reason TEXT" in err) == (1, True)
    code, _, err = kit(clone, "retire", "box-fix", "--discard", capsys=capsys)
    assert (code, "--discard --reason TEXT" in err, target.is_dir()) == (1, True, True)
    assert kit(clone, "retire", "box-fix", "--reason", "r", capsys=capsys)[0] == USAGE


def test_retire_name_discard_reason_with_remote_deletes_origins_unlanded_branch(clone: Path, capsys) -> None:
    target = made(clone, "box-fix", capsys, "--push")
    commit(target, "b.txt")
    sh(target, "git", "push", "-q")
    assert kit(clone, "retire", "box-fix", "--remote", capsys=capsys)[0] == 1
    assert kit(clone, "retire", "box-fix", "--remote", "--discard", "--reason", "r", capsys=capsys)[0] == 0
    assert sh(clone, "git", "ls-remote", "--heads", "origin", "box-fix").strip() == ""
    assert next((clone / ".kit-state" / "archive").glob("*/box-fix.bundle")).is_file()
