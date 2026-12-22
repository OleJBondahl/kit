"""`kit export site` and step 5 of `publish`: the gh-pages tree, the Pages poll, the examples root and the verb's exit codes."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import pytest

from kit_cli import cli
from kit_cli.config import Context
from kit_cli.errors import KitError
from kit_cli.exportlib import site

COMMIT = ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m")
SHA = "77ec97ad0000"
REMOTE = "https://github.com/acme/widgets.git"


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


def make_clone(root: Path) -> Path:
    """A public clone holding `examples/box-fix/build.py`, the shape of public main."""
    leaf = root / "examples" / "box-fix"
    leaf.mkdir(parents=True)
    (leaf / "build.py").write_text("", encoding="utf-8")
    return root


def seeded_remote(tmp_path, entries):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "init", "-q", "-b", "gh-pages", str(seed)], check=True)
    for rel in entries:
        (seed / rel).parent.mkdir(parents=True, exist_ok=True)
        (seed / rel).write_text("old")
    git(seed, "add", "-A")
    git(seed, *COMMIT, "seed")
    git(seed, "push", "-q", str(remote), "gh-pages")
    return remote


def new_site(tmp_path, version):
    out = tmp_path / "site"
    for rel in (f"{version}/index.html", "latest/index.html", "index.html", "llms.txt"):
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text("new")
    return out


def push(tmp_path, remote, version, monkeypatch, keep=3):
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setattr(site, "verify_pages", lambda *_a: None)  # a local remote has no Pages
    config = {"public": {"remote": str(remote), "title": "T"}, "site": {"keep_versions": keep}}
    site.push_pages(config, argparse.Namespace(version=version, dry_run=False), state, new_site(tmp_path, version))
    check = tmp_path / "check"
    subprocess.run(["git", "clone", "-q", "-b", "gh-pages", str(remote), str(check)], check=True)
    return check


def test_a_new_site_keeps_old_versions_and_drops_the_flat_unversioned_site(tmp_path, monkeypatch):
    remote = seeded_remote(tmp_path, ["0.18.0/index.html", "guide/old.html", "index.html"])
    check = push(tmp_path, remote, "0.19.5", monkeypatch)
    names = sorted(p.name for p in check.iterdir() if p.name != ".git")
    assert names == [".nojekyll", "0.18.0", "0.19.5", "index.html", "latest", "llms.txt"]
    assert (check / "index.html").read_text() == "new"
    count = subprocess.run(["git", "-C", str(check), "rev-list", "--count", "HEAD"], capture_output=True, text=True, check=True)
    assert count.stdout.strip() == "2"  # a new commit on the old history, not an orphan


def test_a_five_version_site_plus_the_new_one_keeps_three_by_numeric_order(tmp_path, monkeypatch):
    remote = seeded_remote(tmp_path, [f"{v}/index.html" for v in ("0.23.7", "0.23.8", "0.23.9", "0.23.10", "0.22.0")])
    check = push(tmp_path, remote, "0.23.11", monkeypatch)
    names = sorted(p.name for p in check.iterdir() if p.name not in (".git", ".nojekyll", "latest", "index.html", "llms.txt"))
    assert names == ["0.23.10", "0.23.11", "0.23.9"]  # 0.23.10 outranks 0.23.8


def test_a_site_table_without_keep_versions_is_refused_naming_the_key():
    with pytest.raises(KitError, match="keep_versions") as caught:
        site.push_pages({"public": {}, "site": {}}, argparse.Namespace(version="1.0.0", dry_run=True), Path(), Path())
    assert "STOP[15]" in str(caught.value)


def stub_gh(monkeypatch, builds_per_call):
    """gh api answers one list of builds per call (the last repeats); returns the call log."""
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        builds = builds_per_call[min(len(calls), len(builds_per_call)) - 1]
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(builds), stderr="")

    monkeypatch.setattr(site.subprocess, "run", fake_run)
    monkeypatch.setattr(site.time, "sleep", lambda _seconds: None)
    return calls


def test_pages_built_prints_ok_after_waiting(monkeypatch, capsys):
    other = {"commit": "other", "status": "errored", "error": {"message": "old"}}
    building = [other, {"commit": SHA, "status": "building"}]
    calls = stub_gh(monkeypatch, [[other], building, [{"commit": SHA, "status": "built"}, other]])
    site.verify_pages(REMOTE, SHA)
    assert f"step 5: Pages built {SHA}" in capsys.readouterr().out
    assert len(calls) == 3
    assert calls[0][:3] == ["gh", "api", "repos/acme/widgets/pages/builds"]


def test_pages_errored_is_refused_naming_sha_message_and_the_verb(monkeypatch):
    stub_gh(monkeypatch, [[{"commit": SHA, "status": "errored", "error": {"message": "Page build failed."}}]])
    with pytest.raises(KitError) as caught:
        site.verify_pages(REMOTE, SHA)
    text = str(caught.value)
    assert "STOP[15]" in text
    assert SHA in text
    assert "Page build failed." in text
    assert "kit export site" in text


def test_pages_timeout_is_refused_naming_sha(monkeypatch):
    calls = stub_gh(monkeypatch, [[{"commit": SHA, "status": "building"}]])
    with pytest.raises(KitError, match=SHA):
        site.verify_pages(REMOTE, SHA)
    assert len(calls) == site.PAGES_POLL_LIMIT // site.PAGES_POLL_SECONDS + 1


def test_a_real_run_with_a_site_config_but_no_site_examples_is_refused_naming_the_flag():
    args = argparse.Namespace(site_examples=None, dry_run=False)
    with pytest.raises(KitError, match="--site-examples <examples repo>/<state dir>/publish/<its name>/clone") as caught:
        site.step5(Path(), {"site": {}}, args, Path())
    assert "STOP[15]" in str(caught.value)
    site.step5(Path(), {}, args, Path())  # a config with no [site] has no step 5


def test_the_root_holds_the_example_folders_and_a_leaf_or_an_empty_clone_is_refused(tmp_path):
    clone = make_clone(tmp_path / "clone")
    config = {"public": {}}
    assert site.examples_root(clone, config) == clone / "examples"
    with pytest.raises(KitError, match=r"STOP\[15\]"):  # the caller handed the example folder itself
        site.examples_root(clone / "examples" / "box-fix", config)
    with pytest.raises(KitError, match=r"STOP\[15\]"):
        site.examples_root(tmp_path, config)


def test_the_examples_root_is_the_public_toml_key_when_set(tmp_path):
    leaf = tmp_path / "clone" / "demos" / "box-fix"
    leaf.mkdir(parents=True)
    (leaf / "build.py").write_text("")
    assert site.examples_root(tmp_path / "clone", {"public": {"examples_root": "demos"}}) == tmp_path / "clone" / "demos"


def test_both_paths_hand_the_site_build_the_examples_root(tmp_path, monkeypatch):
    """`export site` and step 5 pass the same folder, `<clone>/examples`, as {examples}."""
    seen = []
    monkeypatch.setattr(site, "build_site", lambda *a: seen.append(a[5]) or tmp_path)
    monkeypatch.setattr(site, "push_pages", lambda *_a: None)
    monkeypatch.setattr(site, "head_guard", lambda *_a: "")
    monkeypatch.setattr(site, "git", lambda cwd, *_a, **_k: make_clone(cwd / "site-clone") and "")
    config = {"public": {"remote": "r", "title": "T"}}
    args = argparse.Namespace(clone_from=None, dry_run=True, version="1.0.0", site_examples=make_clone(tmp_path / "ex"))
    state = tmp_path / "state"
    site.site_only(tmp_path, config, args, state)
    site.step5(tmp_path, config, args, state)
    assert seen == [state / "site-clone" / "examples", tmp_path / "ex" / "examples"]


def test_the_site_command_gets_the_repo_path_for_repo(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(site, "run", lambda cmd, *_a, **_k: seen.append(cmd) or 1)
    args = argparse.Namespace(site_command="uv run python {repo}/tools/s.py --root . {examples}")
    with pytest.raises(KitError, match=r"STOP\[15\]"):
        site.build_site(tmp_path / "wt", {"site": {}}, args, tmp_path, tmp_path / "clone", tmp_path / "ex")
    assert seen[0][3:] == [f"{tmp_path / 'wt'}/tools/s.py", "--root", ".", str(tmp_path / "ex")]


def site_project(tmp_path):
    """A private project with a [site] config, a public remote whose main holds an example folder, and a fake gitleaks."""
    repo = tmp_path / "proj"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / ".kit.toml").write_text('kit = "0.7.2"\n')
    (repo / ".kit-state" / "tools").mkdir(parents=True)
    tool = repo / ".kit-state" / "tools" / "gitleaks"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    public = make_clone(tmp_path / "pubwork")
    subprocess.run(["git", "init", "-q", "-b", "main", str(public)], check=True)
    git(public, "add", "-A")
    git(public, *COMMIT, "main")
    command = "sh -c 'mkdir -p out && echo hi > out/index.html'"
    toml = f'[public]\nname = "acme"\nremote = "{public}"\ntitle = "Acme"\n[site]\ncommand = "{command}"\nout = "out"\nkeep_versions = 2\n'
    (repo / "public.toml").write_text(toml)
    return repo


def test_the_site_verb_builds_scans_and_stops_before_the_push_in_a_dry_run(tmp_path, capsys):
    repo = site_project(tmp_path)
    code = cli.main(["export", "site", str(repo), "1.2.3", "--dry-run"], ctx=Context(cwd=tmp_path, env={}))
    out = capsys.readouterr().out
    assert code == 0
    assert "SITE ONLY DRY RUN OK Acme 1.2.3" in out
    assert "push skipped (--dry-run)" in out


def test_site_examples_on_a_config_with_no_site_is_a_usage_error_before_any_export(tmp_path, capsys):
    repo = tmp_path / "proj"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / ".kit.toml").write_text('kit = "0.7.2"\n')
    (repo / "public.toml").write_text('[public]\nname = "x"\nremote = "r"\ntitle = "T"\n')
    argv = ["export", "publish", str(repo), "1.2.3", "--dry-run", "--site-examples", str(tmp_path)]
    assert cli.main(argv, ctx=Context(cwd=tmp_path, env={})) == 2
    assert "this config has none" in capsys.readouterr().err
    assert not (repo / ".kit-state" / "publish" / "x" / "clone").exists()


def test_the_site_verb_refuses_a_config_without_site_a_dash_name_and_a_missing_kit_toml(tmp_path, capsys):
    repo = tmp_path / "proj"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    ctx = Context(cwd=tmp_path, env={})
    assert cli.main(["export", "site", str(repo), "1.2.3"], ctx=ctx) == 2
    assert ".kit.toml" in capsys.readouterr().err
    (repo / ".kit.toml").write_text('kit = "0.7.2"\n')
    (repo / "public.toml").write_text('[public]\nname = "x"\nremote = "r"\ntitle = "T"\n')
    assert cli.main(["export", "site", str(repo), "1.2.3"], ctx=ctx) == 2
    assert "no [site]" in capsys.readouterr().err
    assert cli.main(["export", "site", "--", "-proj", "1.2.3"], ctx=ctx) == 2
    assert "looks like an option" in capsys.readouterr().err


def test_a_site_command_without_examples_needs_no_examples_folder(tmp_path, capsys):
    repo = site_project(tmp_path)
    public = tmp_path / "pubwork"
    git(public, "rm", "-rq", "examples")
    git(public, *COMMIT, "no examples")
    assert cli.main(["export", "site", str(repo), "1.2.3", "--dry-run"], ctx=Context(cwd=tmp_path, env={})) == 0
    assert "SITE ONLY DRY RUN OK" in capsys.readouterr().out
    toml = (repo / "public.toml").read_text().replace("echo hi", "echo {examples}")
    (repo / "public.toml").write_text(toml)
    assert cli.main(["export", "site", str(repo), "1.2.3", "--dry-run"], ctx=Context(cwd=tmp_path, env={})) == 1
    assert "STOP[15]" in capsys.readouterr().err


def test_a_custom_domain_file_survives_the_next_site_and_a_new_one_replaces_it(tmp_path, monkeypatch):
    remote = seeded_remote(tmp_path, ["CNAME", "stale.html"])
    check = push(tmp_path, remote, "1.0.0", monkeypatch)
    assert (check / "CNAME").read_text() == "old"
    assert not (check / "stale.html").exists()
    site.keep_versions(check, {"CNAME": b"new.example"}, 1)
    assert (check / "CNAME").read_text() == "new.example"
