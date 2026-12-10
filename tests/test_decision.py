import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from kit_cli import cli
from kit_cli.config import Context
from kit_cli.errors import REFUSED, USAGE

if TYPE_CHECKING:
    import pytest


def _git(cwd: Path, *argv: str) -> None:
    subprocess.run(["git", *argv], cwd=cwd, check=True, capture_output=True)


def _next(repo: Path, capsys: pytest.CaptureFixture[str], *words: str) -> tuple[int, str]:
    """`(exit code, stdout)` of `kit decision next WORDS` run in REPO."""
    code = cli.main(["decision", "next", *words], ctx=Context(cwd=repo))
    return code, capsys.readouterr().out


def _decisions(repo: Path, *names: str) -> None:
    folder = repo / "docs" / "decisions"
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_text("x\n")


def test_next_unprefixed_after_highest_on_disk(repo: Path, capsys) -> None:
    (repo / ".kit.toml").write_text('kit = "0.1.1"\n')
    _decisions(repo, "0001-a.md", "0003-b.md", "model-0009-c.md")
    code, out = _next(repo, capsys)
    assert code == 0
    assert out.splitlines()[0] == "0004"
    assert "docs/decisions/0003-b.md (this checkout)" in out


def test_root_is_the_unprefixed_space(repo: Path, capsys) -> None:
    (repo / ".kit.toml").write_text('kit = "0.1.1"\n')
    _decisions(repo, "0002-a.md")
    assert _next(repo, capsys, "root")[1].splitlines()[0] == "0003"


def test_prefix_counts_only_its_own_records(repo: Path, capsys) -> None:
    (repo / ".kit.toml").write_text('kit = "0.1.1"\n')
    _decisions(repo, "0002-a.md", "model-0007-b.md")
    assert _next(repo, capsys, "MODEL")[1].splitlines()[0] == "model-0008"


def test_empty_space_starts_at_one(repo: Path, capsys) -> None:
    (repo / ".kit.toml").write_text('kit = "0.1.1"\n')
    code, out = _next(repo, capsys, "pump")
    assert code == 0
    assert out.splitlines() == ["pump-0001", "(no existing decisions found)"]


def test_branch_record_is_taken(repo: Path, capsys) -> None:
    (repo / ".kit.toml").write_text('kit = "0.1.1"\n')
    _git(repo, "checkout", "-q", "-b", "feat")
    _decisions(repo, "0009-unmerged.md")
    _git(repo, "add", "docs")
    _git(repo, "commit", "-qm", "record")
    _git(repo, "checkout", "-q", "main")
    _code, out = _next(repo, capsys)
    assert out.splitlines()[0] == "0010"
    assert "refs/heads/feat" in out


def test_work_order_mention_is_taken(repo: Path, tmp_path: Path, capsys) -> None:
    (repo / ".kit.toml").write_text('kit = "0.1.1"\n')
    worktree = tmp_path / "proj-wt"
    _git(repo, "worktree", "add", "-q", "-b", "order", str(worktree))
    (worktree / ".kit-state").mkdir()
    (worktree / ".kit-state" / "WORK-ORDER-x.md").write_text("Write decision 0020 with the root `0016` note.\n")
    assert _next(repo, capsys)[1].splitlines()[0] == "0021"


def test_a_year_near_the_word_decision_is_not_a_number(repo: Path, tmp_path: Path, capsys) -> None:
    (repo / ".kit.toml").write_text('kit = "0.1.1"\n')
    worktree = tmp_path / "proj-wt"
    _git(repo, "worktree", "add", "-q", "-b", "order", str(worktree))
    (worktree / ".kit-state").mkdir()
    (worktree / ".kit-state" / "WORK-ORDER-x.md").write_text("The decision prints 2027 here.\n")
    assert _next(repo, capsys)[1].splitlines()[0] == "0001"


def test_also_repo_is_scanned(repo: Path, tmp_path: Path, capsys) -> None:
    sibling = tmp_path / "sib"
    sibling.mkdir()
    for argv in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.org"], ["config", "user.name", "T"]):
        _git(sibling, *argv)
    _decisions(sibling, "0030-elsewhere.md")
    _git(sibling, "add", "docs")
    _git(sibling, "commit", "-qm", "record")
    (repo / ".kit.toml").write_text('kit = "0.1.1"\n[decision]\nalso = ["../sib"]\n')
    assert _next(repo, capsys)[1].splitlines()[0] == "0031"


def test_also_repo_is_found_from_a_linked_worktree(repo: Path, tmp_path: Path, capsys) -> None:
    sibling = tmp_path / "sib"
    sibling.mkdir()
    for argv in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.org"], ["config", "user.name", "T"]):
        _git(sibling, *argv)
    _decisions(sibling, "0030-elsewhere.md")
    _git(sibling, "add", "docs")
    _git(sibling, "commit", "-qm", "record")
    (repo / ".kit.toml").write_text('kit = "0.1.1"\n[decision]\nalso = ["../sib"]\n')
    _git(repo, "add", ".kit.toml")
    _git(repo, "commit", "-qm", "kit file")
    linked = tmp_path / "deeper" / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "order", str(linked))
    assert _next(linked, capsys)[1].splitlines()[0] == "0031"


def test_missing_also_repo_is_refused(repo: Path, capsys) -> None:
    (repo / ".kit.toml").write_text('kit = "0.1.1"\n[decision]\nalso = ["../nowhere"]\n')
    assert cli.main(["decision", "next"], ctx=Context(cwd=repo)) == REFUSED
    assert "not a git repository" in capsys.readouterr().err


def test_dir_is_configurable(repo: Path, capsys) -> None:
    (repo / ".kit.toml").write_text('kit = "0.1.1"\n[decision]\ndir = "adr"\n')
    folder = repo / "adr"
    folder.mkdir()
    (folder / "0005-a.md").write_text("x\n")
    assert _next(repo, capsys)[1].splitlines()[0] == "0006"


def test_bad_prefix_is_refused(repo: Path) -> None:
    (repo / ".kit.toml").write_text('kit = "0.1.1"\n')
    assert cli.main(["decision", "next", "Mo1"], ctx=Context(cwd=repo)) == REFUSED


def test_dash_name_is_refused(repo: Path) -> None:
    (repo / ".kit.toml").write_text('kit = "0.1.1"\n')
    assert cli.main(["decision", "next", "--", "-x"], ctx=Context(cwd=repo)) == USAGE


def test_missing_kit_toml_names_it(repo: Path, capsys) -> None:
    assert cli.main(["decision", "next"], ctx=Context(cwd=repo)) == USAGE
    assert ".kit.toml" in capsys.readouterr().err
