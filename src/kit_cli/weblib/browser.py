"""Run by `kit web render` under `uvx --from playwright==...`, never imported by kit: URL OUT PROFILE SECONDS CLICK...

A visible window with its own profile. It does not hide that it is automated; a person may answer a check in the window.
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright  # ty: ignore[import-not-found] -- uvx provides it

MAX_CLICKS = 100


def main(url: str, out: str, profile: str, seconds: str, *clicks: str) -> int:
    with sync_playwright() as play:
        context = play.chromium.launch_persistent_context(profile, headless=False, no_viewport=True)
        page = context.new_page()
        answer = page.goto(url, wait_until="domcontentloaded", timeout=90_000)
        page.wait_for_timeout(float(seconds) * 1000)
        for text in clicks:
            for _ in range(MAX_CLICKS):
                button = page.get_by_text(text, exact=True).first
                if not button.is_visible():
                    break
                button.click()
                page.wait_for_timeout(2000)
        dest = Path(out)
        if dest.suffix.lower() == ".pdf":
            answer = context.request.get(page.url)  # the file itself, with this window's cookies
            body = answer.body()
        elif dest.suffix.lower() in (".html", ".htm"):
            body = page.content().encode()
        else:
            body = page.inner_text("body").encode()
        dest.write_bytes(body)
        status = answer.status if answer else 0
        sys.stdout.write(f"{status}\t{page.url}\t{page.title()}\n")
        context.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
