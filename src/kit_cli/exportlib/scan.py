"""Step 2: the names scan and gitleaks over a staged tree."""

from __future__ import annotations

import fnmatch
import json
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

from kit_cli.exportlib.common import git, refusal, run, say, stop

if TYPE_CHECKING:
    import argparse


def allowed(rel: str, hit: str, entries: list[dict]) -> bool:
    return any(fnmatch.fnmatch(rel, e["path"]) and (not e.get("pattern") or re.search(e["pattern"], hit)) for e in entries)


def names_tool_hits(repo: Path, config: dict, clone: Path, args: argparse.Namespace) -> list[str]:
    """Run the names tool over the staged clone; its output is masked. Not run when no command is configured."""
    template = args.names_tool or config.get("scan", {}).get("names_command")
    if template is not None and not template.strip():
        stop(12, "the names scan is set but empty; give the command or remove the key")
    if template is None:
        say("step 2: names scan skipped ([scan] names_command is not set)")
        return []
    cmd = [part.replace("{path}", str(clone)) for part in shlex.split(template)]
    try:
        result = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, check=False)
    except OSError as error:
        stop(12, f"the names tool could not run: {error}")
    if result.returncode == 0:
        return []
    if not any((repo / p).is_file() for p in cmd if p.endswith(".py")):
        stop(12, f"the names tool is missing: {cmd}")
    hit_lines = [ln for ln in result.stdout.splitlines() if "<consumer name #" in ln]
    return hit_lines or [f"names tool exit {result.returncode}: {result.stderr.strip()[:300]}"]


def find_gitleaks(repo: Path, config: dict, state_name: str) -> str:
    """`[scan] gitleaks` then `<state dir>/tools/`, each under REPO and under the primary checkout; never PATH."""
    configured = config.get("scan", {}).get("gitleaks")
    common = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir", code=12).strip())
    tried = []
    for base in (repo, common.parent):
        names = [configured] if configured else []
        names += [f"{state_name}/tools/{n}" for n in ("gitleaks", "gitleaks.exe")]
        for name in names:
            candidate = (base / name).resolve()
            tried.append(str(candidate))
            if candidate.is_file():
                return str(candidate)
    raise refusal(12, f"gitleaks not found; tried {tried}. Set [scan] gitleaks in public.toml to the binary's path")


def gitleaks_hits(repo: Path, config: dict, clone: Path, state: Path, args: argparse.Namespace) -> list[str]:
    report = state / "gitleaks.json"
    report.unlink(missing_ok=True)
    cmd = [find_gitleaks(repo, config, args.state_name), "dir", str(clone), "--redact", "--no-banner", "-r", str(report)]
    code = run(cmd, state, log=state / "gitleaks.log")
    if code not in (0, 1):
        stop(12, f"gitleaks failed (exit {code}); see {state / 'gitleaks.log'}")
    if not report.is_file():
        return []
    entries = config.get("scan", {}).get("allow", [])
    hits = []
    for finding in json.loads(report.read_text(encoding="utf-8") or "[]"):
        rel = Path(finding["File"]).resolve().relative_to(clone.resolve()).as_posix()
        if not allowed(rel, finding["RuleID"], entries):
            hits.append(f"{rel}:{finding['StartLine']}: secret ({finding['RuleID']})")
    return hits


def exported_files(clone: Path) -> dict[str, bytes]:
    """The clone's working tree, read back, so the scan sees exactly what is committed."""
    return {p.relative_to(clone).as_posix(): p.read_bytes() for p in clone.rglob("*") if p.is_file() and ".git" not in p.relative_to(clone).parts}


def scan_tree(repo: Path, config: dict, clone: Path, args: argparse.Namespace, state: Path) -> None:
    hits = names_tool_hits(repo, config, clone, args)
    hits += gitleaks_hits(repo, config, clone, state, args)
    if hits:
        sys.stderr.write("\n".join(hits) + "\n")
        stop(12, f"{len(hits)} scan hit(s); nothing was published")
    say(f"step 2: scan clean ({len(exported_files(clone))} files)")


def release_files(repo: Path, config: dict, args: argparse.Namespace, state: Path, folder: Path) -> list[Path]:
    """The files `[public] release_files` (globs in FOLDER) attaches to the release, scanned with archives unpacked."""
    patterns = config["public"].get("release_files", [])
    if not patterns:
        return []
    if args.dry_run and args.skip_ci:
        say("step 4: release files not checked (--skip-ci builds none)")
        return []
    staged = state / "release-scan"
    if staged.exists():
        shutil.rmtree(staged)
    found: list[Path] = []
    for pattern in patterns:
        matches = sorted(p for p in folder.glob(pattern) if p.is_file())
        if not matches:
            stop(14, f"release_files {pattern!r} matches no file in {folder}; the ci command must build it")
        found += matches
    for path in found:
        target = staged / path.relative_to(folder)
        target.parent.mkdir(parents=True, exist_ok=True)
        if zipfile.is_zipfile(path):
            shutil.unpack_archive(path, target, "zip")
        elif tarfile.is_tarfile(path):
            shutil.unpack_archive(path, target, "tar", filter="data")
        else:
            shutil.copyfile(path, target)
    scan_tree(repo, config, staged, args, state)
    return found
