# kit: design

kit is a set of general session tools for git repositories, one CLI: `kit <noun> <verb>`. Distribution `kit-cli`, import
package `kit_cli`, command `kit`. Standard library only at runtime; MIT licence.

## Library rules (KP1)

- kit mentions no repository, consumer, employer or person, no absolute home path and no cloud project, account, bucket or zone.
  A project fact arrives through `.kit.toml`; a machine fact through `~/.config/kit/config.toml`. Tests use invented names.
- No text from a paid standard.
- `just guards` scans every tracked file and every commit message (`git log --all`) for the built-in patterns (home path, ruling id,
  state folder path, designer file name) and for the lists in the machine config (`[guards] names = [...]`, `patterns = [...]`).
  The lists are never in this repository. Tests plant a listed name, a ruling id and a designer name, and the scan reds.
- One verb per job, flags as modifiers. Every verb has `--help`, a refusal test, and refuses a NAME that starts with "-" (exit 2).
- A key exists in `.kit.toml` only when its value differs between repos or is a project command. The rest is a constant or derived.
- kit imports no project code, and no project imports kit. The surface is the CLI: verbs, exit codes and `--json`.
- No new runtime dependency. Optional extras (`kit-cli[pdf]`) are named when they exist.

## Config

`.kit.toml` at the git toplevel. Keys: `kit` (the pin), `state_dir`, `gate` (a command, or a list run in order, stopping at the
first failure; `{log}` is substituted), `land` (`pre_gate`, `regen`, `golden`), `wt` (`live`, `branch`, `proof`, `push`),
`ci` (`gates`), `decision` (`dir`, `also`), `sync` (`true`, or a table with `keep`), `hook` (`verbs`), `map` (`roots`), `dash` (`panels`, `port`). An unknown key, top-level or inside a table, is refused.

`~/.config/kit/config.toml` (or `$XDG_CONFIG_HOME/kit/config.toml`): per-user values: `[guards]`, `[sync]`, `repos` (the pin list).

A repo without `.kit.toml` gets exit 2 naming the file from every verb that needs state. These run anywhere: `git show`,
`git contains`, `wait`, `proc stop`, `hook deny`, `wt retire --branch`, `dash`, `usage jobs`.

## Exit codes

| code | meaning |
|---|---|
| 0 | done |
| 1 | refused by a guard (dirty tree, wrong branch, unmerged work, a gate failed) |
| 2 | usage error, missing config or an unknown key, a NAME starting with "-" |
| 3 | `wt sync` / `wt pick` stopped on a conflict (the files are listed) |
| 7, 8, 11, 12 | `land run`: see the land table below |
| 20, 21, 22 | `web`: the site refused or sent something else; not found; unreachable or failed |
| 75, 77, 78 | a check did not run (not red); a caller reruns once on 75 or 77 |


## Land

`kit land run [--base B] BRANCH... LOG`: gate, pre-gate, regen and golden are all optional and come from `.kit.toml`
(`gate`, `land.pre_gate`, `land.regen`, `land.golden`). A gate that prints `CLOUD-RUN:` lines is judged on the
last one. `{log}` in a gate command is substituted.

| code | meaning |
|---|---|
| 0 | landed (every rider, for a batch) |
| 1 | refused: linked worktree, no worktree on BRANCH, dirty worktree, `--no-gate` on a merge or batch |
| 2 | usage or config error (no `.kit.toml`, no gate, a NAME starting with "-") |
| 3 | merge conflict left in progress, or a failed regen or resolve |
| 4 | gate red |
| 5 | BASE moved during the gate: rerun |
| 6 | BRANCH not contained in origin/BASE after the push: worktree kept |
| 7 | gate or pre-gate did not run (75, 77 or 78, or a cloud gate printed no verdict): nothing pushed |
| 8 | batch: a rider is left for a later landing |
| 9 | a git command failed |
| 10 | pre-gate refused |
| 11 | an empty or marker commit in the landing range |
| 12 | `--pre-gate` differs from the configured `land.pre_gate` |

`kit land run` never returns 75, 77 or 78 itself; it maps them to 7.

While the gate commands run, `kit land run` holds a claim: the file `<primary>/<state_dir>/land-claims/<pid>.json` (`<pid>` is the `kit land` process id) holding `{"pid": <int>, "started_at": "<ISO-8601 UTC>"}`, removed after the gate whatever its outcome, and every gate command gets `KIT_LAND_CLAIM=<pid>` in its environment. Pre-gates get neither, and a tree already recorded green writes no claim. A reader treats a dead pid or an old claim as stale.

`kit land drop [--base B] BATCH RIDER` (default B `origin/main`; run in a clean work worktree) rebuilds BATCH as the new branch
`BATCH-drop-RIDER` (`/` becomes `-`) without RIDER's --no-ff merge, replaying the later first-parent commits (merges with
--no-ff, others by cherry-pick), and prints the new branch name. It refuses (1) when BATCH has no --no-ff merge of RIDER, when a
later commit touches the rider's files, when the new branch exists, or when a replay fails without a conflict (aborted);
a conflict exits 3 and is left in progress.

## Keys by verb

- `wt`: `wt.branch` (template, `{area}` and `{name}`), `wt.live` (command, `{branch}`; exit 0 = live, retire refuses), `wt.proof` (command, `{branch}`, prints JSON with `landed_at` and `assembled_at`), `wt.push` (boolean).
  `wt add` pushes nothing by default; `--push` or `wt.push = true` pushes the new branch with upstream. `wt retire` writes `<state>/done/NAME`, `<state>/archive.git`, `<state>/archive/<day>/NAME.diff`; a remote branch is deleted with `--remote` and, in a repo with `wt.push = true`, also without it when origin/main contains it and it has not moved (else it stays and the output says so; never with `--discard`).
  `wt retire --branch REPO BRANCH` deletes BRANCH when it is an ancestor of origin/main (else main); in a repo with `.kit.toml` it first runs `wt.live` (exit 0 refuses) and also deletes a branch whose content is on origin/main (squash-landed) or that `wt.proof` shows landed, else it refuses naming the fix. The remote half takes the same proof. Without `.kit.toml`: ancestor only.
  `wt retire --branch REPO BRANCH --discard --reason TEXT [--remote]` also retires an unmerged branch (main, tags, `wt.live` rows and checked-out branches stay refused; the remote containment check is waived). It needs a `.kit.toml`. Before any delete it writes `<state>/archive/<day>/<BRANCH, / as ->.bundle`, the `archive.git` ref (so `wt restore-archive` works) and a line `day TAB branch TAB tip TAB reason` in `<state>/archive/log`, then prints the bundle path, the tip and the restore command. `--reason` is required for an unmerged branch and refused without `--discard` or in the NAME form; `--dry-run` writes nothing.
  `wt retire --dry-run` (NAME or `--branch`) prints the worktree, branch, archive store and remote delete it would act on and changes nothing; every refusal still applies.
  `wt restore-archive REPO BRANCH [DATE]` fetches the newest tip of BRANCH (or of DATE, `YYYYMMDD`) from `<state>/archive.git` into a new local branch BRANCH; it refuses (exit 1) when BRANCH exists or no archive is found.
- `land`: `pre_gate`, `regen`, `golden` for `land run`; `land drop` reads none.
- `decision`: `dir` (default `docs/decisions`), `also` (sibling repo paths). `ci`: `gates` (names for per-gate status, default empty).
- `sync`: opt-in by `sync = true` or a `[sync]` table; machine `[sync]` keys are listed in `kit sync push --help`; `keep` globs override skipping. `push` copies each clone's `state_dir` (read from that clone's own `.kit.toml`, else `.kit-state`) and its Claude auto-memory folder, `restore` brings both back, and the `skipped:` lines give every class left out with its reason.
- `hook`: `[hook.verbs]` maps a substring of a raw command to the text printed with the denial; kit names a kit verb only when `.kit.toml` exists.
- `map`: `roots` (default `["src"]`).
- `dash`: `port`, a whole number 1-65535 used as `--port N` when the flag is absent.
- `dash`: `panels`, an array of tables `{ title, run, every, format }` (`run` is a shell command run in the repo toplevel; `every` is optional seconds, default the page interval; `format` is `"text"` (default) or `"md"`).
- Export reads the exported repo's `public.toml`: `[public] trailer, release_exit_dir, examples_root`, `[scan] names_command, gitleaks`. An absent key skips the feature.
- `pin set VERSION [REPO...]` edits `kit = ` (creating `.kit.toml` when absent) and commits `kit-pin-VERSION`; any verb in a repo whose pin differs re-execs `uvx --from git+https://github.com/OleJBondahl/kit@vPIN kit` (the public tag; `pin_exec.PIN_SOURCE` is the one place to switch to PyPI) (guard `KIT_PINNED=1`; not for run-anywhere verbs and never for `pin set`).

## Web

`kit web get URL FILE`, `kit web render URL FILE [--click TEXT] [--wait S]`, `kit web part NUMBER` (JSON). They run anywhere,
without `.kit.toml`. The caller chooses FILE; kit keeps no store and no index. A saved file gets `FILE.source.json` (address,
date, method, sha256), and an existing FILE is kept unless `--force`. A block page or a non-PDF under a `.pdf` name is never
saved (exit 20). `get` names itself in its User-Agent, and after a 401 or 403 retries once, browser-like, for a GET only (never the `part` API calls that carry keys). `render` runs a pinned Playwright
through `uvx` in a visible window (or `--headless`) with its own profile beside the machine config; the `get` retry runs a pinned `curl_cffi` the same way (`uvx --with`), so kit gains no dependency. API keys come from
the machine config, `[web] mouser_key`, `digikey_id`, `digikey_secret`, and are never printed. See `docs/web-fetching.md`.

## Dash

`kit dash [--port N] [--every SECONDS] [--once]` serves a read-only dashboard on `127.0.0.1` (every 180 s) and runs without a pin re-exec. Without `--port` it takes the
first free port from 8765 (up to 50 tried, else exit 1), so one dashboard per repo can run at once; `--port N` uses exactly N and
exits 1 when it is taken. It prints `kit dash: REPO at http://localhost:PORT/`; the page title and heading lead with the repo name. `--once` prints the page to stdout and exits. `kit dash --install [--dry-run]` writes a systemd user unit `kit-dash-REPO.service` (absolute `kit` path, the primary checkout as working directory, `Restart=on-failure`) and runs `systemctl --user enable --now` on it; `--uninstall [--dry-run]` disables and deletes it; `--dry-run` prints and runs nothing. Built-in panels, with no config: worktrees (branch, last
commit, commits ahead of origin/main), the last 20 commits of origin/main, and the top 25 lines of the state file's log when it
exists. `[dash] port` in `.kit.toml` fixes the port as `--port` does (the flag wins); `[dash] panels` adds shell commands. A panel reruns when its last result is older than its interval; panels run one
after another, each under a 60 s timeout. A failing or timed-out panel (code 124) shows its exit code and stderr tail. Output that
is a JSON list of objects renders as a table, anything else as preformatted text; a panel with `format = "md"` renders its output as Markdown instead (headings, pipe tables, bullets, fences, `code`, bold; no links or raw HTML). All output is HTML-escaped. The page refreshes
itself with a meta tag at the same interval. Panel titles must be unique. Only `/` is served (other paths get 404) and only for a `localhost` or `127.0.0.1` Host header (else 403).

## Usage

`kit usage jobs [--since 24h] [--project NAME] [--sessions] [--json] [--root DIR]` reads the Claude Code transcripts under `--root` (default
`~/.claude/projects`) and prints one row per `subagents/agent-*.jsonl` (named by its `.meta.json`: `agentType`, `description`, `effort`) and
one per workflow run folder (`subagents/workflows/wf_*`, its agents summed, wall from the run record when there is one). `--sessions` adds
one row per top-level session file (its own tokens only). A job is in when its last line is within `--since`. `--project` is the label of
the project folder: the `~/code/<name>` part of its slug with a `-wt` worktree folded into its repo, else `other`. Columns: start, project,
parent session, type, description, model (most USD), effort (meta, else the most common `effort` of its lines), input, cache write, cache read,
output, USD, wall, tool calls, model% and tool%. `--json` gives a list of objects (start in ISO UTC, wall in seconds). Cost is priced once
per message id (a streamed message repeats; the max output counts) from `usage_prices.toml`, package data; an unknown model exits 1.
Time: a tool interval runs from the line holding a `tool_use` to the line holding its `tool_result`, a model interval from the previous user
line to an assistant line. Tool time is the union of the first set; model time is the union of both minus the tool time, so the shares add up to at most 100.
It runs anywhere.

`kit usage plan [--since 24h] [--reading N] [--json] [--state DIR] [--root DIR]` estimates the plan % from priced tokens of every project.
`--reading N` records the % read now as an anchor in `usage-anchors.toml`; k (plan % per USD) is the least-squares fit through the origin of
the pct step per USD between anchors (a falling pct is a weekly reset and is left out). Parsed rows are cached per file in `usage-cache.json`
(keyed on size and mtime). Both files live in `--state DIR`, default the repo's `state_dir`; in a linked worktree that is the worktree's own
folder, so a caller that wants one anchor file passes `--state`. `--json` prints `{k, k_source, plan_now, windows, rows}`: `plan_now` is
`{pct, anchor_pct, usd_since}` or null, `windows` is a list of `{label, usd, pts}` for `1h`, `6h`, `24h` and the `--since` text (a label can repeat), `rows` is `[epoch, project, usd]` per message.
A cut-off or garbled transcript line (a live file ends in one) is skipped; one stderr line per file, `skipped N unreadable line(s) in FILE (first at line L)`, says so, and the numbers use every readable line.
Exit codes: 2 for a bad `--since`, a NAME starting with "-" or no state directory; 1 for an unknown model or a missing transcripts folder.
