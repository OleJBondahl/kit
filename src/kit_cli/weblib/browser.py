"""Run by `kit web render` under `uvx --from playwright==...`, never imported by kit: URL OUT PROFILE SECONDS CLICK...

A visible window by default (`KIT_RENDER_HEADLESS=1`, set by `--headless`, opens none) with its own profile.
A person may answer a check in a visible window.
"""

import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright  # ty: ignore[import-not-found] -- uvx provides it

sys.path.insert(0, str(Path(__file__).parent))
from clicks import should_continue  # ty: ignore[import-not-found] -- the script's own folder, put on the path above


def main(url: str, out: str, profile: str, seconds: str, *clicks: str) -> int:
    with sync_playwright() as play:
        context = play.chromium.launch_persistent_context(profile, headless=os.environ.get("KIT_RENDER_HEADLESS") == "1", no_viewport=True)
        page = context.new_page()
        answer = page.goto(url, wait_until="domcontentloaded", timeout=90_000)
        page.wait_for_timeout(float(seconds) * 1000)
        for text in clicks:
            done = 0
            while True:
                button = page.get_by_text(text, exact=False).first
                before = len(page.inner_text("body"))
                if not button.is_visible():
                    break
                button.click()
                page.wait_for_timeout(2000)
                done += 1
                if not should_continue(before, len(page.inner_text("body")), done, visible=button.is_visible()):
                    break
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
