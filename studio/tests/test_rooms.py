"""Room participation, original copies and confirmation across audience changes."""

import time
from unittest.mock import patch

from harness import A, B, C, D, Problem, Workspace, mail, talks
from outbox import Operator


class RoomTests(Workspace):
    def setUp(self):
        super().setUp()
        self.start = self.send(action="room", to=[A, B], body="Review the keyboard\nTwo options")
        self.room = self.start["room"]

    def test_autotitle_and_linked_reply_to_an_fyi_copy_survive_restart(self):
        self.assertRegex(self.start["title"], r"^Group · \d{4}-\d\d-\d\d \d\d:\d\d$")
        talks.say(self.a, self.room, "To the other session", "first", B)
        self.assertEqual(self.snap()["waiting"], [])
        question = self.read(self.room)[1]
        self.assertEqual(question["target"], B)
        self.assertNotEqual(question["id"], question["replyId"])
        self.assertEqual(mail.locate(self.me, question["replyId"])["to"], self.me)
        entry = {"target": A, "parent": question["replyId"], "body": "Good idea"}
        self.api("draft", room=self.room, entry=entry)
        draft = self.restart()["drafts"][self.room]
        self.assertEqual(draft["parentPreview"], question["body"])
        self.assertEqual(draft["parentKey"], question["key"])
        result = self.send(action="say", room=self.room, form=self.room, **entry)
        self.assertEqual(mail.locate(A, result["stored"][A])["in_reply_to"], entry["parent"])
        self.assertFalse(mail.locate(B, result["stored"][B]).get("in_reply_to"))
        self.assertNotIn(self.room, self.restart()["drafts"])
        self.assertEqual(self.read(self.room)[-1]["parentKey"], question["key"])

    def test_quoting_before_an_invitation_makes_new_readers_explicit(self):
        talks.say(self.a, self.room, "Earlier", "older", B)
        self.snap()
        before = self.read(self.room)[-1]["replyId"]
        self.send(action="addMember", room=self.room, body="Welcome", target=C)
        talks.say(self.a, self.room, "Later", "later", B)
        self.snap()
        after = self.read(self.room)[-1]["replyId"]
        for parent, readers in ((before, [C]), (after, [])):
            spec = dict(action="say", room=self.room, target=A, body="Reply", parent=parent)
            pending = self.api("preview", spec=spec)
            self.assertEqual(pending["newReaders"], readers)

    def test_replies_cannot_cross_rooms_speakers_or_replaced_sources(self):
        talks.say(self.a, self.room, "For the operator", "first", self.me)
        self.assertEqual(self.snap()["waiting"], [])
        original = self.read(self.room)[-1]
        other = self.send(action="room", to=[A, C], body="Other topic")
        spec = dict(action="say", target=A, room=self.room, body="Reply", parent=original["replyId"])
        for mismatch in [{"target": B}, {"room": other["room"]}, {"action": "direct", "to": [A]}]:
            with self.assertRaises(Problem):
                self.api("preview", spec=spec | mismatch)
        pending = self.api("preview", spec=spec)
        path = mail.box(self.me, "inbox") / (spec["parent"] + ".json")
        mail.atomic_json(path, mail.envelope(path) | {"body": "Replaced"})
        with self.assertRaises(Problem):
            self.api("confirm", key=pending["key"])

    def pause(self, limit):
        data = talks.load(self.room)
        if limit == "time":
            data["until"] = time.time() - 1
        else:
            data["max_turns"] = len(data["turns"])
        mail.atomic_json(talks.path_of(self.room), data)

    def test_a_person_can_resume_a_paused_room_but_no_preview_or_retry_renews_it(self):
        for reason in ("time", "turns"):
            self.pause(reason)
            paused = talks.load(self.room)
            self.restart()
            self.assertNotEqual(talks.status(paused), "open")
            held = self.api("preview", spec=dict(action="say", room=self.room, target=A, body="Continue"))
            self.assertEqual(talks.load(self.room), paused)
            first = self.api("confirm", key=held["key"])["record"]
            after = talks.load(self.room)
            self.assertEqual(talks.status(after), "open")
            self.assertEqual(len(after["turns"]), len(paused["turns"]) + 1)
            self.assertEqual(first["room"], self.room)
            self.api("confirm", key=held["key"])
            self.assertEqual(talks.load(self.room), after)
        self.send(action="close", room=self.room, body="All agreed")
        with self.assertRaises(Problem):
            self.api("preview", spec=dict(action="say", room=self.room, body="No", target=B))
        self.assertEqual(talks.status(talks.load(self.room)), "closed")

    def test_renewable_turn_budget_does_not_truncate_long_room_history(self):
        for i in range(43):
            talks.say(self.peer(self.me), self.room, f"Human {i}", f"next-{i}", A, renew=True)
        view = self.restart()
        self.assertFalse(view["incomplete"])
        self.assertEqual(len(self.read(self.room)), 44)
        self.assertEqual(self.read(self.room)[-1]["body"], "Human 42")
        self.pause("time")
        self.send(action="addMember", room=self.room, target=C, body="Welcome")
        self.assertEqual(len(mail.collect(C)[0]), 1)
        self.assertFalse(self.restart()["incomplete"])

    def test_a_live_room_prevents_reactivating_its_paused_predecessor(self):
        self.pause("time")
        other = self.send(action="room", to=[B, A], body="Focus here")
        with self.assertRaisesRegex(Problem, "already have an open room"):
            self.api("preview", spec=dict(action="say", room=self.room, body="Old", target=B))
        self.assertNotEqual(other["room"], self.room)
        self.assertEqual(talks.status(talks.load(self.room)), "expired")

    def test_an_invitation_reviews_the_existing_room_name(self):
        spec = dict(action="addMember", room=self.room, body="Welcome", target=C)
        held = self.api("preview", spec=spec)
        self.assertEqual(held["title"], self.start["title"])
        path = talks.path_of(self.room)
        mail.atomic_json(path, talks.load(self.room) | {"topic": "A different name"})
        with self.assertRaisesRegex(Problem, "room name changed"):
            self.api("confirm", key=held["key"])
        self.assertEqual(mail.collect(C)[0], [])

    def test_internal_spaces_in_a_room_name_survive_invitations(self):
        title = "Build  plan"
        room = self.send(action="room", to=[A, C], title=title, body="Plan")["room"]
        invite = self.send(action="addMember", room=room, target=B, body="Join us.")
        self.assertEqual(invite["title"], title)
        self.assertEqual(mail.locate(B, invite["stored"][B])["subject"], "[talk] " + title)

    def test_autosave_after_an_invitation_outside_selection(self):
        entry = {"body": "Private draft", "target": A, "audience": [A, B]}
        talks.say(self.a, self.room, "Join", "bring-in", D, invite=True)
        self.assertFalse(any(r["id"] == self.room for r in self.snap()["rooms"]))
        self.api("draft", room=self.room, entry=entry)
        self.assertFalse(self.restart()["drafts"])
        with self.assertRaises(Problem):
            self.api("preview", spec=dict(entry, action="say", room=self.room, form=self.room))
        self.s.configure([A, B, C, D], [], "")
        draft = self.restart()["drafts"][self.room]
        self.assertEqual(draft["body"], entry["body"])
        self.assertEqual(draft["audience"], [A, B])
        self.assertEqual(len(mail.collect(D)[0]), 1)

    def test_title_change_during_confirmation_never_reaches_a_guest(self):
        pending = self.api("preview", spec=dict(action="addMember", room=self.room, body="Welcome", target=C))
        write = talks.say

        def race(*args, **kwargs):
            mail.atomic_json(talks.path_of(self.room), talks.load(self.room) | {"topic": "Private topic"})
            return write(*args, **kwargs)

        with patch.object(talks, "say", race), self.assertRaisesRegex(Problem, "room name changed"):
            self.api("confirm", key=pending["key"])
        self.assertFalse(self.restart()["outbox"])
        self.assertNotIn(C, talks.load(self.room)["members"])
        self.assertEqual(mail.collect(C)[0], [])

    def test_invitation_shares_only_the_new_context(self):
        invitation = dict(action="addMember", room=self.room, body="Test on an empty file.", target=C)
        held = self.api("preview", spec=invitation)
        self.assertEqual(held["to"], [A, B, C])
        self.assertNotIn(C, talks.load(self.room)["members"])
        self.assertEqual(mail.collect(C)[0], [])
        result = self.api("confirm", key=held["key"])["record"]
        self.assertTrue(result["complete"])
        self.assertEqual(len(mail.collect(C)[0]), 1)
        guest = mail.locate(C, result["stored"][C])
        self.assertEqual(guest["kind"], "question")
        self.assertEqual(guest["subject"], "[talk] " + held["title"])
        self.assertNotIn("keyboard", guest["subject"])
        self.assertEqual(guest["body"], invitation["body"])
        self.assertEqual(mail.locate(B, result["stored"][B])["kind"], "message")
        self.assertFalse(self.restart()["incomplete"])
        rows = self.read(self.room)
        self.assertEqual([len(row["receipts"]) for row in rows], [2, 3])
        self.assertEqual(rows[-1]["invited"], C)
        with self.assertRaises(Problem):
            self.api("preview", spec=invitation)
        self.send(action="say", room=self.room, body="Follow-up", target=B)
        self.assertEqual({r["body"] for r in mail.collect(C)[0]}, {invitation["body"], "Follow-up"})

    def test_retry_uses_only_original_members(self):
        spec = dict(action="say", target=A, room=self.room, body="Old secret")
        held = self.api("preview", spec=spec)
        original = Operator.send

        def interrupt(box, member, *args, **kwargs):
            if member == B:
                raise OSError("interrupted")
            return original(box, member, *args, **kwargs)

        with patch.object(Operator, "send", interrupt):
            self.assertFalse(self.api("confirm", key=held["key"])["record"]["complete"])
        talks.say(self.a, self.room, "New participant", "new-participant", C, invite=True)
        self.restart()
        retry = self.send(action="retry", key=held["key"])
        self.assertEqual(set(retry["stored"]), {A, B})
        self.assertEqual([m["body"] for m in mail.collect(C)[0]], ["New participant"])
        self.assertFalse(self.snap()["incomplete"])

    def test_membership_change_between_review_and_commit_preserves_draft(self):
        entry = {"body": "Only for two", "target": B}
        self.api("draft", room=self.room, entry=entry)
        pending = self.api("preview", spec=dict(action="say", room=self.room, form=self.room, **entry))
        write = talks.say

        def race(*args, **kwargs):
            write(self.a, self.room, "Join us", "late", C, invite=True)
            return write(*args, **kwargs)

        with patch.object(talks, "say", race), self.assertRaisesRegex(Problem, "room changed"):
            self.api("confirm", key=pending["key"])
        snapshot = self.restart()
        self.assertFalse(snapshot["outbox"])
        self.assertEqual(snapshot["drafts"][self.room]["body"], entry["body"])
        self.assertEqual([m["body"] for m in mail.collect(C)[0]], ["Join us"])
