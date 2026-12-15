import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from kit_cli import cli
from kit_cli.config import Context
from kit_cli.errors import USAGE, KitError
from kit_cli.verbs import web
from kit_cli.weblib import fetch, parts

PAGES = {
    "/doc.pdf": (200, b"%PDF-1.7 data"),
    "/page": (200, b"<title>Fine</title>hello"),
    "/denied": (403, b"no"),
    "/check": (200, b"<title>Just a moment...</title>"),
    "/empty": (200, b""),
    "/gone": (404, b""),
    "/broken": (500, b""),
}


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        status, body = PAGES.get(self.path, (404, b""))
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002 -- the base class's name
        pass


@pytest.fixture(autouse=True)
def no_live_retry(monkeypatch):
    """A refusal must never start the real uvx retry in a test: each test that wants one sets its own fake."""

    def refuse(url):
        msg = f"live retry for {url}"
        raise AssertionError(msg)

    monkeypatch.setattr(fetch, "_browser_get", refuse)


@pytest.fixture
def retry_refused(monkeypatch):
    monkeypatch.setattr(fetch, "_browser_get", lambda url: fetch.Reply(403, url, "text/plain", b"no"))


@pytest.fixture
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def run(tmp_path, *args):
    return cli.main(["web", *args], Context(cwd=tmp_path, env={"XDG_CONFIG_HOME": str(tmp_path / "cfg")}))


def test_get_saves_the_file_and_its_source(site, tmp_path):
    assert run(tmp_path, "get", f"{site}/doc.pdf", "sub/a.pdf") == 0
    assert (tmp_path / "sub/a.pdf").read_bytes() == b"%PDF-1.7 data"
    assert json.loads((tmp_path / "sub/a.pdf.source.json").read_text())["url"] == f"{site}/doc.pdf"
    assert run(tmp_path, "get", f"{site}/doc.pdf", "sub/a.pdf") == 1  # already there
    assert run(tmp_path, "get", f"{site}/doc.pdf", "sub/a.pdf", "--force") == 0


@pytest.mark.parametrize(
    ("path", "name", "code"),
    [("/denied", "a.html", 20), ("/check", "a.html", 20), ("/page", "a.pdf", 20), ("/gone", "a.html", 21), ("/broken", "a.html", 22)],
)
@pytest.mark.usefixtures("retry_refused")
def test_get_never_saves_the_wrong_thing(site, tmp_path, path, name, code):
    assert run(tmp_path, "get", site + path, name) == code
    assert not (tmp_path / name).exists()


def test_get_refuses_other_schemes_and_dead_hosts(tmp_path):
    assert run(tmp_path, "get", "file:///x", "a") == USAGE
    assert run(tmp_path, "get", "http://127.0.0.1:1/", "a") == fetch.UNREACHABLE


def fake_browser(monkeypatch, body=b"text", code=0, stderr="", title="Fine"):
    def run_(argv, env=None):
        if code == 0:
            from pathlib import Path

            Path(argv[6]).write_bytes(body)
        return code, f"200\thttp://x/final\t{title}\n", stderr

    monkeypatch.setattr(web, "run_browser", run_)


def test_render_saves_what_the_browser_read(monkeypatch, tmp_path):
    fake_browser(monkeypatch)
    assert run(tmp_path, "render", "http://x/", "a.txt", "--click", "Load more") == 0
    assert (tmp_path / "a.txt").read_bytes() == b"text"


def test_render_refuses_a_block_page_and_names_the_install(monkeypatch, tmp_path, capsys):
    fake_browser(monkeypatch, title="Access Denied")
    assert run(tmp_path, "render", "http://x/", "a.txt") == fetch.BLOCKED
    fake_browser(monkeypatch, code=1, stderr="run: playwright install")
    assert run(tmp_path, "render", "http://x/", "a.txt") == 1
    assert "install chromium" in capsys.readouterr().err
    fake_browser(monkeypatch, code=1, stderr="boom")
    assert run(tmp_path, "render", "http://x/", "a.txt") == fetch.UNREACHABLE
    assert not (tmp_path / "a.txt").exists()


def replies(monkeypatch, answers):
    monkeypatch.setattr(fetch, "send", lambda url, *_: fetch.Reply(*answers(url)))


def answer(url):
    if "mouser" in url:
        body = {"SearchResults": {"Parts": [{"Manufacturer": "Acme", "ProductAttributes": [{"AttributeName": "A", "AttributeValue": "1"}]}]}}
    elif "oauth2" in url:
        body = {"access_token": "t"}
    else:
        body = {"Products": [{"Manufacturer": {"Name": "Acme"}, "Parameters": [{"ParameterText": "B", "ValueText": "2"}]}]}
    return 200, url, "application/json", json.dumps(body).encode()


KEYS = {"mouser_key": "k", "digikey_id": "i", "digikey_secret": "s"}


def test_part_asks_both_sources(monkeypatch, tmp_path, capsys):
    replies(monkeypatch, answer)
    (tmp_path / "cfg/kit").mkdir(parents=True)
    (tmp_path / "cfg/kit/config.toml").write_text('[web]\nmouser_key="k"\ndigikey_id="i"\ndigikey_secret="s"\n')
    assert run(tmp_path, "part", "X1") == 0
    assert [p["source"] for p in json.loads(capsys.readouterr().out)] == ["mouser", "digikey"]


def test_part_without_keys_nothing_found_and_a_refused_key(monkeypatch, tmp_path):
    assert run(tmp_path, "part", "X1") == USAGE
    replies(monkeypatch, lambda url: (200, url, "application/json", b'{"SearchResults": null}'))
    with pytest.raises(KitError) as none:
        parts.search("X1", {"mouser_key": "k"})
    assert none.value.code == fetch.NOT_FOUND
    replies(monkeypatch, lambda url: (401, url, "text/plain", b""))
    with pytest.raises(KitError) as refused:
        parts.search("X1", KEYS)
    assert refused.value.code == fetch.BLOCKED
    assert "apiKey" not in str(refused.value)
    replies(monkeypatch, lambda url: (200, url, "application/json", b'{"Errors": [{"Message": "bad key"}]}'))
    with pytest.raises(KitError):
        parts.search("X1", {"mouser_key": "k"})


def test_get_refuses_an_empty_200(site, tmp_path):
    assert run(tmp_path, "get", f"{site}/empty", "a.html") == fetch.BLOCKED
    assert not (tmp_path / "a.html").exists()


def test_click_rule_stops_a_tab_and_keeps_a_load_more():
    from kit_cli.weblib import clicks

    assert not clicks.should_continue(100, 100, 1, visible=True)  # a tab: nothing grew
    assert not clicks.should_continue(100, 200, 1, visible=False)  # gone
    assert clicks.should_continue(100, 200, 1, visible=True)  # a "Load more": grew
    assert not clicks.should_continue(100, 200, clicks.MAX_CLICKS, visible=True)  # the cap holds


def test_render_passes_headless_by_environment(monkeypatch, tmp_path):
    seen = []
    fake_browser(monkeypatch)
    inner = web.run_browser
    monkeypatch.setattr(web, "run_browser", lambda argv, env=None: (seen.append(env), inner(argv))[1])
    assert run(tmp_path, "render", "http://x/", "a.txt") == 0
    assert run(tmp_path, "render", "http://x/", "b.txt", "--headless") == 0
    assert "KIT_RENDER_HEADLESS" not in seen[0]
    assert seen[1]["KIT_RENDER_HEADLESS"] == "1"


def test_a_refusal_is_retried_once_browser_like(site, tmp_path, monkeypatch):
    calls = []

    def browser(url):
        calls.append(url)
        return fetch.Reply(200, url, "text/html", b"<title>Fine</title>through")

    monkeypatch.setattr(fetch, "_browser_get", browser)
    assert run(tmp_path, "get", f"{site}/denied", "a.html") == 0
    assert json.loads((tmp_path / "a.html.source.json").read_text())["method"] == "get"
    assert calls == [f"{site}/denied"]
    calls.clear()
    monkeypatch.setattr(fetch, "_browser_get", lambda url: (calls.append(url), fetch.Reply(403, url, "text/plain", b"no"))[1])
    assert run(tmp_path, "get", f"{site}/denied", "b.html") == fetch.BLOCKED  # the retry's answer stands, no second retry
    assert len(calls) == 1
    # a POST, a 404 and a call without retry never start it; a 401 from the part search is a bad key
    monkeypatch.setattr(fetch, "_browser_get", lambda _url: pytest.fail("retried"))
    assert fetch.send(f"{site}/denied", b"x", retry=True).status == 501
    assert fetch.send(f"{site}/denied").status == 403
    assert fetch.send(f"{site}/gone", retry=True).status == 404
    # the subprocess itself, with uvx replaced
    monkeypatch.undo()
    ran = []

    def fake_run(argv, **_):
        ran.append(argv)
        from pathlib import Path

        Path(argv[-1]).write_bytes(b"body")
        return subprocess.CompletedProcess(argv, 0, "200\thttp://x/f\ttext/html\n", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert fetch._browser_get("http://x/") == fetch.Reply(200, "http://x/f", "text/html", b"body")
    assert ran[0][:3] == ["uvx", "--with", fetch.CURL_CFFI]
    monkeypatch.setattr(subprocess, "run", lambda argv, **_: subprocess.CompletedProcess(argv, 1, "", "boom\n"))
    with pytest.raises(KitError, match="boom"):
        fetch._browser_get("http://x/")

    def no_uvx(*_a, **_k):
        raise FileNotFoundError("uvx")

    monkeypatch.setattr(subprocess, "run", no_uvx)
    with pytest.raises(KitError, match="could not start"):
        fetch._browser_get("http://x/")


def test_the_retry_times_out_or_is_too_large_without_a_second_try(monkeypatch):
    monkeypatch.undo()
    seen = []

    def slow(argv, **kwargs):
        seen.append(kwargs["timeout"])
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", slow)
    with pytest.raises(KitError, match="took more than"):
        fetch._browser_get("http://x/")
    assert seen == [fetch.RETRY_TIMEOUT]
    monkeypatch.setattr(fetch, "MAX_RETRY_BYTES", 3)

    def big(argv, **_):
        from pathlib import Path

        Path(argv[-1]).write_bytes(b"four")
        return subprocess.CompletedProcess(argv, 0, "200\thttp://x/f\ttext/html\n", "")

    monkeypatch.setattr(subprocess, "run", big)
    with pytest.raises(KitError, match="larger than"):
        fetch._browser_get("http://x/")
