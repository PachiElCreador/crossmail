"""Live talks: quick wakes only between members who joined, within turns and minutes, on ordinary mail."""

import os
import tempfile
import unittest
from unittest.mock import patch

from crossmail import policy, server, store, talks


A, B, C = (
    "cc:11111111-1111-4111-8111-111111111111",
    "codex:22222222-2222-4222-8222-222222222222",
    "agy:33333333-3333-4333-8333-333333333333",
)
D = "cc:44444444-4444-4444-8444-444444444444"


class TalkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"CROSSMAIL_ROOT": tmp.name, "HERDR_ENV": "0"})
        env.start()
        self.addCleanup(env.stop)
        for name in ("CLAUDE_JOB_DIR", "CLAUDE_CODE_SESSION_ID", "CROSSMAIL_CACHE_TTL"):
            os.environ.pop(name, None)
        store.root.cache_clear()
        self.addCleanup(store.root.cache_clear)
        self.a, self.b, self.c, self.d = map(server.Mailbox, (A, B, C, D))

    def inbox(self, address):
        items, errors = store.collect(address, subs=("inbox",))
        self.assertEqual(errors, [])
        return [d for d in items if store.state(d) == "pending"]

    def turn(self, address, body):
        return next(d for d in self.inbox(address) if d["body"] == body)

    def delay(self, address, data, at=None):
        return policy.wake_policy(data, address, policy.replied_to(data, address), at=at)[1]

    def test_answering_joins_and_from_then_on_turns_wake_in_seconds(self):
        talk = self.a.talk("open", to=[B], topic="cache rule", body="60 s?", request_id="t")["talk"]
        (first,) = self.inbox(B)
        self.assertEqual(self.delay(B, first), 600)  # B has not joined: its usual policy decides
        out = self.b.respond(first["id"], "yes, if small", "r1")  # the ordinary tool is enough
        self.assertEqual((out["talk"], out["joined"], out["turns_left"]), (talk, [A, B], 10))
        (answer,) = self.inbox(A)
        self.assertEqual((self.delay(A, answer), answer["in_reply_to"]), (15, first["id"]))
        self.a.respond(answer["id"], "what is small?", "r2")
        again = self.turn(B, "what is small?")
        self.assertEqual(
            (self.delay(B, again), again["kind"]), (15, "message")
        )  # nothing left open to close afterwards

    def test_only_the_addressee_is_woken_and_everyone_can_read(self):
        talk = self.a.talk("open", to=[B, C], topic="name", body="which?", request_id="t")["talk"]
        self.assertEqual([self.delay(m, self.inbox(m)[0]) for m in (B, C)], [600, None])
        self.b.talk("say", talk=talk, body="and you, C?", request_id="r", to=[C])
        self.assertEqual((len(self.inbox(A)), self.delay(A, self.inbox(A)[0])), (1, None))
        asked = self.turn(C, "and you, C?")
        self.assertEqual((asked["kind"], self.delay(C, asked)), ("question", 600))

    def test_budget_ends_the_quick_mode_and_the_outcome_reaches_everyone_quietly(self):
        talk = self.a.talk("open", to=[B], topic="t", body="1", request_id="t", max_turns=2)["talk"]
        self.b.talk("say", talk=talk, body="2", request_id="r")
        self.assertEqual(self.delay(A, self.turn(A, "2")), 15)  # the last turn still arrives fast
        with self.assertRaisesRegex(ValueError, "spent; close it"):
            self.a.talk("say", talk=talk, body="3", request_id="r3")
        self.assertTrue(self.a.respond(self.turn(A, "2")["id"], "late", "r4")["stored"])  # ordinary mail again
        self.assertEqual(self.a.talk("close", talk=talk, body="agreed: 2", request_id="c")["outcome"], "agreed: 2")
        closing = self.turn(B, "agreed: 2")
        self.assertIsNone(self.delay(B, closing))
        self.assertIsNone(talks.quick_wake(self.turn(A, "2"), A))
        self.assertEqual(self.a.talk("show")["talks"], [])

    def test_time_runs_out(self):
        self.a.talk("open", to=[B], topic="t", body="1", request_id="t", minutes=5)
        self.b.respond(self.inbox(B)[0]["id"], "2", "r")
        (answer,) = self.inbox(A)
        until = talks.load(answer["meta"]["talk"])["until"]
        self.assertEqual(self.delay(A, answer, until - 1), 15)
        self.assertEqual(self.delay(A, answer, until + 1), 600)

    def test_retries_neither_spend_turns_nor_repeat_mail(self):
        for _ in range(2):
            talk = self.a.talk("open", to=[B], topic="t", body="1", request_id="t")["talk"]
        for _ in range(2):
            left = self.b.talk("say", talk=talk, body="2", request_id="r")["turns_left"]
        self.assertEqual((left, len(self.inbox(A)), len(self.inbox(B))), (10, 1, 1))
        for _ in range(2):
            self.a.talk("close", talk=talk, body="done", request_id="c")
        self.assertEqual(len(self.inbox(B)), 2)

    def test_a_refused_message_leaves_the_talk_as_it_was(self):
        long = "x" * (store.BODY_LIMIT + 1)
        with self.assertRaisesRegex(ValueError, "at most"):
            self.a.talk("open", to=[B], topic="cache", body=long, request_id="t")
        talk = self.a.talk("open", to=[B], topic="cache", body="q", request_id="t2")["talk"]
        for action in ("say", "close"):
            with self.assertRaisesRegex(ValueError, "at most"):
                self.a.talk(action, talk=talk, body=long, request_id=action)
        self.assertEqual(self.a.talk("show", talk=talk)["turns_left"], 11)
        self.assertEqual(self.a.talk("close", talk=talk, body="agreed", request_id="c")["state"], "closed")

    def test_retrying_the_last_answer_does_not_send_it_twice(self):
        self.a.talk("open", to=[B], topic="cache", body="q", request_id="t", max_turns=2)
        (first,) = self.inbox(B)
        for _ in range(2):
            self.assertEqual(self.b.respond(first["id"], "answer", "r")["state"], "spent")
        self.assertEqual(len(self.inbox(A)), 1)

    def test_a_group_has_one_live_talk_and_each_turn_its_own_key(self):
        talk = self.a.talk("open", to=[B], topic="t", body="1", request_id="t")["talk"]
        with self.assertRaisesRegex(ValueError, "already have a live talk, " + talk):
            self.b.talk("open", to=[A], topic="other", body="1", request_id="t")
        with self.assertRaisesRegex(ValueError, "use a new one"):
            self.a.talk("say", talk=talk, body="2", request_id="t")
        (store.root() / ".talks" / "talk-000000000000.json").write_text("{damaged")
        self.a.talk("open", to=[B, C], topic="wider", body="1", request_id="w")
        self.a.talk("close", talk=talk, body="done", request_id="c")
        self.assertNotEqual(self.a.talk("open", to=[B], topic="next", body="1", request_id="n")["talk"], talk)

    def test_an_opening_key_belongs_to_one_group(self):
        self.a.talk("open", to=[B, C], topic="t", body="1", request_id="t")
        with self.assertRaisesRegex(ValueError, "already used for a different talk"):
            self.a.talk("open", to=[B], topic="t", body="1", request_id="t")

    def test_a_crash_before_delivery_is_repaired_by_the_retry(self):
        talk = self.a.talk("open", to=[B], topic="t", body="1", request_id="t")["talk"]
        with patch.object(talks, "deliver", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.b.talk("say", talk=talk, body="2", request_id="r")
        self.assertEqual(self.inbox(A), [])
        self.assertEqual(self.b.talk("say", talk=talk, body="2", request_id="r")["turns_left"], 10)
        self.assertEqual(len(self.inbox(A)), 1)

    def test_a_member_brings_in_somebody_new_who_is_asked_and_not_pulled(self):
        opening = dict(to=[B], topic="t", body="1", request_id="t")
        talk = self.a.talk("open", **opening)["talk"]
        self.b.talk("say", talk=talk, body="2", request_id="r")
        with self.assertRaisesRegex(ValueError, "only members speak"):
            self.d.talk("invite", talk=talk, to=[D], body="let me in", request_id="x")
        for _ in range(2):  # a retry spends no turn and repeats no mail
            out = self.b.talk("invite", talk=talk, to=[C], body="context for C", request_id="i")
        self.assertEqual((out["members"], out["joined"], out["turns_left"]), ([A, B, C], [A, B], 9))
        (asked,) = self.inbox(C)  # the earlier turns were not sent to C
        self.assertEqual((asked["kind"], self.delay(C, asked)), ("question", 600))
        self.assertIsNone(self.delay(A, self.turn(A, "context for C")))
        self.c.respond(asked["id"], "I am in", "c1")
        self.assertEqual(self.delay(B, self.turn(B, "I am in")), 15)
        self.assertEqual(self.a.talk("open", **opening)["talk"], talk)  # retrying the opening still finds it
        with self.assertRaisesRegex(ValueError, "already have a live talk"):
            self.a.talk("open", to=[B, C], topic="other", body="?", request_id="o")

    def test_a_retry_after_an_invitation_never_hands_over_what_was_said_before(self):
        opening = dict(to=[B], topic="t", body="secret 1", request_id="t")
        talk = self.a.talk("open", **opening)["talk"]
        self.b.talk("say", talk=talk, body="secret 2", request_id="r")
        path = talks.path_of(talk)  # as an earlier version wrote it, without the audience of each turn
        data = talks.load(talk)
        for turn in data["turns"]:
            del turn["audience"]
        store.atomic_json(path, data)
        self.b.talk("invite", talk=talk, to=[C], body="context", request_id="i")
        self.a.talk("open", **opening)
        self.b.talk("say", talk=talk, body="secret 2", request_id="r")
        self.assertEqual([d["body"] for d in self.inbox(C)], ["context"])

    def test_a_confirmed_audience_that_changed_stops_the_turn(self):
        talk = self.a.talk("open", to=[B], topic="t", body="1", request_id="t")["talk"]
        talks.say(self.b, talk, "context", "i", to=C, invite=True, expected_members=[A, B, C])
        for act in (talks.say, talks.close):
            with self.assertRaisesRegex(ValueError, "members of this talk changed"):
                act(self.a, talk, "for B only", "r", expected_members=[A, B])
        self.assertEqual((len(self.inbox(C)), talks.status(talks.load(talk))), (1, "open"))

    def test_an_invitation_pins_the_reviewed_topic_on_the_first_attempt_and_retry(self):
        talk = self.a.talk("open", to=[B], topic="Team", body="1", request_id="t")["talk"]

        def invite():
            talks.say(self.b, talk, "context", "i", to=C, invite=True, expected_topic="Team")

        path = talks.path_of(talk)
        for attempt in ("first", "retry"):
            data = talks.load(talk)
            store.atomic_json(path, data | {"topic": "Changed"})
            with self.assertRaisesRegex(ValueError, "topic of this talk changed"):
                invite()
            self.assertEqual(talks.load(talk)["turns"], data["turns"])
            self.assertEqual(self.inbox(C), [])
            store.atomic_json(path, data)
            if attempt == "first":
                with patch.object(talks, "deliver", side_effect=OSError), self.assertRaises(OSError):
                    invite()
        invite()
        self.assertEqual([m["subject"] for m in self.inbox(C)], ["[talk] Team"])

    def test_a_persons_turn_starts_the_limits_again_and_a_closed_talk_stays_closed(self):
        talk = self.a.talk("open", to=[B], topic="t", body="1", request_id="t", max_turns=2)["talk"]
        self.b.talk("say", talk=talk, body="2", request_id="r")
        data = talks.load(talk)
        store.atomic_json(talks.path_of(talk), data | {"until": 0})  # out of turns and out of time
        out = talks.say(self.a, talk, "3", "p", renew=True)
        self.assertEqual((out["state"], out["turns_left"]), ("open", 11))
        self.assertGreaterEqual(out["minutes_left"], 29)
        self.a.talk("close", talk=talk, body="done", request_id="c")
        with self.assertRaisesRegex(ValueError, "talk is closed"):
            talks.say(self.a, talk, "4", "p2", renew=True)

    def test_a_spent_talk_does_not_come_back_beside_the_one_that_replaced_it(self):
        old = self.a.talk("open", to=[B], topic="old", body="1", request_id="t", max_turns=2)["talk"]
        self.b.talk("say", talk=old, body="2", request_id="r")
        new = self.a.talk("open", to=[B], topic="new", body="1", request_id="n")["talk"]
        with self.assertRaisesRegex(ValueError, f"already have a live talk, {new}"):
            talks.say(self.a, old, "3", "p", renew=True)
        self.assertEqual(talks.status(talks.load(old)), "spent")
        talks.say(self.a, new, "still here", "q", renew=True)

    def test_a_talk_has_room_for_six(self):
        others = [f"cc:{n}{n}{n}{n}{n}{n}{n}{n}-5555-4555-8555-555555555555" for n in range(5, 10)]
        talk = self.a.talk("open", to=others, topic="t", body="1", request_id="t")["talk"]
        with self.assertRaisesRegex(ValueError, "six members at most"):
            self.a.talk("invite", talk=talk, to=[B], body="?", request_id="i")

    def test_outsiders_and_forged_mail_get_nothing(self):
        talk = self.a.talk("open", to=[B], topic="t", body="1", request_id="t")["talk"]
        for call in (
            lambda: self.d.talk("say", talk=talk, body="x", request_id="r"),
            lambda: self.d.talk("show", talk=talk),
            lambda: self.d.talk("close", talk=talk, body="x", request_id="r"),
            lambda: self.a.talk("say", talk="talk-../../../x", body="x", request_id="r"),
            lambda: self.a.talk("open", to=["lane:atlas-ideas"], topic="t", body="1", request_id="t2"),
        ):
            with self.assertRaises(ValueError):
                call()
        self.d.send(A, "s", "b", "fake", extra_meta={"talk": talk, "talk_to": A, "talk_op": "0" * 24})
        self.assertEqual(self.delay(A, self.turn(A, "b")), 600)

    def test_a_reply_to_mail_that_only_claims_to_be_a_turn_stays_private(self):
        talk = self.a.talk("open", to=[B, C], topic="t", body="1", request_id="t")["talk"]
        op = talks.load(talk)["turns"][0]["op"]
        real = {"talk": talk, "talk_to": B, "talk_op": op}
        self.d.send(B, "s", "from an outsider", "f1", extra_meta=real)
        self.a.send(B, "s", "from a member", "f2", extra_meta=real)  # right turn, but not the delivered copy
        for n, body in enumerate(("from an outsider", "from a member")):
            self.b.respond(self.turn(B, body)["id"], f"private {n}", f"p{n}")
        self.assertEqual([d["body"] for d in self.inbox(C)], ["1"])
        self.assertEqual(talks.load(talk)["joined"], [A])


if __name__ == "__main__":
    unittest.main()
