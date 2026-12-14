# Release notes

## 0.3.1

- `kit dash`: a `[[dash.panels]]` row may set `format = "md"` to render its output as Markdown (headings, pipe tables, bullets, fences, code, bold); `format` is `"text"` or `"md"`.

## 0.3.0

- `kit dash`: a localhost dashboard of the repo (worktrees, origin/main log, state log, project panels from `.kit.toml [dash]`); first free port from 8765, run-anywhere (no pin re-exec), refreshes every few minutes; refuses a foreign Host header.

## 0.2.0

- `kit web get|render|part`: fetch files, JavaScript pages and distributor part data; guideline in `docs/web-fetching.md`. New exit codes 20, 21, 22.

## 0.1.2

- 0.1.1: do not use: `sync restore --root` could write into the live memory folders; upgrade to 0.1.2.
- `kit sync`: every documented `[sync]` key is accepted in `.kit.toml`; one table feeds validation and `--help`.
- `kit sync restore` re-slugs auto-memory from the slug the backup records (`sync-manifest.json`); an old backup without one is refused unless `backup_slug` is set.
- `kit sync`: restore replaces existing links, so a second restore succeeds; push skips links that point outside the clone and names them.
- `kit sync`: a listed clone with no `.kit.toml` is refused by name; the fix is to add `.kit.toml` with `state_dir`.
- Pinned re-exec fetches the public git tag (`uvx --from git+https://github.com/OleJBondahl/kit@vX.Y.Z`); `kit pin set` never re-execs.
- `kit decision next`: `decision.also` is resolved against the primary checkout, so it works in a linked worktree.
