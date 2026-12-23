# Mac app acceptance notes

Local Apple silicon builds, December 2026. All recorded screens use the fictional Lighthouse project.

## Evidence by layer

| Layer | What passed |
| --- | --- |
| [App tests](./tests/) | Directory identity, worktree resolution, partial history, exact recipient sets, invalidated previews, quoted text, drafts, offline recovery and linked answers. |
| [Crossmail tests](../tests/) | Protocol suite against temporary state, including paused rooms, admission, audience snapshots and topic changes during an invitation. |
| [Client interoperability](./tests/test_mcp_interop.py) | Three local MCP stdio clients with temporary addresses. All three answered a private question. Only two selected quotes entered the shared room. A repeated reply request kept one copy. Another client took the work lane and completed the task. No model was involved. |
| [Desktop UI](./scripts/desktop.mjs) | Chromium runs the desktop bundle with a simulated native transport, real helper and synthetic mailbox. Includes first-contact review, session selection, linked replies, passage quotes, @ selection, invitations, files, history, long bodies, keyboard navigation, resize, source links, two harnesses using the same display name, 40 similar session names, focus retention and a lost confirmation response. |
| [Native UI](./native/Check.swift) | A separate test build runs in AppKit and WKWebView. Snapshots include the office, direct mail, comparison, final audience and text, shared room, work lanes, selection, relaunch and reconnection. The helper was suspended and the app recovered without losing the text typed while disconnected. |
| [Markdown](./src/MessageText.tsx) | Mac and desktop rendering, multiline and multilingual text, mixed formatting, immutable checklists, local-only references, narrow tables and code, source toggles, exact quotes and isolated copy tests. |
| [Settings](./scripts/palettes.mjs) | Single AppKit window, app menu and sidebar, ⌘, and ⌘W, Escape, no mailbox port, offline editing, restore defaults and persisted changes on relaunch. Browser checks cover the previous theme key, the 720 × 520 window, narrow dialogs down to 320 px, blocked storage, arrow keys, reduced motion and preserving the visible message when changing size. |
| [Offline demo](./DEMO.md) | Standalone demo, six palettes, responsive layout, independent replies, keyboard controls, no network. |

## Failure cases worth preserving

- Change the room topic after the operator reviews an invitation, including between preflight and the talk lock. A new guest must not receive an unreviewed name. Invite a guest between the first copy and a retry. The original turn must go only to its original audience.
- Open the same room concurrently from two participants. The losing send must keep the draft and selected files. Reopen the app and verify that no failed operation was silently repeated.
- Send a direct message from a sidebar contact with no history. Check the separate review step. For an established conversation, check Enter, Shift + Enter, composition events, the review preference and the quiet default.
- Attach local media, remove the original, reopen the draft and send from the staged copy. Reject changed copies and links. Retry only the missing recipients. Verify the app never opens paths supplied in agent messages.
- With name lookup off, confirm that local provider indexes are skipped. With it on, include identical names in different projects, missing indexes and a busy Claude session that has a new end-of-turn marker.

- A preview can outlive its original draft. Confirm the approved text. Preserve a newer edit even when the old send succeeds.
- A process can stop after the first recipient or after the last write but before the UI gets a response. Reopen the outbox, verify the missing destinations and resume the approved operation with the same identifiers. Check exactly one copy per recipient.
- A group can end, the owner can change, or an original quote can be edited after review. Revalidate before publication. An unfinished group delivery must not reopen a closed room.
- Reading another pair’s conversation, filtering a busy thread or dismissing a local request must not write an agent receipt. Seeing a progress note must not turn an assignment into a completed task.
- A refresh can race a focused retry button. Trigger a new snapshot between an error and a retry for history, message search and comparison. Check that the original control retains focus and that reloading succeeds.
- Markdown must not change what was sent. Check both views of a quoted reply and preserve the raw text. Try a long message, wide table, indented JSON, diff, terminal output, reference definition and unavailable clipboard. Web copy tests substitute a local buffer and leave the system clipboard untouched.
- Changing text size in a long conversation must preserve the first visible message and offset. At the bottom, keep the latest message visible. Closing Settings must leave the draft and workspace open.
- The last keystroke can precede quitting. Save it, restart and verify it. If saving fails, give the operator a chance to stay and recover the draft.
- Reconnect after a missing observer or failed helper without silently switching projects, Herdr spaces or recipients.

## Observation cost

Reproduce the synthetic check from `studio/` with `../.venv/bin/python -B tests/bench.py --sessions 40 --messages 9600`. This benchmark measures helper work on a local test dataset. Disk pressure, device and message sizes affect the results.

In one run with this dataset the helper restored a workspace in 705 ms, searched in 13 ms and refreshed a single new record in 100 ms (medians). Fifty unchanged checks had a median of 0.69 ms, with no full rescan and no mailbox writes. A manual refresh bypasses the cache. These figures exclude the polling interval, optional presence process, UI and model time. Run the benchmark locally for a comparison.

## Release boundary

Local, ad hoc signed, Apple silicon only. A public installer, notarization, Windows and Linux builds, remote synchronization, and tests with live agents are outside this verification. The demo has no access to real mail. For developer setup and commands see [the guide](./README.md).
