import subprocess
from unittest.mock import patch

from harness import (
    MAX_FILE,
    A,
    B,
    C,
    D,
    E,
    Problem,
    Workspace,
    exact,
    lanes,
    mail,
    talks,
)
from presence import Observer


class ObservationTests(Workspace):
    def test_observe_has_no_side_effects_even_under_lock(self):
        m = self.a.write(B, "Quick plan", "sample", "dispatch")
        self.b.update(m, "accepted", "in progress")
        before = self.files()
        with (
            mail.locked(timeout=3),
            patch.object(mail, "locked", side_effect=AssertionError),
            patch.object(subprocess, "run", side_effect=AssertionError),
            patch.object(mail, "atomic_json", side_effect=AssertionError),
        ):
            view = self.snap()
            row = view["activity"][0]
            self.assertEqual(row["receipts"][0]["state"], "accepted")
            self.assertTrue(row["attention"])
            self.assertEqual(self.read(row["room"])[0]["body"], "Quick plan")
            self.assertEqual(self.api("search", query="Plan")[0]["id"], m)
            reads = self.s.reader.reads
            for _ in range(50):
                self.assertIsNone(self.api("refresh", version=view["version"]))
            self.assertEqual(self.s.reader.reads, reads)
        self.assertEqual(self.files(), before)

    def test_scope_and_project_isolation(self):
        self.a.write(D, "Outside selection", "no")
        self.peer(E).write(A, "Another project", "no2")
        self.b.write(C, "Visible", "yes")
        view = self.snap()
        self.assertEqual(len(view["activity"]), 1)
        self.assertEqual(self.api("search", query="Outside"), [])
        scope = self.s.scope
        self.s.configure([A], [], "")
        with self.assertRaises(Problem):
            self.s.handle("detail", {"room": view["rooms"][0]["id"], "scope": scope})
        with self.assertRaises(Problem):
            self.read(view["rooms"][0]["id"])
        self.assertEqual(self.snap()["activity"], [])
        self.assertEqual(self.restart()["activity"], [])

    def test_unknown_and_conflict_are_not_idle(self):
        o = Observer(self.s.project, enabled=False)
        self.assertEqual(o.info(A, {})["state"], "unknown")
        o.command = "/fake"
        o.server = "team"
        agent = {
            "agent": "claude",
            "cwd": str(self.s.project),
            "agent_status": "idle",
            "agent_session": {"value": A.split(":")[1], "agent": "claude"},
        }
        with patch.object(o, "query", return_value={"result": {"agents": [agent, agent]}}):
            o.refresh()
        self.assertEqual(o.info(A, {})["state"], "unknown")
        with patch.object(o, "query", side_effect=OSError):
            o.refresh()
        self.assertFalse(o.seen)
        self.assertEqual(o.status, "unavailable")

    def test_archive_overlap_receipt_and_alias(self):
        mid = self.a.write(B, "Proposal", "overlap", "dispatch")
        p = mail.box(B, "inbox") / (mid + ".json")
        obj = mail.envelope(p)
        self.b.update(mid, "accepted")
        self.b.update(mid, "completed", "Report ready")
        mail.atomic_json(p, obj)  # killed after publishing done, before unlink
        self.b.write(A, "Read me", "legacy")
        mail.box(A, "inbox").parent.rename(self.root / ("claude_" + A.split(":")[1]))
        view = self.snap()
        pair = next(r for r in view["rooms"] if r["type"] == "pair")
        self.assertEqual(pair["count"], 2)
        d = next(r for r in self.read(pair["id"]) if r["id"] == mid)
        self.assertEqual(d["receipts"][0]["state"], "completed")
        self.assertEqual([h["state"] for h in d["history"]], ["accepted", "completed"])
        self.assertEqual(d["note"], "Report ready")

    def test_bad_files_do_not_hide_other_rows(self):
        mid = self.a.write(B, "<img src=x> is text", "text")
        folder = mail.box(B, "inbox")
        (folder / "broken.json").write_text("{")
        (folder / "oversize.json").write_text(" " * (MAX_FILE + 10))
        (folder / "invalid.json").symlink_to(folder / (mid + ".json"))
        view = self.snap()
        self.assertTrue(view["incomplete"])
        self.assertEqual(len(view["activity"]), 1)
        self.assertEqual(self.read(view["activity"][0]["room"])[0]["body"], "<img src=x> is text")

    def test_unseen_and_unresolved_are_independent(self):
        mid = self.a.write(self.me, "Approval needed", "question", "question")
        view = self.snap()
        row = view["waiting"][0]
        self.api("seen", room=row["room"], key=row["key"])
        self.assertEqual(self.snap()["rooms"][0]["unread"], 0)
        self.assertEqual(self.restart()["waiting"][0]["id"], mid)
        self.assertEqual(self.api("dismiss", key=row["key"])["waiting"], [])
        self.assertEqual(len(self.api("dismiss", key=row["key"])["waiting"]), 1)
        self.send(action="direct", to=[A], body="Approved", parent=mid)
        self.assertEqual(self.snap()["waiting"], [])
        self.assertEqual(mail.state(mail.locate(self.me, mid)), "pending")

    def test_late_direct_message_in_same_second_survives_refresh_and_restart(self):
        rid = "direct/" + A

        def incoming(mid, second=5):
            mail.atomic_json(
                mail.box(self.me, "inbox") / (mid + ".json"),
                {
                    "id": mid,
                    "to": self.me,
                    "from": A,
                    "subject": mid,
                    "body": mid,
                    "ts": f"2026-10-09T22:00:{second:02d}Z",
                },
            )

        def current(snapshot):
            return next(room for room in snapshot["rooms"] if room["id"] == rid)

        def mark(row):
            return self.api("seen", room=rid, key=row["key"], stamp=row.get("readStamp"))

        incoming("old", 4)
        incoming("y")
        incoming("z")
        self.snap()
        previous = self.read(rid)[-1]
        self.assertTrue(mark(previous))
        self.assertEqual(current(self.restart())["unread"], 0)
        incoming("a")
        before = self.files()
        late = current(self.restart())
        self.assertEqual((late["unread"], late["last"]["id"]), (1, "a"))
        self.assertFalse(mark(previous))
        self.assertEqual(current(self.api("refresh", force=True))["unread"], 1)
        self.assertTrue(mark(self.read(rid)[-1]))
        self.assertEqual(current(self.restart())["unread"], 0)
        self.assertEqual(before, self.files())
        incoming("b")
        self.assertEqual(current(self.snap())["unread"], 1)
        incoming("next", 6)
        self.assertEqual(current(self.snap())["unread"], 2)
        self.assertTrue(mark(self.read(rid)[-1]))
        self.assertEqual(len(self.s.store.prefs["seen"][rid]["ids"]), 1)
        self.assertEqual(current(self.restart())["unread"], 0)

    def test_late_parent_invalidates_the_displayed_page_even_with_same_last_key(self):
        rid = "direct/" + A
        data = {"from": self.me, "to": A, "subject": "Reply", "body": "Yes", "ts": "2026-10-09T22:00:05Z"}
        mail.atomic_json(mail.box(A, "inbox") / "reply.json", dict(data, id="reply", in_reply_to="question"))
        self.snap()
        key = self.read(rid)[-1]["key"]
        self.assertTrue(self.api("seen", room=rid, key=key))
        mail.atomic_json(
            mail.box(self.me, "inbox") / "question.json",
            data | {"from": A, "to": self.me, "id": "question", "body": "Ok?"},
        )
        view = self.snap()["rooms"][0]
        self.assertEqual(view["last"]["key"], key)
        self.assertEqual(view["unread"], 1)
        self.assertFalse(self.api("seen", room=rid, key=key))
        page = self.read(rid)
        self.assertEqual([m["id"] for m in page], ["question", "reply"])
        self.assertTrue(self.api("seen", room=rid, key=key, stamp=page[-1]["readStamp"]))
        self.assertEqual(self.restart()["rooms"][0]["unread"], 0)

    def test_legacy_read_marker_does_not_reopen_history(self):
        with patch.object(mail, "now", return_value="2026-10-09T22:00:05Z"):
            self.a.write(self.me, "First", "one")
            self.a.write(self.me, "Second", "two")
        room = self.snap()["rooms"][0]
        self.s.store.save(seen={room["id"]: room["last"]["key"]})
        self.assertEqual(self.restart()["rooms"][0]["unread"], 0)

    def test_manifest_is_not_proof_of_delivery(self):
        talk = talks.open_talk(self.a, [B, C], "Review", "Please check", "r1")["talk"]
        self.assertEqual(self.snap()["rooms"][0]["count"], 1)
        self.assertEqual(len(self.read(talk)[0]["receipts"]), 2)
        (mail.box(C, "inbox") / (self.a.sent[C] + ".json")).unlink()
        self.assertTrue(self.snap()["incomplete"])
        self.assertEqual(len(self.read(talk)[0]["receipts"]), 1)
        self.s.configure([A, B], [], "")
        self.assertEqual(self.snap()["activity"], [])
        self.assertFalse(any(r["id"] == talk for r in self.snap()["rooms"]))

    def test_long_messages_and_pagination(self):
        p = mail.box(A, "inbox")
        for i in range(85):
            mid = f"r{i:03}"
            mail.atomic_json(
                p / f"{mid}.json",
                {
                    "id": mid,
                    "to": A,
                    "from": B,
                    "body": "a" * (72000 if i < 10 else 20),
                    "subject": "needle" if i == 2 else "Another",
                },
            )
        self.snap()
        hit = self.api("search", query="needle")[0]
        data = self.api("detail", room=hit["room"], around=hit["key"])
        self.assertTrue(data["later"])
        self.assertEqual([m["id"] for m in data["items"]], ["r001", "r002", "r003"])
        self.assertTrue(data["items"][1]["clipped"])
        self.assertTrue(data["earlier"])
        self.assertEqual(self.api("search", query="needle", rooms=[]), [])
        self.assertEqual(len(self.read(hit["room"])), 50)

    def test_drive_replaced_and_invalid_addresses(self):
        with self.assertRaises(ValueError):
            exact("cc:abcd1234")
        with self.assertRaises(Problem):
            self.s.configure(["lane:alpha"], [], "")
        with self.assertRaises(Problem):
            self.s.configure([self.me], [], "")
        self.root.rename(self.root.parent / "old")
        self.root.mkdir()
        with self.assertRaises(Problem):
            self.snap()
        with self.assertRaises(Problem):
            self.restart()

    def test_canonical_lane_claim_precedes_secondary_index(self):
        self.send(action="createLane", slug="mobile")
        msg = self.send(action="lane", room="lane:mobile", body="Please review.", kind="dispatch")
        mid = msg["stored"]["lane:mobile"]
        lanes.take_lane("mobile", B, 1, "Leading the release", request_id="owner")
        with self.assertRaises(RuntimeError):
            lanes.claim_message("mobile", mid, B, request_id="accept", _fail_after_commit=True)
        view = self.snap()
        self.assertEqual(view["lanes"][0]["claimed"], 1)
        self.assertEqual(view["lanes"][0]["pending"], 0)
        self.assertEqual(view["lanes"][0]["owner"], B)
        self.assertEqual(self.read("lane:mobile")[0]["claimedBy"], B)
        lanes.claim_message("mobile", mid, B, request_id="accept")
        lanes.update_claimed_message("mobile", mid, B, "completed", "Looks good")
        self.snap()
        self.assertEqual(self.read("lane:mobile")[0]["receipts"][0]["state"], "completed")

    def test_return_to_replaced_folder_never_inherits_drafts_or_outbox(self):
        self.api("draft", room="direct/" + A, entry={"body": "Project A only"})
        record = self.api("preview", spec={"action": "direct", "to": [A], "body": "Only this folder."})
        self.s.outbox.save(record)
        self.root.rename(self.root.parent / "old")
        self.root.mkdir()
        c = self.s.bind(self.root, mailbox=True)
        self.assertFalse(c["selected"])
        snap = self.s.configure([A], [], "")
        self.assertFalse(snap["drafts"])
        self.assertEqual(snap["outbox"], [])
        with self.assertRaises(Problem):
            self.api("preview", spec={"action": "retry", "key": record["key"]})

    def test_search_in_context_and_preview_by_scope(self):
        for i in range(5):
            self.a.write(self.me, "Context text " + str(i), str(i), subject="Topic")
        self.a.write(B, "Invisible" * 500, "ignored", subject="Word")
        self.s.configure([A], [], "")
        view = self.snap()
        self.assertTrue(all("Context text" in m["preview"] for m in view["activity"]))
        hit = view["activity"][-3]
        detail = self.api("detail", room=hit["room"], around=hit["key"])
        self.assertEqual(len(detail["items"]), 5)
        self.assertFalse(detail["earlier"] or detail["later"])
        self.assertEqual(self.api("search", query="Invisible"), [])
        self.assertEqual(len(self.api("search", query="text", rooms=[hit["room"]])), 5)

    def test_idle_workspace_skips_unchanged_payload_for_every_tick(self):
        self.a.write(self.me, "Simple sample", "nochange")
        view = self.snap()
        before = self.files()
        scans = self.s.reader.reads
        for i in range(6):
            self.s.last_seen = 0
            self.assertIsNone(self.api("refresh", version=view["version"]))
        self.assertEqual(self.s.reader.reads, scans)
        self.assertEqual(self.files(), before)

    def test_bad_saved_selection_cannot_replace_current_project(self):
        active = self.s.scope
        folder = self.home / "Other"
        root = folder / ".agents" / "mail"
        root.mkdir(parents=True)
        from core import digest

        prefs = self.home / "settings" / digest(str(root), str(root.stat().st_ino)) / "settings.json"
        mail.atomic_json(prefs, {"selected": ["cc:ab90ab90"], "lanes": [], "server": ""})
        with self.assertRaises(Problem):
            self.s.bind(folder)
        self.assertEqual(active, self.s.scope)
        self.assertEqual(mail.root(), self.root)
        self.assertEqual(self.snap()["project"], "Lighthouse")
        self.assertEqual(self.restart()["project"], "Lighthouse")

    def test_saved_off_skips_presence_probe_until_workspace_picker(self):
        with patch.object(Observer, "servers") as scan:
            s = self.restart()
            scan.assert_not_called()
            self.api("catalog")
            scan.assert_called_once()
        self.assertEqual(s["observer"], "off")

    def test_replies_at_same_instant_follow_their_parent_and_notes_have_one_member(self):
        for mid, source, dest, reply in [
            ("a", B, A, "z"),
            ("z", A, B, None),
            ("self", A, A, None),
            ("cycle1", A, B, "cycle2"),
            ("cycle2", B, A, "cycle1"),
            ("test-self", self.me, self.me, None),
        ]:
            mail.atomic_json(
                mail.box(dest, "inbox") / (mid + ".json"),
                {
                    "id": mid,
                    "from": source,
                    "to": dest,
                    "body": "Recorded",
                    "ts": "2026-10-09T22:00:00Z",
                    "in_reply_to": reply,
                    "subject": "Same second",
                },
            )
        rooms = self.snap()["rooms"]
        notes = next(r for r in rooms if r["type"] == "pair" and len(r["members"]) == 1)
        self.assertEqual(notes["members"], [A])
        shared = next(r for r in rooms if r["type"] == "pair" and r["id"] != notes["id"])
        ids = [m["id"] for m in self.read(shared["id"])]
        self.assertEqual(len(ids), 4)
        self.assertLess(ids.index("z"), ids.index("a"))
        self.assertNotIn("direct/" + self.me, {r["id"] for r in rooms})

    def test_long_body_forward_scoped_and_pinned_to_original(self):
        directory = mail.box(A, "inbox")
        body = "é" * 63999 + "\r\n" + "💡" * 64100
        for i in range(83):
            mid = f"long{i:03}"
            mail.atomic_json(
                directory / (mid + ".json"),
                {"id": mid, "from": B, "to": A, "body": body if i == 0 else "End", "subject": "Search"},
            )
        view = self.snap()
        room = next(r for r in view["rooms"] if r["type"] == "pair")
        found = self.api("search", query="💡")[0]
        window = self.api("detail", room=room["id"], around=found["key"])
        first, edge = window["items"][0], window["items"][-1]
        args = {"room": room["id"], "key": first["key"], "stamp": first["bodyStamp"]}
        self.assertEqual(first["body"], "é" * 63999 + "\n")
        self.assertEqual(self.api("body", offset=64000, **args)["body"], "💡" * 64000)
        self.assertEqual(self.api("body", offset=128000, **args)["body"], "💡" * 100)
        for changes in [{"room": "direct/" + A}, {"stamp": "old"}, {"offset": -1}, {"offset": 7}]:
            with self.assertRaises(Problem):
                self.api("body", **({"offset": 0} | args | changes))
        page = self.api("detail", room=room["id"], after=edge["key"])
        self.assertEqual(page["items"][0]["id"], f"long{len(window['items']):03}")
        self.assertFalse(page["later"])
        self.assertTrue(page["earlier"])
        with self.assertRaises(Problem):
            self.api("detail", room=room["id"], before=first["key"], after=edge["key"])
        mail.atomic_json(
            directory / "long000.json",
            {"id": "long000", "from": B, "to": A, "body": "Other", "subject": "Changed"},
        )
        self.snap()
        with self.assertRaisesRegex(Problem, "changed"):
            self.api("body", offset=0, **args)

    def test_original_preview_pinned_to_direction_scope_and_unchanged_draft(self):
        mid = self.a.write(self.me, "Question for Studio", "confirm")
        self.b.write(self.me, "Different", "another")
        room = "direct/" + A
        self.api("draft", room=room, entry={"body": "Yes", "parent": mid})
        other = "direct/" + B
        self.api("draft", room=other, entry={"body": "Oops", "parent": mid})
        view = self.restart()
        self.assertEqual(view["drafts"][room]["parentPreview"], "Question for Studio")
        self.assertNotIn("parentPreview", view["drafts"][other])
        self.assertNotIn("parentPreview", self.s.store.prefs["drafts"][room])
        self.send(action="direct", form=room, to=[A], body="Yes", parent=mid)
        row = self.read(room)[-1]
        self.assertEqual(row["parentKey"], self.me + "/" + mid)
        self.assertEqual(row["parentPreview"], "Question for Studio")
        self.assertNotIn(room, self.restart()["drafts"])

    def test_preferred_presence_offline_at_open_or_lost_reconnects_only_same_space(self):
        o = self.s.observer
        o.command = "/fake"
        available = {"sessions": [{"name": "other", "running": True}]}
        agent = {
            "agent": "claude",
            "cwd": str(self.s.project),
            "agent_status": "working",
            "agent_session": {"value": A.split(":")[1], "agent": "claude"},
        }

        def query(*args):
            if args[0] == "session":
                return available
            self.assertEqual(args, ("--session", "team", "agent", "list"))
            return {"result": {"agents": [agent]}}

        with patch.object(o, "query", side_effect=query):
            o.servers("team")
            self.assertEqual(self.s.catalog()["server"], "team")
            self.assertEqual(self.api("refresh", force=True)["observer"], "unavailable")
            self.assertFalse(o.seen)
            available["sessions"].append({"name": "team", "running": True})
            view = self.api("refresh", force=True)
            self.assertEqual(view["observer"], "connected")
            self.assertEqual(view["sessions"][0]["state"], "working")
            with patch.object(o, "query", side_effect=OSError):
                self.assertEqual(self.api("refresh", force=True)["observer"], "unavailable")
            self.assertEqual(self.api("refresh", force=True)["observer"], "connected")
            self.s.configure([A], [], "")
        with patch.object(o, "query", side_effect=AssertionError):
            self.assertEqual(self.api("refresh", force=True)["observer"], "off")

    def test_suggest_without_touching_disk_until_the_project_is_chosen(self):
        self.s.store.remember(self.s.project, self.s.root, False)
        with patch.object(self.s, "bind", side_effect=AssertionError):
            for request in ({}, {"interactive": False}, {"interactive": True}):
                self.assertEqual(self.api("restore", **request), {"suggested": str(self.s.project), "mailbox": False})
        catalog = self.api("open", path=str(self.s.project))
        self.assertEqual(catalog["selected"], [A, B, C])
        self.api("select", selected=[A, B, C], lanes=[])
        with patch("service.directory_addresses", side_effect=AssertionError):
            view = self.api("restore", interactive=True)["snapshot"]
        self.assertEqual(len(view["sessions"]), 3)

    def test_only_changed_boxes_reload_and_full_read_stays_authoritative(self):
        mid = self.a.write(B, "First", "dispatch", "dispatch")
        self.b.write(C, "Keep this available", "sample")
        self.snap()
        self.b.update(mid, "accepted")
        with patch.object(mail, "envelope", wraps=mail.envelope) as load:
            v = self.snap()
        self.assertEqual([c.args[0].parent for c in load.call_args_list], [mail.box(B, "done")])
        self.assertEqual(next(r for r in v["activity"] if r["id"] == mid)["receipts"][0]["state"], "accepted")
        self.b.update(mid, "completed", "Export checked")
        self.assertEqual(
            next(r for r in self.snap()["activity"] if r["id"] == mid)["receipts"][0]["state"], "completed"
        )
        p = mail.box(B, "done") / (mid + ".json")
        p.write_text(p.read_text().replace("First", "Final"))
        with patch.object(mail, "envelope", wraps=mail.envelope) as load:
            self.api("preview", spec={"action": "direct", "to": [C], "body": "New draft"})
        self.assertIn(p, [c.args[0] for c in load.call_args_list])
        self.assertEqual(len(self.api("search", query="Final")), 1)
        p.unlink()
        self.assertEqual(len(self.snap()["activity"]), 1)
        self.assertFalse(self.api("search", query="Final"))
        self.s.configure([A, B], [], "")
        self.assertEqual(self.snap()["activity"], [])

    def test_growth_in_first_box_rechecks_limits_across_unchanged_boxes(self):
        self.b.write(A, "Note A", "one")
        self.a.write(B, "Note B", "two")
        self.assertEqual(len(self.snap()["activity"]), 2)
        self.c.write(A, "Note C", "third")
        with patch("reader.MAX_MESSAGES", 2):
            view = self.snap()
            self.assertTrue(view["incomplete"])
            self.assertEqual(len(view["activity"]), 2)
            self.assertEqual([r["to"] for r in view["activity"]], [A, A])
        self.assertEqual(len(self.api("refresh", force=True)["activity"]), 3)

    def test_failed_selection_keeps_scope_and_previous_saved_view(self):
        from core import Store
        from reader import Reader

        old = self.s.scope
        for target, method in [(Store, "remember"), (Reader, "scan"), (Store, "save")]:
            with patch.object(target, method, side_effect=OSError), self.assertRaises(OSError):
                self.s.configure([B], [], "")
            self.assertEqual(self.s.scope, old)
            self.assertEqual([r["address"] for r in self.snap()["sessions"]], [A, B, C])
        self.assertEqual([r["address"] for r in self.restart()["sessions"]], [A, B, C])

    def test_pair_requests_are_observations_not_personal_notifications(self):
        task = self.a.write(B, "Explore compatibility", "task", "dispatch", thread="CSV")
        question = self.b.write(A, "Should I check quoting?", "check", "question", thread="CSV")
        self.a.update(question)
        self.b.update(task, "accepted")
        self.b.write(A, "Testing now", "report", "report", parent=task, thread="Other")
        self.c.write(B, "Not the answer", "unrelated", "report", parent=question)
        self.a.write(A, "My reminder", "self", "question")
        before = self.files()
        data = self.snap()
        self.assertEqual(data["waitingCount"] + data["sentCount"], 0)
        self.assertEqual(2, data["delegatedCount"])
        self.assertEqual({task, question}, {r["id"] for r in data["delegated"]})
        self.assertEqual(before, self.files())
        self.a.write(B, "Yes", "answer", "report", parent=question, thread="Other")
        self.assertEqual([task], [r["id"] for r in self.snap()["delegated"]])
        self.b.update(task, "completed", "Verified")
        self.assertEqual(0, self.snap()["delegatedCount"])

    def test_filtered_pair_pagination_uses_whole_history_and_exact_labels(self):
        p = mail.box(A, "inbox")
        for i in range(130):
            mid = f"r{i:03}"
            mail.atomic_json(
                p / f"{mid}.json",
                {
                    "id": mid,
                    "to": A,
                    "from": B,
                    "body": str(i),
                    "subject": "Filter check",
                    "thread": "Quoted  cities" if i % 2 else "Quoted cities",
                },
            )
        self.a.write(B, "Notes", "note")
        view = self.snap()
        room = next(r["id"] for r in view["rooms"] if r["type"] == "pair")
        untouched = self.files()
        topics = self.api("detail", room=room)["topics"]
        self.assertEqual(sorted(t["count"] for t in topics), [1, 65, 65])
        self.assertEqual(len({t["label"] for t in topics}), 3)
        key = next(t["key"] for t in topics if t["count"] == 65)
        last = self.api("detail", room=room, topic=key)
        self.assertTrue(last["earlier"])
        older = self.api("detail", room=room, topic=key, before=last["items"][0]["key"])
        self.assertEqual(len(last["items"] + older["items"]), 65)
        self.assertEqual(len({int(m["body"]) % 2 for m in last["items"] + older["items"]}), 1)
        self.assertEqual(last["items"][-1]["key"], older["latest"])
        with self.assertRaises(Problem):
            self.api("detail", room=room, topic="unknown")
        with self.assertRaises(Problem):
            self.api("detail", room="direct/" + A, topic=key)
        self.assertEqual(untouched, self.files())
