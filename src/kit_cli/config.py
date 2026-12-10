"""The two config files: `.kit.toml` at the git toplevel (project) and `~/.config/kit/config.toml` (machine)."""

from __future__ import annotations

import os
import subprocess
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from kit_cli.errors import USAGE, KitError

if TYPE_CHECKING:
    from collections.abc import Mapping

PROJECT_FILE = ".kit.toml"
DEFAULT_STATE_DIR = ".kit-state"
KNOWN_KEYS = ("kit", "state_dir", "gate", "land", "wt", "ci", "decision", "sync", "hook", "map")
TABLE_KEYS = {
    "land": ("pre_gate", "regen", "golden"),
    "wt": ("live", "branch", "proof", "push"),
    "ci": ("gates",),
    "decision": ("dir", "also"),
    "sync": ("keep",),
    "hook": ("verbs",),
    "map": ("roots",),
}


def machine_path(env: Mapping[str, str] | None = None) -> Path:
    where = os.environ if env is None else env
    base = Path(where["XDG_CONFIG_HOME"]) if where.get("XDG_CONFIG_HOME") else Path.home() / ".config"
    return base / "kit" / "config.toml"


def toplevel(cwd: Path) -> Path | None:
    done = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, text=True, capture_output=True, check=False)
    return Path(done.stdout.strip()) if done.returncode == 0 else None


class Project(NamedTuple):
    root: Path
    data: dict[str, Any]

    def get(self, dotted: str, default: Any = None) -> Any:  # noqa: ANN401 -- a toml value of any type
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def state_dir(self) -> Path:
        return self.root / str(self.get("state_dir", DEFAULT_STATE_DIR))

    def commands(self, key: str, default: list[str] | None = None) -> list[str]:
        """A command key (`gate`) as a list: a string is one command, a list runs in order (Z8)."""
        value = self.get(key, default or [])
        return [value] if isinstance(value, str) else [str(item) for item in value]


def load_project(root: Path) -> Project:
    path = root / PROJECT_FILE
    if not path.is_file():
        raise KitError(f"no {PROJECT_FILE} at {root}: add one (`kit = 'X.Y.Z'` is the smallest)", USAGE)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        raise KitError(f"{path}: {error}", USAGE) from error
    unknown = sorted(set(data).difference(KNOWN_KEYS))
    if unknown:
        raise KitError(f"{path}: unknown key {unknown[0]!r}; the keys are {', '.join(sorted(KNOWN_KEYS))}", USAGE)
    for table, keys in TABLE_KEYS.items():
        inner = data.get(table)
        bad = sorted(set(inner).difference(keys)) if isinstance(inner, dict) else []
        if bad:
            raise KitError(f"{path}: unknown key {bad[0]!r} in [{table}]; the keys are {', '.join(keys)}", USAGE)
    return Project(root, data)


class Context:
    """What a verb may ask for: the working directory, the project file and the machine file, each read once and only on demand."""

    def __init__(self, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
        self.cwd = Path.cwd() if cwd is None else cwd
        self.env = dict(os.environ) if env is None else env
        self._project: Project | None = None

    def toplevel(self) -> Path:
        top = toplevel(self.cwd)
        if top is None:
            raise KitError(f"{self.cwd} is not inside a git repository", USAGE)
        return top

    def project(self) -> Project:
        if self._project is None:
            self._project = load_project(self.toplevel())
        return self._project

    def machine(self) -> dict[str, Any]:
        path = machine_path(self.env)
        return tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def machine_key(self, dotted: str) -> Any:  # noqa: ANN401 -- a toml value of any type
        node: Any = self.machine()
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                raise KitError(f"{machine_path(self.env)} has no key {dotted!r}", USAGE)
            node = node[part]
        return node
