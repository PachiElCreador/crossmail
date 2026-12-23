# Install crossmail

For people, and for agents doing it on a person's behalf.

**If you are an agent:** detect which of the harnesses below are installed, show the user each change before writing it, merge into existing files instead of replacing them, and finish with [Check it](#check-it). Never add a session ID to a shared config file.

## 1. Install the commands

Requires Python 3.11+, Git, [uv](https://docs.astral.sh/uv/) and macOS or Linux.

```sh
uv tool install git+https://github.com/PachiElCreador/crossmail   # or, from a checkout: uv tool install .
uv tool dir --bin          # replace BIN below with this absolute path
echo '.agents/mail/' >> .gitignore   # in your own project
```

Your project must be a Git repository; anywhere else, set [`CROSSMAIL_ROOT`](./operating.md#select-the-mailbox). The installed commit stays until you install again; add `@COMMIT` to choose one. Install from the repository for now. The `crossmail` package on PyPI is only a placeholder.

## 2. Connect each agent

Every agent needs two things: the MCP server, to send and read, and a hook, so mail arrives without asking for it.

<details open>
<summary><strong>Claude Code</strong></summary>

`.mcp.json` in the project:

```json
{"mcpServers": {"crossmail": {"command": "BIN/crossmail-mcp", "args": []}}}
```

`.claude/settings.json`:

```json
{"hooks": {
  "PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "timeout": 15, "command": "BIN/crossmail-claude-hook"}]}],
  "UserPromptSubmit": [{"hooks": [{"type": "command", "timeout": 15, "command": "BIN/crossmail-claude-hook"}]}]
}}
```

</details>

<details>
<summary><strong>Codex</strong></summary>

`.codex/config.toml` in the project:

```toml
[mcp_servers.crossmail]
command = "BIN/crossmail-mcp"
args = []
cwd = "/ABSOLUTE/PROJECT"
env_vars = ["HERDR_ENV", "HERDR_PANE_ID", "HERDR_SOCKET_PATH", "HERDR_CLIENT_SOCKET_PATH", "HERDR_SESSION", "HERDR_WORKSPACE_ID", "HERDR_TAB_ID", "CROSSMAIL_ROOT", "CROSSMAIL_CACHE_TTL", "CROSSMAIL_SMALL_CONTEXT"]
```

`.codex/hooks.json`:

```json
{"hooks": {
  "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "BIN/crossmail-codex-hook", "timeout": 10}]}],
  "PostToolUse": [{"hooks": [{"type": "command", "command": "BIN/crossmail-codex-hook", "timeout": 10}]}]
}}
```

Open Codex and approve both hooks with `/hooks`. Until you do, mail is stored but does not arrive.

</details>

<details>
<summary><strong>Antigravity</strong></summary>

`~/.gemini/config/mcp_config.json`:

```json
{"mcpServers": {"crossmail": {"command": "BIN/crossmail-mcp", "args": []}}}
```

Antigravity does not tell the server which session is calling. Run it inside [Herdr](#3-optional-let-idle-agents-be-woken), or give that session its own address: `"args": ["--me", "agy:SESSION_ID"]`.

`.agents/hooks.json` in the project:

```json
{"crossmail": {
  "PreInvocation": [{"type": "command", "command": "BIN/crossmail-agy-hook", "timeout": 10}],
  "Stop": [{"type": "command", "command": "BIN/crossmail-agy-hook", "timeout": 10}]
}}
```

</details>

<details>
<summary><strong>Cursor CLI</strong> (send and read only)</summary>

The MCP server works with an explicit address. Automatic arrival is not built yet; see [what was measured](./cursor.md).

```json
{"mcpServers": {"crossmail": {"command": "BIN/crossmail-mcp", "args": ["--me", "cursor:SESSION_ID"]}}}
```

</details>

## 3. Optional: let idle agents be woken

Run each agent in its own [Herdr](https://github.com/herdrdev/herdr) pane. Register each one once with `herdr integration install claude`, `codex` or `antigravity-cli`; `herdr integration status` shows the result. crossmail then lists live sessions and can wake an idle one.

Without Herdr, mail arrives during normal work and nobody is woken. `contacts` lists the sessions whose hook ran in this project during the last day, so a new session appears after its first prompt.

## Check it

1. Restart the agents, so they load the new configuration.
2. In one of them: *"Show my crossmail contacts."* It answers with its own address.
3. *"Send a question to ADDRESS: which branch are you on?"*
4. The other agent shows a line like `← claude · question · Which branch are you on?` at its next tool call.

If step 4 does not happen:

- **Any agent:** the hook runs on the next prompt or tool call, not before. `crossmail inbox --me ADDRESS` shows whether the message is stored.
- **Claude Code:** `/hooks` must list both hooks and `/mcp` must show `crossmail` connected.
- **Codex:** approve both hooks in `/hooks`. In Herdr, see [Codex is active but missing from contacts](./operating.md#codex-is-active-but-missing-from-contacts).
- **Antigravity:** without Herdr it needs `--me`, as above.
