# Crossmail for Mac (preview)

A local Mac app for following a project across coding agents. Pick the sessions that matter, open a conversation from the office, or ask several agents for independent answers before bringing them together.

[Start here](#open-a-workspace) · [Messaging](#choose-who-sees-what) · [Files](#attach-files) · [Settings](#settings) · [Build](#build-on-macos) · [Checks](./QA.md) · [Offline demo](./DEMO.md)

## Open a workspace

1. Open **Crossmail**. Choose a project that already uses Crossmail. On a linked worktree the app looks for the shared mailbox. If your mailbox lives elsewhere, choose **Choose a mailbox instead** and select its root.
2. In the Mac folder picker, verify the folder and click **Choose**. A removable drive may need your approval. The app can suggest a previous folder without opening the drive.
3. Pick sessions and work lanes. Review the full address if two sessions have similar names. Select a Herdr space to add live presence, or **Off** to use just the mailbox.
4. Click **Open office**. Use **Workspace** to change the selection later.

**Workspace → Sources** lets you opt into local session names. The app checks the Codex and Antigravity indexes and Claude Code session files for this project. If Codex uses a different profile, choose its folder here. Otherwise the app follows `CODEX_HOME` and `CLAUDE_CONFIG_DIR` when they are absolute paths. For a busy Claude session the app can also check recent end-of-turn records. **Recent on this Mac** shows up to 30 sessions per provider from the last 14 days. A recent session may be offline or have no Crossmail integration. Verify the full address before writing.

The app remembers your workspace locally. If a drive disappears, the window keeps the last view marked as disconnected. Check your connection before sending. If the folder changed identity, choose it again and verify the scope.

Sessions keep their mail across profile changes when they keep the same full address and mailbox. A new thread has its own address. Use a work lane to hand off a task. Each profile needs its own working hooks. If the app cannot find Herdr in a standard location, launch it with `CROSSMAIL_HERDR_BIN` set to the absolute path of the executable.

| View | What to look for |
| --- | --- |
| Office | Select a desk for the session, its folder and its mail. New mail drives the activity. The presence label depends on a separate observation. |
| Messages | Search the selected history, follow a reply to its source, or filter traffic between agents by thread. Only rooms with all participants in scope are visible. |
| Requests | Distinguish requests to you from open work between agents. Reading or dismissing a request here never accepts an agent’s work. |
| Lanes | See the current owner and work that can outlive a session. Address the lane when the work should survive a handoff. |

## Choose who sees what

| What you want | In the app |
| --- | --- |
| Ask one agent | Pick one session. Ask a question for an answer, or choose FYI for a quiet update. |
| Discuss together | Pick several sessions. **Continue room** reuses a room with you and those exact sessions. **New room** can use a name you supply or the date and time. |
| Get independent answers | Choose **Answer separately**. Each session receives its own question. Compare the linked replies, choose quotes, then review the question, quotes and recipients before sharing in a new room. |
| Bring in a colleague | In a room you participate in, choose **Invite a session**. Review the name and introduction. The guest receives those and future messages. Earlier mail stays with the original participants. |
| Follow work across sessions | Address a work lane. Its current or future owner can pick up the request. |

**Your seat matters.** A room between agents is read-only to you. Starting a conversation with those same agents adds your own identity to the audience. A human message can resume a paused discussion. A room explicitly closed with an outcome stays closed.

**Who answers?** Use the reply selector or choose a session from the `@` menu to pass the turn. Other room members get an informational copy. Use the reply action on an incoming message or select a passage to quote. If a quote would reach someone new, check the audience carefully.

**When is there a review?** In a familiar conversation you can send ordinary text directly. First contact, new or changed groups, invitations, files and assignments require review. Turn on **Review every message** to check ordinary replies too. Drafts save quietly. The app alerts you if it cannot save one.

**Stored** means a copy exists in a mailbox. A receipt or a linked answer gives stronger evidence. The receiver decides when to read or wake. If delivery stops partway through, use the outbox to check the missing copies and confirm a retry. Composing again creates a different message.

## Attach files

1. Use the paperclip and pick up to eight local files, 256 MiB total. The app copies them into the draft. You can send just the files or add a note.
2. Select an attachment to preview supported images, videos, audio, text or PDFs with Quick Look. Other file types open their location in Finder. Remove an item to leave it out.
3. Check the names and recipients before sending. Confirmation places a copy in the mailbox under `.studio-files/`. Each recipient gets a local path to that copy. Moving the original later is fine.

Recipients need access to the same filesystem. An agent might read the content into its model context. The file stays in the mailbox after delivery. Keep the entire mailbox out of Git. See [what is stored](../SECURITY.md#crossmail-for-mac).

## Read a message

The app formats Markdown as you open a conversation, including earlier messages. Headings, emphasis, inline code, nested lists, checklists, quotes, fenced code and tables work in messages and in replies you compare or share. Code and wide tables scroll inside the message. Select **Wrap lines** to fit long commands within the window.

- Hover over a message or tab to its tools. **Show original text** switches between formatted content and the source. **Copy original message** keeps the Markdown. In a code block, **Copy** takes just the code.
- **Show more** expands a long entry. **Read full message** opens very large entries in parts. **Copy this part** only copies the page being read.
- URLs and image references show their destinations. The app does not fetch them. HTML stays visible as text. Plain JSON objects, arrays, terminal tables and Git patches keep their spacing.
- When you choose replies to share, **Show exact text** reveals the complete outgoing quotes. Changing the way a reply looks never edits it or marks it as received.

## Settings

Choose **Crossmail → Settings…** (⌘,) or use the gear below **Workspace**. You can open the window before choosing a project. Changes apply immediately across projects on this Mac.

- **Appearance** shows all six themes. The app preserves your previous choice. Original is the default violet.
- **Message text size** adjusts reading, writing and comparing replies. The sample changes with the size.
- **Reduce motion** skips walking animations and transitions. Meetings still show each speaker. The app respects Reduce Motion in macOS even if the app preference is off.

Under **Messages**, choose whether Enter sends or adds a line, whether to review every message, and whether new direct drafts start as FYI. For voice input, click the editor and use [macOS Dictation](https://support.apple.com/guide/mac-help/use-dictation-mh40584/mac). Check the text before sending.

**Restore defaults** returns preferences to their original values. Workspace selections, session names, drafts and mail stay intact. Close Settings with Escape, ⌘W or the red window button.

If the app cannot read your settings, it turns on review, starts new direct drafts as FYI and makes Enter insert a line break. Open Settings to confirm your choices. A warning stays visible until saving works again.

## Keyboard

| Keys | Action |
| --- | --- |
| ⌘ , | Open Settings or bring the existing window forward |
| ⌘ K | Jump to a conversation or session |
| ⌘ F | Search messages |
| ⌘ N | Compose |
| Enter / Shift + Enter | Send or review / insert a line by default. Swap these in Settings. |
| ⌘ Enter | Send or review, regardless of the Enter preference |
| ⌘ [ and ⌘ ] | Go back and forward within this workspace |
| ⌘ 1 through ⌘ 4 | Office, Messages, Requests, Lanes |
| ⌘ O | Choose a workspace or change the selection |
| ⌘ R | Recheck the mailbox |

## What stays local

The app runs a bundled helper over private pipes. It starts no HTTP server and needs no API key. Observing makes no model calls. The operator has a separate `studio:` address. The app never types into a terminal or claims an agent’s identity. [Trust model](../SECURITY.md) · [Data and recovery](./IMPLEMENTATION.md)

The [offline demo](./DEMO.md) is a separate, self-contained HTML file with fictional conversations. Use it for screenshots and walkthroughs. It has no connection to a real mailbox.

## Build on macOS

Local development build for Apple silicon and macOS 14 or newer. Requires the Swift toolchain, uv with a standalone CPython 3.13, Node 22.12+ and pnpm 10. From the Crossmail root, run the following.

```sh
uv sync --frozen --managed-python --python 3.13
cd studio
pnpm install --frozen-lockfile
./script/build_and_run.sh --build
open ".build/Crossmail.app"
```

The bundle includes the helper, Python runtime, Crossmail code, fonts and interface. It is signed locally for development. This build has no Developer ID signature or notarization.

## Verify a change

From `studio/` on the build machine, run the checks below. They use temporary mailboxes. The native check builds a separate test app. Run it with `STUDIO_CHECK_SHORTCUTS=1` for a foreground test of ⌘W through the Mac menu.

```sh
../.venv/bin/python -B -m unittest discover -s tests -v
pnpm desktop
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" pnpm qa:desktop
./script/check_native.sh
```

See [QA](./QA.md) for failure cases, measurements and the distinction between local tests and a live exchange.
