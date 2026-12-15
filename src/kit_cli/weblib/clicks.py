"""The steps of `kit web render` and their rules. Stdlib only, so tests can import it; browser.py runs under uvx."""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

MAX_CLICKS = 100
LOAD_MORE_SECONDS = 120.0
SETTLE_MS = 2000


def should_continue(before_len: int, after_len: int, done: int, *, visible: bool) -> bool:
    """Click again only while the text is still there, the last click grew the page (a "Load more"), and the cap is not reached.

    A tab label does not grow the page when clicked a second time, so it is clicked once.
    """
    return visible and after_len > before_len and done < MAX_CLICKS


def _first(page: Any, text: str) -> Any:  # noqa: ANN401 -- a playwright page, or a test's fake
    """The element for `LABEL`, `LABEL::exact` (the whole text), `LABEL::last` (the last match) or both, in either order."""
    label, *options = text.split("::")
    found = page.get_by_text(label, exact="exact" in options)
    return found.last if "last" in options else found.first


def click_while_growing(page: Any, text: str) -> None:  # noqa: ANN401
    done = 0
    while True:
        button = _first(page, text)
        before = len(page.inner_text("body"))
        if not button.is_visible():
            return
        button.click()
        page.wait_for_timeout(SETTLE_MS)
        done += 1
        if not should_continue(before, len(page.inner_text("body")), done, visible=button.is_visible()):
            return


def click_once(page: Any, text: str) -> None:  # noqa: ANN401
    button = _first(page, text)
    if button.is_visible():
        button.click()
        page.wait_for_timeout(SETTLE_MS)


def load_more(page: Any, text: str, *, max_clicks: int, seconds: float, clock: Callable[[], float] = time.monotonic) -> None:  # noqa: ANN401
    """Click `text` until it is gone, at most `max_clicks` times and `seconds` long."""
    start = clock()
    done = 0
    while done < max_clicks and clock() - start < seconds:
        button = _first(page, text)
        if not button.is_visible():
            return
        button.click()
        page.wait_for_timeout(SETTLE_MS)
        done += 1


def run_step(page: Any, step: str, *, max_clicks: int = MAX_CLICKS, seconds: float = LOAD_MORE_SECONDS) -> None:  # noqa: ANN401
    """Run one `kind=value` step: click, click-once, load-more or press (a key, e.g. Escape, to close an overlay)."""
    kind, _, value = step.partition("=")
    if kind == "click":
        click_while_growing(page, value)
    elif kind == "click-once":
        click_once(page, value)
    elif kind == "load-more":
        load_more(page, value, max_clicks=max_clicks, seconds=seconds)
    elif kind == "press":
        page.keyboard.press(value)
        page.wait_for_timeout(SETTLE_MS / 2)
    else:
        raise ValueError(f"unknown step {step!r}")


def capture_name(order: int, url: str) -> str:
    """`007-a-b-c.json`: the order, then the last three path parts of the URL with unsafe characters made `-`."""
    path = url.split("://", 1)[-1].split("?", 1)[0].split("#", 1)[0]
    tail = "/".join(path.split("/")[1:][-3:]) or path
    safe = re.sub(r"[^A-Za-z0-9]+", "-", tail).strip("-").lower()[:80] or "response"
    return f"{order:03d}-{safe}.json"


def clear_capture(folder: Path) -> None:
    """Remove the `NNN-*.json` files an earlier run wrote there, so a shorter rerun leaves no stale ones."""
    for old in folder.glob("[0-9][0-9][0-9]-*.json"):
        old.unlink()


class Capture:
    """Saves each JSON response whose URL contains `needle`, one file per response, in order."""

    def __init__(self, needle: str, folder: Path) -> None:
        self.needle = needle
        self.folder = folder
        self.count = 0

    def on_response(self, response: Any) -> None:  # noqa: ANN401
        if self.needle not in response.url or "json" not in (response.headers.get("content-type") or ""):
            return
        try:
            body = response.body()
        except Exception:  # noqa: BLE001 -- a redirected or cancelled response has no body to read
            return
        self.count += 1
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / capture_name(self.count, response.url)).write_bytes(body)
