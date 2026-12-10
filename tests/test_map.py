"""`kit map show`, `refs` and `callers`: the code map of the project's map.roots, and ty-find's answers through one call."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from kit_cli.cli import main
from kit_cli.config import Context
from kit_cli.verbs import map as map_verb

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

CORE = '''"""Core."""

__all__ = ["public_key", "Sizer"]


def public_key(text: str, *, width: int = 3) -> tuple[int, ...]:
    """Digits first.

    The rest of the doc.
    """
    return ()


def _private(x=1, /, y: int = 2, *args, z, **kw) -> None:
    """Private helper."""


def wrap(line: str) -> str:
    """Wrap a line."""
    return line


class Sizer:
    """A sizer."""

    def width(self, text: str) -> int:
        """Text width."""
        return 0
'''

HELPER = 'def helper() -> int:\n    """Helper for the other package."""\n    return 0\n'

CORE_PATH = "src/acme/core.py"
SURFACE = 'def surface_modules():\n    return ("acme.core",)\n'
RULES = '[[rule]]\nid = "ACME-WRAP"\nhome = "src/acme/core.py::wrap"\n'


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _project(repo: Path, toml: str = 'kit = "0.1.0"\n') -> None:
    (repo / ".kit.toml").write_text(toml)
    _write(repo / CORE_PATH, CORE)
    _write(repo / "src/acme/__init__.py", '"""Acme."""\n')
    _write(repo / "lib/other/helper.py", HELPER)
    _write(repo / "scripts/lean_surface.py", SURFACE)
    _write(repo / "docs/rules.toml", RULES)


def _run(repo: Path, *argv: str) -> int:
    return main(["map", *argv], ctx=Context(cwd=repo))


def _lines(capsys: pytest.CaptureFixture[str]) -> list[str]:
    return [line for line in capsys.readouterr().out.splitlines() if line]


def _fields(lines: list[str], qual: str) -> list[str]:
    [line] = [text for text in lines if text.split("\t")[1] == qual]
    return line.split("\t")


def _line_of(text: str, needle: str) -> int:
    return text.splitlines().index(needle) + 1


def test_show_prints_each_kind_of_def_with_its_fields(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(repo)
    assert _run(repo, "show") == 0
    lines = _lines(capsys)
    public = _line_of(CORE, "def public_key(text: str, *, width: int = 3) -> tuple[int, ...]:")
    assert _fields(lines, "public_key") == [
        f"{CORE_PATH}:{public}",
        "public_key",
        "(text: str, *, width: int=...) -> tuple[int, ...]",
        "Digits first.",
        "S",
        "-",
    ]
    private = _line_of(CORE, "def _private(x=1, /, y: int = 2, *args, z, **kw) -> None:")
    assert _fields(lines, "_private") == [
        f"{CORE_PATH}:{private}",
        "_private",
        "(x=..., /, y: int=..., *args, z, **kw) -> None",
        "Private helper.",
        "-",
        "-",
    ]
    assert _fields(lines, "wrap") == [
        f"{CORE_PATH}:{_line_of(CORE, 'def wrap(line: str) -> str:')}",
        "wrap",
        "(line: str) -> str",
        "Wrap a line.",
        "-",
        "ACME-WRAP",
    ]
    assert _fields(lines, "Sizer.width") == [
        f"{CORE_PATH}:{_line_of(CORE, '    def width(self, text: str) -> int:')}",
        "Sizer.width",
        "(self, text: str) -> int",
        "Text width.",
        "-",
        "-",
    ]


def test_show_reads_the_folders_of_map_roots(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(repo, 'kit = "0.1.0"\n[map]\nroots = ["lib"]\n')
    assert _run(repo, "show") == 0
    assert [text.split("\t")[1] for text in _lines(capsys)] == ["helper"]


def test_query_is_a_case_insensitive_regex_over_name_doc_and_row(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(repo)
    assert _run(repo, "show", "WRAP") == 0
    assert [text.split("\t")[1] for text in _lines(capsys)] == ["wrap"]
    assert _run(repo, "show", "acme-wrap") == 0
    assert [text.split("\t")[1] for text in _lines(capsys)] == ["wrap"]
    assert _run(repo, "show", "text width") == 0
    assert [text.split("\t")[1] for text in _lines(capsys)] == ["Sizer.width"]


def test_pkg_limits_the_map_and_names_a_missing_package(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(repo, 'kit = "0.1.0"\n[map]\nroots = ["src", "lib"]\n')
    assert _run(repo, "show", "--pkg", "other") == 0
    assert [text.split("\t")[1] for text in _lines(capsys)] == ["helper"]
    assert _run(repo, "show", "--pkg", "nope") == 0
    assert "map: no package named 'nope' under map.roots; use an import name" in capsys.readouterr().err


def test_a_broken_file_is_named_and_the_rest_still_lists(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(repo)
    _write(repo / "src/acme/broken.py", "def (:\n")
    assert _run(repo, "show") == 0
    captured = capsys.readouterr()
    assert "public_key" in captured.out
    assert "wrap" in captured.out
    assert "broken.py" in captured.err
    assert "fix that syntax" in captured.err


def test_a_query_that_is_not_a_regex_is_refused(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(repo)
    assert _run(repo, "show", "(") == 1
    assert "is not a regular expression" in capsys.readouterr().err


def test_show_without_kit_toml_exits_2_naming_it(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(repo, "show") == 2
    assert ".kit.toml" in capsys.readouterr().err


def test_show_refuses_a_bad_map_roots_value(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(repo, 'kit = "0.1.0"\n[map]\nroots = "src"\n')
    assert _run(repo, "show") == 2
    assert "map.roots must be a list of folder names" in capsys.readouterr().err


def test_refs_prints_the_tyf_answer(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    seen: list[tuple[str, ...]] = []

    def fake(ctx: Context, *args: str) -> subprocess.CompletedProcess[str]:
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, "src/acme/core.py:10:5\n", "")

    monkeypatch.setattr(map_verb, "_tyf", fake)
    assert _run(repo, "refs", "src/acme/core.py:10:5") == 0
    assert seen == [("refs", "src/acme/core.py:10:5", "-t")]
    assert capsys.readouterr().out == "src/acme/core.py:10:5\n"


def test_refs_refuses_a_position_with_no_symbol(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def fake(ctx: Context, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, "No results found\n", "")

    monkeypatch.setattr(map_verb, "_tyf", fake)
    assert _run(repo, "refs", "src/acme/core.py:1:1") == 1
    assert "refs: no symbol at src/acme/core.py:1:1" in capsys.readouterr().err


def test_callers_lists_the_calls_and_refuses_an_unknown_name(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    answers = iter(["caller: a.py:3\n", "No symbol found\n"])

    def fake(ctx: Context, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, next(answers), "")

    monkeypatch.setattr(map_verb, "_tyf", fake)
    assert _run(repo, "callers", "wrap") == 0
    assert capsys.readouterr().out == "caller: a.py:3\n"
    assert _run(repo, "callers", "missing") == 1
    assert "callers: no symbol named missing" in capsys.readouterr().err


def test_a_dash_name_after_double_dash_is_refused(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(repo, "refs", "--", "-x") == 2
    assert _run(repo, "callers", "--", "-x") == 2
    assert "looks like an option" in capsys.readouterr().err
