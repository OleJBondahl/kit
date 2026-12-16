"""Stopping a landing with its own exit code and a one-line reason."""

from __future__ import annotations

import sys
import time
from typing import NamedTuple, NoReturn

from kit_cli.errors import REFUSED, KitError


class Opts(NamedTuple):
    """One landing's settings, after flags and `.kit.toml` defaults are merged."""

    base: str
    state: str
    gates: list[str]
    pre_gates: list[str]
    regen: str | None
    goldens: list[str]
    resolves: tuple[tuple[str, str], ...]
    no_gate: bool


class LandStopError(KitError):
    """A landing stop with a land-specific code; `kit land run` prints `STOP code: reason` on stdout."""


def say(text: str) -> None:
    """Print one landing line, led by the wall-clock time so each step shows its duration."""
    sys.stdout.write(f"{time.strftime('%H:%M:%S')} {text}\n")


def stop(code: int, reason: str) -> NoReturn:
    """Code 1 is a plain refusal (KitError); any other code is a LandStopError."""
    if code == REFUSED:
        raise KitError(reason)
    raise LandStopError(reason, code)
