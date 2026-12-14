# Getting information from the web

For agents that need datasheets, catalogs, drawings or product data.

## Order of work

1. **Look first.** Search the project you work in. A `*.source.json` beside a file says where and when it was fetched.
2. **Find the address** with web search. Prefer the maker's own document, then a distributor's copy of it.
3. **A part number:** `kit web part NUMBER` gives maker, key data and datasheet links as JSON.
4. **A file or plain page:** `kit web get URL FILE`. On a 401 or 403 it retries once with a browser-like client (a `uvx` start, about a second).
5. **A JavaScript page** (empty text, "Load more"): `kit web render URL page.txt --click "Load more"`.
6. **Still refused:** try another copy. Then ask the user for a manual download, naming the address, the file and why.

## Rules

- **Keep what you fetch** where the work it serves keeps its sources. Save the file itself, not only your summary and a link.
- **Pace yourself.** `get` makes one retry per URL, with a browser-like client, only after a 401 or 403. No bursts: do not loop over
  many addresses of one site. A site that refuses the retry is left for the day; try another copy, or ask for a manual download.
  Never automate a site whose terms ban automation, or a service where the user holds an account that does, and never a CAD-model
  hub with such terms (for example CADENAS PARTcommunity). No captcha solving; a person may answer a check in the `render` window.
- **Check what you got:** the maker, part number and revision on the document match what you asked for.
- **Say what you could not get.** "Not found" and "refused" are different answers; report which, and never fill a gap from memory.
- **Be sparing:** `render` opens a window on the user's screen (`--headless` opens none, and some sites refuse that), and the APIs have daily limits.
- **Reading PDFs:** convert them to text first (a document converter, or `pdftotext -layout`); do not read raw PDF bytes.
- **API terms:** an API answer is for the task at hand. Do not collect API answers into a database.

## Exit codes

20 refused (or not what was asked for), 21 not found, 22 unreachable. The message says what to try next.

## Setup, once per machine

- Keys, in `~/.config/kit/config.toml`:

  ```toml
  [web]
  mouser_key = "..."      # mouser.com, API Hub, Search API
  digikey_id = "..."      # developer.digikey.com, a production app with Product Information v4
  digikey_secret = "..."
  ```

- Browser, for `render`: `uvx --from playwright==1.66.0 playwright install chromium`. It needs a display.

## What gets through (tried 2026-12-11, can change any day)

A visible window loaded some supplier sites that refused a headless one, and several large distributors refused both.

2026-12-14: one browser-like retry passed a client-only block (one maker site) that urllib did not; an IP block passes nothing.
