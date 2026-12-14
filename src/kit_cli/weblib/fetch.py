"""One plain download, a judgement of what came back, and the note kept beside a saved file."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from kit_cli import __version__
from kit_cli.errors import USAGE, KitError

BLOCKED = 20
NOT_FOUND = 21
UNREACHABLE = 22
TIMEOUT = 60
REDIRECT = 300  # urllib follows redirects, so anything from here up is a failure
RETRY_TIMEOUT = 180  # seconds; the first uvx start may install curl_cffi
MAX_RETRY_BYTES = 200_000_000  # the most the retry's body may be, read back into memory
CURL_CFFI = "curl_cffi==0.17.1"
SCRIPT = Path(__file__).parent / "impersonate.py"
AGENT = f"kit-web/{__version__}"  # the first try names itself; only the one retry is browser-like
_BLOCK_TITLE = re.compile(r"<title>[^<]*(access denied|just a moment|attention required|403 error|access to this page)", re.IGNORECASE)
NEXT = {
    BLOCKED: "the site refuses this client (a 401 or 403 was retried once, browser-like). Try the maker's or a distributor's copy,"
    " `kit web part`, `kit web render`, or ask for a manual download.",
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


def _get_once(url: str, data: bytes | None, headers: dict[str, str] | None) -> Reply:
    request = urllib.request.Request(url, data=data, headers={"User-Agent": AGENT, "Accept": "*/*", **(headers or {})})  # noqa: S310 -- checked by send
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:  # noqa: S310 -- checked by send
            return Reply(answer.status, answer.url, answer.headers.get_content_type(), answer.read())
    except urllib.error.HTTPError as error:
        return Reply(error.code, url, error.headers.get_content_type(), error.read())
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        raise failure(UNREACHABLE, f"{url}: {error}") from error


def _browser_get(url: str) -> Reply:
    """One GET by a browser-like client, in a pinned `uvx` subprocess so kit itself gains no dependency."""
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "body"
        argv = ["uvx", "--with", CURL_CFFI, "python", str(SCRIPT), url, str(out)]
        try:
            done = subprocess.run(argv, text=True, capture_output=True, check=False, timeout=RETRY_TIMEOUT)
        except subprocess.TimeoutExpired as error:
            raise failure(UNREACHABLE, f"{url}: the browser-like retry took more than {RETRY_TIMEOUT} s") from error
        except OSError as error:
            raise failure(UNREACHABLE, f"{url}: the browser-like retry could not start ({error})") from error
        if done.returncode != 0:
            last = done.stderr.strip().splitlines()[-1:] or ["the retry failed"]
            raise failure(UNREACHABLE, f"{url}: {last[0]}")
        status, final_url, content_type = done.stdout.strip().splitlines()[-1].split("\t")
        if out.stat().st_size > MAX_RETRY_BYTES:
            raise failure(BLOCKED, f"{url}: the retry's answer is larger than {MAX_RETRY_BYTES} bytes")
        return Reply(int(status), final_url, content_type, out.read_bytes())


def send(url: str, data: bytes | None = None, headers: dict[str, str] | None = None, *, retry: bool = False) -> Reply:
    """One request; with `retry`, a GET refused with 401 or 403 is made once more by `_browser_get`, and that answer stands."""
    check_url(url)
    reply = _get_once(url, data, headers)
    if retry and data is None and reply.status in (401, 403):
        return _browser_get(url)
    return reply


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
