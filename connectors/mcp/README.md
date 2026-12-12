# Eagle Live MCP server

`vizier_mcp.py` lets any MCP client drive a Eagle Live server. Standard library only (Python 3.9+), stdio transport.

```bash
claude mcp add vizier -e VIZIER_URL=http://127.0.0.1:8786 -- python3 /path/to/connectors/mcp/vizier_mcp.py
```

Or in any client's JSON config:

```json
{ "mcpServers": { "vizier": { "command": "python3", "args": ["/path/to/connectors/mcp/vizier_mcp.py"],
                              "env": { "VIZIER_URL": "http://127.0.0.1:8786" } } } }
```

| tool | does |
|---|---|
| `post_bullets {bullets, for?}` | shows 1-6 bullets of what to say next |
| `post_line {ch, text, final?}` | shows a transcript line (`me` / `them`) |
| `read_transcript {since?}` | the open call's final lines, `[seq] ME/THEM: text` |
| `set_script {markdown}` | puts a script on the teleprompter |
| `set_status {text}` · `set_note {text}` | the status line · the prompter's one-line note |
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


### Personas: a prompt and skills for the session

`../../persona/eagle/` is a pack for an agent that drives a live session next to you: `PERSONA.md` and `skills/*.md` (session-driver,
take-keep-redo, call-listen-notes). Start the MCP server with `VIZIER_PERSONA=eagle` and the persona is the server's
`instructions` and each skill an MCP prompt (`prompts/list`; Claude Code shows them as `/mcp__vizier__session-driver`).
`VIZIER_PERSONA_DIR` loads a pack of your own; `VIZIER_PERSONA_OVERLAY` adds a second, private directory on top (its
`PERSONA.md` is appended, a skill of the same name replaces the pack's), so a deployment keeps its accounts, devices and house
rules out of this repo. See [`../../persona/README.md`](../../persona/README.md).

| env | meaning |
|---|---|
| `VIZIER_URL` | the server (default `http://127.0.0.1:8786`) |
| `VIZIER_TOKEN` | bearer token, if the server has `VIZIER_TOKEN` set |
| `VIZIER_PERSONA` · `VIZIER_PERSONA_DIR` · `VIZIER_PERSONA_OVERLAY` | load a persona pack, a pack of your own, a private overlay on top |
| `VIZIER_MCP_PUSH=1` | also push each new final line as a Claude Code channel event (`notifications/claude/channel`, content `ME: …` / `THEM: …`, meta `ch`, `seq`, `call`). Start Claude Code with the channel enabled to receive them; other hosts ignore it. |
