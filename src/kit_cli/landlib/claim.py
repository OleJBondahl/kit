"""The landing claim: a file and an env variable that say a gate is running for this `kit land` process."""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

ENV = "KIT_LAND_CLAIM"


def write(primary: Path, state: str) -> Path:
    """Write <primary>/STATE/land-claims/<pid>.json with the pid and the start time; return its path."""
    pid = os.getpid()
    path = primary / state / "land-claims" / f"{pid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    started = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    path.write_text(json.dumps({"pid": pid, "started_at": started}) + "\n", encoding="utf-8")
    return path


def remove(path: Path) -> None:
    """Delete the claim file at PATH; a file already gone is fine."""
    path.unlink(missing_ok=True)


@contextmanager
def claimed(primary: Path, state: str) -> Generator[dict[str, str]]:
    """Hold a claim while the body runs; yield the environment a gate command gets."""
    path = write(primary, state)
    try:
        yield {**os.environ, ENV: str(os.getpid())}
    finally:
        remove(path)
