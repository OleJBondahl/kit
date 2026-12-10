# kit: design

kit is a set of general session tools for git repositories, one CLI: `kit <noun> <verb>`. Distribution `kit-cli`, import
package `kit_cli`, command `kit`. Standard library only at runtime; MIT licence.

## Library rules (KP1)

- kit mentions no repository, consumer, employer or person, no absolute home path and no cloud project, account, bucket or zone.
  A project fact arrives through `.kit.toml`; a machine fact through `~/.config/kit/config.toml`. Tests use invented names.
- No text from a paid standard.
- `just guards` scans every tracked file for the built-in home-path pattern and for the lists in the machine config
  (`[guards] names = [...]`, `patterns = [...]`). The lists are never in this repository. A test plants a listed name and the scan reds.
- One verb per job, flags as modifiers. Every verb has `--help`, a refusal test, and refuses a NAME that starts with "-" (exit 2).
- A key exists in `.kit.toml` only when its value differs between repos or is a project command. The rest is a constant or derived.
- kit imports no project code, and no project imports kit. The surface is the CLI: verbs, exit codes and `--json`.
- No new runtime dependency. Optional extras (`kit-cli[pdf]`) are named when they exist.

## Config

`.kit.toml` at the git toplevel. Keys: `kit` (the pin), `state_dir`, `gate` (a command, or a list run in order, stopping at the
first failure; `{log}` is substituted), `land` (`pre_gate`, `regen`, `golden`, `root_lines`), `wt` (`live`, `branch`, `proof`),
`ci` (`gates`), `decision` (`dir`, `also`), `sync` (`true`, or a table with `keep`), `hook` (`verbs`), `map` (`roots`). An unknown key is refused.

`~/.config/kit/config.toml` (or `$XDG_CONFIG_HOME/kit/config.toml`): per-user values: `[guards]`, `[sync]`, `repos` (the pin list).

A repo without `.kit.toml` gets exit 2 naming the file from every verb that needs state. These run anywhere: `git show`,
`git contains`, `wait`, `proc stop`, `hook deny`, `wt retire --branch`.

## Exit codes

| code | meaning |
|---|---|
| 0 | done |
| 1 | refused by a guard (dirty tree, wrong branch, unmerged work, a gate failed) |
| 2 | usage error, missing config or an unknown key, a NAME starting with "-" |
| 3 | `wt sync` / `wt pick` stopped on a conflict (the files are listed) |
| 7, 8, 11, 12 | `land run`: see the land table below |
| 75, 77, 78 | a check did not run (not red); a caller reruns once on 75 or 77 |

`kit land run` table: filled in by the verb (design.md section "Land").
