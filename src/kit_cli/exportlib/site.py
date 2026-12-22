"""Step 5: build the docs site from the public clones and push it to gh-pages of the public repo."""

from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
import time
from typing import TYPE_CHECKING

from kit_cli.exportlib.common import git, run, say, stop, timed
from kit_cli.exportlib.files import head_guard
from kit_cli.exportlib.scan import exported_files, scan_tree

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

PAGES_POLL_SECONDS = 15
PAGES_POLL_LIMIT = 600
REMOTE_SLUG = re.compile(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$")
VERSION_DIR = re.compile(r"\d+\.\d+\.\d+")
DEFAULT_EXAMPLES_ROOT = "examples"


def examples_root(clone: Path, config: dict) -> Path:
    """The folder (`[public] examples_root`, default `examples`) of example folders `<name>/build.py` in CLONE; step 15 if none."""
    root = clone / config["public"].get("examples_root", DEFAULT_EXAMPLES_ROOT)
    if not root.is_dir() or not any(d.is_dir() and (d / "build.py").is_file() for d in root.iterdir()):
        stop(15, f"{root} holds no example folder with a build.py: the examples export has not landed in {clone}")
    return root


def wants_examples(config: dict, args: argparse.Namespace) -> bool:
    """True when the site command takes {examples}: only then must there be an examples folder."""
    return "{examples}" in (getattr(args, "site_command", None) or config.get("site", {}).get("command", "{examples}"))


def build_site(  # noqa: PLR0913, PLR0917 -- one value each of the repo, config, run, state, clone and examples folders
    repo: Path, config: dict, args: argparse.Namespace, state: Path, clone: Path, examples: Path | None
) -> Path:
    """Run the config's site command in CLONE and scan its output; return the site folder."""
    template = args.site_command or config["site"]["command"]
    cmd = [part.replace("{examples}", str(examples)).replace("{repo}", str(repo)) for part in shlex.split(template)]
    if run(cmd, clone, log=state / "site.log") != 0:
        stop(15, f"the site build failed; see {state / 'site.log'}")
    site = clone / config["site"]["out"]
    if not site.is_dir():
        stop(15, f"the site build left no {site}")
    scan_tree(repo, config, site, args, state)
    say(f"step 5: site built and scanned ({len(exported_files(site))} files)")
    return site


def pages_build(slug: str, sha: str) -> dict | None:
    """The Pages build GitHub lists for commit SHA of SLUG (owner/repo), or None while absent."""
    result = subprocess.run(["gh", "api", f"repos/{slug}/pages/builds"], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        stop(15, f"gh api pages/builds failed for {sha}: {result.stderr.strip()}")
    return next((b for b in json.loads(result.stdout) if b.get("commit") == sha), None)


def verify_pages(remote: str, sha: str) -> None:
    """Step 15 unless the Pages build of the pushed SHA reaches "built" within the limit."""
    found = REMOTE_SLUG.search(remote)
    if not found:
        stop(15, f"cannot read owner/repo from the public remote {remote!r} to check the Pages build of {sha}")
    fix = "open Settings > Pages for the build log; rerun `kit export site` after the fix"
    waited = 0
    while True:
        build = pages_build(found.group(1), sha)
        status = build and build.get("status")
        if status == "built":
            say(f"step 5: Pages built {sha}")
            return
        if status == "errored":
            stop(15, f"the Pages build of {sha} errored: {((build or {}).get('error') or {}).get('message')}; {fix}")
        if waited >= PAGES_POLL_LIMIT:
            stop(15, f"the Pages build of {sha} did not finish in {PAGES_POLL_LIMIT} s (status {status}); {fix}")
        time.sleep(PAGES_POLL_SECONDS)
        waited += PAGES_POLL_SECONDS


def keep_versions(pages: Path, files: dict[str, bytes], keep: int) -> None:
    """Replace the gh-pages tree, keeping the KEEP highest `X.Y.Z/` folders (new site included).

    Versions rank numerically (0.23.10 beats 0.23.8); the rest go in the same commit, and so does
    anything else at the top that the new site does not hold, except a CNAME (the custom domain).
    """
    new_top = {rel.split("/", 1)[0] for rel in files}
    versions = {e.name for e in pages.iterdir() if VERSION_DIR.fullmatch(e.name) and e.is_dir()} | {n for n in new_top if VERSION_DIR.fullmatch(n)}
    kept = set(sorted(versions, key=lambda v: tuple(map(int, v.split("."))), reverse=True)[:keep])
    for entry in pages.iterdir():
        if entry.name == ".git" or (entry.name in kept | {"CNAME"} and entry.name not in new_top):
            continue
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    for rel, data in files.items():
        target = pages / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def site_keep(config: dict) -> int:
    """The [site] keep_versions count; a [site] without it is refused (no silent default)."""
    keep = config.get("site", {}).get("keep_versions")
    if not isinstance(keep, int) or isinstance(keep, bool) or keep < 1:
        stop(15, "the config's [site] table needs `keep_versions` (an integer of at least 1): how many X.Y.Z folders gh-pages keeps beside latest/")
    return keep


def push_pages(config: dict, args: argparse.Namespace, state: Path, site: Path) -> None:
    """Add SITE to gh-pages of the public repo as one new commit; only the [site] keep_versions newest versions stay."""
    keep = site_keep(config)
    remote = config["public"]["remote"]
    message = f"{config['public']['title']} site {args.version}"
    if args.dry_run:
        say(f"step 5: push skipped (--dry-run); a real run would push gh-pages ({message})")
        return
    pages = state / "pages"
    if pages.exists():
        shutil.rmtree(pages)
    git(state, "clone", "-q", remote, "pages", code=15)
    if git(pages, "ls-remote", "--heads", "origin", "gh-pages", code=15).strip():
        git(pages, "checkout", "-q", "gh-pages", code=15)
    else:
        git(pages, "checkout", "-q", "--orphan", "gh-pages", code=15)
    keep_versions(pages, exported_files(site) | {".nojekyll": b""}, keep)
    git(pages, "add", "-A", code=15)
    git(pages, "-c", "commit.gpgsign=false", "commit", "-q", "-m", message, code=15)
    git(pages, "push", "origin", "gh-pages", code=15)
    sha = git(pages, "rev-parse", "HEAD", code=15).strip()
    say(f"step 5: pushed gh-pages {sha} ({message})")
    with timed("Pages poll"):
        verify_pages(remote, sha)


def step5(repo: Path, config: dict, args: argparse.Namespace, state: Path) -> None:
    wanted = wants_examples(config, args)
    if not args.site_examples and (wanted or "site" not in config):
        if "site" in config and not args.dry_run:
            stop(
                15,
                "this config has a [site] but step 5 got no --site-examples: a release cannot report success without its site; "
                "fix: pass `--site-examples <examples repo>/<state dir>/publish/<its name>/clone`, its public clone after its own export",
            )
        return
    with timed("site"):
        examples = examples_root(args.site_examples.resolve(), config) if wanted else None
        site = build_site(repo, config, args, state, state / "clone", examples)
    push_pages(config, args, state, site)


def site_only(repo: Path, config: dict, args: argparse.Namespace, state: Path) -> None:
    """Build the site from the public main head (after the examples export) and push gh-pages."""
    clone = state / "site-clone"
    if clone.exists():
        shutil.rmtree(clone)
    state.mkdir(parents=True, exist_ok=True)
    git(state, "clone", "-q", args.clone_from or config["public"]["remote"], "site-clone")
    say(head_guard(clone, config))
    with timed("site"):
        site = build_site(repo, config, args, state, clone, examples_root(clone, config) if wants_examples(config, args) else None)
    push_pages(config, args, state, site)
    say(f"SITE ONLY {'DRY RUN ' if args.dry_run else ''}OK {config['public']['title']} {args.version}")
