"""Non-consuming observation with real mailbox files, receipts and kernel leases."""

import hashlib
import json
import os
import time
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from crossmail import herdr, policy, server, store

A = "codex:11111111-1111-4111-8111-111111111111"
B = "cc:22222222-2222-4222-8222-222222222222"
C = "agy:33333333-3333-4333-8333-333333333333"
AT = datetime(2026, 10, 20, 12, tzinfo=timezone.utc).timestamp()


class ObserveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict(
            os.environ,
            {"PATH": os.environ["PATH"], "CROSSMAIL_ROOT": self.tmp.name, "PYTHONDONTWRITEBYTECODE": "1"},
            clear=True,
        )
        self.env.start()
        store.root.cache_clear()
        self.a, self.b, self.c = [server.Mailbox(addr) for addr in (A, B, C)]

    def tearDown(self):
        self.env.stop()
        store.root.cache_clear()
        self.tmp.cleanup()

    def send(self, key, kind="message", age=0):
        mid = self.a.send(B, "Private subject", "Private body", key, kind=kind, urgency="fyi")["id"]
        self.rewrite(mid, ts=datetime.fromtimestamp(AT - age, timezone.utc).isoformat())
        return mid

    def rewrite(self, mid, **changes):
        data = store.locate(B, mid)
        data.update(changes)
        sub = "inbox" if store.state(data) == "pending" else "done"
        store.atomic_json(store.box(B, sub) / (mid + ".json"), data)

    def snapshot(self):
        return {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def test_peek_counts_only_undelivered_without_touching_files_or_receipts(self):
        self.send("old", "dispatch", age=180)
        self.send("new", "message", age=20)
        accepted = self.send("accepted", "question", age=600)
        self.b.update(accepted, "accepted")
        received = self.send("received", age=1000)
        self.b.update(received, "received")
        # An interrupted receipt may leave an inbox copy; done must win.
        d = store.locate(B, accepted)
        d.pop("ack")
        d.pop("receipt_history")
        store.atomic_json(store.box(B, "inbox") / (accepted + ".json"), d)
        self.a.send(C, "Other inbox", "Secret", "other", urgency="fyi")
        before = self.snapshot()
        with patch.object(time, "time", return_value=AT):
            summary = self.b.peek()
            self.assertEqual(
                summary,
                {"count": 2, "kinds": {"dispatch": 1, "message": 1}, "oldest_age_seconds": 180, "incomplete": False},
            )
            self.assertEqual(summary, self.b.peek())
        self.assertEqual(self.snapshot(), before)
        self.assertNotIn("Private", json.dumps(summary))
        self.assertEqual(self.a.peek()["count"], 0)
        self.assertEqual(self.c.peek()["count"], 1)

    def test_peek_ack_exclusion_unknown_kind_bad_time_and_corruption_are_explicit(self):
        mid = self.send("ack")
        self.rewrite(mid, kind="ack")
        unknown = self.send("unknown")
        self.rewrite(unknown, kind=["invalid"], ts="no-time")
        self.send("valid", age=100)
        bad = store.box(B, "inbox") / "broken.json"
        bad.write_text("{")
        with patch.object(time, "time", return_value=AT):
            summary = self.b.peek()
        self.assertEqual(
            summary, {"count": 2, "kinds": {"message": 1, "unknown": 1}, "oldest_age_seconds": None, "incomplete": True}
        )

    def test_health_keeps_configuration_lease_and_receipt_independent(self):
        mid = self.send("waiting")
        before = self.snapshot()
        with patch.object(policy, "waker_status", return_value=True):
            health = self.b.health()
        self.assertFalse(health["configured"])
        self.assertTrue(health["running"])
        self.assertIsNone(health["last_receipt"])
        self.assertEqual(before, self.snapshot())
        self.b.update(mid, "received")
        receipt = store.locate(B, mid)["ack"]
        with patch.object(policy, "waker_status", return_value=False):
            health = self.b.health()
        self.assertFalse(health["running"])
        self.assertEqual(health["last_receipt"], {"message_id": mid, "at": receipt["ts"], "state": "received"})
        self.assertFalse(health["incomplete"])
        self.assertIsNone(self.c.health()["last_receipt"])

    def test_health_current_process_configuration_and_identity_fencing(self):
        agent = {"agent": "cc", "agent_session": {"value": B.split(":")[1]}}
        with (
            patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "synthetic"}),
            patch.object(herdr, "herdr_call", return_value={"agent": agent}),
        ):
            self.assertTrue(self.b.health()["configured"])
            with self.assertRaises(server.IdentityChanged):
                self.a.health()
            with self.assertRaises(server.IdentityChanged):
                self.a.peek()
        with patch.dict(
            os.environ, {"HERDR_ENV": "1", "CLAUDE_JOB_DIR": "/synthetic", "CLAUDE_CODE_SESSION_ID": B.split(":")[1]}
        ):
            self.assertFalse(self.b.health()["configured"])

    def test_health_last_receipt_uses_receipt_time_not_message_time_and_flags_bad_evidence(self):
        first, second = self.send("one", age=100), self.send("two", age=200)
        self.b.update(first, "accepted")
        self.b.update(second, "received")
        self.rewrite(first, ack={"state": "accepted", "by": B, "ts": "2026-10-20T11:00:00+00:00"})
        self.rewrite(second, ack={"state": "received", "by": B, "ts": "2026-10-20T12:00:00+00:00"})
        health = self.b.health()
        self.assertEqual(health["last_receipt"]["message_id"], second)
        self.assertFalse(health["incomplete"])
        self.rewrite(second, ack={"state": "received", "by": A, "ts": "2026-10-20T13:00:00+00:00"})
        health = self.b.health()
        self.assertEqual(health["last_receipt"]["message_id"], first)
        self.assertTrue(health["incomplete"])
        self.rewrite(first, ack={"state": "accepted", "by": B, "ts": "bad"})
        self.assertIsNone(self.b.health()["last_receipt"])

    @unittest.skipUnless(sys.platform == "darwin", "F_GETLK observes flock holders only on macOS")
    def test_kernel_lease_probe_is_read_only_and_release_is_observed(self):
        self.assertFalse(policy.waker_status(B))
        code = """import fcntl,os,sys
fd=os.open(sys.argv[1],os.O_CREAT|os.O_RDWR,0o600)
fcntl.flock(fd,fcntl.LOCK_EX)
print('held',flush=True)
sys.stdin.readline()
"""
        lease = self.root / (".wake-" + hashlib.sha256(B.encode()).hexdigest() + ".lock")
        with subprocess.Popen(
            [sys.executable, "-u", "-c", code, str(lease)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        ) as holder:
            try:
                self.assertEqual(holder.stdout.readline().strip(), "held")
                before = self.snapshot()
                self.assertTrue(policy.waker_status(B))
                self.assertTrue(policy.waker_alive(B))
                self.assertEqual(before, self.snapshot())
                holder.stdin.write("release\n")
                holder.stdin.flush()
                self.assertEqual(holder.wait(timeout=5), 0)
            finally:
                if holder.poll() is None:
                    holder.terminate()
                    holder.wait(timeout=5)
        self.assertFalse(policy.waker_status(B))

    def test_unknown_probe_never_claims_stopped_or_a_band_countdown(self):
        with patch.object(sys, "platform", "linux"):
            self.assertIsNone(self.b.health()["running"])
            self.assertFalse(policy.waker_alive(B))
        with patch.object(os, "open", side_effect=PermissionError("synthetic")):
            self.assertIsNone(policy.waker_status(B))

    def test_cli_observation_exits_without_server_and_invalid_identity_fails(self):
        self.send("cli")
        before = self.snapshot()
        for mode in ("--peek", "--health"):
            result = subprocess.run(
                [sys.executable, "-m", "crossmail.server", "--me", B, mode], capture_output=True, text=True, timeout=10
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(json.loads(result.stdout)["incomplete"])
            invalid = subprocess.run(
                [sys.executable, "-m", "crossmail.server", "--me", "cc:22222222", mode],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(invalid.returncode, 2)
            self.assertEqual(invalid.stdout, "")
        self.assertEqual(before, self.snapshot())


if __name__ == "__main__":
    unittest.main()
