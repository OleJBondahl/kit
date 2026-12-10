"""`kit sync push|restore [--root DIR] [--dry-run] [--check]`: mirror each clone's local-only session files into a backup repo, or back.

Off unless `.kit.toml` has `sync = true` or a `[sync]` table (exit 2 naming the key). `push` copies, per clone:
the state folder (`state_dir` of that clone's own `.kit.toml`, which every clone must have), `.claude/agent-memory-local`,
`.claude/settings.local.json`, and each clone's
Claude Code auto-memory folder; it then commits in the backup repo and pushes `origin HEAD`. It replaces the
backup copy whole, so a file deleted or aged out at home is deleted there too (a source folder absent on this
machine leaves its backup alone). `restore` only adds and overwrites, and runs after the clones exist.

Every skipped class is printed with its file count, size and reason; `--check` writes nothing and lists every skipped
file; `--dry-run` writes nothing and prints each action. A `sync.keep` glob copies a matching file whatever its
class (a folder skipped as a whole is not searched). Claude Code slugs a path by replacing every
non-alphanumeric character with `-`; restore re-slugs each auto-memory folder for the target root.

Keys live in the machine file `~/.config/kit/config.toml` table `[sync]`; the `.kit.toml` `[sync]` table overrides a scalar and adds to a list.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from kit_cli.cli import Verb, refuse_dash
from kit_cli.config import DEFAULT_STATE_DIR, PROJECT_FILE, SYNC_KEYS, load_project
from kit_cli.errors import USAGE, KitError
from kit_cli.gitrun import run
from kit_cli.synclib.fscopy import copy_file, copy_tree, force_rmtree, long_path
from kit_cli.synclib.skip import Rules, Skips, files_of, ignore_for, report, scan

if TYPE_CHECKING:
    from kit_cli.config import Context

DEFAULT_BULK = (
    "__pycache__", "*.pyc", "*.png", "*.pdf", "*.svg", "*.bundle", "intermediates", "*.patch", "*.full", "*.diff", ".git", ".venv",
)  # fmt: skip
DEFAULT_CACHES = ("done", "publish*", "archive*", "branch-archive")
DEFAULT_DURABLE = ("RULINGS*", "BOARD*.toml", "ORCHESTRATOR-STATE.md")
SCRATCH_SLUG = "AppData-Local-Temp"  # a Windows scratchpad session's slug: it holds nothing to keep


class Plan(NamedTuple):
    kind: str  # "dir" or "file"
    key: str  # the path inside the backup repo
    home: Path
    state: bool = False
    clone: Path | None = None  # the folder a link must stay inside (default: the source folder itself)


class Settings(NamedTuple):
    root: Path
    dest: Path
    clones: tuple[str, ...]
    backup_slug: str | None
    projects: Path
    note_days: int
    max_bytes: int
    bulk: tuple[str, ...]
    caches: tuple[str, ...]
    durable: tuple[str, ...]
    keep: tuple[str, ...]


def slug(path: Path | str) -> str:
    """The folder name Claude Code gives a project path under ~/.claude/projects."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def reprefix(name: str, old: str, new: str) -> str | None:
    """Swap the slug prefix OLD of NAME for NEW; None when NAME lacks it."""
    if old == new:
        return name
    if name.lower().startswith(old.lower() + "-"):
        return new + name[len(old) :]
    return None


def _tables(ctx: Context) -> tuple[dict[str, Any], dict[str, Any]]:
    own = ctx.project().get("sync")
    return (own if isinstance(own, dict) else {}), ctx.machine().get("sync", {})


def _lookup(ctx: Context, key: str) -> Any:  # noqa: ANN401 -- a toml value of any type
    own, machine = _tables(ctx)
    return own.get(key, machine.get(key))


def _more(ctx: Context, key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    return (*default, *(str(item) for table in _tables(ctx) for item in table.get(key, [])))


def settings(ctx: Context, root_arg: str | None) -> Settings:
    project = ctx.project()
    if project.get("sync") in (None, False):
        raise KitError(f"sync is off: set `sync = true` or a `[sync]` table in {project.root / '.kit.toml'} (key `sync`)", USAGE)
    clones = tuple(str(name) for name in _lookup(ctx, "clones") or ())
    if not clones:
        raise KitError(
            'no clones to sync: set `clones = ["NAME", ...]` in the `[sync]` table of the machine config or `.kit.toml` (key `sync.clones`)', USAGE
        )
    refuse_dash(*clones)
    root = Path(root_arg or _lookup(ctx, "root") or "~/code").expanduser().resolve()
    return Settings(
        root=root,
        dest=Path(_lookup(ctx, "dest") or ctx.toplevel()).expanduser().resolve(),
        clones=clones,
        backup_slug=str(_lookup(ctx, "backup_slug")) if _lookup(ctx, "backup_slug") else None,
        projects=Path(_lookup(ctx, "projects") or "~/.claude/projects").expanduser(),
        note_days=int(_lookup(ctx, "note_days") or 60),
        max_bytes=int(_lookup(ctx, "max_bytes") or 0),
        bulk=_more(ctx, "bulk", DEFAULT_BULK),
        caches=_more(ctx, "caches", DEFAULT_CACHES),
        durable=_more(ctx, "durable", DEFAULT_DURABLE),
        keep=_more(ctx, "keep", ()),
    )


def clone_state_name(clone: Path) -> str:
    """The `state_dir` of the clone's own `.kit.toml`; a present clone without one is refused by name, an absent one takes the default."""
    if not clone.is_dir():
        return DEFAULT_STATE_DIR
    if not (clone / PROJECT_FILE).is_file():
        raise KitError(f"clone {clone.name} has no {PROJECT_FILE} at {clone}: add {PROJECT_FILE} with state_dir", USAGE)
    return str(load_project(clone).get("state_dir", DEFAULT_STATE_DIR))


def _fixed(cfg: Settings) -> list[Plan]:
    plans = []
    for name in cfg.clones:
        clone = cfg.root / name
        state_name = clone_state_name(clone)
        plans.append(Plan("dir", f"{name}/agent-memory-local", clone / ".claude" / "agent-memory-local", clone=clone))
        plans.append(Plan("dir", f"{name}/{state_name}", clone / state_name, state=True, clone=clone))
        # settings.local.json is portable (hooks use $CLAUDE_PROJECT_DIR): copied as it is
        plans.append(Plan("file", f"{name}/settings.local.json", clone / ".claude" / "settings.local.json"))
    return plans


MANIFEST = "sync-manifest.json"


def pushed_slug(cfg: Settings) -> str:
    """The slug the backup's auto-memory folders are keyed by: `backup_slug`, else the slug of root."""
    return cfg.backup_slug or slug(cfg.root)


def write_manifest(cfg: Settings) -> None:
    """Record, in the backup, the slug its auto-memory folders are keyed by."""
    path = cfg.dest / MANIFEST
    path.write_text(json.dumps({"root_slug": pushed_slug(cfg)}, indent=2) + "\n", encoding="utf-8")


def restored_slug(cfg: Settings) -> str:
    """The slug the backup was made under: `backup_slug` when set, else its manifest; no manifest is refused."""
    if cfg.backup_slug:
        return cfg.backup_slug
    path = cfg.dest / MANIFEST
    if not path.is_file():
        raise KitError(
            f"{cfg.dest} has no {MANIFEST} (an old backup): restoring would write into the wrong memory folders; "
            "set `backup_slug` in the `[sync]` table to the slug of the root the backup was made on",
            USAGE,
        )
    return str(json.loads(path.read_text(encoding="utf-8"))["root_slug"])


def push_plan(cfg: Settings, skips: Skips) -> list[Plan]:
    """Every live source, auto-memory keyed by the backup's slug; a memory folder left out is recorded in SKIPS."""
    plans = _fixed(cfg)
    for folder in sorted(cfg.projects.glob("*")):
        pushed = pushed_slug(cfg)
        key = reprefix(folder.name, slug(cfg.root), pushed)
        if folder.is_dir():
            transcripts = [item for child in folder.iterdir() if child.name != "memory" for item in files_of(child)]
            if transcripts:
                skips.setdefault("transcript", []).extend(transcripts)
        if not (folder / "memory").is_dir():
            continue
        if SCRATCH_SLUG in folder.name:
            skips.setdefault("scratch-memory", []).extend(files_of(folder / "memory"))
        elif key and any(slug(name) in key[len(pushed) :] for name in cfg.clones):
            plans.append(Plan("dir", f"auto-memory/{key}", folder / "memory"))
        else:
            skips.setdefault("other-memory", []).extend(files_of(folder / "memory"))
    return plans


def restore_plan(cfg: Settings) -> list[Plan]:
    """Each Plan's `key` is the backup path to read and its `home` the destination."""
    plans = _fixed(cfg)
    made_on = restored_slug(cfg)
    for memory in sorted((cfg.dest / "auto-memory").glob("*")):
        new = reprefix(memory.name, made_on, slug(cfg.root))
        if new is None:
            sys.stdout.write(f"skip    {memory} (slug does not start with {made_on})\n")
            continue
        plans.append(Plan("dir", f"auto-memory/{memory.name}", cfg.projects / new / "memory"))
    return plans


def _rules(cfg: Settings, top: Path, inside: Path | None, *, state: bool) -> Rules:
    bulk = cfg.bulk if state else (*cfg.bulk, "*.log")  # a state folder keeps its logs
    return Rules(top, inside or top, state, time.time(), cfg.note_days, cfg.max_bytes, bulk, cfg.caches, cfg.durable, cfg.keep)


def _git(dest: Path, *args: str) -> int:
    done = run(["git", "-c", "core.longpaths=true", "-C", str(dest), *args])
    if done.returncode and args[0] != "diff":
        raise KitError(f"git {' '.join(args)} failed in {dest}: {done.stderr.strip()}")
    return done.returncode


def _commit_and_push(dest: Path) -> None:
    _git(dest, "add", "-A")
    if _git(dest, "diff", "--cached", "--quiet") == 0:
        sys.stdout.write("nothing changed\n")
        return
    _git(dest, "commit", "-q", "-m", "sync: local-only session state")
    _git(dest, "push", "-q", "origin", "HEAD")
    sys.stdout.write("pushed\n")


def _push_one(cfg: Settings, plan: Plan, skips: Skips, *, write: bool) -> None:
    target = cfg.dest / plan.key
    if plan.kind == "file":
        if write:
            copy_file(plan.home, target)
        else:
            sys.stdout.write(f"copy    {plan.home} -> {target}\n")
        return
    ignore = ignore_for(_rules(cfg, plan.home, plan.clone, state=plan.state), skips)
    if not write:
        sys.stdout.write(f"copydir {plan.home} -> {target}\n")
        scan(plan.home, ignore)
        return
    if long_path(target).exists():
        force_rmtree(target)
    copy_tree(plan.home, target, ignore=ignore)


def push(cfg: Settings, *, dry_run: bool, check: bool) -> None:
    skips: Skips = {}
    for plan in push_plan(cfg, skips):
        if plan.home.exists():
            _push_one(cfg, plan, skips, write=not (dry_run or check))
        else:
            sys.stdout.write(f"absent  {plan.home} (its backup is left alone)\n")
    report(skips, listing=check)
    if not (dry_run or check):
        write_manifest(cfg)
        _commit_and_push(cfg.dest)


def restore(cfg: Settings, *, dry_run: bool, check: bool) -> None:
    for plan in restore_plan(cfg):
        src, dst = cfg.dest / plan.key, plan.home
        if not (src.is_dir() if plan.kind == "dir" else src.is_file()):
            continue
        if dry_run or check:
            sys.stdout.write(f"{'copydir' if plan.kind == 'dir' else 'copy':8}{src} -> {dst}\n")
        elif plan.kind == "dir":
            copy_tree(src, dst, merge=True)
        else:
            copy_file(src, dst)
    if check:
        sys.stdout.write("skipped: nothing (restore copies everything the backup holds)\n")
    elif not dry_run:
        sys.stdout.write("restored\n")


def _setup(parser: argparse.ArgumentParser) -> None:
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    parser.epilog = __doc__ + "\nKeys:\n" + "\n".join(f"  {key:12} {text}" for key, text in SYNC_KEYS.items())
    parser.add_argument("--root", help="folder holding the clones (default: `sync.root` of the config, else ~/code)")
    parser.add_argument("--dry-run", action="store_true", help="print each action, write nothing")
    parser.add_argument("--check", action="store_true", help="write nothing; list every skipped file by class")


def _verb(summary: str, action: str) -> Verb:
    def run_verb(namespace: argparse.Namespace, ctx: Context) -> int:
        if namespace.root is not None:
            refuse_dash(namespace.root)
        cfg = settings(ctx, namespace.root)
        (push if action == "push" else restore)(cfg, dry_run=namespace.dry_run, check=namespace.check)
        return 0

    return Verb(summary, _setup, run_verb)


VERBS: dict[str, Verb] = {
    "push": _verb("copy each clone's local-only session files into the backup repo, commit and push; print every skipped class", "push"),
    "restore": _verb("copy the backup repo's copies back to their homes", "restore"),
}
