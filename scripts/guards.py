"""The pre-push scan (KP3): no private name, home path, cloud id, ruling id or designer path in any file kit tracks or any commit message.

The name lists live in the machine config (`~/.config/kit/config.toml`, table `[guards]`, keys `names`
and `patterns`), never in this repository. Built-in: an absolute home path, a ruling id (R and four digits),
a state folder path and a designer file name. Exit 0 clean, 1 a hit, 2 no list.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from pathlib import Path

HOME_PATH = "/" + "home" + "/"
STATE_PATH = "." + "fran" + "sys/"  # split, as HOME_PATH is, so the scan does not match its own source
DESIGNER_NAME = "DESIGNER" + "-"
BUILT_IN = (re.escape(HOME_PATH), r"\bR[0-9]{4}\b", re.escape(STATE_PATH), re.escape(DESIGNER_NAME))
OK, HIT, NO_LIST = 0, 1, 2


def config_path() -> Path:
    import os  # noqa: PLC0415 -- kept local: only this entry point reads the environment

    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "kit" / "config.toml"


def load_lists(path: Path) -> tuple[list[str], list[str]]:
    """(names, regex patterns) from the machine config; empty when the file or table is absent."""
    if not path.is_file():
        return [], []
    table = tomllib.loads(path.read_text(encoding="utf-8")).get("guards", {})
    return [str(n) for n in table.get("names", [])], [str(p) for p in table.get("patterns", [])]


def tracked_files(root: Path) -> list[Path]:
    out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=root, check=True, capture_output=True, text=True).stdout
    return [root / name for name in out.split("\0") if name and name != "LICENSE" and (root / name).is_file()]


def commit_messages(root: Path) -> list[tuple[str, str]]:
    """(short sha, message) of every commit on every ref; none in a repository without a commit."""
    out = subprocess.run(["git", "log", "--all", "--format=%x1e%h%n%B"], cwd=root, check=False, capture_output=True, text=True).stdout
    return [(head, body) for head, _, body in (record.partition("\n") for record in out.split("\x1e")[1:])]


def _hits(where: str, text: str, rules: list[re.Pattern[str]]) -> list[str]:
    return [
        f"{where}:{number}: {match.group(0)}" for number, line in enumerate(text.splitlines(), 1) for rule in rules if (match := rule.search(line))
    ]


def scan(root: Path, names: list[str], patterns: list[str]) -> list[str]:
    """`file:line: hit` and `commit SHA:line: hit` for every private name (any case, whole words), pattern or built-in pattern."""
    rules = [re.compile(pattern) for pattern in BUILT_IN]
    rules += [re.compile(rf"\b{re.escape(name)}\b", re.IGNORECASE) for name in names]
    rules += [re.compile(pattern) for pattern in patterns]
    hits: list[str] = []
    for file in tracked_files(root):
        try:
            text = file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        hits.extend(_hits(str(file.relative_to(root)), text, rules))
    for head, message in commit_messages(root):
        hits.extend(_hits(f"commit {head}", message, rules))
    return hits


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    names, patterns = load_lists(config_path())
    if not names and not patterns:
        sys.stderr.write(f"guards: no [guards] names or patterns in {config_path()}; add the private-name list there\n")
        return NO_LIST
    hits = scan(root, names, patterns)
    sys.stdout.write("".join(f"{hit}\n" for hit in hits) or "guards: clean\n")
    return HIT if hits else OK


if __name__ == "__main__":
    sys.exit(main())
