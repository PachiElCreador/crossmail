"""Logical lane mailboxes (lane:<slug>): namespace, states, races, fencing, crash recovery, hooks, and MCP."""

import asyncio
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from crossmail import agy_hook, claude_hook, codex_hook, herdr, lanes, server, store


CC_SID = "11111111-1111-4111-8111-111111111111"
CC_FORK_SID = "44444444-4444-4444-8444-444444444444"
AGY_SID = "22222222-2222-4222-8222-222222222222"
CODEX_SID = "33333333-3333-4333-8333-333333333333"
CC = "cc:" + CC_SID
CC_FORK = "cc:" + CC_FORK_SID
AGY = "agy:" + AGY_SID
CODEX = "codex:" + CODEX_SID


class LanesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "mail"
        self.root.mkdir()
        self.env = {
            **os.environ,
            "CROSSMAIL_ROOT": str(self.root),
            "CROSSMAIL_PASSIVE": "1",
            "HERDR_ENV": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.patch_env = patch.dict(os.environ, self.env, clear=True)
        self.patch_env.start()
        store.root.cache_clear()
        self.cc = server.Mailbox(CC)
        self.cc_fork = server.Mailbox(CC_FORK)
        self.agy = server.Mailbox(AGY)
        self.codex = server.Mailbox(CODEX)

    def tearDown(self):
        self.patch_env.stop()
        store.root.cache_clear()
        self.tmp.cleanup()

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "crossmail.cli", *args],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_the_same_takeover_can_happen_again(self):
        lanes.create_lane("export", CC)
        lanes.send_to_lane("export", CODEX, "task", "body", kind="dispatch", mid="m1")
        gone = lambda _addr: "idle"
        lanes.claim_message("export", "m1", CC, presence_fn=gone)
        for who, before in ((AGY, CC), (CC, AGY), (AGY, CC)):
            lanes.claim_message("export", "m1", who, reason="stale", take_over_from=before, presence_fn=gone)
        self.assertEqual(lanes.locate_lane_message("export", "m1")["claim"]["by"], AGY)
        self.assertEqual(len(store.collect(CC, subs=("inbox",))[0]), 2)
        self.agy.update("m1", "completed", "done")

    def test_namespace_reservation_across_cli_and_mcp(self):
        for bad in (
            ["send", "--to", CC, "--from", "lane:search-ux", "--subject", "s", "--body", "b"],
            ["inbox", "--me", "lane:search-ux"],
            ["read", "m1", "--me", "lane:search-ux"],
            ["ack", "m1", "--me", "lane:search-ux"],
            ["status", "--to", "lane:search-ux"],
            ["nudge", "m1", "--to", "lane:search-ux"],
            ["nudge", "m1", "--to", "lane:search-ux", "--via", "codex-queue"],
            ["send", "--to", "lane:search-ux", "--from", CC, "--subject", "s", "--body", "b", "--legacy"],
            ["send", "--to", "lane:missing-lane", "--from", CC, "--subject", "s", "--body", "b"],
        ):
            with self.subTest(bad=bad):
                res = self.cli(*bad)
                self.assertNotEqual(res.returncode, 0, res.stdout)

        with self.assertRaises(ValueError):
            server.Mailbox("lane:search-ux")
        for extra in (["--json"], ["--band"]):
            view = subprocess.run(
                [sys.executable, "-m", "crossmail.view", "--me", "lane:search-ux", *extra],
                env=self.env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertNotEqual(view.returncode, 0)
            self.assertEqual(view.stdout, "")
        with self.assertRaises(ValueError):
            self.codex.send("lane:missing-lane", "Subject", "Body", "req-missing")
        for bad_slug in ("lane:ab", "lane:Bad_Slug", "lane:../escape", "lane:-leading"):
            with self.subTest(bad_slug=bad_slug):
                with self.assertRaises(ValueError):
                    lanes.lane_slug(bad_slug)

    def test_four_explicit_states_and_fail_closed_orphan_or_corrupt(self):
        st, data, err = lanes.inspect_state("search-ux")
        self.assertEqual((st, data, err), ("nonexistent", None, None))

        # Orphan inbox file without lane.json MUST fail closed and never be auto-adopted.
        orphan_dir = self.root / "lane_search-ux" / "inbox"
        orphan_dir.mkdir(parents=True)
        (orphan_dir / "orphan-1.json").write_text(json.dumps({"id": "orphan-1"}))
        st, _, err = lanes.inspect_state("search-ux")
        self.assertEqual(st, "corrupt_or_orphaned")
        self.assertIn("lane.json", err)
        with self.assertRaises(ValueError):
            lanes.create_lane("search-ux", CC)
        with self.assertRaises(ValueError):
            self.codex.send("lane:search-ux", "s", "b", "req-orphan")

        # Healthy sibling lane still lists alongside corrupt/orphaned lane, with incomplete=True.
        lanes.create_lane("export", CC, own=True, refs=["app/export"])
        # Corrupt manifest in another lane fails closed.
        bad_manifest = self.root / "lane_broken-lane" / "lane.json"
        bad_manifest.parent.mkdir(parents=True)
        bad_manifest.write_text("{corrupt")
        listed = self.cc.lanes("list")
        self.assertTrue(listed["incomplete"])
        by_slug = {item["slug"]: item for item in listed["lanes"]}
        self.assertEqual(by_slug["search-ux"]["state"], "corrupt_or_orphaned")
        self.assertEqual(by_slug["broken-lane"]["state"], "corrupt_or_orphaned")
        self.assertEqual(by_slug["export"]["state"], "owned")
        self.assertEqual(by_slug["export"]["owner"], CC)

        # Release transitions owned -> unassigned.
        rel = self.cc.lanes("release", lane="export", expected_version=1, reason="pause")
        self.assertIsNone(rel["owner"])
        self.assertEqual(rel["version"], 2)
        st, _, _ = lanes.inspect_state("export")
        self.assertEqual(st, "unassigned")

    def test_concurrent_multiprocess_claim_race_and_idempotency(self):
        lanes.create_lane("race-lane", CC)
        mid = self.codex.send("lane:race-lane", "Task", "Do race work", "race-msg", kind="dispatch")["id"]

        workers = []
        for idx in range(6):
            actor = f"agy:00000000-0000-4000-8000-00000000000{idx}"
            cmd = [
                sys.executable,
                "-m",
                "crossmail.cli",
                "lane",
                "claim",
                "race-lane",
                mid,
                "--me",
                actor,
                "--reason",
                f"worker-{idx}",
                "--request-id",
                f"claim-req-{idx}",
            ]
            workers.append(
                (
                    idx,
                    actor,
                    subprocess.Popen(cmd, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
                )
            )

        winners, losers = [], []
        for idx, actor, proc in workers:
            out, err = proc.communicate(timeout=30)
            if proc.returncode == 0:
                winners.append((idx, actor, json.loads(out)))
            else:
                losers.append((idx, actor, err))

        self.assertEqual(len(winners), 1, f"expected 1 winner, got {winners}")
        self.assertEqual(len(losers), 5)
        win_idx, win_actor, win_res = winners[0]
        self.assertEqual(win_res["claimed_by"], win_actor)
        for _, _, err in losers:
            self.assertIn("conflict", err)
            self.assertIn(win_actor, err)

        # Idempotent retry by the winner with identical request_id + args succeeds cleanly.
        retry = self.cli(
            "lane",
            "claim",
            "race-lane",
            mid,
            "--me",
            win_actor,
            "--reason",
            f"worker-{win_idx}",
            "--request-id",
            f"claim-req-{win_idx}",
        )
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(json.loads(retry.stdout)["claimed_by"], win_actor)

        # Same request_id with different args is rejected.
        bad_retry = self.cli(
            "lane",
            "claim",
            "race-lane",
            mid,
            "--me",
            win_actor,
            "--reason",
            "different-reason",
            "--request-id",
            f"claim-req-{win_idx}",
        )
        self.assertNotEqual(bad_retry.returncode, 0)
        self.assertIn("different arguments", bad_retry.stderr)

    def test_seen_by_vs_claim_and_late_hook_confirmation_codex_case2(self):
        lanes.create_lane("atlas-export", CC, own=True)
        m1 = self.codex.send("lane:atlas-export", "Fix quoted commas", "Body 1", "export-1", kind="dispatch")["id"]
        m2 = self.codex.send("lane:atlas-export", "Add export icon", "Body 2", "export-2", kind="dispatch")["id"]

        # CC claims m1; m2 remains unclaimed.
        self.cc.lanes("claim", lane="atlas-export", message_id=m1, request_id="cc-claim-1")

        # CC passive hook delivers ONLY m2 (not already-claimed m1).
        cc_transcript = Path(self.tmp.name) / f"{CC_SID}.jsonl"
        cc_transcript.write_text("")
        out = claude_hook.passive(
            {
                "hook_event_name": "PostToolUse",
                "session_id": CC_SID,
                "transcript_path": str(cc_transcript),
            }
        )
        self.assertIn("[lane:atlas-export]", out["systemMessage"])
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn(f'id="{m2}"', ctx)
        self.assertIn('lane="atlas-export"', ctx)
        self.assertNotIn(f'id="{m1}"', ctx)

        # Transcript records CC received the hook block -> next hook call marks seen_by[CC], NOT done/.
        cc_transcript.write_text(
            json.dumps(
                {
                    "sessionId": CC_SID,
                    "attachment": {"type": "hook_additional_context", "hookEvent": "PostToolUse", "content": [ctx]},
                }
            )
            + "\n"
        )
        out2 = claude_hook.passive(
            {
                "hook_event_name": "PostToolUse",
                "session_id": CC_SID,
                "transcript_path": str(cc_transcript),
            }
        )
        self.assertEqual(out2, {})
        self.assertTrue((self.root / "lane_atlas-export" / "inbox" / f"{m2}.json").is_file())
        self.assertFalse((self.root / "lane_atlas-export" / "done" / f"{m2}.json").exists())
        m2_env = lanes.locate_lane_message("atlas-export", m2)
        self.assertIn(CC, m2_env["seen_by"])
        self.assertIsNone(m2_env["claim"])

        # CC hands off lane to AGY (v1 -> v2). m1 stays exclusively claimed by CC; m2 is still unclaimed!
        ho = self.cc.lanes("handoff", lane="atlas-export", to=AGY, expected_version=1, reason="handing over to AGY")
        self.assertEqual(ho["owner"], AGY)
        self.assertEqual(ho["preserved_claims_count"], 1)
        self.assertEqual(ho["unclaimed_count"], 1)

        # Late mark_seen from CC does NOT hide or complete m2 for AGY.
        self.assertTrue(lanes.mark_seen("atlas-export", m2, CC))
        self.assertTrue((self.root / "lane_atlas-export" / "inbox" / f"{m2}.json").is_file())

        # AGY PreInvocation hook delivers m2 (unseen by AGY) and skips m1 (claimed by CC).
        agy_art = Path(self.tmp.name) / "brain" / AGY_SID
        agy_transcript = agy_art / ".system_generated" / "logs" / "transcript_full.jsonl"
        agy_transcript.parent.mkdir(parents=True)
        agy_transcript.write_text("")
        agy_pre = agy_hook.hook(
            {
                "hookEventName": "PreInvocation",
                "conversationId": AGY_SID,
                "rootConversationId": AGY_SID,
                "artifactDirectoryPath": str(agy_art),
                "transcriptPath": str(agy_transcript),
            }
        )
        step = agy_pre["injectSteps"][0]["systemMessage"]
        self.assertIn("[lane:atlas-export]", step["metadata"]["user_markdown"])
        self.assertIn(f'id="{m2}"', step["systemMessage"])
        self.assertIn('lane="atlas-export"', step["systemMessage"])
        self.assertNotIn(f'id="{m1}"', step["systemMessage"])

        # Simulate AGY transcript recording the injected SYSTEM_MESSAGE + subsequent MODEL step, then Stop.
        wrapped = (
            "The following is a <SYSTEM_MESSAGE> not actually sent by the user. "
            "It is provided by the system as important information to pay attention to.\n\n"
            "<SYSTEM_MESSAGE>\n"
            "The following system message was injected by a PreInvocation hook:\n"
            + step["systemMessage"]
            + "\n</SYSTEM_MESSAGE>"
        )
        agy_transcript.write_text(
            json.dumps(
                {
                    "step_index": 1,
                    "source": "SYSTEM_SDK",
                    "type": "SYSTEM_MESSAGE",
                    "status": "DONE",
                    "content": wrapped,
                }
            )
            + "\n"
            + json.dumps(
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "content": "ok"}
            )
            + "\n"
        )
        agy_stop = agy_hook.hook(
            {
                "hookEventName": "Stop",
                "conversationId": AGY_SID,
                "rootConversationId": AGY_SID,
                "artifactDirectoryPath": str(agy_art),
                "transcriptPath": str(agy_transcript),
            }
        )
        self.assertEqual(agy_stop, {})
        self.assertIn(AGY, lanes.locate_lane_message("atlas-export", m2)["seen_by"])
        self.assertFalse(lanes.has_owned_pending_fast(AGY))

        # AGY cannot steal or complete m1 (still CC's claim), while CC CAN still complete m1!
        with self.assertRaises(ValueError):
            self.agy.lanes("claim", lane="atlas-export", message_id=m1, reason="try steal")
        with self.assertRaises(ValueError):
            self.agy.update(m1, "completed", "not mine")
        done1 = self.cc.update(m1, "completed", "Fixed in SHA abc123")
        self.assertEqual(done1["state"], "completed")

        # AGY claims m2, responds to Codex (with meta.lane), and completes m2.
        self.agy.lanes("claim", lane="atlas-export", message_id=m2, request_id="agy-claim-2")
        rep = self.agy.respond(m2, "Icon added", "agy-rep-2", urgency="fyi")
        self.assertEqual(rep["to"], CODEX)
        rep_env = store.locate(CODEX, rep["id"])
        self.assertEqual(rep_env["meta"]["lane"], "atlas-export")
        self.assertEqual(rep_env["in_reply_to"], m2)
        done2 = self.agy.update(m2, "completed", "Verified in sim")
        self.assertEqual(done2["state"], "completed")
        self.assertEqual(self.codex.outgoing(m2, "lane:atlas-export")["state"], "completed")

    def test_fencing_against_working_owner_and_version_cas_races_codex_cases3_and5(self):
        lanes.create_lane("search-ux", CC, own=True)
        m1 = self.codex.send("lane:search-ux", "Polish composer", "Body", "ux-1", kind="dispatch")["id"]

        # Verify presence_fn executes OUTSIDE MAIL.locked() by acquiring MAIL.locked() inside presence_fn!
        lock_free_checked = []

        def working_presence(owner):
            self.assertEqual(owner, CC)
            with store.locked(timeout=0.5):
                lock_free_checked.append("working")
            return "working"

        def unknown_presence(owner):
            self.assertEqual(owner, CC)
            with store.locked(timeout=0.5):
                lock_free_checked.append("unknown")
            return "unknown"

        # Working owner blocks both take and third-party claim.
        with self.assertRaisesRegex(ValueError, "currently working"):
            lanes.take_lane("search-ux", AGY, expected_version=1, reason="The user asked", presence_fn=working_presence)
        with self.assertRaisesRegex(ValueError, "currently working"):
            lanes.claim_message("search-ux", m1, AGY, reason="The user asked", presence_fn=working_presence)
        self.assertEqual(lock_free_checked, ["working", "working"])

        # Third-party claim requires reason; take requires reason.
        with self.assertRaisesRegex(ValueError, "non-empty reason"):
            lanes.claim_message("search-ux", m1, AGY, reason="", presence_fn=unknown_presence)
        with self.assertRaisesRegex(ValueError, "non-empty reason"):
            lanes.take_lane("search-ux", AGY, expected_version=1, reason="", presence_fn=unknown_presence)

        # Unknown presence permits take, records owner_presence="unknown", and notifies CC via FYI.
        taken = lanes.take_lane(
            "search-ux",
            AGY,
            expected_version=1,
            reason="The user switched to AGY",
            request_id="take-1",
            presence_fn=unknown_presence,
        )
        self.assertEqual(taken["owner"], AGY)
        self.assertEqual(taken["version"], 2)
        self.assertEqual(taken["owner_presence"], "unknown")
        self.assertEqual(taken["notified"], CC)
        cc_inbox, _ = store.collect(CC, subs=("inbox",))
        self.assertEqual(len(cc_inbox), 1)
        self.assertEqual(cc_inbox[0]["meta"]["urgency"], "fyi")
        self.assertIn("[lane:search-ux]", cc_inbox[0]["subject"])

        # Stale expected_version=1 from CC (competing release/handoff) fails with conflict; old owner also fails at v2.
        with self.assertRaisesRegex(ValueError, "conflict"):
            lanes.release_lane("search-ux", CC, expected_version=1)
        with self.assertRaisesRegex(ValueError, "only current owner"):
            lanes.release_lane("search-ux", CC, expected_version=2)
        with self.assertRaisesRegex(ValueError, "conflict"):
            lanes.claim_message("search-ux", m1, AGY, expected_version=1)

    def test_crash_recovery_after_canonical_commit_repairs_fyi_and_ack_mirrors_codex_case4(self):
        lanes.create_lane("recovery-lane", CC, own=True)
        m1 = self.codex.send("lane:recovery-lane", "Crash test", "Body", "crash-m1", kind="dispatch")["id"]

        # 1. Crash after canonical commit on third-party claim -> retry repairs ACK mirror + owner FYI with zero dupes.
        with self.assertRaises(RuntimeError):
            lanes.claim_message(
                "recovery-lane", m1, AGY, reason="recover claim", request_id="crash-claim-1", _fail_after_commit=True
            )
        # Canonical claim is durable, side effects missing before retry.
        self.assertEqual(lanes.locate_lane_message("recovery-lane", m1)["claim"]["by"], AGY)
        self.assertFalse((store.box(CODEX, "acks") / f"{m1}.json").exists())
        self.assertEqual(store.collect(CC, subs=("inbox",))[0], [])

        repaired = lanes.claim_message("recovery-lane", m1, AGY, reason="recover claim", request_id="crash-claim-1")
        self.assertEqual(repaired["claimed_by"], AGY)
        self.assertTrue((store.box(CODEX, "acks") / f"{m1}.json").exists())
        self.assertEqual(len(store.collect(CC, subs=("inbox",))[0]), 1)
        # Second retry leaves exactly 1 notice and 1 ack mirror.
        lanes.claim_message("recovery-lane", m1, AGY, reason="recover claim", request_id="crash-claim-1")
        self.assertEqual(len(store.collect(CC, subs=("inbox",))[0]), 1)

        # 2. Crash between envelope write and manifest ops[] write on claim recovers instead of self-conflicting.
        m2 = self.codex.send("lane:recovery-lane", "Crash mid-claim", "Body", "crash-m2", kind="dispatch")["id"]
        with self.assertRaises(RuntimeError):
            lanes.claim_message(
                "recovery-lane", m2, AGY, reason="mid crash", request_id="crash-claim-2", _fail_after_commit=True
            )
        # Simulate manifest write never having happened by stripping ops entry.
        manifest = lanes.load_manifest("recovery-lane")
        op2 = lanes._op_id(AGY, "claim", "crash-claim-2")
        manifest["ops"].pop(op2, None)
        store.atomic_json(lanes.manifest_path("recovery-lane"), manifest)
        recovered_mid = lanes.claim_message("recovery-lane", m2, AGY, reason="mid crash", request_id="crash-claim-2")
        self.assertEqual(recovered_mid["claimed_by"], AGY)
        self.assertIn(op2, lanes.load_manifest("recovery-lane")["ops"])

        # 3. Crash after canonical commit on take_lane -> retry repairs FYI notice, 1 history entry, clears pending_notify.
        with self.assertRaises(RuntimeError):
            lanes.take_lane(
                "recovery-lane",
                AGY,
                expected_version=1,
                reason="take crash",
                request_id="crash-take-1",
                _fail_after_commit=True,
            )
        self.assertEqual(lanes.load_manifest("recovery-lane")["owner"], AGY)
        take_repaired = lanes.take_lane(
            "recovery-lane", AGY, expected_version=1, reason="take crash", request_id="crash-take-1"
        )
        self.assertEqual(take_repaired["version"], 2)
        op_take = lanes._op_id(AGY, "take", "crash-take-1")
        self.assertIsNone(lanes.load_manifest("recovery-lane")["ops"][op_take]["pending_notify"])
        take_notices = [
            d for d in store.collect(CC, subs=("inbox",))[0] if d["id"] == f"lane-take-recovery-lane-{op_take}"
        ]
        self.assertEqual(len(take_notices), 1)
        # Repeat retry -> still 1 notice, version still 2.
        lanes.take_lane("recovery-lane", AGY, expected_version=1, reason="take crash", request_id="crash-take-1")
        self.assertEqual(lanes.load_manifest("recovery-lane")["version"], 2)
        self.assertEqual(
            len([d for d in store.collect(CC, subs=("inbox",))[0] if d["id"] == f"lane-take-recovery-lane-{op_take}"]),
            1,
        )

        # 4. Crash after canonical commit on handoff_lane -> retry repairs new owner FYI notice cleanly.
        with self.assertRaises(RuntimeError):
            lanes.handoff_lane(
                "recovery-lane",
                AGY,
                CODEX,
                expected_version=2,
                reason="ho crash",
                request_id="crash-ho-1",
                _fail_after_commit=True,
            )
        self.assertEqual(store.collect(CODEX, subs=("inbox",))[0], [])
        ho_repaired = lanes.handoff_lane(
            "recovery-lane", AGY, CODEX, expected_version=2, reason="ho crash", request_id="crash-ho-1"
        )
        self.assertEqual(ho_repaired["owner"], CODEX)
        self.assertEqual(len(store.collect(CODEX, subs=("inbox",))[0]), 1)
        lanes.handoff_lane("recovery-lane", AGY, CODEX, expected_version=2, reason="ho crash", request_id="crash-ho-1")
        self.assertEqual(len(store.collect(CODEX, subs=("inbox",))[0]), 1)

    def interrupt_write(self, target, call):
        write = store.atomic_json

        def interrupted(path, data):
            if path == target:
                raise InterruptedError("test interruption")
            write(path, data)

        with patch.object(store, "atomic_json", interrupted), self.assertRaises(InterruptedError):
            call()

    def test_terminal_write_wins_before_and_after_replaying_close(self):
        lanes.create_lane("recovery", CC, own=True)
        for state in ("completed", "rejected"):
            mid = self.codex.send("lane:recovery", "Task", "Detail", state, kind="dispatch")["id"]
            self.cc.lanes("claim", lane="recovery", message_id=mid, request_id=state)
            ack = store.box(CODEX, "acks") / (mid + ".json")
            inbox = store.box("lane:recovery", "inbox") / (mid + ".json")
            self.interrupt_write(ack, lambda: self.cc.update(mid, state, "evidence"))
            self.assertTrue(inbox.exists())
            self.assertEqual(self.codex.outgoing(mid, "lane:recovery")["state"], state)
            self.assertEqual(self.cc.receive()["messages"], [])
            self.assertEqual(self.cc.lanes("list")["lanes"][0]["claimed_count"], 0)
            self.assertFalse(lanes.mark_seen("recovery", mid, CC))
            self.cc.update(mid, state, "evidence")
            self.assertFalse(inbox.exists())
            self.assertEqual(json.loads(ack.read_text())["state"], state)
            sent = store.envelope(store.box(CODEX, "sent") / (mid + ".json"))
            self.assertEqual(store.state(sent), state)
            self.assertEqual(len(sent["receipt_history"]), 2)

    def test_retry_after_missing_claim_index_and_handoff_uses_original_owner(self):
        lanes.create_lane("recovery", CC, own=True)
        mid = self.codex.send("lane:recovery", "Task", "Original details", "task", kind="dispatch")["id"]

        def claim():
            return self.cc.lanes("claim", lane="recovery", message_id=mid, expected_version=1, request_id="mine")

        self.interrupt_write(lanes.manifest_path("recovery"), claim)
        self.cc.lanes("handoff", lane="recovery", to=AGY, expected_version=1, request_id="pass")
        replay = claim()
        self.assertEqual((replay["claimed_by"], replay["lane_owner"], replay["owner_presence"]), (CC, CC, "self"))
        self.assertEqual(replay["message"]["body"], "Original details")
        self.assertTrue((store.box(CODEX, "acks") / (mid + ".json")).exists())
        self.assertEqual(lanes.load_manifest("recovery")["owner"], AGY)
        self.assertNotIn("Original details", lanes.manifest_path("recovery").read_text())
        self.cc.update(mid, "completed", "evidence")
        self.assertEqual(claim(), replay)
        self.assertEqual(self.codex.outgoing(mid, "lane:recovery")["state"], "completed")

    def test_missing_index_never_lets_a_retry_key_claim_a_second_message(self):
        lanes.create_lane("topic", CC, own=True)
        first, second = [
            self.codex.send("lane:topic", "Task", "Details", key, kind="dispatch")["id"] for key in ("one", "two")
        ]

        def claim(mid):
            return self.cc.lanes("claim", lane="topic", message_id=mid, request_id="same")

        self.interrupt_write(lanes.manifest_path("topic"), lambda: claim(first))
        with self.assertRaisesRegex(ValueError, "different arguments"):
            claim(second)
        self.cc.update(first, "completed", "evidence")
        with self.assertRaisesRegex(ValueError, "different arguments"):
            claim(second)
        self.assertEqual(claim(first)["claimed_by"], CC)
        self.assertIsNone(lanes.locate_lane_message("topic", second)["claim"])

    def test_claim_detects_two_owner_changes_even_without_client_version(self):
        lanes.create_lane("topic", CC, own=True)
        mid = self.codex.send("lane:topic", "Task", "Details", "race", kind="dispatch")["id"]

        def presence(_):
            lanes.handoff_lane("topic", CC, CODEX, 1, request_id="transfer")
            lanes.handoff_lane("topic", CODEX, CC, 2, request_id="return")
            return "idle"

        with self.assertRaisesRegex(ValueError, "conflict"):
            lanes.claim_message("topic", mid, AGY, reason="take task", request_id="claim", presence_fn=presence)
        self.assertIsNone(lanes.locate_lane_message("topic", mid)["claim"])

    def test_working_owner_blocks_transfer_even_with_another_idle_pane(self):
        lanes.create_lane("topic", CC, own=True)
        row = {"agent": "claude", "agent_session": {"value": CC_SID}, "agent_status": "working"}
        fake = {"agents": [dict(row, agent_status="idle"), row]}
        with patch.dict(os.environ, {"HERDR_ENV": "1"}), patch.object(herdr, "herdr_call", return_value=fake):
            with self.assertRaisesRegex(ValueError, "working"):
                lanes.take_lane("topic", AGY, 1, reason="continue", request_id="take")
        self.assertEqual(lanes.load_manifest("topic")["owner"], CC)

    def test_corrupt_owner_and_misfiled_direct_mail_do_not_leak(self):
        lanes.create_lane("topic", CC, own=True)
        mid = self.codex.send(AGY, "Private", "Private details", "dm", urgency="fyi")["id"]
        path = store.box(AGY, "inbox") / (mid + ".json")
        copy = store.box("lane:topic", "inbox") / path.name
        copy.parent.mkdir()
        copy.write_bytes(path.read_bytes())
        with self.assertRaisesRegex(ValueError, "recipient differs"):
            self.cc.receive(mid)
        with self.assertRaisesRegex(ValueError, "recipient differs"):
            lanes.mark_seen("topic", mid, CC)
        self.assertEqual(copy.read_bytes(), path.read_bytes())
        manifest = lanes.load_manifest("topic")
        del manifest["owner"]
        store.atomic_json(lanes.manifest_path("topic"), manifest)
        self.assertEqual(lanes.inspect_state("topic")[0], "corrupt_or_orphaned")
        self.assertTrue(self.agy.receive()["incomplete"])
        self.assertEqual(self.agy.receive(mid)["body"], "Private details")

    def test_notices_are_scoped_to_lane_and_retry_repairs_sent(self):
        for slug in ("work-one", "work-two"):
            lanes.create_lane(slug, CC, own=True)
        op = lanes._op_id(CC, "handoff", "pass")
        sent = store.box(CC, "sent") / f"lane-handoff-work-one-{op}.json"

        def handoff(slug="work-one"):
            return self.cc.lanes("handoff", lane=slug, to=AGY, expected_version=1, request_id="pass")

        self.interrupt_write(sent, handoff)
        self.assertEqual(handoff()["owner"], AGY)
        self.assertTrue(sent.exists())
        self.assertEqual(handoff("work-two")["owner"], AGY)
        self.assertEqual(sorted(d["thread"] for d in store.collect(AGY)[0]), ["work-one", "work-two"])

    def test_privacy_pure_fyi_fork_and_subagent_isolation(self):
        lanes.create_lane("search-ux", CC, own=True)
        # Direct private mail to CC must NEVER leak to a fork or lane successor.
        self.codex.send(CC, "Private DM", "Top secret direct note", "dm-1", urgency="fyi")
        # Pure FYI note to lane.
        fyi_id = self.codex.send("lane:search-ux", "FYI idea", "Just a note", "fyi-1", kind="message", urgency="fyi")[
            "id"
        ]

        # Fork (new CC session ID) does NOT auto-inherit ownership or private mail.
        self.assertEqual(lanes.owned_slugs_fast(CC_FORK), [])
        self.assertEqual(self.cc_fork.peek()["count"], 0)
        self.assertEqual(self.cc_fork.receive()["messages"], [])

        # Subagents in ALL 3 harnesses never receive or mark_seen on parent's owned lane.
        self.assertEqual(
            claude_hook.passive({"hook_event_name": "PostToolUse", "session_id": CC_SID, "agent_id": "sub1"}), {}
        )
        self.assertEqual(
            codex_hook.hook({"hook_event_name": "PostToolUse", "session_id": CODEX_SID, "agent_id": "sub1"}), {}
        )
        lanes.create_lane("agy-owned", AGY, own=True)
        self.codex.send("lane:agy-owned", "AGY task", "Body", "agy-sub-1", kind="dispatch")
        self.assertEqual(
            agy_hook.hook(
                {
                    "hookEventName": "PreInvocation",
                    "conversationId": "99999999-9999-4999-8999-999999999999",
                    "rootConversationId": AGY_SID,
                }
            ),
            {},
        )
        self.assertEqual(lanes.locate_lane_message("search-ux", fyi_id)["seen_by"], {})

        # Pure FYI seen by CC becomes state=received and does NOT reactivate after handoff to CC_FORK!
        lanes.mark_seen("search-ux", fyi_id, CC)
        self.assertEqual(lanes.lane_message_state(lanes.locate_lane_message("search-ux", fyi_id)), "received")
        self.assertEqual(self.cc.lanes("list")["lanes"][1]["unclaimed_count"], 0)  # search-ux sorted after agy-owned
        self.cc.lanes("handoff", lane="search-ux", to=CC_FORK, expected_version=1, reason="fork continues")
        # CC_FORK sees zero unclaimed lane items and zero private DMs from CC!
        self.assertEqual(lanes.collect_owned_deliverable(CC_FORK)[0], [])
        self.assertEqual(
            self.cc_fork.receive()["messages"],
            [m for m in self.cc_fork.receive()["messages"] if "Private DM" not in m["subject"]],
        )
        self.assertNotIn("Top secret", json.dumps(self.cc_fork.receive()))

    def test_hook_fast_path_with_owned_lane_never_waits_for_busy_lock(self):
        # Owned lane with only already-seen messages must NOT block hooks when .lock is held!
        for slug, owner in (("cc-fast", CC), ("codex-fast", CODEX), ("agy-fast", AGY)):
            lanes.create_lane(slug, owner, own=True)
            mid = self.codex.send(f"lane:{slug}", "Seen task", "Body", f"req-{slug}", kind="dispatch")["id"]
            lanes.mark_seen(slug, mid, owner)

        with (self.root / ".lock").open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            for cmd, payload in (
                (["-m", "crossmail.view", "--hook"], {"session_id": CC_SID, "hook_event_name": "PostToolUse"}),
                (["-m", "crossmail.codex_hook"], {"session_id": CODEX_SID, "hook_event_name": "PostToolUse"}),
                (
                    ["-m", "crossmail.agy_hook"],
                    {
                        "conversationId": AGY_SID,
                        "rootConversationId": AGY_SID,
                        "hookEventName": "PreInvocation",
                    },
                ),
            ):
                with self.subTest(cmd=cmd[0]):
                    t0 = time.monotonic()
                    res = subprocess.run(
                        [sys.executable, *cmd],
                        input=json.dumps(payload),
                        env=self.env,
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    elapsed = time.monotonic() - t0
                    self.assertEqual(json.loads(res.stdout), {})
                    self.assertLess(elapsed, 4.0)

    def test_end_to_end_three_harness_without_herdr_via_mcp_stdio(self):
        # CC creates lane:atlas-export; Codex leaves 2 messages while CC goes idle/offline (HERDR_ENV=0).
        self.cc.lanes("create", lane="atlas-export", own=True, refs=["app/features/export"])
        r1 = self.codex.send("lane:atlas-export", "Fix the comma split", "Secret detail 1", "e2e-1", kind="dispatch")
        r2 = self.codex.send("lane:atlas-export", "Default order?", "Secret detail 2", "e2e-2", kind="question")
        self.assertEqual(r1["wake"], "on_resume")
        self.assertEqual(r2["notification"], "on_resume")
        m1, m2 = r1["id"], r2["id"]
        self.assertEqual(self.codex.outgoing(m1, "lane:atlas-export")["state"], "pending")

        # AGY joins via real MCP stdio without Herdr.
        async def run_agy_mcp():
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "crossmail.server", "--me", AGY],
                env={"CROSSMAIL_ROOT": str(self.root), "HERDR_ENV": "0", "PATH": os.environ["PATH"]},
            )
            async with stdio_client(params) as (rx, tx):
                async with ClientSession(rx, tx) as client:
                    init = await client.initialize()
                    self.assertIn("lanes(action='list')", init.instructions)

                    # 1. list shows subjects without leaking message bodies.
                    listed = json.loads((await client.call_tool("lanes", {"action": "list"})).content[0].text)
                    self.assertFalse(listed["incomplete"])
                    self.assertEqual(len(listed["lanes"]), 1)
                    lane_info = listed["lanes"][0]
                    self.assertEqual(lane_info["unclaimed_count"], 2)
                    self.assertIn("Fix the comma split", lane_info["subjects"])
                    self.assertNotIn("Secret detail", json.dumps(listed))

                    # 2. show lists open messages without bodies; claim returns full body and notifies CC.
                    shown = json.loads(
                        (await client.call_tool("lanes", {"action": "show", "lane": "atlas-export"})).content[0].text
                    )
                    self.assertEqual(len(shown["messages"]), 2)
                    claimed = json.loads(
                        (
                            await client.call_tool(
                                "lanes",
                                {
                                    "action": "claim",
                                    "lane": "atlas-export",
                                    "message_id": m1,
                                    "reason": "The user asked to continue in AGY",
                                    "request_id": "mcp-claim-1",
                                },
                            )
                        )
                        .content[0]
                        .text
                    )
                    self.assertEqual(claimed["claimed_by"], AGY)
                    self.assertEqual(claimed["owner_presence"], "unknown")
                    self.assertTrue(claimed["owner_notified"])
                    self.assertEqual(claimed["message"]["body"], "Secret detail 1")

                    # 3. respond replies directly to Codex with meta.lane; update completes m1.
                    replied = json.loads(
                        (
                            await client.call_tool(
                                "respond",
                                {
                                    "message_id": m1,
                                    "body": "Split fixed",
                                    "request_id": "mcp-rep-1",
                                    "urgency": "fyi",
                                },
                            )
                        )
                        .content[0]
                        .text
                    )
                    self.assertEqual(replied["to"], CODEX)
                    done = json.loads(
                        (
                            await client.call_tool(
                                "update",
                                {
                                    "message_id": m1,
                                    "state": "completed",
                                    "note": "SHA deadbeef PASS",
                                },
                            )
                        )
                        .content[0]
                        .text
                    )
                    self.assertEqual(done["state"], "completed")

                    # 4. take takes ownership of lane (v1 -> v2); peek & receive now surface m2 for AGY.
                    taken = json.loads(
                        (
                            await client.call_tool(
                                "lanes",
                                {
                                    "action": "take",
                                    "lane": "atlas-export",
                                    "expected_version": 1,
                                    "reason": "The user assigned this lane to AGY",
                                    "request_id": "mcp-take-1",
                                },
                            )
                        )
                        .content[0]
                        .text
                    )
                    self.assertEqual(taken["owner"], AGY)
                    self.assertEqual(taken["version"], 2)

                    peeked = json.loads((await client.call_tool("peek", {})).content[0].text)
                    self.assertEqual(peeked["count"], 1)
                    self.assertEqual(peeked["kinds"], {"question": 1})

                    received = json.loads((await client.call_tool("receive", {})).content[0].text)
                    self.assertEqual(len(received["messages"]), 1)
                    self.assertEqual(received["messages"][0]["id"], m2)
                    self.assertEqual(received["messages"][0]["lane"], "atlas-export")

        asyncio.run(run_agy_mcp())

        # Verify Codex got the report + completion mirror, and CC received both FYI notices on return.
        self.assertEqual(self.codex.outgoing(m1, "lane:atlas-export")["state"], "completed")
        codex_msgs = self.codex.receive()["messages"]
        self.assertTrue(any(m["subject"].startswith("Re: Fix the comma split") for m in codex_msgs))
        cc_notices = store.collect(CC, subs=("inbox",))[0]
        self.assertEqual(len(cc_notices), 2)
        self.assertTrue(all(d["meta"]["urgency"] == "fyi" for d in cc_notices))

    def test_codex_hook_owned_lane_delivery_and_seen_by(self):
        lanes.create_lane("codex-owned", CODEX, own=True)
        mid = self.cc.send("lane:codex-owned", "Review patch", "Check race conditions", "cx-lane-1", kind="dispatch")[
            "id"
        ]
        transcript = Path(self.tmp.name) / f"{CODEX_SID}.jsonl"
        transcript.write_text(
            json.dumps({"type": "session_meta", "payload": {"id": CODEX_SID, "source": "cli"}}) + "\n"
        )

        out = codex_hook.hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": CODEX_SID,
                "transcript_path": str(transcript),
            }
        )
        self.assertIn("[lane:codex-owned]", out["systemMessage"])
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn(f'id="{mid}"', ctx)
        self.assertIn('lane="codex-owned"', ctx)

        # Codex transcript records native developer hooks.additional_context -> confirms seen_by[CODEX], stays in inbox/.
        with transcript.open("a") as stream:
            stream.write(
                json.dumps(
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "role": "developer",
                            "internal_chat_message_metadata_passthrough": {
                                "content_item_kinds": ["hooks.additional_context"]
                            },
                            "content": [{"type": "input_text", "text": ctx}],
                        },
                    }
                )
                + "\n"
            )
        out2 = codex_hook.hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": CODEX_SID,
                "transcript_path": str(transcript),
            }
        )
        self.assertEqual(out2, {})
        self.assertTrue((self.root / "lane_codex-owned" / "inbox" / f"{mid}.json").is_file())
        self.assertIn(CODEX, lanes.locate_lane_message("codex-owned", mid)["seen_by"])
        self.assertFalse(lanes.has_owned_pending_fast(CODEX))

    def test_cli_lane_roundtrip(self):
        c = self.cli(
            "lane", "create", "cli-lane", "--me", CC, "--own", "--ref", "crossmail/lanes", "--request-id", "cli-c1"
        )
        self.assertEqual(c.returncode, 0, c.stderr)
        self.assertEqual(json.loads(c.stdout)["owner"], CC)

        s = self.cli(
            "send",
            "--to",
            "lane:cli-lane",
            "--from",
            CODEX,
            "--id",
            "cli-m1",
            "--kind",
            "dispatch",
            "--subject",
            "CLI Task",
            "--body",
            "Run checks",
        )
        self.assertEqual(s.returncode, 0, s.stderr)
        self.assertIn("lane:cli-lane", s.stdout)

        lst = self.cli("lane", "list")
        self.assertEqual(lst.returncode, 0, lst.stderr)
        self.assertEqual(json.loads(lst.stdout)["lanes"][0]["unclaimed_count"], 1)

        sh = self.cli("lane", "show", "cli-lane", "--message-id", "cli-m1")
        self.assertEqual(sh.returncode, 0, sh.stderr)
        self.assertEqual(json.loads(sh.stdout)["message"]["body"], "Run checks")

        rel = self.cli(
            "lane", "release", "cli-lane", "--me", CC, "--expected-version", "1", "--reason", "done for today"
        )
        self.assertEqual(rel.returncode, 0, rel.stderr)
        self.assertIsNone(json.loads(rel.stdout)["owner"])

        tk = self.cli("lane", "take", "cli-lane", "--me", AGY, "--expected-version", "2", "--reason", "continuing")
        self.assertEqual(tk.returncode, 0, tk.stderr)
        self.assertEqual(json.loads(tk.stdout)["owner"], AGY)

        ho = self.cli(
            "lane", "handoff", "cli-lane", "--me", AGY, "--to", CODEX, "--expected-version", "3", "--reason", "review"
        )
        self.assertEqual(ho.returncode, 0, ho.stderr)
        self.assertEqual(json.loads(ho.stdout)["owner"], CODEX)

    def test_create_defaults_to_unassigned_and_own_opts_in(self):
        unowned = self.cc.lanes("create", lane="atlas-ideas")
        self.assertIsNone(unowned["owner"])
        self.assertEqual(lanes.inspect_state("atlas-ideas")[0], "unassigned")
        self.assertEqual(lanes.owned_slugs_fast(CC), [])

        owned = self.cc.lanes("create", lane="atlas-owned", own=True)
        self.assertEqual(owned["owner"], CC)
        self.assertEqual(lanes.inspect_state("atlas-owned")[0], "owned")
        self.assertEqual(lanes.owned_slugs_fast(CC), ["atlas-owned"])

        cli_unowned = self.cli("lane", "create", "cli-ideas", "--me", AGY)
        self.assertEqual(cli_unowned.returncode, 0, cli_unowned.stderr)
        self.assertIsNone(json.loads(cli_unowned.stdout)["owner"])

    def test_missing_lane_error_suggests_similar_and_never_autocreates(self):
        self.cc.lanes("create", lane="search-ux")
        self.cc.lanes("create", lane="atlas-export")

        with self.assertRaises(ValueError) as typo_err:
            self.codex.send("lane:search-uxx", "Idea", "Keep this", "typo-1")
        msg = str(typo_err.exception)
        self.assertIn("lane:search-ux", msg)
        self.assertIn("Similar lanes:", msg)
        self.assertIn("lanes(action='create', lane='search-uxx')", msg)
        self.assertIn("crossmail lane create search-uxx", msg)
        self.assertFalse((self.root / "lane_search-uxx").exists())

        with self.assertRaises(ValueError) as other_err:
            self.codex.send("lane:totally-new", "Idea", "Keep this", "new-1")
        msg2 = str(other_err.exception)
        self.assertIn("Existing lanes:", msg2)
        self.assertIn("lanes(action='create', lane='totally-new')", msg2)
        self.assertFalse((self.root / "lane_totally-new").exists())

    def test_abandoned_claim_takeover_fencing_list_visibility_and_crash_recovery(self):
        lanes.create_lane("export", CC, own=True)
        m1 = self.codex.send("lane:export", "Fix quoted commas", "Secret body 1", "sw-1", kind="dispatch")["id"]
        self.cc.lanes("claim", lane="export", message_id=m1, request_id="cc-orig")

        # list exposes open claimed work (subject, who, since, revision) with zero body text.
        listed = self.agy.lanes("list")["lanes"][0]
        self.assertEqual(listed["claimed_count"], 1)
        self.assertEqual(len(listed["claimed"]), 1)
        self.assertEqual(listed["claimed"][0]["id"], m1)
        self.assertEqual(listed["claimed"][0]["subject"], "Fix quoted commas")
        self.assertEqual(listed["claimed"][0]["by"], CC)
        self.assertTrue(listed["claimed"][0]["since"])
        self.assertEqual(listed["claimed"][0]["revision"], 1)
        self.assertNotIn("Secret body", json.dumps(listed))

        # Plain claim and wrong take_over_from both fail; race loser cannot accidentally steal.
        with self.assertRaisesRegex(ValueError, "take_over_from"):
            self.agy.lanes("claim", lane="export", message_id=m1, reason="try plain")
        with self.assertRaisesRegex(ValueError, "not " + CODEX):
            self.agy.lanes("claim", lane="export", message_id=m1, reason="wrong holder", take_over_from=CODEX)
        with self.assertRaisesRegex(ValueError, "non-empty reason"):
            self.agy.lanes("claim", lane="export", message_id=m1, reason="", take_over_from=CC)

        # Working claim holder blocks takeover, verified outside MAIL.locked().
        def working_holder(addr):
            self.assertEqual(addr, CC)
            with store.locked(timeout=0.5):
                pass
            return "working"

        with self.assertRaisesRegex(ValueError, "claim holder .* currently working"):
            lanes.claim_message(
                "export",
                m1,
                AGY,
                reason="user reassigned",
                take_over_from=CC,
                request_id="to-1",
                presence_fn=working_holder,
            )

        # A holder nobody can check keeps a fresh claim; after ABANDONED_AFTER it can be taken over.
        with self.assertRaisesRegex(ValueError, "0 min ago and cannot be checked"):
            lanes.claim_message("export", m1, AGY, reason="CC session gone", take_over_from=CC, request_id="to-1")
        # Past that limit, a word from the holder renews the claim and its note reaches the sender.
        path = store.box("lane:export", "inbox") / (m1 + ".json")
        old = json.loads(path.read_text())
        old["claim"]["at"] = "2026-01-01T00:00:00-06:00"
        path.write_text(json.dumps(old))
        self.cc.update(m1, "accepted", "still on it")
        with self.assertRaisesRegex(ValueError, "cannot be checked"):
            lanes.claim_message("export", m1, AGY, reason="CC session gone", take_over_from=CC, request_id="to-1")
        self.assertEqual(json.loads((store.box(CODEX, "acks") / (m1 + ".json")).read_text())["note"], "still on it")
        self.enterContext(patch.object(lanes, "ABANDONED_AFTER", 0))

        # Crash right after canonical takeover commit -> replay repairs ACK mirror + sends ONE English FYI notice to CC.
        with self.assertRaises(RuntimeError):
            lanes.claim_message(
                "export",
                m1,
                AGY,
                reason="CC session gone",
                take_over_from=CC,
                request_id="to-1",
                _fail_after_commit=True,
            )
        res = lanes.claim_message("export", m1, AGY, reason="CC session gone", take_over_from=CC, request_id="to-1")
        self.assertEqual(res["claimed_by"], AGY)
        self.assertEqual(res["revision"], 3)
        self.assertEqual(res["taken_over_from"], CC)
        self.assertTrue(res["prev_claimer_notified"])
        self.assertTrue(res["owner_notified"])

        # CC was both lane owner and previous claimer -> receives exactly ONE English takeover FYI (no duplicate).
        cc_notices = store.collect(CC, subs=("inbox",))[0]
        self.assertEqual(len(cc_notices), 1)
        self.assertIn("taken over by " + AGY, cc_notices[0]["subject"])
        self.assertIn("Reason: CC session gone", cc_notices[0]["body"])
        self.assertEqual(cc_notices[0]["meta"]["urgency"], "fyi")

        # Claim history preserves CC's prior rev 1; CC can no longer update or replay its superseded claim.
        env = lanes.locate_lane_message("export", m1)
        self.assertEqual(len(env["claim"]["history"]), 1)
        self.assertEqual(env["claim"]["history"][0]["by"], CC)
        with self.assertRaisesRegex(ValueError, "only the current claimer"):
            self.cc.update(m1, "completed", "stale close")
        with self.assertRaisesRegex(ValueError, "already claimed by"):
            self.cc.lanes("claim", lane="export", message_id=m1, request_id="cc-orig")

        # AGY completes m1 (rev 3); list clears claimed entry.
        done = self.agy.update(m1, "completed", "Done by AGY")
        self.assertEqual((done["state"], done["revision"]), ("completed", 4))
        listed_after = self.agy.lanes("list")["lanes"][0]
        self.assertEqual(listed_after["claimed_count"], 0)
        self.assertEqual(listed_after["claimed"], [])
        self.assertEqual(self.codex.outgoing(m1, "lane:export")["state"], "completed")

        # 3-party takeover (lane owner=CODEX, claimer=CC, takeover by AGY) notifies both CC and CODEX in English.
        lanes.create_lane("three-way", CODEX, own=True)
        m2 = self.codex.send("lane:three-way", "Task 2", "Body 2", "tw-2", kind="dispatch")["id"]
        self.cc.lanes("claim", lane="three-way", message_id=m2, reason="helping", request_id="cc-tw")
        self.agy.lanes(
            "claim", lane="three-way", message_id=m2, reason="taking over", take_over_from=CC, request_id="agy-tw"
        )
        self.assertTrue(any("taken over by " + AGY in d["subject"] for d in store.collect(CC, subs=("inbox",))[0]))
        self.assertTrue(any("claimed by " + AGY in d["subject"] for d in store.collect(CODEX, subs=("inbox",))[0]))

    def test_a_damaged_lane_warns_once_per_prompt_even_with_nothing_to_deliver(self):
        lanes.create_lane("export", CC, own=True)
        box = store.box("lane:export", "inbox")
        box.mkdir(parents=True, exist_ok=True)
        (box / "bad.json").write_text("{damaged")
        with patch.dict(os.environ, {"CROSSMAIL_PASSIVE": "1"}):
            for event, warned in (("UserPromptSubmit", True), ("PostToolUse", False)):
                out = claude_hook.passive({"hook_event_name": event, "session_id": CC.split(":")[1], "prompt": "hi"})
                self.assertEqual("damaged" in out.get("systemMessage", ""), warned, (event, out))
                self.assertNotIn("hookSpecificOutput", out)

    def test_manifest_stays_slim_bounds_ops_and_pins_unrepaired_notify(self):
        lanes.create_lane("busy", CC, own=True)
        # Leave an unrepaired pending_notify on take (v1 -> v2) before 55 newer claims.
        with self.assertRaises(RuntimeError):
            lanes.take_lane(
                "busy",
                AGY,
                expected_version=1,
                reason="crash before notify",
                request_id="pinned-take",
                _fail_after_commit=True,
            )
        pinned_op = lanes._op_id(AGY, "take", "pinned-take")
        big_body = "X" * 4000
        for i in range(55):
            mid = self.codex.send("lane:busy", f"Job {i}", big_body, f"job-{i}", kind="dispatch")["id"]
            self.agy.lanes("claim", lane="busy", message_id=mid, request_id=f"c-{i}")

        raw = lanes.manifest_path("busy").read_text(encoding="utf-8")
        manifest = json.loads(raw)
        self.assertNotIn(big_body[:100], raw)
        self.assertLess(len(raw.encode()), 20000)
        self.assertLessEqual(len(manifest["ops"]), lanes.OPS_LIMIT)
        self.assertIn(pinned_op, manifest["ops"])
        self.assertIsNotNone(manifest["ops"][pinned_op]["pending_notify"])

        # Retrying the pinned take STILL repairs its FYI notice cleanly in English!
        repaired = lanes.take_lane(
            "busy", AGY, expected_version=1, reason="crash before notify", request_id="pinned-take"
        )
        self.assertEqual(repaired["owner"], AGY)
        cc_inbox = store.collect(CC, subs=("inbox",))[0]
        self.assertEqual(len(cc_inbox), 1)
        self.assertIn("ownership taken by " + AGY, cc_inbox[0]["subject"])
        self.assertIn("Reason: crash before notify", cc_inbox[0]["body"])


if __name__ == "__main__":
    unittest.main()
