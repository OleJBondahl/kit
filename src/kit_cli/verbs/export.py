"""`kit export publish REPO X.Y.Z` and `kit export site REPO X.Y.Z`: the allow-listed public export of a private repo.

REPO is the private repository's root (a checkout; never modified) and needs a `.kit.toml`. Its
`public.toml` (or --config) is the allow-list. Real runs export the tag vX.Y.Z; --dry-run exports
REF (default HEAD), clones --clone-from (default: the config's remote) and never tags or pushes.
Work happens in STATE (default REPO/<state_dir>/publish/<name>), never in REPO.

`public.toml` tables: `[public]` name, remote, title, prefix ("" = root export), others, tag
(pattern with {version}), sync, ci, release_files; `[allow]` root_files, dirs, files; `[exclude]` basenames,
files, globs; `[scan]` names_command, gitleaks, allow; `[site]` command, out, keep_versions.
Optional keys that replace what a project would otherwise hard-code:
  [public] trailer           commit trailer key naming an export; absent: no trailer, head guard skipped
  [public] release_exit_dir  folder of release-*.exit files for the start-up log; absent: the state dir
  [public] examples_root     folder of the example folders in the public clone; absent: `examples`.
                             Only a [site] command with {examples} needs that folder
  [public] release_files     globs, in this export's folder of the public clone, of files `ci` builds and the
                             GitHub release carries; scanned (zip and tar unpacked) before the tag; absent: none
  [scan] names_command       names scan, `{path}` = the staged clone; absent: not run
  [scan] gitleaks            gitleaks binary path; absent: `<state_dir>/tools/gitleaks` (never PATH)

Steps, each stopping with its own code in the message (STOP[n]; 10 is a usage error, exit 2, the
others exit 1): 0 head guard (16); 1 clone and replace the allow-listed files, refusing a change
outside this export's folder (11); 2 scan (12); 3 commit, `sync` and `ci` commands (13); 4 tag,
push, GitHub release from --notes-file (14, never in --dry-run); 5 site to gh-pages (15). `site`
runs only step 5 from the public main head, after the examples export.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from kit_cli.cli import Verb, refuse_dash
from kit_cli.config import DEFAULT_STATE_DIR, load_project
from kit_cli.exportlib.common import check_keys, git, now_iso, run, say, since_release_exit, stop, timed, trailer_key
from kit_cli.exportlib.files import folders, step1, tag_name
from kit_cli.exportlib.scan import release_files, scan_tree
from kit_cli.exportlib.site import site_only, step5

if TYPE_CHECKING:
    import argparse

    from kit_cli.config import Context


def step3(config: dict, clone: Path, args: argparse.Namespace, state: Path) -> None:
    title = config["public"]["title"]
    key = trailer_key(config)
    message = f"{title} {args.version}" + (f"\n\n{key}: {config['public']['name']} {args.version}" if key else "")
    git(clone, "add", "-A", code=13)
    git(clone, "-c", "commit.gpgsign=false", "commit", "-q", "-m", message, code=13)
    say(f"step 3: committed {title} {args.version}: {git(clone, 'rev-parse', '--short', 'HEAD').strip()}")
    folder = clone / folders(config)[0]
    if run(config["public"].get("sync", "uv sync --locked").split(), folder, log=state / "sync.log") != 0:
        stop(13, f"the sync command failed in {folder}; see {state / 'sync.log'}")
    say(f"step 3: sync exit 0 in {folder}")
    if args.skip_ci:
        say("step 3: ci SKIPPED (--skip-ci)")
        return
    ci = config["public"]["ci"]
    with timed("export check"):
        if run(ci.split(), folder, log=state / "ci.log") != 0:
            lines = (state / "ci.log").read_text(errors="replace").splitlines()
            red = next((x for x in reversed(lines) if x.startswith("EXPORT CHECK RED")), "no part named")
            stop(13, f"`{ci}` failed in {folder}: {red}; see {state / 'ci.log'}; fix on main, new candidate")
    say(f"step 3: {ci} exit 0 in {folder} (log {state / 'ci.log'})")


def read_notes(path: Path | None) -> str:
    """The release notes text; step 14 when the file is missing, empty or only whitespace."""
    text = path.read_text(encoding="utf-8") if path and path.is_file() else ""
    if not text.strip():
        stop(14, f"release notes file {path} is missing or empty; fix: write the consumer-facing notes there and pass --notes-file {path}")
    return text


def step4(config: dict, args: argparse.Namespace, clone: Path, attach: list[Path]) -> None:
    tag = tag_name(config, args.version)
    if config["public"].get("release_files") and not tag:
        stop(10, "[public] release_files needs a tag: with [public] tag unset there is no release to attach them to")
    plan = f"push main and the tag {tag}" if tag else "push main only, no tag ([public] tag unset)"
    if args.dry_run:
        say(f"step 4: skipped (--dry-run never tags or pushes); a real run would {plan}")
        return
    if tag:
        git(clone, "tag", tag, code=14)
    git(clone, "push", "origin", "HEAD", code=14)
    if tag:
        git(clone, "push", "origin", tag, code=14)
        title = f"{config['public']['title']} {args.version}"
        argv = ["gh", "release", "create", tag, *map(str, attach), "--title", title, "--notes-file", str(args.notes_file), "--verify-tag"]
        release = subprocess.run(argv, cwd=clone, capture_output=True, text=True, check=False)
        if release.returncode != 0:
            stop(14, f"gh release create {tag}: {(release.stderr or release.stdout).strip()}")
    say(f"step 4: done: {plan}")


def prepare(args: argparse.Namespace, ctx: Context) -> tuple[Path, dict, Path]:
    """Validate the flags, load REPO's `public.toml`, set `args.state_name`; return (repo, config, state)."""
    refuse_dash(str(args.repo), args.version)
    if not args.dry_run:
        for flag, used in (("--skip-ci", getattr(args, "skip_ci", False)), ("--names-tool", args.names_tool), ("--site-command", args.site_command)):
            if used:
                stop(10, f"{flag} is only for --dry-run; a real release runs every gate as configured")
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.version):
        stop(10, f"version {args.version!r} is not X.Y.Z")
    repo = (ctx.cwd / args.repo).resolve()
    project = load_project(repo)
    args.state_name = str(project.get("state_dir", DEFAULT_STATE_DIR))
    config_path = args.config or repo / "public.toml"
    if not config_path.is_file():
        stop(10, f"{config_path} not found")
    config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    check_keys(config)
    state = (args.state or project.state_dir / "publish" / config["public"]["name"]).resolve()
    return repo, config, state


def start_line(config: dict, repo: Path, state: Path) -> None:
    configured = config["public"].get("release_exit_dir")
    folder = repo / configured if configured else state.parent.parent
    say(f"EXPORT START {now_iso()}{since_release_exit(folder)}")


def add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("repo", type=Path, help="the private repository's root (needs .kit.toml and public.toml)")
    parser.add_argument("version", help="X.Y.Z")
    parser.add_argument("--dry-run", action="store_true", help="export REF into a clone and stop before every tag and push")
    parser.add_argument("--config", type=Path, help="allow-list file (default REPO/public.toml)")
    parser.add_argument("--clone-from", help="URL or path to clone instead of [public] remote")
    parser.add_argument("--state", type=Path, help="work folder (default REPO/<state_dir>/publish/<name>)")
    parser.add_argument("--names-tool", help="names scan command for a dry run (replaces [scan] names_command)")
    parser.add_argument("--site-command", help="site build command for a dry run (replaces [site] command)")


def setup_publish(parser: argparse.ArgumentParser) -> None:
    add_common(parser)
    parser.add_argument("--root-config", type=Path, help="the root export's public.toml (required for a prefixed export)")
    parser.add_argument("--ref", help="ref to export in a dry run (default HEAD)")
    parser.add_argument("--skip-ci", action="store_true", help="dry run only: skip the [public] ci command")
    parser.add_argument("--site-examples", type=Path, help="the examples public clone, after its own export: also build and push the site")
    parser.add_argument("--notes-file", type=Path, help="release notes (required and non-blank on a real tagged run)")


def run_publish(args: argparse.Namespace, ctx: Context) -> int:
    repo, config, state = prepare(args, ctx)
    if args.site_examples and "site" not in config:
        stop(10, "--site-examples belongs on the export that has a [site]; this config has none; fix: drop --site-examples from this run")
    if not args.dry_run and tag_name(config, args.version):
        read_notes(args.notes_file)
    start_line(config, repo, state)
    with timed("export"):
        clone = step1(repo, config, args, state)
    scan_tree(repo, config, clone, args, state)
    step3(config, clone, args, state)
    attach = release_files(repo, config, args, state, clone / folders(config)[0])
    with timed("push"):
        step4(config, args, clone, attach)
    step5(repo, config, args, state)
    say(f"PUBLISH {'DRY RUN ' if args.dry_run else ''}OK {config['public']['title']} {args.version}")
    return 0


def setup_site(parser: argparse.ArgumentParser) -> None:
    add_common(parser)


def run_site(args: argparse.Namespace, ctx: Context) -> int:
    repo, config, state = prepare(args, ctx)
    if "site" not in config:
        stop(10, "this config has no [site] table")
    start_line(config, repo, state)
    site_only(repo, config, args, state)
    return 0


VERBS: dict[str, Verb] = {
    "publish": Verb("export REPO's allow-listed files as one release commit of its public repo", setup_publish, run_publish),
    "site": Verb("build the docs site from the public clone and push it to gh-pages", setup_site, run_site),
}
