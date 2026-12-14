"""One plain download, a judgement of what came back, and the note kept beside a saved file."""

from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.request
from datetime import UTC, datetime
from typing import TYPE_CHECKING, NamedTuple

from kit_cli import __version__
from kit_cli.errors import USAGE, KitError

if TYPE_CHECKING:
    from pathlib import Path

BLOCKED = 20
NOT_FOUND = 21
UNREACHABLE = 22
TIMEOUT = 60
REDIRECT = 300  # urllib follows redirects, so anything from here up is a failure
AGENT = f"kit-web/{__version__}"  # says what it is: a site that refuses it is not talked around
_BLOCK_TITLE = re.compile(r"<title>[^<]*(access denied|just a moment|attention required|403 error|access to this page)", re.IGNORECASE)
NEXT = {
    BLOCKED: "the site refuses this client. Try the maker's or a distributor's copy, `kit web part`, `kit web render`, or ask for a manual download.",
    NOT_FOUND: "check the address, or search again for the current one.",
    UNREACHABLE: "try again later, or find another copy.",
}


class Reply(NamedTuple):
    status: int
    final_url: str
    content_type: str
    body: bytes


def failure(code: int, what: str) -> KitError:
    return KitError(f"{what}: {NEXT[code]}", code)


def check_url(url: str) -> None:
    if not url.startswith(("http://", "https://")):
        raise KitError(f"{url!r} is not an http(s) address", USAGE)


def send(url: str, data: bytes | None = None, headers: dict[str, str] | None = None) -> Reply:
    check_url(url)
    request = urllib.request.Request(url, data=data, headers={"User-Agent": AGENT, "Accept": "*/*", **(headers or {})})  # noqa: S310 -- checked above
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:  # noqa: S310 -- checked above
            return Reply(answer.status, answer.url, answer.headers.get_content_type(), answer.read())
    except urllib.error.HTTPError as error:
        return Reply(error.code, url, error.headers.get_content_type(), error.read())
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        raise failure(UNREACHABLE, f"{url}: {error}") from error


def judge(url: str, reply: Reply, dest: Path) -> None:
    """Refuse a reply that is not the thing asked for, so a block page is never saved as a datasheet."""
    if reply.status in (404, 410):
        raise failure(NOT_FOUND, f"{url}: HTTP {reply.status}")
    if reply.status in (401, 403, 429) or _BLOCK_TITLE.search(reply.body[:4000].decode("utf-8", "replace")):
        raise failure(BLOCKED, f"{url}: HTTP {reply.status}")
    if reply.status >= REDIRECT:
        raise failure(UNREACHABLE, f"{url}: HTTP {reply.status}")
    if not reply.body:
        raise failure(BLOCKED, f"{url}: HTTP {reply.status} with an empty body")
    if dest.suffix.lower() == ".pdf" and not reply.body.startswith(b"%PDF"):
        raise failure(BLOCKED, f"{url}: asked for a PDF, got {reply.content_type}")


def note_path(dest: Path) -> Path:
    return dest.with_name(dest.name + ".source.json")


def check_free(dest: Path, *, force: bool) -> None:
    if dest.exists() and not force:
        note = note_path(dest)
        had = f" ({note.name} says where it came from)" if note.is_file() else ""
        raise KitError(f"{dest} already exists{had}: use it, or pass --force to fetch it again")


def save(dest: Path, body: bytes, url: str, final_url: str, method: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(body)
    note = {
        "url": url,
        "final_url": final_url,
        "fetched": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "method": method,
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
    }
    note_path(dest).write_text(json.dumps(note, indent=2) + "\n", encoding="utf-8")
