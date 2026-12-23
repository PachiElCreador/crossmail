"""Receiver batch claims survive transport failure without implying delivery."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from crossmail import cli, herdr, policy, store, wake

ME = "codex:00000000-1111-2222-3333-444444444444"
SENDER = "cc:11111111-2222-3333-4444-555555555555"


class WakeBatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {"CROSSMAIL_ROOT": self.tmp.name, "HERDR_ENV": "1", "CROSSMAIL_CACHE_TTL": "3600"})
        env.start()
        self.addCleanup(env.stop)
        store.root.cache_clear()
        self.addCleanup(store.root.cache_clear)
        self.policy = Mock(return_value=("now", 0))
        self.last_wake = Mock(return_value=None)
        self.record_wake = Mock()
        receiver = patch.multiple(
            policy,
            wake_policy=self.policy,
            replied_to=Mock(return_value=None),
            since_last_wake=self.last_wake,
            receiver_load=Mock(return_value=None),
            record_wake=self.record_wake,
        )
        receiver.start()
        self.addCleanup(receiver.stop)
        self.seed = self.store("seed")
        self.store("sibling")
        packet = Path(self.tmp.name) / "batch.json"
        packet.write_text(json.dumps({"ids": ["seed", "sibling"], "class": "now"}))
        self.args = cli.parser().parse_args(
            ["nudge", "seed", "--to", ME, "--notice", "agent-line", "--wake-batch-file", str(packet)]
        )

    def store(self, mid, **extra):
        data = {
            "id": mid,
            "from": SENDER,
            "to": ME,
            "subject": "Synthetic",
            "body": "Data",
            "ts": store.now(),
            "kind": "correction",
            "meta": {"urgency": "now"},
            **extra,
        }
        store.atomic_json(store.box(ME, "done" if data.get("ack") else "inbox") / f"{mid}.json", data)
        return data

    def execute(self, prompt=None):
        candidate = {
            "agent": "codex",
            "agent_session": {"value": ME.split(":")[1]},
            "pane_id": "w1:p1",
            "agent_status": "idle",
        }

        def answer(command, *args, **kwargs):
            if command == "list":
                return {"agents": [candidate]}
            if command == "prompt":
                if prompt:
                    prompt()
                return {"agent": candidate}
            return {"agent": candidate}

        with (
            patch.object(herdr, "herdr_call", side_effect=answer) as self.herdr,
            patch.object(herdr, "wait_for_empty", return_value="empty"),
            patch.object(herdr, "read_composer", return_value="empty"),
            patch.object(wake, "nudge_notice", return_value="synthetic pointer"),
        ):
            return wake.cmd_nudge(self.args)

    def test_transport_sees_durable_whole_batch_and_no_ack(self):
        def during_prompt():
            data = store.locate(ME, "seed")
            self.assertEqual(data["nudge_attempts"][-1]["batch_ids"], ["seed", "sibling"])
            self.assertEqual(data["nudge_attempts"][-1]["outcome"], "unknown")
            self.record_wake.assert_called_once_with(ME, SENDER)
            for mid in ("seed", "sibling"):
                self.assertEqual(store.state(store.locate(ME, mid)), "pending")

        self.assertEqual(self.execute(during_prompt), 0)
        self.assertEqual(store.locate(ME, "seed")["nudge_attempts"][-1]["outcome"], "transport_accepted")

    def test_crash_after_claim_does_not_allow_sibling_second_wake(self):
        with self.assertRaises(ValueError):
            self.execute(lambda: (_ for _ in ()).throw(OSError("synthetic disconnect")))
        self.args.msg_id = "sibling"
        self.assertEqual(self.execute(), 2)
        self.assertNotIn("nudge_attempts", store.locate(ME, "sibling"))

    def test_uncertain_batch_requires_inspection_and_plain_manual_retry(self):
        with self.assertRaises(ValueError):
            self.execute(lambda: (_ for _ in ()).throw(OSError("synthetic disconnect")))
        self.args.retry = True
        with self.assertRaisesRegex(ValueError, "plain nudge --retry"):
            self.execute()
        self.args.wake_batch_file = None
        self.assertEqual(self.execute(), 0)
        self.assertEqual(len(store.locate(ME, "seed")["nudge_attempts"]), 2)

    def test_policy_rechecked_after_discovery(self):
        self.policy.side_effect = [self.policy.return_value, ("next-turn", 600)]
        self.assertEqual(self.execute(), 2)
        self.assertTrue(self.herdr.called)
        self.assertNotIn("nudge_attempts", store.locate(ME, "seed"))

    def test_a_wake_that_is_not_due_never_touches_herdr(self):
        self.policy.return_value = ("next-turn", None)
        self.assertEqual(self.execute(), 2)
        self.assertFalse(self.herdr.called)
        self.assertNotIn("nudge_attempts", store.locate(ME, "seed"))

    def test_fyi_never_claims_even_if_packet_says_now(self):
        self.policy.return_value = ("fyi", None)
        self.assertEqual(self.execute(), 2)
        self.assertNotIn("nudge_attempts", store.locate(ME, "seed"))

    def test_rate_uses_shared_channel_ledger(self):
        self.last_wake.return_value = 12
        self.execute()
        self.assertEqual(self.policy.call_args.kwargs["since_last_wake"], 12)
        self.last_wake.assert_called_with(ME, SENDER)

    def test_cache_ttl_matches_receiver_fallback_and_minimum(self):
        for raw, expected in (("invalid", 3600), ("0", 360), ("900", 900)):
            with self.subTest(raw=raw), patch.dict(os.environ, {"CROSSMAIL_CACHE_TTL": raw}):
                self.store("seed")
                self.assertEqual(self.execute(), 0)
                self.assertEqual(self.policy.call_args.kwargs["cache_ttl"], expected)

    def test_terminal_batch_members_omitted(self):
        self.store("sibling", ack={"state": "received"})
        self.assertEqual(self.execute(), 0)
        self.assertEqual(store.locate(ME, "seed")["nudge_attempts"][-1]["batch_ids"], ["seed"])

    def test_legacy_null_attempts_mean_no_previous_claim(self):
        self.store("seed", nudge_attempts=None)
        self.store("sibling", nudge_attempts=None)
        self.assertEqual(self.execute(), 0)
        self.assertEqual(len(store.locate(ME, "seed")["nudge_attempts"]), 1)

    def test_malformed_and_foreign_packets_fail_before_transport(self):
        packet = Path(self.args.wake_batch_file)
        for value in (
            {"ids": ["seed", "seed"], "class": "now"},
            {"ids": ["sibling"], "class": "now"},
            {"ids": ["seed"], "class": []},
            [],
            {"ids": ["seed", "../escape"], "class": "now"},
        ):
            packet.write_text(json.dumps(value))
            with self.subTest(value=value), patch.object(herdr, "herdr_call") as call:
                with self.assertRaises(ValueError):
                    wake.cmd_nudge(self.args)
                call.assert_not_called()

    def test_incomplete_history_fails_closed(self):
        (store.box(ME, "inbox") / "broken.json").write_text("{incomplete")
        with self.assertRaisesRegex(ValueError, "incomplete wake history"):
            self.execute()
        self.assertNotIn("nudge_attempts", store.locate(ME, "seed"))

    def test_send_replay_repairs_crash_before_own_sent_copy(self):
        args = cli.parser().parse_args(
            [
                "send",
                "--id",
                "dispatch",
                "--from",
                ME,
                "--to",
                SENDER,
                "--kind",
                "dispatch",
                "--subject",
                "Job",
                "--body",
                "Own brief",
            ]
        )
        write = store.atomic_json

        def crash(path, data):
            if path.parent.name == "sent":
                raise OSError("crash before sent copy")
            write(path, data)

        with patch.object(store, "atomic_json", side_effect=crash), self.assertRaises(OSError):
            cli.cmd_send(args)
        canonical = store.locate(SENDER, "dispatch")
        self.assertFalse((store.box(ME, "sent") / "dispatch.json").exists())
        self.assertEqual(cli.cmd_send(args), 0)
        self.assertEqual(store.envelope(store.box(ME, "sent") / "dispatch.json"), canonical)
        self.assertEqual(store.locate(SENDER, "dispatch"), canonical)

    def test_receipt_replay_repairs_sent_state_without_rewriting_own_brief(self):
        send = cli.parser().parse_args(
            [
                "send",
                "--id",
                "dispatch",
                "--from",
                ME,
                "--to",
                SENDER,
                "--kind",
                "dispatch",
                "--subject",
                "Job",
                "--body",
                "Own brief",
            ]
        )
        cli.cmd_send(send)
        recipient = store.locate(SENDER, "dispatch") | {"body": "Recipient modified copy"}
        store.atomic_json(store.box(SENDER, "inbox") / "dispatch.json", recipient)
        args = cli.parser().parse_args(["ack", "dispatch", "--me", SENDER, "--state", "accepted"])
        write = store.atomic_json

        def crash(path, data):
            if path.parent.name == "sent":
                raise OSError("crash after receipt commit")
            write(path, data)

        with patch.object(store, "atomic_json", side_effect=crash), store.locked(), self.assertRaises(OSError):
            cli.cmd_ack(args)
        self.assertEqual(store.state(store.locate(SENDER, "dispatch")), "accepted")
        self.assertEqual(store.state(store.envelope(store.box(ME, "sent") / "dispatch.json")), "pending")
        with store.locked():
            cli.cmd_ack(args)
        sent = store.envelope(store.box(ME, "sent") / "dispatch.json")
        self.assertEqual(sent["body"], "Own brief")
        self.assertEqual(store.state(sent), "accepted")
        self.assertEqual(len(sent["receipt_history"]), 1)


if __name__ == "__main__":
    unittest.main()
