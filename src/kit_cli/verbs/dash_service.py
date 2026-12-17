"""`kit dash --install|--uninstall [--dry-run]`: a systemd user unit that keeps the dashboard of the repo running.

The unit runs the absolute `kit` path found at install time (a user unit has no login PATH) from the primary checkout, and `kit dash` reads
the port from `[dash] port`. `--dry-run` prints the unit and the commands and runs nothing.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from kit_cli import gitrun
from kit_cli.errors import KitError

if TYPE_CHECKING:
    from collections.abc import Callable

SYSTEMCTL = ("systemctl", "--user")


def unit_name(root: Path) -> str:
    """`kit-dash-REPO.service`, REPO being the checkout's folder name with anything but letters, digits, `_`, `.`, `-` replaced by `-`."""
    return f"kit-dash-{re.sub(r'[^A-Za-z0-9_.-]', '-', root.name)}.service"


def unit_dir(env: dict[str, str] | None = None) -> Path:
    """The systemd user unit directory."""
    where = os.environ if env is None else env
    base = Path(where["XDG_CONFIG_HOME"]) if where.get("XDG_CONFIG_HOME") else Path.home() / ".config"
    return base / "systemd" / "user"


def primary_checkout(root: Path) -> Path:
    """The primary checkout of the repo ROOT belongs to: the first entry of `git worktree list`."""
    first = gitrun.git("worktree", "list", "--porcelain", cwd=root).split("\n", 1)[0]
    return Path(first.removeprefix("worktree "))


def unit_text(root: Path, kit: str, path_env: str) -> str:
    """The unit file text: `kit dash` from ROOT with PATH `path_env`, restarted when it fails."""
    return (
        f"[Unit]\nDescription=kit dash for {root.name}\n\n"
        f"[Service]\nWorkingDirectory={root}\nEnvironment=PATH={path_env}\nExecStart={kit} dash\nRestart=on-failure\n\n"
        "[Install]\nWantedBy=default.target\n"
    )


def _steps(name: str, *, install: bool) -> list[list[str]]:
    if install:
        return [[*SYSTEMCTL, "daemon-reload"], [*SYSTEMCTL, "enable", "--now", name]]
    return [[*SYSTEMCTL, "disable", "--now", name], [*SYSTEMCTL, "daemon-reload"]]


def _systemctl(argv: list[str]) -> None:
    result = subprocess.run(argv, check=False, text=True, capture_output=True)
    if result.returncode != 0:
        raise KitError(f"{' '.join(argv)} failed: {result.stderr.strip()}", 1)


def install(root: Path, *, dry: bool, say: Callable[[str], None], run: Callable[[list[str]], None] = _systemctl) -> int:
    """Write the unit for the repo of ROOT and enable it, or with DRY only print what that would do."""
    kit = shutil.which("kit")
    if kit is None:
        raise KitError("kit is not on PATH; fix: install kit (uv tool install kit-cli) so the unit has an absolute path", 1)
    primary = primary_checkout(root)
    name = unit_name(primary)
    path = unit_dir() / name
    text = unit_text(primary, str(Path(kit).resolve()), os.environ.get("PATH", ""))
    say(f"{path}:\n{text}")
    if not dry:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    for argv in _steps(name, install=True):
        say(("would run: " if dry else "running: ") + " ".join(argv))
        if not dry:
            run(argv)
    say(f"off: kit dash --uninstall (in {primary})")
    return 0


def uninstall(root: Path, *, dry: bool, say: Callable[[str], None], run: Callable[[list[str]], None] = _systemctl) -> int:
    """Disable the unit of the repo of ROOT and delete its file, or with DRY only print what that would do."""
    primary = primary_checkout(root)
    name = unit_name(primary)
    path = unit_dir() / name
    disable, reload = _steps(name, install=False)
    say(("would run: " if dry else "running: ") + " ".join(disable))
    say(f"{'would delete' if dry else 'deleting'} {path}")
    say(("would run: " if dry else "running: ") + " ".join(reload))
    if not dry:
        run(disable)
        path.unlink(missing_ok=True)
        run(reload)
    return 0
