import json
from unittest.mock import patch

from harness import MAX_FILE, A, B, C, D, Problem, Workspace, lanes, mail, talks
from outbox import Operator


class SendingTests(Workspace):
    def test_code_indentation_survives_draft_approval_and_sharing(self):
        body = "    first()\n    second()\n"
        form = "direct/" + A
        self.api("draft", room=form, entry={"body": body})
        sent = self.send(action="direct", form=form, to=[A], body=body)
        self.assertEqual(mail.locate(A, sent["stored"][A])["body"], body)
        batch = self.send(action="separate", to=[A, B], body=body)
        reply = self.a.write(self.me, "Both.", "answer", "report", batch["stored"][A])
        shared = self.send(action="share", batch=batch["key"], quotes=[reply])
        self.assertTrue(mail.locate(B, shared["stored"][B])["body"].startswith(body))

    def test_settings_limit_includes_indentation_and_recovers_older_oversized_files(self):
        store = self.s.store
        path = store.project / "settings.json"
        before = path.read_bytes()
        # Enough nested draft metadata for the indentation to exceed 8 KiB.
        drafts = {f"direct/codex:session-{i}": {"body": "a" * 1900, "kind": "message", "to": []} for i in range(1000)}
        prefs = store.prefs | {"drafts": drafts}
        remaining = MAX_FILE - 8193 - len(json.dumps(prefs).encode())
        for draft in drafts.values():
            extra = min(30000, remaining)
            draft["body"] += "a" * extra
            remaining -= extra
            if not remaining:
                break
        self.assertLess(len(json.dumps(prefs).encode()), MAX_FILE - 8192)
        with self.assertRaisesRegex(Problem, "settings are full"):
            store.save(drafts=drafts)
        self.assertEqual(path.read_bytes(), before)
        mail.atomic_json(path, prefs)
        self.assertGreater(path.stat().st_size, MAX_FILE)
        self.restart()
        self.s.store.save(drafts={})
        self.assertEqual(self.restart()["drafts"], {})

    def test_approval_scope_and_dedupe(self):
        spec = {"action": "direct", "to": [A], "body": "--an option\n\nCafé ☕", "kind": "question"}
        before = self.files()
        old = self.api("preview", spec=spec)
        saved = self.api("preview", spec=spec)
        self.assertEqual(before, self.files())
        with self.assertRaises(Problem):
            self.api("confirm", key=old["key"])
        with patch("crossmail.herdr.herdr_call", side_effect=AssertionError):
            r = self.api("confirm", key=saved["key"])
        self.assertTrue(r["record"]["complete"])
        again = self.api("confirm", key=saved["key"])
        self.assertEqual(r["record"], again["record"])
        mid = r["record"]["stored"][A]
        actual = mail.locate(A, mid)
        self.assertEqual(actual["from"], self.me)
        self.assertEqual(actual["meta"]["urgency"], "next-turn")
        self.assertEqual(actual["body"], spec["body"])
        self.assertEqual(len(mail.collect(A)[0]), 1)
        self.assertEqual(len(self.snap()["sent"]), 1)
        self.a.update(mid, "received")
        self.assertEqual(len(self.snap()["sent"]), 1)
        self.a.write(self.me, "Here you go", "reply", "report", mid)
        self.assertEqual(self.snap()["sent"], [])

    def test_writing_that_needs_invisible_marks_arrives_as_written(self):
        body = "\u0645\u06cc\u200c\u0631\u0648\u0645 \u05e9\u05dc\u05d5\u05dd\u200f! \U0001f469\u200d\U0001f4bb"
        sent = self.send(action="direct", to=[A], body=body + "\u202e\U000e0041")
        # Overrides and tag characters can hide text from the person who reads it, so they stay visible.
        self.assertEqual(mail.locate(A, sent["stored"][A])["body"], body + "\ufffd\ufffd")

    def test_first_contact_requires_a_direct_history_not_just_a_directory_entry(self):
        spec = dict(action="direct", to=[A], body="Check these columns.")
        self.assertTrue(self.api("preview", spec=spec)["firstContact"])
        self.send(action="room", to=[A, B], body="Group context")
        self.assertTrue(self.api("preview", spec=spec)["firstContact"])
        self.send(**spec)
        self.restart()
        self.assertFalse(self.api("preview", spec=spec)["firstContact"])

    def test_stale_workspace_and_non_member(self):
        q = self.api("preview", spec={"action": "direct", "to": [A], "body": "One"})
        self.s.configure([B], [], "")
        with self.assertRaises(Problem):
            self.api("confirm", key=q["key"])
        for spec in [
            {"action": "direct", "to": [A]},
            {"action": "room", "to": [B, C], "title": "Private"},
            {"action": "direct", "to": [B], "urgency": "now"},
            {"action": "direct", "to": [D]},
        ]:
            with self.assertRaises(Problem):
                self.api("preview", spec={**spec, "body": "Outside selection"})
        self.assertFalse(list(self.root.rglob("*.json")))

    def test_separate_only_precise_replies_and_exact_selected_copy(self):
        r = self.send(action="separate", to=[A, B, C], body="Pick a color.")
        another = self.send(action="separate", to=[A, B, C], body="Pick a color.")
        self.a.write(self.me, "Wrong round", "old", "report", another["stored"][A])
        self.b.write(self.me, "Wrong sender", "wrong", "report", r["stored"][A])
        self.b.write(self.me, "Very private", "other", "report", r["stored"][B])
        chosen = self.a.write(self.me, "Violet\n\nwith blue", "correct", "report", r["stored"][A])
        self.restart()
        batch = self.api("compare", key=r["key"])
        self.assertEqual([len(row["answers"]) for row in batch["rows"]], [1, 1, 0])
        self.assertEqual(batch["rows"][0]["answers"][0]["id"], chosen)
        shared = self.send(action="share", batch=r["key"], quotes=[chosen])
        self.assertTrue(shared["title"].startswith("Roundtable · "))
        self.assertNotIn("Pick a color", shared["title"])
        self.assertEqual(shared["to"], [A, B, C])
        for i, member in enumerate(shared["to"]):
            copy = mail.locate(member, shared["stored"][member])
            self.assertIn("Violet", copy["body"])
            self.assertNotIn("private", copy["body"])
            self.assertNotIn("Wrong", copy["body"])
            self.assertEqual(copy["meta"]["urgency"], "fyi" if i else "next-turn")
        self.assertEqual(self.restart()["batches"][0]["answered"] + self.snap()["batches"][1]["answered"], 3)
        self.assertEqual(self.api("compare", key=r["key"])["table"], shared["room"])
        with self.assertRaises(Problem):
            self.api("preview", spec={"action": "share", "batch": r["key"], "quotes": [chosen]})
        self.s.configure([A, B], [], "")
        self.assertEqual(self.snap()["batches"], [])
        with self.assertRaises(Problem):
            self.api("compare", key=r["key"])

    def test_changed_quote_stops_share(self):
        r = self.send(action="separate", to=[A, B], body="Which one?")
        chosen = self.a.write(self.me, "Safe", "a", "report", r["stored"][A])
        self.snap()
        t = self.api("preview", spec={"action": "share", "batch": r["key"], "quotes": [chosen]})
        path = mail.box(self.me, "inbox") / (chosen + ".json")
        mail.atomic_json(path, mail.envelope(path) | {"body": "Changed"})
        with self.assertRaises(Problem):
            self.api("confirm", key=t["key"])
        self.assertFalse(talks.path_of(t["room"]).exists())

    def test_recover_after_loss_of_power_between_writes(self):
        r = self.api("preview", spec={"action": "separate", "to": [A, B, C], "body": "Ready?"})
        first = Operator.send

        def crash(sender, member, *args, **kwargs):
            if member == B:
                raise OSError("disk full")
            return first(sender, member, *args, **kwargs)

        initial_save = self.s.outbox.save

        def interrupted(record):
            if record.get("stored"):
                raise OSError("private store lost")
            return initial_save(record)

        with (
            patch.object(Operator, "send", crash),
            patch.object(self.s.outbox, "save", interrupted),
        ):
            staged = self.api("confirm", key=r["key"])
            self.assertFalse(staged["record"]["complete"])
            self.assertEqual(staged["snapshot"]["outbox"][0]["stored"], [A])
        original = next(iter(mail.box(A, "inbox").glob("*.json"))).stem
        self.a.update(original, "received")
        view = self.restart()
        self.assertEqual(view["outbox"][0]["stored"], [A])
        self.assertEqual(self.snap()["batches"], [])
        self.assertEqual(mail.collect(B)[0], [])
        retry = self.send(action="retry", key=r["key"])
        self.assertEqual(retry["stored"][A], original)
        self.assertEqual(mail.state(mail.locate(A, original)), "received")
        self.assertEqual(self.restart()["outbox"], [])
        for addr in (A, B, C):
            self.assertEqual(len(mail.collect(addr)[0]), 1)

    def test_partial_room_then_repair(self):
        r = self.api("preview", spec={"action": "room", "to": [A, B], "title": "Review", "body": "Plan?"})
        first = Operator.send

        def crash(sender, member, *args, **kwargs):
            if member == B:
                raise OSError("disk full")
            return first(sender, member, *args, **kwargs)

        with patch.object(Operator, "send", crash):
            response = self.api("confirm", key=r["key"])
        self.assertFalse(response["record"]["complete"])
        self.assertTrue(self.snap()["incomplete"])
        self.assertEqual(self.restart()["outbox"][0]["stored"], [A])
        retry = self.send(action="retry", key=r["key"])
        self.assertEqual(len(self.read(retry["room"])), 1)
        self.assertFalse(self.snap()["incomplete"])
        self.assertFalse(self.snap()["outbox"])
        self.assertEqual(len(mail.collect(A)[0]), 1)
        self.assertEqual(len(mail.collect(B)[0]), 1)

    def test_room_takes_turns_then_closes(self):
        r = self.send(action="room", to=[A, B], title="Review", body="Plan?")
        talks.say(self.a, r["room"], "One change", "turn", self.me)
        self.assertEqual(self.snap()["waiting"], [])
        self.send(action="say", room=r["room"], target=B, body="Agreed?")
        self.assertEqual(self.snap()["waiting"], [])
        self.send(action="close", room=r["room"], body="Ready.")
        messages = self.read(r["room"])
        self.assertTrue(messages[-1]["closing"])
        self.assertEqual(len(messages), 4)
        self.assertEqual(len(messages[2]["receipts"]), 2)
        with self.assertRaises(Problem):
            self.api("preview", spec={"action": "say", "room": r["room"], "target": B, "body": "Anything else?"})

    def test_lane_invite_and_passive_mail(self):
        self.send(action="createLane", slug="ios-work")
        self.send(action="invite", room="lane:ios-work", to=[B])
        self.assertIsNone(lanes.load_manifest("ios-work")["owner"])
        self.send(action="lane", room="lane:ios-work", body="One thing", kind="dispatch")
        self.assertEqual(self.restart()["lanes"][0]["pending"], 1)
        self.assertEqual(self.read("lane:ios-work")[0]["to"], "lane:ios-work")

    def test_concurrent_lane_creation_has_no_permanent_retry(self):
        record = self.api("preview", spec={"action": "createLane", "slug": "ios-work"})
        lanes.create_lane("ios-work", A, own=True)
        with self.assertRaisesRegex(Problem, "already exists"):
            self.api("confirm", key=record["key"])
        self.assertFalse(self.restart()["outbox"])
        self.assertEqual(lanes.load_manifest("ios-work")["owner"], A)

    def test_recover_staged_lane_creation_after_restart(self):
        for slug, mine in (("ios-work", True), ("new-work", False)):
            record = self.api("preview", spec={"action": "createLane", "slug": slug})
            self.s.outbox.save(record)
            lanes.create_lane(slug, self.me if mine else A, request_id=record["key"])
            self.assertEqual(len(self.restart()["outbox"]), 1)
            if mine:
                self.send(action="retry", key=record["key"])
            else:
                with self.assertRaisesRegex(Problem, "already exists"):
                    self.send(action="retry", key=record["key"])
            snapshot = self.restart()
            self.assertFalse(snapshot["outbox"])
            self.assertEqual([lane["slug"] for lane in snapshot["lanes"]], ["ios-work"])

    def test_drafts_and_names_are_local(self):
        rid = "direct/" + A
        before = self.files()
        self.api("draft", room=rid, entry={"body": "Unfinished\nline"})
        self.api("profile", address=A, alias="Architect", look=3)
        snap = self.restart()
        self.assertEqual(snap["drafts"][rid]["body"], "Unfinished\nline")
        self.assertEqual(snap["sessions"][0]["name"], "Architect")
        self.assertEqual(snap["sessions"][0]["look"], 3)
        self.assertEqual(before, self.files())
        self.s.configure([B], [], "")
        self.assertFalse(self.snap()["drafts"])

    def test_reject_symbolic_links(self):
        path = mail.box(B, "inbox")
        path.parent.mkdir()
        elsewhere = self.home / "elsewhere"
        elsewhere.mkdir()
        path.symlink_to(elsewhere)
        draft = self.api("preview", spec={"action": "direct", "to": [B], "body": "One"})
        r = self.api("confirm", key=draft["key"])["record"]
        self.assertFalse(r["complete"])
        self.assertFalse(list(elsewhere.iterdir()))

    def test_crlf_reply_with_blank_lines_and_metadata(self):
        r = self.send(action="separate", to=[A, B], body="Choose.")
        self.assertEqual(mail.locate(A, r["stored"][A])["meta"]["display"]["role"], "operator")
        chosen = self.a.write(self.me, "Violet\r\nBlue\r\n\r\n", "colors", "report", r["stored"][A])
        self.snap()
        shared = self.send(action="share", batch=r["key"], quotes=[chosen])
        actual = mail.locate(A, shared["stored"][A])
        self.assertIn("> Violet\n> Blue", actual["body"])
        self.assertNotIn("�", actual["body"])

    def test_only_operator_receipt_by_explicit_confirm(self):
        mid = self.a.write(self.me, "Confirm receipt", "receipt", "question")
        self.b.write(A, "Agent mail", "other")
        view = self.snap()
        other = next(item for item in view["activity"] if item["to"] != self.me)
        with self.assertRaises(Problem):
            self.api("preview", spec={"action": "receipt", "message": other["key"]})
        r = self.api("preview", spec={"action": "receipt", "message": view["waiting"][0]["key"]})
        self.assertEqual(mail.state(mail.locate(self.me, mid)), "pending")
        self.api("confirm", key=r["key"])
        self.assertEqual(mail.state(mail.locate(self.me, mid)), "received")
        self.assertEqual(len(self.snap()["waiting"]), 1)
        self.assertEqual(len(mail.collect(A)[0]), 1)

    def test_omitted_recipients_and_groups_have_private_indicator(self):
        self.s.configure([A], [], "")
        self.b.write(self.me, "Out of scope", "outsider")
        talks.open_talk(self.a, [self.me, C], "Private", "Room secret", "private-room")
        view = self.snap()
        self.assertEqual(view["outside"], 2)
        self.assertEqual(view["activity"], [])
        self.assertEqual(view["waiting"], [])
        self.assertEqual(set(self.api("catalog")["outside"]), {B, C})
        self.s.configure([A, B, C], [], "")
        self.assertEqual(self.snap()["outside"], 0)
        self.assertEqual(len(self.snap()["activity"]), 2)

    def test_private_form_recovers_and_disappears_only_after_staging(self):
        form = "new/"
        entry = {
            "body": "One at a time",
            "to": [B, A],
            "separate": True,
            "urgency": "fyi",
            "kind": "question",
        }
        self.api("draft", room=form, entry=entry)
        self.s.configure([A, C], [], "")
        self.assertNotIn(form, self.snap()["drafts"])
        self.s.configure([C, A, B], [], "")
        draft = self.restart()["drafts"][form]
        self.assertTrue(draft["separate"])
        self.assertEqual(draft["to"], [B, A])
        spec = {"form": form, "action": "separate", "to": [B, A], "body": entry["body"], "urgency": "fyi"}
        record = self.api("preview", spec=spec)
        self.api("cancel")
        self.assertEqual(self.snap()["drafts"][form], draft)
        record = self.api("preview", spec=spec)
        with patch.object(self.s.outbox, "save", side_effect=OSError), self.assertRaises(OSError):
            self.api("confirm", key=record["key"])
        self.assertEqual(self.restart()["drafts"][form], draft)
        self.assertEqual(mail.collect(A)[0], [])
        self.send(**spec)
        self.assertNotIn(form, self.restart()["drafts"])
        self.assertEqual(len(mail.collect(B)[0]), 1)

    def test_retry_cannot_clear_a_new_draft(self):
        form = "direct/" + A
        body = "An operator message"
        self.api("draft", room=form, entry={"body": body, "kind": "dispatch"})
        record = self.api(
            "preview", spec={"form": form, "action": "direct", "to": [A], "body": body, "kind": "dispatch"}
        )
        with patch.object(Operator, "send", side_effect=OSError):
            failed = self.api("confirm", key=record["key"])
        self.assertFalse(failed["record"]["complete"])
        self.assertNotIn(form, failed["snapshot"]["drafts"])
        self.api("draft", room=form, entry={"body": "New draft"})
        self.restart()
        self.send(action="retry", key=record["key"])
        self.assertEqual(self.restart()["drafts"][form]["body"], "New draft")

    def test_shared_presentation_only_displays_verified_quotes(self):
        req = self.send(action="separate", to=[A, B, C], body="Does it fit?")
        reply = self.b.write(self.me, "Fits perfectly", "answer1", "report", req["stored"][B])
        self.a.write(self.me, "Keep to myself", "answer2", "report", req["stored"][A])
        spec = {"action": "share", "batch": req["key"], "quotes": [reply], "target": C, "title": "Size"}
        with self.assertRaises(Problem):
            self.api("preview", spec=spec | {"target": D})
        draft = self.api("preview", spec=spec)
        self.assertEqual(
            draft["parts"], {"question": "Does it fit?", "quotes": [{"from": B, "body": "Fits perfectly"}]}
        )
        self.assertNotIn("Keep to myself", str(draft))
        shared = self.api("confirm", key=draft["key"])["record"]
        self.assertEqual(shared["to"], [C, A, B])
        snapshot = self.restart()
        last = next(room["last"] for room in snapshot["rooms"] if room["id"] == shared["room"])
        self.assertEqual(last["preview"], "Does it fit?")
        self.assertEqual(next(m["preview"] for m in snapshot["activity"] if m["key"] == last["key"]), "Does it fit?")
        shown = self.read(shared["room"])[0]
        self.assertEqual(shown["parts"], draft["parts"])
        self.assertEqual(shown["target"], C)
        self.assertNotIn("Keep to myself", str(shown))
        path = mail.box(self.me, "inbox") / (reply + ".json")
        mail.atomic_json(path, mail.envelope(path) | {"body": "Changed later"})
        self.snap()
        exact = self.read(shared["room"])[0]
        self.assertIsNone(exact["parts"])
        self.assertEqual(exact["body"], draft["body"])

    def test_closed_between_review_and_confirm_preserves_draft(self):
        room = self.send(action="room", to=[A, B], title="Planning", body="Meet?")["room"]
        self.api("draft", room=room, entry={"body": "My unsent message", "target": A})
        record = self.api(
            "preview",
            spec={"form": room, "action": "say", "room": room, "body": "My unsent message", "target": A},
        )
        talks.close(self.b, room, "Done", "done")
        with self.assertRaises(Problem):
            self.api("confirm", key=record["key"])
        snap = self.restart()
        self.assertFalse(snap["outbox"])
        self.assertEqual(snap["drafts"][room]["body"], "My unsent message")
        self.assertEqual(len(self.read(room)), 2)

    def test_closed_after_preflight_before_write(self):
        room = self.send(action="room", to=[A, B], title="Planning", body="Meet?")["room"]
        self.api("draft", room=room, entry={"body": "Missed my turn", "target": A})
        record = self.api(
            "preview",
            spec={"form": room, "action": "say", "room": room, "body": "Missed my turn", "target": A},
        )
        say = talks.say

        def closed(*args, **kwargs):
            talks.close(self.b, room, "Already decided", "done")
            return say(*args, **kwargs)

        with patch.object(talks, "say", closed), self.assertRaises(Problem):
            self.api("confirm", key=record["key"])
        snap = self.restart()
        self.assertEqual(snap["drafts"][room]["body"], "Missed my turn")
        self.assertFalse(snap["outbox"])

    def test_repair_existing_turn_after_room_closed(self):
        room = self.send(action="room", to=[A, B], title="Planning", body="Ready?")["room"]
        saved = self.api("preview", spec={"action": "say", "room": room, "body": "Repair", "target": A})
        send = Operator.send

        def fail_second(sender, member, *args, **kwargs):
            if member == B:
                raise OSError("busy")
            return send(sender, member, *args, **kwargs)

        with patch.object(Operator, "send", fail_second):
            self.assertFalse(self.api("confirm", key=saved["key"])["record"]["complete"])
        talks.close(self.b, room, "Done", "done")
        self.restart()
        repaired = self.send(action="retry", key=saved["key"])
        self.assertTrue(repaired["ended"])
        self.assertEqual(len(self.read(room)), 3)
        self.assertEqual(self.read(room)[1]["body"], "Repair")
        self.assertEqual(len(self.read(room)[1]["receipts"]), 2)

    def test_lost_final_store_clears_only_confirmed_editor(self):
        form = "direct/" + A
        spec = {"action": "direct", "form": form, "to": [A], "body": "Stored once."}
        self.api("draft", room=form, entry={"body": spec["body"]})
        record = self.api("preview", spec=spec)
        first_save = self.s.outbox.save

        def fail_final(row):
            if row["complete"]:
                raise OSError("device unavailable")
            first_save(row)

        with patch.object(self.s.outbox, "save", fail_final):
            result = self.api("confirm", key=record["key"])
        self.assertFalse(result["record"]["complete"])
        self.assertNotIn(form, result["snapshot"]["drafts"])
        self.assertEqual(result["snapshot"]["outbox"][0]["stored"], [A])
        self.assertNotIn(form, self.restart()["drafts"])
        self.send(action="retry", key=record["key"])
        self.assertEqual(len(mail.collect(A)[0]), 1)

    def test_staged_draft_not_exposed_as_new_even_if_preferences_fail(self):
        form = "direct/" + A
        spec = {"action": "direct", "form": form, "to": [A], "body": "Already approved"}
        self.api("draft", room=form, entry={"body": spec["body"]})
        preview = self.api("preview", spec=spec)
        with patch.object(self.s.store, "save", side_effect=OSError("full")):
            result = self.api("confirm", key=preview["key"])
        self.assertFalse(result["record"]["complete"])
        self.assertNotIn(form, self.restart()["drafts"])
        self.assertEqual(mail.collect(A)[0], [])
        with self.assertRaisesRegex(Problem, "already in the outbox"):
            self.api("preview", spec=spec)
        self.send(action="retry", key=preview["key"])
        self.assertEqual(len(mail.collect(A)[0]), 1)
        self.assertNotIn(form, self.restart()["drafts"])
