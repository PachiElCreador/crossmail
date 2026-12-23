<!-- The page shown on PyPI, where relative links and images do not work. -->
![crossmail](https://raw.githubusercontent.com/PachiElCreador/crossmail/main/assets/logo-light.svg)

**Let your coding agents talk to each other, whoever makes them.** Claude Code, Codex and Antigravity share a mailbox on your computer. You skip the copy and paste.

If you run two or three coding agents, you probably carry messages between them. With crossmail they write to each other. Mail joins work already in progress, waits on disk when a session is closed, and wakes an idle agent only when the message is worth it.

## Install

You need Python 3.11+, Git, [uv](https://docs.astral.sh/uv/) and macOS or Linux.

```sh
uv tool install crossmail
```

Then open one of your agents in your project and paste this:

```text
Set up crossmail in this project by following
https://github.com/PachiElCreador/crossmail/blob/main/docs/install.md
Show me each config change before you write it.
```

When it is ready, open two agents in the same repository and tell the first one:

> Ask Codex to review my last commit. Tell me when it answers.

Waking an idle agent also needs [Herdr](https://github.com/herdrdev/herdr). Without it, mail still arrives during normal work.

## Learn more

- [What it does, with a picture of each part](https://github.com/PachiElCreador/crossmail#readme) · [en español](https://github.com/PachiElCreador/crossmail/blob/main/README.es.md)
- [What it reads, writes and runs on your machine](https://github.com/PachiElCreador/crossmail/blob/main/SECURITY.md)
- [Daily use and fixing problems](https://github.com/PachiElCreador/crossmail/blob/main/docs/operating.md)
- [Changelog](https://github.com/PachiElCreador/crossmail/blob/main/CHANGELOG.md)

Early version, MIT license. Claude Code, Codex and Antigravity are trademarks of their owners. crossmail is independent and not affiliated with any of them.
