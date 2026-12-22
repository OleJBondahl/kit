"""`kit export publish`: the allow-listed copy, the scans, the head guard and the verb's exit codes, on local repos."""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

import pytest

from kit_cli import cli
from kit_cli.config import Context
from kit_cli.errors import KitError
from kit_cli.exportlib import files, scan
from kit_cli.verbs import export

COMMIT = ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m")


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


def make_repo(path: Path, *, kit_toml: bool = True) -> Path:
    path.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    (path / "a.txt").write_text("a\n")
    if kit_toml:
        (path / ".kit.toml").write_text('kit = "0.7.2"\n')
    git(path, "add", "-A")
    git(path, *COMMIT, "c")
    return path


def bare(path: Path) -> Path:
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(path)], check=True)
    return path


def stopped(call, *args) -> KitError:
    with pytest.raises(KitError) as caught:
        call(*args)
    return caught.value


def step_code(error: KitError) -> str:
    return str(error).split("]")[0].removeprefix("STOP[")


def test_an_empty_public_repo_passes_step_1(tmp_path):
    repo = make_repo(tmp_path / "proj")
    empty = bare(tmp_path / "empty.git")
    config = {"public": {"remote": str(empty), "name": "x"}, "allow": {"root_files": True, "dirs": []}}
    args = argparse.Namespace(clone_from=str(empty), dry_run=True, ref=None, version="0.1.0")
    clone = files.step1(repo, config, args, tmp_path / "state")
    assert (clone / "a.txt").read_text() == "a\n"


def test_the_names_scan_runs_the_configured_command_and_is_skipped_without_one(tmp_path, monkeypatch, capsys):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "names.py").write_text("")
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 1, "<consumer name #1> hit\n", "")

    monkeypatch.setattr(scan.subprocess, "run", fake_run)
    args = argparse.Namespace(names_tool=None)
    config = {"scan": {"names_command": "uv run python tools/names.py tree {path}"}}
    assert scan.names_tool_hits(tmp_path, config, tmp_path / "clone", args) == ["<consumer name #1> hit"]
    assert seen["cmd"][-2:] == ["tree", str(tmp_path / "clone")]
    seen.clear()
    assert scan.names_tool_hits(tmp_path, {"scan": {}}, tmp_path / "clone", args) == []
    assert "cmd" not in seen
    assert "names scan skipped" in capsys.readouterr().out


def test_a_failing_names_tool_that_does_not_exist_is_refused_with_step_12(tmp_path):
    args = argparse.Namespace(names_tool="uv run python tools/none.py {path}")
    assert step_code(stopped(scan.names_tool_hits, tmp_path, {"scan": {}}, tmp_path / "clone", args)) == "12"


def fake_gitleaks(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


def test_gitleaks_is_found_through_the_config_from_a_worktree_never_through_path(tmp_path):
    primary = make_repo(tmp_path / "proj")
    tool = fake_gitleaks(tmp_path / "shared" / "tools" / "gitleaks")
    worktree = tmp_path / "proj-wt"
    git(primary, "worktree", "add", "-q", str(worktree), "-b", "wt")
    config = {"scan": {"gitleaks": "../shared/tools/gitleaks"}}
    assert scan.find_gitleaks(worktree, config, ".kit-state") == str(tool.resolve())
    assert scan.find_gitleaks(primary, config, ".kit-state") == str(tool.resolve())


def test_gitleaks_defaults_to_the_state_dir_tools_folder(tmp_path):
    repo = make_repo(tmp_path / "proj")
    tool = fake_gitleaks(repo / ".kit-state" / "tools" / "gitleaks")
    assert scan.find_gitleaks(repo, {"scan": {}}, ".kit-state") == str(tool.resolve())


def test_gitleaks_on_path_alone_is_refused(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "proj")
    fake_gitleaks(tmp_path / "bin" / "gitleaks")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    assert step_code(stopped(scan.find_gitleaks, repo, {"scan": {}}, ".kit-state")) == "12"


ROOT_CONFIG = '[allow]\nroot_files = true\ndirs = ["packages", "examples/demo-parts"]\nfiles = ["examples/README.md"]\n'


def examples_setup(tmp_path):
    """A public repo holding a root-owned and an examples-owned folder, and the examples repo."""
    work = make_repo(tmp_path / "pub")
    for rel in ("examples/demo-parts/x", "examples/box-fix/y", "examples/README.md"):
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text("old\n")
    git(work, "add", "-A")
    git(work, *COMMIT, "export", "-m", "Acme-Export: 0.0.1")
    repo = make_repo(tmp_path / "ex")
    (repo / "box-fix").mkdir()
    (repo / "box-fix/z").write_text("new\n")
    git(repo, "add", "-A")
    git(repo, *COMMIT, "c")
    root = tmp_path / "root.toml"
    root.write_text(ROOT_CONFIG)
    config = {"public": {"remote": str(work), "name": "x", "prefix": "examples"}, "allow": {"root_files": False, "dirs": ["box-fix"]}}
    args = argparse.Namespace(clone_from=str(work), dry_run=True, ref=None, version="0.1.0", root_config=root)
    return repo, config, args


def test_a_prefixed_export_keeps_the_root_exports_paths_under_its_prefix(tmp_path):
    repo, config, args = examples_setup(tmp_path)
    clone = files.step1(repo, config, args, tmp_path / "state")
    assert (clone / "examples/demo-parts/x").read_text() == "old\n"
    assert (clone / "examples/README.md").read_text() == "old\n"
    assert not (clone / "examples/box-fix/y").exists()
    assert (clone / "examples/box-fix/z").read_text() == "new\n"


def test_the_ownership_check_names_a_root_owned_path_the_export_would_change(tmp_path):
    repo, config, args = examples_setup(tmp_path)
    config["allow"]["dirs"] = ["box-fix", "demo-parts"]
    (repo / "demo-parts").mkdir()
    (repo / "demo-parts/x").write_text("changed\n")
    git(repo, "add", "-A")
    git(repo, *COMMIT, "c2")
    assert step_code(stopped(files.step1, repo, config, args, tmp_path / "state")) == "11"  # lands at examples/demo-parts/x


def test_a_prefixed_export_without_a_readable_root_config_is_a_usage_error(tmp_path):
    repo, config, args = examples_setup(tmp_path)
    for value in (None, tmp_path / "missing.toml"):
        args.root_config = value
        error = stopped(files.step1, repo, config, args, tmp_path / "state")
        assert step_code(error) == "10"
        assert error.code == 2


def test_the_head_guard_needs_a_trailer_key_and_refuses_an_outside_commit(tmp_path):
    work = make_repo(tmp_path / "pub")
    git(work, *COMMIT, "outside change", "--allow-empty")
    assert "skipped ([public] trailer is not set)" in files.head_guard(work, {"public": {}})
    error = stopped(files.head_guard, work, {"public": {"trailer": "Acme-Export"}})
    assert step_code(error) == "16"
    git(work, *COMMIT, "release\n\nAcme-Export: x 1.0.0", "--allow-empty")
    assert "is an export (Acme-Export: x 1.0.0)" in files.head_guard(work, {"public": {"trailer": "Acme-Export"}})


def project_with_config(tmp_path, extra=""):
    """A private project, an empty public remote, a fake gitleaks and a public.toml whose commands all exit 0."""
    repo = make_repo(tmp_path / "proj")
    fake_gitleaks(repo / ".kit-state" / "tools" / "gitleaks")
    remote = bare(tmp_path / "pub.git")
    toml = f'[public]\nname = "acme"\nremote = "{remote}"\ntitle = "Acme"\nsync = "true"\nci = "true"\ntrailer = "Acme-Export"\n{extra}\n'
    (repo / "public.toml").write_text(toml + "[allow]\nroot_files = true\ndirs = []\n")
    git(repo, "add", "-A")
    git(repo, *COMMIT, "config")
    return repo, remote


def ctx_for(tmp_path) -> Context:
    return Context(cwd=tmp_path, env={})


def test_a_dry_run_exports_scans_commits_and_stops_before_every_push(tmp_path, capsys):
    repo, remote = project_with_config(tmp_path)
    code = cli.main(["export", "publish", str(repo), "1.2.3", "--dry-run"], ctx=ctx_for(tmp_path))
    out = capsys.readouterr().out
    assert code == 0
    assert "PUBLISH DRY RUN OK Acme 1.2.3" in out
    assert "step 4: skipped" in out
    clone = repo / ".kit-state" / "publish" / "acme" / "clone"
    assert (
        "Acme-Export: acme 1.2.3"
        in subprocess.run(["git", "-C", str(clone), "log", "-1", "--format=%B"], capture_output=True, text=True, check=True).stdout
    )
    assert subprocess.run(["git", "-C", str(remote), "rev-parse", "-q", "--verify", "HEAD"], check=False, capture_output=True).returncode != 0


def test_a_red_ci_command_is_refused_with_step_13(tmp_path, capsys):
    repo, _ = project_with_config(tmp_path)
    toml = (repo / "public.toml").read_text().replace('ci = "true"', 'ci = "false"')
    (repo / "public.toml").write_text(toml)
    git(repo, "add", "-A")
    git(repo, *COMMIT, "red")
    assert cli.main(["export", "publish", str(repo), "1.2.3", "--dry-run"], ctx=ctx_for(tmp_path)) == 1
    assert "STOP[13]" in capsys.readouterr().err


def test_a_real_tagged_run_without_notes_is_refused_before_any_export(tmp_path, capsys):
    repo, _ = project_with_config(tmp_path)
    assert cli.main(["export", "publish", str(repo), "1.2.3"], ctx=ctx_for(tmp_path)) == 1
    assert "STOP[14]" in capsys.readouterr().err
    assert not (repo / ".kit-state" / "publish").exists()


def test_dry_run_only_flags_and_a_bad_version_are_usage_errors(tmp_path, capsys):
    repo, _ = project_with_config(tmp_path)
    assert cli.main(["export", "publish", str(repo), "1.2.3", "--skip-ci"], ctx=ctx_for(tmp_path)) == 2
    assert "only for --dry-run" in capsys.readouterr().err
    assert cli.main(["export", "publish", str(repo), "1.2", "--dry-run"], ctx=ctx_for(tmp_path)) == 2
    assert "not X.Y.Z" in capsys.readouterr().err


def test_a_name_starting_with_a_dash_is_refused_with_exit_2(tmp_path, capsys):
    assert cli.main(["export", "publish", "--", "-proj", "1.2.3"], ctx=ctx_for(tmp_path)) == 2
    assert "looks like an option" in capsys.readouterr().err


def test_a_repo_without_kit_toml_exits_2_naming_it(tmp_path, capsys):
    repo = make_repo(tmp_path / "plain", kit_toml=False)
    assert cli.main(["export", "publish", str(repo), "1.2.3", "--dry-run"], ctx=ctx_for(tmp_path)) == 2
    assert ".kit.toml" in capsys.readouterr().err


def test_the_start_line_reports_the_gap_since_the_newest_release_exit_in_the_configured_folder(tmp_path, capsys):
    repo = tmp_path / "proj"
    (repo / "marks").mkdir(parents=True)
    (repo / "marks" / "release-1.exit").write_text("0")
    export.start_line({"public": {"release_exit_dir": "marks"}}, repo, repo / ".kit-state" / "publish" / "acme")
    assert "since_release_exit=" in capsys.readouterr().out
    export.start_line({"public": {}}, repo, repo / ".kit-state" / "publish" / "acme")
    assert "since_release_exit" not in capsys.readouterr().out


def test_skip_ci_dry_run_reports_the_skip(tmp_path, capsys):
    repo, _ = project_with_config(tmp_path)
    assert cli.main(["export", "publish", str(repo), "1.2.3", "--dry-run", "--skip-ci"], ctx=ctx_for(tmp_path)) == 0
    assert "ci SKIPPED (--skip-ci)" in capsys.readouterr().out


def test_a_failing_sync_command_is_refused_with_step_13(tmp_path, capsys):
    repo, _ = project_with_config(tmp_path)
    (repo / "public.toml").write_text((repo / "public.toml").read_text().replace('sync = "true"', 'sync = "false"'))
    git(repo, "add", "-A")
    git(repo, *COMMIT, "bad sync")
    assert cli.main(["export", "publish", str(repo), "1.2.3", "--dry-run"], ctx=ctx_for(tmp_path)) == 1
    assert "the sync command failed" in capsys.readouterr().err


def test_a_missing_config_file_exits_2_with_step_10(tmp_path, capsys):
    repo, _ = project_with_config(tmp_path)
    missing = tmp_path / "nope.toml"
    assert cli.main(["export", "publish", str(repo), "1.2.3", "--dry-run", "--config", str(missing)], ctx=ctx_for(tmp_path)) == 2
    assert "STOP[10]" in capsys.readouterr().err


def fake_gh(folder: Path, exit_code: int) -> None:
    folder.mkdir()
    script = folder / "gh"
    script.write_text(f"#!/bin/sh\necho gh-said-no >&2\nexit {exit_code}\n")
    script.chmod(0o755)


@pytest.mark.parametrize(("exit_code", "code"), [(0, 0), (1, 1)])
def test_a_real_tagged_run_pushes_main_and_tag_then_creates_the_release(tmp_path, monkeypatch, capsys, exit_code, code):
    repo, remote = project_with_config(tmp_path, 'tag = "v{version}"')
    git(repo, "tag", "v1.2.3")
    notes = tmp_path / "notes.md"
    notes.write_text("what changed\n")
    fake_gh(tmp_path / "bin", exit_code)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    argv = ["export", "publish", str(repo), "1.2.3", "--notes-file", str(notes)]
    assert cli.main(argv, ctx=ctx_for(tmp_path)) == code
    captured = capsys.readouterr()
    tags = subprocess.run(["git", "-C", str(remote), "tag"], capture_output=True, text=True, check=True).stdout
    assert "v1.2.3" in tags
    assert ("step 4: done" in captured.out) == (code == 0)
    assert ("gh release create" in captured.err) == (code == 1)


def test_allowed_matches_path_globs_and_optional_patterns():
    entries = [{"path": "docs/*.md"}, {"path": "x/*", "pattern": "^generic-"}]
    assert scan.allowed("docs/a.md", "any", entries)
    assert scan.allowed("x/f", "generic-key", entries)
    assert not scan.allowed("x/f", "aws-key", entries)
    assert not scan.allowed("src/a.md", "any", entries)


def test_the_names_tool_exit_codes_and_a_missing_executable(tmp_path, monkeypatch):
    args = argparse.Namespace(names_tool="tool {path}")
    clone = tmp_path / "clone"

    def clean(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(scan.subprocess, "run", clean)
    assert scan.names_tool_hits(tmp_path, {}, clone, args) == []

    def boom(cmd, **kwargs):
        raise OSError("no such tool")

    monkeypatch.setattr(scan.subprocess, "run", boom)
    assert step_code(stopped(scan.names_tool_hits, tmp_path, {}, clone, args)) == "12"


def scripted_gitleaks(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\nfor last; do :; done\n{body}\n")
    path.chmod(0o755)


def leak_args(repo: Path, tmp_path: Path):
    clone = tmp_path / "clone"
    clone.mkdir()
    (clone / "k.txt").write_text("secret\n")
    state = tmp_path / "state"
    state.mkdir()
    return clone, state, argparse.Namespace(state_name=".kit-state", names_tool=None)


def test_gitleaks_hits_list_findings_and_honour_the_allow_list(tmp_path):
    repo = make_repo(tmp_path / "proj")
    clone, state, args = leak_args(repo, tmp_path)
    finding = f'[{{"File": "{clone / "k.txt"}", "RuleID": "aws-key", "StartLine": 3}}]'
    scripted_gitleaks(repo / ".kit-state" / "tools" / "gitleaks", f"echo '{finding}' > \"$last\"\nexit 1")
    assert scan.gitleaks_hits(repo, {}, clone, state, args) == ["k.txt:3: secret (aws-key)"]
    allow = {"scan": {"allow": [{"path": "k.txt", "pattern": "aws"}]}}
    assert scan.gitleaks_hits(repo, allow, clone, state, args) == []
    assert step_code(stopped(scan.scan_tree, repo, {"scan": {}}, clone, args, state)) == "12"


def test_gitleaks_crash_and_no_report_are_told_apart(tmp_path):
    repo = make_repo(tmp_path / "proj")
    clone, state, args = leak_args(repo, tmp_path)
    tool = repo / ".kit-state" / "tools" / "gitleaks"
    scripted_gitleaks(tool, "exit 0")
    assert scan.gitleaks_hits(repo, {}, clone, state, args) == []
    scripted_gitleaks(tool, "exit 7")
    assert step_code(stopped(scan.gitleaks_hits, repo, {}, clone, state, args)) == "12"


def test_release_files_are_scanned_unpacked_and_attached_before_the_tag(tmp_path, monkeypatch, capsys):
    (tmp_path / "names.py").write_text(
        "import pathlib, sys\nif any('secret' in p.read_text(errors='ignore') for p in pathlib.Path(sys.argv[1]).rglob('*') if p.is_file()):\n"
        "    print('<consumer name #1> hit')\n    sys.exit(1)\n"
    )
    (tmp_path / "build.py").write_text(
        "import sys, zipfile\nzipfile.ZipFile('x.mcpb', 'w', zipfile.ZIP_DEFLATED).writestr('a.txt', open(sys.argv[1]).read())\n"
    )
    repo, _ = project_with_config(tmp_path, 'release_files = ["*.mcpb"]')
    argv = ["export", "publish", str(repo), "1.2.3", "--dry-run", "--names-tool", f"python3 {tmp_path / 'names.py'} {{path}}"]
    toml = (repo / "public.toml").read_text().replace('ci = "true"', f'ci = "python3 {tmp_path / "build.py"} {tmp_path / "word"}"')
    (repo / "public.toml").write_text(toml)
    for word, code in (("fine", 0), ("secret", 1)):
        (tmp_path / "word").write_text(word)
        assert cli.main(argv, ctx=ctx_for(tmp_path)) == code
    assert "STOP[12]" in capsys.readouterr().err

    state = repo / ".kit-state" / "publish" / "acme"
    args = argparse.Namespace(version="1.2.3", dry_run=False, notes_file=tmp_path / "n.md", names_tool=None, state_name=".kit-state")
    config = {"public": {"title": "T", "release_files": ["*.mcpb"]}}
    attach = scan.release_files(repo, config, args, state, state / "clone")
    calls = []
    monkeypatch.setattr(export, "git", lambda *_a, **_k: "")
    monkeypatch.setattr(export.subprocess, "run", lambda argv, **_k: calls.append(argv) or subprocess.CompletedProcess(argv, 0, "", ""))
    export.step4(config, args, state / "clone", attach)
    assert calls[0][:5] == ["gh", "release", "create", "v1.2.3", str(state / "clone" / "x.mcpb")]
    assert step_code(stopped(scan.release_files, repo, {"public": {"release_files": ["*.whl"]}}, args, state, state / "clone")) == "14"


def test_an_executable_file_stays_executable_in_the_public_clone(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "proj")
    (repo / "run").write_text("#!/bin/sh\n")
    (repo / "run").chmod(0o755)
    git(repo, "add", "-A")
    git(repo, *COMMIT, "run")
    empty = bare(tmp_path / "empty.git")
    config = {"public": {"remote": str(empty), "name": "x"}, "allow": {"root_files": True, "dirs": []}}
    args = argparse.Namespace(clone_from=str(empty), dry_run=True, ref=None, version="0.1.0")
    for filemode in ("true", "false"):  # false: the Windows default
        monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
        monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.filemode")
        monkeypatch.setenv("GIT_CONFIG_VALUE_0", filemode)
        clone = files.step1(repo, config, args, tmp_path / "state")
        assert os.access(clone / "run", os.X_OK)
        listed = subprocess.run(["git", "-C", str(clone), "ls-files", "-s"], capture_output=True, text=True, check=True).stdout
        assert [line.split()[0] for line in listed.splitlines() if line.endswith(("run", "a.txt"))] == ["100644", "100755"]


def test_a_name_scan_that_is_set_but_empty_or_misspelt_is_refused(tmp_path, capsys):
    args = argparse.Namespace(names_tool=None)
    assert step_code(stopped(scan.names_tool_hits, tmp_path, {"scan": {"names_command": " "}}, tmp_path, args)) == "12"
    repo, _ = project_with_config(tmp_path, '[scan]\nnames_comand = "x"')
    assert cli.main(["export", "publish", str(repo), "1.2.3", "--dry-run"], ctx=ctx_for(tmp_path)) == 2
    assert "names_comand" in capsys.readouterr().err
