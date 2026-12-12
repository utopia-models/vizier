# Eagle Live

**A live call copilot and teleprompter that any agent can drive over HTTP or MCP.**

Formerly **Vizier** (renamed to Eagle Live 2026-12, UTO-13289). For compatibility the repo path, the server file
`server/vizier.py`, the `VIZIER_*` variables, the `X-Vizier-*` headers and the Android id `com.utopia.vizier` keep the
old name; everything a user sees says Eagle Live.

Eagle Live is one always-on-top window, hidden from screen capture, for people who talk to clients, interviewers or a
camera. During a call it shows the live transcript (your side and theirs) and, on top, two or three short bullets you
can say next. Between calls the same window is a teleprompter: a script that scrolls under a reading line, with
presenter-clicker keys and an API an agent uses to follow you and move the script.

At its core Eagle Live is a display: it shows what is posted to its HTTP API. Your agent, a script or `curl` can do the
listening and the thinking, and post lines, bullets and scripts; every open window redraws at once. It also ships its
own media plane (one private LiveKit room per call, [below](#call-rooms-one-livekit-room-per-call)), a capture agent,
and speech-to-text and model providers you configure with **your own keys** or local models
([Models and speech-to-text](#models-and-speech-to-text-bring-your-own-key)). No outside agent is needed.

![Eagle Live showing a live call: two bullets to say next, the transcript below](docs/vizier-call.png)

```
 your call ─▶ (any transcriber) ─▶ POST /lines ───────┐
 your agent ─────────────────────▶ POST /bullets ─────┼─▶ Eagle Live server ─▶ WS /feed ─▶ desktop app / browser
 your agent ─────────────────────▶ POST /script ──────┘          ▲
 an MCP client (Claude Code, …) ─▶ connectors/mcp ───────────────┘
```

| folder | what it is |
|---|---|
| [`server/`](server/) | the server: one Python (aiohttp) process with the display API, the feed WebSocket and a browser view |
| [`app/`](app/) | the desktop app: one always-on-top Tauri window (Windows, macOS), hidden from screen capture |
| [`connectors/mcp/`](connectors/mcp/) | an MCP server, so any MCP-capable agent drives the overlay with tools |
| [`capture/`](capture/) | the capture agent: publishes a call's audio (`them` = what the computer plays, `me` = the mic) into that call's own room |
| [`examples/`](examples/) | curl and Python examples |
| [`docs/`](docs/) | the [OpenAPI spec](docs/openapi.yaml) of the API, and how the pieces fit |

## Quick start

```bash
cd server
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python eagle_live.py                       # http://127.0.0.1:8786
```

Open <http://127.0.0.1:8786/> in a browser (or the desktop app), then post to it:

```bash
# start a call first (POST /calls/start, or Start listening): lines with no call open are refused 409
curl -s 127.0.0.1:8786/lines   -H 'Content-Type: application/json' -d '{"ch":"them","text":"What is your rate?"}'
curl -s 127.0.0.1:8786/bullets -H 'Content-Type: application/json' -d '{"bullets":["My rate is 90 an hour.","What is the timeline?"]}'
curl -s '127.0.0.1:8786/transcript?format=text'
```

`ch` is `me` (the person using Eagle Live) or `them` (anyone else on the call). The whole API is in
[`docs/openapi.yaml`](docs/openapi.yaml) (also served at `/openapi.yaml`).

## Let an agent drive it (MCP)

[`connectors/mcp/vizier_mcp.py`](connectors/mcp/vizier_mcp.py) is a standard-library-only MCP server (stdio). Add it
to any MCP client. For Claude Code:

```bash
claude mcp add vizier -e VIZIER_URL=http://127.0.0.1:8786 -- python3 /path/to/vizier/connectors/mcp/vizier_mcp.py
```

| tool | does |
|---|---|
| `post_line {ch, text, final?}` | shows a transcript line (`me` / `them`); `final=false` is live interim text |
| `post_bullets {bullets, for?}` | shows 1-6 short bullets of what to say next, on top of the overlay |
| `read_transcript {since?}` | the open call's final lines, oldest first |
| `set_script {markdown}` | puts a script on the teleprompter (`## ` block per take, one line per breath; only spoken lines show: headings, `>` coaching notes, `Coach:`-style labels, `[...]` / `(...)` directions and `[show]` cues are dropped) |
| `set_status {text}` | the overlay's one-line status |
| `set_note {text}` | the teleprompter's one-line note |
| `start_call {call_id?, title?}` | open a call |
| `end_call {summary?, asks?, followup_status?, followup_draft?, build?}` · `set_postcall {…}` | close the call and fill (or later update) the After-call panel: summary, what they asked, follow-up status and draft, build line |
| `set_mode {mode}` | `copilot` (cards of what to say) · `listen` (listen-only: transcript only, no card or bullet is ever kept or shown) · `practice` (mock interviewer) · `brief` (the brief fills the window); a badge shows it |
| `set_brief {markdown}` | the pre-call brief, a scrollable panel; kept through the call |
| `session_rundown` | today's run of show: the blocks in order, with now and next |
| `queue_list {limit?, state?}` · `queue_go {id? \| step?}` | read the prompter queue (state, on screen, the take per script) · put a script on the prompter |
| `queue_mark {id, state, reason?}` | the take verdict: `recorded` keeps it, `redo` marks it for another take with the reason (it keeps its place) |
| `prompter_position` · `prompter_goto {part, line}` | where the reader is · move the prompter to follow them |
| `take_start` · `take_stop` | start and stop the connected recorder (OBS); records for real |
| `calls_state` | the Calls tab now: open call, mode, brief, post-call panel, last lines |

With `VIZIER_MCP_PUSH=1` it also pushes each new transcript line into a Claude Code session as a channel event, so
the agent hears the call as it happens instead of polling `read_transcript`.

### Personas: a prompt and skills for the session

`persona/eagle/` is a pack for an agent that drives a live session next to you: `PERSONA.md` and `skills/*.md` (session-driver,
take-keep-redo, call-listen-notes). Start the MCP server with `VIZIER_PERSONA=eagle` and the persona is the server's
`instructions` and each skill an MCP prompt (`prompts/list`; Claude Code shows them as `/mcp__vizier__session-driver`).
`VIZIER_PERSONA_DIR` loads a pack of your own; `VIZIER_PERSONA_OVERLAY` adds a second, private directory on top (its
`PERSONA.md` is appended, a skill of the same name replaces the pack's), so a deployment keeps its accounts, devices and house
rules out of this repo. See [`persona/README.md`](persona/README.md).

## Let an agent drive the teleprompter

The window reports where the reader is, and an agent that hears them keeps the script in step:

| endpoint | does |
|---|---|
| `GET /prompter/position` | the current part, line and its text, with its age in seconds |
| `POST /handoff` | `{"section","line"}`: the reader's Down key reached an `[AI voice]` section; runs `VIZIER_HANDOFF_CMD` once per take. `{"done": true}`: the voice agent finished; stops the take |
| `GET /handoff` | whether the hand-off fired this take, when, at which line, and the command's exit code |
| `POST /prompter/goto {"part", "line"}` | jumps the prompter there (1-based) |
| `POST /prompter/note {"text"}` | the one-line note under the script |

## Who may write

Reads are open; every write needs a token. Vizier keeps its own per-user tokens in `$VIZIER_DATA/tokens.json` (only
their sha256). On its first start with nothing configured the server makes an owner token for you in
`$VIZIER_DATA/owner.token` (0600); `scripts/vizier-say` and `scripts/vizier-load` pick it up. More users:

```bash
python3 server/auth.py add sam --role write     # prints the token once; roles: write, approve, owner
python3 server/auth.py list
python3 server/auth.py revoke sam
```

Send a token as `Authorization: Bearer <token>` (or `X-Vizier-Write: <token>`). A team with its own identity system
sets `VIZIER_AUTH=module:/path/to/pack.py` with `authenticate(headers) -> {"user", "roles"}`
(`examples/auth-pack/`). The older shared secret file (`VIZIER_WRITE_SECRET_FILE`) still works.

## Load many scripts ahead and click through them

A producer loads every ready script before the reader sits down; the **Next ▶** button (or Right / Left on the
Speaker Script tab) then shows the next one at once. The texts are held by the server, so showing one asks no
producer: measured with 200 scripts loaded, 40 presses in the real page, input to script drawn p50 81 ms, max 469 ms
(`scripts/queue-e2e.py`).

```bash
curl -s 127.0.0.1:8786/queue -H "Authorization: Bearer $(cat ~/.vizier/owner.token)" -H 'Content-Type: application/json' \
  -d '{"source":"jobs","replace":true,"items":[{"id":"job-1","title":"Acme","text":"## [Me] Intro\nHi Sam,"}]}'
curl -s 127.0.0.1:8786/queue/go -H 'Content-Type: application/json' -d '{"step":1}'
curl -s 127.0.0.1:8786/queue            # "showing": the script on screen now (what a recorder ties a take to)
```

Showing an item writes the Speaker Script file, so `/speaker-script`, `/state` and the cursor follow. A load never
changes the screen. A recorder marks results with `POST /queue/mark {"id","state"}`: `recorded` is skipped by Next,
`redo` comes up next. The owner of the take
record adds `"take": {take_id, job, state, verdict, why}` to the same call; the header shows it as sent.

See [`docs/architecture.md`](docs/architecture.md).

### Load script files: real scripts, never read-only drafts

`scripts/vizier-load` puts markdown script files into the same queue as ordinary items: ready, counted in "N of M",
reached by Next, shown line by line on the VSLs tab and recorded with R. Eagle Live has no draft or preview state: a script
that is loaded is a script to record now.

```bash
scripts/vizier-load hunt-vsl-upwork-v1.md roost-teardown-v1.md --source stacks --go
# {"loaded": [{"id": "hunt-vsl-upwork-v1", "state": "ready", "spoken_lines": 2, "copied_from": "kit/..."}, ...], "ready": 2, "showing": "hunt-vsl-upwork-v1"}
```

A `---` front matter block (`title:`, `type:`, `copied_from:`, any `key: value`) goes into the item's `meta`, never on
screen; a file with no `## ` section becomes one take. A load adds or updates only its own ids and never drops another
source's scripts. A file with no spoken line is refused with the server's reason (exit 1).


## Configuration

Everything is an environment variable; `--config <file>` (or `$VIZIER_CONFIG`, or `./vizier.env`) loads a
`KEY=VALUE` file first, and a variable already set in the environment wins. See [`vizier.env.example`](vizier.env.example).

| variable | meaning | default |
|---|---|---|
| `VIZIER_HOST` / `VIZIER_PORT` | listen address | `127.0.0.1` / `8786` |
| `VIZIER_TOKEN` | when set, every POST needs `Authorization: Bearer <token>` | — (open) |
| `VIZIER_DATA` | data directory: posted script, takes, event log | `~/.vizier` |
| `VIZIER_SCRIPTS` | the prompter's script before any `POST /script` (markdown, one `## ` block per take); the last posted script, or a `{"clear": true}`, survives a restart | `$VIZIER_DATA/scripts.md` |
| `VIZIER_CAM` | an RTSP camera stream the prompter's **R** key records takes from (needs ffmpeg) | — (off) |
| `VIZIER_CAM_WANTED_CMD` | a shell command whose exit 0 means a call wants your camera now; `/health` reports it as `cam_wanted` and the app joins (camera + mic out, call audio in) by itself while it is true, and leaves when it goes false | — (never) |
| `VIZIER_ALLOWED_ORIGINS` | extra CORS origins (comma-separated) besides the desktop app's | — |

The desktop app finds the server, in order: `?server=` · the ⚙ field (saved locally) · `VIZIER_SERVER` env ·
`vizier.json` beside `vizier.exe` · `config.json` in the app's config directory · `http://127.0.0.1:8786`.

```json
{ "server": "https://vizier.example.com", "media": "https://media.example.com", "camPath": "cam", "callPath": "call-out" }
```

`hideLabels` (optional) lists author names whose labels the prompter drops from a script: `"(name, date)"` in a
part title and `"name:"` before a line.

`media` is an optional WebRTC server (for example MediaMTX) for **Join call**: it takes your camera over WHIP at
`<media>/<camPath>/whip` and plays the call's audio over WHEP from `<media>/<callPath>/whep`. With
`VIZIER_CAM_WANTED_CMD` set on the server the app joins and leaves on its own; nobody clicks.

## Call rooms: one LiveKit room per call

Calls do not share a media room. `POST /calls` (write secret) opens call `c_<uuid>` and, with a media server configured,
creates LiveKit room `call-<uuid>` and returns short-lived tokens for that room only. `POST /calls/<id>/token
{"role"}` mints another (`capture` publishes `me`/`them` and subscribes to nothing; `stt` subscribes and publishes data;
`viewer` is data only), `POST /calls/<id>/end` (also `/call/end`, `/calls/reset`, or the next `POST /calls`) ends the
call and deletes its room, and `GET /calls/media` shows the media plane in force (never a key). Tokens are minted only
for the open call's room and only for a room named `call-<uuid>`: no shared room is ever handed out.

| variable | meaning | default |
|---|---|---|
| `VIZIER_MEDIA` | `local`: single user, no media server, capture posts lines to `/calls/transcript`; `livekit`: one room per call on your LiveKit; `off`: no calls API | `local` |
| `VIZIER_LIVEKIT_URL` | the `ws(s)://` URL clients connect to (self-hosted LiveKit, Apache-2.0, or LiveKit Cloud: same code) | — |
| `VIZIER_LIVEKIT_API_URL` | the `http(s)://` URL this server reaches RoomService on | from `VIZIER_LIVEKIT_URL` |
| `VIZIER_LIVEKIT_API_KEY` / `VIZIER_LIVEKIT_API_SECRET` (or `_SECRET_FILE`) | your own LiveKit key pair (BYOK) | — |
| `VIZIER_LIVEKIT_TOKEN_TTL` | token lifetime, seconds | `21600` |

The capture agent, [`capture/vizier_capture.py`](capture/vizier_capture.py) (`pip install -r capture/requirements.txt`),
asks the server for the room: `VIZIER_URL` (default `http://127.0.0.1:8786`) and `VIZIER_WRITE` (the write secret), then
`python capture/vizier_capture.py --title "Call with Ann"` opens a call and publishes what the computer plays (WASAPI
loopback on Windows, the monitor source on Linux) as track `them`; `--mic` adds `me`; `--join c_<uuid>` joins an open
call; `--wav file --end` is the headless test. It refuses a fixed `LIVEKIT_TOKEN` and any token whose room is not
`call-<uuid>`, and it exits when the call ends. `VIZIER_LIVEKIT_CLIENT_URL` overrides the LiveKit URL when the capture
machine reaches it another way (a tunnel). A team or company running its own LiveKit is a tenant like any other: its
`vizier.env` sets `VIZIER_MEDIA=livekit` and its key pair, kept in its private config repo.

## Models and speech-to-text: bring your own key

Nothing calls a vendor's account by default; you pick the provider and give your own key (or a local model).

| variable | meaning | default |
|---|---|---|
| `VIZIER_LLM` | `cli` (a local command: `VIZIER_LLM_CMD`, else the `claude -p` CLI), `anthropic`, `openai` (any OpenAI-compatible endpoint: OpenAI, OpenRouter, Groq, Ollama), `off` | `cli` |
| `VIZIER_LLM_API_KEY` | your key (else `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`); a `localhost` URL (Ollama) needs none | — |
| `VIZIER_LLM_MODEL` / `VIZIER_LLM_URL` | model and endpoint | `claude-sonnet-5-5` / `gpt-4o-mini`; the vendor's API |
| `VIZIER_STT` | `local` (bundled faster-whisper, `scripts/setup-stt.sh`), `openai` (any OpenAI-compatible transcription endpoint, BYOK: `VIZIER_STT_API_KEY`, `VIZIER_STT_URL`), `off` | `local` |
| `VIZIER_CALENDAR` | `ics:<url or file>`, `json:<file>`, `cmd:<command>`, `module:<pack.py>` | — (none) |

`GET /llm` shows the model provider in force and whether a key is set, never the key. With no model the server says so
(rules fallback, "model unavailable"); it never invents a score or an answer.

## Tenants: one server per person

Eagle Live has no accounts. A tenant is one person's server and desktop app, kept apart by where each points:

1. Run one server per person (own `VIZIER_DATA`, own `VIZIER_TOKEN`), for example behind Cloudflare Access with that
   person's email as the only allowed identity.
2. Give that person's desktop app a `vizier.json` beside `vizier.exe` (the shape is under Configuration above) whose
   `server` is their server URL. Their scripts, takes and queue live in their `VIZIER_DATA`, so nothing is shared.
3. Keep each person's `vizier.json`, token and script in a private config repo, never in a fork of this one.

### Many people on one host: the gateway

[`server/gateway.py`](server/gateway.py) hosts any number of tenants behind one port, copied from JupyterHub: each
tenant gets its own `vizier.py` process (started on its first request), its own data directory and a port on
127.0.0.1, so scripts, queue, calls, transcripts and takes are never in the same process or directory. Only a hash of
each token is stored; the tenant process never sees the token (the gateway forwards with that process's own internal
one), and none of the operator's `VIZIER_*` settings reach a tenant unless listed in `VIZIER_GATEWAY_PASS_ENV`.

```bash
export VIZIER_GATEWAY_ADMIN_TOKEN=...            # or VIZIER_GATEWAY_ADMIN_TOKEN_FILE
python3 server/gateway.py serve                   # http://127.0.0.1:8780
curl -s 127.0.0.1:8780/hub/api/tenants -H "Authorization: Bearer $VIZIER_GATEWAY_ADMIN_TOKEN" -d '{"id":"ann"}'
# {"id":"ann","token":"vzt_...","write_secret":"vzw_...","url":".../t/ann","server_url":".../k/vzt_...","browser_url":"..."}
curl -s 127.0.0.1:8780/t/ann/health -H "Authorization: Bearer vzt_..."
```

Every Eagle Live path (HTTP, SSE, the `/feed` WebSocket) works under `/t/<id>` with `Authorization: Bearer <token>` (agents,
curl, the MCP connector's `VIZIER_URL`), under `/t/<id>/?token=<token>` once in a browser (an HttpOnly cookie for that
prefix), or under the capability URL `/k/<token>` for a client that cannot send a header (the desktop app's `server`).
Admin: `GET|POST /hub/api/tenants`, `POST /hub/api/tenants/<id>/rotate|stop`, `DELETE /hub/api/tenants/<id>[?purge=1]`,
open `GET /hub/health`; the same from the shell: `gateway.py add|list|rotate|remove`. `VIZIER_GATEWAY_IDLE` stops an
idle tenant's process (its data stays), `VIZIER_GATEWAY_MAX_RUNNING` caps how many run at once, and a tenant's own
settings go in `<root>/tenants/<id>/vizier.env`. Put TLS and your login (Cloudflare Access, an OAuth proxy) in front.

Releases are Authenticode-signed (see [`signing/`](signing/)); verify before you run one.

## Buy and sign up: the backend API (for the product page buttons)

`api/` is one Cloudflare Worker (`eagle-live-api`) routed on `eagle-live.utopiamodels.ai/api/*` and `/checkout`. The page is served by another
worker; these endpoints are what its buttons call. Tests: `node api/worker.test.mjs`. Deploy: `cd api && npx wrangler@4 deploy`.

| call | does |
|---|---|
| `POST /api/waitlist` `{"email": "...", "plan"?: "pro", "source"?: "pricing", "company"?: ""}` | adds a row to the waitlist table: **email** (validated, lowercased), **product** (`eagle-live`), **plan**, **source**, **created_at**. Answers `{ok, already, count}`; 400 on a bad email, 429 after 10 signups per network per hour. `company` is a honeypot (leave it empty). CORS: `eagle-live.utopiamodels.ai`, `eaglelive.sh` |
| `GET /api/waitlist/count` | `{count}` of Eagle Live rows |
| `POST /api/checkout` `{"seats": 2}` | creates a Stripe Checkout session for the $49 per user per month price and answers `{ok, url}` (open `url`); `GET /checkout?seats=2` does the same as a 303 redirect, for a plain link |
| `POST /api/stripe/webhook` | Stripe calls it; the signature is verified and `checkout.session.completed` and `customer.subscription.*` are recorded in a `subscriptions` table: id, status, **quantity**, customer, email, price, metadata `stream=utopia` `product=eagle-live`, mode |
| `GET /api/subscriptions[?id=sub_x]` | operator readback, `Authorization: Bearer <WAITLIST_ADMIN_TOKEN>` |

The waitlist table is the one the Eagle Eye hosted-cloud waitlist already uses (the `Waitlist` Durable Object of the `eagleeye-site` worker in
[eagle-eye](https://github.com/utopia-models/eagle-eye), `site-worker/`); this worker binds it by `script_name`, so both products share one table with a
`product` column. Operator readback of a row: `GET https://eagleeye.sh/api/waitlist/row?email=x&product=eagle-live` with the same bearer token.

**Stripe is in test mode** (product `Eagle Live`, price `price_1UlqUFACYi37BPzC4lXl3IVj` = $49.00 per user per month; metadata `stream=utopia`,
`product=eagle-live`). It goes live after the first real waitlist row: put the live key in the `STRIPE_SECRET_KEY` secret and the live webhook secret in
`STRIPE_WEBHOOK_SECRET`, create the same product and price in live mode, change `EAGLE_LIVE_PRICE_ID` in `api/wrangler.jsonc`, redeploy. Secrets
live in Infisical, never in this tree.

## Fork it and pull upstream

```bash
gh repo fork utopia-models/vizier --clone && cd vizier
git remote add upstream https://github.com/utopia-models/vizier.git   # gh adds it for you on a fork
git fetch upstream && git merge upstream/main                         # or: git rebase upstream/main
```

Keep your own changes small and your configuration out of the tree (`vizier.env`, `vizier.json` are yours, untracked).
CI runs on GitHub-hosted runners in a fork with no setup, and includes the `private-data` check. A fork builds unsigned
binaries unless you add your own signing certificate (see [`signing/`](signing/)).

## Desktop app

[Download for Windows](https://github.com/utopia-models/eagle-live/releases/latest/download/eagle-live.exe) (one self-contained exe), or run
[`eagle-live-setup.exe`](https://github.com/utopia-models/eagle-live/releases/latest/download/eagle-live-setup.exe) to install it. Both are on the
latest [Release](https://github.com/utopia-models/eagle-live/releases), built by [`.github/workflows/release.yml`](.github/workflows/release.yml)
and checked against `SHA256SUMS.txt`. Releases are Authenticode-signed with the self-signed certificate in [`signing/`](signing/), so SmartScreen may
warn until you trust it; see there for how to verify. The app updates itself from the signed feed (`latest.json` on the `updater` release).
**Pricing:** the server and browser view are free (Apache-2.0); the desktop app is **$49 per user per month**.
**Book a call:** <https://utopiamodels.ai/call?c=eagle-live>.

To build it yourself:

```bash
scripts/setup-xwin.sh      # Debian/Ubuntu: clang/lld/llvm, the MSVC Rust target, cargo-xwin
app/build.sh               # -> app/target/x86_64-pc-windows-msvc/release/vizier.exe
VIZIER_PROFILE=fast app/build.sh   # a quick rebuild: no LTO, only the app crate recompiles (-> .../fast/vizier.exe)
```

On macOS or Windows, `cargo build --release` in `app/`. `vizier.exe --selftest` presses the prompter keys and times
each one (keydown to painted frame), opens the mic once, and writes `%PUBLIC%\vizier\selftest.txt` (with the window's
display affinity, `0x11` = hidden from capture) and `selftest.png` (what the page shows, from WebView2 itself, since
the window is excluded from screen capture). `scripts/windows/` has a launcher and a window pinner for a machine you
drive over SSH.

**Read the live window.** The running app serves DevTools (CDP) on `127.0.0.1:9340` (`VIZIER_CDP_PORT`, `0` = off;
`--smoke` uses its own `--smoke-port`, 9339). From another box: `ssh -N -L 9340:127.0.0.1:9340 <windows host>`, then
`curl -s 127.0.0.1:9340/json` lists the page and any CDP client reads the DOM, the computed type size and the window's size.

**Smoke test (every build, before it is staged):** `python3 scripts/smoke/smoke.py --exe <vizier.exe> --host <windows
ssh host> [--script FILE]`. It starts a throwaway server here
(dry VSL switch: Alt+R never reaches OBS), runs the built exe on the Windows box with `--smoke` (WebView2 DevTools
port, its own profile, no global shortcuts, so the user's running Eagle Live is untouched), and drives the real page with
real key and wheel input: Tab through VSLs, Calls and SETTINGS; every tab scrolled to its bottom with
the selected row on screen; every SETTINGS row changed and changed back; Alt+V, Alt+R. One screenshot per step;
exit 0 only when every step passes.

### No speech-follow

The prompter never listens. Nothing moves it but the reader's own keys (Up / Down, Left / Right, Home, the wheel, a clicker);
speech and transcripts only show on the call tab (`server/tests/test_no_speech_follow.py` replays them
and holds the position still). The only automatic action is a take's own stop at the end of the last AI-voice line.

### Prompter keys

The script scrolls continuously; the current line is the one on the reading line (the arrow, a fifth of the way down).
SCRIPT shows the spoken lines and nothing else: no coach note, no BUILD footer, no part heading (those read on CONTEXT). SCRIPT and CONTEXT share one type size (22 px by default, 12 to 40). Speed and type size are remembered. Presenter clickers send PageDown/PageUp and B, `.` or F5, so they work as-is.

| key | does |
|---|---|
| Space, P, B, `.`, F5, Enter | play / pause the scroll (never starts a recording) |
| R | start a take of the shown part |
| mouse wheel / trackpad | scroll by hand; pauses the auto-scroll |
| PageDown / PageUp, ↓ / ↑ | next / previous line, also while scrolling |
| Alt+↓ / Alt+↑ | the same from any app (global shortcut); they scroll CONTEXT / DO NOT SAY too |
| Tab | next panel: VSLs → Calls → SETTINGS → VSLs |
| Tab, ↑, ↓ (plain) | global while Eagle Live is visible (no click needed, even with Chrome in front); released while Eagle Live is minimized (issue 17206). Alt+V always shows/hides |
| `+` `=` `]` / `-` `_` `[` | faster / slower (×1.15) |
| Ctrl + / Ctrl − | bigger / smaller type (SCRIPT and CONTEXT together) |
| Home | top of the part |
| → / ← | next / previous part (starts a new take file while recording) |
| Esc | stop the scroll and the recording |
| Alt+V | hide Eagle Live from any app, and Alt+V again pops it back up, focused. Eagle Live opens where you last left it (`window.json` beside the exe; the first time, the bottom-left quarter of the primary monitor). Drag it by its header, resize it by its edges (480x270 minimum). A minimized window stays minimized, however you minimized it, until Alt+V or the taskbar brings it back |

### The agent's panels: SETTINGS, DESKS, AGENTS

The panels are **SETTINGS**, **DESKS** and **AGENTS**. Every one works by keyboard
alone: ↑ ↓ pick a row, ← → change it (→ or Enter opens a desk). The arrows are global in the desktop app, so they reach the
panel from any window.

| panel | what it shows | what the keys change | server config |
|---|---|---|---|
| SETTINGS | whether a call is live (read-only) | nothing | none |
| DESKS | the desks the agent can put on this screen | → / Enter: the agent opens the picked desk | `VIZIER_DESKS_CMD` prints `[{"id","name","agent"?,"detail"?}]`; `VIZIER_DESK_OPEN_CMD` opens one (`{id}` is replaced; only a listed id ever reaches it) |
| AGENTS | each agent's health, what it is doing, how fresh | ↑ ↓ scroll | `VIZIER_AGENTS_DIR`: one `<agent>.json` per agent; read from its `liveness` block (`health`, `healthAt`, `healthReasons`, `task`/`externalEvent`) |

Nothing configured = the panel says so; it never shows a value it did not read.

## Development

```bash
cd server && pip install -r requirements-dev.txt && pytest -q
scripts/scrub-check.sh     # no secrets (gitleaks, full history) and no private deployment paths
```

The server and the connectors run on Python 3.9+; the MCP connector needs nothing outside the standard library.

CI runs all three (tests, scrub, Windows build) on every push. Tag `vX.Y.Z` (matching `app/Cargo.toml`) to publish
a signed release. See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), [CHANGELOG.md](CHANGELOG.md).

## License

[Apache License 2.0](LICENSE), with attribution in [NOTICE](NOTICE) · © 2026 Utopia Models, Inc.

Eagle Live and Utopia Models are names of Utopia Models, Inc.; the license grants no trademark rights (Apache-2.0 §6).

## Android APK

`mobile/scripts/vizier-apk [REF] [DEVICE | --no-install]` builds the APK from a vizier ref (default main) and keeps it in
`~/.local/share/vizier/apk/out`. With no config it signs with a local key it makes once (keep it: Android only upgrades an app
signed by the same key) and installs nothing. DEVICE is an adb serial or `usb`; the install is `adb install -r` only, never a
launch. Needs git, JDK 17, Node and the Android SDK (`$ANDROID_HOME`). Your own upload key, a default device, a shared build user
and a team's vault and device registry are settings (`vizier.env.example`, "Android APK build"); the vault and registry plug in as
a connector pack (`VIZIER_APK_PACK`, template `examples/connector-pack/apk_vault.sh`). The last output line is JSON with the build
id, versionCode, the APK path and whether it was installed.

## Live call analysis

`GET /calls/analysis` (also under `/api/vizier/`, and as the `analysis` block of `/calls/state` and `/calls/wait`) recomputes, on every
read, metrics for the call in progress from its transcript: talk ratio (whole call and last 2 minutes), pace, the running monologue,
silence, questions (open, unanswered), filler rate, signals from the other side (buying, objection, pricing, competitor, timeline, next
step, stakeholder), a rolling tone, an engagement score, and short `alerts` with stable codes. No model call, no stored state
(`server/livecoach.py`). In listen-only mode it returns `{"suppressed": true}`.
