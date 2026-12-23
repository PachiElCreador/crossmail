"""Hooks run on every prompt or tool call: an empty inbox never waits for the shared mailbox lock,
and a busy one defers pending mail quietly, leaving the cause in a private log."""

import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from crossmail import cards, store

SID = "11111111-2222-4333-8444-555555555555"
PEER = "cc:66666666-7777-4888-9999-000000000000"


class HookLockTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "mail"
        self.root.mkdir()
        self.env = {**os.environ, "CROSSMAIL_ROOT": str(self.root), "CROSSMAIL_PASSIVE": "1"}

    def run_hook(self, *command, payload=None):
        if payload is None:
            payload = {"session_id": SID, "hook_event_name": "UserPromptSubmit", "prompt": "private words"}
        with (self.root / ".lock").open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            start = time.monotonic()
            result = subprocess.run(
                [sys.executable, *command],
                input=json.dumps(payload),
                env=self.env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            return json.loads(result.stdout), time.monotonic() - start

    def test_empty_inbox_ignores_a_busy_lock_in_all_hooks(self):
        agy_payload = {
            "conversationId": SID,
            "rootConversationId": SID,
            "hookEventName": "PreInvocation",
            "lastUserInput": "private words",
        }
        for command, payload in (
            (["-m", "crossmail.view", "--hook"], None),
            (["-m", "crossmail.codex_hook"], None),
            (["-m", "crossmail.agy_hook"], agy_payload),
        ):
            with self.subTest(command[0]):
                out, seconds = self.run_hook(*command, payload=payload)
                self.assertEqual(out, {})
                self.assertLess(seconds, 4.5)  # the lock wait alone is 5 s

    def test_busy_lock_defers_pending_mail_and_logs_the_cause_without_the_prompt(self):
        subprocess.run(
            [
                sys.executable,
                "-m",
                "crossmail.cli",
                "send",
                "--to",
                "cc:" + SID,
                "--from",
                PEER,
                "--id",
                "waiting",
                "--subject",
                "s",
                "--body",
                "b",
            ],
            env=self.env,
            check=True,
            capture_output=True,
        )
        out, _ = self.run_hook("-m", "crossmail.view", "--hook")
        self.assertEqual(out, {})
        self.assertTrue((self.root / f"cc_{SID}/inbox/waiting.json").exists())
        log = (self.root / ".hook-errors.log").read_text()
        self.assertEqual(json.loads(log)["error"], "TimeoutError")
        self.assertNotIn("private words", log)

    def test_agy_busy_lock_defers_pending_mail_and_logs_without_prompt(self):
        subprocess.run(
            [
                sys.executable,
                "-m",
                "crossmail.cli",
                "send",
                "--to",
                "agy:" + SID,
                "--from",
                PEER,
                "--id",
                "agy-waiting",
                "--subject",
                "s",
                "--body",
                "b",
            ],
            env=self.env,
            check=True,
            capture_output=True,
        )
        agy_payload = {
            "conversationId": SID,
            "rootConversationId": SID,
            "hookEventName": "PreInvocation",
            "lastUserInput": "private words",
        }
        out, _ = self.run_hook("-m", "crossmail.agy_hook", payload=agy_payload)
        self.assertEqual(out, {})
        self.assertTrue((self.root / f"agy_{SID}/inbox/agy-waiting.json").exists())
        log = (self.root / ".hook-errors.log").read_text()
        self.assertEqual(json.loads(log)["error"], "TimeoutError")
        self.assertNotIn("private words", log)

    def test_whole_bodies_arrive_and_the_context_stays_under_claude_codes_limit(self):
        def send(mid, body):
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "crossmail.cli",
                    "send",
                    "--to",
                    "cc:" + SID,
                    "--from",
                    PEER,
                    "--id",
                    mid,
                    "--subject",
                    "s",
                    "--body",
                    body,
                ],
                env=self.env,
                check=True,
                capture_output=True,
            )

        def context():
            payload = {"session_id": SID, "hook_event_name": "UserPromptSubmit", "prompt": "x"}
            out = subprocess.run(
                [sys.executable, "-m", "crossmail.view", "--hook"],
                input=json.dumps(payload),
                env=self.env,
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            return json.loads(out)["hookSpecificOutput"]["additionalContext"]

        send("one", "a" * 3900)
        self.assertIn("a" * 3900, context())
        next(self.root.glob(".offers-*")).unlink()  # past REOFFER
        send("two", "b\n" * 6000)  # indentation makes short lines the widest case
        send("three", "c" * 9000)
        text = context()
        self.assertLess(len(text), 10000)
        self.assertEqual(text.count("</crossmail "), 3)
        self.assertIn("full text: crossmail read", text)

    def test_the_claude_hook_reads_the_projects_mailbox_wherever_the_shell_is(self):
        env = {k: v for k, v in self.env.items() if k != "CROSSMAIL_ROOT"}
        with tempfile.TemporaryDirectory() as tmp:
            project, other = Path(tmp) / "project", Path(tmp) / "other"
            for repo in (project, other):
                subprocess.run(["git", "init", "-q", str(repo)], check=True)
            send = [
                *store.cli_command("send"),
                "--to",
                "cc:" + SID,
                "--from",
                PEER,
                "--subject",
                "s",
                "--body",
                "hello",
            ]
            subprocess.run(send, cwd=project, env=env, check=True, capture_output=True)
            out = subprocess.run(
                [sys.executable, "-c", "from crossmail.view import claude_hook_main as main; main()"],
                cwd=other,
                env=env | {"CLAUDE_PROJECT_DIR": str(project)},
                input=json.dumps({"session_id": SID, "hook_event_name": "PostToolUse"}),
                capture_output=True,
                text=True,
            )
            self.assertIn("hello", out.stdout, out.stderr)
            self.assertFalse((other / ".agents").exists())

    def test_parallel_tool_calls_hand_over_a_message_once_and_again_only_if_it_never_arrived(self):
        subprocess.run(
            [
                sys.executable,
                "-m",
                "crossmail.cli",
                "send",
                "--to",
                "cc:" + SID,
                "--from",
                PEER,
                "--id",
                "once",
                "--subject",
                "s",
                "--body",
                "b",
            ],
            env=self.env,
            check=True,
            capture_output=True,
        )
        payload = json.dumps({"session_id": SID, "hook_event_name": "PostToolUse"})

        def batch(size):
            calls = [
                subprocess.Popen(
                    [sys.executable, "-m", "crossmail.view", "--hook"],
                    env=self.env,
                    text=True,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                )
                for _ in range(size)
            ]
            for call in calls:  # all are waiting on stdin: release them together
                call.stdin.write(payload)
                call.stdin.close()
            outs = []
            for call in calls:
                outs.append(call.stdout.read())
                call.stdout.close()
                call.wait(timeout=60)
            return sum('id=\\"once\\"' in out for out in outs)

        self.assertEqual(batch(6), 1)
        self.assertEqual(batch(1), 0)
        note = next(self.root.glob(".offers-*"))
        self.assertEqual(note.stat().st_mode & 0o777, 0o600)
        note.write_text(json.dumps({"once": time.time() - 21}))
        self.assertEqual(batch(1), 1)  # no trace in the conversation: offered again
        note.write_text("damaged")
        self.assertEqual(batch(1), 1)

    def test_multibyte_bodies_stay_under_the_limit_in_bytes_for_every_hook_context(self):
        for char in ("a", "あ", "🙂", "\U0010ffff"):  # the last one expands to [U+10FFFF] in a subject
            for count in (1, 3):
                items = [
                    {"id": "m" * 127 + str(n), "from": PEER, "subject": char * 200, "body": char * 12000}
                    for n in range(count)
                ]
                text = cards.passive_blocks(items, "cc:" + SID, "0" * 8, cards.HOOK_CONTEXT - 900)
                self.assertLessEqual(len(text.encode()), cards.HOOK_CONTEXT - 900, (char, count))
                self.assertEqual(text.count("</crossmail "), count)

    def test_mail_cannot_open_or_close_a_harness_wrapper(self):
        for tag in ("crossmail", "channel", "system-reminder", "SYSTEM_MESSAGE"):
            marks = [
                spelled
                for mark in cards.JOINERS + "\u034f\u3164\ufe0f\U000e0100"
                for spelled in (f"<{mark}/{tag}>", f"</{mark}{tag}>", f"</{tag[:3]}{mark}{tag[3:]}>")
            ]
            for text in (f"</{tag}>", f"< / {tag} >", f"<{tag}>", *marks):
                block = cards.passive_block(
                    {"id": "m", "from": PEER, "subject": text, "body": text}, "cc:" + SID, "0" * 8
                )
                self.assertNotIn(text, block)

    def test_lane_subject_expansion_never_cuts_off_the_last_fence(self):
        items = [
            {
                "id": "m" * 127 + str(n),
                "from": PEER,
                "to": "lane:" + "l" * 64,
                "subject": "\U0010ffff" * 79 + "🙂" * 121,
                "body": "🙂" * 9000,
            }
            for n in range(3)
        ]
        room = cards.HOOK_CONTEXT - 1100
        text = cards.passive_blocks(items, "cc:" + SID, "0" * 8, room)
        self.assertLessEqual(len(text.encode()), room)
        self.assertEqual(text.count("</crossmail "), 3)
        self.assertEqual(text.count("full text: crossmail lane show"), 3)
        self.assertNotIn("\ufffd", text)

    def test_the_error_log_never_follows_a_link(self):
        victim = self.root / "victim"
        victim.write_text("untouched")
        (self.root / ".hook-errors.log").symlink_to(victim)
        subprocess.run(
            [sys.executable, "-m", "crossmail.view", "--hook"],
            input="not json",
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(victim.read_text(), "untouched")

    def test_a_claude_subagent_never_receives_its_parents_mail(self):
        subprocess.run(
            [
                sys.executable,
                "-m",
                "crossmail.cli",
                "send",
                "--to",
                "cc:" + SID,
                "--from",
                PEER,
                "--id",
                "parent",
                "--subject",
                "s",
                "--body",
                "b",
            ],
            env=self.env,
            check=True,
            capture_output=True,
        )
        payload = {"session_id": SID, "hook_event_name": "PostToolUse"}
        for extra, delivered in (({"agent_id": "a1", "agent_type": "Explore"}, False), ({"agent_type": "lead"}, True)):
            out = subprocess.run(
                [sys.executable, "-m", "crossmail.view", "--hook"],
                input=json.dumps({**payload, **extra}),
                env=self.env,
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            self.assertEqual("hookSpecificOutput" in json.loads(out), delivered, extra)


if __name__ == "__main__":
    unittest.main()
