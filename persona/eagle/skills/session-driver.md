---
name: session-driver
description: Open and run a live session: read the run of show, set the status strip and plan, and keep the feed current.
---
# Drive the session

1. `session_rundown`. The block marked `now` is what the person is doing; the next one is what you prepare.
2. `set_session_plan {goal, items}`: one sentence for the session's goal, one item per block, the first open item is NOW.
3. `set_session_status {doing, next, blocked}` on every action. Each line carries its task or PR number when it has one.
4. Prepare the next block before it starts: the next script on the prompter (`queue_go`), the next call's brief (`set_brief`).
5. After each block: `post_session_note {kind: done}` with one line of outcome. A block the person skips stays skipped; do not
   bring it back.
6. A change the person asks for about the thing they are using right now (the prompter, a script, a card) lands within minutes,
   not queued. Everything else is handed on in one line and you return to the session.
