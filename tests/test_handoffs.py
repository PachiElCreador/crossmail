"""A retry keeps its original audience, even after a change of owner or a human turn."""

import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from crossmail import claude_hook, lanes, receipts, server, store, talks


A = "cc:11111111-1111-4111-8111-111111111111"
B = "codex:22222222-2222-4222-8222-222222222222"
C = "agy:33333333-3333-4333-8333-333333333333"


class HandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"CROSSMAIL_ROOT": tmp, "HERDR_ENV": "0", "HOME": tmp}))
        os.environ.pop("CLAUDE_JOB_DIR", None)
        store.root.cache_clear()
        self.addCleanup(store.root.cache_clear)
        self.a, self.b, self.c = map(server.Mailbox, (A, B, C))

    def bodies(self, member):
        return [d["body"] for d in store.collect(member)[0]]

    def test_direct_reply_stays_private_after_renewal_even_if_first_send_crashed(self):
        room = self.a.talk("open", to=[B, C], topic="t", body="start", request_id="open", max_turns=2)["talk"]
        self.b.talk("say", talk=room, body="last", request_id="last")
        mid = store.collect(A)[0][0]["id"]
        first = self.a.respond(mid, "just B", "private")
        with patch.object(self.a, "send", side_effect=OSError), self.assertRaises(OSError):
            self.a.respond(mid, "also B", "interrupted")
        talks.say(self.b, room, "continue", "human", to=A, renew=True)
        self.assertEqual(self.a.respond(mid, "just B", "private")["id"], first["id"])
        self.assertEqual(self.a.respond(mid, "also B", "interrupted")["to"], B)
        self.assertCountEqual(self.bodies(C), ["start", "last", "continue"])
        self.assertCountEqual(self.bodies(B), ["start", "just B", "also B"])
        self.assertEqual(len(talks.load(room)["turns"]), 3)

    def test_reused_turn_key_cannot_close_and_interrupted_close_keeps_its_outcome(self):
        room = self.a.talk("open", to=[B], topic="t", body="start", request_id="open")["talk"]
        self.b.talk("say", talk=room, body="answer", request_id="say")
        for actor, key in ((self.a, "open"), (self.b, "say")):
            with self.assertRaisesRegex(ValueError, "request_id"):
                actor.talk("close", talk=room, body="proceed", request_id=key)
            self.assertEqual(talks.status(talks.load(room)), "open")
        with patch.object(talks, "deliver", side_effect=OSError), self.assertRaises(OSError):
            self.a.talk("close", talk=room, body="proceed", request_id="finish")
        with self.assertRaisesRegex(ValueError, "outcome"):
            self.a.talk("close", talk=room, body="stop", request_id="finish")
        self.a.talk("close", talk=room, body="proceed", request_id="finish")
        self.assertCountEqual(self.bodies(B), ["start", "proceed"])

    def task(self, own=True):
        lanes.create_lane("topic", A, own=own)
        lanes.send_to_lane("topic", C, "task", "details", kind="dispatch", mid="task")

    def test_superseded_takeover_key_cannot_reacquire_even_after_index_rollover(self):
        self.task(own=False)
        lanes.claim_message("topic", "task", A)

        def take(actor, previous, key, fail=False):
            return lanes.claim_message(
                "topic",
                "task",
                actor,
                reason="stale",
                request_id=key,
                take_over_from=previous,
                presence_fn=lambda _: "idle",
                _fail_after_commit=fail,
            )

        with self.assertRaises(RuntimeError):
            take(B, A, "old", fail=True)
        take(A, B, "back")
        self.assertEqual(len(self.bodies(A)), 1)  # the interrupted notice was repaired before replacement
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "superseded"):
                take(B, A, "old")
            self.assertEqual(lanes.locate_lane_message("topic", "task")["claim"]["by"], A)
            manifest = lanes.load_manifest("topic")
            lanes._prune_ops(manifest, limit=1)
            store.atomic_json(lanes.manifest_path("topic"), manifest)
        self.assertEqual(take(B, A, "fresh")["revision"], 4)
        self.assertEqual(len(self.bodies(A)), 2)

    def test_cli_can_renew_and_close_its_claim_after_handoff(self):
        self.task()

        def cli(*args, code=0):
            result = subprocess.run(
                [sys.executable, "-B", "-m", "crossmail.cli", *args], capture_output=True, text=True, timeout=15
            )
            self.assertEqual(result.returncode, code, result.stderr)

        cli("lane", "claim", "topic", "task", "--me", A)
        lanes.handoff_lane("topic", A, B, 1)
        cli("ack", "task", "--me", B, "--state", "completed", "--note", "not mine", code=2)
        cli("ack", "task", "--me", A, "--state", "accepted", "--note", "progress")
        cli("ack", "task", "--me", A, "--state", "completed", "--ref", "result")
        task = lanes.locate_lane_message("topic", "task")
        self.assertEqual(task["receipt_history"][-2]["note"], "progress")
        self.assertEqual((store.state(task), task["ack"]["refs"]), ("completed", ["result"]))

    def test_archived_claim_key_cannot_mutate_another_task_after_rollover(self):
        self.task()
        first = lanes.claim_message("topic", "task", B, reason="help", request_id="once")
        self.b.update("task", "completed", "done")
        manifest = lanes.load_manifest("topic")
        lanes._prune_ops(manifest, limit=0)
        store.atomic_json(lanes.manifest_path("topic"), manifest)
        lanes.send_to_lane("topic", C, "new", "new details", kind="dispatch", mid="second")
        with self.assertRaisesRegex(ValueError, "different arguments"):
            lanes.claim_message("topic", "second", B, reason="help", request_id="once")
        self.assertIsNone(lanes.locate_lane_message("topic", "second")["claim"])
        self.assertEqual(lanes.claim_message("topic", "task", B, reason="help", request_id="once"), first)
        self.assertEqual(len(self.bodies(A)), 1)

    def test_claude_rechecks_deliverability_after_transcript_io(self):
        self.task()

        def transfer(*args):
            lanes.handoff_lane("topic", A, B, 1)
            return set()

        with patch.object(receipts, "confirm_received", side_effect=transfer):
            out = claude_hook.passive({"session_id": A.split(":")[1], "hook_event_name": "PostToolUse"})
        self.assertNotIn("hookSpecificOutput", out)
        self.assertTrue(lanes.has_owned_pending_fast(B))
