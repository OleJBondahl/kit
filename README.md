# kit

General session tools for git repositories, as one CLI: worktrees, ref queries, waiting on logs, process control,
state and scratch housekeeping, decision numbering, gate logs, workspace mirroring, landing, export, a deny-hook, a localhost dashboard (`kit dash`), token and cost usage from Claude Code transcripts (`kit usage jobs`, `kit usage plan`) and
web fetching ([guideline](docs/web-fetching.md)).

```
kit wt add box-fix
kit git show docs/ROADMAP.md
kit wait build.log 'DONE' --minutes 40
```

Install: `uv tool install kit-cli` (command `kit`). Project facts live in `.kit.toml`; machine facts in `~/.config/kit/config.toml`.
See `design.md`. MIT licence.
