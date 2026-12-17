import http.client
import json
import os
import socket
import subprocess
import threading
import urllib.request
from pathlib import Path

import pytest

from kit_cli import cli, pin_exec
from kit_cli.config import Context, load_project
from kit_cli.errors import KitError
from kit_cli.verbs import dash, dash_service


def _once(repo: Path, *args: str) -> int:
    return cli.main(["dash", "--once", *args], ctx=Context(cwd=repo))


def _panels(repo: Path, *panels: str) -> None:
    (repo / ".kit.toml").write_text('kit = "0.7.0"\n' + "".join(f"[[dash.panels]]\n{p}\n" for p in panels))


def test_once_without_kit_toml_shows_the_git_panels(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _once(repo) == 0
    out = capsys.readouterr().out
    assert out.startswith("<!doctype html>")
    assert "<h2>worktrees</h2>" in out
    assert "<h2>origin/main</h2>" in out
    assert "state log" not in out
    assert str(repo) in out
    assert '<meta http-equiv="refresh" content="180">' in out


def test_worktree_row_has_branch_subject_and_ahead(repo: Path) -> None:
    code, out, _ = dash.worktrees(repo)
    row = json.loads(out)[0]
    assert code == 0
    assert (row["branch"], row["subject"]) == ("main", "first")


def test_state_log_panel_reads_the_log_section_only(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / ".kit.toml").write_text('kit = "0.7.0"\n')
    state = repo / ".kit-state"
    state.mkdir()
    (state / "ORCHESTRATOR-STATE.md").write_text("# s\nintro-line\n## LOG (newest first)\n- newest\n- older\n## Other\ntail-line\n")
    assert _once(repo) == 0
    out = capsys.readouterr().out
    assert "- newest" in out
    assert "intro-line" not in out
    assert "tail-line" not in out


def test_project_panel_runs_in_the_toplevel_and_shows_age_and_runtime(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _panels(repo, 'title = "greet"\nrun = "echo hello; pwd"')
    assert _once(repo) == 0
    out = capsys.readouterr().out
    assert "<h2>greet</h2>" in out
    assert f"hello\n{repo}" in out
    assert "updated 0 s ago, ran " in out


def test_output_is_escaped(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _panels(repo, 'title = "<b>x</b>"\nrun = "echo \'<script>alert(1)</script> & \\"q\\"\'"')
    assert _once(repo) == 0
    out = capsys.readouterr().out
    assert "<script>" not in out
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;q&quot;" in out
    assert "&lt;b&gt;x&lt;/b&gt;" in out


def test_json_list_of_objects_becomes_a_table_and_cells_are_escaped(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rows = json.dumps([{"name": "a<b", "n": 1}, {"name": "c", "extra": [1]}])
    _panels(repo, f'title = "t"\nrun = """echo \'{rows}\'"""')
    assert _once(repo) == 0
    out = capsys.readouterr().out
    assert "<th>name</th><th>n</th><th>extra</th>" in out
    assert "<td>a&lt;b</td><td>1</td><td></td>" in out
    assert "<td>[1]</td>" in out


def test_json_that_is_not_a_list_of_objects_stays_text(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _panels(repo, 'title = "t"\nrun = "echo \'[1, 2]\'"')
    assert _once(repo) == 0
    out = capsys.readouterr().out
    assert "<pre>[1, 2]</pre>" in out
    assert "<table><tr><th>" not in out.split("<h2>t</h2>")[1]


def test_failing_panel_shows_exit_code_and_stderr_tail_without_crashing(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _panels(repo, 'title = "bad"\nrun = "echo oops >&2; exit 3"', 'title = "good"\nrun = "echo fine"')
    assert _once(repo) == 0
    out = capsys.readouterr().out
    assert "exit code 3" in out
    assert "oops" in out
    assert "fine" in out


def test_timeout_kills_the_panel_and_reports(repo: Path) -> None:
    code, _, err = dash.shell("sleep 30", repo, 0.2)
    assert code == dash.TIMED_OUT
    assert "timed out after 0.2 s" in err


def test_panel_every_overrides_the_page_interval() -> None:
    now = [0.0]
    runs: list[int] = []
    fast = dash.Panel("fast", 10, lambda: (runs.append(1) or 0, "x", ""))
    slow = dash.Panel("slow", None, lambda: (0, "y", ""))
    page = dash.Dash(lambda: [fast, slow], 100, clock=lambda: now[0])
    page.page()
    now[0] = 50
    page.page()
    assert len(runs) == 2
    assert page.cache["slow"].at == 0
    assert page.cache["fast"].at == 50


def test_age_is_shown_from_the_cache_without_rerun() -> None:
    now = [0.0]
    count = []
    panel = dash.Panel("p", None, lambda: (count.append(1) or 0, "x", ""))
    page = dash.Dash(lambda: [panel], 180, clock=lambda: now[0])
    page.page()
    now[0] = 120
    assert "updated 2 min ago" in page.page()
    assert len(count) == 1
    now[0] = 181
    page.page()
    assert len(count) == 2


def test_an_oserror_in_a_panel_is_shown_not_raised() -> None:
    def boom() -> tuple[int, str, str]:
        raise OSError("gone")

    page = dash.Dash(lambda: [dash.Panel("p", None, boom)], 180).page()
    assert "exit code 1" in page
    assert "gone" in page


@pytest.mark.parametrize(
    "toml",
    [
        "dash = 1",
        "[dash]\npanels = 3",
        "[dash]\npanels = [1]",
        '[[dash.panels]]\ntitle = "t"',
        '[[dash.panels]]\ntitle = "t"\nrun = ""',
        '[[dash.panels]]\ntitle = "t"\nrun = "x"\nevery = 0',
        '[[dash.panels]]\ntitle = "t"\nrun = "x"\nevery = true',
        '[[dash.panels]]\ntitle = "t"\nrun = "x"\nevery = "5"',
        '[[dash.panels]]\ntitle = "t"\nrun = "x"\nbogus = 1',
        "[dash]\nbogus = 1",
    ],
)
def test_bad_dash_shape_is_refused_naming_the_key(repo: Path, toml: str) -> None:
    (repo / ".kit.toml").write_text(toml + "\n")
    with pytest.raises(KitError, match="dash") as error:
        load_project(repo)
    assert error.value.code == 2


@pytest.mark.parametrize("args", [["--port", "0"], ["--port", "70000"], ["--every", "0"]])
def test_out_of_range_arguments_exit_2(repo: Path, args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["dash", "--once", *args], ctx=Context(cwd=repo)) == 2
    assert "kit: " in capsys.readouterr().err


def test_good_dash_shape_is_accepted(repo: Path) -> None:
    (repo / ".kit.toml").write_text('[[dash.panels]]\ntitle = "t"\nrun = "x"\nevery = 2.5\n')
    assert load_project(repo).get("dash.panels")[0]["every"] == 2.5


@pytest.mark.parametrize("args", [["--port", "x"], ["--bogus"]])
def test_unparsable_arguments_exit_2(repo: Path, args: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(["dash", "--once", *args], ctx=Context(cwd=repo))
    assert error.value.code == 2


def test_help_lists_the_flags(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(["dash", "--help"])
    assert error.value.code == 0
    assert "--once" in capsys.readouterr().out


def test_dash_runs_without_a_pin_reexec(repo: Path) -> None:
    (repo / ".kit.toml").write_text('kit = "9.9.9"\n')
    assert pin_exec.maybe_reexec(["dash"], repo, {}) is None


def test_server_serves_the_page_on_loopback_only(repo: Path) -> None:
    server = dash.make_server(dash.Dash(lambda: [dash.Panel("p", None, lambda: (0, "served", ""))], 180), 0)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        assert server.server_address[0] == "127.0.0.1"
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/", timeout=10) as reply:
            assert "served" in reply.read().decode()
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def _taken() -> socket.socket:
    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    held.listen()
    return held


def _page() -> dash.Dash:
    return dash.Dash(list, 180)


def test_no_port_takes_the_next_free_one_above_a_taken_one(monkeypatch: pytest.MonkeyPatch) -> None:
    held = _taken()
    base = held.getsockname()[1]
    monkeypatch.setattr(dash, "DEFAULT_PORT", base)
    server = dash.make_server(_page())
    try:
        assert server.server_port > base
    finally:
        server.server_close()
        held.close()


def test_no_port_gives_up_after_the_tries(monkeypatch: pytest.MonkeyPatch) -> None:
    held = _taken()
    monkeypatch.setattr(dash, "DEFAULT_PORT", held.getsockname()[1])
    monkeypatch.setattr(dash, "PORT_TRIES", 1)
    with pytest.raises(KitError, match="no free port") as error:
        dash.make_server(_page())
    assert error.value.code == 1
    held.close()


def test_explicit_port_taken_is_refused_exit_1(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    held = _taken()
    port = held.getsockname()[1]
    assert cli.main(["dash", "--port", str(port)], ctx=Context(cwd=repo)) == 1
    assert f"port {port} is taken" in capsys.readouterr().err
    held.close()


def test_start_prints_the_repo_name_and_url_and_ctrl_c_stops(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def interrupted(self) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(dash.HTTPServer, "serve_forever", interrupted)
    assert cli.main(["dash", "--port", "18765"], ctx=Context(cwd=repo)) == 0
    assert capsys.readouterr().out == "kit dash: proj at http://localhost:18765/\n"


def test_title_and_heading_lead_with_the_repo_name(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _once(repo) == 0
    out = capsys.readouterr().out
    assert "<title>proj - kit dash</title>" in out
    assert "<h1>proj - kit dash</h1>" in out


def _get(server: dash.HTTPServer, path: str, host: str | None) -> tuple[int, str]:
    thread = threading.Thread(target=server.handle_request)
    thread.start()
    try:
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        connection.putrequest("GET", path, skip_host=True)
        if host is not None:
            connection.putheader("Host", host)
        connection.endheaders()
        reply = connection.getresponse()
        return reply.status, reply.read().decode()
    finally:
        thread.join()
        connection.close()
        server.server_close()


def _served() -> dash.HTTPServer:
    return dash.make_server(dash.Dash(lambda: [dash.Panel("p", None, lambda: (0, "served", ""))], 180), 0)


def test_other_paths_are_404() -> None:
    server = _served()
    status, body = _get(server, "/favicon.ico", f"localhost:{server.server_port}")
    assert status == 404
    assert "served" not in body


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "localhost:{port}", "127.0.0.1:{port}"])
def test_loopback_host_names_are_served(host: str) -> None:
    server = _served()
    status, body = _get(server, "/", host.format(port=server.server_port))
    assert status == 200
    assert "served" in body


@pytest.mark.parametrize("host", ["evil.example", "evil.example:{port}", "localhost:1", "127.0.0.1.evil.example", "localhost@evil.example", None])
def test_other_host_headers_are_refused(host: str | None) -> None:
    server = _served()
    status, body = _get(server, "/", None if host is None else host.format(port=server.server_port))
    assert status == 403
    assert "served" not in body


def test_state_log_without_the_heading_says_so(repo: Path) -> None:
    state = repo / "S.md"
    state.write_text("# s\nintro\n")
    code, out, _ = dash.state_log(state)
    assert code == 0
    assert dash.HEADING in out
    assert "S.md" in out


def test_state_log_with_an_empty_heading_says_so(repo: Path) -> None:
    state = repo / "S.md"
    state.write_text(f"# s\n{dash.HEADING}\n\n## Other\nx\n")
    code, out, _ = dash.state_log(state)
    assert code == 0
    assert "empty" in out
    assert "S.md" in out


def test_duplicate_panel_titles_are_refused_naming_file_and_titles(repo: Path) -> None:
    _panels(repo, 'title = "t"\nrun = "x"', 'title = "u"\nrun = "x"', 'title = "t"\nrun = "y"')
    with pytest.raises(KitError, match=r"\.kit\.toml.*'t'") as error:
        load_project(repo)
    assert error.value.code == 2


def _md(repo: Path, capsys: pytest.CaptureFixture[str], text: str, fmt: str = 'format = "md"\n') -> str:
    (repo / "m.md").write_text(text)
    _panels(repo, f'title = "t"\n{fmt}run = "cat m.md"')
    assert _once(repo) == 0
    return capsys.readouterr().out.split("<h2>t</h2>")[1]


def test_md_headings_start_at_h3_and_clamp(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = _md(repo, capsys, "# a\n## b\n###### c\n")
    assert "<h3>a</h3><h4>b</h4><h6>c</h6>" in out


def test_md_pipe_table_pads_short_rows_and_trims_cells(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = _md(repo, capsys, "| a | b |\n|---|:-:|\n| 1 | 2 |\n| 3 |\n")
    assert "<table><tr><th>a</th><th>b</th></tr><tr><td>1</td><td>2</td></tr><tr><td>3</td><td></td></tr></table>" in out


def test_md_bullets_and_paragraphs(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = _md(repo, capsys, "- x\n* y\n\nline one\nline two\n\nnext\n")
    assert "<ul><li>x</li><li>y</li></ul>" in out
    assert "<p>line one<br>line two</p><p>next</p>" in out


def test_md_fence_is_preformatted_and_not_interpreted(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = _md(repo, capsys, "```\n# not a heading <b>\n| a |\n```\n")
    assert "<pre># not a heading &lt;b&gt;\n| a |</pre>" in out
    assert "<h3>" not in out


def test_md_inline_code_and_bold(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = _md(repo, capsys, "use `a **b**` and **bold**\n")
    assert "<p>use <code>a **b**</code> and <strong>bold</strong></p>" in out


def test_md_hostile_input_is_escaped(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = _md(repo, capsys, "# <script>h</script>\n\n| <script>c</script> |\n|---|\n| <img src=x onerror=1> |\n")
    assert "<script>" not in out
    assert "<img" not in out
    assert "<h3>&lt;script&gt;h&lt;/script&gt;</h3>" in out
    assert "<th>&lt;script&gt;c&lt;/script&gt;</th>" in out


def test_without_format_a_markdown_table_stays_preformatted(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = _md(repo, capsys, "| a |\n|---|\n| 1 |\n", fmt="")
    assert "<pre>| a |\n|---|\n| 1 |</pre>" in out
    assert "<table>" not in out


def test_format_text_is_accepted_and_html_is_refused(repo: Path) -> None:
    (repo / ".kit.toml").write_text('[[dash.panels]]\ntitle = "t"\nrun = "x"\nformat = "text"\n')
    assert load_project(repo).get("dash.panels")[0]["format"] == "text"
    (repo / ".kit.toml").write_text('[[dash.panels]]\ntitle = "t"\nrun = "x"\nformat = "html"\n')
    with pytest.raises(KitError, match=r"dash\.panels\[1\] \('t'\): format must be one of text, md") as error:
        load_project(repo)
    assert error.value.code == 2


def _dash_toml(repo: Path, body: str) -> None:
    (repo / ".kit.toml").write_text(f'kit = "0.7.0"\n[dash]\n{body}\n')


def test_config_port_is_used_exactly_and_refused_when_taken(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    held = _taken()
    port = held.getsockname()[1]
    _dash_toml(repo, f"port = {port}")
    assert cli.main(["dash"], ctx=Context(cwd=repo)) == 1
    assert f"port {port} is taken" in capsys.readouterr().err
    held.close()


def test_flag_port_wins_over_config_port(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def interrupted(self) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(dash.HTTPServer, "serve_forever", interrupted)
    _dash_toml(repo, "port = 18766")
    assert cli.main(["dash"], ctx=Context(cwd=repo)) == 0
    assert "localhost:18766/" in capsys.readouterr().out
    assert cli.main(["dash", "--port", "18767"], ctx=Context(cwd=repo)) == 0
    assert "localhost:18767/" in capsys.readouterr().out


@pytest.mark.parametrize("body", ["port = 0", "port = 70000", 'port = "8765"', "port = true", "port = 1.5"])
def test_bad_config_port_is_refused(repo: Path, body: str, capsys: pytest.CaptureFixture[str]) -> None:
    _dash_toml(repo, body)
    assert cli.main(["dash", "--once"], ctx=Context(cwd=repo)) == 2
    assert "dash.port must be a whole number 1-65535" in capsys.readouterr().err


def test_dash_that_is_not_a_table_is_refused(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / ".kit.toml").write_text('kit = "0.7.0"\ndash = 3\n')
    assert cli.main(["dash", "--once"], ctx=Context(cwd=repo)) == 2
    assert "dash must be a table" in capsys.readouterr().err


def _fake_kit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    kit = bin_dir / "kit"
    kit.write_text("#!/bin/sh\n")
    kit.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    return kit


def test_install_dry_run_prints_the_unit_and_runs_nothing(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    kit = _fake_kit(tmp_path, monkeypatch)
    calls: list[list[str]] = []
    monkeypatch.setattr(dash_service, "_systemctl", calls.append)
    assert cli.main(["dash", "--install", "--dry-run"], ctx=Context(cwd=repo)) == 0
    out = capsys.readouterr().out
    assert f"ExecStart={kit.resolve()} dash\n" in out
    assert f"WorkingDirectory={repo}\n" in out
    assert "would run: systemctl --user enable --now kit-dash-proj.service" in out
    assert calls == []
    assert not (tmp_path / "cfg").exists()


def test_install_writes_the_unit_and_enables_it_then_uninstall_removes_both(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_kit(tmp_path, monkeypatch)
    calls: list[list[str]] = []
    unit = tmp_path / "cfg" / "systemd" / "user" / "kit-dash-proj.service"
    say = lambda _text: None  # noqa: E731 -- a silent sink
    assert dash_service.install(repo, dry=False, say=say, run=calls.append) == 0
    assert "ExecStart=" in unit.read_text()
    assert [c[2:] for c in calls] == [["daemon-reload"], ["enable", "--now", unit.name]]
    calls.clear()
    assert dash_service.uninstall(repo, dry=False, say=say, run=calls.append) == 0
    assert not unit.exists()
    assert [c[2:] for c in calls] == [["disable", "--now", unit.name], ["daemon-reload"]]


def test_install_refuses_without_kit_on_path(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(dash_service.shutil, "which", lambda _name: None)
    assert cli.main(["dash", "--install", "--dry-run"], ctx=Context(cwd=repo)) == 1
    assert "kit is not on PATH" in capsys.readouterr().err


def test_unit_names_the_primary_checkout_from_a_linked_worktree(repo: Path, tmp_path: Path) -> None:
    linked = tmp_path / "linked"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "b", str(linked)], cwd=repo, check=True)
    assert dash_service.primary_checkout(linked) == repo


def test_dry_run_alone_and_both_actions_are_refused(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["dash", "--dry-run"], ctx=Context(cwd=repo)) == 2
    assert "--dry-run goes with" in capsys.readouterr().err
    assert cli.main(["dash", "--install", "--uninstall"], ctx=Context(cwd=repo)) == 2
    assert "exclusive" in capsys.readouterr().err


def test_systemctl_failure_is_exit_1(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dash_service.subprocess, "run", lambda argv, **_: subprocess.CompletedProcess(argv, 5, "", "boom"))
    with pytest.raises(KitError, match="boom") as error:
        dash_service._systemctl(["systemctl", "--user", "x"])
    assert error.value.code == 1
