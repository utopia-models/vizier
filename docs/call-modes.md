# Call modes (replaces the Modes table in fleet docs/features/vizier/product-research.md, section 3)

| Mode | Default when | What shows on screen | What it records |
|---|---|---|---|
| Full (cards) | Every started call, unless the invite bars AI | Live cards, script, notes | Transcript, notes, build artifacts |
| Listen only | Chosen by the user (lower), or raised to after notice | Status dot only | Transcript, notes, follow-up draft |
| Off | The invite bars AI (`bars_ai`) | Nothing | Nothing |

The user may lower the setting freely at any time. Raising it above the call's default needs a logged one-line notice
(`callpolicy.decide(..., notice=...)`). Pre-call brief and Practice are unchanged.
