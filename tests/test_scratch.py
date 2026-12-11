"""`kit scratch rm`: each refusal guard, the dry-run and apply paths, and the verb's exit codes, on tmp_path."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kit_cli import cli
from kit_cli.config import Context
from kit_cli.errors import KitError
from kit_cli.gitrun import git
from kit_cli.verbs import scratch

Refused = KitError
_LIVE_NAMES = ("BOARD.toml", "ORCHESTRATOR-STATE.md", "RULINGS-R1-R9.md", "HANDBACK-X.md", "WORK-ORDER-X.md", "BRIEF-X.md", "PREMISES-X.md")


class Layout:
    """A repo with a `.kit-state` folder (two tracked files) and a scratchpad outside it."""

    def __init__(self, repo: Path, tmp_path: Path) -> None:
        base = tmp_path.resolve()
        self.repo = repo.resolve()
        self.state = self.repo / ".kit-state"
        (self.state / "done").mkdir(parents=True)
        (self.state / "BOARD.toml").write_text("tracked\n")
        (self.state / "keepdir").mkdir()
        (self.state / "keepdir" / "t.txt").write_text("tracked too\n")
        (self.repo / ".kit.toml").write_text('kit = "0.2.0"\n')
        git("add", "-f", ".kit-state", ".kit.toml", cwd=self.repo)
        git("commit", "-qm", "state", cwd=self.repo)
        self.pad = base / "claude" / "s" / "t" / "scratchpad"
        self.pad.mkdir(parents=True)
        self.outside = base / "outside"
        self.outside.mkdir()
        (self.outside / "victim.txt").write_text("keep\n")
        self.roots = (self.state, self.pad)
        self.protected = (self.repo, self.state, self.state / "done")

    def plan(self, *raw: Path | str, live_dirs: tuple[Path, ...] = ()):
        return scratch.plan([str(r) for r in raw], self.repo, self.roots, self.protected, scratch._git, live_dirs)


@pytest.fixture
def lay(repo: Path, tmp_path: Path) -> Layout:
    return Layout(repo, tmp_path)


def _scratch(lay: Layout) -> tuple[Path, Path]:
    scratch_file = lay.state / "done" / "old.txt"
    scratch_file.write_text("12345")
    scratch_dir = lay.pad / "d"
    (scratch_dir / "sub").mkdir(parents=True)
    (scratch_dir / "sub" / "a.bin").write_bytes(b"x" * 100)
    return scratch_file, scratch_dir


def test_dry_run_removes_nothing_and_prints_bytes(lay: Layout):
    scratch_file, scratch_dir = _scratch(lay)
    lines = scratch.run_targets(lay.plan(scratch_file, scratch_dir), apply=False)
    assert lines == [f"would remove: {scratch_file} (5 bytes)", f"would remove: {scratch_dir} (100 bytes)"]
    assert scratch_file.exists()
    assert scratch_dir.exists()


def test_apply_removes_and_prints_bytes(lay: Layout):
    scratch_file, scratch_dir = _scratch(lay)
    lines = scratch.run_targets(lay.plan(scratch_file, scratch_dir), apply=True)
    assert lines == [f"removed: {scratch_file} (5 bytes)", f"removed: {scratch_dir} (100 bytes)"]
    assert not scratch_file.exists()
    assert not scratch_dir.exists()
    assert lay.pad.is_dir()
    assert (lay.state / "done").is_dir()


def test_symlink_pointing_inside_goes_as_the_link_only(lay: Layout):
    _, scratch_dir = _scratch(lay)
    link = lay.pad / "link"
    link.symlink_to(scratch_dir)
    scratch.run_targets(lay.plan(link), apply=True)
    assert not link.is_symlink()
    assert (scratch_dir / "sub" / "a.bin").exists()


def test_tree_bytes_follows_no_link(lay: Layout):
    folder = lay.pad / "d"
    folder.mkdir()
    (folder / "out").symlink_to(lay.outside)
    assert scratch.tree_bytes(folder) == os.lstat(folder / "out").st_size


def test_check_exists_refuses_a_missing_path(lay: Layout):
    assert not (lay.pad / "nope").exists()
    with pytest.raises(Refused, match="does not exist"):
        scratch.check_exists(lay.pad / "nope")


def test_check_inside_root_refuses_outside_every_root(lay: Layout):
    with pytest.raises(Refused, match="not strictly inside"):
        scratch.check_inside_root(lay.outside / "victim.txt", lay.roots)


def test_check_inside_root_refuses_the_root_itself(lay: Layout):
    with pytest.raises(Refused, match="not strictly inside"):
        scratch.check_inside_root(lay.pad, lay.roots)


def test_check_inside_root_refuses_a_dotdot_escape(lay: Layout):
    with pytest.raises(Refused, match="not strictly inside"):
        scratch.check_inside_root(scratch.to_target(str(lay.pad / ".." / ".." / ".." / "outside" / "victim.txt"), lay.repo), lay.roots)


def test_check_not_protected_refuses_the_state_folder(lay: Layout):
    with pytest.raises(Refused, match="protected"):
        scratch.check_not_protected(lay.state, lay.protected)


def test_check_not_protected_refuses_the_done_folder_but_not_its_children(lay: Layout):
    with pytest.raises(Refused, match="protected"):
        scratch.check_not_protected(lay.state / "done", lay.protected)
    scratch.check_not_protected(lay.state / "done" / "old.txt", lay.protected)


def test_check_not_protected_refuses_the_repo_root(lay: Layout):
    with pytest.raises(Refused, match="protected"):
        scratch.check_not_protected(lay.repo, lay.protected)


def test_check_not_tracked_refuses_a_tracked_file(lay: Layout):
    with pytest.raises(Refused, match="tracked"):
        scratch.check_not_tracked(lay.state / "BOARD.toml", scratch._git)


def test_check_not_tracked_refuses_a_folder_holding_a_tracked_file(lay: Layout):
    with pytest.raises(Refused, match="tracked"):
        scratch.check_not_tracked(lay.state / "keepdir", scratch._git)


def test_check_not_tracked_passes_an_untracked_file_and_a_non_repo_path(lay: Layout):
    scratch_file, scratch_dir = _scratch(lay)
    scratch.check_not_tracked(scratch_file, scratch._git)
    scratch.check_not_tracked(scratch_dir, scratch._git)


def test_check_link_stays_inside_refuses_a_link_out(lay: Layout):
    link = lay.pad / "out"
    link.symlink_to(lay.outside)
    with pytest.raises(Refused, match="outside"):
        scratch.check_link_stays_inside(link, lay.roots)


def test_check_link_stays_inside_passes_a_link_in(lay: Layout):
    _, scratch_dir = _scratch(lay)
    link = lay.pad / "in"
    link.symlink_to(scratch_dir)
    scratch.check_link_stays_inside(link, lay.roots)


def test_plan_refuses_a_path_through_a_linked_folder(lay: Layout):
    (lay.pad / "out").symlink_to(lay.outside)
    with pytest.raises(Refused):
        lay.plan(lay.pad / "out" / "victim.txt")


def test_one_bad_path_among_good_ones_leaves_all_intact(lay: Layout):
    scratch_file, scratch_dir = _scratch(lay)
    with pytest.raises(Refused):
        scratch.run_targets(lay.plan(scratch_file, lay.state / "BOARD.toml", scratch_dir), apply=True)
    assert scratch_file.exists()
    assert scratch_dir.exists()
    assert (lay.state / "BOARD.toml").exists()


def test_plan_runs_every_guard(lay: Layout):
    scratch_file, _ = _scratch(lay)
    assert lay.plan(scratch_file) == [scratch_file]
    for bad in (lay.repo, lay.state, lay.state / "done", lay.outside / "victim.txt", lay.pad / "nope", lay.state / "BOARD.toml"):
        with pytest.raises(Refused):
            lay.plan(bad)


def test_default_roots_cover_scratchpads_and_state_of_every_worktree(tmp_path: Path):
    base = tmp_path.resolve()
    primary, repo = base / "main", base / "main-wt" / "a"
    other = base / "main-wt" / "b"
    for folder in (primary, repo, other):
        folder.mkdir(parents=True)
    pad = base / "claude" / "s" / "t" / "scratchpad"
    pad.mkdir(parents=True)
    roots, protected = scratch.default_roots(repo, primary, base / "claude", Path(".kit-state"))
    assert set(roots) == {pad, repo / ".kit-state", other / ".kit-state"}
    assert {primary, repo, other, repo / ".kit-state" / "done"} <= set(protected)


def test_default_roots_follow_the_configured_state_folder_name(tmp_path: Path):
    base = tmp_path.resolve()
    primary = base / "main"
    primary.mkdir()
    roots, _ = scratch.default_roots(primary, primary, base / "claude", Path("st"))
    assert roots == ((primary / "st").resolve(),)


@pytest.mark.parametrize("name", _LIVE_NAMES)
def test_check_not_live_refuses_each_live_state_file(lay: Layout, name: str):
    live = lay.state / name
    live.write_text("live\n")
    with pytest.raises(Refused, match="live state"):
        scratch.check_not_live(live, (lay.state,))
    with pytest.raises(Refused, match="live state"):
        lay.plan(live, live_dirs=(lay.state,))
    assert live.exists()


def test_check_not_live_refuses_a_folder_holding_live_state_and_passes_other_files(lay: Layout):
    state = lay.pad / "state"
    state.mkdir()
    (state / "HANDBACK-X.md").write_text("live\n")
    (state / "scratch.txt").write_text("x\n")
    with pytest.raises(Refused, match="live state"):
        scratch.check_not_live(state, (state,))
    with pytest.raises(Refused, match="live state"):
        scratch.check_not_live(lay.pad, (state,))
    scratch.check_not_live(state / "scratch.txt", (state,))
    scratch.check_not_live(lay.state / "done" / "HANDBACK-X.md", (lay.state,))


def test_check_not_live_refuses_the_state_folder_itself_when_it_holds_live_state(lay: Layout):
    (lay.state / "HANDBACK-X.md").write_text("live\n")
    with pytest.raises(Refused, match="live state"):
        scratch.check_not_live(lay.state, (lay.state,))


@pytest.mark.parametrize("raw", ["", "  "])
def test_check_not_empty_refuses_an_empty_path(lay: Layout, raw: str):
    with pytest.raises(Refused, match="empty path"):
        scratch.check_not_empty(raw)
    with pytest.raises(Refused, match="empty path"):
        lay.plan(raw)


def test_default_roots_protect_a_repo_root_that_is_neither_primary_nor_a_worktree(tmp_path: Path):
    base = tmp_path.resolve()
    primary, repo = base / "main", base / "elsewhere"
    for folder in (primary, repo):
        folder.mkdir()
    _, protected = scratch.default_roots(repo, primary, base / "claude", Path(".kit-state"))
    assert repo in protected


# --- the verb: exit codes, the state folder from .kit.toml, dry run and apply ---------------------


def _main(repo: Path, *argv: str) -> int:
    return cli.main(["scratch", "rm", *argv], ctx=Context(cwd=repo, env={}))


def test_verb_dry_run_then_apply_on_a_state_file(lay: Layout, capsys):
    scratch_file = lay.state / "done" / "old.txt"
    scratch_file.write_text("12345")
    assert _main(lay.repo, str(scratch_file)) == 0
    assert capsys.readouterr().out == f"would remove: {scratch_file} (5 bytes)\n"
    assert scratch_file.exists()
    assert _main(lay.repo, "--apply", str(scratch_file)) == 0
    assert capsys.readouterr().out == f"removed: {scratch_file} (5 bytes)\n"
    assert not scratch_file.exists()


def test_verb_refuses_a_protected_state_folder_with_exit_1(lay: Layout, capsys):
    assert _main(lay.repo, "--apply", str(lay.state)) == 1
    assert "protected" in capsys.readouterr().err
    assert (lay.state / "BOARD.toml").exists()


def test_verb_refuses_a_path_outside_the_roots_with_exit_1(lay: Layout, capsys):
    assert _main(lay.repo, "--apply", str(lay.outside / "victim.txt")) == 1
    assert "not strictly inside" in capsys.readouterr().err
    assert (lay.outside / "victim.txt").exists()


def test_verb_follows_the_state_dir_of_kit_toml(lay: Layout, capsys):
    (lay.repo / ".kit.toml").write_text('kit = "0.2.0"\nstate_dir = "st"\n')
    (lay.repo / "st" / "done").mkdir(parents=True)
    (lay.repo / "st" / "done" / "old.txt").write_text("x\n")
    assert _main(lay.repo, str(lay.repo / "st" / "done" / "old.txt")) == 0
    (lay.state / "done" / "new.txt").write_text("x\n")
    assert _main(lay.repo, str(lay.state / "done" / "new.txt")) == 1
    assert "not strictly inside" in capsys.readouterr().err


def test_verb_refuses_a_dash_name_with_exit_2(lay: Layout):
    assert cli.main(["scratch", "rm", "--", "-x"], ctx=Context(cwd=lay.repo, env={})) == 2


def test_verb_without_kit_toml_exits_2_naming_it(repo: Path, capsys):
    assert _main(repo, str(repo / "a.txt")) == 2
    assert ".kit.toml" in capsys.readouterr().err
