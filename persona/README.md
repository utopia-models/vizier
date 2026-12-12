# Personas

A persona is a prompt and a few skills that an agent loads to drive Eagle Live in a particular way. It holds no tool code and
no private data: the tools are the MCP server's (`connectors/mcp`), and anything private to one deployment (accounts,
devices, credentials, which agent runs it) stays in that deployment's own repo as an overlay.

`eagle/` is the session driver. Start the MCP server with `VIZIER_PERSONA=eagle`: the persona is returned as the server's
`instructions` and each skill as an MCP prompt (`prompts/list`, `prompts/get`; Claude Code shows them as `/mcp__vizier__<skill>`).
`VIZIER_PERSONA_DIR` points at a pack of your own (a directory with `PERSONA.md` and `skills/*.md`).
