# Crossmail for Mac · offline demo

Open the built HTML locally. This version uses synthetic data. For the local Mac app, see the [app guide](./README.md). It has no mailbox connection, native shell, analytics or model calls.

## Build

Use Node 22.12+ and pnpm 10 from this folder.

```sh
pnpm install --frozen-lockfile
pnpm build
```

The result is `dist/index.html`, with code, artwork, fonts and notices embedded. To develop locally run `pnpm dev`.

## Try the office

1. **Office** opens on five sessions across two teams. Hover or focus a robot for its current role, status and folder. Choose **Replay meeting** or the table to watch the export team walk over, discuss the fixture and return to their desks. End the replay at any point to send them back. Select a speech bubble to open that conversation. The scene is still between replays and respects reduced motion.
2. Select **CSV export** or **City search** under **Teams** to write inside a room. Select a robot to open a direct chat. The session details let you change a portrait. On narrow screens use **Toggle details**.
3. Under **Waiting for you**, reply to the quoted search question or assign the import check. Opening a room leaves the question pending. Assigning work still requires acceptance. **Work lanes** keeps ownership history and notes for a future owner.
4. **New message** starts with no recipients. Pick several to create a shared room or choose **Answer separately** for a copy in each direct thread. **FYI** is a delivery preference independent of the audience. No session receives a real message.
5. **Messages** includes unread filters, search, replies and audience inspection. Switching rooms keeps drafts separate. Reload or select **Reset demo** to clear the sample workspace.

## Compare private replies

Open **Messages** and choose the CSV question under **Compare replies**. You can also open the built file with `?compare` or name it `Compare.html`.

1. Check the three answers side by side. The arrow beside a session opens the original direct chat.
2. Select one or more replies and choose **Bring to table**. Review the question, selected replies and everyone who will see them. **Edit selection** returns without sharing.
3. **Create room and share** opens a new room for all original recipients, including anyone whose reply you left out. Only the question and selected quotes enter the room. Later answers remain private.

Try your own question with **New message** and **Answer separately**. Choose **Compare replies**, then **Simulate reply** to enter sample text for each session. All data stays in the demo. Repeating the same question creates a separate comparison.

## Read Markdown

Open **CSV export** to see inline code. Enter a sample Markdown reply in the demo or in a private comparison. Hover over a message for **Show original text** or **Copy original message**. Pasting text into the demo never sends it to a mailbox. Code and table styling follows your theme.

## Appearance

Open **Settings** in the sidebar or press ⌘, on Mac or Ctrl+, elsewhere. The demo uses a dialog within the page. The Mac app opens its own window. Under **Appearance**, choose a theme or move between themes with the arrow keys. Escape closes Settings. Original, the first violet palette, is the default. Graphite pairs neutral surfaces with violet accents. Lagoon brings back the blue theme from the second study. Apricot, Sage and Silver offer warm, green and neutral alternatives. The office artwork, agent colors and status signals stay consistent.

The demo stores only the theme, message text size and motion preference in browser storage. If storage is unavailable, changes last for this page. **Restore defaults** resets appearance. **Reset demo** resets the fictional conversations. Open the built file with `?appearance&theme=original` to start the comparison, or add `&team=export` to open the team chat. Saving the file as `Palettes.html` also opens the comparison controls.

## Reproduce the checks

Set `CHROME` to a local Chromium executable, or use the browser that matches the installed Playwright Core. `OUT` defaults to `dist/check`. Run after building.

```sh
pnpm qa
node scripts/palettes.mjs
node scripts/comparison.mjs
node scripts/tour.mjs
```

The first command checks the offline views, then writes screenshots. The second checks palette contrast, storage, keyboard navigation, responsive sizing and drafts across themes. The third checks reply isolation, partial results, recipients and the sharing preview. The last records a short WebM walkthrough using Playwright’s installed video encoder. `pnpm art` regenerates the original SVGs from [the illustration source](scripts/art.mjs). Inspect generated changes before committing.
