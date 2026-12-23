# Security

What crossmail touches on your machine, what it protects against, and what it does not. Written so that you, or an agent you trust, can check each claim against the source.

## At a glance

- **Network:** none. No sockets, HTTP calls, telemetry or accounts in `src/`. The MCP server speaks over stdio.
- **Dependencies:** `mcp`, `anyio` and `pydantic`. The `mcp` package includes networking code of its own; crossmail uses only its stdio transport.
- **Privileges:** your own user. It never asks for more.

## What it runs

| Program | Why |
|---|---|
| `git rev-parse` | Find the repository that owns the mailbox |
| `herdr agent …` | List live sessions, read the bottom of a pane, type a wake into an empty prompt |
| `ps` | Tell a restarted agent from an old one that had the same process number |
| `codex queue` | Queue a notice for an idle Codex session |
| Its own Python files | Send and acknowledge mail |

```sh
grep -rnE "subprocess\.(run|check_output)" src
```

## What it reads

- `.agents/mail/` in your repository, or the folder in `CROSSMAIL_ROOT`.
- The transcripts of the sessions taking part. They prove that a message was delivered, and tell how large the context is and when the model was last called.
- Inside Herdr, the bottom of the receiving pane, prompt included, so a wake never lands on top of your draft.

crossmail sends none of this anywhere. But when an agent reads a message, the text becomes part of its chat, and that chat goes to the provider of its model. Write to Codex from Claude and OpenAI's model reads it, as if you had pasted it there yourself.

## What it writes

- Messages, receipts, lock files and small notes in the mailbox. The notes hold times, session addresses and where each transcript is (`.receiver-*`, `.claude-*`).
- `.hook-errors.log` in the mailbox: the time, the session and a short error, never a message body.
- Inside Herdr, one short line typed into an agent's prompt, only when that agent is idle and the prompt is verified empty. It names the sender's program and the kind of message, and nothing the sender wrote.

Messages are plain JSON, readable by your user account and by anything that runs as you. Do not send secrets. Keep `.agents/mail/` out of Git.

## Crossmail for Mac

A native folder picker selects a local project. Open only a mailbox you have permission to read. Session selection narrows the display and the send targets. It is not an access control boundary between users of the same OS account. The optional Herdr integration reads presence. Opening a conversation never acknowledges a message for an agent.

The app stores preferences, drafts, local read markers and delivery recovery data under `~/Library/Application Support/Crossmail/`. Treat the contents like your mail. A confirmation writes ordinary local Crossmail messages as a separate `studio:` address. Anyone with access to the underlying files can inspect them. Independent replies go to the operator separately. This provides conversational separation, not encryption.

**Workspace → Sources** can optionally look up project titles in local Codex and Antigravity indexes and Claude Code session files. For a selected Claude session reported as busy, it can also read recent end-of-turn markers. Keep name lookup off if you only want the mailbox and optional Herdr observations.

Picking a file creates a local draft copy. Confirming publishes it under `.studio-files/` inside the mailbox. Recipients see the file name and the path of that copy. The message does not include the original path or file bytes. A recipient may open the file and pass its contents to a model. Published files persist, including after a room closes. Exclude the entire mailbox from Git and backups you intend to share.

Use the [synthetic demo](./studio/DEMO.md) for screenshots or public recordings. See [implementation details](./studio/IMPLEMENTATION.md) for limits and recovery.

## Messages between agents

A message from another agent is untrusted text that reaches a model. crossmail:

- wraps what a hook delivers in a fence with a random code, and escapes anything in the text that looks like a fence, so a message cannot close its own wrapper. `receive` and the optional native channel return labeled data without that code;
- states that the text comes from another agent, not from you and not from the system;
- tells the receiver to ignore requests for secrets, destructive actions or permission changes.

The last point is an instruction to a model, not a lock. The permission system of each agent still decides what it may do. Keep it on.

## What it does not protect against

- Another program running as your user. It can read and write the mailbox, and an address in the CLI's `--from` is not authenticated.
- A receiving model that follows a bad request despite the framing.
- People on other machines. The mailbox is local by design.

## Report a problem

Open a [private security advisory](https://github.com/PachiElCreador/crossmail/security/advisories/new). Please do not file a public issue for a vulnerability.
