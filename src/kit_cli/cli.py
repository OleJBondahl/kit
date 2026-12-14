"""`kit <noun> <verb> ARGS`: one dispatch layer. Every verb has `--help`; a NAME that starts with "-" is refused (exit 2)."""

from __future__ import annotations

import argparse
import importlib
import sys
from typing import TYPE_CHECKING, NamedTuple

from kit_cli import __version__, pin_exec
from kit_cli.config import Context
from kit_cli.errors import USAGE, KitError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

NOUNS = ("git", "wait", "proc", "scratch", "state", "wt", "decision", "ci", "sync", "land", "export", "hook", "map", "pin", "web", "dash", "usage")


class Verb(NamedTuple):
    summary: str
    setup: Callable[[argparse.ArgumentParser], None]
    run: Callable[[argparse.Namespace, Context], int]


def refuse_dash(*names: str) -> None:
    """A NAME that starts with "-" is an option typed wrong, never a name (L5)."""
    for name in names:
        if name.startswith("-"):
            raise KitError(f"{name!r} looks like an option, not a name; put names after `--` only when they are real", USAGE)


def registry() -> dict[str, dict[str, Verb]]:
    """Every noun whose module exists, with its verbs."""
    found: dict[str, dict[str, Verb]] = {}
    for noun in NOUNS:
        try:
            module = importlib.import_module(f"kit_cli.verbs.{noun}")
        except ModuleNotFoundError as error:
            if error.name != f"kit_cli.verbs.{noun}":
                raise
            continue
        found[noun] = module.VERBS
    return found


def _overview(nouns: dict[str, dict[str, Verb]]) -> str:
    lines = ["usage: kit <noun> <verb> [ARGS]; `kit <noun> <verb> --help` for a verb; `kit --version`", ""]
    lines.extend(f"  kit {noun} {name}".rstrip() + f": {verb.summary}" for noun, verbs in nouns.items() for name, verb in verbs.items())
    return "\n".join(lines) + "\n"


def parser_for(noun: str, name: str, verb: Verb) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"kit {noun} {name}".strip(), description=verb.summary)
    verb.setup(parser)
    return parser


def _route(noun: str, rest: list[str], nouns: dict[str, dict[str, Verb]]) -> tuple[Verb | None, int, list[str]]:
    """(verb, 0, its argv) to run, or (None, exit code, []) after printing help or a refusal.

    A noun with the verb "" is a bare command (`kit wait LOG PATTERN`): all of REST is its argv.
    """
    if noun not in nouns:
        sys.stderr.write(f"kit: unknown noun {noun!r}\n{_overview(nouns)}")
        return None, USAGE, []
    verbs = nouns[noun]
    if "" in verbs:
        return verbs[""], 0, rest
    if not rest or rest[0] in ("-h", "--help"):
        sys.stdout.write("".join(f"kit {noun} {name}: {verb.summary}\n" for name, verb in verbs.items()))
        return None, 0, []
    if rest[0] not in verbs:
        sys.stderr.write(f"kit {noun}: unknown verb {rest[0]!r}; the verbs are {', '.join(verbs)}\n")
        return None, USAGE, []
    return verbs[rest[0]], 0, rest[1:]


def verb_name(noun: str, name: str) -> str:
    return f"kit {noun} {name}".strip()


def main(argv: Sequence[str] | None = None, ctx: Context | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    where = ctx or Context()
    pinned = pin_exec.maybe_reexec(args, where.cwd, where.env)
    if pinned is not None:
        return pinned
    nouns = registry()
    if args[:1] == ["--version"]:
        sys.stdout.write(f"kit {__version__}\n")
        return 0
    if not args or args[0] in ("-h", "--help"):
        sys.stdout.write(_overview(nouns))
        return 0
    verb, code, verb_args = _route(args[0], args[1:], nouns)
    if verb is None:
        return code
    name = "" if "" in nouns[args[0]] else args[1]
    namespace = parser_for(args[0], name, verb).parse_args(verb_args)
    try:
        return verb.run(namespace, where)
    except KitError as error:
        sys.stderr.write(f"kit: {error}\n")
        return error.code


if __name__ == "__main__":
    sys.exit(main())
