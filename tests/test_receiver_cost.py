"""A next-turn message weighs what waking the receiver costs now: context size, cache age, and whether anyone waits."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from crossmail import policy, server, store


ME, PEER = "cc:11111111-1111-4111-8111-111111111111", "codex:22222222-2222-4222-8222-222222222222"
T0 = 1_790_000_000


def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


class CostTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = patch.dict(os.environ, {"CROSSMAIL_ROOT": str(self.dir / "mail")})
        env.start()
        self.addCleanup(env.stop)
        for name in ("CROSSMAIL_CACHE_TTL", "CROSSMAIL_SMALL_CONTEXT"):
            os.environ.pop(name, None)
        store.root.cache_clear()
        self.addCleanup(store.root.cache_clear)

    def delay(self, tokens, idle, kind="message", ttl=3600, original=None, **meta):
        data = {
            "id": "m",
            "from": PEER,
            "to": ME,
            "kind": kind,
            "ts": iso(T0),
            "meta": meta,
            "in_reply_to": original and original["id"],
        }
        load = {"tokens": tokens, "last_call": T0 - idle, "ttl": ttl}
        return policy.wake_policy(data, ME, original, load=load, at=T0)[1]

    def test_small_warm_contexts_wake_soon_and_large_ones_keep_the_hold(self):
        self.assertEqual(self.delay(50_000, 10), 60)
        self.assertEqual(self.delay(900_000, 10), 600)
        self.assertEqual(self.delay(50_000, 10, hold_seconds=900), 900)  # the sender's explicit hold stands
        with patch.dict(os.environ, {"CROSSMAIL_SMALL_CONTEXT": "2000000"}):
            self.assertEqual(self.delay(900_000, 10), 60)
        with patch.dict(os.environ, {"CROSSMAIL_SMALL_CONTEXT": "0"}):
            self.assertEqual(self.delay(50_000, 10), 600)

    def test_a_large_context_is_woken_before_its_cache_dies(self):
        self.assertEqual(self.delay(900_000, 3000), 300)  # 3600 - 300 of margin - 3000 idle
        self.assertEqual(self.delay(900_000, 100, ttl=300), 125)  # a 5-minute cache

    def test_a_cold_receiver_is_left_alone_unless_somebody_waits(self):
        for kind in ("message", "report"):
            self.assertIsNone(self.delay(50_000, 4000, kind))
        for kind in ("question", "dispatch"):
            self.assertEqual(self.delay(900_000, 4000, kind), 600)
        mine = {"id": "q", "from": ME, "to": PEER, "kind": "question"}
        self.assertEqual(self.delay(900_000, 4000, "report", original=mine), 600)

    def test_the_awaited_result_wakes_a_cold_receiver_even_if_its_author_closed_the_task_first(self):
        for state in (None, "accepted", "completed", "rejected"):
            task = {
                "id": "q",
                "from": ME,
                "to": PEER,
                "kind": "dispatch",
                "ack": state and {"state": state, "by": PEER},
            }
            self.assertEqual(self.delay(900_000, 4000, "report", original=task), 600, state)
            lane = {**task, "to": "lane:export"}
            self.assertEqual(self.delay(900_000, 4000, "report", original=lane), 600 if state else None, state)
        lane["ack"]["by"] = "agy:33333333-3333-4333-8333-333333333333"
        self.assertIsNone(self.delay(900_000, 4000, "report", original=lane))  # somebody else took it
        note = {"id": "q", "from": ME, "to": PEER, "kind": "message", "ack": {"state": "completed", "by": PEER}}
        self.assertIsNone(self.delay(900_000, 4000, "report", original=note))

    def test_an_explicit_cache_setting_wins_over_the_recorded_one(self):
        with patch.dict(os.environ, {"CROSSMAIL_CACHE_TTL": "7200"}):
            data = {"id": "m", "from": PEER, "to": ME, "kind": "message", "ts": iso(T0), "meta": {}}
            load = {"tokens": 1, "last_call": T0 - 4000, "ttl": 3600}
            self.assertEqual(policy.wake_policy(data, ME, cache_ttl=7200, load=load, at=T0)[1], 60)

    def test_each_harness_transcript_is_read_and_anything_else_is_unknown(self):
        def claude(at, tokens, side=False, **made):
            return {
                "type": "assistant",
                "timestamp": iso(at),
                "isSidechain": side,
                "message": {
                    "usage": {
                        "input_tokens": 2,
                        "cache_read_input_tokens": tokens,
                        "cache_creation_input_tokens": sum(made.values()),
                        "output_tokens": 8,
                        "cache_creation": made,
                    }
                },
            }

        cases = {
            "claude": (
                [
                    claude(T0 - 9, 100, ephemeral_1h_input_tokens=5),
                    claude(T0, 700),
                    claude(T0 + 5, 9, side=True),
                    {
                        "type": "assistant",
                        "timestamp": iso(T0 + 6),
                        "message": {"usage": {"input_tokens": 0, "output_tokens": 0}},
                    },
                ],
                {"tokens": 710, "last_call": T0, "ttl": 3600},
            ),
            "codex": (
                [
                    {
                        "type": "event_msg",
                        "timestamp": iso(T0),
                        "payload": {
                            "type": "token_count",
                            "info": {
                                "total_token_usage": {"total_tokens": 999999},
                                "last_token_usage": {"total_tokens": 154378},
                            },
                        },
                    },
                    {"type": "event_msg", "timestamp": iso(T0 + 1), "payload": {"type": "token_count", "info": None}},
                ],
                {"tokens": 154378, "last_call": T0, "ttl": None},
            ),
            "agy": (
                [
                    {
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "created_at": "2026-09-21T14:13:20Z",
                        "input_tokens": 10,
                        "cache_read_tokens": 90,
                        "output_tokens": 1,
                    }
                ],
                {"tokens": 101, "last_call": T0, "ttl": None},
            ),
            "unknown": ([{"some_tokens": 5}], None),
        }
        for name, (entries, expected) in cases.items():
            path = self.dir / f"{name}.jsonl"
            path.write_text("\n".join(map(json.dumps, entries)) + '\n{"broken_tokens": \n')
            policy.note_transcript(ME, str(path))
            self.assertEqual(policy.receiver_load(ME), expected, name)
        self.assertIsNone(policy.receiver_load(PEER))  # no hook has run there yet: the fixed hold applies

    def test_the_sender_learns_the_message_will_wait_for_the_next_turn(self):
        store.root.cache_clear()
        self.addCleanup(store.root.cache_clear)
        path = self.dir / "codex.jsonl"
        path.write_text(
            json.dumps(
                {
                    "timestamp": iso(T0 - 90000),
                    "payload": {"type": "token_count", "info": {"last_token_usage": {"total_tokens": 5}}},
                }
            )
        )
        policy.note_transcript(PEER, str(path))
        with patch.dict(os.environ, {"HERDR_ENV": "0"}):
            box = server.Mailbox(ME)
            self.assertEqual(box.send(PEER, "s", "b", "cold")["wake"], "on_resume")
            self.assertNotEqual(box.send(PEER, "s", "b", "asked", kind="question")["wake"], "on_resume")
            for idle, expected in ((3580, True), (60, False)):  # the first one goes cold before the message is due
                path.write_text(
                    json.dumps(
                        {
                            "timestamp": iso(datetime.now().timestamp() - idle),
                            "payload": {"type": "token_count", "info": {"last_token_usage": {"total_tokens": 5}}},
                        }
                    )
                )
                self.assertEqual(box.send(PEER, "s", "b", f"idle-{idle}")["wake"] == "on_resume", expected)


if __name__ == "__main__":
    unittest.main()
