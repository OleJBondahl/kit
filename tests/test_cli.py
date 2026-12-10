import pytest

from kit_cli import __version__, cli
from kit_cli.config import Context, load_project, machine_path
from kit_cli.errors import USAGE, KitError


def test_version(capsys) -> None:
    assert cli.main(["--version"]) == 0
    assert capsys.readouterr().out == f"kit {__version__}\n"


def test_unknown_noun_exits_2(capsys) -> None:
    assert cli.main(["nope"]) == USAGE


def test_refuse_dash() -> None:
    with pytest.raises(KitError) as info:
        cli.refuse_dash("ok", "-x")
    assert info.value.code == USAGE


def test_missing_project_file_names_it(repo) -> None:
    with pytest.raises(KitError) as info:
        Context(cwd=repo).project()
    assert ".kit.toml" in str(info.value)
    assert info.value.code == USAGE


def test_unknown_key_refused(repo) -> None:
    (repo / ".kit.toml").write_text("typo = 1\n")
    with pytest.raises(KitError, match="typo"):
        load_project(repo)


def test_project_get_and_commands(repo) -> None:
    (repo / ".kit.toml").write_text('gate = ["a", "b"]\n[wt]\nbranch = "{name}"\n')
    project = Context(cwd=repo).project()
    assert project.get("wt.branch") == "{name}"
    assert project.get("wt.live") is None
    assert project.commands("gate") == ["a", "b"]
    assert project.state_dir == repo / ".kit-state"


def test_machine_key_missing_names_file_and_key(tmp_path, repo) -> None:
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    with pytest.raises(KitError, match=r"config\.toml.*gce"):
        Context(cwd=repo, env=env).machine_key("gce.project")
    assert machine_path(env) == tmp_path / "kit" / "config.toml"


def test_every_verb_help_exits_0_and_dash_name_exits_2(capsys) -> None:
    for noun, verbs in cli.registry().items():
        for name in verbs:
            head = [noun, name] if name else [noun]
            with pytest.raises(SystemExit) as helped:
                cli.main([*head, "--help"])
            assert helped.value.code == 0
            with pytest.raises(SystemExit) as dashed:
                cli.main([*head, "-x"])
            assert dashed.value.code == 2
    capsys.readouterr()


def test_gitrun(repo) -> None:
    from kit_cli.gitrun import git, git_ok, run

    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=repo).strip() == "main"
    assert git_ok("rev-parse", "HEAD", cwd=repo)
    assert not git_ok("rev-parse", "nope", cwd=repo)
    assert run(["git", "status", "-s"], repo).returncode == 0


def test_overview_help_and_bare_noun_listing(capsys) -> None:
    assert cli.main([]) == 0
    overview = capsys.readouterr().out
    assert overview.startswith("usage: kit <noun> <verb>")
    assert cli.main(["--help"]) == 0
    assert capsys.readouterr().out == overview
    assert cli.main(["wt"]) == 0
    listing = capsys.readouterr().out
    assert listing.startswith("kit wt add:")
    assert cli.main(["wt", "--help"]) == 0
    assert capsys.readouterr().out == listing


def test_unknown_verb_names_the_verbs(capsys) -> None:
    assert cli.main(["wt", "nope"]) == USAGE
    assert "unknown verb 'nope'" in capsys.readouterr().err


def test_registry_skips_a_missing_noun_but_not_a_broken_import(monkeypatch) -> None:
    import importlib

    real = importlib.import_module

    def fake(name):
        if name == "kit_cli.verbs.wt":
            raise ModuleNotFoundError("gone", name=name)
        if name == "kit_cli.verbs.map":
            raise ModuleNotFoundError("other", name="elsewhere")
        return real(name)

    monkeypatch.setattr(importlib, "import_module", fake)
    with pytest.raises(ModuleNotFoundError, match="other"):
        cli.registry()
    monkeypatch.setattr(cli, "NOUNS", [n for n in cli.NOUNS if n != "map"])
    assert "wt" not in cli.registry()


def test_unknown_nested_key_refused_and_known_accepted(repo) -> None:
    (repo / ".kit.toml").write_text("[wt]\nbogus = 1\n")
    with pytest.raises(KitError, match=r"'bogus' in \[wt\]"):
        load_project(repo)
    (repo / ".kit.toml").write_text('[wt]\nbranch = "{name}"\n[hook.verbs]\nanything = "x"\n')
    assert load_project(repo).get("wt.branch") == "{name}"
