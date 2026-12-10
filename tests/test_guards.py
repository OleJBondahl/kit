import subprocess
from pathlib import Path

import guards


def _git_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)


def test_planted_name_reds_the_scan(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    (tmp_path / "t.py").write_text("x = 1  # " + "acme" + "corp\n")
    assert guards.scan(tmp_path, ["acme" + "corp"], []) == ["t.py:1: acmecorp"]


def test_clean_tree_passes(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    (tmp_path / "t.py").write_text("x = 1\n")
    assert guards.scan(tmp_path, ["acme" + "corp"], []) == []


def test_home_path_is_always_refused(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    (tmp_path / "t.py").write_text('p = "' + "/ho" + 'me/someone"\n')
    assert guards.scan(tmp_path, ["x"], [])


def test_pattern_list(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    (tmp_path / "t.txt").write_text("proj-123456\n")
    assert guards.scan(tmp_path, [], [r"proj-\d+"])


def test_no_list_exits_2(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert guards.main() == guards.NO_LIST


def test_lists_load_from_machine_config(tmp_path: Path) -> None:
    cfg = tmp_path / "c.toml"
    cfg.write_text('[guards]\nnames = ["a"]\npatterns = ["b+"]\n')
    assert guards.load_lists(cfg) == (["a"], ["b+"])
    assert guards.load_lists(tmp_path / "none.toml") == ([], [])


def _commit(root: Path, message: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "--allow-empty", "-m", message], cwd=root, check=True
    )


def test_planted_name_in_a_commit_message_reds_the_scan(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    _commit(tmp_path, "work " + "acme" + "corp")
    hits = guards.scan(tmp_path, ["acme" + "corp"], [])
    assert len(hits) == 1
    assert hits[0].startswith("commit ")
    assert hits[0].endswith(": acme" + "corp")


def test_ruling_id_designer_name_and_state_path_are_refused_in_files(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    ruling, state, designer = "R" + "5024", guards.STATE_PATH, "DESIGNER" + "-"
    (tmp_path / "t.txt").write_text(f"{ruling}\n{state}x\n{designer}1\nR50\n")
    assert [hit.rsplit(": ", 1)[1] for hit in guards.scan(tmp_path, [], [])] == [ruling, state, designer]


def test_ruling_id_in_a_commit_message_reds_the_scan(tmp_path: Path) -> None:
    _git_repo(tmp_path)
    _commit(tmp_path, "rule " + "R" + "5024")
    assert [hit.rsplit(": ", 1)[1] for hit in guards.scan(tmp_path, [], [])] == ["R" + "5024"]
