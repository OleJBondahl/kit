"""A throwaway landing world for the `kit land` tests: a bare origin, a primary clone and rider worktrees.

The gate is `sh -c 'echo gate >> MARK; test ! -e BAD'`: a rider breaks it by adding a file named BAD.
MARK counts the gate runs. A fake `just` on PATH answers the pre-gate: it appends its arguments to
`pregate-ran`, prints `pregate-out` and exits with the number in `pregate-code`.
"""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING, NamedTuple

from kit_cli import cli
from kit_cli.config import Context

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


STATE = ".st"
PRE_GATE = "just pre-gates origin/main"
IDENTITY = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


class Done(NamedTuple):
    returncode: int
    stdout: str


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


class Env:
    def __init__(self, root: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.root = root
        self.capsys = capsys
        self.origin = root / "origin.git"
        self.primary = root / "primary"
        self.mark = root / "gate-runs"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.primary)], check=True, capture_output=True)
        git(self.primary, "checkout", "-q", "-b", "main")
        (self.primary / ".gitignore").write_text(f"{STATE}/\n")
        (self.primary / "shared.txt").write_text("base\n")
        (self.primary / ".kit.toml").write_text(self.config())
        self.commit(self.primary, ".gitignore", "shared.txt", ".kit.toml", msg="base")
        git(self.primary, "push", "-q", "-u", "origin", "main")
        self.bin = root / "bin"
        self.bin.mkdir()
        shim = self.bin / "just"
        shim.write_text(
            f'#!/bin/sh\n[ "$1" = pre-gates ] || exit 99\necho "$@" >> {self.pre_ran}\n'
            f'echo "${{KIT_LAND_CLAIM-unset}}" >> {root}/pregate-env\ncat {root}/pregate-out 2>/dev/null\n'
            f"exit $(cat {root}/pregate-code 2>/dev/null || echo 0)\n"
        )
        shim.chmod(0o755)

    @staticmethod
    def config(pre_gate: str | None = PRE_GATE, extra: str = "") -> str:
        head = f'state_dir = "{STATE}"\n{extra}'
        return head + (f'[land]\npre_gate = "{pre_gate}"\n' if pre_gate else "")

    def set_config(self, text: str) -> None:
        """Commit and push a new `.kit.toml` on main."""
        (self.primary / ".kit.toml").write_text(text)
        self.commit(self.primary, ".kit.toml", msg="config")
        git(self.primary, "push", "-q", "origin", "main")

    @property
    def pre_ran(self) -> Path:
        return self.root / "pregate-ran"

    def pre_gate(self, code: int = 0, out: str = "") -> None:
        (self.root / "pregate-code").write_text(str(code))
        (self.root / "pregate-out").write_text(out)

    def pre_gate_runs(self) -> int:
        return len(self.pre_ran.read_text().splitlines()) if self.pre_ran.exists() else 0

    @property
    def gate(self) -> str:
        return f"sh -c 'echo gate >> {self.mark}; test ! -e BAD'"

    def commit(self, repo: Path, *paths: str, msg: str) -> None:
        git(repo, "add", *paths)
        git(repo, "commit", "-q", "-m", msg)

    def rider(self, name: str, files: dict[str, str]) -> Path:
        wt = self.root / "wt" / name
        git(self.primary, "worktree", "add", "-q", "-b", f"r/{name}", str(wt), "main")
        for path, text in files.items():
            (wt / path).parent.mkdir(exist_ok=True)
            (wt / path).write_text(text)
        self.commit(wt, *files, msg=f"rider {name}")
        (wt / STATE).mkdir()
        (wt / STATE / "note.txt").write_text(name)
        return wt

    def other_push(self, files: dict[str, str]) -> None:
        """Another clone pushes FILES to main, so BASE moves."""
        other = self.root / "other"
        if not other.exists():
            subprocess.run(["git", "clone", "-q", str(self.origin), str(other)], check=True, capture_output=True)
        for path, text in files.items():
            (other / path).parent.mkdir(exist_ok=True)
            (other / path).write_text(text)
        self.commit(other, *files, msg="other")
        git(other, "push", "-q", "origin", "main")

    def kit(self, *args: str, cwd: Path | None = None) -> Done:
        self.capsys.readouterr()
        code = cli.main(list(args), ctx=Context(cwd=cwd or self.primary))
        seen = self.capsys.readouterr()
        return Done(code, seen.out + seen.err)

    def land(
        self,
        *branches: str,
        extra: tuple[str, ...] = (),
        pre_gates: tuple[str, ...] = (),
        gate: bool = True,
    ) -> Done:
        argv = ["land", "run", "--base", "main"]
        if gate:
            argv += ["--gate", self.gate]
        for pre in pre_gates:
            argv += ["--pre-gate", pre]
        return self.kit(*argv, *extra, *branches, str(self.root / "land.log"))

    def origin_files(self) -> set[str]:
        return set(git(self.origin, "ls-tree", "--name-only", "main").split())

    def gate_runs(self) -> int:
        return len(self.mark.read_text().split()) if self.mark.exists() else 0

    def branches(self) -> set[str]:
        return set(git(self.primary, "branch", "--format=%(refname:short)").split())


def make_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Env:
    for key, value in IDENTITY.items():
        monkeypatch.setenv(key, value)
    world = Env(tmp_path, capsys)
    monkeypatch.setenv("PATH", f"{world.bin}{os.pathsep}{os.environ['PATH']}")
    return world
