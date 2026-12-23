"""Real mailbox and stdio checks, always in a synthetic isolated root."""

import asyncio
import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
import select
import subprocess
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import anyio

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from crossmail import cards, cli, herdr, lanes, policy, server, store, view, wake

A = "codex:11111111-1111-4111-8111-111111111111"
B = "cc:22222222-2222-4222-8222-222222222222"
C = "agy:33333333-3333-4333-8333-333333333333"
IDLE_AT = datetime(2026, 10, 19, tzinfo=timezone.utc).timestamp()


class FacadeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            {"PATH": os.environ["PATH"], "CROSSMAIL_ROOT": self.tmp.name, "PYTHONDONTWRITEBYTECODE": "1"},
            clear=True,
        )
        self.env.start()
        store.root.cache_clear()
        self.a, self.b = server.Mailbox(A), server.Mailbox(B)

    def tearDown(self):
        self.env.stop()
        store.root.cache_clear()
        self.tmp.cleanup()

    def send(self, key="task-1", body="Please review the synthetic example.", **options):
        return self.a.send(B, "Review", body, key, "demo", "dispatch", **options)

    def test_receive_names_attached_files_in_direct_and_lane_mail(self):
        plain = self.send()["id"]
        self.assertNotIn("refs", self.b.receive(plain))
        self.rewrite(B, plain, refs=["file-1"])
        self.assertEqual(self.b.receive(plain)["refs"], ["file-1"])
        lanes.create_lane("docs", B, own=True)
        sent = lanes.send_to_lane("docs", A, "Review", "See the file", refs=["file-2"])
        self.assertEqual(self.b.receive(sent["id"])["refs"], ["file-2"])

    def rewrite(self, recipient, mid, **changes):
        with store.locked():
            data = store.locate(recipient, mid)
            data.update(changes)
            sub = "inbox" if store.state(data) == "pending" else "done"
            store.atomic_json(store.box(recipient, sub) / (mid + ".json"), data)
        return data

    def idle_message(self, key, age=0, sender=None, **options):
        mid = (sender or self.a).send(B, "Synthetic idle message", "Synthetic", key, **options)["id"]
        self.rewrite(B, mid, ts=datetime.fromtimestamp(IDLE_AT - age, timezone.utc).isoformat())
        return mid

    def test_contended_lock_has_deadline(self):
        import time

        start = time.monotonic()
        with store.locked():
            with self.assertRaises(TimeoutError):
                with store.locked(timeout=0.05):
                    self.fail("lock unexpectedly acquired")
        self.assertLess(time.monotonic() - start, 1)

    def test_roundtrip_and_explicit_acceptance(self):
        sent = self.send()
        self.assertTrue(sent["stored"])
        self.assertEqual(sent["notification"], "deferred_next_turn")
        got = self.b.receive(sent["id"])
        self.assertEqual(got["state"], "pending")
        self.assertNotIn("meta", got)
        self.assertEqual(store.locate(B, sent["id"])["meta"], {"urgency": "next-turn"})
        self.assertFalse(got["requires_ack"])
        with self.assertRaises(ValueError):
            self.b.update(sent["id"], "completed", "Premature")
        self.b.update(sent["id"], "accepted")
        reply = self.b.respond(sent["id"], "Reviewed: example passes.", "answer-1")
        result = self.a.receive(reply["id"])
        self.assertEqual(result["in_reply_to"], sent["id"])
        self.assertEqual(result["thread"], "demo")
        self.assertEqual(store.locate(A, reply["id"])["meta"], {"urgency": "next-turn"})
        self.b.update(sent["id"], "completed", "Evidence: " + reply["id"])
        self.assertEqual(self.a.outgoing(sent["id"], B)["state"], "completed")

    def test_idempotency_after_restart_and_conflict(self):
        first = self.send()
        self.a = server.Mailbox(A)
        self.assertEqual(self.send()["id"], first["id"])
        self.assertEqual(len(self.b.receive()["messages"]), 1)
        with self.assertRaises(ValueError):
            self.send(body="Different content, same key")

    def test_urgency_options_are_idempotent_and_changed_options_conflict(self):
        first = self.send(urgency="now", hold_seconds=60)
        self.assertEqual(self.send(urgency="now", hold_seconds=60)["id"], first["id"])
        self.assertEqual(store.locate(B, first["id"])["meta"], {"urgency": "now", "hold_seconds": 60})
        for options in ({}, {"urgency": "fyi", "hold_seconds": 60}, {"urgency": "now", "hold_seconds": 3300}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "different content"):
                self.send(**options)

    def test_legacy_retry_preserves_envelope_and_rejects_meaningful_changes(self):
        key = "legacy-dispatch"
        mid = "mcp-" + hashlib.sha256((A + "\0" + key).encode()).hexdigest()[:32]
        self.a.cli(
            "send",
            "--to",
            B,
            "--from",
            A,
            "--id",
            mid,
            "--subject",
            "Review",
            "--body",
            "Legacy body",
            "--thread",
            "demo",
            "--kind",
            "dispatch",
            "--requires-ack",
        )
        path = store.box(B, "inbox") / (mid + ".json")
        before = path.read_bytes()
        self.assertEqual(self.send(key=key, body="Legacy body")["id"], mid)
        self.assertEqual(path.read_bytes(), before)
        self.assertIsNone(store.locate(B, mid)["meta"])
        self.assertTrue(self.b.receive(mid)["requires_ack"])
        changes = (
            {"to": C},
            {"subject": "Changed"},
            {"body": "Changed"},
            {"thread": "changed"},
            {"kind": "question"},
            {"urgency": "fyi"},
            {"urgency": "now"},
            {"hold_seconds": 600},
        )
        for change in changes:
            args = {
                "to": B,
                "subject": "Review",
                "body": "Legacy body",
                "request_id": key,
                "thread": "demo",
                "kind": "dispatch",
            } | change
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "different content"):
                self.a.send(**args)
            self.assertEqual(path.read_bytes(), before)
        self.b.update(mid, "accepted")
        replay = self.send(key=key, body="Legacy body")
        self.assertEqual(replay["state"], "accepted")
        self.assertEqual([d["id"] for d in self.b.receive()["messages"]], [mid])

    def test_invalid_urgency_options_fail_before_write(self):
        options = [{"urgency": value} for value in ("urgent", "", None, True, [], {})]
        options += [{"hold_seconds": value} for value in (59, 3301, True, False, 600.0, "600")]
        with patch.object(self.a, "cli", side_effect=AssertionError("invalid options must not invoke CLI")):
            for option in options:
                with self.subTest(option=option), self.assertRaisesRegex(ValueError, "urgency|hold_seconds"):
                    self.send(**option)
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_hold_seconds_accepts_inclusive_bounds(self):
        for value in (60, 3300):
            sent = self.send(key=f"hold-{value}", hold_seconds=value)
            self.assertEqual(store.locate(B, sent["id"])["meta"]["hold_seconds"], value)

    def test_malformed_stored_urgency_defaults_to_next_turn_without_exposing_metadata(self):
        for n, meta in enumerate(
            (None, {}, {"urgency": []}, {"urgency": {}}, {"urgency": "urgent"}, {"urgency": None}, [])
        ):
            sent = self.send(key=f"malformed-urgency-{n}")
            with store.locked():
                data = store.locate(B, sent["id"])
                data["meta"] = meta
                store.atomic_json(store.box(B, "inbox") / (sent["id"] + ".json"), data)
            with self.subTest(meta=meta), patch.object(self.a, "cli", side_effect=AssertionError("must not nudge")):
                self.assertEqual(self.a.delivery(B, sent["id"])["notification"], "deferred_next_turn")
                self.assertNotIn("meta", self.b.receive(sent["id"]))

    def test_concurrent_retry_persists_one_message(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.send(), range(4)))
        self.assertEqual(len({r["id"] for r in results}), 1)
        self.assertEqual(len(self.b.receive()["messages"]), 1)

    def test_sender_does_not_nudge_by_kind_or_urgency(self):
        calls = []
        original = self.a.cli

        def record_cli(*args):
            calls.append(args)
            if args[0] == "send":
                return original(*args)
            if args[0] == "nudge":
                return "NUDGE synthetic"
            raise AssertionError(args)

        agent = {"agent": "codex", "agent_session": {"value": A.split(":")[1]}}
        expected = {"fyi": "not_needed_fyi", "next-turn": "deferred_next_turn", "now": "deferred_receiver_policy"}
        with (
            patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane"}),
            patch.object(herdr, "herdr_call", return_value={"agent": agent}),
            patch.object(self.a, "cli", side_effect=record_cli),
        ):
            for kind in ("message", "dispatch", "question", "correction"):
                for urgency, notification in expected.items():
                    sent = self.a.send(B, "Synthetic", "Body", kind + urgency, kind=kind, urgency=urgency)
                    with self.subTest(kind=kind, urgency=urgency):
                        self.assertEqual(sent["notification"], notification)
                        self.assertFalse(store.locate(B, sent["id"])["requires_ack"])
            self.assertEqual([call[0] for call in calls], ["send"] * 12)
            retried = self.a.outgoing(sent["id"], B, retry=True)
        self.assertEqual(retried["notification"], "deferred_receiver_policy")
        self.assertEqual([call[0] for call in calls], ["send"] * 12)

    def test_message_body_stays_in_internal_tempfile(self):
        original = self.a.cli
        body = "Synthetic private body"

        def record_cli(*args):
            self.assertNotIn(body, args)
            self.assertNotIn("--body", args)
            body_file = args[args.index("--body-file") + 1]
            self.assertEqual(Path(body_file).read_text(), body)
            result = original(*args)
            self.body_file = body_file
            return result

        with patch.object(self.a, "cli", side_effect=record_cli):
            self.send(body=body)
        self.assertFalse(Path(self.body_file).exists())

    def test_silent_kind_replay_preserves_historical_delivery_receipt(self):
        for kind, outcome in (("message", "input_unknown"), ("ack", "transport_accepted")):
            with self.subTest(kind=kind):
                sent = self.a.send(B, "Legacy " + kind, "Synthetic", "legacy-" + kind, kind=kind)
                with store.locked():
                    data = store.locate(B, sent["id"])
                    data["nudge_attempts"] = [{"outcome": outcome}]
                    store.atomic_json(store.box(B, "inbox") / (sent["id"] + ".json"), data)

                with patch.object(self.a, "cli", side_effect=AssertionError("must not send another nudge")):
                    receipt = self.a.delivery(B, sent["id"])

                self.assertEqual(receipt["notification"], outcome)

    def test_respond_preserves_reply_link_and_explicit_urgency_without_nudge(self):
        incoming = self.a.send(B, "Task", "Please inspect this", "incoming-1", kind="dispatch")
        calls = []
        original = self.b.cli

        def record_cli(*args):
            calls.append(args)
            if args[0] == "send":
                return original(*args)
            if args[0] == "nudge":
                return "NUDGE synthetic"
            raise AssertionError(args)

        agent = {"agent": "cc", "agent_session": {"value": B.split(":")[1]}}
        with (
            patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane"}),
            patch.object(herdr, "herdr_call", return_value={"agent": agent}),
            patch.object(self.b, "cli", side_effect=record_cli),
        ):
            report = self.b.respond(
                incoming["id"],
                "One checkpoint with the result and evidence.",
                "report-1",
                urgency="now",
                hold_seconds=600,
            )

        self.assertEqual([call[0] for call in calls], ["send"])
        self.assertEqual(report["notification"], "deferred_receiver_policy")
        received = self.a.receive(report["id"])
        self.assertEqual(received["kind"], "report")
        self.assertEqual(received["in_reply_to"], incoming["id"])
        self.assertEqual(store.locate(A, report["id"])["meta"], {"urgency": "now", "hold_seconds": 600})

    def test_persisted_send_then_timeout_recovers_with_same_key(self):
        original = self.a.cli

        def interrupted(*args):
            original(*args)
            raise subprocess.TimeoutExpired("synthetic send", 45)

        with patch.object(self.a, "cli", side_effect=interrupted):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.send()
        recovered = self.send()
        self.assertTrue(recovered["stored"])
        self.assertEqual(len(self.b.receive()["messages"]), 1)

    def test_legacy_envelope_without_timestamp_or_kind(self):
        sent = self.send()
        path = store.box(B, "inbox") / (sent["id"] + ".json")
        data = json.loads(path.read_text())
        del data["ts"]
        del data["kind"]
        path.write_text(json.dumps(data))
        result = self.b.receive()
        self.assertEqual(result["messages"][0]["kind"], "message")
        self.assertFalse(result["incomplete"])

    def test_ownership_and_complete_ids(self):
        sent = self.send()
        with self.assertRaises(ValueError):
            self.a.receive(sent["id"])
        with self.assertRaises(ValueError):
            server.Mailbox(C).outgoing(sent["id"], B, retry=True)
        with self.assertRaises(ValueError):
            server.Mailbox("codex:11111111")
        with self.assertRaises(ValueError):
            server.Mailbox().identity()

    def test_missing_codex_enrollment_is_actionable_and_recovers_without_rebinding(self):
        agent = {"agent": "codex", "agent_status": "working"}
        env = {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane", "CODEX_THREAD_ID": C.split(":")[1]}
        with patch.dict(os.environ, env), patch.object(herdr, "herdr_call", return_value={"agent": agent}):
            dynamic = server.Mailbox()
            for mailbox in (dynamic, self.a):
                with self.assertRaisesRegex(ValueError, "herdr integration status.*CODEX_HOME"):
                    mailbox.identity()
            self.assertIsNone(dynamic.bound)
            agent["agent_session"] = {"value": A.split(":")[1]}
            self.assertEqual(dynamic.identity(), A)
            del agent["agent_session"]
            with self.assertRaises(ValueError):
                dynamic.identity()
            agent["agent_session"] = {"value": C.split(":")[1]}
            with self.assertRaises(server.IdentityChanged):
                dynamic.identity()

    def test_watcher_drops_its_lease_when_an_enrolled_pane_disappears(self):
        agent = {"agent": "codex", "agent_session": {"value": A.split(":")[1]}}
        env = {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane"}
        with patch.dict(os.environ, env), patch.object(herdr, "herdr_call", return_value={"agent": agent}):
            box = server.Mailbox()
            waker = server.IdleWaker(box, box.identity())
            del agent["agent_session"]
            with self.assertRaises(server.IdentityChanged):
                waker.tick()

    def test_one_incomplete_contact_does_not_break_valid_peers(self):
        a = {"agent": "codex", "agent_session": {"value": A.split(":")[1]}}
        b = {"agent": "claude", "agent_session": {"value": B.split(":")[1]}}
        partial = {"agent": "codex", "agent_session": {"value": A.split(":")[1][:8]}}
        env = {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane"}
        replies = [{"agent": a}, {"agents": [a, partial, b, {"agent_session": None}]}]
        with patch.dict(os.environ, env), patch.object(herdr, "herdr_call", side_effect=replies):
            result = self.a.contacts()
        self.assertEqual([c["address"] for c in result["contacts"]], [B])
        self.assertTrue(result["incomplete"])

    def test_herdr_identity_replacement_fails_closed(self):
        agent = {"agent": "codex", "agent_session": {"value": A.split(":")[1]}}
        with (
            patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane"}),
            patch.object(herdr, "herdr_call", return_value={"agent": agent}),
        ):
            dynamic = server.Mailbox()
            self.assertEqual(dynamic.identity(), A)
            agent["agent_session"]["value"] = C.split(":")[1]
            with self.assertRaises(ValueError):
                dynamic.identity()

    def test_background_job_never_consults_the_pane_it_was_started_from(self):
        env = {
            "HERDR_ENV": "1",
            "HERDR_PANE_ID": "test-pane",
            "CLAUDE_JOB_DIR": "/jobs/x",
            "CLAUDE_CODE_SESSION_ID": B.split(":")[1],
        }
        with (
            patch.dict(os.environ, env),
            patch.object(herdr, "herdr_call", side_effect=AssertionError("job read a pane")),
        ):
            job = server.Mailbox()
            self.assertTrue(job.detached)
            self.assertEqual(job.identity(), B)
            with patch.object(server, "wake_lease", side_effect=AssertionError("job took a wake lease")):
                anyio.run(server.watch_idle, job, 0)

    def test_background_job_refuses_a_configured_address_of_another_session(self):
        env = {"CLAUDE_JOB_DIR": "/jobs/x", "CLAUDE_CODE_SESSION_ID": B.split(":")[1]}
        with patch.dict(os.environ, env):
            with self.assertRaises(server.IdentityChanged):
                server.Mailbox(A).identity()
            self.assertEqual(server.Mailbox(B).identity(), B)

    def test_interactive_session_keeps_pane_identity(self):
        agent = {"agent": "claude", "agent_session": {"value": C.split(":")[1]}}
        env = {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane", "CLAUDE_CODE_SESSION_ID": B.split(":")[1]}
        with patch.dict(os.environ, env), patch.object(herdr, "herdr_call", return_value={"agent": agent}):
            pane = server.Mailbox()
            self.assertFalse(pane.detached)
            self.assertEqual(pane.identity(), "cc:" + C.split(":")[1])

    def test_uncertain_attempt_never_automatically_repeats(self):
        sent = self.send()
        with store.locked():
            data = store.locate(B, sent["id"])
            data["nudge_attempts"] = [{"outcome": "unknown"}]
            store.atomic_json(store.box(B, "inbox") / (sent["id"] + ".json"), data)
        with patch.object(self.a, "cli", side_effect=AssertionError("must not nudge")):
            self.assertEqual(self.a.delivery(B, sent["id"])["notification"], "unknown")

    def test_acknowledged_information_leaves_attention_but_accepted_task_stays(self):
        task = self.send()
        info = self.a.send(B, "FYI", "Synthetic", "info-1")
        self.b.update(info["id"], "received")
        self.b.update(task["id"], "received")
        self.assertEqual([d["id"] for d in self.b.receive()["messages"]], [task["id"]])
        self.b.update(task["id"], "accepted")
        self.assertEqual([d["id"] for d in self.b.receive()["messages"]], [task["id"]])
        self.b.update(task["id"], "completed", "Synthetic verification completed")
        self.assertEqual(self.b.receive()["messages"], [])

    def test_unflagged_cli_actions_stay_in_mcp_attention(self):
        for kind in ("dispatch", "question", "correction"):
            with self.subTest(kind=kind):
                mid = "unflagged-" + kind
                self.a.cli(
                    "send",
                    "--to",
                    B,
                    "--from",
                    A,
                    "--kind",
                    kind,
                    "--subject",
                    "Synthetic action",
                    "--body",
                    "Review A",
                    "--id",
                    mid,
                )
                self.assertFalse(self.b.receive(mid)["requires_ack"])
                for state in ("received", "accepted"):
                    self.b.update(mid, state)
                    self.assertEqual([d["id"] for d in self.b.receive()["messages"]], [mid])
                self.b.update(mid, "completed", "Synthetic result verified")
                self.assertEqual(self.b.receive()["messages"], [])

    def test_attention_matrix_agrees_across_cli_mcp_and_cards(self):
        store.root.cache_clear()
        kinds = ("dispatch", "question", "correction", "report", "message", "ack", None)
        visible = {
            "pending": {False: kinds, True: kinds},
            "received": {False: ("dispatch", "question", "correction"), True: kinds},
            "accepted": {False: ("dispatch", "question", "correction"), True: kinds},
            "rejected": {False: (), True: ()},
            "completed": {False: (), True: ()},
        }
        expected = set()
        for state, flags in visible.items():
            for requires_ack, attention_kinds in flags.items():
                for kind in kinds:
                    mid = f"matrix-{state}-{int(requires_ack)}-{kind or 'legacy'}"
                    data = {
                        "id": mid,
                        "from": A,
                        "to": B,
                        "subject": mid,
                        "body": "Synthetic",
                        "ts": "2026-10-12T00:00:00Z",
                        "requires_ack": requires_ack,
                    }
                    if kind is not None:
                        data["kind"] = kind
                    if state != "pending":
                        data["ack"] = {"state": state}
                    sub = "inbox" if state == "pending" else "done"
                    store.atomic_json(store.box(B, sub) / (mid + ".json"), data)
                    if kind in attention_kinds:
                        expected.add(mid)
                    with self.subTest(state=state, kind=kind, requires_ack=requires_ack):
                        self.assertEqual(store.needs_attention(data), kind in attention_kinds)
        cli = json.loads(self.b.cli("inbox", "--me", B, "--json", "--attention"))
        messages, offset = [], 0
        while True:
            page = self.b.receive(limit=20, offset=offset)
            self.assertFalse(page["incomplete"])
            messages.extend(page["messages"])
            if page["next_offset"] is None:
                break
            offset = page["next_offset"]
        items, errors = store.collect(B)
        self.assertEqual(errors, [])
        for surface in (cli, messages, cards.pending(items)):
            self.assertEqual({d["id"] for d in surface}, expected)
            self.assertEqual(len(surface), len(expected))
        self.assertEqual([d["id"] for d in messages], [d["id"] for d in cards.pending(items)])
        delivery = json.loads(self.b.cli("inbox", "--me", B, "--json"))
        self.assertEqual({d["id"] for d in delivery}, {d["id"] for d in items if store.state(d) == "pending"})

    def test_terminal_done_copy_wins_across_attention_surfaces(self):
        mid = "stale-action"
        self.a.cli(
            "send",
            "--to",
            B,
            "--from",
            A,
            "--kind",
            "dispatch",
            "--subject",
            "Synthetic",
            "--body",
            "Review",
            "--id",
            mid,
        )
        original = store.locate(B, mid)
        self.b.update(mid, "accepted")
        self.b.update(mid, "completed", "Synthetic result verified")
        store.atomic_json(store.box(B, "inbox") / (mid + ".json"), original)
        self.assertEqual(self.b.receive()["messages"], [])
        self.assertEqual(json.loads(self.b.cli("inbox", "--me", B, "--json", "--attention")), [])
        self.assertEqual(self.b.receive(mid)["state"], "completed")

    def test_malformed_optional_kind_does_not_hide_valid_attention(self):
        store.root.cache_clear()
        valid = self.send()
        for state in ("received", "accepted"):
            for n, kind in enumerate(([], {})):
                mid = f"malformed-{state}-{n}"
                data = {
                    "id": mid,
                    "from": A,
                    "to": B,
                    "subject": mid,
                    "body": "Synthetic",
                    "kind": kind,
                    "requires_ack": False,
                    "ack": {"state": state},
                }
                store.atomic_json(store.box(B, "done") / (mid + ".json"), data)
                with self.subTest(kind=kind, state=state):
                    self.assertFalse(store.needs_attention(data))
                    cli = json.loads(self.b.cli("inbox", "--me", B, "--json", "--attention"))
                    items, errors = store.collect(B)
                    self.assertEqual(errors, [])
                    for surface in (cli, self.b.receive()["messages"], cards.pending(items)):
                        self.assertEqual([d["id"] for d in surface], [valid["id"]])

    def test_pagination_can_reach_every_pending_message(self):
        for i in range(7):
            self.send(key=f"page-{i}")
        first = self.b.receive(limit=5)
        second = self.b.receive(limit=5, offset=first["next_offset"])
        self.assertEqual(len(first["messages"]), 5)
        self.assertEqual(len(second["messages"]), 2)
        self.assertIsNone(second["next_offset"])
        self.assertEqual(len({d["id"] for d in first["messages"] + second["messages"]}), 7)

    def test_partial_inbox_is_not_empty_success(self):
        self.send()
        (store.box(B, "inbox") / "broken.json").write_text("{")
        self.assertTrue(self.b.receive()["incomplete"])
        self.assertEqual(len(self.b.receive()["messages"]), 1)

    def test_idle_timer_waits_then_carries_fyi_and_future_messages_without_ack(self):
        fyi = self.idle_message("idle-fyi", age=90000, urgency="fyi")
        ack = self.idle_message("idle-ack", age=90000, kind="ack", urgency="now")
        waker = server.IdleWaker(self.b, B)
        self.assertIsNone(waker.pending_batch(IDLE_AT))
        due = self.idle_message("idle-due", age=599)
        future = self.idle_message("idle-future")
        self.assertIsNone(waker.pending_batch(IDLE_AT))
        seed, packet = waker.pending_batch(IDLE_AT + 1)
        self.assertEqual(seed, due)
        self.assertEqual(packet, {"ids": [fyi, due, future], "class": "next-turn"})
        self.assertNotIn(ack, packet["ids"])
        self.assertTrue(all(self.b.receive(mid)["state"] == "pending" for mid in packet["ids"]))

    def test_idle_now_needs_a_receiver_grant_and_respects_hold_bounds(self):
        mid = self.idle_message("ungranted-now", urgency="now", kind="dispatch", hold_seconds=60)
        waker = server.IdleWaker(self.b, B)
        self.assertIsNone(waker.pending_batch(IDLE_AT + 59))
        self.assertEqual(waker.pending_batch(IDLE_AT + 60), (mid, {"ids": [mid], "class": "next-turn"}))
        self.rewrite(B, mid, meta={"hold_seconds": 3300})
        self.assertIsNone(waker.pending_batch(IDLE_AT + 3299))
        self.assertEqual(waker.pending_batch(IDLE_AT + 3300)[1]["class"], "next-turn")

    def test_idle_timer_uses_receiver_cache_ttl_and_falls_back_for_invalid_settings(self):
        mid = self.idle_message("cache-hold", hold_seconds=3300)
        waker = server.IdleWaker(self.b, B)
        with patch.dict(os.environ, {"CROSSMAIL_CACHE_TTL": "1200"}):
            self.assertIsNone(waker.pending_batch(IDLE_AT + 899))
            self.assertEqual(waker.pending_batch(IDLE_AT + 900), (mid, {"ids": [mid], "class": "next-turn"}))
        with patch.dict(os.environ, {"CROSSMAIL_CACHE_TTL": "invalid"}):
            self.assertIsNone(waker.pending_batch(IDLE_AT + 3299))
            self.assertIsNotNone(waker.pending_batch(IDLE_AT + 3300))
        with patch.dict(os.environ, {"CROSSMAIL_CACHE_TTL": "1"}):
            self.assertIsNone(waker.pending_batch(IDLE_AT + 59))
            self.assertIsNotNone(waker.pending_batch(IDLE_AT + 60))

    def test_idle_expected_reply_uses_the_receivers_own_sent_copy(self):
        question = self.b.send(A, "Expected question", "Synthetic", "expected-question", kind="question")
        reply = self.a.respond(question["id"], "Expected reply", "expected-reply", urgency="now")
        self.rewrite(B, reply["id"], ts=datetime.fromtimestamp(IDLE_AT, timezone.utc).isoformat())
        self.assertEqual(
            server.IdleWaker(self.b, B).pending_batch(IDLE_AT), (reply["id"], {"ids": [reply["id"]], "class": "now"})
        )
        self.a.update(question["id"], "accepted")
        self.a.update(question["id"], "completed", "Synthetic question resolved")
        self.assertIsNone(server.IdleWaker(self.b, B).pending_batch(IDLE_AT))

    def test_idle_shared_rate_survives_restart_and_only_charges_the_seed_sender(self):
        with patch.object(time, "time", return_value=IDLE_AT - 10), store.locked():
            policy.record_wake(B, A)
        first = self.idle_message("rate-a", kind="correction", urgency="now")
        with patch.object(time, "time", return_value=IDLE_AT):
            self.assertIsNone(server.IdleWaker(self.b, B).pending_batch(IDLE_AT))
            other = self.idle_message("rate-c", sender=server.Mailbox(C), kind="correction", urgency="now")
            self.assertEqual(
                server.IdleWaker(self.b, B).pending_batch(IDLE_AT),
                (other, {"ids": sorted((first, other)), "class": "now"}),
            )
        self.b.update(other, "received")
        with patch.object(time, "time", return_value=IDLE_AT + 590):
            self.assertEqual(
                server.IdleWaker(self.b, B).pending_batch(IDLE_AT + 590), (first, {"ids": [first], "class": "now"})
            )

    def test_idle_durable_attempts_cover_whole_batches_even_after_seed_is_archived(self):
        for n, outcome in enumerate(("unknown", "transport_accepted", "input_busy", "input_unknown")):
            seed = self.idle_message(f"covered-seed-{n}", kind="correction", urgency="now")
            follower = self.idle_message(f"covered-follower-{n}")
            self.rewrite(
                B,
                seed,
                nudge_attempts=[
                    {
                        "outcome": outcome,
                        "via": "channel" if n == 0 else "herdr",
                        "ts": datetime.fromtimestamp(IDLE_AT, timezone.utc).isoformat(),
                        "wake_class": "now",
                        "batch_ids": [seed, follower],
                    }
                ],
            )
            self.b.update(seed, "received")
            with self.subTest(outcome=outcome):
                # a composer that never got text is looked at again after a pause; an uncertain transport never is
                at = IDLE_AT + (59 if outcome in ("input_busy", "input_unknown") else 90000)
                with patch.object(policy, "woken_ids", wraps=policy.woken_ids) as shared:
                    self.assertIsNone(server.IdleWaker(self.b, B).pending_batch(at))
                    shared.assert_called_once()
                if outcome in ("input_busy", "input_unknown"):
                    items, _ = store.collect(B)
                    self.assertFalse({seed, follower} & policy.woken_ids(items))
                self.assertEqual(self.b.receive(follower)["state"], "pending")

    def test_unreadable_composer_is_retried_with_growing_pauses_and_then_left_for_the_next_turn(self):
        mid = self.idle_message("look-again", kind="correction", urgency="now")
        look = {
            "outcome": "input_unknown",
            "batch_ids": [mid],
            "ts": datetime.fromtimestamp(IDLE_AT, timezone.utc).isoformat(),
        }
        for looks, wait in ((1, 60), (3, 240), (7, 1800)):
            self.rewrite(B, mid, nudge_attempts=[look] * looks)
            waker = server.IdleWaker(self.b, B)
            self.assertIsNone(waker.pending_batch(IDLE_AT + wait - 1), looks)
            self.assertEqual(waker.pending_batch(IDLE_AT + wait)[0], mid, looks)
        self.rewrite(B, mid, nudge_attempts=[look, {**look, "outcome": "deferred_working"}])
        self.assertEqual(server.IdleWaker(self.b, B).pending_batch(IDLE_AT + 700)[0], mid)
        self.rewrite(B, mid, nudge_attempts=[look] * 8)
        self.assertIsNone(server.IdleWaker(self.b, B).pending_batch(IDLE_AT + 90000))

    def test_sender_learns_whether_an_idle_receiver_can_be_woken(self):
        send = lambda key: self.a.send(B, "s", "b", key)["wake"]
        with patch.object(policy, "waker_status", return_value=False):
            self.assertEqual(send("wake-0"), "unavailable")
        with patch.object(policy, "waker_status", return_value=True):
            self.assertEqual(send("wake-1"), "unknown")  # a held lease alone proves nothing
            mid = self.a.send(B, "s", "b", "wake-2")["id"]
            for outcome, expected in (
                ("input_unknown", "blocked"),
                ("transport_accepted", "ready"),
                ("input_busy", "unknown"),
            ):
                self.rewrite(B, mid, nudge_attempts=[{"outcome": outcome, "ts": store.now()}])
                self.assertEqual(send("wake-" + outcome), expected)
                self.assertEqual(self.b.health()["last_wake"]["outcome"], outcome)
            self.rewrite(B, mid, nudge_attempts=[{"outcome": "transport_accepted", "ts": "2026-10-20T11:38:18-06:00"}])
            self.assertEqual(send("wake-stale"), "unknown")
            self.assertNotIn("wake", self.a.send(B, "s", "b", "wake-fyi", urgency="fyi"))

    def test_band_shows_what_was_just_delivered_and_forgets_it(self):
        mid = self.a.send(B, "[cc:lead] just arrived", "b", "recent-1")["id"]
        self.assertEqual(view.band(B)["recent_count"], 0)  # still pending
        self.b.update(mid, "received")
        summary = view.band(B)
        self.assertEqual((summary["count"], summary["recent_count"]), (0, 1))
        self.assertEqual(
            (summary["recent"][0]["from"], summary["recent"][0]["subject"]), (A.split(":")[0], "just arrived")
        )
        self.assertEqual(view.recent(B, time.time() + view.RECENT + 5), [])

    def test_idle_deferred_working_is_safe_to_reevaluate(self):
        mid = self.idle_message("working-attempt", kind="correction", urgency="now")
        self.rewrite(B, mid, nudge_attempts=[{"outcome": "deferred_working", "batch_ids": [mid]}])
        self.assertEqual(server.IdleWaker(self.b, B).pending_batch(IDLE_AT), (mid, {"ids": [mid], "class": "now"}))

    def test_idle_live_channel_covers_only_granted_now_from_its_allowed_senders(self):
        covered = self.idle_message("channel-now", kind="correction", urgency="now")
        notice = self.idle_message("channel-notice", age=600)
        other = self.idle_message("channel-other", sender=server.Mailbox(C), kind="correction", urgency="now")
        path = store.root() / (".channel-" + hashlib.sha256(B.encode()).hexdigest() + ".lock")
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.pwrite(fd, json.dumps({"until": time.time() + 60, "allow_from": [A]}).encode(), 0)
            self.assertEqual(policy.channel_coverage(B), frozenset({A}))
            self.assertEqual(
                server.IdleWaker(self.b, B).pending_batch(IDLE_AT), (other, {"ids": [notice, other], "class": "now"})
            )
            self.b.update(other, "received")
            self.assertEqual(
                server.IdleWaker(self.b, B).pending_batch(IDLE_AT), (notice, {"ids": [notice], "class": "next-turn"})
            )
        finally:
            os.close(fd)
        self.assertEqual(policy.channel_coverage(B), frozenset())
        self.assertEqual(server.IdleWaker(self.b, B).pending_batch(IDLE_AT)[0], covered)

    def test_idle_tick_uses_one_private_batch_packet_and_recovers_unknown_without_retry(self):
        mid = self.idle_message("tick-seed", kind="correction", urgency="now")
        follower = self.idle_message("tick-fyi", urgency="fyi")
        agent = {"agent": "cc", "agent_session": {"value": B.split(":")[1]}, "agent_status": "idle"}
        packets, paths = [], []

        def nudge(*args):
            self.assertEqual(args[:8], ("nudge", mid, "--to", B, "--role", "peer", "--notice", "agent-line"))
            self.assertNotIn("--retry", args)
            path = Path(args[args.index("--wake-batch-file") + 1])
            packet = json.loads(path.read_text())
            packets.append(packet)
            paths.append(path)
            with store.locked(timeout=0.1):  # no external transport may hold the global mailbox lock
                data = store.locate(B, mid)
                data["nudge_attempts"] = [
                    {"outcome": "unknown", "batch_ids": packet["ids"], "wake_class": packet["class"]}
                ]
                store.atomic_json(store.box(B, "inbox") / (mid + ".json"), data)
            raise subprocess.TimeoutExpired("synthetic batch", 45)

        with (
            patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane"}),
            patch.object(herdr, "herdr_call", return_value={"agent": agent}),
            patch.object(self.b, "cli", side_effect=nudge),
        ):
            with self.assertRaises(subprocess.TimeoutExpired):
                server.IdleWaker(self.b, B).tick()
            server.IdleWaker(self.b, B).tick()
        self.assertEqual(packets, [{"ids": sorted((mid, follower)), "class": "now"}])
        self.assertTrue(all(not path.exists() for path in paths))
        self.assertEqual(self.b.receive(mid)["state"], "pending")

    def test_only_the_private_waker_treats_a_deferral_as_a_normal_tick(self):
        public = ("nudge", "seed", "--to", B)
        private = (*public, "--wake-batch-file", "packet", "--notice", "agent-line")
        for args, expected in ((public, 2), (private, os.EX_TEMPFAIL)):
            parsed = cli.parser().parse_args(args)
            with patch.object(wake, "cmd_nudge", return_value=2):
                self.assertEqual(parsed.f(parsed), expected)
            with patch.object(wake, "cmd_nudge", side_effect=ValueError("uncertain")):
                with self.assertRaisesRegex(ValueError, "uncertain"):
                    parsed.f(parsed)
        deferred = subprocess.CompletedProcess(private, os.EX_TEMPFAIL, "pending", "")
        with patch.object(subprocess, "run", return_value=deferred):
            self.assertEqual(self.b.cli(*private), "pending")
            for args in (public, ("send", "--body", "--wake-batch-file")):
                with self.assertRaises(ValueError):
                    self.b.cli(*args)
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(private, 2, "", "error")):
            with self.assertRaisesRegex(ValueError, "error"):
                self.b.cli(*private)

    def test_receiver_timer_to_real_cli_claim_and_notice_without_implicit_ack(self):
        dispatch = self.b.send(A, "Job", "Own brief", "bridge-job", kind="dispatch")["id"]
        self.a.update(dispatch, "accepted")
        report = self.a.respond(dispatch, "Done", "bridge-reply", urgency="now")["id"]
        sidecar = self.a.send(B, "FYI", "Data", "bridge-fyi", urgency="fyi")["id"]
        binary = Path(self.tmp.name) / "bin"
        binary.mkdir()
        log = Path(self.tmp.name) / "prompts.json"
        agent = {
            "agent": "claude",
            "agent_session": {"value": B.split(":")[1]},
            "agent_status": "idle",
            "pane_id": "test-pane",
        }
        frame = "history\n" + "─" * 40 + "\n❯ \n" + "─" * 40 + "\nprojects (main) Fable 5.1 28%"
        executable = binary / "herdr"
        executable.write_text(
            f"#!{sys.executable}\n"
            + "import json,sys\nfrom pathlib import Path\n"
            + f"agent={agent!r}\ncommand=sys.argv[2]\n"
            + f"if command=='read':\n print({frame!r});sys.exit(0)\n"
            + f"if command=='prompt':\n Path({str(log)!r}).write_text(json.dumps(sys.argv[4]))\n"
            + "print(json.dumps({'result':{'agents':[agent]} if command=='list' else {'agent':agent}}))\n"
        )
        executable.chmod(0o700)
        with patch.dict(
            os.environ,
            {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane", "PATH": str(binary) + os.pathsep + os.environ["PATH"]},
        ):
            server.IdleWaker(self.b, B).tick()
            first = log.read_bytes()
            server.IdleWaker(self.b, B).tick()
            self.assertEqual(log.read_bytes(), first)
            self.assertEqual(self.b.receive(report)["state"], "pending")
            self.assertEqual(self.b.receive(sidecar)["state"], "pending")
            data = store.locate(B, report)
            self.assertEqual(len(data["nudge_attempts"]), 1)
            attempt = data["nudge_attempts"][0]
            self.assertEqual(attempt["outcome"], "transport_accepted")
            self.assertEqual(set(attempt["batch_ids"]), {report, sidecar})
            self.assertEqual(attempt["wake_class"], "now")
            self.assertIn(" · 1 more [mail:" + report + "]", json.loads(first))
            self.b.update(report, "received")
            self.assertIsNone(server.IdleWaker(self.b, B).pending_batch())

    def test_idle_tick_never_calls_transport_for_working_blocked_or_unknown_state(self):
        self.idle_message("idle-state", kind="correction", urgency="now")
        for status in ("working", "blocked", None):
            agent = {"agent": "cc", "agent_session": {"value": B.split(":")[1]}, "agent_status": status}
            with (
                self.subTest(status=status),
                patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane"}),
                patch.object(herdr, "herdr_call", return_value={"agent": agent}),
                patch.object(server.IdleWaker, "pending_batch", side_effect=AssertionError("must not scan while busy")),
                patch.object(self.b, "cli", side_effect=AssertionError("receiver is not idle")),
            ):
                server.IdleWaker(self.b, B).tick()

    def test_idle_empty_mailbox_does_not_launch_transport_or_write_receipts(self):
        agent = {"agent": "cc", "agent_session": {"value": B.split(":")[1]}, "agent_status": "idle"}
        with (
            patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane"}),
            patch.object(herdr, "herdr_call", return_value={"agent": agent}),
            patch.object(self.b, "cli", side_effect=AssertionError("nothing pending")),
        ):
            server.IdleWaker(self.b, B).tick()
        self.assertEqual(list(Path(self.tmp.name).rglob("*.json")), [])

    def test_idle_tick_preserves_native_claude_alias_normalization(self):
        agent = {"agent": "claude", "agent_session": {"value": B.split(":")[1]}, "agent_status": "idle"}
        packet = {"ids": ["synthetic-alias"], "class": "next-turn"}
        with (
            patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane"}),
            patch.object(herdr, "herdr_call", return_value={"agent": agent}),
            patch.object(server.IdleWaker, "pending_batch", return_value=("synthetic-alias", packet)) as scan,
            patch.object(self.b, "cli") as transport,
        ):
            self.assertEqual(self.b.identity(), B)
            server.IdleWaker(self.b, B).tick()
        scan.assert_called_once()
        self.assertEqual(transport.call_args.args[:4], ("nudge", "synthetic-alias", "--to", B))

    def test_invalid_herdr_identity_releases_binding_instead_of_waking(self):
        agent = {"agent": None, "agent_session": {"value": B.split(":")[1]}, "agent_status": "idle"}
        with (
            patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane"}),
            patch.object(self.b, "identity", return_value=B),
            patch.object(herdr, "herdr_call", return_value={"agent": agent}),
            patch.object(self.b, "cli") as transport,
        ):
            with self.assertRaises(server.IdentityChanged):
                server.IdleWaker(self.b, B).tick()
        transport.assert_not_called()

    def test_idle_identity_is_rechecked_after_scan(self):
        self.idle_message("identity-scan", kind="correction", urgency="now")
        before = {"agent": "cc", "agent_session": {"value": B.split(":")[1]}, "agent_status": "idle"}
        with (
            patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane"}),
            patch.object(self.b, "identity", side_effect=[B, C]),
            patch.object(herdr, "herdr_call", return_value={"agent": before}),
            patch.object(self.b, "cli", side_effect=AssertionError("receiver changed")),
        ):
            with self.assertRaisesRegex(ValueError, "Receiver changed"):
                server.IdleWaker(self.b, B).tick()

    def test_idle_missing_timestamp_and_incomplete_mailbox_do_not_wake(self):
        mid = self.idle_message("invalid-ts", kind="correction", urgency="now")
        waker = server.IdleWaker(self.b, B)
        for stamp in (None, "not-a-time", "2026-10-19T00:00:00"):
            self.rewrite(B, mid, ts=stamp)
            self.assertIsNone(waker.pending_batch(IDLE_AT))
        (store.box(B, "inbox") / "broken.json").write_text("{")
        with self.assertRaisesRegex(ValueError, "Mailbox incomplete"):
            waker.pending_batch(IDLE_AT)

    def test_idle_policy_root_is_prewarmed_before_the_global_lock(self):
        self.idle_message("policy-root", kind="correction", urgency="now")
        original, first = store.root, []

        def root():
            if not first:
                first.append(True)
                with store.locked(timeout=0.1):
                    pass
            return original()

        with patch.object(store, "root", side_effect=root):
            self.assertIsNotNone(server.IdleWaker(self.b, B).pending_batch(IDLE_AT))
        self.assertEqual(first, [True])

    def test_idle_invalid_attempt_history_defers_instead_of_risking_a_duplicate(self):
        mid = self.idle_message("invalid-attempt", kind="correction", urgency="now")
        for attempts in (
            {},
            ["unknown"],
            [{"outcome": "unknown", "batch_ids": "other-id"}],
            [{"outcome": "transport_accepted", "batch_ids": [42]}],
        ):
            self.rewrite(B, mid, nudge_attempts=attempts)
            with self.subTest(attempts=attempts), self.assertRaisesRegex(ValueError, "Invalid delivery"):
                server.IdleWaker(self.b, B).pending_batch(IDLE_AT)

    def test_idle_lease_is_exclusive_per_receiver_and_recovers_on_close(self):
        with server.wake_lease(B) as first:
            self.assertTrue(first)
            with server.wake_lease(B) as duplicate, server.wake_lease(C) as other:
                self.assertFalse(duplicate)
                self.assertTrue(other)
        with server.wake_lease(B) as recovered:
            self.assertTrue(recovered)

    def test_idle_outside_herdr_is_passive_including_lifespan(self):
        async def check():
            mcp = server.server(self.b)
            async with mcp.settings.lifespan(mcp):
                await anyio.sleep(0.01)

        with (
            patch.object(self.b, "identity", side_effect=AssertionError("passive outside Herdr")),
            patch.object(server.IdleWaker, "pending_batch", side_effect=AssertionError("must not scan")),
        ):
            server.IdleWaker(self.b, B).tick()
            anyio.run(check)
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    @contextmanager
    def stdio_waker(self, initialize=True):
        # Only Herdr discovery is synthetic; main, stdio, lifespan and flock are real.
        code = """
import sys
from crossmail import herdr, server
herdr.herdr_call = lambda *a, **k: {'agent': {
    'agent': 'cc', 'agent_session': {'value': sys.argv[2].split(':')[1]},
    'agent_status': 'working'}}
sys.argv = ['crossmail-mcp', '--me', sys.argv[1]]
server.main()
"""
        env = dict(os.environ, HERDR_ENV="1", HERDR_PANE_ID="synthetic")
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(
                [sys.executable, "-c", code, B], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, env=env
            )
            try:
                if initialize:
                    request = {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-11-25",
                            "capabilities": {},
                            "clientInfo": {"name": "synthetic-eof-test", "version": "1"},
                        },
                    }
                    process.stdin.write((json.dumps(request) + "\n").encode())
                    process.stdin.flush()
                    self.assertTrue(select.select([process.stdout], [], [], 30)[0], "initialize timed out")
                    self.assertEqual(json.loads(process.stdout.readline())["id"], 1)
                yield process
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.terminate()  # only this test's synthetic child
                    process.wait(timeout=5)
                process.stdout.close()

    def wait_for_wake_lease(self):
        # cold start of python + the MCP SDK on a loaded external disk measured past 7 s (flaky 2026-10-20)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            with server.wake_lease(B) as available:
                if not available:
                    return
            time.sleep(0.02)
        self.fail("synthetic stdio server did not acquire its wake lease")

    def test_stdio_eof_before_initialize_exits_and_releases_wake_lease(self):
        with self.stdio_waker(initialize=False) as process:
            self.wait_for_wake_lease()
            self.assertIsNone(process.poll())
            process.stdin.close()
            self.assertEqual(process.wait(timeout=3), 0)
            with server.wake_lease(B) as available:
                self.assertTrue(available)

    def test_stdio_eof_after_initialize_allows_live_replacement_to_take_lease(self):
        with self.stdio_waker() as first:
            self.wait_for_wake_lease()
            with self.stdio_waker() as replacement:
                self.assertIsNone(first.poll())  # open stdin is not a disconnected transport
                first.stdin.close()
                self.assertEqual(first.wait(timeout=3), 0)
                self.wait_for_wake_lease()
                self.assertIsNone(replacement.poll())
                replacement.stdin.close()
                self.assertEqual(replacement.wait(timeout=3), 0)
            with server.wake_lease(B) as available:
                self.assertTrue(available)

    def test_idle_lifespan_runs_one_consumer_and_releases_lease_on_shutdown(self):
        calls = []

        async def check():
            first, second = server.server(self.b), server.server(server.Mailbox(B))
            async with first.settings.lifespan(first):
                with anyio.fail_after(2):
                    while not calls:
                        await anyio.sleep(0.001)
                async with second.settings.lifespan(second):
                    await anyio.sleep(0.02)
                    self.assertEqual(len(calls), 1)
                with server.wake_lease(B) as available:
                    self.assertFalse(available)
            with server.wake_lease(B) as available:
                self.assertTrue(available)

        with (
            patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PANE_ID": "test-pane"}),
            patch.object(server.Mailbox, "identity", return_value=B),
            patch.object(server.IdleWaker, "tick", side_effect=lambda: calls.append(True)),
        ):
            anyio.run(check)

    def test_stale_receiver_releases_lease_for_live_replacement(self):
        stale, live = server.Mailbox(B), server.Mailbox(B)
        calls = []

        def tick(waker):
            calls.append(waker.mailbox)
            if waker.mailbox is stale:
                raise server.IdentityChanged("Caller session changed")

        async def check():
            async with anyio.create_task_group() as group:
                group.start_soon(server.watch_idle, stale, 0.005)
                with anyio.fail_after(2):
                    while stale not in calls:
                        await anyio.sleep(0.001)
                    group.start_soon(server.watch_idle, live, 0.005)
                    while live not in calls:
                        await anyio.sleep(0.001)
                group.cancel_scope.cancel()
            with server.wake_lease(B) as available:
                self.assertTrue(available)

        with (
            patch.dict(os.environ, {"HERDR_ENV": "1"}),
            patch.object(stale, "identity", side_effect=[B] + [server.IdentityChanged("stale")] * 100),
            patch.object(live, "identity", return_value=B),
            patch.object(server.IdleWaker, "tick", autospec=True, side_effect=tick),
        ):
            anyio.run(check)
        self.assertEqual(calls.count(stale), 1)

    def test_repeated_transport_unavailable_logs_once_until_recovery(self):
        calls = []

        def tick():
            calls.append(True)
            if len(calls) != 3:
                raise OSError("synthetic unavailable")

        async def check():
            async with anyio.create_task_group() as group:
                group.start_soon(server.watch_idle, self.b, 0.005)
                with anyio.fail_after(2):
                    while len(calls) < 6:
                        await anyio.sleep(0.001)
                group.cancel_scope.cancel()

        logger = Mock()
        with (
            patch.dict(os.environ, {"HERDR_ENV": "1"}),
            patch.object(self.b, "identity", return_value=B),
            patch.object(server.IdleWaker, "tick", side_effect=tick),
            patch.object(logging, "getLogger", return_value=logger),
        ):
            anyio.run(check)
        self.assertEqual(logger.warning.call_count, 2)

    def test_stdio_sdk_roundtrip_and_schema(self):
        async def check():
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "crossmail.server", "--me", A],
                env={"CROSSMAIL_ROOT": self.tmp.name, "HERDR_ENV": "0"},
            )
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as client:
                    initialized = await client.initialize()
                    self.assertIn("No model polling loop", initialized.instructions)
                    listed = await client.list_tools()
                    self.assertEqual(
                        {t.name for t in listed.tools},
                        {
                            "contacts",
                            "send",
                            "receive",
                            "respond",
                            "update",
                            "delivery",
                            "peek",
                            "health",
                            "lanes",
                            "talk",
                        },
                    )
                    readonly = {t.name for t in listed.tools if t.annotations and t.annotations.readOnlyHint}
                    self.assertEqual(readonly, {"contacts", "receive", "peek", "health"})
                    schema = next(t.inputSchema for t in listed.tools if t.name == "receive")
                    self.assertEqual(schema["properties"]["limit"]["maximum"], 20)
                    self.assertEqual(schema["properties"]["offset"]["minimum"], 0)
                    for name in ("send", "respond"):
                        props = next(t.inputSchema for t in listed.tools if t.name == name)["properties"]
                        self.assertEqual(props["urgency"]["default"], "next-turn")
                        self.assertEqual(set(props["urgency"]["enum"]), {"fyi", "next-turn", "now"})
                        hold = next(item for item in props["hold_seconds"]["anyOf"] if item.get("type") == "integer")
                        self.assertEqual((hold["minimum"], hold["maximum"]), (60, 3300))
                    for tool in listed.tools:
                        self.assertNotIn("me", tool.inputSchema.get("properties", {}))
                        self.assertNotIn("from", tool.inputSchema.get("properties", {}))
                    with store.locked():
                        waiting = asyncio.create_task(client.call_tool("receive", {}))
                        await asyncio.sleep(0.1)
                        await asyncio.wait_for(client.send_ping(), timeout=2)
                    self.assertFalse((await waiting).isError)
                    result = await client.call_tool(
                        "send", {"to": B, "subject": "SDK", "body": "Synthetic", "request_id": "sdk-first"}
                    )
                    self.assertFalse(result.isError)
                    data = json.loads(result.content[0].text)
                    self.assertTrue(data["stored"])
                    self.assertEqual(data["notification"], "deferred_next_turn")
                    self.assertEqual(store.locate(B, data["id"])["meta"], {"urgency": "next-turn"})
                    urgent = await client.call_tool(
                        "send",
                        {
                            "to": B,
                            "subject": "SDK now",
                            "body": "Synthetic",
                            "request_id": "sdk-now",
                            "urgency": "now",
                            "hold_seconds": 60,
                        },
                    )
                    self.assertFalse(urgent.isError)
                    urgent_data = json.loads(urgent.content[0].text)
                    self.assertEqual(urgent_data["notification"], "deferred_receiver_policy")
                    self.assertEqual(store.locate(B, urgent_data["id"])["meta"], {"urgency": "now", "hold_seconds": 60})
                    incoming = self.b.send(A, "SDK incoming", "Synthetic", "sdk-incoming", "sdk-thread")
                    for name in ("peek", "health"):
                        observed = await client.call_tool(name, {})
                        self.assertFalse(observed.isError)
                        summary = json.loads(observed.content[0].text)
                        self.assertFalse(summary["incomplete"])
                        if name == "peek":
                            self.assertEqual(summary["count"], 1)
                        else:
                            self.assertFalse(summary["configured"])
                            self.assertIsNone(summary["last_receipt"])
                    self.assertEqual(store.state(store.locate(A, incoming["id"])), "pending")
                    response = await client.call_tool(
                        "respond",
                        {
                            "message_id": incoming["id"],
                            "body": "SDK report",
                            "request_id": "sdk-report",
                            "urgency": "fyi",
                            "hold_seconds": 3300,
                        },
                    )
                    self.assertFalse(response.isError)
                    report = json.loads(response.content[0].text)
                    # it answers B's own open message, so B's policy holds it like any next-turn message
                    self.assertEqual(report["notification"], "deferred_next_turn")
                    received = self.b.receive(report["id"])
                    self.assertEqual(received["in_reply_to"], incoming["id"])
                    self.assertEqual(received["thread"], "sdk-thread")
                    self.assertEqual(store.locate(B, report["id"])["meta"], {"urgency": "fyi", "hold_seconds": 3300})
                    before = {p for p in Path(self.tmp.name).rglob("*.json")}
                    invalid_options = (
                        {"urgency": "urgent"},
                        {"hold_seconds": 59},
                        {"hold_seconds": 3301},
                        {"hold_seconds": True},
                        {"hold_seconds": "600"},
                    )
                    for tool in ("send", "respond"):
                        args = {"to": B, "subject": "Invalid SDK"} if tool == "send" else {"message_id": incoming["id"]}
                        for option in invalid_options:
                            invalid = await client.call_tool(
                                tool, args | {"body": "Synthetic", "request_id": "invalid-option"} | option
                            )
                            self.assertTrue(invalid.isError, (tool, option))
                    self.assertEqual({p for p in Path(self.tmp.name).rglob("*.json")}, before)
                    invalid = await client.call_tool(
                        "send", {"to": "cc:22222222", "subject": "SDK", "body": "Synthetic", "request_id": "invalid"}
                    )
                    self.assertTrue(invalid.isError)

        asyncio.run(check())


if __name__ == "__main__":
    unittest.main()
