"""`kit sync push|restore`: what is mirrored, each skipped class, `--check`, `sync.keep` and the opt-in, on tmp_path."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import NamedTuple

import pytest

from kit_cli import cli
from kit_cli.config import SYNC_KEYS, Context
from kit_cli.verbs import sync

BACKUP_SLUG = "C--Users-someone-Work"
OLD_FILES = ("NOTE-old.md", "sub/old.md", "RULINGS-old.md", "OLD-tick.log")
STATE_FILES = (
    "done/x.md", "sweep-cache/y.json", "publish-1/z.md", "archive.git/HEAD", "branch-archive/a.bundle", "build-store-1/b",
    "cloud-runs/c.json", "cloud-runs/c.log", "REVIEW-X.md", "tick.log", "OLD-tick.log", "NOTE-50d.md", "RULINGS-R1-R9.md",
    "NOTE-new.md", "NOTE-old.md", "sub/new.md", "sub/old.md", "RULINGS-old.md", "fix.patch",
)  # fmt: skip


class Box(NamedTuple):
    repo: Path  # the backup repo (cwd)
    origin: Path
    root: Path
    state: Path
    projects: Path
    env: dict[str, str]

    def kit(self, *argv: str) -> int:
        return cli.main(list(argv), ctx=Context(cwd=self.repo, env=self.env))


def _git(cwd: Path, *argv: str) -> str:
    return subprocess.run(["git", *argv], cwd=cwd, check=True, text=True, capture_output=True).stdout


def _write_config(box: Box, extra: str = "", *, backup_slug: bool = True) -> None:
    config = Path(box.env["XDG_CONFIG_HOME"]) / "kit" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        f'[sync]\nroot = "{box.root}"\nclones = ["acme-dev"]\nprojects = "{box.projects}"\n'
        + (f'backup_slug = "{BACKUP_SLUG}"\n' if backup_slug else "")
        + 'caches = ["sweep-cache", "build-store-*"]\nbulk = ["cloud-runs/*.log"]\n'
        + extra,
    )


@pytest.fixture
def box(repo: Path, tmp_path: Path) -> Box:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    _git(repo, "remote", "add", "origin", str(origin))
    (repo / ".kit.toml").write_text("sync = true\n")
    root = tmp_path / "root"
    state = root / "acme-dev" / ".kit-state"
    projects = tmp_path / "projects"
    memory = projects / (sync.slug(root) + "-acme-dev") / "memory"
    memory.mkdir(parents=True)
    (memory / "MEMORY.md").write_text("x")
    (root / "acme-dev" / ".claude").mkdir(parents=True)
    (root / "acme-dev" / ".kit.toml").write_text('kit = "0.2.0"\n')
    (root / "acme-dev" / ".claude" / "settings.local.json").write_text("{}")
    for rel in STATE_FILES:
        (state / rel).parent.mkdir(parents=True, exist_ok=True)
        (state / rel).write_text("x")
    old = time.time() - 70 * 86400
    for rel in OLD_FILES:
        os.utime(state / rel, (old, old))
    mid = time.time() - 50 * 86400
    os.utime(state / "NOTE-50d.md", (mid, mid))
    (root / "acme-dev" / "claude-tools").mkdir()
    (root / "acme-dev" / "claude-tools" / "t.py").write_text("x")
    made = Box(repo, origin, root, state, projects, {"XDG_CONFIG_HOME": str(tmp_path / "xdg")})
    _write_config(made)
    return made


@pytest.fixture
def pushed(box: Box, capsys: pytest.CaptureFixture[str]) -> tuple[Path, Box, str]:
    assert box.kit("sync", "push") == 0
    return box.repo / "acme-dev" / ".kit-state", box, capsys.readouterr().out


def test_done_file_is_not_mirrored(pushed) -> None:
    mirror = pushed[0]
    assert (mirror / "NOTE-new.md").is_file()
    assert not (mirror / "done" / "x.md").exists()


@pytest.mark.parametrize("rel", ["sweep-cache", "publish-1", "archive.git", "branch-archive", "build-store-1"])
def test_cache_folders_are_not_mirrored(pushed, rel) -> None:
    assert not (pushed[0] / rel).exists()


def test_notes_by_age_and_durable_records_kept(pushed) -> None:
    mirror = pushed[0]
    assert (mirror / "RULINGS-R1-R9.md").is_file()
    assert (mirror / "RULINGS-old.md").is_file()
    assert (mirror / "sub" / "new.md").is_file()
    assert not (mirror / "NOTE-old.md").exists()
    assert not (mirror / "sub" / "old.md").exists()


def test_analysis_class_keeps_60_days(pushed) -> None:
    mirror = pushed[0]
    for kept in ("cloud-runs/c.json", "REVIEW-X.md", "tick.log", "NOTE-50d.md"):
        assert (mirror / kept).is_file(), kept
    assert not (mirror / "OLD-tick.log").exists()
    assert not (mirror / "cloud-runs" / "c.log").exists()


def test_tools_folder_is_not_mirrored(pushed) -> None:
    assert not (pushed[1].repo / "acme-dev" / "claude-tools").exists()


def test_memories_are_mirrored(pushed) -> None:
    mirror = pushed[1].repo / "auto-memory" / (BACKUP_SLUG + "-acme-dev")
    assert (mirror / "MEMORY.md").is_file()


def test_settings_local_json_is_mirrored(pushed) -> None:
    assert (pushed[1].repo / "acme-dev" / "settings.local.json").is_file()


def test_push_prints_each_skipped_class(pushed) -> None:
    out = pushed[2]
    assert "skipped: cache 6 files" in out
    assert "skipped: old 3 files" in out
    assert "skipped: bulk 2 files" in out  # cloud-runs/c.log and fix.patch
    assert out.endswith("pushed\n")


def test_push_commits_and_pushes_then_reports_no_change(pushed, capsys) -> None:
    box = pushed[1]
    assert "sync: local-only session state" in _git(box.origin, "log", "--format=%s", "main")
    assert box.kit("sync", "push") == 0
    assert "nothing changed" in capsys.readouterr().out


def test_push_deletes_what_was_deleted_at_home(pushed) -> None:
    mirror, box, _ = pushed
    (box.state / "NOTE-new.md").unlink()
    assert box.kit("sync", "push") == 0
    assert not (mirror / "NOTE-new.md").exists()


def test_absent_source_leaves_backup_alone(pushed, capsys) -> None:
    mirror, box, _ = pushed
    (box.state / "NOTE-new.md").unlink()
    for path in sorted(box.state.rglob("*"), reverse=True):
        path.unlink() if path.is_file() or path.is_symlink() else path.rmdir()
    box.state.rmdir()
    assert box.kit("sync", "push") == 0
    assert "absent" in capsys.readouterr().out
    assert (mirror / "tick.log").is_file()


def test_dry_run_writes_nothing_and_reports_skips(box: Box, capsys) -> None:
    assert box.kit("sync", "push", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "copydir" in out
    assert "skipped: cache 6 files" in out
    assert not (box.repo / "acme-dev").exists()
    assert "pushed" not in out


def test_check_lists_every_skipped_file_and_writes_nothing(box: Box, capsys) -> None:
    head = _git(box.repo, "rev-parse", "HEAD")
    assert box.kit("sync", "push", "--check") == 0
    lines = capsys.readouterr().out.splitlines()
    listed = {line.split()[2] for line in lines if line.startswith("skip ")}
    state = box.state
    expected = {
        state / rel
        for rel in (
            "done/x.md", "sweep-cache/y.json", "publish-1/z.md", "archive.git/HEAD", "branch-archive/a.bundle", "build-store-1/b",
            "cloud-runs/c.log", "OLD-tick.log", "NOTE-old.md", "sub/old.md", "fix.patch",
        )
    }  # fmt: skip
    assert listed == {str(path) for path in expected}
    assert "skip    cache " + str(state / "done" / "x.md") + " (1 bytes)" in lines
    assert not (box.repo / "acme-dev").exists()
    assert _git(box.repo, "rev-parse", "HEAD") == head


def test_keep_glob_copies_a_bulk_file(box: Box, capsys) -> None:
    (box.repo / ".kit.toml").write_text('[sync]\nkeep = ["*.patch"]\n')
    assert box.kit("sync", "push") == 0
    assert (box.repo / "acme-dev" / ".kit-state" / "fix.patch").is_file()
    assert "skipped: bulk 1 files" in capsys.readouterr().out
    assert box.kit("sync", "push", "--check") == 0
    assert "fix.patch" not in capsys.readouterr().out


def test_keep_glob_copies_an_old_file(box: Box) -> None:
    (box.repo / ".kit.toml").write_text('[sync]\nkeep = ["NOTE-old.md"]\n')
    assert box.kit("sync", "push") == 0
    assert (box.repo / "acme-dev" / ".kit-state" / "NOTE-old.md").is_file()
    assert not (box.repo / "acme-dev" / ".kit-state" / "sub" / "old.md").exists()


def test_without_keep_the_patch_is_skipped(pushed) -> None:
    assert not (pushed[0] / "fix.patch").exists()


def test_max_bytes_skips_a_big_state_file(box: Box, capsys) -> None:
    (box.state / "big.md").write_text("x" * 50)
    _write_config(box, "max_bytes = 10\n")
    assert box.kit("sync", "push") == 0
    assert "skipped: big 1 files" in capsys.readouterr().out
    assert not (box.repo / "acme-dev" / ".kit-state" / "big.md").exists()


def test_restore_copies_back_and_reslugs_memory(pushed, tmp_path: Path, capsys) -> None:
    _, box, _ = pushed
    newroot = tmp_path / "other"
    newroot.mkdir()
    (newroot / "acme-dev").mkdir()
    (newroot / "acme-dev" / ".kit.toml").write_text('kit = "0.2.0"\n')
    _write_config(box)
    assert box.kit("sync", "restore", "--root", str(newroot)) == 0
    assert capsys.readouterr().out.endswith("restored\n")
    assert (newroot / "acme-dev" / ".kit-state" / "NOTE-new.md").is_file()
    assert (newroot / "acme-dev" / ".claude" / "settings.local.json").is_file()
    assert (box.projects / (sync.slug(newroot) + "-acme-dev") / "memory" / "MEMORY.md").is_file()


def _tree_bytes(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def test_restore_to_another_root_leaves_the_live_memory_folders_alone(box: Box, tmp_path: Path) -> None:
    _write_config(box, backup_slug=False)  # no backup_slug: the slug comes from the backup's manifest
    assert box.kit("sync", "push") == 0
    live = box.projects / (sync.slug(box.root) + "-acme-dev") / "memory"
    before = _tree_bytes(box.projects)
    other = tmp_path / "other"
    (other / "acme-dev").mkdir(parents=True)
    (other / "acme-dev" / ".kit.toml").write_text('kit = "0.2.0"\n')
    assert box.kit("sync", "restore", "--root", str(other)) == 0
    target = box.projects / (sync.slug(other) + "-acme-dev") / "memory"
    assert _tree_bytes(target) == _tree_bytes(live)
    assert {k: v for k, v in _tree_bytes(box.projects).items() if k.startswith(live.parent.name + "/")} == before
    assert sorted(p.name for p in box.projects.iterdir()) == sorted([live.parent.name, target.parent.name])


def test_restore_of_a_backup_with_no_manifest_is_refused_unless_backup_slug_is_given(box: Box, tmp_path: Path, capsys) -> None:
    _write_config(box, backup_slug=False)
    assert box.kit("sync", "push") == 0
    (box.repo / sync.MANIFEST).unlink()
    other = tmp_path / "other"
    (other / "acme-dev").mkdir(parents=True)
    (other / "acme-dev" / ".kit.toml").write_text('kit = "0.2.0"\n')
    capsys.readouterr()
    assert box.kit("sync", "restore", "--root", str(other)) == 2
    assert "backup_slug" in capsys.readouterr().err
    assert not (other / "acme-dev" / ".kit-state").exists()
    assert sorted(p.name for p in box.projects.iterdir()) == [sync.slug(box.root) + "-acme-dev"]
    config = Path(box.env["XDG_CONFIG_HOME"]) / "kit" / "config.toml"
    config.write_text(config.read_text() + f'backup_slug = "{sync.slug(box.root)}"\n')
    assert box.kit("sync", "restore", "--root", str(other)) == 0
    assert (box.projects / (sync.slug(other) + "-acme-dev") / "memory" / "MEMORY.md").is_file()


def test_restore_dry_run_writes_nothing(pushed, tmp_path: Path, capsys) -> None:
    _, box, _ = pushed
    newroot = tmp_path / "other"
    (newroot / "acme-dev").mkdir(parents=True)
    (newroot / "acme-dev" / ".kit.toml").write_text('kit = "0.2.0"\n')
    assert box.kit("sync", "restore", "--root", str(newroot), "--dry-run") == 0
    out = capsys.readouterr().out
    assert "copydir" in out
    assert sorted(p.name for p in (newroot / "acme-dev").iterdir()) == [".kit.toml"]
    assert not (box.projects / (sync.slug(newroot) + "-acme-dev")).exists()


def test_off_without_the_key_exits_2_naming_it(box: Box, capsys) -> None:
    (box.repo / ".kit.toml").write_text('kit = "0.2.0"\n')
    assert box.kit("sync", "push") == 2
    assert "key `sync`" in capsys.readouterr().err
    assert box.kit("sync", "restore") == 2


def test_off_when_false(box: Box) -> None:
    (box.repo / ".kit.toml").write_text("sync = false\n")
    assert box.kit("sync", "push") == 2


def test_missing_project_file_exits_2_naming_it(box: Box, capsys) -> None:
    (box.repo / ".kit.toml").unlink()
    assert box.kit("sync", "push") == 2
    assert ".kit.toml" in capsys.readouterr().err


def test_no_clones_exits_2_naming_the_key(box: Box, capsys) -> None:
    (Path(box.env["XDG_CONFIG_HOME"]) / "kit" / "config.toml").write_text("[sync]\n")
    assert box.kit("sync", "push") == 2
    assert "sync.clones" in capsys.readouterr().err


def test_push_without_a_remote_is_refused(box: Box, capsys) -> None:
    _git(box.repo, "remote", "remove", "origin")
    assert box.kit("sync", "push") == 1
    assert "failed" in capsys.readouterr().err


def test_option_like_root_is_refused_with_exit_2(box: Box, capsys) -> None:
    assert box.kit("sync", "push", "--root=-x") == 2
    assert "looks like an option" in capsys.readouterr().err


def test_dash_clone_name_is_refused_with_exit_2(box: Box, capsys) -> None:
    _write_config(box)
    config = Path(box.env["XDG_CONFIG_HOME"]) / "kit" / "config.toml"
    config.write_text(config.read_text().replace('["acme-dev"]', '["-bad"]'))
    assert box.kit("sync", "push") == 2


def test_help_documents_the_config_keys(capsys) -> None:
    with pytest.raises(SystemExit):
        cli.main(["sync", "push", "--help"])
    out = capsys.readouterr().out
    assert "backup_slug" in out
    assert "--check" in out


def test_every_documented_sync_key_is_accepted_and_an_unknown_one_refused(box: Box, capsys) -> None:
    assert {"clones", "dest", "backup_slug", "root", "projects", "note_days", "max_bytes", "bulk", "caches", "durable", "keep"} == set(SYNC_KEYS)
    for key in SYNC_KEYS:
        (box.repo / ".kit.toml").write_text(f"[sync]\n{key} = 1\n")
        Context(cwd=box.repo, env=box.env).project()  # raises KitError on a refused key
    (box.repo / ".kit.toml").write_text("[sync]\nbogus = 1\n")
    assert box.kit("sync", "push", "--check") == 2
    assert "bogus" in capsys.readouterr().err


def test_help_lists_exactly_the_documented_keys(capsys) -> None:
    with pytest.raises(SystemExit):
        cli.main(["sync", "push", "--help"])
    out = capsys.readouterr().out
    assert all(f"  {key} " in out for key in SYNC_KEYS)


def test_slug_and_reprefix() -> None:
    assert sync.slug(Path("/a/b.c")) == "-a-b-c"
    assert sync.reprefix("Old-x", "old", "New") == "New-x"
    assert sync.reprefix("other-x", "old", "New") is None
    assert sync.reprefix("same-x", "same", "same") == "same-x"


def test_fscopy_copy_file_creates_folders_and_tree_copies_links(tmp_path: Path) -> None:
    from kit_cli.synclib import fscopy

    src = tmp_path / "src"
    (src / "d").mkdir(parents=True)
    (src / "d" / "f.txt").write_text("x")
    (src / "dangling").symlink_to(tmp_path / "missing")
    fscopy.copy_tree(src, tmp_path / "dst")
    assert (tmp_path / "dst" / "d" / "f.txt").read_text() == "x"
    assert (tmp_path / "dst" / "dangling").is_symlink()
    (src / "dangling").unlink()
    (tmp_path / "dst" / "dangling").unlink()
    (src / "d" / "g.txt").write_text("y")
    fscopy.copy_tree(src, tmp_path / "dst", merge=True)
    assert (tmp_path / "dst" / "d" / "g.txt").read_text() == "y"
    fscopy.copy_file(src / "d" / "f.txt", tmp_path / "n" / "m" / "f.txt")
    assert (tmp_path / "n" / "m" / "f.txt").read_text() == "x"


def test_fscopy_merge_never_writes_through_a_link_at_a_destination(tmp_path: Path) -> None:
    from kit_cli.synclib import fscopy

    src = tmp_path / "src"
    src.mkdir()
    (src / "file.txt").write_text("backup")
    dst = tmp_path / "dst"
    dst.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    (dst / "file.txt").symlink_to(outside)
    fscopy.copy_tree(src, dst, merge=True)
    assert outside.read_text() == "keep"
    assert (dst / "file.txt").is_file()
    assert not (dst / "file.txt").is_symlink()
    assert (dst / "file.txt").read_text() == "backup"


def test_fscopy_copy_file_never_writes_through_a_link_at_a_destination(tmp_path: Path) -> None:
    from kit_cli.synclib import fscopy

    src = tmp_path / "src.txt"
    src.write_text("backup")
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    (tmp_path / "dst.txt").symlink_to(outside)
    fscopy.copy_file(src, tmp_path / "dst.txt")
    assert outside.read_text() == "keep"
    assert (tmp_path / "dst.txt").is_file()
    assert not (tmp_path / "dst.txt").is_symlink()
    assert (tmp_path / "dst.txt").read_text() == "backup"


def test_fscopy_merge_replaces_a_read_only_file_so_a_second_restore_succeeds(tmp_path: Path) -> None:
    from kit_cli.synclib import fscopy

    src = tmp_path / "src"
    (src / "objects").mkdir(parents=True)
    (src / "objects" / "pack").write_text("backup")
    (src / "objects" / "pack").chmod(0o444)
    single = tmp_path / "single.txt"
    single.write_text("backup")
    single.chmod(0o444)
    dst = tmp_path / "dst"
    fscopy.copy_tree(src, dst, merge=True)
    fscopy.copy_file(single, tmp_path / "copied.txt")
    fscopy.copy_tree(src, dst, merge=True)
    fscopy.copy_file(single, tmp_path / "copied.txt")
    got = dst / "objects" / "pack"
    assert got.read_text() == "backup"
    assert got.stat().st_mode & 0o777 == 0o444
    assert (tmp_path / "copied.txt").read_text() == "backup"
    assert (tmp_path / "copied.txt").stat().st_mode & 0o777 == 0o444


def test_fscopy_force_rmtree_removes_read_only_trees(tmp_path: Path) -> None:
    from kit_cli.synclib import fscopy

    tree = tmp_path / "t"
    (tree / "sub").mkdir(parents=True)
    (tree / "sub" / "f").write_text("x")
    (tree / "sub").chmod(0)
    fscopy.force_rmtree(tree)
    assert not tree.exists()


def _own_state(box: Box, name: str = "st") -> Path:
    (box.root / "acme-dev" / ".kit.toml").write_text(f'kit = "0.2.0"\nstate_dir = "{name}"\n')
    own = box.root / "acme-dev" / name
    own.mkdir()
    (own / "NOTE-own.md").write_text("own")
    return own


def test_push_copies_the_state_dir_the_clone_names(box: Box) -> None:
    _own_state(box)
    assert box.kit("sync", "push") == 0
    assert (box.repo / "acme-dev" / "st" / "NOTE-own.md").read_text() == "own"
    assert not (box.repo / "acme-dev" / ".kit-state").exists()  # the clone's own key replaces the default


def test_push_uses_the_default_state_dir_for_a_clone_without_project_file(pushed) -> None:
    assert (pushed[0] / "NOTE-new.md").is_file()  # fails when the state folder is not copied


def test_round_trip_reproduces_state_and_memory_byte_for_byte(box: Box, tmp_path: Path) -> None:
    own = _own_state(box)
    (own / "bin.dat").write_bytes(bytes(range(256)))
    memory = box.projects / (sync.slug(box.root) + "-acme-dev") / "memory"
    (memory / "note.md").write_bytes(b"caf\xc3\xa9\r\n\x00")
    assert box.kit("sync", "push") == 0
    newroot = tmp_path / "other"
    (newroot / "acme-dev").mkdir(parents=True)
    (newroot / "acme-dev" / ".kit.toml").write_text('kit = "0.2.0"\nstate_dir = "st"\n')
    assert box.kit("sync", "restore", "--root", str(newroot)) == 0
    for name in ("NOTE-own.md", "bin.dat"):
        assert (newroot / "acme-dev" / "st" / name).read_bytes() == (own / name).read_bytes()
    back = box.projects / (sync.slug(newroot) + "-acme-dev") / "memory"
    assert sorted(p.name for p in back.iterdir()) == ["MEMORY.md", "note.md"]
    assert (back / "note.md").read_bytes() == (memory / "note.md").read_bytes()


def test_every_skipped_class_names_its_reason(box: Box, capsys) -> None:
    for name in (sync.slug(box.root) + "-other-proj", "AppData-Local-Temp"):
        (box.projects / name / "memory").mkdir(parents=True)
        (box.projects / name / "memory" / "m.md").write_text("x")
    assert box.kit("sync", "push") == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("skipped:")]
    assert lines
    assert all("(" in line and line.endswith(")") for line in lines)
    assert any(line.startswith("skipped: other-memory 1 files") for line in lines)
    assert any(line.startswith("skipped: scratch-memory 1 files") for line in lines)


def _link_state(box: Box) -> None:
    outside = box.root.parent / "elsewhere"
    outside.mkdir()
    (box.state / "pytest-tmp").mkdir()
    (box.state / "pytest-tmp" / "real").mkdir()
    (box.state / "pytest-tmp" / "inside").symlink_to("real")
    (box.state / "pytest-tmp" / "current").symlink_to(outside)


def test_push_skips_a_link_pointing_outside_the_clone_and_names_it(box: Box, capsys) -> None:
    _link_state(box)
    assert box.kit("sync", "push") == 0
    out = capsys.readouterr().out
    assert "skipped: link 1 files" in out
    copied = box.repo / "acme-dev" / ".kit-state" / "pytest-tmp"
    assert not (copied / "current").is_symlink()
    assert (copied / "inside").is_symlink()


def test_restore_twice_succeeds_and_the_trees_are_equal(box: Box, tmp_path: Path) -> None:
    _link_state(box)
    (box.state / "pytest-tmp" / "current").unlink()  # a pushed link points inside the clone
    (box.state / "pytest-tmp" / "current").symlink_to("real")
    assert box.kit("sync", "push") == 0
    other = tmp_path / "other"
    (other / "acme-dev").mkdir(parents=True)
    (other / "acme-dev" / ".kit.toml").write_text('kit = "0.2.0"\n')
    for _ in range(2):
        assert box.kit("sync", "restore", "--root", str(other)) == 0
    got = other / "acme-dev" / ".kit-state" / "pytest-tmp"
    assert (got / "current").readlink() == Path("real")
    assert sorted(p.name for p in got.iterdir()) == ["current", "inside", "real"]


def test_an_absent_clone_is_left_alone_and_not_refused(box: Box, capsys) -> None:
    config = Path(box.env["XDG_CONFIG_HOME"]) / "kit" / "config.toml"
    config.write_text(config.read_text().replace('clones = ["acme-dev"]', 'clones = ["acme-dev", "gone-dev"]'))
    assert box.kit("sync", "push") == 0
    out = capsys.readouterr().out
    assert any(line.startswith("absent") and "gone-dev" in line for line in out.splitlines())
    assert (box.repo / "acme-dev" / ".kit-state" / "tick.log").is_file()


@pytest.mark.parametrize("verb", ["push", "restore"])
def test_a_clone_without_project_file_is_refused_by_name(box: Box, capsys, verb: str) -> None:
    (box.root / "acme-dev" / ".kit.toml").unlink()
    assert box.kit("sync", verb) == 2
    err = capsys.readouterr().err
    assert "acme-dev" in err
    assert "add .kit.toml with state_dir" in err


def test_a_folder_link_inside_a_skipped_folder_is_counted_in_its_class(box: Box, capsys) -> None:
    (box.state / "done" / "dirlink").symlink_to(box.state / "sub")
    assert box.kit("sync", "push", "--check") == 0
    assert "skipped: cache 7 files" in capsys.readouterr().out  # done/x.md and the folder link


def test_auto_memory_transcripts_get_their_own_skipped_class(box: Box, capsys) -> None:
    folder = box.projects / (sync.slug(box.root) + "-acme-dev")
    (folder / "session.jsonl").write_text("x")
    (folder / "abc").mkdir()
    (folder / "abc" / "transcript.jsonl").write_text("x")
    assert box.kit("sync", "push", "--check") == 0
    lines = capsys.readouterr().out.splitlines()
    assert "skipped: transcript 2 files 0.0 MB (session transcripts are not backed up)" in lines
