"""Explicit local sends via the Crossmail CLI and its talk API. The view never calls a wake."""

from __future__ import annotations

import contextlib
import io
import json
import re
import secrets
from datetime import datetime

import attachments
import drafts
from core import (
    Problem,
    check,
    checked_string,
    cli,
    digest,
    lanes,
    mail,
    safe_tree,
    state_file,
    talks,
    text,
)
from reader import BAD_ROW, copy_id, stamp, thread_id


class Operator:
    def __init__(self, reader, files=None):
        self.reader = reader
        self.files = files or []
        self.sent = {}

    def identity(self):
        return self.reader.me

    def send(
        self,
        to,
        subject,
        body,
        request_id,
        thread="",
        kind="message",
        reply_to=None,
        urgency="next-turn",
        extra_meta=None,
    ):
        """Adapter used both by talks.deliver and direct sends. Use the actual CLI command in-process."""
        me, root = self.reader.me, self.reader.root
        check(to in self.reader.selected or to in {s["address"] for s in self.reader.lanes})
        mid = copy_id(me, request_id)
        meta = {
            "urgency": urgency,
            "display": {"sender_name": "Crossmail app", "role": "operator"},
            **({"studio_files": self.files} if self.files else {}),
            **(extra_meta or {}),
        }
        # Refuse redirection outside the configured store. Nothing comes from a renderer path.
        paths = [root / ".lock", mail.box(me, "sent") / f"{mid}.json"]
        paths += [directory / f"{mid}.json" for sub in ("inbox", "done") for directory in mail.boxes(to, sub)]
        if to.startswith("lane:"):
            paths.append(lanes.manifest_path(lanes.lane_slug(to)))
        check(
            all(safe_tree(root, path) for path in paths),
            "Crossmail could not verify this destination. Check the mailbox folder.",
        )
        args = [
            "send",
            "--from",
            me,
            "--to",
            to,
            "--subject=" + subject[:240],
            "--body=" + body,
            "--id",
            mid,
            "--thread=" + thread,
            "--kind",
            kind,
            "--meta",
            json.dumps(meta),
        ]
        for ref in attachments.addresses(root, self.files):
            args.extend(["--ref", ref])
        if reply_to:
            args.extend(["--in-reply-to", mail.message_id(reply_to)])
        command = cli.parser().parse_args(args)
        # Keep the body out of process arguments and keep CLI status output off the JSON pipe.
        with contextlib.redirect_stdout(io.StringIO()):
            check(command.f(command) == 0)
        self.sent[to] = mid
        return {"id": mid}


def canonical_subject(body):
    return "Crossmail · " + text(body, 126)


def room_title(value):
    # Use the message sanitizer rather than a compact label. The exact topic,
    # including internal spaces, must match the one checked under the talk lock.
    title = checked_string(value, 160).strip()
    check(len(title.splitlines()) == 1, "Use a single line for the room name.")
    return text(title, 32000)


def quote_body(question, selected):
    # New room members see only what appeared on the final confirmation screen.
    sections = [question]
    for quote in selected:
        sections.append(quote["from"] + "\n" + "\n".join("> " + s for s in quote["body"].splitlines()))
    return "\n\n".join(sections).rstrip()


def new_id():
    return secrets.token_hex(16)


class Outbox:
    def __init__(self, store, reader):
        self.store, self.reader = store, reader
        self.me, self.root = reader.me, reader.root
        self.pending = {}
        self.actions = {}
        self.partial = False
        for path in sorted(store.outbox.glob("*.json")):
            try:
                record = state_file(path)
                self.validate_record(record, path.stem)
                self.actions[path.stem] = record
            except (Problem, *BAD_ROW):
                self.partial = True

    def validate_record(self, record, key):
        check(re.fullmatch("[a-f0-9]{32}", key) and record["key"] == key and record["me"] == self.me)
        check(
            record["action"]
            in (
                "direct",
                "separate",
                "room",
                "say",
                "addMember",
                "close",
                "share",
                "lane",
                "createLane",
                "invite",
                "receipt",
            )
        )
        check(type(record["at"]) is int and type(record["complete"]) is bool)
        check(
            isinstance(record["to"], list)
            and len(record["to"]) <= 5
            and all(mail.address(a) == a for a in record["to"])
            and len(set(record["to"])) == len(record["to"])
        )
        check(isinstance(record["stored"], dict) and set(record["stored"]) <= set(record["to"]))
        check(all(mail.message_id(mid) == mid for mid in record["stored"].values()))
        check(isinstance(record["subject"], str) and isinstance(record["body"], str))
        check(record["urgency"] in ("next-turn", "fyi") and record["kind"] in ("message", "dispatch", "question"))
        check(record["room"] is None or isinstance(record["room"], str))
        if "files" in record:
            attachments.validate(record["files"])
        if "draftKey" in record or "draftStamp" in record:
            check(
                isinstance(record["draftKey"], str)
                and isinstance(record["draftStamp"], str)
                and re.fullmatch("[a-f0-9]{64}", record["draftStamp"])
            )
        if record["action"] == "createLane":
            check(record["room"] == lanes.lane_address(record["slug"]))
        if record["action"] == "share":
            check(isinstance(record["quotes"], list) and isinstance(record["batch"], str))

    def save(self, record):
        key = record["key"]
        self.validate_record(record, key)
        path = self.store.outbox / (key + ".json")
        if record["complete"] and record["action"] not in ("separate", "share"):
            # Ordinary messages live in Crossmail. Keep no extra permanent copy of them.
            path.unlink(missing_ok=True)
        else:
            mail.atomic_json(path, record)
        self.actions[key] = record.copy()
        # Keep only recent ordinary confirmations for duplicate clicks in this
        # process. Comparisons and unresolved approvals are recoverable on disk.
        ordinary = [k for k, r in self.actions.items() if r["complete"] and r["action"] not in ("separate", "share")]
        for expired in ordinary[:-8]:
            self.actions.pop(expired, None)

    def visible(self, record):
        allowed = set(self.reader.selected) | {lane["address"] for lane in self.reader.lanes}
        if record["action"] == "invite" and record.get("lane") not in allowed:
            return False
        return all(recipient in allowed for recipient in record["to"])

    def confirmed_copies(self, record):
        """Find commits made just before a loss of power, even with no saved local progress."""
        copies = {}
        for addr in record["to"]:
            if record["action"] in ("share", "room", "say", "addMember", "close"):
                request = talks.copy_key(talks.operation(self.me, record["key"]), addr)
            else:
                request = self.copy_request(record["key"], addr)
            mid = copy_id(self.me, request)
            data = self.reader.records.get((addr, mid))
            if (
                data
                and data["from"] == self.me
                and data["body"] == record["body"]
                and attachments.same_files(data, record)
            ):
                copies[addr] = mid
        return copies

    def index(self):
        batches, incomplete = [], []
        for record in sorted(self.actions.values(), key=lambda r: r["at"], reverse=True):
            if not self.visible(record):
                continue
            if not record.get("complete"):
                incomplete.append(
                    {
                        "key": record["key"],
                        "subject": (
                            "Create lane " + record["slug"] if record["action"] == "createLane" else record["subject"]
                        ),
                        "at": record["at"],
                        "to": record["to"],
                        "stored": list(self.confirmed_copies(record)),
                        "error": record.get("error"),
                    }
                )
            if record["action"] == "separate" and record.get("complete"):
                batch = self.batch(record["key"])
                batches.append(
                    {
                        "key": record["key"],
                        "at": record["at"],
                        "to": record["to"],
                        "subject": record["subject"],
                        "table": batch["table"],
                        "answered": sum(bool(r["answers"]) for r in batch["rows"]),
                    }
                )
        return {"batches": batches, "outbox": incomplete}

    def batch(self, key):
        record = self.actions.get(key)
        check(
            record and record["action"] == "separate" and record.get("complete") and self.visible(record),
            "Choose every original recipient to view this comparison.",
        )
        rows = []
        for member in record["to"]:
            mid = record["stored"].get(member)
            orig = self.reader.records.get((member, mid))
            valid = (
                orig
                and orig["from"] == self.me
                and orig["body"] == record["body"]
                and attachments.same_files(orig, record)
                and mid == copy_id(self.me, self.copy_request(key, member))
            )
            room = thread_id(member, self.me, self.me)
            replies = []
            if valid:
                for row in self.reader.views.get(room, []):
                    if row["from"] == member and row["parent"] == mid and row["to"] == self.me:
                        data = self.reader.sources[row["key"]]
                        body = text(data["body"], 32000)
                        replies.append(
                            {
                                "id": row["id"],
                                "from": member,
                                "body": body,
                                "time": row["time"],
                                "key": row["key"],
                                "clipped": len(data["body"]) > 32000,
                            }
                        )
            rows.append(
                {
                    "agent": member,
                    "question": mid,
                    "state": mail.state(orig) if valid else "unknown",
                    "answers": replies,
                    "room": room,
                }
            )
        table = next(
            (action for action in self.actions.values() if action.get("batch") == key and action["action"] == "share"),
            None,
        )
        return {
            "key": key,
            "to": record["to"],
            "question": record["body"],
            "files": record.get("files", []),
            "at": record["at"],
            "rows": rows,
            "table": table.get("room") if table else None,
            "shared": table.get("quotes", []) if table else [],
            "pending": bool(table and not table["complete"]),
        }

    def quote_parts(self, record):
        """Derive the readable version from the original comparison, never from guessed text."""
        if record.get("action") != "share" or not self.visible(record):
            return None
        try:
            batch = self.batch(record["batch"])
            selected = [
                {"from": a["from"], "body": a["body"]}
                for row in batch["rows"]
                for a in row["answers"]
                if a["id"] in record["quotes"] and not a["clipped"]
            ]
            if (
                len(selected) == len(record["quotes"])
                and set(record["to"]) == set(batch["to"])
                and record["body"] == quote_body(batch["question"], selected)
            ):
                return {"question": batch["question"], "quotes": selected}
        except (Problem, *BAD_ROW):
            pass
        return None

    def share_previews(self):
        """Keep wire-level quote attribution out of the activity strip for verified shares."""
        result = {}
        for record in self.actions.values():
            room = record["room"]
            if record["action"] != "share" or room not in self.reader.turns:
                continue
            key = room + "/" + talks.operation(self.me, record["key"])
            original = self.reader.sources.get(key)
            if (
                original
                and original["from"] == self.me
                and original["body"] == record["body"]
                and (parts := self.quote_parts(record))
            ):
                result[key] = parts["question"]
        return result

    def annotate(self, page):
        room = page["id"]
        if room not in self.reader.turns:
            return page
        for record in self.actions.values():
            if record["room"] != room or record["action"] != "share":
                continue
            expected = room + "/" + talks.operation(self.me, record["key"])
            for item in page["items"]:
                if item["key"] == expected and item["from"] == self.me and item["body"] == record["body"]:
                    item["parts"] = self.quote_parts(record)
        return page

    def make(self, spec):
        check(isinstance(spec, dict))
        action = spec.get("action")
        check(
            action
            in (
                "direct",
                "separate",
                "room",
                "say",
                "addMember",
                "close",
                "share",
                "lane",
                "createLane",
                "invite",
                "receipt",
            )
        )
        key = new_id()
        body, to = spec.get("body"), spec.get("to")
        urgency = spec.get("urgency", "next-turn")
        check(urgency in ("next-turn", "fyi"))
        kind = spec.get("kind", "message")
        check(kind in ("question", "dispatch", "message"))
        room, parent = None, None
        extra = {}
        if spec.get("files"):
            check(action in ("direct", "room", "separate", "say", "lane"))
            files = spec["files"]
            attachments.validate(files)
            for item in files:
                attachments.resolve(self.store, self.root, item, verify=False)
            extra["files"] = files
            check(isinstance(body, str))
            if not body.strip():
                body = attachments.fallback(files)
            refs = attachments.addresses(self.root, files)
            check(
                all("\n" not in ref and "\r" not in ref for ref in refs),
                "Choose a mailbox without line breaks in its path.",
            )
            check(
                len(body) + len(attachments.footer(refs)) <= 32000,
                "Shorten the message to leave room for the attached file references.",
            )
        if action == "receipt":
            original = self.reader.sources.get(spec.get("message"))
            check(
                original
                and original["to"] == self.me
                and mail.state(original) == "pending"
                and not (isinstance(original.get("meta"), dict) and original["meta"].get("talk")),
                "Only a message waiting in your own inbox can be marked received.",
            )
            to = [original["from"]]
            room = thread_id(to[0], self.me, self.me)
            extra.update(receiptId=original["id"], fingerprint=self.fingerprint(original))
            body = "Mark as received: " + text(original["subject"], 220)
            urgency, kind = "fyi", "message"
        if action == "share":
            batch = self.batch(spec.get("batch"))
            check(not batch["table"], "This comparison already has a room. Open it from Messages.")
            quotes = spec.get("quotes")
            check(isinstance(quotes, list) and 1 <= len(quotes) <= 5, "Choose at least one reply.")
            selected = [answer for row in batch["rows"] for answer in row["answers"] if answer["id"] in quotes]
            check(
                len(selected) == len(set(quotes)) == len(quotes) and not any(a["clipped"] for a in selected),
                "The selected replies changed. Review the comparison again.",
            )
            check(len({a["from"] for a in selected}) == len(selected), "Choose one reply per session.")
            body = quote_body(batch["question"], selected)
            extra = {"batch": batch["key"], "quotes": quotes}
            first = spec.get("target") or batch["to"][0]
            check(first in batch["to"], "Choose a session from this comparison.")
            to = [first, *(addr for addr in batch["to"] if addr != first)]
        if action in ("room", "share"):
            # The subject is visible to future guests. Never derive it from
            # an opening message, attachment name or private question.
            label = "Group" if action == "room" else "Roundtable"
            fallback = f"{label} · {datetime.now():%Y-%m-%d %H:%M}"
            extra["title"] = room_title(spec.get("title") or fallback)
            room = "talk-" + talks.operation(self.me, key)[:12]
        if action == "createLane":
            try:
                slug = lanes.lane_slug(spec.get("slug", ""))
            except ValueError:
                raise Problem("Use 3 to 64 lowercase letters, digits or internal hyphens for a lane.") from None
            check(not lanes.lane_dir(slug).exists(), "This lane already exists. Select it in Workspace.")
            check(len(self.reader.slugs) < 80, "Remove another lane from this view first.")
            to, body, room = [], "Create an unassigned work lane.", lanes.lane_address(slug)
            extra["slug"] = slug
        if action in ("say", "addMember", "close"):
            room = spec.get("room")
            talk = self.reader.turns.get(room)
            check(
                talk and self.me in talk["members"] and not talk.get("closed_by"),
                "Only rooms you joined from this app can be updated.",
            )
            to = [a for a in talk["members"] if a != self.me]
            if action == "addMember":
                extra["title"] = room_title(talk["topic"])
                check(talk["topic"] == extra["title"], "Check the room name before inviting a guest.")
                guest = spec.get("target")
                check(
                    guest in self.reader.selected and guest not in to and len(to) < 5,
                    "Choose a new session. Each room holds up to six people including you.",
                )
                to.append(guest)
                check(
                    not any(
                        t["id"] != room and set(t["members"]) == {self.me, *to} and talks.status(t) == "open"
                        for t in self.reader.turns.values()
                    ),
                    "This group already has an open room. Use that room instead.",
                )
            if action in ("say", "addMember"):
                check(spec.get("target") in to, "Choose the session that should answer.")
                extra["target"] = spec["target"]
        if action in ("room", "share", "say", "addMember", "close"):
            urgency = "fyi" if action == "close" else "next-turn"
            kind = "question" if action in ("room", "share", "addMember") else "message"
        if action in ("invite", "lane"):
            room = spec.get("room")
            lane = next((lane for lane in self.reader.lanes if lane["address"] == room), None)
            check(lane, "Select this lane in Workspace first.")
            if action == "invite":
                check(not lane["owner"], "This lane already has an owner.")
                body = f"Please review {room} and take ownership if appropriate. Check its latest version first."
                extra["lane"] = room
                kind = "question"
            else:
                to = [room]
                urgency = "fyi"
        check(isinstance(to, list) and all(isinstance(a, str) for a in to) and len(set(to)) == len(to))
        if action in ("direct", "invite", "separate", "room", "share", "say", "addMember", "close"):
            minimum = 2 if action in ("room", "separate", "share") else 1
            maximum = 1 if action in ("direct", "invite") else 5
            check(
                minimum <= len(to) <= maximum and set(to) <= set(self.reader.selected),
                "Choose the intended sessions again.",
            )
        if action in ("direct", "invite"):
            room = thread_id(to[0], self.me, self.me)
        if action == "direct":
            extra["firstContact"] = not self.reader.views.get(room)
        if spec.get("parent"):
            check(action in ("say", "direct"))
            parent = mail.message_id(spec["parent"])
            recipient = extra.get("target") or to[0]
            check(
                self.reader.original(room, self.me, recipient, parent),
                "This message cannot be answered in this conversation.",
            )
            original = self.reader.records[(self.me, parent)]
            if action == "direct":
                extra["thread"] = text(original.get("thread"), 180)
            else:
                initial = talks.audience(self.reader.turns[room], original["meta"]["talk_op"])
                extra["newReaders"] = [member for member in to if member not in initial]
            extra["fingerprint"] = self.fingerprint(original)
            extra["replyPreview"] = text(original["body"], 140)
        if action == "separate":
            kind = "question"
        body = text(checked_string(body), 32000)
        return {
            "me": self.me,
            "action": action,
            "key": key,
            "at": stamp(mail.now()),
            "to": to,
            "room": room,
            "body": body,
            "subject": extra.get("title", canonical_subject(body)),
            "kind": kind,
            "urgency": urgency,
            "parent": parent,
            "stored": {},
            "complete": False,
            **extra,
        }

    def prepare(self, spec):
        self.pending = {}
        self.reader.scan(force=True)
        check(isinstance(spec, dict))
        if spec.get("action") == "retry":
            record = self.actions.get(spec.get("key"))
            check(record and self.visible(record) and not record["complete"])
            record = record | {"stored": self.confirmed_copies(record), "retry": True}
            if record["action"] in ("share", "room", "say", "addMember", "close"):
                talk = self.reader.turns.get(record["room"])
                record["ended"] = bool(talk and talks.status(talk) != "open")
                if record["action"] == "addMember" and talk:
                    record.setdefault("title", room_title(talk["topic"]))
        else:
            record = self.make(spec)
            drafts.attach(self.store, self.reader, record, spec.get("form"))
            if "draftStamp" in record:
                check(
                    not any(
                        not r["complete"]
                        and r.get("draftKey") == record["draftKey"]
                        and r.get("draftStamp") == record["draftStamp"]
                        for r in self.actions.values()
                    ),
                    "This draft is already in the outbox. Check the previous send before trying again.",
                )
        self.preflight(record)
        # A confirmation can only consume the exact preview produced in this process.
        self.pending = {record["key"]: record}
        return record

    @staticmethod
    def fingerprint(original):
        return digest(*(str(original.get(k, "")) for k in ("id", "from", "to", "subject", "body", "ts")))

    def mark_received(self, record):
        mid, sender = mail.message_id(record["receiptId"]), record["to"][0]
        check(sender in self.reader.selected)
        paths = [
            mail.box(addr, child) / (mid + ".json")
            for addr, child in [(self.me, "inbox"), (self.me, "done"), (sender, "acks"), (sender, "sent")]
        ]
        with mail.locked(timeout=5):
            check(all(safe_tree(self.root, p) for p in paths))
            original = mail.locate(self.me, mid)
            check(
                original["from"] == sender
                and self.fingerprint(original) == record["fingerprint"]
                and mail.state(original) in ("pending", "received")
                and not (isinstance(original.get("meta"), dict) and original["meta"].get("talk")),
                "The original message changed. Review it before marking it received.",
            )
            command = cli.parser().parse_args(["ack", mid, "--me", self.me, "--state", "received"])
            with contextlib.redirect_stdout(io.StringIO()):
                # The direct inbox and source were verified under this lock.
                # CLI routing would reacquire it to choose between inbox and lane.
                check(cli.cmd_ack(command) == 0)
        record["stored"][sender] = mid

    def preflight(self, record):
        action, room, to = record["action"], record["room"], record["to"]
        check(self.visible(record))
        check(safe_tree(self.root, self.root / ".lock"), "Crossmail could not verify the mailbox lock.")
        if action == "receipt":
            original = self.reader.records.get((self.me, record["receiptId"]))
            check(
                original
                and original["from"] in to
                and self.fingerprint(original) == record["fingerprint"]
                and any(m["id"] == original["id"] for m in self.reader.views.get(room, [])),
                "Reopen the original direct message to review its receipt.",
            )
        if action == "createLane":
            check(safe_tree(self.root, lanes.manifest_path(record["slug"])))
            check(
                record["slug"] in self.reader.slugs or len(self.reader.slugs) < 80,
                "This workspace already has 80 lanes.",
            )
        if action == "share":
            batch = self.batch(record["batch"])
            check(not batch["table"] or batch["table"] == room, "A table already exists.")
            selected = [a for row in batch["rows"] for a in row["answers"] if a["id"] in record["quotes"]]
            check(
                len(selected) == len(record["quotes"])
                and set(record["to"]) == set(batch["to"])
                and record["body"] == quote_body(batch["question"], selected),
                "A reply changed after preview. Select the quotes again.",
            )
        if action in ("room", "share", "say", "addMember", "close"):
            check(safe_tree(self.root, talks.path_of(room)), "The room file is unavailable.")
            current = self.reader.turns.get(room)
            op = talks.operation(self.me, record["key"])
            if current:
                # For an interrupted write the saved turn, not today's roster,
                # owns the audience. Later invitees must not receive history.
                members = talks.audience(current, op)
                recipients = [a for a in members if a != self.me]
                recorded = any(t["op"] == op for t in current["turns"])
                if action == "addMember":
                    check(
                        record["title"] == current["topic"],
                        "The room name changed. Review the invitation again.",
                    )
                if action == "addMember" and not recorded:
                    check(
                        record["target"] not in recipients,
                        "This session is already here. Review the room before sending.",
                    )
                    recipients.append(record["target"])
                check(recipients == to and self.me in members, "The room membership changed. Reopen the room.")
            if action in ("say", "addMember"):
                check(current, "Refresh the room before posting.")
                recorded = next((t for t in current["turns"] if t["op"] == op), None)
                if recorded:
                    check(
                        recorded["by"] == self.me and recorded["to"] == record.get("target"),
                        "The recorded turn has a different recipient. Check the conversation.",
                    )
                else:
                    check(
                        not current.get("closed_by"),
                        "This discussion ended. You can view the saved message in the outbox."
                        if record.get("retry")
                        else "This discussion ended before you sent. Nothing was posted.",
                    )
                    self.check_other_room(room, to)
            if action == "close":
                check(
                    current
                    and (
                        not current.get("closed_by")
                        or (
                            current.get("closed_op") == op
                            and current.get("closed_by") == self.me
                            and current.get("outcome") == record["body"]
                        )
                    ),
                    "Someone already closed this room. Check the conversation for the outcome.",
                )
            if action in ("room", "share") and not current:
                self.check_other_room(room, to)
            else:
                check(current, "Refresh the room before posting.")
        if action == "lane":
            check(len(to) == 1 and to[0] == room and any(lane["address"] == room for lane in self.reader.lanes))
        if action in ("say", "direct") and record["parent"]:
            original = self.reader.records.get((self.me, record["parent"]))
            check(
                original
                and self.fingerprint(original) == record.get("fingerprint")
                and self.reader.original(room, self.me, record.get("target") or to[0], record["parent"]),
                "The message you are replying to changed.",
            )
        if action == "invite":
            check(
                any(lane["address"] == record["lane"] and not lane["owner"] for lane in self.reader.lanes),
                "This lane now has an owner. Refresh to see who took it.",
            )

    def check_other_room(self, room, to):
        check(
            not any(
                t["id"] != room and set(t["members"]) == {self.me, *to} and talks.status(t) == "open"
                for t in self.reader.turns.values()
            ),
            "These sessions already have an open room with you. Close it or use that room.",
        )

    @staticmethod
    def copy_request(key, member):
        return "studio-" + key + "-" + digest(member)[:32]

    @staticmethod
    def uncommitted_room_change(record):
        """A concurrent open can leave no manifest at our ID. A partial delivery always has one."""
        room = record["room"]
        if record["action"] in ("room", "share"):
            try:
                talks.path_of(room).lstat()
            except FileNotFoundError:
                return "Check for a room with this group. Nothing was sent. Review your message again."
            except OSError:
                pass
            return None
        try:
            doc = talks.load(room)
            op = talks.operation(record["me"], record["key"])
            if any(t["op"] == op for t in doc["turns"]) or doc.get("closed_op") == op:
                return None
            if doc.get("closed_by"):
                return "The discussion ended. Nothing was posted. Your text is still available."
            if record["action"] == "addMember" and doc["topic"] != record.get("title"):
                return "The room name changed. Nothing was sent. Review the invitation again."
            if talks.status(doc) != "open" or set(doc["members"]) != {record["me"], *record["to"]}:
                return "The room changed. Nothing was sent. Review the participants again."
            # say/close publish the turn before attempting any copy. A readable
            # manifest without our operation means we can leave the editor intact.
            return "Crossmail couldn’t update the room. Nothing was posted. Try again."
        except BAD_ROW:
            pass
        return None

    def commit(self, key):
        previous = self.actions.get(key)
        if previous and previous.get("complete") and self.visible(previous):
            return previous
        record = self.pending.pop(key, None)
        check(record, "The preview expired. Review the message again.")
        self.reader.scan(force=True)
        self.preflight(record)
        files = record.get("files", [])
        installed = attachments.publish(self.store, self.root, files)
        try:
            self.save(record)
        except (OSError, Problem):
            attachments.discard_new(self.root, installed)
            raise
        sender = Operator(self.reader, files)
        action, room, to = record["action"], record["room"], record["to"]
        body = attachments.transmitted(self.root, record)
        room_action = action in ("room", "share", "say", "addMember", "close")
        try:
            if not room_action:
                drafts.release(self.store, record)
            if action in ("room", "share"):
                talks.open_talk(sender, to, record["title"], body, key)
            elif action in ("say", "addMember"):
                talks.say(
                    sender,
                    room,
                    body,
                    key,
                    record["target"],
                    reply_to=record["parent"],
                    invite=action == "addMember",
                    renew=True,
                    expected_members=[self.me, *to],
                    expected_topic=record["title"] if action == "addMember" else None,
                )
            elif action == "close":
                talks.close(sender, room, body, key, expected_members=[self.me, *to])
            elif action == "receipt":
                self.mark_received(record)
            elif action == "createLane":
                lanes.create_lane(record["slug"], self.me, own=False, request_id=key)
            else:
                for member in to:
                    sender.send(
                        member,
                        record["subject"],
                        body,
                        self.copy_request(key, member),
                        record.get("thread") or "",
                        record["kind"],
                        record["parent"],
                        record["urgency"],
                    )
            if room_action:
                drafts.release(self.store, record)
            record["complete"] = True
            record.pop("error", None)
        except (Problem, *BAD_ROW) as error:
            if action == "createLane" and isinstance(error, ValueError):
                # The lane API already replays our own creation by key. A
                # different creator winning the name cannot be fixed by retry.
                if lanes.inspect_state(record["slug"])[0] in ("owned", "unassigned"):
                    record["aborted"] = True
                    raise Problem("This lane already exists. Select it in Workspace.") from None
            if room_action and not (sender.sent or record["stored"] or record.get("retry")):
                # Keep the draft and its private snapshots when the room changed
                # before the first turn was recorded. Never cancel an ambiguous send.
                reason = self.uncommitted_room_change(record)
                if reason:
                    attachments.discard_new(self.root, installed)
                    record["aborted"] = True
                    raise Problem(reason) from None
            record["error"] = (
                "Crossmail could not verify every copy. Check the outbox before retrying."
                if not isinstance(error, Problem)
                else str(error)
            )
        finally:
            record["stored"].update(sender.sent)
            try:
                if record.get("aborted"):
                    (self.store.outbox / (key + ".json")).unlink(missing_ok=True)
                    self.actions.pop(key, None)
                else:
                    if room_action and not record["complete"]:
                        drafts.release(self.store, record)
                    self.save(record)
                    if files and record["complete"]:
                        attachments.collect_unused(self.store, self.root, self.actions.values(), files)
            except (OSError, Problem):
                if record.get("aborted"):
                    raise
                # The first save already made this an outbox item. A new confirmation key
                # would risk sending it twice. Return the staged operation to the editor,
                # even when a second write of the final status or draft release failed.
                record.update(
                    complete=False,
                    error="Crossmail lost the final confirmation. Review the verified copies before retrying.",
                )
                self.actions[key] = record.copy()
            finally:
                self.reader.scan(force=True)
        return record
