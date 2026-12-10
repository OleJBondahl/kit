"""`kit decision next [PREFIX]`: the next free decision number (decision 0019).

Prints two lines: the number (`NNNN`, or `PREFIX-NNNN` when PREFIX is given; `root` is the same as no prefix), then where the
highest taken number was seen. A number counts as taken when any of these holds, because an order reserves a number before its
record file exists:

1. `decision.dir` (default `docs/decisions`) on the current checkout.
2. Every local and remote branch (`git for-each-ref`, then `git ls-tree`: no checkout, no fetch) of each repo scanned.
3. Every `WORK-ORDER-*.md` in the state directory of each linked worktree (`git worktree list`) of each repo scanned.

Repos scanned: the toplevel, and each path in `decision.also` (relative to the primary checkout, the same from a linked worktree; each must be a
git repository). A sibling
reads its own `decision.dir` from its `.kit.toml` when it has one. Reading (3) is text scanning of prose: any mention shaped like a
decision reference counts as taken, which is the conservative direction (skipping a free number is harmless).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from kit_cli import gitrun
from kit_cli.cli import Verb, refuse_dash
from kit_cli.config import load_project, toplevel
from kit_cli.errors import REFUSED, KitError

if TYPE_CHECKING:
    import argparse

    from kit_cli.config import Context, Project

DEFAULT_DIR = "docs/decisions"
ROOT_WORD = "root"
_BARE_ROOT_RE = re.compile(
    r"\b(?:root|decisions?)\b(?!/)[^\S\n]{0,3}\**`?[^\d\n]{0,16}"
    r"(?<![A-Za-z-])(\d{4})(?!\d)(?!-\d{2}-\d{2})",
    re.IGNORECASE,
)
_BARE_YEAR_MIN = 1900
_BARE_YEAR_MAX = 2099
_WORK_ORDER_GLOB = "WORK-ORDER-*.md"


class Sighting(NamedTuple):
    """One place a decision number was seen."""

    number: int
    where: str


class Repo(NamedTuple):
    """A repository scanned for taken numbers, with the folder its decision records sit in."""

    top: Path
    decision_dir: str


def normalize_prefix(raw: str) -> str | None:
    """The lower-case PREFIX, or `None` for no prefix (`root` included); refuses anything but a bare word."""
    prefix = raw.strip().lower()
    if prefix == ROOT_WORD:
        return None
    if not re.fullmatch(r"[a-z]+", prefix):
        msg = f"PREFIX must be a lower-case word (got {raw!r})"
        raise KitError(msg, REFUSED)
    return prefix


def _head(prefix: str | None) -> str:
    return "" if prefix is None else f"{prefix}-"


def parse_decision_filename(name: str, prefix: str | None) -> int | None:
    """The number in a decision record's filename for `prefix`, or `None` if it is not one."""
    match = re.match(rf"^{_head(prefix)}(\d{{4}})-", name)
    return int(match.group(1)) if match is not None else None


def references_in_text(text: str, prefix: str | None) -> list[int]:
    """Every decision number of `prefix` that a work order's prose refers to.

    Three shapes: a path under `decision.dir` (`decisions/0004-...md`), an inline `prefix-NNNN` (prefixed only), and a bare
    number near the word "root" or "decision(s)" (unprefixed only; a four-digit year is not a number).
    """
    head = _head(prefix)
    found = [int(match.group(1)) for match in re.finditer(rf"decisions/{head}(\d{{4}})-", text)]
    if prefix is None:
        bare = (int(match.group(1)) for match in _BARE_ROOT_RE.finditer(text))
        found.extend(number for number in bare if not _BARE_YEAR_MIN <= number <= _BARE_YEAR_MAX)
    else:
        found.extend(int(match.group(1)) for match in re.finditer(rf"(?<![\w-]){head}(\d{{4}})(?!\d)", text))
    return found


def highest(sightings: list[Sighting]) -> Sighting | None:
    """The sighting with the largest number (first seen on a tie); `None` if empty."""
    return max(sightings, key=lambda sighting: sighting.number, default=None)


def _git_lines(repo: Path, *args: str) -> list[str]:
    return [line for line in gitrun.git(*args, cwd=repo).splitlines() if line]


def _disk_sightings(repo: Repo, prefix: str | None) -> list[Sighting]:
    folder = repo.top / repo.decision_dir
    if not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.iterdir()):
        number = parse_decision_filename(path.name, prefix)
        if number is not None:
            found.append(Sighting(number, f"{repo.decision_dir}/{path.name} (this checkout)"))
    return found


def _branch_sightings(repo: Repo, prefix: str | None) -> list[Sighting]:
    found = []
    for ref in _git_lines(repo.top, "for-each-ref", "refs/heads", "refs/remotes", "--format=%(refname)"):
        for path in _git_lines(repo.top, "ls-tree", "-r", "--name-only", ref, "--", repo.decision_dir):
            number = parse_decision_filename(Path(path).name, prefix)
            if number is not None:
                found.append(Sighting(number, f"{path} on {ref}"))
    return found


def _worktree_paths(repo: Repo) -> list[Path]:
    prefix = "worktree "
    return [Path(line[len(prefix) :]) for line in _git_lines(repo.top, "worktree", "list", "--porcelain") if line.startswith(prefix)]


def _order_sightings(repo: Repo, prefix: str | None, state_dir: Path) -> list[Sighting]:
    found = []
    for worktree in _worktree_paths(repo):
        folder = worktree / state_dir
        if not folder.is_dir():
            continue
        for order in sorted(folder.glob(_WORK_ORDER_GLOB)):
            text = order.read_text(encoding="utf-8", errors="replace")
            found.extend(Sighting(number, f"referenced in {order}") for number in references_in_text(text, prefix))
    return found


def collect_sightings(repos: list[Repo], prefix: str | None, state_dir: Path) -> list[Sighting]:
    """Every sighting of a decision number: disk, every branch, every linked worktree's work orders, in every repo scanned."""
    found: list[Sighting] = []
    for repo in repos:
        found.extend(_disk_sightings(repo, prefix))
        found.extend(_branch_sightings(repo, prefix))
        found.extend(_order_sightings(repo, prefix, state_dir))
    return found


def _primary_checkout(root: Path) -> Path:
    """The main worktree of the repo holding ROOT: `decision.also` is written relative to it, from any linked worktree."""
    paths = _worktree_paths(Repo(root, DEFAULT_DIR))
    return paths[0] if paths else root


def _sibling_repos(project: Project) -> list[Repo]:
    base = _primary_checkout(project.root)
    repos = [Repo(project.root, str(project.get("decision.dir", DEFAULT_DIR)))]
    for entry in project.get("decision.also", []):
        path = (base / str(entry)).resolve()
        top = toplevel(path) if path.is_dir() else None
        if top is None:
            raise KitError(f"decision.also: {entry!r} is not a git repository (relative to {base})", REFUSED)
        sibling = load_project(top) if (top / ".kit.toml").is_file() else None
        decision_dir = str(sibling.get("decision.dir", DEFAULT_DIR)) if sibling is not None else DEFAULT_DIR
        repos.append(Repo(top, decision_dir))
    return repos


def _label(prefix: str | None, number: int) -> str:
    return f"{number:04d}" if prefix is None else f"{prefix}-{number:04d}"


def _setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("prefix", nargs="?", metavar="PREFIX", help="a lower-case word such as `model`; omit it for the unprefixed number space")


def _run(namespace: argparse.Namespace, ctx: Context) -> int:
    if namespace.prefix is not None:
        refuse_dash(namespace.prefix)
    prefix = None if namespace.prefix is None else normalize_prefix(namespace.prefix)
    project = ctx.project()
    repos = _sibling_repos(project)
    state_dir = project.state_dir.relative_to(project.root)
    top = highest(collect_sightings(repos, prefix, state_dir))
    if top is None:
        sys.stdout.write(f"{_label(prefix, 1)}\n(no existing decisions found)\n")
        return 0
    sys.stdout.write(f"{_label(prefix, top.number + 1)}\n{top.where}\n")
    return 0


VERBS = {
    "next": Verb(
        "next free decision number: kit decision next [PREFIX] (reads local refs only; no fetch)",
        _setup,
        _run,
    ),
}
