"""Run by `kit web get` under `uvx --with curl_cffi==...`, never imported by kit: URL OUT.

One GET with a browser-like TLS client (curl_cffi, "impersonate"; https://curl-cffi.readthedocs.io/en/latest/impersonate/targets.html).
Writes the body to OUT and prints `STATUS<TAB>FINAL-URL<TAB>CONTENT-TYPE`.
"""

import sys
from pathlib import Path

from curl_cffi import requests  # ty: ignore[import-not-found] -- uvx provides it

TIMEOUT = 60


def main(url: str, out: str) -> int:
    try:
        answer = requests.get(url, impersonate="firefox", timeout=TIMEOUT)
    except requests.exceptions.RequestException as error:
        sys.stderr.write(f"{error}\n")
        return 1
    Path(out).write_bytes(answer.content)
    kind = answer.headers.get("content-type", "").split(";")[0].strip() or "application/octet-stream"
    sys.stdout.write(f"{answer.status_code}\t{answer.url}\t{kind}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
