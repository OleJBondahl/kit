# Release notes

## 0.7.3

- `kit proc stop --tree` no longer refuses the whole call over a process on its way out: the roots check skips a PID that is exiting and has already released its working directory. An unreadable working directory of any other live PID is still refused.
- In a repository with `wt.push = true`, `kit wt retire` now also deletes a proven-landed, unmoved branch on origin without `--remote` (never with `--discard`).

## 0.7.2

- `kit usage` prices `claude-opus-5-6` and `claude-sonnet-5-6` (published prices read 2026-12-21).

## 0.7.1

- `kit proc stop` skips a PID that exits between the listing and the checks, and counts a live PID of another user as alive.

## 0.7.0

- `[dash] port` in `.kit.toml` fixes the port of `kit dash` (a whole number 1-65535; `--port` still wins; a taken configured port is refused).
- `kit dash --install`, `--uninstall` and `--dry-run` manage a systemd user unit `kit-dash-REPO.service` that runs `kit dash` from the primary checkout.

## 0.6.3

- `kit wt retire NAME --discard --reason TEXT` keeps an unlanded branch (bundle, archive ref, log line), then removes the worktree and the local branch; origin's branch goes only with `--remote`. Live and dirty checks are unchanged; without a reason the refusal names the fix.

## 0.6.2

- `kit land run`: every printed line leads with the wall-clock time (HH:MM:SS), so each step's duration can be read.
- A batch whose other riders dropped out gates its lone surviving rider in the batch, once; a red lone rider is not gated a second time alone.
- `GATE skipped` names the base the recorded tree was gated on, when the record has one.

## 0.6.1

- `kit web render`: the profile lock is created atomically (two runs started together cannot both pass); a stale lock is taken over only if unchanged.
- Click texts take `::exact` (whole text) and `::last` (last match), e.g. `--click-once "Accessories::exact::last"`; the Harting recipe uses them.
- `--capture-json`: a rerun removes the `NNN-*.json` files an earlier run left in the `FILE-json` folder, and nothing else.

## 0.6.0

- `kit web render`: ordered steps `--click-once`, `--load-more` (until gone, bounded by `--max-clicks` and `--step-seconds`), `--press KEY` beside `--click`.
- `kit web render --capture-json PART`: saves the page's JSON responses whose URL contains PART, one numbered file each.
- `kit web render --urls LIST OUTDIR`: one URL at a time with `--delay` seconds between; a second concurrent render is refused (profile lock, exit 1).
- `docs/web-fetching.md`: a recipe for a maker article page with grouped, click-loaded JSON.

## 0.5.2

- `kit land run` writes a land claim file while its gate commands run, and gives them `KIT_LAND_CLAIM=<pid>`; a reader treats a dead pid or an old claim as stale.

## 0.5.1

- `kit usage plan` and `kit usage jobs` skip a cut-off or garbled transcript line instead of failing; one stderr line per file names it, the count skipped and the first line number. Exit stays 0 and `--json` stdout stays clean.

## 0.5.0

- `kit usage jobs`: one row per subagent job and workflow run (`--sessions` adds main sessions) with tokens, USD, wall time, tool calls and model and tool time shares; runs anywhere.
- `kit usage plan`: the plan % estimate from transcript tokens at API prices, calibrated by `--reading N`; `--json` for tools.

## 0.4.0

- `kit web`: the judge refuses an empty 200 response (exit 20).
- `kit web get`: after a urllib 401 or 403 it retries once through a `uvx --with curl_cffi==0.17.1` subprocess (180 s timeout, 200 MB body cap); GET only, never for `parts.search`.
- `kit web render`: the click loop no longer needs an exact match and stops when the page did not grow; new `--headless`.
- `docs/web-fetching.md`: a pacing rule; the "no disguised clients" and "no repeated retries" wording is removed.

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
