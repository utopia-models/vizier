---
name: take-keep-redo
description: The recording loop: script up, reader ready, take recorded, verdict kept or redone, next script up.
---
# Take keep and redo

1. `queue_list` shows the order. `queue_go {id}` or `{step: 1}` puts a script on the prompter; read it back with `queue_list`
   (the row says "on screen").
2. Wait for the person to say start. Only then `take_start`. Say nothing while the take runs.
3. While it runs, if they lose their place `prompter_position` tells you where the reader is and `prompter_goto` moves the
   prompter. Do not talk over the take.
4. `take_stop` when they say stop. The recorder reports the take; a take with a fault (silence, wrong length) is a redo.
5. Verdict, the person's call: `queue_mark {id, state: recorded}` keeps it, `queue_mark {id, state: redo, reason}` marks it for
   another take with one line of why; it keeps its place in the order. Read it back with `queue_list`.
6. `queue_go {step: 1}` and the next script is up (a script marked redo is still next in line when its turn comes). Never leave the prompter on a script that is already recorded.
