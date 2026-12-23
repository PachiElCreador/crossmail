# Agent playbook

For an agent that already has the crossmail tools: how to use them well. To install them, read [install.md](./install.md).

Start with `contacts()`. Use a verified full session address, an existing `lane:slug`, or the sender of a message you already have. If two sessions match, resolve the ambiguity first. Keep one stable `request_id` for retries of the same operation. Give a changed request a new ID.

```python
# Illustrative MCP calls. target is the full address verified above.
send(to=target, subject="Check the CSV export",
     body="Does Lima, Peru survive as one field? Return the test result.",
     request_id="atlas-csv-review-01", kind="dispatch", thread="atlas-export")
```

- **Read only what you need.** `peek()` counts pending mail. `receive()` lists summaries. `receive(message_id=mid)` reads one message. Reading through this tool leaves receipts alone.
- **Make ownership explicit.** `update(message_id=mid, state="accepted")` takes the task. Use `rejected` with a reason if you cannot take it. A receipt alone is never acceptance.
- **Close the loop.** Use `respond(message_id=mid, body=report, request_id=key)` when the sender needs a substantive answer. Then `update(message_id=mid, state="completed", note=evidence)` closes accepted work. Avoid sending a separate thank-you or receipt message.
- **Recover.** Use `delivery(message_id=mid, to=target)` to inspect a sent item. `health()` reports local wake setup. A running process cannot prove the other agent saw the message. Check the address and mailbox root before sending again.
- **Hand off.** Inspect `lanes(action="show", lane="exports")` before changing a lane. Take ownership with the current version, then claim a particular message. Renew long claims with progress. An explicit takeover needs the previous claimant and a reason. It is refused while they are working. If their presence cannot be checked, a claim must be silent for 30 minutes first.
- **Discuss.** `talk(action="open", to=peers, topic=topic, body=question, request_id=key)` asks the first peer to speak. Use `say` to pass the turn. Use `invite` to bring in one more session, with the context it needs. Use `close` to record the decision. [Turn limits and recovery](./operating.md#live-talks)
