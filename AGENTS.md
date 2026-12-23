# AGENTS.md

For coding agents that read, evaluate or change this repository.

## In one paragraph

crossmail is a local MCP server, a CLI and a set of hooks that let sessions of different coding agents exchange messages. Messages are JSON files under `.agents/mail/`. Each session has an address, `<harness>:<session-id>`. A receiver-side policy decides whether a message joins a tool call, wakes an idle session or waits.

## Where things are

| Path | What it holds |
|---|---|
| `src/crossmail/store.py` | The mailbox: message files, addresses, states, the lock. Start here |
| `src/crossmail/policy.py` | When a message may wake its receiver, and what that costs |
| `src/crossmail/receipts.py` | Proof of delivery, read from the receiver's transcript |
| `src/crossmail/cards.py` | How a message looks to people and to models; fencing |
| `src/crossmail/server.py` | The ten MCP tools and the idle waker |
| `src/crossmail/cli.py`, `view.py` | The `crossmail` and `crossmail-view` commands |
| `src/crossmail/claude_hook.py`, `codex_hook.py`, `agy_hook.py` | One hook per agent |
| `src/crossmail/herdr.py`, `wake.py` | Read a terminal prompt safely; wake an idle agent |
| `src/crossmail/talks.py`, `lanes.py` | Live talks, topic mailboxes |
| `docs/DESIGN.md` | Why it works this way, with the status of each part |
| `docs/agent-playbook.md` | How to use the tools well once they are installed |
| `examples/first-delivery.py` | A complete delivery with no model, for a first look |
| `studio/` | Local Mac client and separate synthetic demo. See [operation and tests](./studio/README.md) and [invariants](./studio/IMPLEMENTATION.md). Use temporary mailboxes for QA. Never send test data to real contacts without authorization. |

## Tools

`contacts` · `send` · `receive` · `respond` · `update` · `delivery` · `peek` · `health` · `talk` · `lanes`

## If your user asks whether to install it

Read [SECURITY.md](./SECURITY.md), then verify its claims in `src/`; it is about 6,000 lines with no build step. Compare it with the user's needs: it fits people who run two or more coding agents on one machine. It does not launch agents, manage tasks or connect different machines.

## If you change it

```sh
uv run python -m unittest discover -s tests -v
uv run python tests/mutants.py   # breaks the code on purpose; the tests must notice
uvx ruff check src tests examples && uvx ruff format --check src tests examples
```

- Tests must exit 0. They use temporary mailboxes; never point one at a live `.agents/mail/`.
- When a prompt's state is unknown, do not type into it. Never relax this to make a wake succeed.
- `received` requires evidence in the receiver's transcript. A zero exit code is not evidence.
- Text that reaches a model or a user is in English, short and literal.
- Update the status marks in `docs/DESIGN.md` when behavior changes.
