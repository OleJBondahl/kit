import os

import pytest

from kit_cli import cli
from kit_cli.config import Context
from kit_cli.errors import KitError
from kit_cli.verbs import web
from kit_cli.weblib import clicks, lock


class Loc:
    def __init__(self, page, text):
        self.page, self.text = page, text

    @property
    def first(self):
        self.page.pick = "first"
        return self

    @property
    def last(self):
        self.page.pick = "last"
        return self

    def is_visible(self):
        return self.page.visible.get(self.text, 0) > 0

    def click(self):
        self.page.log.append(("click", self.text))
        self.page.visible[self.text] -= 1


class Keys:
    def __init__(self, page):
        self.page = page

    def press(self, key):
        self.page.log.append(("press", key))


class FakePage:
    def __init__(self, **visible):
        self.visible, self.log, self.keyboard = visible, [], Keys(self)
        self.asked: tuple[str, bool] | None = None
        self.pick = ""

    def get_by_text(self, text, *, exact):
        self.asked = (text, exact)
        return Loc(self, text)

    def inner_text(self, selector):
        return "x" * (100 + len(self.log) * 10)

    def wait_for_timeout(self, ms):
        pass


def test_click_once_clicks_one_time_and_skips_a_missing_label():
    page = FakePage(Tab=5)
    clicks.run_step(page, "click-once=Tab")
    clicks.run_step(page, "click-once=Absent")
    assert page.log == [("click", "Tab")]


def test_exact_and_last_options_pick_the_whole_text_and_the_last_match():
    page = FakePage(Tab=2)
    clicks.run_step(page, "click-once=Tab")
    assert (page.asked, page.pick) == (("Tab", False), "first")  # default unchanged
    page = FakePage(Tab=2)
    clicks.run_step(page, "click-once=Tab::exact::last")
    assert (page.asked, page.pick, page.log) == (("Tab", True), "last", [("click", "Tab")])
    page = FakePage(Tab=2)
    clicks.run_step(page, "click-once=Tab::last")
    assert (page.asked, page.pick) == (("Tab", False), "last")


def test_load_more_runs_until_gone_and_is_bounded():
    page = FakePage(More=3)
    clicks.run_step(page, "load-more=More")
    assert page.log == [("click", "More")] * 3
    page = FakePage(More=50)
    clicks.run_step(page, "load-more=More", max_clicks=4)
    assert len(page.log) == 4
    ticks = iter(range(100))
    page = FakePage(More=50)
    clicks.load_more(page, "More", max_clicks=99, seconds=2.5, clock=lambda: next(ticks))
    assert len(page.log) == 2  # the time bound stops it


def test_press_and_the_growing_click_and_an_unknown_step():
    page = FakePage(More=2)
    clicks.run_step(page, "press=Escape")
    clicks.run_step(page, "click=More")
    assert page.log[0] == ("press", "Escape")
    assert ("click", "More") in page.log
    with pytest.raises(ValueError, match="dance"):
        clicks.run_step(page, "dance=x")


class Reply:
    def __init__(self, url, kind="application/json", body=b"{}", *, fail=False):
        self.url, self.headers, self._body, self.fail = url, {"content-type": kind}, body, fail

    def body(self):
        if self.fail:
            raise RuntimeError
        return self._body


def test_capture_saves_matching_json_in_order(tmp_path):
    cap = clicks.Capture("matching-products", tmp_path / "j")
    cap.on_response(Reply("https://h.example/v3/zproducts/123/matching-products?page=1", body=b'{"a":1}'))
    cap.on_response(Reply("https://h.example/other"))  # no substring
    cap.on_response(Reply("https://h.example/matching-products/x.png", kind="image/png"))  # not JSON
    cap.on_response(Reply("https://h.example/matching-products/gone", fail=True))  # no body
    cap.on_response(Reply("https://h.example/v3/zproducts/123/matching-products/reference?refType=A/B", body=b"[2]"))
    names = sorted(p.name for p in (tmp_path / "j").iterdir())
    assert names == ["001-zproducts-123-matching-products.json", "002-123-matching-products-reference.json"]
    assert (tmp_path / "j" / names[0]).read_bytes() == b'{"a":1}'
    assert clicks.capture_name(3, "https://h.example/") == "003-h-example.json"


def fake(monkeypatch, seen):
    def run_(argv, env=None):
        seen.append((argv, env))
        from pathlib import Path

        Path(argv[6]).write_bytes(b"text")
        return 0, "200\thttp://x/final\tFine\n", ""

    monkeypatch.setattr(web, "run_browser", run_)
    monkeypatch.setattr(web.time, "sleep", lambda s: seen.append(("sleep", s)))


def run(tmp_path, *args):
    return cli.main(["web", *args], Context(cwd=tmp_path, env={"XDG_CONFIG_HOME": str(tmp_path / "cfg")}))


def test_steps_keep_the_written_order_and_capture_goes_by_environment(monkeypatch, tmp_path):
    seen = []
    fake(monkeypatch, seen)
    args = [
        "render",
        "http://x/p",
        "a.txt",
        "--click-once",
        "Matching",
        "--press",
        "Escape",
        "--load-more",
        "More",
        "--click",
        "Accept",
        "--capture-json",
        "api/",
    ]
    assert run(tmp_path, *args) == 0
    argv, env = seen[0]
    assert argv[9:] == ["click-once=Matching", "press=Escape", "load-more=More", "click=Accept"]
    assert env["KIT_RENDER_CAPTURE"] == "api/"
    assert env["KIT_RENDER_CAPTURE_DIR"] == str(tmp_path / "a-json")


def test_a_rerun_clears_the_capture_files_of_the_earlier_run(monkeypatch, tmp_path):
    seen = []
    fake(monkeypatch, seen)
    old = tmp_path / "a-json"
    old.mkdir()
    (old / "007-old.json").write_text("{}")
    (old / "notes.txt").write_text("mine")
    assert run(tmp_path, "render", "http://x/p", "a.txt", "--capture-json", "api/") == 0
    assert sorted(p.name for p in old.iterdir()) == ["notes.txt"]


def test_urls_run_one_at_a_time_with_a_delay(monkeypatch, tmp_path):
    seen = []
    fake(monkeypatch, seen)
    (tmp_path / "list.txt").write_text("# c\nhttp://x/a\n\nhttp://x/b\nhttp://x/c\n")
    assert run(tmp_path, "render", "--urls", "list.txt", "out", "--delay", "3") == 0
    assert [s for s in seen if s[0] == "sleep"] == [("sleep", 3.0)] * 2
    assert sorted(p.name for p in (tmp_path / "out").glob("*.txt")) == ["001-a.txt", "002-b.txt", "003-c.txt"]
    assert run(tmp_path, "render", "--urls", "list.txt", "out") == 1  # already there


def test_render_argument_shapes_are_refused(tmp_path):
    (tmp_path / "empty.txt").write_text("# none\n")
    assert run(tmp_path, "render", "http://x/") == 2
    assert run(tmp_path, "render", "--urls", "empty.txt", "o") == 2
    assert run(tmp_path, "render", "--urls", "empty.txt", "o", "p") == 2


def test_a_second_run_is_refused_while_the_first_holds_the_profile(monkeypatch, tmp_path, capsys):
    seen = []
    fake(monkeypatch, seen)
    holder = tmp_path / "cfg" / "kit" / "browser-profile.lock"
    holder.parent.mkdir(parents=True)
    holder.write_text(f"{os.getppid()}\n")  # a live process that is not this one
    assert run(tmp_path, "render", "http://x/", "a.txt") == 1
    assert "another kit web render" in capsys.readouterr().err
    assert not seen
    holder.write_text("999999999\n")  # a dead pid: taken over
    assert run(tmp_path, "render", "http://x/", "a.txt") == 0
    assert not holder.exists()
    holder.write_text("junk\n")
    assert run(tmp_path, "render", "http://x/", "b.txt") == 0


def test_two_acquires_cannot_both_hold_the_lock(tmp_path):
    path = tmp_path / "p.lock"
    with lock.profile_lock(path):
        with pytest.raises(KitError, match="another kit web render"), lock.profile_lock(path):
            pytest.fail("a second acquire passed while the first held the lock")
        assert path.read_text() == f"{os.getpid()}\n"  # the failed one did not touch it
    assert not path.exists()


def test_a_stale_takeover_loses_to_a_run_that_took_it_first(monkeypatch, tmp_path):
    path = tmp_path / "p.lock"
    path.write_text("999999999\n")  # dead

    def alive(pid):
        if pid == 999999999:  # the other run takes the stale lock just after we judged it dead
            path.write_text(f"{os.getppid()}\n")
            return False
        return True

    monkeypatch.setattr(lock, "_alive", alive)
    with pytest.raises(KitError, match=str(os.getppid())), lock.profile_lock(path):
        pytest.fail("both runs hold the lock")
    assert path.read_text() == f"{os.getppid()}\n"  # the winner's lock stays


def test_lock_alive_check(monkeypatch):
    def deny(pid, sig):
        raise PermissionError

    monkeypatch.setattr(os, "kill", deny)
    assert lock._alive(1)
