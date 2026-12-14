"""The version pin: a repo whose `.kit.toml` pins another kit version runs that version through `uvx`."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from typing import TYPE_CHECKING

from kit_cli import __version__
from kit_cli.config import PROJECT_FILE, toplevel
from kit_cli.errors import REFUSED

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

GUARD = "KIT_PINNED"
PIN_SOURCE = "git+https://github.com/OleJBondahl/kit@v{version}"  # the one place to switch to PyPI: `kit-cli=={version}`
RUN_ANYWHERE = (
    ("pin", "set"),
    ("git", "show"),
    ("git", "contains"),
    ("wait",),
    ("proc", "stop"),
    ("hook", "deny"),
    ("web",),
    ("dash",),
    ("usage", "jobs"),
)


def default_runner(argv: list[str], env: Mapping[str, str], *, capture: bool) -> tuple[int, str]:
    """(exit code, stdout) of ARGV; without CAPTURE it shares this process's output and returns ""."""
    done = subprocess.run(argv, env=dict(env), text=True, capture_output=capture, check=False)
    return done.returncode, done.stdout if capture else ""


runner: Callable[..., tuple[int, str]] = default_runner


def pin_of(cwd: Path) -> str | None:
    """The `kit` pin of the repo holding CWD, or None when there is no readable pin."""
    top = toplevel(cwd)
    path = None if top is None else top / PROJECT_FILE
    if path is None or not path.is_file():
        return None
    try:
        pin = tomllib.loads(path.read_text(encoding="utf-8")).get("kit")
    except tomllib.TOMLDecodeError:
        return None
    return pin if isinstance(pin, str) else None


def maybe_reexec(args: Sequence[str], cwd: Path, env: Mapping[str, str]) -> int | None:
    """The exit code of the pinned kit when CWD's repo pins another version, else None (run here)."""
    if env.get(GUARD) or any(tuple(args[: len(verb)]) == verb for verb in RUN_ANYWHERE):
        return None
    pin = pin_of(cwd)
    if pin is None or pin == __version__:
        return None
    pinned = {**env, GUARD: "1"}
    base = ["uvx", "--from", PIN_SOURCE.format(version=pin), "kit"]
    code, out = runner([*base, "--version"], pinned, capture=True)
    if code != 0:
        sys.stderr.write(
            f"kit: cannot run the pinned kit {pin} ({PIN_SOURCE.format(version=pin)}: no such tag or no network); "
            "fix the pin with `kit pin set X.Y.Z`\n"
        )
        return REFUSED
    if list(args) == ["--version"]:
        sys.stdout.write(out)
        return 0
    return runner([*base, *args], pinned, capture=False)[0]
