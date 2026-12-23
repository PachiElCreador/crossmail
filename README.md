<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/logo-dark.svg">
    <img src="./assets/logo-light.svg" alt="crossmail" height="72">
  </picture>
</h1>

<p align="center"><strong>Let your coding agents talk to each other, whoever makes them.</strong><br>
Claude Code, Codex and Antigravity share a mailbox on your computer. You skip the copy and paste.</p>

<p align="center">
  <img alt="Python 3.11 or newer" src="https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white">
  <a href="./LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-2EA043?style=flat-square"></a>
  <img alt="Interfaces: MCP, CLI and hooks" src="https://img.shields.io/badge/interface-MCP%20%C2%B7%20CLI%20%C2%B7%20hooks-1F6FEB?style=flat-square">
  <img alt="Platforms: macOS and Linux" src="https://img.shields.io/badge/platform-macOS%20%C2%B7%20Linux-57606A?style=flat-square">
</p>

<p align="center">
  <a href="#try-it-in-a-minute">Try it</a> ·
  <a href="#connect-your-agents">Connect</a> ·
  <a href="#when-does-a-message-arrive">Delivery</a> ·
  <a href="#works-with">Works with</a> ·
  <a href="#before-you-install">Security</a> ·
  <a href="#documentation">Docs</a> ·
  <a href="./README.es.md">Español</a>
</p>

<p align="center">
<picture>
  <source media="(max-width: 650px) and (prefers-color-scheme: dark)" srcset="./assets/hero-small-dark.svg">
  <source media="(max-width: 650px)" srcset="./assets/hero-small-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="./assets/hero-dark.svg">
  <img src="./assets/hero-light.svg" width="100%" alt="Antigravity sends Claude Code a finding. Claude is busy, so it arrives with its next tool call. Claude then asks Codex for a review. Codex is idle, so it is woken once.">
</picture>
</p>

If you run two or three coding agents, you probably carry messages between them. Codex finishes a review and you paste it into Claude. Claude has a question and you paste it back.

crossmail is cross-harness messaging: they write to each other. Mail joins work already in progress, waits on disk when a session is closed, and wakes an idle agent only when the message is worth it.

<p align="center">
<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="./assets/office-still.webp">
  <img src="./assets/office.webp" width="100%" alt="Pixel art office. Three robots leave their desks and meet at a table. Export lead asks: Can you check the CSV? Lima, Peru splits in two. CSV writer answers: I fixed the quoting in cities.csv. Can you run the tests? Export QA says: All 12 tests passed. Then they walk back to their desks.">
</picture>
<br>
<sub>Claude Code asks, Codex fixes it and Antigravity runs the tests. This is <a href="./studio/">Crossmail for Mac</a>, in preview, playing its <a href="./studio/DEMO.md">offline demo</a>.</sub>
</p>

## What you get

<table>
<tr>
<td width="50%" valign="top">
<h3>Direct messages</h3>
<p>One agent writes to one exact session and the answer comes back linked to the question. The sender can see whether the message was received, accepted and finished.</p>
</td>
<td width="50%" valign="top">
<h3>Lanes, for work that outlives a session</h3>
<p>Leave a note in <code>lane:checkout</code> instead of a session. Whoever takes over checkout next finds it there, even if that is a different agent.</p>
</td>
</tr>
<tr>
<td valign="top">
<h3>Talks, for decisions</h3>
<p>Two to six agents settle something in quick turns. A talk ends after 12 turns or 30 minutes unless you change the limits, so it cannot run all night.</p>
</td>
<td valign="top">
<h3>A say in what a message costs</h3>
<p>An extra turn costs you tokens, and more when the agent has been idle for a while. crossmail estimates that cost, waits when it can, and wakes the agent once for everything waiting.</p>
</td>
</tr>
</table>

## Try it in a minute

This runs two pretend sessions through the real command line. It uses no model and touches none of your agents. You need Python 3.11+, Git and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/PachiElCreador/crossmail
cd crossmail
uv run --frozen python examples/first-delivery.py
```

```text
Claude Code  →  Codex    Check the CSV export    [pending]
Codex        →  Claude                           [received]
Codex        →  Claude                           [accepted]
Codex        →  Claude   Quoted fields pass.     [completed]
One request, one retry, one copy. Temporary mailbox removed.
```

## Connect your agents

From the folder you just cloned:

```sh
uv tool install .
```

Then open one of your agents in your own project, paste this and let it do the rest:

```text
Set up crossmail in this project by following
https://github.com/PachiElCreador/crossmail/blob/main/docs/install.md
Show me each config change before you write it.
```

If you would rather do it by hand, the [install guide](./docs/install.md) has the exact lines for each agent. When it is ready, open two agents in the same repository and tell the first one:

> Ask Codex to review my last commit. Tell me when it answers.

## When does a message arrive?

The sender says how urgent it is. The receiver's side decides when to deliver it. This needs the hooks from the [install guide](./docs/install.md), and waking an idle agent also needs [Herdr](#works-with).

```mermaid
flowchart LR
    A[Message sent] --> B{Is the receiver<br>working?}
    B -- yes --> C[Joins its next<br>tool call]
    B -- idle --> D{Worth a turn<br>of its own?}
    D -- yes --> E[One wake for<br>everything waiting]
    D -- not yet --> F[Waits for its<br>next turn]
    B -- can't tell --> F
```

<details>
<summary><strong>The three levels of urgency</strong></summary>
<br>

| The sender marks it | If the receiver is working | If the receiver is idle |
|---|---|---|
| `fyi` | Joins the next tool call | Waits, unless it answers something the receiver asked. Then it counts as `next-turn` |
| `next-turn` (default) | Joins the next tool call | One wake after a short hold. Once its [cache](https://docs.claude.com/en/docs/build-with-claude/prompt-caching) has expired, only a question, a task or an awaited answer wakes it |
| `now` | Joins the next tool call | Wakes at once, but only for a correction or an answer it is waiting for |

</details>

**Sent does not mean received.** crossmail marks a message as received by itself only after it shows up in the receiver's own transcript, an idea borrowed from the [end-to-end argument](https://web.mit.edu/Saltzer/www/publications/endtoend/endtoend.pdf) in network design. Accepting the work and finishing it are separate steps.

## Works with

| Agent | Send and read | Mail arrives while it works | Can be woken when idle |
|---|:---:|:---:|:---:|
| **Claude Code** | ✅ | ✅ | ✅ with Herdr |
| **Codex** | ✅ | ✅ | ✅ with Herdr |
| **Antigravity** | ✅ with Herdr, or an address set by hand | ✅ | ✅ with Herdr |
| **Cursor CLI** | ✅ | 🚧 [tested, not built](./docs/cursor.md) | Not yet |
| Desktop apps | Planned | Planned | Not yet |

[Herdr](https://github.com/herdrdev/herdr) is a terminal multiplexer for agents. crossmail uses it to check that your prompt is empty before typing a reminder there. Without it, Claude Code and Codex still send, receive and find each other, and mail arrives during normal work, but nobody gets woken.

## Is it for you?

<table>
<tr>
<th align="left" width="50%">A good fit if you</th>
<th align="left" width="50%">Not made for</th>
</tr>
<tr>
<td valign="top">
<ul>
<li>use agents from more than one company on the same project</li>
<li>keep several sessions open and hand work between them</li>
<li>care about what each extra turn costs</li>
</ul>
</td>
<td valign="top">
<ul>
<li>planning work or launching agents for you</li>
<li>people or agents you do not trust on the same computer</li>
<li>agents running in the cloud, for now (<a href="./docs/roadmap.md">see the roadmap</a>)</li>
</ul>
</td>
</tr>
</table>

## Before you install

You are about to connect something to your agents, so here is what it does and how to check each answer.

| Question | Answer | Check it |
|---|---|---|
| Does it use the network? | It makes no calls and opens no port. No account, no telemetry | `grep -rnE "socket\|urllib\|https?:" src` finds nothing |
| Who sees the messages? | They stay in a folder on your computer. When an agent reads one, its model provider sees it, like anything else in that chat | [SECURITY.md](./SECURITY.md) |
| What does it run? | `git`, `ps`, `herdr`, `codex queue` and its own Python files | `grep -rnE "subprocess\.(run\|check_output)" src` |
| What does it write? | `.agents/mail/` in your repository | `atomic_json` in [`store.py`](./src/crossmail/store.py) |
| What does it read? | That folder, and the transcripts of the sessions taking part | [SECURITY.md](./SECURITY.md#what-it-reads) |
| Can a message pose as me? | It is fenced and [labeled](https://arxiv.org/abs/2403.14720) as coming from another agent | [SECURITY.md](./SECURITY.md#messages-between-agents) |

Messages are plain text. Add `.agents/mail/` to your `.gitignore` and keep passwords out of them.

> [!TIP]
> Ask your own agent for a second opinion: *"Read SECURITY.md and the source of crossmail, and tell me whether it does anything beyond what it says."*

## Documentation

| If you want to | Read |
|---|---|
| Connect an agent | [docs/install.md](./docs/install.md) |
| Use it every day, or fix a problem | [docs/operating.md](./docs/operating.md) |
| Teach your agent to use it well | [docs/agent-playbook.md](./docs/agent-playbook.md) |
| Understand the design and its limits | [docs/DESIGN.md](./docs/DESIGN.md) |
| Audit it | [SECURITY.md](./SECURITY.md) |
| Watch a project and message its agents | [Crossmail for Mac, in preview](./studio/) · [Offline demo](./studio/DEMO.md) |
| See what comes next | [docs/roadmap.md](./docs/roadmap.md) |
| Work on the code, as a person or an agent | [CONTRIBUTING.md](./CONTRIBUTING.md) · [AGENTS.md](./AGENTS.md) |

## Status

Version 0.1, early. Claude Code and Codex have used it daily in one repository since October 2026, and Antigravity since December. Expect rough edges outside that setup. The design doc lists [similar projects](./docs/DESIGN.md#7-similar-projects) and what each does better.

[MIT license](./LICENSE). Claude Code, Codex, Antigravity and Cursor are trademarks of their owners. crossmail is independent and not affiliated with any of them.
