"""`kit map show [QUERY] [--pkg NAME]`, `kit map refs FILE:LINE:COL` and `kit map callers NAME`: find a def, its uses and its callers.

`show` is stdlib `ast` only, so it runs on a broken tree. Its folders are `map.roots` in `.kit.toml` (default `["src"]`);
a surface list (`scripts/lean_surface.py`) and a rules table (`docs/rules.toml`) add their columns when the project has them.
`refs` and `callers` ask ty-find's `tyf` (pinned, run by uvx) about the workspace at the toplevel.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import re
import subprocess
import sys
import tomllib
from typing import TYPE_CHECKING

from kit_cli.cli import Verb, refuse_dash
from kit_cli.config import PROJECT_FILE
from kit_cli.errors import USAGE, KitError

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable
    from pathlib import Path

    from kit_cli.config import Context, Project

DEFAULT_ROOTS = ("src",)
TYFP = "ty-find==0.5.6"
CALLER_DEPTH = "5"

_DEF_TYPES = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
_Def = ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


def _surface_modules(root: Path) -> tuple[str, ...]:
    """The dotted surface module paths that `scripts/lean_surface.py` lists; none when the project has no such file."""
    path = root / "scripts" / "lean_surface.py"
    if not path.is_file():
        return ()
    spec = importlib.util.spec_from_file_location("lean_surface", path)
    if spec is None or spec.loader is None:
        message = f"map: cannot load {path}; restore that file"
        raise KitError(message)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return tuple(str(m) for m in module.surface_modules())


def _rule_homes(root: Path) -> dict[str, list[str]]:
    """Each `home` of `docs/rules.toml`, mapped to the ids of the rows that name it; none when the file is absent."""
    path = root / "docs" / "rules.toml"
    if not path.is_file():
        return {}
    rules = tomllib.loads(path.read_text(encoding="utf-8"))
    homes: dict[str, list[str]] = {}
    for row in rules.get("rule", []):
        if "home" in row:
            homes.setdefault(row["home"], []).append(row["id"])
    return homes


def _all_names(tree: ast.Module) -> set[str]:
    """The string names a module's literal `__all__` lists (a non-literal value adds none)."""
    names: set[str] = set()
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)) or node.value is None:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
            continue
        try:
            value = ast.literal_eval(node.value)
        except ValueError:
            continue
        names.update(item for item in value if isinstance(item, str))
    return names


def _arg(arg: ast.arg, default: ast.expr | None) -> str:
    text = arg.arg if arg.annotation is None else f"{arg.arg}: {ast.unparse(arg.annotation)}"
    return text if default is None else f"{text}=..."


def _params(args: ast.arguments) -> list[str]:
    positional = [*args.posonlyargs, *args.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults))
    defaults += list(args.defaults)
    out: list[str] = []
    for index, (arg, default) in enumerate(zip(positional, defaults, strict=True)):
        out.append(_arg(arg, default))
        if index == len(args.posonlyargs) - 1:
            out.append("/")
    if args.vararg is not None:
        out.append("*" + _arg(args.vararg, None))
    elif args.kwonlyargs:
        out.append("*")
    for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
        out.append(_arg(arg, default))
    if args.kwarg is not None:
        out.append("**" + _arg(args.kwarg, None))
    return out


def _signature(node: _Def) -> str:
    if isinstance(node, ast.ClassDef):
        return "(" + ", ".join(ast.unparse(base) for base in node.bases) + ")"
    returns = "" if node.returns is None else f" -> {ast.unparse(node.returns)}"
    return "(" + ", ".join(_params(node.args)) + ")" + returns


def _first_doc_line(node: _Def) -> str:
    doc = ast.get_docstring(node)
    if not doc or not doc.strip():
        return ""
    return doc.strip().splitlines()[0].replace("\t", " ")


def _defs(body: list[ast.stmt], prefix: str = "") -> list[tuple[str, _Def]]:
    """Module-level and class-level defs, with qualnames; a def inside a def is not listed."""
    found: list[tuple[str, _Def]] = []
    for node in body:
        if isinstance(node, _DEF_TYPES):
            qual = prefix + node.name
            found.append((qual, node))
            if isinstance(node, ast.ClassDef):
                found.extend(_defs(node.body, qual + "."))
    return found


def _dotted(file: Path, src: Path) -> str:
    parts = list(file.relative_to(src).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _parse_workspace(root: Path, roots: Iterable[str]) -> tuple[list[tuple[str, str, ast.Module]], list[str]]:
    """Each file under ROOTS as (path, dotted name, tree), and the warnings for the rest."""
    parsed: list[tuple[str, str, ast.Module]] = []
    warnings: list[str] = []
    for folder in roots:
        src = root / folder
        if not src.is_dir():
            warnings.append(f"map: map.roots folder {folder!r} is not a folder under the toplevel")
            continue
        for file in sorted(src.rglob("*.py")):
            rel = file.relative_to(root).as_posix()
            try:
                tree = ast.parse(file.read_text(encoding="utf-8"), filename=rel)
            except SyntaxError as err:
                warnings.append(f"map: skipped {rel} (line {err.lineno}: {err.msg}); fix that syntax to list its defs")
                continue
            parsed.append((rel, _dotted(file, src), tree))
    return parsed, warnings


def build_map(root: Path, roots: Iterable[str], surface: Iterable[str], query: str = "", pkg: str | None = None) -> tuple[list[str], list[str]]:
    """The map lines matching QUERY (a case-insensitive regex), and the warnings for the rest.

    A package is the first dotted part of a module name, its import name under a root.
    """
    try:
        pattern = re.compile(query, re.IGNORECASE)
    except re.error as err:
        message = f"map: QUERY {query!r} is not a regular expression ({err}); quote it as a regex"
        raise KitError(message) from err
    surface_set = set(surface)
    parsed, warnings = _parse_workspace(root, roots)
    surface_names: set[str] = set()
    for _rel, dotted, tree in parsed:
        if dotted in surface_set:
            surface_names |= _all_names(tree)
    homes = _rule_homes(root)
    packages = {dotted.partition(".")[0] for _rel, dotted, _tree in parsed}
    if pkg is not None and pkg not in packages:
        warnings.append(f"map: no package named {pkg!r} under map.roots; use an import name")
    found: list[tuple[str, int, str]] = []
    for rel, dotted, tree in parsed:
        if pkg is not None and dotted.partition(".")[0] != pkg:
            continue
        for qual, node in _defs(tree.body):
            doc = _first_doc_line(node)
            where = f"{rel}::{qual}"
            rows = ",".join(homes.get(where, []))
            if not (pattern.search(qual) or pattern.search(doc) or pattern.search(rows)):
                continue
            surface_flag = "S" if "." not in qual and qual in surface_names else "-"
            text = "\t".join([f"{rel}:{node.lineno}", qual, _signature(node), doc, surface_flag, rows or "-"])
            found.append((rel, node.lineno, text))
    found.sort(key=lambda item: (item[0], item[1]))
    return [text for _rel, _line, text in found], warnings


def _roots(project: Project) -> list[str]:
    roots = project.get("map.roots", list(DEFAULT_ROOTS))
    if not isinstance(roots, list) or not all(isinstance(folder, str) for folder in roots):
        message = f"{PROJECT_FILE}: map.roots must be a list of folder names"
        raise KitError(message, USAGE)
    return roots


def _setup_show(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("query", nargs="?", default="", help="case-insensitive regex over qualname, doc line, row ids")
    parser.add_argument("--pkg", default=None, help="limit to one package (import name) under map.roots")


def _show(namespace: argparse.Namespace, ctx: Context) -> int:
    top = ctx.toplevel()
    lines, warnings = build_map(top, _roots(ctx.project()), _surface_modules(top), namespace.query, namespace.pkg)
    for warning in warnings:
        sys.stderr.write(warning + "\n")
    sys.stdout.write("".join(line + "\n" for line in lines))
    return 0


def _tyf(ctx: Context, *args: str) -> subprocess.CompletedProcess[str]:
    """ty-find's `tyf` on the workspace at the toplevel, run by uvx with the project's `.venv/bin` first on PATH."""
    top = ctx.toplevel()
    path = os.pathsep.join([str(top / ".venv" / "bin"), ctx.env.get("PATH", "")])
    argv = ["uvx", "--from", TYFP, "tyf", "--workspace", str(top), *args]
    return subprocess.run(argv, cwd=top, env={**ctx.env, "PATH": path}, text=True, capture_output=True, check=False)


def _setup_refs(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("pos", metavar="FILE:LINE:COL", help="the position of the symbol in the workspace")


def _refs(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(namespace.pos)
    done = _tyf(ctx, "refs", namespace.pos, "-t")
    if done.returncode != 0:
        sys.stderr.write(done.stderr)
        return done.returncode
    sys.stdout.write(done.stdout)
    if any(line.startswith("No results found") for line in done.stdout.splitlines()):
        message = f"refs: no symbol at {namespace.pos}"
        raise KitError(message)
    return 0


def _setup_callers(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("name", metavar="NAME", help="the symbol's name; a name shared by several symbols lists them all")


def _callers(namespace: argparse.Namespace, ctx: Context) -> int:
    refuse_dash(namespace.name)
    done = _tyf(ctx, "calls", namespace.name, "--in", "--depth", CALLER_DEPTH)
    if done.returncode != 0:
        sys.stderr.write(done.stderr)
        return done.returncode
    sys.stdout.write(done.stdout)
    if not any(line and not line.startswith("No symbol found") for line in done.stdout.splitlines()):
        message = f"callers: no symbol named {namespace.name}"
        raise KitError(message)
    return 0


VERBS: dict[str, Verb] = {
    "show": Verb("the code map: one line per def and class under map.roots, filtered by QUERY", _setup_show, _show),
    "refs": Verb("the definition and every use of the symbol at FILE:LINE:COL, by ty-find", _setup_refs, _refs),
    "callers": Verb("the callers of NAME five levels deep, by ty-find", _setup_callers, _callers),
}
