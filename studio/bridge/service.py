"""Private request/response channel. The native host chooses the directory, the UI chooses scope."""

from __future__ import annotations

import copy
import os
import time
import uuid
from pathlib import Path

import attachments
import drafts
from core import (
    MAX_LANES,
    MAX_SESSIONS,
    Problem,
    Store,
    check,
    exact,
    lanes,
    mail,
    resolve_project,
    safe_tree,
    state_file,
    talks,
    text,
)
from directory import Directory, profile_directory
from outbox import Outbox
from presence import Observer
from reader import Reader, directory_addresses, excerpt, row_token, valid_cursor


class Service:
    def __init__(self, home, observe=True):
        self.store = Store(Path(home))
        self.observation = observe
        self.project = self.root = self.reader = self.outbox = None
        self.scope = ""
        self.last_seen = 0
        self.choices = None
        self.generation = 0
        self.presence_version = 0

    def bind(self, path, mailbox=False, expected=None):
        # A failed folder choice must not destroy the previous active scope.
        old = self.__dict__.copy()
        prefs = self.store.__dict__.copy()
        old_mail = os.environ.get("CROSSMAIL_ROOT")
        try:
            return self._bind(path, mailbox, expected)
        except Exception:
            self.__dict__.update(old)
            self.store.__dict__.clear()
            self.store.__dict__.update(prefs)
            if old_mail is None:
                os.environ.pop("CROSSMAIL_ROOT", None)
            else:
                os.environ["CROSSMAIL_ROOT"] = old_mail
            mail.root.cache_clear()
            raise

    def _bind(self, path, mailbox, expected):
        project, root = resolve_project(path, mailbox)
        if expected is not None:
            check(
                expected.get("root") == str(root) and expected.get("inode") == root.stat().st_ino,
                "The mailbox changed. Choose the folder again.",
            )
        check(not self.store.home.resolve().is_relative_to(root), "Choose the project or mailbox folder.")
        self.scope = ""
        self.reader = self.outbox = self.choices = None
        self.store.bind(root)
        self.picked = bool(expected and expected.get("picked") is True)
        self.project, self.root = project, root
        self.root_id = self.identity()
        # This helper serves one native window serially, with no inherited pane, model or user environment.
        os.environ["CROSSMAIL_ROOT"] = str(root)
        mail.root.cache_clear()
        self.observer = Observer(project, enabled=self.observation)
        pref = self.store.prefs
        selected, slugs = self.selection(pref.get("selected", []), pref.get("lanes", []), allow_empty=True)
        if expected is None or pref.get("server"):
            self.observer.servers(pref.get("server"))
        self.observer.directory = Directory(pref.get("localNames"), pref.get("codexProfile", ""))
        targets = set(selected)
        if expected is None:
            targets.update(self.observer.seen)
        self.observer.directory.read(project, targets, discover=expected is None)
        self.last_seen = time.monotonic()
        self.activate(selected, slugs)
        self.observer.verify_activity(selected)
        if not self.outbox.partial:
            attachments.collect_unused(self.store, self.root, self.outbox.actions.values(), sweep=True)
        # Restoring a saved scope needs no directory discovery outside that scope.
        return self.catalog() if expected is None else None

    def identity(self):
        try:
            st = self.root.stat()
            if self.root.is_symlink() or self.root.resolve() != self.root:
                return None
            return st.st_dev, st.st_ino
        except OSError:
            return None

    def activate(self, selected, slugs):
        self.scope = str(uuid.uuid4())
        self.reader = Reader(self.root, self.store.me, selected, slugs, self.store.prefs.get("seen"))
        self.outbox = Outbox(self.store, self.reader)
        self.generation += 1

    def restore(self):
        item = state_file(self.store.home / "last.json")
        if not item:
            return None
        if item.get("picked") is not True:
            # A tool or earlier build may know the path before a person has picked it.
            # Give the native open panel a starting point without reading the volume.
            project = Path(item["project"])
            check(project.is_absolute())
            return {"suggested": str(project), "mailbox": str(project) == item["root"]}
        self.bind(item["root"], mailbox=True, expected=item)
        return {"snapshot": self.snapshot()}

    def catalog(self, source=None):
        source = source or self.observer
        addresses = (
            set(self.reader.selected)
            | directory_addresses(self.root)
            | set(source.seen)
            | source.directory.recent
            | self.reader.outside
        )
        sessions = [source.info(addr, self.store.prefs) for addr in addresses]
        sessions.sort(
            key=lambda a: (
                not a["observed"],
                a["address"] not in self.reader.selected,
                -(a["recentAt"] or 0),
                a["name"].casefold(),
                a["address"],
            )
        )
        lane_names = set(self.reader.slugs)
        for path in self.root.glob("lane_*/lane.json"):
            if safe_tree(self.root, path) and lanes.SLUG_RE.fullmatch(path.parent.name[5:]):
                lane_names.add(path.parent.name[5:])
        return {
            "project": self.project.name,
            "path": str(self.project),
            "root": str(self.root),
            "sessions": sessions,
            "outside": sorted(self.reader.outside),
            "lanes": sorted(lane_names),
            "selected": self.reader.selected,
            "selectedLanes": self.reader.slugs,
            "server": source.preferred,
            "servers": source.sources,
            "directory": source.directory.options(),
            "observer": source.status,
            "me": self.store.me,
            "scope": self.scope,
        }

    @staticmethod
    def selection(selected, slugs, allow_empty=False):
        check(
            isinstance(selected, list)
            and isinstance(slugs, list)
            and (allow_empty or selected or slugs)
            and len(selected) <= MAX_SESSIONS
            and len(slugs) <= MAX_LANES,
            "Choose at least one session or lane, up to 40 sessions and 80 lanes.",
        )
        try:
            selected = list(dict.fromkeys(exact(a) for a in selected))
            slugs = list(dict.fromkeys(lanes.lane_slug(s) for s in slugs))
        except (ValueError, TypeError):
            raise Problem("Check the full session address or lane name.") from None
        check(not any(a.startswith("studio:") for a in selected), "Crossmail already has its own inbox.")
        return selected, slugs

    def configure(self, selected, slugs, server):
        selected, slugs = self.selection(selected, slugs)
        # Build the view first. Keep the previous reader and scope usable if
        # the mailbox, selected presence source or local settings are unavailable.
        candidate = copy.copy(self)
        candidate.store = copy.copy(self.store)
        source = self.choices or self.observer
        check(
            not server or server in source.sources or server == self.store.prefs.get("server"),
            "Choose a running Herdr space.",
        )
        if source.preferred != server:
            directory = source.directory
            source = Observer(self.project, enabled=self.observation)
            source.directory = directory
            source.servers(server)
        candidate.observer, candidate.choices = source, None
        labels = self.store.prefs.get("labels", {}).copy()
        for addr in selected:
            saved = labels.get(addr, {}).copy()
            if row := source.seen.get(addr):
                saved.update(name=row["name"], folder=row["folder"])
            labels[addr] = saved
        candidate.activate(selected, slugs)
        source.verify_activity(selected)
        candidate.store.prefs = self.store.prefs | {
            "selected": selected,
            "lanes": slugs,
            "server": server,
            "labels": labels,
            "localNames": source.directory.enabled,
            "codexProfile": source.directory.profile,
        }
        snapshot = candidate.snapshot()
        check(self.identity() == self.root_id, "Check the drive before opening this project.")
        candidate.store.save()
        try:
            candidate.store.remember(self.project, self.root, self.picked)
        except OSError:
            # The app still shows the previous selection. Restore that choice
            # on disk too if we failed to persist the last-project pointer.
            self.store.save()
            raise
        self.__dict__.update(candidate.__dict__)
        return snapshot

    def presence(self):
        # The details panel displays time to the minute. Keep stable 8-second probes silent.
        return (
            self.observer.status,
            [
                (addr, row["state"], row["name"], row["folder"], row["observed"][:16])
                for addr in self.reader.selected
                if (row := self.observer.seen.get(addr))
            ],
        )

    def snapshot(self, force=False, previous=None):
        if force:
            self.observer.directory.read(self.project, set(self.reader.selected), discover=False)
        if force or time.monotonic() - self.last_seen >= 8:
            before = self.presence()
            self.observer.refresh()
            self.observer.verify_activity(self.reader.selected)
            if self.presence() != before:
                self.presence_version += 1
            self.last_seen = time.monotonic()
        reader, prefs = self.reader, self.store.prefs
        reader.scan(force)
        revision = ":".join(
            str(n)
            for n in (
                self.generation,
                reader.revision,
                self.presence_version,
                sum(1 for t in reader.turns.values() if talks.status(t) == "expired"),
            )
        )
        if previous == revision and not force:
            return None
        sessions = [self.observer.info(a, prefs) for a in reader.selected]
        rooms, waiting, sent, activity, delegated = [], [], [], [], []
        me = self.store.me
        dismissed = set(prefs.get("dismissed", []))
        previews = self.outbox.share_previews()
        editors = drafts.visible(self.store, reader, self.outbox.actions.values())
        for rid, draft in editors.items():
            # A display hint only. Never persist or hash the quoted text into the draft.
            if draft.get("parent"):
                draft.update(
                    reader.original(rid, me, draft.get("target") or rid.removeprefix("direct/"), draft["parent"]) or {}
                )
        for room in reader.rooms:
            rid = room["id"]
            item = room.copy()
            if item["last"] and item["last"]["key"] in previews:
                item["last"] = item["last"] | {"preview": excerpt(previews[item["last"]["key"]])}
            if rid in reader.turns:
                item["state"] = talks.status(reader.turns[rid])
            seen = prefs.get("seen", {}).get(rid)
            # The cursor is local to Studio. An incoming group copy does not imply a personal ask.
            # Legacy cursors and talks retain the original last-key boundary.
            tied = room["type"] == "direct" and valid_cursor(seen)
            known = set(seen["ids"]) if tied else set()
            unread = []
            for row in reversed(reader.views[rid]):
                if tied:
                    if row["time"] < seen["at"]:
                        break
                    if row["time"] == seen["at"] and row_token(row) in known:
                        continue
                elif row["key"] == seen:
                    break
                if row["from"] != self.store.me and (
                    row["to"] == self.store.me or (rid in reader.turns and self.store.me in room["members"])
                ):
                    unread.append(row)
            item["unread"] = len(unread)
            rows = reader.views[rid]
            activity.extend(rows[-20:])
            if room["type"] == "direct" or (room["type"] == "pair" and len(room["members"]) == 2):
                answered = {(m["from"], m["to"], m["parent"]) for m in rows if m["parent"]}
                for row in rows:
                    if row["kind"] not in ("question", "dispatch", "correction") or not row["attention"]:
                        continue
                    reply = (row["to"], row["from"], row["id"]) in answered
                    if room["type"] == "pair":
                        # A progress report doesn't finish an assignment. No observer
                        # action can accept it, close it, or remove it from this list.
                        if row["kind"] == "dispatch" or not reply:
                            delegated.append(row)
                        continue
                    if reply and (row["from"] != me or row["kind"] == "question"):
                        continue
                    if row["to"] == me and row["key"] not in dismissed:
                        waiting.append(row)
                    elif row["from"] == me:
                        sent.append(row)
            if rid in reader.turns and item["state"] == "open" and rows:
                last = rows[-1]
                if (
                    last.get("target") == me
                    and last.get("mine")
                    and last["kind"] in ("question", "dispatch", "correction")
                    and last["attention"]
                    and last["key"] not in dismissed
                ):
                    waiting.append(last)
            rooms.append(item)
        return {
            "project": self.project.name,
            "path": str(self.project),
            "scope": self.scope,
            "version": revision,
            "workspace": self.store.project.name,
            "me": self.store.me,
            "sessions": sessions,
            "rooms": rooms,
            "lanes": reader.lanes,
            "observer": self.observer.status,
            "server": self.observer.preferred,
            "incomplete": reader.partial or self.outbox.partial,
            "outside": len(reader.outside),
            "activity": [
                r | {"preview": excerpt(previews.get(r["key"], reader.sources[r["key"]]["body"]))}
                for r in sorted(activity, key=lambda r: -r["time"])[:20]
            ],
            "dismissed": [k for k in dismissed if k in reader.sources],
            "waitingCount": len(waiting),
            "sentCount": len(sent),
            "delegatedCount": len(delegated),
            "delegated": sorted(delegated, key=lambda r: -r["time"])[:100],
            "waiting": sorted(waiting, key=lambda r: -r["time"])[:100],
            "sent": sorted(sent, key=lambda r: -r["time"])[:100],
            "drafts": editors,
            **self.outbox.index(),
        }

    def handle(self, op, data):
        if op == "restore":
            return self.restore()
        if op == "open":
            # Only native panel callbacks can dispatch this operation through the UI.
            catalog = self.bind(data["path"], data.get("mailbox") is True)
            self.picked = True
            return catalog
        check(self.reader and self.scope == data.get("scope"), "The workspace changed. Reopen this view.")
        check(
            self.root_id and self.identity() == self.root_id and mail.root() == self.root,
            "The mailbox is unavailable or changed. Reconnect the drive and reopen the project.",
        )
        if op == "stageFiles":
            # Paths come exclusively from the native macOS panel.
            return attachments.stage(self.store, data["paths"], data.get("prior", []))
        if op == "filePreview":
            # This pathname goes back to AppKit, never to a browser origin.
            item = data["file"]
            return str(attachments.resolve(self.store, self.root, item))
        if op in ("catalog", "openProfile"):
            # Preview a source without persisting it. Only the native panel
            # callback can supply a path, never the web content or a message.
            pending = self.choices or self.observer
            current = pending.directory if data.get("editing") is True else self.observer.directory
            enabled = data.get("localNames", current.enabled) is True
            profile = "" if data.get("defaultProfile") is True else current.profile
            if op == "openProfile":
                enabled, profile = True, profile_directory(data["path"])
            choice = Observer(self.project, enabled=self.observation)
            choice.servers(data.get("server", self.store.prefs.get("server")))
            choice.directory = Directory(enabled, profile)
            choice.directory.read(self.project, set(self.reader.selected) | choice.seen.keys())
            choice.verify_activity(self.reader.selected)
            result = self.catalog(choice)
            self.choices = choice
            return result
        if op == "select":
            return self.configure(data["selected"], data["lanes"], data.get("server") or "")
        if op == "refresh":
            snapshot = self.snapshot(force=data.get("force") is True, previous=data.get("version"))
            if snapshot is not None and data.get("confirmation"):
                record = self.outbox.actions.get(data["confirmation"])
                snapshot["confirmed"] = bool(record and self.outbox.visible(record) and record["complete"])
            return snapshot
        if op == "detail":
            return self.outbox.annotate(
                self.reader.detail(
                    data["room"],
                    data.get("before"),
                    data.get("around"),
                    data.get("after"),
                    data.get("topic"),
                )
            )
        if op == "body":
            return self.reader.body(data["room"], data["key"], data["stamp"], data["offset"])
        if op == "search":
            return self.reader.find(data["query"], data.get("rooms"))
        if op == "compare":
            return self.outbox.batch(data["key"])
        if op == "savedMessage":
            # Reading an approved copy must remain possible when retry is no
            # longer valid, for example after a room closed before its turn.
            record = self.outbox.actions.get(data["key"])
            check(record and not record["complete"] and self.outbox.visible(record))
            return {"body": record["body"], "files": record.get("files", [])}
        if op == "profile":
            addr = data["address"]
            check(addr in self.reader.selected and type(data["look"]) is int and 0 <= data["look"] <= 3)
            labels = self.store.prefs.get("labels", {}).copy()
            labels[addr] = labels.get(addr, {}) | {"look": data["look"], "alias": text(data["alias"], 60)}
            self.store.save(labels=labels)
            self.generation += 1
            return self.snapshot()
        if op == "draft":
            removed = drafts.save(self.store, self.reader, data["room"], data["entry"])
            if removed:
                attachments.collect_unused(self.store, self.root, self.outbox.actions.values(), removed)
            return True
        if op == "seen":
            rid = data["room"]
            check(rid in self.reader.views)
            rows = self.reader.views[rid]
            # A request for an older page cannot mark messages that arrived since.
            if not rows or rows[-1]["key"] != data["key"] or rows[-1].get("readStamp") != data.get("stamp"):
                return False
            cursor = self.reader.tails.get(rid, data["key"])
            self.store.save(seen={**self.store.prefs.get("seen", {}), rid: cursor})
            self.generation += 1
            return True
        if op == "cancel":
            self.outbox.pending.clear()
            return True
        if op == "dismiss":
            key = data["key"]
            check(key in self.reader.sources)
            items = list(self.store.prefs.get("dismissed", []))
            if key in items:
                items.remove(key)
            else:
                items.append(key)
            self.store.save(dismissed=items[-1000:])
            self.generation += 1
            return self.snapshot()
        if op == "preview":
            record = self.outbox.prepare(data["spec"])
            return record | {"parts": self.outbox.quote_parts(record)}
        if op == "confirm":
            record = self.outbox.commit(data["key"])
            if record["complete"] and record["action"] == "createLane":
                slugs = list(dict.fromkeys(self.reader.slugs + [record["slug"]]))
                self.store.save(lanes=slugs)
                self.activate(self.reader.selected, slugs)
            return {"record": record, "snapshot": self.snapshot()}
        raise Problem("This version of Crossmail does not support that action.")
