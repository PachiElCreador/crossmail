# crossmail: operating notes

Durable local agent mail, with explicit receipts and receiver-controlled delivery.

Crossmail connects agent sessions through a shared local mailbox. Its MCP tools are
`contacts`, `send`, `receive`, `respond`, `update`, `delivery`, `peek`, `health`, `talk` and `lanes`. Storing a message,
receiving it and accepting its work are separate states. Normal messages join the
next regular turn; an FYI never requests a wake unless it answers the receiver's own open, non-FYI message. No remote service is required.

## Update

Install as described in the [install guide](./install.md). After an update, restart the agents, because a running
MCP server keeps the old code in memory:

```sh
uv tool upgrade crossmail
uv tool install --force "git+https://github.com/PachiElCreador/crossmail@COMMIT"   # an unreleased commit instead
```

## Select the mailbox

1. An absolute `CROSSMAIL_ROOT` selects a mailbox explicitly. `~/...` is accepted.
2. Otherwise the **harness/MCP working directory** selects the repository. Its Git
   common directory locates the existing `<common-dir-parent>/.agents/mail`.
   Main checkout, linked worktrees and subdirectories therefore share the same
   pre-existing mailbox. No messages are moved or rewritten.
3. Outside Git, set `CROSSMAIL_ROOT` explicitly. Relative overrides are rejected
   because they could silently select different mailboxes in different sessions.

Bare repositories and separate Git directories also require the explicit override:
their common-directory parent may be shared by unrelated repositories. Ordinary
`.git` directories and linked worktrees retain the existing automatic layout.

The installation directory never selects the project. Configure a stable project
working directory for an MCP that is launched outside its intended checkout.

For collaboration **across different repositories**, configure the same absolute
`CROSSMAIL_ROOT` for every participating harness and its hooks. Herdr contacts
describe live sessions; discovery alone does not prove they share your mailbox.

## Who is calling

The [install guide](./install.md#2-connect-each-agent) has the configuration for each agent. Name the MCP server
**`crossmail`**: the native channel looks for that name when it confirms a receipt. With another name, pass it as
`crossmail-channel --server-name`. Keep fixed addresses out of shared configuration.

| Where it runs | How the server learns the session |
|---|---|
| Any agent in Herdr | From the session registered in the caller's pane. A stale one is rejected |
| Claude Code without Herdr | Claude Code names the session when it starts the server. After `/clear` or a resume, the hook leaves the new one in a small note |
| Codex without Herdr | From the thread metadata in each request |
| Antigravity or another agent without Herdr | `crossmail-mcp --me HARNESS:ID`, one per session |

Without Herdr, `contacts()` lists the sessions whose hook ran in this mailbox and that were active in the last 24 hours.
You can also use a full address you already know, or `respond` to a message. Nothing is woken.

### Codex without Herdr

Tested with real `codex exec` 0.177.1 and 0.179.0-alpha.5.1, a local mock
provider and a synthetic mailbox. With no explicit address or detached job,
each tool call from `codex-mcp-client` must carry matching full UUIDs in
`_meta.threadId`, `sessionId` and both IDs in `x-codex-turn-metadata`.
Only the observed root source (`thread_source=user`) qualifies. Incomplete,
conflicting and child metadata fail before mailbox access. The identity is
scoped to this request. The model supplies no sender field. This is local
stdio routing among trusted clients, not authentication against other processes.

`CODEX_THREAD_ID` may come from a parent process. Do not use it as the MCP
binding. A headless process launched by another agent also needs its own
environment without the parent's Herdr pane, Claude job variables or fixed
`--me`. When a Codex client supplies thread metadata, the root identity must
also match the configured address, job or live Herdr pane. Child, partial and
conflicting metadata are rejected even on a bound connection. Clients sending
no thread metadata still rely on the configured session. Give each such
client its own binding after checking its identity.
The standalone CLI inspectors still need `--me` because they have no tool call.

**Check offline delivery.** In an isolated project with both Codex hooks
approved, record thread A's address from `contacts()` and close A. Send A
an FYI from a known address. Run a different thread B in the same project.
The message should still be pending and absent from B. Resume A and make
one ordinary tool call. The first request should contain the message, and
the following hook can record receipt from the transcript. Resume A once
more. Its history retains the message but should contain only one new
hook block for that ID. Both CLI versions above passed this check.
With unapproved hooks the MCP can still identify A, but automatic delivery
may be silent. Check `/hooks` in the active profile and `peek()` for pending mail.

### Codex is active but missing from contacts

The project mail hooks and Herdr's session registration are separate. If mail
arrives at a tool boundary but MCP says the session is not enrolled, check
`herdr agent get "$HERDR_PANE_ID"` from that pane. A title and a working
indicator are insufficient. Look for the full `agent_session.value`.

1. Run `herdr integration status` with the same `CODEX_HOME` used to start
   Codex. A launcher can use a different home from your login shell.
2. If missing, `herdr integration install codex` adds Herdr's registration
   script and SessionStart hook to that profile and enables hooks. Review
   the hook through Codex's `/hooks` if prompted. Resume the same thread
   to run SessionStart. Do not put a thread ID in shared configuration.
3. Verify that `contacts()` reports your own full address and the intended
   peers. An existing MCP connection can recover after registration. If a
   different thread owns the pane, reconnect the client for that thread.
   A running wake lease alone does not prove that the prompt can be used.

The Codex 0.179 main prompt can have a wrapped status and an agents
shortcut. Unknown layouts, a selected worker, a draft, or a menu defer
automatic input. Mail is still available through the passive hook.

## Commands and existing consumers

| Command | Purpose |
| --- | --- |
| `crossmail` | Mail CLI (`send`, `inbox`, `read`, `ack`, `status`, `nudge`, `lane`) |
| `crossmail-mcp` | Ten-tool local stdio MCP and receiver-owned idle waker; `--peek` / `--health` inspect and exit |
| `crossmail-view` | Read-only preview; `--band` prints a JSON summary for a status line |
| `crossmail-claude-hook` | Passive Claude Code hook, JSON stdin/stdout |
| `crossmail-codex-hook` | Passive Codex hook, JSON stdin/stdout |
| `crossmail-agy-hook` | Passive Antigravity hook, JSON stdin/stdout |
| `crossmail-channel` | Bounded, opt-in native Claude channel |

Hook templates ship in `crossmail/integrations/`. Changing live hook commands can invalidate native approval
hashes: review and approve the changed hooks through the harness's own interface.

## Inspect without consuming mail

Agents can call `peek()` for undelivered counts, kinds and oldest age without message
bodies or receipts. `receive()` also does not mark mail, but returns message content
and includes accepted work that still needs attention. Observation does not accept work.

`health()` reports three independent facts about the **Herdr idle waker**: whether
this process is configured to run it, whether its receiver's kernel lease is held,
and the latest explicit receipt in this receiver's mailbox. It does not inspect
saved harness configuration, native hook approvals or every delivery adapter.
A receipt can be old or manually recorded; it is not proof of current hook delivery.
`running: null` means unknown, including Linux, where the existing lease probe is
unsupported. A held lease does not certify successful future delivery.

Operators can use the same implementation without starting a server or waker:

```sh
crossmail-mcp --me HARNESS:FULL_SESSION_ID --peek
crossmail-mcp --me HARNESS:FULL_SESSION_ID --health
```

Inside Herdr the address must match the caller's enrolled session. Outside Herdr,
`configured: false` describes the inspector process, not saved settings of another
session. Both commands use the normal mailbox root and lock; neither sends, marks
mail or changes delivery state. `incomplete: true` means some evidence is unreadable
or invalid.

## Test without touching live sessions

```sh
uv run python -m unittest discover -s tests -v
```

`tests/smoke_install.py --ref COMMIT --out /ABSOLUTE/SCRATCH` installs
that exact Git commit under a temporary `HOME`, tool directory and cache. It checks
entry points and installed-source hashes; it does not modify live MCP settings,
publish packages, read credentials or call a model. The scratch directory is kept
as evidence.

## When an idle receiver is woken

The receiver uses context size and time since the last model call as estimates. These rules apply to an enrolled idle receiver in Herdr. A wake attempt is still subject to the prompt guard.

- `fyi` is quiet unless it answers an open, non-FYI message from the receiver.
- `now` requests an immediate wake for a correction or a reply to the receiver’s open dispatch or question. The receiver grants at most one per sender per ten minutes. Other requests use ordinary delivery.
- Claude Code counts as idle once its transcript records the end of the turn, even while a background task runs.
- `next-turn` is the default. The [policy](../src/crossmail/policy.py) selects a hold using the table below.

| Receiver | A notice (`next-turn`) |
|---|---|
| Working | Rides on the next tool call. Nobody is woken |
| Idle, warm cache, context under `CROSSMAIL_SMALL_CONTEXT` (400,000 tokens) | Wakes after 60 s |
| Idle, warm cache, larger context | Wakes after 10 min, or shortly before its cache expires |
| Idle, cold cache | Waits for the next turn, unless it is a question, a dispatch or a reply it is waiting for |
| Unknown | The fixed 10 min hold |

An explicit `hold_seconds` replaces the 60 s or 10 min. `send` answers `wake: "on_resume"` when the receiver will not
be woken. `CROSSMAIL_SMALL_CONTEXT=0` never hurries; a very large value suits a provider that hardly charges for
cached input. `CROSSMAIL_CACHE_TTL` overrides the cache lifetime (Claude Code records its own; others assume 1 h).

## Live talks

`talk(action="open", to=[...], topic=..., body=..., request_id=...)` starts a bounded exchange (12 turns, 30 min by
default). The first member in `to` is asked; the others only read. Answering with `respond` joins the talk, and from
then on a turn wakes its addressee after 15 s. `invite` brings in one more session, up to six: it is asked with the
context you write, and it does not get the earlier turns. A person writing from the Mac app starts
the limits again; agents cannot. `close` sends the outcome to everyone without waking them. When turns or
minutes run out, mail follows the table above again. MCP only; there is no CLI command yet.
