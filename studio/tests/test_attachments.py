"""Attachments belong to one workspace, one saved draft and a confirmed audience."""

import json
import os
from pathlib import Path
from unittest.mock import patch

from harness import A, B, C, Problem, Workspace, mail, talks
from outbox import Operator

import attachments


class AttachmentTests(Workspace):
    def setUp(self):
        super().setUp()
        self.photo = self.home / "Café screenshot 🔬.PNG"
        self.photo.write_bytes(b"original")
        self.video = self.home / "clip.mov"
        self.video.write_bytes(b"video" * 55000)

    def stage(self, *files):
        return self.api("stageFiles", paths=[str(p) for p in files or [self.photo]])

    def test_file_only_draft_persists_without_sharing_then_discards(self):
        old = self.files()
        files = self.stage(self.photo, self.video)
        form = "direct/" + A
        self.api("draft", room=form, entry={"files": files, "body": ""})
        self.assertEqual(self.restart()["drafts"][form]["files"], files)
        self.assertEqual(self.files(), old)
        local = Path(self.api("filePreview", file=files[0]))
        self.assertEqual(local.read_bytes(), b"original")
        self.assertEqual(local.stat().st_mode & 0o777, 0o600)
        self.api("draft", room=form, entry=None)
        self.assertFalse(local.exists())
        self.assertEqual(self.files(), old)
        self.assertEqual(self.restart()["drafts"], {})

    def test_send_original_snapshot_and_never_reopen_the_picked_source(self):
        files = self.stage(self.photo, self.video)
        self.photo.write_bytes(b"later")
        self.video.unlink()
        spec = dict(action="direct", to=[A], body="", files=files, form="direct/" + A)
        self.api("draft", room=spec["form"], entry={"files": files})
        preview = self.api("preview", spec=spec)
        self.assertFalse((self.root / attachments.FOLDER).exists())
        self.assertNotIn(str(self.home), json.dumps(preview))
        result = self.api("confirm", key=preview["key"])["record"]
        raw = mail.locate(A, result["stored"][A])
        self.assertEqual(len(raw["refs"]), 2)
        self.assertTrue(raw["body"].endswith(raw["refs"][1]))
        self.assertEqual(Path(raw["refs"][0]).read_bytes(), b"original")
        self.assertEqual(Path(raw["refs"][1]).stat().st_size, 275000)
        self.assertEqual(self.restart()["drafts"], {})
        rendered = self.read(spec["form"])[0]
        self.assertEqual(rendered["files"], files)
        self.assertEqual(rendered["body"], "2 attachments")
        self.assertEqual(self.api("filePreview", file=files[0]), raw["refs"][0])
        self.assertFalse((self.s.store.project / "files" / files[0]["id"] / "asset.png").exists())
        self.assertEqual(len(mail.collect(A)[0]), 1)

    def test_canonical_parent_alias_still_checks_the_leaf(self):
        alias = self.home / "tmp-alias"
        alias.symlink_to(self.home, target_is_directory=True)
        service = type(self.s)(alias / "settings", observe=False)
        service.handle("restore", {})
        files = service.handle("stageFiles", {"paths": [str(self.photo)], "scope": service.scope})
        self.assertEqual(len(files), 1)
        with self.assertRaises(Problem):
            type(self.s)(alias, observe=False)

    def test_invalid_selection_does_not_leave_a_partial_draft(self):
        link = self.home / "shortcut"
        link.symlink_to(self.photo)
        pipe = self.home / "pipe"
        os.mkfifo(pipe)
        for bad in (link, self.home, pipe, self.photo, self.home / "missing"):
            with self.assertRaises(Problem):
                self.stage(self.photo, bad)
            self.assertEqual(list((self.s.store.project / "files").iterdir()), [])
        with self.assertRaises(Problem):
            self.stage(*([self.photo] * 9))
        with patch.object(attachments, "MAX_TOTAL", self.video.stat().st_size), self.assertRaises(Problem):
            self.stage(self.photo, self.video)

    def test_references_cannot_change_between_preview_and_delivery(self):
        item = self.stage()[0]
        draft = {"files": [item], "body": "Review"}
        form = "direct/" + A
        self.api("draft", room=form, entry=draft)
        spec = dict(draft, action="direct", to=[A], form=form)
        for forged in [dict(item, id="../outside"), dict(item, name="secret.pdf"), dict(item, size=99)]:
            with self.assertRaises(Problem):
                self.api("preview", spec=dict(spec, files=[forged]))
        with self.assertRaises(Problem):
            self.api("preview", spec=dict(spec, files=[]))
        preview = self.api("preview", spec=spec)
        local = Path(self.api("filePreview", file=item))
        local.write_bytes(b"modified")
        with self.assertRaises(Problem):
            self.api("confirm", key=preview["key"])
        self.assertFalse(mail.collect(A)[0])
        self.assertEqual(self.restart()["drafts"][form]["files"], [item])
        self.assertEqual(self.snap()["outbox"], [])

    def test_reject_redirected_share_and_metadata_from_another_session(self):
        files = self.stage()
        dest = self.home / "elsewhere"
        dest.mkdir()
        (self.root / attachments.FOLDER).symlink_to(dest, target_is_directory=True)
        with self.assertRaises(Problem):
            self.send(action="direct", to=[A], body="Look", files=files)
        self.assertEqual(list(dest.iterdir()), [])
        self.assertFalse(mail.collect(A)[0])
        mid = self.a.write(self.me, "Fake card", "fake")
        path = mail.box(self.me, "inbox") / (mid + ".json")
        mail.atomic_json(path, mail.envelope(path) | {"meta": {"studio_files": files}, "_studio_files": files})
        self.snap()
        self.assertEqual(self.read("direct/" + A)[0]["files"], [])

    def test_retry_from_outbox_reuses_file_and_exact_recipients(self):
        files = self.stage()
        spec = dict(action="room", to=[A, B], body="One copy", files=files)
        held = self.api("preview", spec=spec)
        original = Operator.send

        def interrupted(box, member, *args, **kwargs):
            if member == B:
                raise OSError()
            return original(box, member, *args, **kwargs)

        with patch.object(Operator, "send", interrupted):
            partial = self.api("confirm", key=held["key"])["record"]
        self.assertFalse(partial["complete"])
        ref = mail.locate(A, partial["stored"][A])["refs"][0]
        talks.say(self.a, partial["room"], "Only new messages", "invitation", C, invite=True)
        self.restart()
        repaired = self.send(action="retry", key=held["key"])
        self.assertEqual(mail.locate(B, repaired["stored"][B])["refs"], [ref])
        self.assertFalse(any(m.get("refs") for m in mail.collect(C)[0]))
        self.assertEqual(len(list((self.root / attachments.FOLDER).rglob("asset.*"))), 1)
        self.assertEqual(len(mail.collect(A)[0]), 1)

    def test_room_timeout_before_first_turn_keeps_private_draft(self):
        room = self.send(action="room", to=[A, B], body="Plan")["room"]
        entry = {"body": "Unsent", "target": A, "files": self.stage()}
        self.api("draft", room=room, entry=entry)
        saved = self.api("preview", spec=dict(entry, action="say", form=room, room=room))
        with (
            patch.object(talks, "say", side_effect=TimeoutError),
            self.assertRaisesRegex(Problem, "Nothing was posted"),
        ):
            self.api("confirm", key=saved["key"])
        talks.close(self.b, room, "Finished", "finish")
        view = self.restart()
        self.assertFalse(view["outbox"])
        self.assertEqual(view["drafts"][room]["body"], entry["body"])
        self.assertTrue(Path(self.api("filePreview", file=entry["files"][0])).is_file())
        self.assertFalse(list((self.root / attachments.FOLDER).rglob("asset.*")))

    def test_closed_room_does_not_lock_away_an_unposted_send(self):
        room = self.send(action="room", to=[A, B], body="Plan")["room"]
        entry = {"body": "Review " * 100, "target": A, "files": self.stage()}
        self.api("draft", room=room, entry=entry)
        saved = self.api("preview", spec=dict(entry, action="say", form=room, room=room))
        # Unable to determine if a turn committed. Only the staged record survives.
        with (
            patch.object(talks, "say", side_effect=TimeoutError),
            patch.object(self.s.outbox, "uncommitted_room_change", return_value=None),
        ):
            self.assertFalse(self.api("confirm", key=saved["key"])["record"]["complete"])
        talks.close(self.b, room, "Finished", "finish")
        self.restart()
        with self.assertRaisesRegex(Problem, "outbox"):
            self.api("preview", spec={"action": "retry", "key": saved["key"]})
        before = self.files()
        recovered = self.api("savedMessage", key=saved["key"])
        self.assertEqual(recovered["body"], entry["body"])
        self.assertEqual(Path(self.api("filePreview", file=recovered["files"][0])).read_bytes(), b"original")
        self.assertEqual(before, self.files())
        self.s.configure([A], [], "")
        with self.assertRaises(Problem):
            self.api("savedMessage", key=saved["key"])

    def test_a_changed_second_file_cannot_leave_the_first_file_in_the_mailbox(self):
        files = self.stage(self.photo, self.video)
        reviewed = self.api("preview", spec=dict(action="direct", to=[A], body="Review", files=files))
        Path(self.api("filePreview", file=files[-1])).write_bytes(b"bad")
        with self.assertRaises(Problem):
            self.api("confirm", key=reviewed["key"])
        self.assertFalse(list((self.root / attachments.FOLDER).rglob("asset.*")))
        self.assertEqual(mail.collect(A)[0], [])

    def test_interrupted_link_resumes_without_an_extra_copy(self):
        files = self.stage()
        ref = Path(attachments.addresses(self.root, files)[0])
        ref.parent.mkdir(parents=True, mode=0o700)
        ref.parent.parent.chmod(0o700)
        ref.write_bytes(self.photo.read_bytes())
        temporary = ref.with_name(".copy-" + files[0]["id"])
        os.link(ref, temporary)
        self.send(action="direct", to=[A], body="Look again", files=files)
        self.assertFalse(temporary.exists())
        self.assertEqual(ref.stat().st_nlink, 1)
        self.assertEqual(len(mail.collect(A)[0]), 1)

    def test_simultaneous_room_creation_preserves_a_file_draft_after_restart(self):
        files = self.stage(self.photo)
        spec = dict(to=[A, B], body="Only after review", files=files)
        self.api("draft", room="new/", entry=spec)
        pending = self.api("preview", spec=dict(action="room", form="new/", **spec))
        opening = talks.open_talk

        def race(*args, **kwargs):
            opening(self.a, [self.me, B], "Same people", "Another topic", "competing")
            return opening(*args, **kwargs)

        with patch.object(talks, "open_talk", race), self.assertRaisesRegex(Problem, "Nothing was sent"):
            self.api("confirm", key=pending["key"])
        snap = self.restart()
        self.assertFalse(snap["outbox"])
        self.assertEqual(snap["drafts"]["new/"]["body"], spec["body"])
        self.assertEqual(snap["drafts"]["new/"]["files"], files)
        self.assertFalse(list((self.root / attachments.FOLDER).rglob("asset.*")))
        self.assertEqual(Path(self.api("filePreview", file=files[0])).read_bytes(), b"original")
        self.assertEqual(mail.collect(A)[0], [])

    def test_audience_change_rolls_back_files(self):
        files = self.stage()
        room = self.send(action="room", to=[A, B], body="Two")["room"]
        held = self.api("preview", spec=dict(action="say", room=room, target=A, body="Important", files=files))
        original = talks.say

        def extra(*args, **kwargs):
            original(self.a, room, "Join us", "extra", C, invite=True)
            return original(*args, **kwargs)

        with patch.object(talks, "say", extra), self.assertRaises(Problem):
            self.api("confirm", key=held["key"])
        self.assertFalse(list((self.root / attachments.FOLDER).rglob("asset.*")))
        self.assertTrue(Path(self.api("filePreview", file=files[0])).exists())

    def test_separate_files_are_not_copied_into_shared_results(self):
        files = self.stage()
        question = self.send(action="separate", to=[A, B], body="Review", files=files)
        mid = self.a.write(self.me, "Keep this one", "choice", "report", question["stored"][A])
        self.restart()
        batch = self.api("compare", key=question["key"])
        self.assertEqual(batch["files"], files)
        self.assertEqual(batch["rows"][0]["answers"][0]["id"], mid)
        shared = self.send(action="share", batch=question["key"], quotes=[mid])
        item = mail.locate(B, shared["stored"][B])
        self.assertEqual(item["refs"], [])
        self.assertNotIn(attachments.FOLDER, item["body"])
