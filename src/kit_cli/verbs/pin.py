"""`kit pin set VERSION [REPO...]`: write the kit pin into each repo's `.kit.toml`, commit it on `kit-pin-VERSION`."""

from __future__ import annotations

import re
import sys
from typing import TYPE_CHECKING

from kit_cli.cli import Verb, refuse_dash
from kit_cli.config import PROJECT_FILE
from kit_cli.errors import USAGE, KitError
from kit_cli.gitrun import git, git_ok

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

    from kit_cli.config import Context

PIN_LINE = re.compile(r"^kit\s*=.*$", re.MULTILINE)
VERSION = re.compile(r"\d+\.\d+\.\d+")


def with_pin(text: str, version: str) -> str:
    """TEXT with its `kit` key set to VERSION; the key is added at the top when absent, the rest is kept."""
    line = f'kit = "{version}"'
    return PIN_LINE.sub(line, text, count=1) if PIN_LINE.search(text) else f"{line}\n{text}"


def pin_repo(repo: Path, version: str) -> str:
    """Commit the pin on a new branch of REPO; the line to tell the owner."""
    branch = f"kit-pin-{version}"
    path = repo / PROJECT_FILE
    if not path.is_file():
        raise KitError(f"no {PROJECT_FILE} in {repo}", USAGE)
    if git("status", "--porcelain", cwd=repo).strip():
        raise KitError(f"{repo} has uncommitted changes; commit or stash them first")
    if git_ok("rev-parse", "--verify", "-q", f"refs/heads/{branch}", cwd=repo):
        raise KitError(f"{repo} already has the branch {branch}")
    start = git("rev-parse", "--abbrev-ref", "HEAD", cwd=repo).strip()
    git("switch", "-q", "-c", branch, cwd=repo)
    path.write_text(with_pin(path.read_text(encoding="utf-8"), version), encoding="utf-8")
    git("add", PROJECT_FILE, cwd=repo)
    git("commit", "-q", "-m", f"kit {version}", cwd=repo)
    return f"{repo}: branch {branch} (from {start}) holds `kit {version}`; land it as a one-line quick landing"


def setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("version", help="X.Y.Z")
    parser.add_argument("repos", nargs="*", help="repo paths; default: `repos` in the machine config")


def run_set(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(namespace.version, *namespace.repos)
    if not VERSION.fullmatch(namespace.version):
        raise KitError(f"{namespace.version!r} is not X.Y.Z", USAGE)
    repos = namespace.repos or [str(item) for item in ctx.machine().get("repos", [])]
    if not repos:
        raise KitError("no REPO given and no `repos` list in the machine config", USAGE)
    for repo in repos:
        sys.stdout.write(pin_repo((ctx.cwd / repo).expanduser(), namespace.version) + "\n")
    return 0


VERBS = {"set": Verb("pin the kit version in repos' .kit.toml on a branch", setup, run_set)}
