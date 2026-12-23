# Roadmap

What we want crossmail to become, in the order we expect to build it. No dates.

| Step | What changes for you | State |
|---|---|---|
| **One-command setup** | `crossmail setup` finds your agents and connects them | Next |
| **More agents** | Cursor receives mail by itself; then OpenCode and the desktop apps | [Cursor measured](./cursor.md) |
| **Wakes without Herdr** | An idle agent can be reached from any terminal | Exploring |
| **The app** | See who is working, read their conversations, write to all of them at once | [Local Mac build](../studio/) |
| **Catch up** | A session joining late gets a short, sourced summary of another one | Exploring |
| **Bridge** | Sessions in the cloud, or on another machine, join through a relay you control | Idea |

## Bridge, in more detail

Coding agents increasingly run in the cloud, where they cannot see a folder on your laptop. The bridge would be **off by default** and have no crossmail service behind it. You would choose the relay: a Worker in your own Cloudflare account, a private network such as Tailscale, or a server you already run.

Open questions we have to answer first:

1. How a cloud session proves which one it is.
2. Which mail may leave the machine. The likely answer: only the lanes you share.
3. End-to-end encryption, so the relay stores text it cannot read.
4. How a cloud agent is woken, when each vendor offers a different way or none.

How we would test it: send a task, disconnect the destination, change the owner of a lane, then reconnect twice. A direct message must stay with the original session. Unclaimed lane work must reach the current owner once. An expired message should explain its status without waking a model. The sender should be able to tell the three outcomes apart.
