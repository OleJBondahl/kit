"""`kit land drop`: a batch branch rebuilt without one rider's --no-ff merge."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from kit_cli.errors import KitError
from kit_cli.landlib.gitops import git
from kit_cli.landlib.stop import stop

if TYPE_CHECKING:
    from pathlib import Path


class Link(NamedTuple):
    """One first-parent commit of the batch: its sha and parents."""

    sha: str
    first: str
    second: str | None


def chain(wt: Path, base: str, batch: str) -> list[Link]:
    """The first-parent commits of BASE..BATCH, oldest first."""
    rows = git(wt, "log", "--first-parent", "--reverse", "--format=%H %P", f"{base}..{batch}").stdout.splitlines()
    return [Link(row[0], row[1], row[2] if len(row) > 2 else None) for row in (line.split() for line in rows)]  # noqa: PLR2004 -- sha, first parent, second parent


def touched(wt: Path, link: Link) -> set[str]:
    """The paths a commit changes against its first parent."""
    return set(git(wt, "diff", "--name-only", link.first, link.sha).stdout.split())


def find_merge(wt: Path, base: str, batch: str, rider: str) -> tuple[list[Link], int]:
    """The batch's first-parent chain and the index of RIDER's --no-ff merge; refuse when there is none."""
    rider_sha = git(wt, "rev-parse", f"{rider}^{{commit}}").stdout.strip()
    links = chain(wt, base, batch)
    index = next((i for i, link in enumerate(links) if link.second == rider_sha), None)
    if index is None:
        raise KitError(f"{batch} has no --no-ff merge of {rider} (already squashed?)")
    return links, index


def refuse_clashes(wt: Path, links: list[Link], index: int) -> None:
    """Refuse when a later first-parent commit touches a path the rider's merge changed."""
    own = touched(wt, links[index])
    clashes = sorted({path for link in links[index + 1 :] for path in touched(wt, link) & own})
    if clashes:
        raise KitError("later commits touch the rider's files:\n" + "\n".join(clashes))


def replay(wt: Path, link: Link) -> None:
    """Merge (--no-ff) or cherry-pick one commit; a conflict stops with 3 and stays in progress, any other failure aborts and refuses."""
    verb = "merge" if link.second else "cherry-pick"
    args = ("merge", "--no-ff", "--no-edit", link.second) if link.second else ("cherry-pick", link.sha)
    done = git(wt, *args, check=False)
    if done.returncode == 0:
        return
    files = git(wt, "diff", "--name-only", "--diff-filter=U").stdout
    if not files.strip():
        git(wt, verb, "--abort", check=False)
        raise KitError(f"git {' '.join(args)} failed with no conflict (empty or already applied?); aborted:\n{done.stderr.strip()}")
    stop(3, f"conflict in:\n{files}state left in place; resolve, or abort with git {verb} --abort")


def drop_rider(wt: Path, base: str, batch: str, rider: str) -> str:
    """Create `<batch>-drop-<rider>` in WT without RIDER's merge and return its name."""
    links, index = find_merge(wt, base, batch, rider)
    refuse_clashes(wt, links, index)
    new = f"{batch}-drop-{rider.replace('/', '-')}"
    if git(wt, "branch", "--list", new).stdout.strip():
        raise KitError(f"branch {new!r} already exists")
    git(wt, "switch", "-q", "-c", new, links[index].first)
    for link in links[index + 1 :]:
        replay(wt, link)
    return new
