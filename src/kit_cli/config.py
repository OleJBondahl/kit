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
KNOWN_KEYS = ("kit", "state_dir", "gate", "land", "wt", "ci", "decision", "sync", "hook", "map", "dash")
SYNC_KEYS = {  # the one home of the `[sync]` keys: config validation and `kit sync --help` both read it
    "root": "folder holding the clones (default ~/code); `--root` overrides",
    "clones": "list of clone folder names under root (required)",
    "dest": "the backup repo (default: this repo)",
    "backup_slug": "slug of the root the backup was made on (default: read from the backup's manifest)",
    "projects": "Claude Code projects folder (default ~/.claude/projects)",
    "note_days": "state files older than this are skipped, class old (default 60)",
    "max_bytes": "state files larger than this are skipped, class big (default 0 = no cap)",
    "bulk": 'extra globs skipped as bulk; a glob with "/" matches the path under the folder',
    "caches": "extra globs of top-level state folders skipped as cache (default done, publish*, archive*)",
    "durable": "extra globs of top-level state files kept whatever their age",
    "keep": "globs of files copied whatever their class",
}
TABLE_KEYS = {
    "land": ("pre_gate", "regen", "golden"),
    "wt": ("live", "branch", "proof", "push"),
    "ci": ("gates",),
    "decision": ("dir", "also"),
    "sync": tuple(SYNC_KEYS),
    "hook": ("verbs",),
    "map": ("roots",),
    "dash": ("panels", "port"),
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
    check_dash(path, data.get("dash"))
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


PANEL_KEYS = ("title", "run", "every", "format")
PANEL_FORMATS = ("text", "md")


def check_dash_port(path: Path, dash: dict[str, Any]) -> None:
    """`[dash] port` is a whole TCP port, 1-65535."""
    port = dash.get("port", 1)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:  # noqa: PLR2004 -- the port range
        raise KitError(f"{path}: dash.port must be a whole number 1-65535", USAGE)


def check_dash(path: Path, dash: object) -> None:
    """`[dash] panels` is a list of tables `{title, run, every?, format?}`: title and run text, every a positive number, format "text" or "md"."""
    if dash is None:
        return
    if not isinstance(dash, dict):
        raise KitError(f"{path}: dash must be a table", USAGE)
    check_dash_port(path, dash)
    panels = dash.get("panels", [])
    if not isinstance(panels, list):
        raise KitError(f"{path}: dash.panels must be an array of tables with title and run", USAGE)
    for number, panel in enumerate(panels, 1):
        where = f"{path}: dash.panels[{number}]"
        if not isinstance(panel, dict) or not all(isinstance(panel.get(key), str) and panel[key] for key in ("title", "run")):
            raise KitError(f"{where} needs a non-empty title and run (text)", USAGE)
        if set(panel).difference(PANEL_KEYS):
            raise KitError(f"{where}: unknown key {min(set(panel).difference(PANEL_KEYS))!r}; the keys are {', '.join(PANEL_KEYS)}", USAGE)
        every = panel.get("every", 1)
        if isinstance(every, bool) or not isinstance(every, int | float) or every <= 0:
            raise KitError(f"{where}: every must be a positive number of seconds", USAGE)
        if panel.get("format", "text") not in PANEL_FORMATS:
            raise KitError(f"{where} ({panel['title']!r}): format must be one of {', '.join(PANEL_FORMATS)}", USAGE)
    titles = [panel["title"] for panel in panels]
    repeated = sorted({title for title in titles if titles.count(title) > 1})
    if repeated:
        raise KitError(f"{path}: dash.panels titles must be unique; repeated: {', '.join(map(repr, repeated))}", USAGE)
