# Crossmail for Mac · implementation

The offline preview stays available as a single HTML file. The Mac app runs the same React artwork in a native window. It owns project selection and connects to a local helper over private pipes. The helper loads the bundled Crossmail modules, never source code from a selected repository. No network listener, hosted account, model, analytics, or composer automation.

## Invariants

- A workspace is one verified project mailbox and an explicit set of addresses. Team names, pane positions, folders, and job titles do not confer access. A session is identified by its full address. Herdr is optional and only supplies a current observation.
- Observe without locking or writing the mailbox. Keep operator preferences, drafts, local read state and recoverable sends in a private directory outside the repository. Never record a receipt as a side effect of viewing a message. A partial read cannot establish completion.
- The app speaks only for its own `studio:` address. The local mailbox has no authentication. The tool cannot grant a human's permissions to an agent. Observed agent chats are read-only. Start a separate conversation to join.
- Preview the exact audience and text before sending. A deliberate send can commit an unchanged plain message to an existing audience. A first contact, new readers, files and assignments need a separate review. Deliver groups through Crossmail talks, with one person to answer and the others informed. Independent requests use separate ordinary questions. Compare by exact reply links. Only explicitly selected quotes and the question enter a new room.
- Stage each approved send before the first write, recover with the same request IDs, and never automatically replay an incomplete send. Never send from a stale scope or if a quote changed after preview.
- Preserve the violet office, compact layout, session-first labels, real keyboard navigation and reduced motion. Activity is based on mail events. Status is based on current harness evidence. These signals can disagree.

## Data flow

The native app presents a local WKWebView. The web content can request structured operations such as `detail`, `search`, `preview` and `confirm`. Selecting a folder always goes through AppKit. The native side starts the bundled interpreter in isolated mode, uses a private request/response pipe and enforces time limits. The WebView cannot select an arbitrary executable. The QA-only driver compiles into a different application.

Settings opens a single secondary AppKit window and loads the same bundled HTML in a nonpersistent WebView. Its only port reads or replaces the theme, reading size, motion and composer preferences through the primary view, or closes the window. It has no mailbox handler. Closing it releases the view.

The primary view reads `preferences.json` from the private state directory before mounting a composer. On first use it imports the earlier WebKit preferences, including the single-theme key. The app replaces all six fields atomically, in order, and checks for a pending save on quit. If the record is unreadable, Studio shows a warning, requires review and starts new direct messages as FYI with Enter set to insert a newline. The demo keeps its preferences in browser storage.

A selection is a project, its resolved mailbox, a set of full session addresses and optional lane slugs. Picking another scope rotates the helper’s workspace identifier and clears the navigation history. The folder chooser lists contacts to make a selection possible. The conversation view requires both endpoints in scope or a selected endpoint and the local operator. Room access requires all members in scope. A hidden endpoint count is a prompt to inspect the selection, never a grant of authority.

- **Session.** Exact addresses determine routing. Names, character variants and desk positions are presentation. Select a Herdr space for a best-effort observation of names, folders and activity. A missing observer means presence is unknown. It never proves that a process is dead.
- **History.** The reader follows the mailbox’s atomic publish convention. It scans inbox before archive, reconciles duplicates and groups room copies by operation. It does not consume inbox messages or change receipt states. Directory identity and modification times identify boxes to re-read. A manual refresh rechecks the underlying files.
- **Attention.** An acknowledgement and a linked answer are different events. An assignment may have a progress report and still be open. The app separates operator requests from exchanges it only observes. A local read marker advances for the visible end of a conversation while the window is focused.
- **Work lane.** A lane can wait for a future owner. Selecting it does not include the owner's other history. Opening a direct thread does not make a new agent the owner of a former session.

### Session sources

The identity key is the complete address. An optional [directory](./bridge/directory.py) reads project-scoped names and dates from local Codex and Antigravity stores and bounded sections of Claude Code session logs. It does not treat a prompt as a title. Recent means observed within the last 14 days, up to 30 candidates per provider. An address seen in mail, a project title and a current Herdr observation have different meanings.

When that option is on and Herdr reports a selected Claude Code session as working, the helper can inspect up to 256 KiB at the end of its project-verified log for a completed turn. The result is cached by file identity and version. Missing, stale or conflicting observations cannot establish availability. History, delivery and lane ownership remain independent.

## Message rendering

The browser and Mac builds share a renderer. Marked tokenizes GitHub-flavored Markdown with soft breaks preserved. React renders a fixed set of elements from those tokens. The renderer never mounts HTML, URLs, styles, images or links from the message. A literal `<br>` can become a line break. Character references in prose use the reader’s control-character policy. All dependencies and licenses ship in the local bundle.

History, comparison and quoted replies render the original body from the reader. It normalizes line endings and neutralizes control characters before display. A folded excerpt never offers a partial code block for copying. Individual parts of exceptionally long messages render independently. A fence can span two parts, so each part also has a source view. Source, expansion, line wrapping and clipboard actions stay in the view. Short summaries never supply content for a write.

The reader bounds page size. The renderer also bounds lines, markup density, table size, node count and nesting. For unusually dense or malformed input it can switch to selectable source. Plain patches and JSON retain indentation. Box drawings in prose use a preformatted block. In the absence of clipboard permission the user can select and copy text directly.

## Send and recover

1. A send goes through a preview. This resolves addresses, original messages, room participants and the exact approved text. A preview alone does not deliver mail.
2. Confirmation uses the current scope and an in-memory preview identifier. A changed source quote, invalid recipient or closed room invalidates the relevant action. An edit after review cannot change the approved body. A newer draft survives that send. Reopen the review if the source changed.
3. The helper saves the approved operation and stable identifiers before writing mail. It uses Crossmail’s own mailbox, talks and lanes code. Direct and independent messages support **Next turn** or **FYI**. The app never writes to a terminal or forces a model turn. What happens when an adapter sees an incoming envelope is determined by that receiver.
4. One delivery may be committed before another fails. Existing copies are checked on recovery. An incomplete send stays available for explicit retry. Closing and reopening the app does not replay it. If confirmation is lost, check the recovered state before deciding to send again.
5. Ask separately creates independent directed questions. The comparison follows exact reply links. Sharing creates a new shared room with the original question and approved quotes. This is a new audience, so inspect the whole membership and text, including names, before confirming.

The private state directory is `~/Library/Application Support/Crossmail/`. It contains one local operator identity, the last folder, per-workspace settings, read cursors, conversation drafts and recovery records. Completed ordinary messages remain in Crossmail. Comparisons and sharing records persist so the app can reconstruct their relationships. A process lock prevents two copies of the app from racing on those files. Do not remove the directory to clear unread marks. Removing the identity also removes the local association with its existing messages.

### Rooms and files

- A group is an exact set of addresses, including the operator. Continue a live discussion before offering a paused one. A regular agent cannot extend the time or turn budget this way. A human can renew it unless a live room already covers that audience or the discussion was explicitly closed.
- A guest receives a reviewed topic, an introduction and subsequent mail. The writer rechecks the expected topic and membership under the talk lock. Each recorded turn fixes its audience. Retrying a partially delivered turn uses those members, even if the room has grown. The source of a reply is the operator’s own copy of the turn, including an informational copy.
- The native picker supplies file paths. The helper copies regular files to private staging and records sizes and SHA-256 digests. File contents stay out of the JSON and the model prompt. On confirmation the helper verifies and places one copy per attachment in `.studio-files/` under the mailbox before the first envelope. Each envelope carries metadata and a plain local path for existing clients. A reader may decide to open it separately.
- The app never opens a path supplied by a message. It validates the local manifest and content before previewing its own selections. Draft cleanup preserves pending and published copies. An aborted send can remove its new files only when no turn was recorded. A partial delivery retains its approved files and request IDs for explicit recovery.

## Bounds in this build

| Resource | Bound |
| --- | --- |
| Workspace selection | 40 sessions and 80 lanes |
| Recipients per new send | 5, with up to 5 selected replies when sharing |
| Outgoing body | 32,000 characters |
| Local files | 8 per send, 256 MiB combined |
| Mail scan | 20,000 records or 96 MiB, 2 MiB per file |
| History | Up to 50 messages per page, with a size budget. Large bodies load in chunks of 64,000 characters. |
| Message search and per-pair topic list | Up to 100 results each |
| New room defaults | 12 turns, 30 minutes |
| Navigation | Up to 32 recent moves within the selected workspace |

Narrow the selection if a view exceeds the local limits. Incomplete records and unverified room copies are surfaced as such. The app does not infer that every recipient got a message from the existence of one copy.

## Code map

| Area | Entry points |
| --- | --- |
| Build and local signature | [build_and_run.sh](./script/build_and_run.sh), [stage.py](./script/stage.py) |
| Mac window, picker and helper | [main.swift](./native/main.swift), [Bridge.swift](./native/Bridge.swift) |
| Appearance across projects | [Settings.swift](./native/Settings.swift), [Settings.tsx](./src/Settings.tsx), [preferences.ts](./src/preferences.ts) |
| Message formatting | [markdown.ts](./src/markdown.ts), [MessageText.tsx](./src/MessageText.tsx), [markdown.css](./src/markdown.css) |
| Workspace and observation | [service.py](./bridge/service.py), [reader.py](./bridge/reader.py) |
| Write path and drafts | [outbox.py](./bridge/outbox.py), [drafts.py](./bridge/drafts.py), [attachments.py](./bridge/attachments.py) |
| Live interface and contracts | [desktop.tsx](./src/live/desktop.tsx), [api.ts](./src/live/api.ts) |
| Walkthrough and checks | [App guide](./README.md), [QA](./QA.md), [demo](./DEMO.md) |
