# kit: agent guide

kit is the owner's general session tools as one CLI (`kit <noun> <verb>`), public, MIT. Read `design.md` first; it binds.

- Gate: `just ci` (ruff, format check, ty, pytest with a 95 % coverage floor). Before a push: `just prepush` (ci plus the name scan).
- No repository, consumer, employer or person name, no home path and no cloud id in code, tests or docs. A project fact comes
  from `.kit.toml`, a machine fact from `~/.config/kit/config.toml`. Tests use invented names (`proj`, `acme`).
- Avoid even the substrings of listed names in code (`rg` over `src tests` for the machine list must be empty): use NamedTuple, not a frozen dataclass.
- One verb per job, flags as modifiers. Every verb has `--help` and a refusal test; a NAME starting with "-" exits 2.
- Exit codes: one table, in `design.md`. A new code needs a row and a test.
- Runtime is the standard library only; a new dependency needs the owner's yes.
- A check you add needs a test that proves it can fail.
- One GitHub workflow, `publish.yml`: a `vX.Y.Z` tag builds and publishes to PyPI by trusted publishing, as the sibling libraries do. No other workflow.
