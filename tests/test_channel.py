import json
import os
import time
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from crossmail import herdr, policy, store
from crossmail.channel import Channel, receiver_lease
from crossmail.policy import replied_to, wake_policy
from crossmail.server import Mailbox

A = "codex:11111111-1111-4111-8111-111111111111"
B = "cc:22222222-2222-4222-8222-222222222222"
C = "agy:33333333-3333-4333-8333-333333333333"


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"CROSSMAIL_ROOT": self.tmp.name, "HERDR_ENV": "0"})
        self.env.start()
        for k in ("CLAUDE_JOB_DIR", "CLAUDE_CODE_SESSION_ID"):
            os.environ.pop(k, None)  # running inside a job must not detach the test mailboxes
        store.root.cache_clear()
        self.a, self.b = Mailbox(A), Mailbox(B)
        self.channel = Channel(self.b, [A])
        self.idle = patch.object(Channel, "receiver_busy", return_value=False)
        self.idle.start()  # idle verificado

    def tearDown(self):
        self.idle.stop()
        self.env.stop()
        store.root.cache_clear()
        self.tmp.cleanup()

    def send(self, subject="Synthetic review"):
        mid = self.a.send(B, subject, "Read, accept and complete synthetic test.", "one", kind="correction")["id"]
        return self.meta(mid, urgency="now")

    def meta(self, mid, **meta):
        path = store.boxes(B, "inbox")[0] / f"{mid}.json"
        data = json.loads(path.read_text())
        data["meta"] = meta
        path.write_text(json.dumps(data))
        return mid

    def test_no_implicit_ack_or_repeat(self):
        mid = self.send()
        items = self.channel.pending()
        self.assertEqual(len(items), 1)
        self.channel.seen.add(mid)
        self.assertEqual(self.channel.pending(), [])
        self.assertEqual(self.b.receive(mid)["state"], "pending")

    def test_unapproved_sender_filtered(self):
        Mailbox(C).send(B, "Other", "Ignore", "other")
        self.assertEqual(self.channel.pending(), [])

    def test_recovery_reoffers_only_pending(self):
        mid = self.send()
        self.channel.seen.add(mid)
        self.enterContext(
            patch("crossmail.channel.since_last_wake", return_value=None)
        )  # this tests the evidence, not the rate limit
        self.assertEqual(len(Channel(self.b, [A]).pending()), 1)
        self.b.update(mid, "accepted")
        self.assertEqual(Channel(self.b, [A]).pending(), [])

    def test_crash_duplicate_uses_done_receipt(self):
        mid = self.send()
        original = store.locate(B, mid)
        self.b.update(mid, "accepted")
        store.atomic_json(store.box(B, "inbox") / (mid + ".json"), original)
        self.assertEqual(self.channel.pending(), [])

    def test_identity_rechecked_after_scan(self):
        self.send()
        data = self.channel.pending()[0]
        with patch.object(self.b, "identity", return_value=C):
            with self.assertRaises(ValueError):
                self.channel.notification(data)

    def test_one_receiver_lease_and_recovery(self):
        with receiver_lease(self.b):
            with self.assertRaises(ValueError):
                with receiver_lease(self.b):
                    pass
        with receiver_lease(self.b):
            pass

    def test_idle_receiver_holds_non_urgent_and_never_emits_ack(self):
        report = self.a.send(B, "Progress", "Build queued.", "two", kind="report")["id"]
        self.a.send(B, "Noted", "ok", "three", kind="ack")
        self.assertEqual(self.channel.pending(), [])  # a next-turn message does not wake from this bounded observer
        urgent = self.send()
        with patch.object(self.channel, "receiver_busy", return_value=None):
            self.assertEqual(self.channel.pending(), [])  # unknown status keeps the receiver asleep
        self.assertEqual(
            {d["id"] for d in self.channel.pending()}, {report, urgent}
        )  # a granted now takes the whole batch
        self.assertEqual(self.channel.pending(), [])  # same sender within 600 s: no second wake
        self.assertEqual({d["id"] for d in Channel(self.b, [A]).pending()}, set())  # nor after the channel restarts
        with store.locked():
            store.atomic_json(policy.wake_ledger(B), {A: time.time() - 601})  # rate limit expired
        self.assertEqual(
            Channel(self.b, [A]).pending(), []
        )  # a batch already claimed is not woken again after a restart
        self.assertEqual(len(store.locate(B, urgent)["nudge_attempts"]), 1)
        for bad in ("{", "[]", "true", '{"%s": true}' % A, '{"%s": "x"}' % A):
            policy.wake_ledger(B).write_text(bad)
            self.assertEqual(policy.since_last_wake(B, A), 0.0, bad)  # unreadable rate limit history
        self.assertEqual(Channel(self.b, [A]).pending(), [])  # a damaged ledger cannot grant an extra wake
        attempts = store.locate(B, urgent)["nudge_attempts"]
        self.assertEqual(
            (attempts[-1]["via"], attempts[-1]["wake_class"], attempts[-1]["outcome"]), ("channel", "now", "unknown")
        )
        self.assertEqual(
            set(attempts[-1]["batch_ids"]), {report, urgent}
        )  # durable claim of the batch, same attempt in both
        self.assertEqual(store.locate(B, report)["nudge_attempts"][-1]["attempt_id"], attempts[-1]["attempt_id"])
        with patch.object(self.channel, "receiver_busy", return_value=True):
            self.assertEqual({d["id"] for d in self.channel.pending()}, {urgent, report})  # never include an ACK

    def test_next_turn_hold_and_cache_cap(self):

        base = {"kind": "report"}
        self.assertEqual(("next-turn", 600), wake_policy(base, B))
        self.assertEqual(("next-turn", 3300), wake_policy(dict(base, meta={"hold_seconds": 3300}), B))
        self.assertEqual(
            ("next-turn", 1500), wake_policy(dict(base, meta={"hold_seconds": 3300}), B, cache_ttl=1800)
        )  # ceiling: cache lifetime minus the margin
        self.assertEqual(
            ("next-turn", 600), wake_policy(dict(base, meta={"hold_seconds": True}), B)
        )  # a bool is not an integer
        self.assertEqual(("next-turn", 600), wake_policy(dict(base, meta={"hold_seconds": 59}), B))
        self.assertEqual(("fyi", None), wake_policy(dict(base, meta={"urgency": "fyi"}), B))
        self.assertEqual(("fyi", None), wake_policy({"kind": "ack", "meta": {"urgency": "now"}}, B))
        for bad in ([], {}, ["now"], {"now": 1}):
            self.assertEqual(
                "next-turn", wake_policy(dict(base, meta={"urgency": bad}), B)[0]
            )  # unhashable: no TypeError

    def test_now_is_granted_by_the_receiver(self):

        asked = self.b.send(A, "Q", "?", "x", kind="question")["id"]
        original = store.locate(A, asked)
        reply = {"id": "r", "from": A, "kind": "report", "in_reply_to": asked, "meta": {"urgency": "now"}}
        original = replied_to(reply, B)  # mail send writes the own copy to the sent/ of the receiver
        self.assertEqual(original["id"], asked)
        self.assertEqual(("now", 0), wake_policy(reply, B, original))  # an answer the receiver is waiting for
        self.assertEqual(
            "next-turn", wake_policy(reply, B, original, since_last_wake=60)[0]
        )  # one per sender every 600 s
        self.assertIsNone(replied_to(reply, C))  # the question was not from this receiver
        self.assertEqual(
            "next-turn", wake_policy(dict(reply, **{"from": C}), B, original)[0]
        )  # unrelated lineage: the question went to A, not C
        self.assertEqual(
            "next-turn", wake_policy(reply, B, dict(original, ack={"state": "rejected"}))[0]
        )  # the question was closed
        self.assertEqual(
            "next-turn", wake_policy({"kind": "dispatch", "meta": {"urgency": "now"}}, B)[0]
        )  # kind alone does not grant a wake
        self.assertEqual(("now", 0), wake_policy({"kind": "correction", "meta": {"urgency": "now"}}, B))

    def test_fyi_reply_to_the_receivers_open_message_is_not_silent(self):

        told = self.b.send(A, "R", "done, waiting for your integration", "x2", kind="message")["id"]
        reply = {"id": "r2", "from": A, "kind": "report", "in_reply_to": told, "meta": {"urgency": "fyi"}}
        original = replied_to(reply, B)
        self.assertEqual(("next-turn", 600), wake_policy(reply, B, original))  # B may be waiting for this reply
        self.assertEqual(
            "next-turn", wake_policy(dict(reply, meta={"urgency": "now"}), B, original)[0]
        )  # a report does not grant now
        self.assertEqual(
            ("fyi", None), wake_policy(reply, B, dict(original, ack={"state": "completed"}))
        )  # the work is complete
        self.assertEqual(("fyi", None), wake_policy(dict(reply, **{"from": C}), B, original))  # unrelated sender
        self.assertEqual(
            ("fyi", None), wake_policy(dict(reply, in_reply_to=None), B, original)
        )  # without a linked reply
        self.assertEqual(("fyi", None), wake_policy(dict(reply, kind="ack"), B, original))  # an ACK never wakes
        sent = self.a.respond(told, "integrated", "x3", urgency="fyi")
        self.assertEqual(sent["notification"], "deferred_next_turn")  # the sender sees what the receiver will do
        noted = self.b.respond(sent["id"], "noted", "x5", urgency="fyi")  # B answers the promoted FYI with another FYI
        self.assertEqual(noted["notification"], "not_needed_fyi")
        back = {"id": "r3", "from": B, "kind": "report", "in_reply_to": sent["id"], "meta": {"urgency": "fyi"}}
        self.assertEqual(
            ("fyi", None), wake_policy(back, A, replied_to(back, A))
        )  # the FYI chain ends at its first link
        self.assertEqual(
            self.a.send(B, "S", "for your information", "x4", urgency="fyi")["notification"], "not_needed_fyi"
        )

    def test_forged_question_in_the_senders_box_grants_nothing(self):

        forged = self.a.send(
            A, "Q", "?", "x", kind="question"
        )  # A writes a forged question from B into its own mailbox
        data = store.locate(A, forged["id"])
        data["from"] = B
        (store.box(A, "inbox") / f"{data['id']}.json").write_text(json.dumps(data))
        self.assertIsNone(replied_to({"from": A, "in_reply_to": data["id"]}, B))

    def test_bad_cache_setting_does_not_take_the_channel_down(self):
        with patch.dict(os.environ, {"CROSSMAIL_CACHE_TTL": "abc"}):
            self.assertEqual(Channel(self.b, [A]).cache_ttl, 3600)
        with patch.dict(os.environ, {"CROSSMAIL_CACHE_TTL": "10"}):
            self.assertEqual(Channel(self.b, [A]).cache_ttl, 360)

    def test_claim_covers_whole_batch_and_tolerates_null_attempts(self):
        ids = [self.a.send(B, f"R{i}", "x", f"r{i}", kind="report")["id"] for i in range(6)]
        path = store.box(B, "inbox") / f"{ids[0]}.json"
        d = json.loads(path.read_text())
        d["nudge_attempts"] = None
        path.write_text(json.dumps(d))
        urgent = self.send()
        first = self.channel.pending()
        self.assertEqual(len(first), 5)
        for mid in ids + [urgent]:  # all 7 claimed by the same attempt, though the event carries 5
            self.assertEqual(store.locate(B, mid)["nudge_attempts"][-1]["via"], "channel")
        self.channel.seen.update(d["id"] for d in first)
        self.assertEqual(len(self.channel.pending()), 2)  # the rest leaves on the next pass, without waiting

    def test_receipt_between_scan_and_claim_is_not_emitted(self):
        urgent = self.send()
        real = store.locked
        import contextlib

        @contextlib.contextmanager
        def racing(*a, **k):
            with real(*a, **k):
                yield
            racing.n += 1
            if racing.n == 1:
                self.b.update(urgent, "rejected", "no")  # concurrent ACK after the first scan

        racing.n = 0
        with patch.object(store, "locked", racing):
            self.assertEqual(self.channel.pending(), [])

    def test_passive_hook_cedes_what_the_channel_already_offered(self):
        urgent = self.send()
        self.channel.pending()
        data = store.locate(B, urgent)
        self.assertTrue(policy.channel_offered(data))
        self.assertEqual(
            policy.wake_policy(data, B, None, policy.since_last_wake(B, A))[0], "next-turn"
        )  # no longer now; channel_offered cedes it

    def test_claim_on_an_archived_seed_covers_its_sidecars(self):
        seed = self.send("seed")
        side = self.meta(self.a.send(B, "side", "x", "two", kind="correction")["id"], urgency="now")
        path = store.box(B, "inbox") / f"{seed}.json"
        d = json.loads(path.read_text())
        d["nudge_attempts"] = [{"via": "herdr", "outcome": "unknown", "attempt_id": "x", "batch_ids": [seed, side]}]
        path.write_text(json.dumps(d))
        self.b.update(seed, "received", "seen")  # the seed is archived; the batch claim lives only in it
        self.assertEqual(self.channel.pending(), [])  # the sidecar already woke for its batch: no second wake
        for outcome in ("input_busy", "input_unknown"):  # deferred: the transport was never called
            self.assertEqual(
                policy.woken_ids([dict(d, nudge_attempts=[{"outcome": outcome, "batch_ids": [side]}])]), set()
            )

    def test_woken_batch_carries_everything_pending(self):
        fyi = self.meta(self.a.send(B, "F", "x", "f", kind="report")["id"], urgency="fyi")
        self.assertEqual([], self.channel.pending())  # nothing grants a wake yet
        urgent = self.send()
        self.assertEqual({fyi, urgent}, {d["id"] for d in self.channel.pending()})  # one wake, the whole batch

    def transcript(self, *entries):
        cfg = Path(self.tmp.name) / "cfg"
        t = cfg / "projects" / "x" / (B.split(":")[1] + ".jsonl")
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text("".join(json.dumps(e) + "\n" for e in entries))
        return patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(cfg)})

    def queued(self, mid, server="crossmail", sender=A, sid=None, meta=True):
        # real shape (recorded 2026-10-09): attachment queued_command isMeta + origin channel
        return {
            "type": "attachment",
            "sessionId": sid or B.split(":")[1],
            "attachment": {
                "type": "queued_command",
                "isMeta": meta,
                "origin": {"kind": "channel", "server": server},
                "prompt": f'<channel source="{server}" sender="{sender}" message_id="{mid}" kind="dispatch">\nx\n</channel>',
            },
        }

    def test_receipt_needs_structural_evidence_and_lost_events_are_reoffered(self):
        mid = self.send()
        self.channel.seen.add(mid)
        self.enterContext(
            patch("crossmail.channel.since_last_wake", return_value=None)
        )  # this tests the evidence, not the rate limit
        self.assertEqual(
            [d["id"] for d in Channel(self.b, [A]).pending()], [mid]
        )  # emitted without evidence: offered again
        sid = B.split(":")[1]
        forged = [
            {
                "type": "queue-operation",
                "operation": "enqueue",
                "sessionId": sid,
                "content": f'<channel source="crossmail" message_id="{mid}">',
            },
            {
                "type": "user",
                "sessionId": sid,
                "message": {
                    "content": f'Please explain this quoted example: <channel source="crossmail" sender="{A}" message_id="{mid}">'
                },
            },
            self.queued(mid, server="unrelated-service"),
            self.queued(mid, sender=C),
            self.queued(mid, sid="99999999-9999-4999-8999-999999999999"),
            self.queued(mid, meta=None),
        ]
        self.idle.stop()
        self.idle = patch.object(Channel, "receiver_busy", return_value=True)
        self.idle.start()
        for entry in forged:  # an offer without receipt goes through a busy boundary, not another wake
            with self.transcript(entry):
                self.assertEqual(len(Channel(self.b, [A]).pending()), 1, entry)
        self.assertEqual(self.b.receive(mid)["state"], "pending")
        with self.transcript(self.queued(mid)):
            self.assertEqual(self.channel.pending(), [])  # the process that emitted it also reconciles
        self.assertEqual(self.b.receive(mid)["state"], "received")

    def test_failed_receipt_is_not_counted(self):
        mid = self.send()
        with self.transcript(self.queued(mid)), patch("crossmail.receipts.mark_received", return_value=False):
            self.assertEqual([d["id"] for d in self.channel.pending()], [mid])

    def test_controls_are_not_emitted(self):
        self.send("Bad\x1b[31m\n\u202eTitle")
        text = self.channel.notification(self.channel.pending()[0]).message.model_dump_json()
        self.assertNotIn("\\u001b", text)
        self.assertNotIn("\u202e", text)
        self.assertIn("[U+001B]", text)

    def test_allowlist_required(self):
        with self.assertRaises(ValueError):
            Channel(self.b, [])

    def test_identity_replacement_fails_closed(self):
        with patch.object(self.b, "identity", side_effect=ValueError("replacement")):
            with self.assertRaises(ValueError):
                self.channel.pending()

    def test_detached_job_never_reads_the_pane_it_left(self):
        self.idle.stop()  # the pane may already hold another session
        with (
            patch.dict(
                os.environ,
                {
                    "HERDR_ENV": "1",
                    "HERDR_PANE_ID": "test-pane",
                    "CLAUDE_JOB_DIR": "/jobs/x",
                    "CLAUDE_CODE_SESSION_ID": B.split(":")[1],
                },
            ),
            patch.object(herdr, "herdr_call", side_effect=AssertionError("read a foreign pane")),
        ):
            self.assertIsNone(self.channel.receiver_busy())
        self.idle.start()

    def test_real_stdio_event_tools_and_expiry(self):
        mid = self.send()
        idle = (
            "import sys;import crossmail.channel as m;m.Channel.receiver_busy=lambda s:False;"
            "sys.argv=['x']+sys.argv[1:];m.main()"
        )  # verified idle without a real Herdr
        p = subprocess.Popen(
            [sys.executable, "-c", idle, "--me", B, "--allow-from", A, "--seconds", "1"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

        def send(d):
            p.stdin.write(json.dumps({"jsonrpc": "2.0", **d}) + "\n")
            p.stdin.flush()

        def read():
            if not select.select([p.stdout], [], [], 15)[0]:
                self.fail("Timed out waiting for stdio")
            return json.loads(p.stdout.readline())

        try:
            send(
                {
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                }
            )
            result = read()
            self.assertIn("claude/channel", result["result"]["capabilities"]["experimental"])
            send({"method": "notifications/initialized"})
            event = read()
            self.assertEqual(event["method"], "notifications/claude/channel")
            self.assertEqual(event["params"]["meta"]["message_id"], mid)
            import time

            time.sleep(1.2)
            send({"id": 2, "method": "tools/list", "params": {}})
            self.assertEqual(
                {tool["name"] for tool in read()["result"]["tools"]},
                {"contacts", "send", "receive", "respond", "update", "delivery", "peek", "health", "lanes", "talk"},
            )
            self.assertEqual(self.b.receive(mid)["state"], "pending")  # emitting is not receiving
            with store.locked():
                send({"id": 3, "method": "tools/call", "params": {"name": "receive", "arguments": {}}})
                time.sleep(0.2)
                p.stdin.close()
                p.wait(timeout=12)  # closing transport cannot wait forever on mailbox lock (5 s lock + load margin)
        finally:  # always reap this test's own child, even if initialize failed
            p.stdin.close()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.terminate()
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
            p.stdout.close()
            p.stderr.close()


if __name__ == "__main__":
    unittest.main()
