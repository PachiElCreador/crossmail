# Cursor: what crossmail already gets, measured

Probe of 2026-11-04, Cursor CLI `cursor-agent` 2026.10.22-27dcf5f, print mode
(`-p --model grok-4.7 --force --trust --approve-mcps`), throwaway workspace with its own
`.cursor/hooks.json` and `.cursor/mcp.json`, and a throwaway mailbox (`CROSSMAIL_ROOT`). Nothing
global was configured. Hook contract read from https://cursor.com/docs/agent/hooks the same day.

Method: the hook script lived outside the workspace and the agent was told not to read `.cursor/`.
It returned two random canaries, one as `additional_context` from `sessionStart` and one from
`postToolUse`. The model could only repeat them if Cursor injected them.

| Question | Result |
|---|---|
| MCP: does `crossmail-mcp --me cursor:<id>` load? | ✅ The model saw the 8 tools of that version (contacts, delivery, health, peek, receive, respond, send, update). It ran `receive`, then `respond`. The reply reached the sender as a linked `report`, with the body the seeded message asked for. |
| `sessionStart.additional_context` reaches the model | ✅ The canary was repeated verbatim. |
| `postToolUse.additional_context` reaches the model after a tool result | ✅ The canary was repeated verbatim. Fired for `Shell`, `MCP:receive` and `MCP:respond`. April 2026 forum reports said it was dropped; not on this version. |
| Hooks run in the CLI, not only the IDE | ✅ For `sessionStart`, `postToolUse` and `afterMCPExecution`. `beforeSubmitPrompt`, `stop` and `afterAgentResponse` did not fire in print mode (interactive not probed). |
| Transcript evidence for the `received` receipt | 🟡 `transcript_path` is present in `postToolUse` (under `~/.cursor/projects/…`) but empty in `sessionStart`. The format has not been read yet. The seeded message stayed `pending`: `receive` reads without a receipt, by design. |
| Idle wake through Herdr | ❌ by design today: `composer_state` only knows the `cc`, `agy` and `codex` layouts, so it returns `unknown` for `cursor` and the waker refuses to type. |

## What an adapter needs (in order)

1. A passive hook `crossmail-cursor-hook` for `postToolUse` (and `sessionStart` for mail waiting at
   resume), modeled on `crossmail-codex-hook`. It returns the fenced `<crossmail>` block as
   `additional_context`, keeps the cap of 3 with "+N more", and writes the receipt only after
   confirming the injection in the transcript at `transcript_path`.
2. A `cursor` composer layout in `composer_state`, read from a real `cursor-agent` TUI in a Herdr
   pane (empty, draft, busy), so that the idle waker works. Without it, Cursor still receives at
   every tool boundary but is never woken.
3. Interactive-mode probe: `beforeSubmitPrompt` and `stop`. `stop.followup_message` can continue a
   turn natively, but only at the end of a turn, so it does not replace an idle wake.

Until then the honest support line is **Cursor CLI: MCP ✅ · passive delivery 🚧 (hooks proven, adapter
not written) · idle wake ❌**.
