"""Synthetic mail plus native AGY 1.6.1 JSONL provenance; no provider calls."""

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from crossmail import agy_hook, receipts, store


SID = "11111111-1111-4111-8111-111111111111"
ME = "agy:" + SID
SENDER = "cc:22222222-2222-4222-8222-222222222222"


class AgyPassiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"CROSSMAIL_ROOT": str(self.base / "mail"), "PYTHONDONTWRITEBYTECODE": "1"})
        self.env.start()
        self.addCleanup(self.env.stop)
        store.root.cache_clear()
        self.addCleanup(store.root.cache_clear)
        self.brain = self.base / "brain" / SID
        logs = self.brain / ".system_generated" / "logs"
        logs.mkdir(parents=True)
        self.transcript = logs / "transcript_full.jsonl"
        self.step = 0
        self.write_step("USER_EXPLICIT", "USER_INPUT", "Synthetic prompt")
        self.payload = {
            "conversationId": SID,
            "rootConversationId": SID,
            "artifactDirectoryPath": str(self.brain),
            "transcriptPath": str(self.transcript),
            "hookEventName": "PreInvocation",
            "invocationNum": 0,
            "cwd": str(self.base),
        }
        self.cli(
            "send",
            "--to",
            ME,
            "--from",
            SENDER,
            "--id",
            "synthetic-mail",
            "--subject",
            "Synthetic task",
            "--body",
            "Only inspect this synthetic example.",
            "--kind",
            "dispatch",
            "--requires-ack",
        )

    def cli(self, *args):
        result = subprocess.run([sys.executable, "-m", "crossmail.cli", *args], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def state(self):
        return store.state(store.locate(ME, "synthetic-mail"))

    def write_step(self, source, step_type, content, status="DONE"):
        record = {
            "step_index": self.step,
            "source": source,
            "type": step_type,
            "status": status,
            "created_at": "2026-12-22T01:39:34Z",
            "content": content,
        }
        self.step += 1
        with self.transcript.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record) + "\n")
        return record

    def record_hook(
        self,
        context,
        hook_name="PreInvocation",
        source="SYSTEM_SDK",
        step_type="SYSTEM_MESSAGE",
        status="DONE",
        with_model=True,
    ):
        wrapped = (
            "The following is a <SYSTEM_MESSAGE> not actually sent by the user. "
            "It is provided by the system as important information to pay attention to.\n\n"
            f"<SYSTEM_MESSAGE>\nThe following system message was injected by a {hook_name} hook:\n"
            f"{context}\n</SYSTEM_MESSAGE>"
        )
        self.write_step(source, step_type, wrapped, status=status)
        if with_model:
            self.write_step("MODEL", "PLANNER_RESPONSE", "Model saw message.")

    def context_and_visible(self, result):
        step = result["injectSteps"][0]["systemMessage"]
        return step["systemMessage"], step["metadata"]["user_markdown"]

    def test_emit_is_not_receipt_model_step_confirms_at_next_boundary(self):
        result = agy_hook.hook(self.payload)
        context, visible = self.context_and_visible(result)
        self.assertIn('id="synthetic-mail"', context)
        self.assertIn("← cc · Synthetic task", visible)
        self.assertEqual(self.state(), "pending")
        # Injected step WITHOUT a subsequent MODEL step does NOT prove receipt (e.g. aborted call).
        self.record_hook(context, with_model=False)
        self.assertIn("injectSteps", agy_hook.hook(self.payload))
        self.assertEqual(self.state(), "pending")
        # Once a MODEL step runs after the injected hook step, the next PreInvocation marks received.
        self.write_step("MODEL", "PLANNER_RESPONSE", "Handled.")
        self.assertEqual(agy_hook.hook(self.payload | {"invocationNum": 1}), {})
        self.assertEqual(self.state(), "received")
        self.assertEqual(agy_hook.hook(self.payload | {"invocationNum": 2}), {})
        data = store.locate(ME, "synthetic-mail")
        self.assertEqual([r["state"] for r in data["receipt_history"]], ["received"])

    def test_stop_event_confirms_receipt_and_never_reenters_loop(self):
        context, _ = self.context_and_visible(agy_hook.hook(self.payload))
        self.record_hook(context, with_model=True)
        stop_result = agy_hook.hook(self.payload | {"hookEventName": "Stop"})
        self.assertEqual(stop_result, {})
        self.assertEqual(self.state(), "received")

    def test_stop_event_with_unseen_mail_does_not_inject_or_continue(self):
        stop_result = agy_hook.hook(self.payload | {"hookEventName": "Stop"})
        self.assertEqual(stop_result, {})
        self.assertEqual(self.state(), "pending")

    def test_session_start_is_noop_to_avoid_turn0_double_injection(self):
        self.assertEqual(agy_hook.hook(self.payload | {"hookEventName": "SessionStart"}), {})
        self.assertEqual(self.state(), "pending")

    def test_captured_native_agy_161_record_is_recognized(self):
        fixture = json.loads((Path(__file__).with_name("fixtures") / "agy-1.6.1-native-hook-context.json").read_text())
        with self.transcript.open("a", encoding="utf-8") as stream:
            for record in fixture["records"]:
                stream.write(json.dumps(record) + "\n")
        items = [{"id": "agy-hook-oct19", "from": SENDER}]
        self.assertEqual(agy_hook.consumed_ids(self.transcript, items), {"agy-hook-oct19"})

    def test_overflow_beyond_three_is_announced_not_hidden(self):
        context, visible = self.context_and_visible(agy_hook.hook(self.payload))
        self.assertNotIn("more pending", visible)
        for n in range(4):
            self.cli(
                "send",
                "--to",
                ME,
                "--from",
                SENDER,
                "--id",
                f"extra-{n}",
                "--subject",
                f"Extra {n}",
                "--body",
                "Synthetic.",
            )
        context, visible = self.context_and_visible(agy_hook.hook(self.payload))
        self.assertEqual(context.count("<crossmail "), 3)
        self.assertIn("2 more pending agent message(s)", context)
        self.assertIn("+2 more pending", visible)

    def test_quotes_wrong_source_incomplete_fence_and_wrong_sender_are_not_receipts(self):
        context, _ = self.context_and_visible(agy_hook.hook(self.payload))
        # Wrong source / type / status
        self.record_hook(context, source="USER_EXPLICIT", step_type="USER_INPUT")
        self.record_hook(context, source="MODEL", step_type="PLANNER_RESPONSE")
        self.record_hook(context, status="PENDING")
        # Plain system message without hook-injection header
        self.write_step("SYSTEM_SDK", "SYSTEM_MESSAGE", context)
        # Quoted inside hook message (doesn't start with FRAMING)
        self.record_hook("Quoted:\n" + context)
        # Incomplete fence and wrong sender
        self.record_hook(context.rsplit("</crossmail", 1)[0])
        self.record_hook(context.replace(SENDER, "cc:33333333-3333-4333-8333-333333333333"))
        self.assertIn("injectSteps", agy_hook.hook(self.payload))
        self.assertEqual(self.state(), "pending")

    def test_native_subagents_never_deliver_or_ack_parent_mail(self):
        context, _ = self.context_and_visible(agy_hook.hook(self.payload))
        self.record_hook(context, with_model=True)
        child_id = "99999999-9999-4999-8999-999999999999"
        for mutated in (
            self.payload | {"rootConversationId": child_id},
            self.payload | {"conversationId": child_id, "rootConversationId": SID},
            self.payload | {"rootConversationId": None},
        ):
            self.assertEqual(agy_hook.hook(mutated), {})
        self.assertEqual(self.state(), "pending")

    def test_wrong_or_missing_transcript_defers_with_user_only_markdown_without_receipt(self):
        other_sid = "44444444-4444-4444-8444-444444444444"
        other_brain = self.base / "brain" / other_sid
        other_logs = other_brain / ".system_generated" / "logs"
        other_logs.mkdir(parents=True)
        other_transcript = other_logs / "transcript_full.jsonl"
        other_transcript.write_text("{}\n")
        for mutated in (
            self.payload | {"transcriptPath": "/does-not-exist"},
            self.payload | {"transcriptPath": str(other_transcript)},
            self.payload | {"artifactDirectoryPath": str(other_brain), "transcriptPath": str(other_transcript)},
        ):
            res = agy_hook.hook(mutated)
            msg, visible = self.context_and_visible(res)
            self.assertEqual(msg, "")
            self.assertIn("deferred", visible)
        self.assertEqual(self.state(), "pending")

    def test_missing_artifact_dir_requires_positive_sid_in_transcript_path(self):
        base_no_art = {k: v for k, v in self.payload.items() if k != "artifactDirectoryPath"}
        # Valid AGY brain path containing SID positively passes without artifactDirectoryPath.
        self.assertEqual(agy_hook.root_transcript(str(self.transcript), SID), self.transcript.resolve())
        context, _ = self.context_and_visible(agy_hook.hook(base_no_art))
        self.assertIn('id="synthetic-mail"', context)
        # Arbitrary file without SID brain path fails closed.
        unrelated = self.base / "unrelated.jsonl"
        unrelated.write_text("{}\n")
        self.assertIsNone(agy_hook.root_transcript(str(unrelated), SID))
        res = agy_hook.hook(base_no_art | {"transcriptPath": str(unrelated)})
        msg, visible = self.context_and_visible(res)
        self.assertEqual(msg, "")
        self.assertIn("deferred", visible)
        # Another conversation's brain path without artifactDirectoryPath also fails closed.
        other_sid = "44444444-4444-4444-8444-444444444444"
        other_logs = self.base / "brain" / other_sid / ".system_generated" / "logs"
        other_logs.mkdir(parents=True)
        other_transcript = other_logs / "transcript_full.jsonl"
        other_transcript.write_text("{}\n")
        self.assertIsNone(agy_hook.root_transcript(str(other_transcript), SID))
        self.assertEqual(self.state(), "pending")

    def test_failed_receipt_keeps_mail_available(self):
        context, _ = self.context_and_visible(agy_hook.hook(self.payload))
        self.record_hook(context, with_model=True)
        with patch.object(receipts, "mark_received", return_value=False):
            self.assertIn("injectSteps", agy_hook.hook(self.payload))
        self.assertEqual(self.state(), "pending")

    def test_malformed_optional_kind_and_done_precedence(self):
        data = store.locate(ME, "synthetic-mail") | {"kind": []}
        store.atomic_json(store.box(ME, "inbox") / "synthetic-mail.json", data)
        context, _ = self.context_and_visible(agy_hook.hook(self.payload))
        self.assertIn('kind="message"', context)
        self.assertNotIn("mail.py", context)
        # done copy wins over stale inbox copy
        pending = copy.deepcopy(store.locate(ME, "synthetic-mail"))
        self.cli("ack", "synthetic-mail", "--me", ME, "--state", "received")
        store.atomic_json(store.box(ME, "inbox") / "synthetic-mail.json", pending)
        self.assertEqual(agy_hook.hook(self.payload), {})

    def test_ack_envelopes_and_empty_inbox_skip_transcript(self):
        data = store.locate(ME, "synthetic-mail") | {"kind": "ack"}
        store.atomic_json(store.box(ME, "inbox") / "synthetic-mail.json", data)
        with patch.object(agy_hook, "root_transcript", side_effect=AssertionError("empty fast path")):
            self.assertEqual(agy_hook.hook(self.payload), {})

    def test_main_uses_payload_cwd_when_invoked_outside_git_repo(self):
        repo = self.base / "repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, capture_output=True)
        outside = self.base / "outside"
        outside.mkdir()
        env = {k: v for k, v in os.environ.items() if k != "CROSSMAIL_ROOT"}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "crossmail.cli",
                "send",
                "--to",
                ME,
                "--from",
                SENDER,
                "--id",
                "cwd-msg",
                "--subject",
                "From workspace cwd",
                "--body",
                "Works from user-level hooks.json",
            ],
            cwd=repo,
            env=env,
            check=True,
            capture_output=True,
        )
        payload = self.payload | {"cwd": str(repo)}
        res = subprocess.run(
            [sys.executable, "-m", "crossmail.agy_hook"],
            input=json.dumps(payload),
            cwd=outside,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        out = json.loads(res.stdout)
        context, visible = self.context_and_visible(out)
        self.assertIn('id="cwd-msg"', context)
        self.assertIn("From workspace cwd", visible)

    def test_whole_bodies_fit_up_to_4000_chars_and_batches_stay_bounded(self):
        self.cli("ack", "synthetic-mail", "--me", ME, "--state", "received")
        self.cli("send", "--to", ME, "--from", SENDER, "--id", "long-one", "--subject", "Long", "--body", "a" * 3900)
        context, _ = self.context_and_visible(agy_hook.hook(self.payload))
        self.assertIn("a" * 3900, context)
        self.cli(
            "send", "--to", ME, "--from", SENDER, "--id", "long-two", "--subject", "Long 2", "--body", "b\n" * 6000
        )
        self.cli(
            "send", "--to", ME, "--from", SENDER, "--id", "long-three", "--subject", "Long 3", "--body", "c" * 9000
        )
        context, _ = self.context_and_visible(agy_hook.hook(self.payload))
        self.assertLess(len(context), 10000)
        self.assertEqual(context.count("</crossmail "), 3)
        self.assertIn("full text: crossmail read", context)


if __name__ == "__main__":
    unittest.main()
