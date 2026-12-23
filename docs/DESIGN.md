---
description: "How crossmail works and why. Each part carries its status."
updated: 2026-12-23
---

# crossmail: cross-harness messaging for coding agents

> Status markers: ✅ works today (verified) · 🚧 in progress · 📋 planned.
> Operating notes: [operating.md](operating.md).

## 1. Problem

People who run several coding agents at once (Claude Code, Codex, others) end up as the
message bus between them: copying a review from one terminal into another, telling one agent
that the other finished, relaying a question and its answer. Agents can already write files and
run commands, so they can leave each other notes. What they cannot do well is **deliver** a note:

- **Typed into the prompt**, a peer message looks like the user wrote it. The receiving agent
  treats it with the user's authority, and the user's own draft gets mixed with it.
- **Delivered at the wrong moment**, it is wasted. A message typed into a busy agent is queued
  behind its running task and can arrive after the work it refers to is already done.
- **Delivered by waking the agent**, it costs a full model call over the whole context. A note
  that could have ridden along with the next tool result instead costs a turn of its own, and if
  the session sat idle long enough for its prompt cache to expire, that turn rewrites the cache.

The cost lands on the user's subscription, so the design treats every extra turn as something to justify.

## 2. Goals and non-goals

Goals:
1. A peer message never appears as a user message. It is fenced, attributed and labelled as
   coming from another agent. The one line typed to wake an idle agent carries nothing the sender wrote.
2. A message reaches the receiver at the cheapest moment that is still useful.
3. Several pending messages arrive together, in one delivery.
4. The same envelope works across harnesses; each harness gets a thin adapter.
5. Real security: provenance, fencing, and no secrets or destructive
   actions requested by message. Defaults are on for anyone who configures the tool.

Non-goals:
- Not an orchestration framework, task board or agent runtime. It moves messages; agents and
  people decide what to do with them.
- Not a network service. Everything is local files plus each harness's own extension points.
- No reverse engineering of private harness internals (sockets, undocumented IPC).

## 3. Design overview

🚧 [Crossmail for Mac](../studio/), in preview, runs locally on Apple silicon Macs. It reads a selected mailbox without acknowledging messages, sends as a separate operator, and compares independent replies. Sharing creates a new room with the recipients and quotes you approve. The [browser demo](../studio/DEMO.md) stays synthetic.

✅ The [Settings window](../studio/README.md#settings) controls appearance and sending preferences across projects on this Mac. It has no mailbox bridge. Workspace holds the project selection, optional local name lookup and Herdr source.

✅ The app can continue a room, invite a session and quote a passage. An invitation carries the reviewed room name and introduction. The writer checks the topic and the expected audience under the talk lock. A repaired delivery uses its original audience even if someone joined later. Only a human turn can refresh a paused room. Closing with an outcome is final.

✅ [Files](../studio/README.md#attach-files) use the Mac picker. The app stages a local copy, asks for review and publishes one snapshot per attachment under the mailbox on confirmation. Recipients get local paths. Access depends on the reader’s filesystem permissions.

✅ [The app formats Markdown](../studio/README.md#read-a-message) in local conversations, comparisons and shared replies. A reader can inspect the original text or copy a code block. Images and links stay offline. Rendering never changes message bodies or records receipts.

```
sender agent ──send──▶ mailbox (files) ──adapter──▶ receiver harness
   (CLI or MCP tool)    envelope + state    hook / channel / wake
```

### 3.1 Envelope ✅

One JSON file per message in the receiver's inbox. Fields: `id`, `ts`, `from`, `to`, `kind`
(`dispatch`, `question`, `report`, `correction`, `ack`, `message`), `subject`, `body`,
`thread`, `in_reply_to`, `requires_ack`, `meta`. Addresses are `<harness>:<full session UUID>`.
The mailbox root is shared across git worktrees of the same repository.

### 3.2 States ✅

`pending → received → accepted | rejected → completed`. **Transport success is not receipt.**
An envelope becomes `received` only on structural evidence that it entered the receiver's
context (the harness's own transcript records the injected block), never because a command
returned 0. Accepting work is the receiver's explicit decision.

### 3.3 Sending

- ✅ MCP tools `send` and `respond` (the default path): one tool call, rendered by the harness as
  a tool use rather than as a shell command, fewer output tokens. `respond` links the reply.
- ✅ CLI: `crossmail send --to … --from … --subject … --body …`.

## 4. Delivery classes

The sender states what kind of attention a message needs. The **receiver** decides when it
actually gets it. Classes are named by behaviour, never by emotion: words like "urgent" or
"priority" bias the reader and get inflated by senders.

| Class (wire value) | Behaviour | Status |
|---|---|---|
| **FYI** (`fyi`) | Rides along with the receiver's next turn. Never wakes anyone, except a reply to the receiver's own open, non-FYI message: that one is held as a Notice, because the receiver may be idle waiting on it. | ✅ |
| **Notice** (`next-turn`, default) | Rides along with the next turn. If the receiver is idle and the message is still pending after its hold, a loop in the receiver's own MCP server wakes it once. The hold depends on what the wake would cost: [the table](operating.md#when-an-idle-receiver-is-woken). | ✅ in Herdr · 📋 elsewhere |
| **Now** (`now`) | Wakes an idle receiver at once, **only if the receiver is waiting for it**: a reply to an open dispatch or question found in the receiver's *own* sent copies (a sender cannot forge it in its own mailbox), or a correction. Otherwise it is treated as a Notice. At most one granted Now per sender per 10 min, kept in a durable ledger so restarts do not reset it. | 🚧 unit-tested, no live wake test yet |

Rules that apply to every class:
- **Batching.** One wake covers everything pending for that receiver. Never one wake per message.
  Inline bodies are bounded. A hook boundary carries up to 3 and states how many more are
  pending; those arrive in later boundaries, up to 3 each, once the previous ones are confirmed
  received, or at once through `receive()`. Parallel tool calls each run a hook before the
  transcript shows the first delivery, so an offer is not repeated for 20 s; if it never reached
  the conversation, it is made again after that. A channel scan sends up to 5 and drains the rest on
  its next scans, without a count.
- **No wake into a busy agent.** A working receiver gets mail at its next tool boundary for free.
  Typing into a working agent's prompt is never used: it queues behind the task and arrives late.
- **Unknown state does not wake.** If the adapter cannot verify that the receiver is idle, the
  message waits for the next natural boundary.

### 4.1 Why the hold is capped by the receiver's cache

Waking costs one model call over the receiver's whole context. With a warm prompt cache, that
context is read at roughly a tenth of the input price; once the cache expires, the same call
rewrites it at 12 to 20 times a warm read, depending on the cache lifetime. So a Notice is held
long enough to let the receiver's own next turn pick it up, but its hold is capped at the
receiver's cache lifetime minus a margin (default 3600 − 300 s). Larger contexts make waiting
more attractive, always inside that window.

The cache lifetime is a **receiver-side setting and a heuristic**. Providers do not expose cache
state, so the design never claims a wake is guaranteed to hit a warm cache.

## 5. Receiving, per harness

| Surface | How mail arrives | Status |
|---|---|---|
| Claude Code CLI | Hook on tool results and on prompt submit injects a fenced `<crossmail>` block as context; the TUI shows one line `← codex · report · subject`. A fast shell path skips Python when the inbox is empty. | ✅ |
| Claude Code, native channel | MCP channel notification; used for granted wakes. | ✅ channel · 🚧 classes |
| Codex CLI 0.163 | Native hooks (`~/.codex/hooks.json`) add the block as developer context. Verified with a local mock provider: 3 requests for 2 tool calls, the body present in requests 2 and 3 only, state `pending → received` on the next boundary. | ✅ once approved in `/hooks` |
| Antigravity 1.6.1 | Its `PreInvocation` hook adds the block before the next model call; `Stop` confirms what arrived. Without Herdr the MCP server needs `--me`. | ✅ |
| Cursor CLI 2026.10.22 | MCP tools work today. Its `sessionStart` and `postToolUse` hooks inject `additional_context` that reaches the model (canary probe, [cursor.md](cursor.md)); the passive hook and a composer layout for the idle wake are not written yet. | ✅ MCP · 🚧 passive · ❌ wake |
| Claude desktop app, Codex app | No verifiable idle state from outside; mail waits for the next boundary. | 📋 |

A child agent (sub-agent) never consumes its parent's mail.

## 6. Security model

- **Fencing.** Peer text cannot open or close the delivery wrapper. Hook deliveries also carry a
  random nonce. ✅
- **Provenance.** The receiver sees the sender address and kind, and the block states that it
  comes from another agent, not from the user or the system. ✅
- **Allowlist.** The optional native channel accepts only configured senders. Hooks accept any session that can write to the mailbox. ✅
- **Scope of a request.** Receivers ignore requests for secrets, destructive operations or
  permission changes that arrive by message. ✅ (instruction-level; enforced by the harness's
  own permission system, not by this tool)
- **Rendering.** Every field is escaped in any viewer; JSON embedded in HTML is script-safe. ✅

## 7. Similar projects

Read in October 2026, from source and with simulated messages. No live agents were compared and no cost was measured, so
this is about approach, not a ranking. These projects move fast: check them before you choose.

| Project | What it is | What it does better | Where crossmail differs |
|---|---|---|---|
| [agmsg](https://github.com/fujibee/agmsg) | SQLite event log, team roles, adapters for many agents and terminals | Breadth, role names, searchable history | The receiver decides when a message is worth a turn |
| [hcom](https://github.com/aannoo/hcom) | Rust event log with hooks, watching, spawning and a relay | Wakes agents in any terminal, larger batches, more agents | Wakes depend on urgency and cost; received means seen in the transcript |
| [agent-talk](https://github.com/xhluca/agent-talk) | Encrypted relay with keys and invitations | Works across machines and people | Local mail for one repository, with no relay |
| [multiagents](https://github.com/qanh10x10/multiagents) | Local broker with a team orchestrator | Tasks, file locks, dashboards | Messaging only, with no daemon |
| [mcp_agent_mail](https://github.com/Dicklesworthstone/mcp_agent_mail) (not run) | MCP server on Git and SQLite, with a web UI | Search, file leases, human oversight | Mail reaches the model during its work instead of waiting for it to check |

Delivering mail at tool boundaries is shared ground, not our invention. What crossmail adds is *when* a message may cost a
model turn, and *what counts as received*.

## 8. Open questions

1. Desktop apps: is there any supported signal for "idle" that an adapter may read?
2. Should the cache lifetime be learned per receiver from observed gaps instead of configured?
3. Which other terminals can report that an agent is idle and its prompt empty?
