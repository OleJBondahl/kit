import subprocess

import pytest

from kit_cli import __version__, cli, pin_exec
from kit_cli.config import Context
from kit_cli.errors import REFUSED, USAGE


def ctx_of(repo, **env):
    return Context(cwd=repo, env={"XDG_CONFIG_HOME": str(repo.parent / "cfg"), **env})


def commit_all(repo):
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "kit file"], cwd=repo, check=True)


def test_pin_set_commits_on_branch(repo, capsys) -> None:
    (repo / ".kit.toml").write_text('kit = "0.1.2"\n# keep\ngate = "just ci"\n')
    commit_all(repo)
    assert cli.main(["pin", "set", "0.7.2", str(repo)], ctx=ctx_of(repo)) == 0
    assert "kit-pin-0.7.2" in capsys.readouterr().out
    assert (repo / ".kit.toml").read_text() == 'kit = "0.7.2"\n# keep\ngate = "just ci"\n'
    log = subprocess.run(["git", "log", "-1", "--format=%s", "kit-pin-0.7.2"], cwd=repo, capture_output=True, text=True, check=True)
    assert log.stdout.strip() == "kit 0.7.2"


def test_pin_set_creates_key_and_uses_machine_repos(repo) -> None:
    (repo / ".kit.toml").write_text('gate = "x"\n')
    commit_all(repo)
    cfg = repo.parent / "cfg" / "kit"
    cfg.mkdir(parents=True)
    (cfg / "config.toml").write_text(f'repos = ["{repo}"]\n')
    assert cli.main(["pin", "set", "0.7.2"], ctx=ctx_of(repo)) == 0
    assert (repo / ".kit.toml").read_text() == 'kit = "0.7.2"\ngate = "x"\n'


def test_pin_set_refuses_dirty_and_existing_branch(repo) -> None:
    (repo / ".kit.toml").write_text('kit = "0.7.2"\n')
    assert cli.main(["pin", "set", "0.7.2", str(repo)], ctx=ctx_of(repo)) == REFUSED
    commit_all(repo)
    subprocess.run(["git", "branch", "kit-pin-0.7.2"], cwd=repo, check=True)
    assert cli.main(["pin", "set", "0.7.2", str(repo)], ctx=ctx_of(repo)) == REFUSED


def test_pin_set_dash_refused(repo) -> None:
    assert cli.main(["pin", "set", "0.7.2", "--", "-x"], ctx=ctx_of(repo)) == USAGE


class Fake:
    def __init__(self, code=0):
        self.calls = []
        self.code = code

    def __call__(self, argv, env, *, capture):
        self.calls.append((argv, dict(env)))
        return self.code, "kit 0.1.0\n" if capture else ""


@pytest.fixture
def pinned(repo, monkeypatch):
    (repo / ".kit.toml").write_text('kit = "0.1.0"\n')
    fake = Fake()
    monkeypatch.setattr(pin_exec, "runner", fake)
    monkeypatch.setattr(pin_exec, "__version__", "0.7.2")
    return repo, fake


def test_version_prints_the_pin(pinned, capsys) -> None:
    repo, fake = pinned
    assert cli.main(["--version"], ctx=ctx_of(repo)) == 0
    assert capsys.readouterr().out == "kit 0.1.0\n"
    argv, env = fake.calls[0]
    assert "git+https://github.com/OleJBondahl/kit@v0.1.0" in argv
    assert env["KIT_PINNED"] == "1"


def test_verb_runs_under_the_pin(pinned) -> None:
    repo, fake = pinned
    assert cli.main(["state", "ls"], ctx=ctx_of(repo)) == 0
    assert fake.calls[-1][0][-2:] == ["state", "ls"]


def test_guard_stops_reexec(pinned, capsys) -> None:
    repo, fake = pinned
    assert cli.main(["--version"], ctx=ctx_of(repo, KIT_PINNED="1")) == 0
    assert capsys.readouterr().out == f"kit {__version__}\n"
    assert not fake.calls


def test_run_anywhere_verbs_not_reexeced(pinned) -> None:
    repo, fake = pinned
    for args in (["hook", "deny"], ["wait"], ["git", "show"], ["proc", "stop"], ["usage", "jobs"]):
        assert pin_exec.maybe_reexec(args, repo, {}) is None
    assert not fake.calls


def test_pin_set_is_never_reexeced(pinned) -> None:
    repo, fake = pinned
    assert pin_exec.maybe_reexec(["pin", "set", "0.7.2"], repo, {}) is None
    assert not fake.calls


def test_unresolvable_pin_names_kit_pin_set(pinned, monkeypatch, capsys) -> None:
    repo, _ = pinned
    monkeypatch.setattr(pin_exec, "runner", Fake(code=1))
    assert cli.main(["--version"], ctx=ctx_of(repo)) != 0
    assert "kit pin set" in capsys.readouterr().err


def test_same_version_runs_here(pinned, monkeypatch) -> None:
    repo, fake = pinned
    monkeypatch.setattr(pin_exec, "__version__", "0.1.0")
    assert pin_exec.maybe_reexec(["--version"], repo, {}) is None
    assert not fake.calls


def test_default_runner_returns_the_exit_code_and_captured_stdout() -> None:
    code, out = pin_exec.default_runner(["sh", "-c", "echo hi; exit 3"], {}, capture=True)
    assert (code, out) == (3, "hi\n")
    assert pin_exec.default_runner(["sh", "-c", "exit 0"], {}, capture=False) == (0, "")


def test_pin_of_ignores_an_unreadable_or_non_string_pin(repo) -> None:
    assert pin_exec.pin_of(repo) is None
    (repo / ".kit.toml").write_text("kit = [\n")
    assert pin_exec.pin_of(repo) is None
    (repo / ".kit.toml").write_text("kit = 3\n")
    assert pin_exec.pin_of(repo) is None
    (repo / ".kit.toml").write_text('kit = "0.7.2"\n')
    assert pin_exec.pin_of(repo) == "0.7.2"


def test_pin_set_creates_an_absent_kit_toml(repo) -> None:
    assert cli.main(["pin", "set", "0.7.2", str(repo)], ctx=ctx_of(repo)) == 0
    assert (repo / ".kit.toml").read_text() == 'kit = "0.7.2"\n'
    files = subprocess.run(["git", "show", "--name-only", "--format=", "kit-pin-0.7.2"], cwd=repo, capture_output=True, text=True, check=True)
    assert files.stdout.strip() == ".kit.toml"
