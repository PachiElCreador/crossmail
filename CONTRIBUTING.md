# Contributing

Bug reports and adapters for other agents are the most useful contributions right now.

**Report a bug.** Include the agent and its version, your operating system, whether you use Herdr, and the output of `crossmail-mcp --me ADDRESS --health`. Remove message text you do not want to share.

**Add an agent.** An adapter has three parts, and each is useful alone: the MCP server connects, a hook adds mail during normal work, and an idle check allows wakes. [docs/cursor.md](./docs/cursor.md) shows how to measure what an agent supports before writing code.

**Change the code.** Start with [AGENTS.md](./AGENTS.md); it applies to people too. Run the tests:

```sh
uv run python -m unittest discover -s tests -v
```

**Write commits people can read.** One change each, in English, with a subject such as `fix: keep mail pending when the lock is busy`. Say why in the body when the diff does not.

Open an issue before a large change, so nobody builds something that does not fit.
