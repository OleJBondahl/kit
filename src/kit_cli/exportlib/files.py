"""Steps 0 and 1: the head guard and the allow-listed copy of REPO into a clone of the public repo."""

from __future__ import annotations

import fnmatch
import io
import shutil
import subprocess
import tarfile
import tomllib
from typing import TYPE_CHECKING

from kit_cli.exportlib.common import git, refusal, say, stop, trailer_key

if TYPE_CHECKING:
    import argparse
    from pathlib import Path


def in_allow_reach(path: str, allow: dict) -> bool:
    """A root file, or a path in an allowed dir or file: what this export can ever produce."""
    if "/" not in path:
        return bool(allow.get("root_files", False))
    return path in allow.get("files", []) or any(path.startswith(d + "/") for d in allow["dirs"])


def is_exported(path: str, config: dict) -> bool:
    """The allow-list rule: a root file, an allowed dir or file, minus every exclusion."""
    exclude = config.get("exclude", {})
    name = path.rsplit("/", 1)[-1]
    if name in exclude.get("basenames", []):
        return False
    if path in {e["path"] for e in exclude.get("files", [])}:
        return False
    if any(fnmatch.fnmatchcase(path, g) for g in exclude.get("globs", [])):
        return False
    return in_allow_reach(path, config["allow"])


def has_head(clone: Path) -> bool:
    """False in a clone of an empty public repo (HEAD is unborn)."""
    probe = subprocess.run(["git", "-C", str(clone), "rev-parse", "--verify", "-q", "HEAD"], capture_output=True, check=False)
    return probe.returncode == 0


def head_guard(clone: Path, config: dict) -> str:
    """Main's head is the root commit or an export commit, so no merged change is lost."""
    key = trailer_key(config)
    if key is None:
        return "step 0: head guard skipped ([public] trailer is not set)"
    if not has_head(clone):
        return "step 0: head guard skipped (the public repo has no main yet)"
    branch = git(clone, "symbolic-ref", "--short", "HEAD").strip()
    if branch != "main":
        stop(10, f"the public repo's default branch is {branch!r}, not main (step 4 pushes it)")
    head = git(clone, "rev-parse", "HEAD").strip()
    parents = git(clone, "rev-list", "--parents", "-n", "1", head).split()[1:]
    trailer = git(clone, "log", "-1", f"--format=%(trailers:key={key},valueonly,separator=%x2C )", head).strip()
    subject = git(clone, "log", "-1", "--format=%h %s", head).strip()
    if not parents:
        return f"step 0: head guard OK: main head {subject} is the root commit"
    if trailer:
        return f"step 0: head guard OK: main head {subject} is an export ({key}: {trailer})"
    raise refusal(
        16,
        f"head guard: public main head {subject} is neither the root commit nor an export commit (no {key}: trailer); "
        "a change merged on GitHub would be lost. Carry it into the private repo first; nothing was exported.",
    )


def folders(config: dict) -> tuple[str, list[str]]:
    """This export's folder ("" for the root) and the other exports' folders (root only)."""
    prefix = config["public"].get("prefix", "").strip("/")
    others = [o.strip("/") for o in config["public"].get("others", [])]
    if prefix and others:
        stop(10, '[public] others is for the root export (prefix "") only')
    return prefix, others


def tag_name(config: dict, version: str) -> str | None:
    """The public tag: `[public] tag` with {version}; "v{version}" for a config with no prefix."""
    public = config["public"]
    pattern = public.get("tag", None if "prefix" in public else "v{version}")
    return pattern.replace("{version}", version) if pattern else None


def export_files(repo: Path, ref: str, config: dict) -> tuple[dict[str, bytes], list[str]]:
    """The allow-listed tracked files at REF and which are executable, from `git archive` (REPO is never touched)."""
    raw = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", ref], capture_output=True, check=False)
    if raw.returncode != 0:
        stop(11, f"git archive {ref}: {raw.stderr.decode(errors='replace').strip()}")
    files: dict[str, bytes] = {}
    executable: list[str] = []
    with tarfile.open(fileobj=io.BytesIO(raw.stdout)) as tar:
        for member in tar:
            if member.isfile() and is_exported(member.name, config):
                extracted = tar.extractfile(member)
                if extracted is not None:
                    files[member.name] = extracted.read()
                    if member.mode & 0o111:
                        executable.append(member.name)
    return files, executable


def clear(folder: Path, keep: set[Path]) -> None:
    """Delete everything in FOLDER except .git and the KEEP folders (recursing toward them)."""
    for child in folder.iterdir():
        if child.name == ".git" or child in keep:
            continue
        if any(child in k.parents for k in keep):
            clear(child, keep)
        elif child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


def replace_tree(base: Path, files: dict[str, bytes], keep: set[Path] | None = None) -> None:
    base.mkdir(parents=True, exist_ok=True)
    clear(base, keep or set())
    for rel, data in files.items():
        target = base / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def tree_entries(clone: Path, treeish: str) -> dict[str, str]:
    """Every path in TREEISH, trees included, mapped to its "mode type sha"."""
    out = git(clone, "ls-tree", "-r", "-t", "-z", treeish)
    return {parts[1]: parts[0] for e in out.split("\0") if e for parts in [e.split("\t", 1)]}


def inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + "/")


def guarded(path: str, prefix: str, others: list[str]) -> bool:
    """A path another export owns: inside an `others` folder; for a prefixed export also outside the prefix."""
    return any(inside(path, o) for o in others) or (bool(prefix) and not inside(path, prefix))


def root_owned(root_config: Path | None, prefix: str) -> list[str]:
    """The paths under PREFIX that the root export's allow-list exports (its dirs and files)."""
    if root_config is None:
        stop(
            10,
            "a prefixed export needs --root-config PATH (the root export's public.toml, e.g. "
            "`git -C <root repo> show v<version>:public.toml > FILE`); it names the paths under "
            f"{prefix}/ the root export owns, which this export must not delete",
        )
    try:
        allow = tomllib.loads(root_config.read_text(encoding="utf-8"))["allow"]
        listed = [*allow.get("dirs", []), *allow.get("files", [])]
    except (OSError, KeyError, tomllib.TOMLDecodeError) as error:
        stop(10, f"--root-config {root_config} is unreadable or has no [allow] table ({error!r}); pass the root export's public.toml")
    return sorted(o for o in (x.strip("/") for x in listed) if o.startswith(prefix + "/"))


def shown_folders(trees: set[str], prefix: str, others: list[str]) -> list[str]:
    """The other exports' folders: the root's `others`, or every folder beside the prefix path."""
    if not prefix:
        return others
    parts = prefix.split("/")
    path_to = {"/".join(parts[:i]) for i in range(len(parts))}
    return sorted(t for t in trees if t.rpartition("/")[0] in path_to and t not in path_to | {prefix})


def check_folders(config: dict, before: dict[str, str], after: dict[str, str], prefix: str, others: list[str]) -> str:
    """Refuse a change outside this export's folder; return the tree-hash report."""
    blobs = [{p: m for p, m in d.items() if " tree " not in m} for d in (before, after)]
    changed = [p for p in sorted(blobs[0].keys() | blobs[1].keys()) if guarded(p, prefix, others) and blobs[0].get(p) != blobs[1].get(p)]
    if not prefix:
        changed += [p for p in sorted(blobs[0].keys() - blobs[1].keys()) if not guarded(p, prefix, others) and not in_allow_reach(p, config["allow"])]
    shown = shown_folders({p for p, m in before.items() if " tree " in m}, prefix, others)
    report = [f"step 1: tree {f}: {before.get(f, '- - absent').split()[2]} before, {after.get(f, '- - absent').split()[2]} after" for f in shown]
    if changed:
        stop(
            11,
            f"this export (folder {prefix or '<root>'}) would change {len(changed)} path(s) it does not own (listed below); "
            "nothing was committed. A root export names the other exports' folders in [public] others.\n" + "\n".join([*report, *changed[:20]]),
        )
    kept = sum(1 for p in blobs[0] if guarded(p, prefix, others))
    return "\n".join([*report, f"step 1: ownership check: {kept} file(s) of other exports unchanged"])


def step1(repo: Path, config: dict, args: argparse.Namespace, state: Path) -> Path:
    clone = state / "clone"
    if clone.exists():
        shutil.rmtree(clone)
    source = args.clone_from or config["public"]["remote"]
    state.mkdir(parents=True, exist_ok=True)
    git(state, "clone", "-q", source, "clone")
    say(head_guard(clone, config))
    ref = args.ref or ("HEAD" if args.dry_run else f"v{args.version}")
    files, executable = export_files(repo, ref, config)
    if not files:
        stop(11, f"nothing is allow-listed at {ref}")
    prefix, others = folders(config)
    if prefix:
        others = root_owned(getattr(args, "root_config", None), prefix)
    before = tree_entries(clone, "HEAD") if has_head(clone) else {}
    replace_tree(clone / prefix, files, {clone / o for o in others})
    for rel in executable:
        (clone / prefix / rel).chmod(0o755)
    git(clone, "add", "-A")
    if executable:  # the index bit too: a checkout with core.filemode off ignores chmod
        git(clone / prefix, "update-index", "--chmod=+x", "--", *executable)
    after = tree_entries(clone, git(clone, "write-tree").strip())
    report = check_folders(config, before, after, prefix, others)
    staged = {p for p, m in after.items() if " tree " not in m and not guarded(p, prefix, others)}
    lost = sorted({f"{prefix}/{r}" if prefix else r for r in files} ^ staged)
    if lost:
        stop(11, f"{len(lost)} path(s) differ between the export and the staged tree (a public .gitignore?): {lost[:10]}")
    say(f"step 1: {len(files)} files exported from {ref} into {clone / prefix}\n{report}")
    return clone
