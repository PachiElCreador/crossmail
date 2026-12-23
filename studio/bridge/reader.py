"""A read-only projection of explicitly selected mailboxes. No hook, lock or receipt side effects."""

from __future__ import annotations

import collections
import heapq
import math
import re
import stat
from dataclasses import dataclass, field
from datetime import datetime

import attachments
from core import (
    MAX_FILE,
    check,
    digest,
    exact,
    file_ok,
    lanes,
    mail,
    safe_tree,
    talks,
    text,
)

BAD_ROW = (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError, RecursionError)
MAX_MESSAGES = 20000
MAX_BYTES = 96 * 1024 * 1024
PAGE_SIZE = 50


def stamp(value):
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is not None:
            return int(dt.timestamp() * 1000)
    except BAD_ROW:
        pass
    return 0


def directory_version(path):
    try:
        stat = path.stat(follow_symlinks=False)
        return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size
    except FileNotFoundError:
        return None


def directory_addresses(root):
    """Directory names are discovery hints only. The full recipient is checked on every envelope."""
    addresses = set()
    for item in root.iterdir():
        if item.name.startswith(".") or item.is_symlink() or not item.is_dir():
            continue
        kind, sep, handle = item.name.partition("_")
        if not sep or kind in ("studio", "lane"):
            continue
        try:
            addresses.add(exact(kind + ":" + handle))
        except ValueError:
            continue
    return addresses


def thread_id(a, b, me):
    if me in (a, b):
        return "direct/" + (b if me == a else a)
    return "pair/" + "/".join(sorted([a, b]))


def copy_id(sender, request_id):
    return "mcp-" + digest(sender, request_id)[:32]


def valid_turn(data, talk):
    """Verify against the same immutable record used to render the room, including closing notices."""
    meta = data.get("meta") or {}
    sender, recipient = data["from"], data["to"]
    if sender not in talk["members"] or recipient not in talk["members"] or sender == recipient:
        return None
    op = meta.get("talk_op")
    if not isinstance(op, str) or data["id"] != copy_id(sender, talks.copy_key(op, recipient)):
        return None
    if op == talk.get("closed_op") and sender == talk.get("closed_by") and meta.get("talk_to") is None:
        return op
    turn = talk["_by_operation"].get(op)
    if not turn or turn["by"] != sender or turn["to"] != meta.get("talk_to"):
        return None
    members = talk["members"][: turn.get("audience")]
    if sender in members and recipient in members:
        return op
    return None


def receipt(data):
    ack = data.get("ack") or {}
    info = {
        "to": data["to"],
        "id": data["id"],
        "state": mail.state(data),
        "at": stamp(ack.get("ts")),
        "by": text(ack.get("by"), 180),
    }
    if data["to"].startswith("lane:"):
        info["state"] = lanes.lane_message_state(data)
    return info


def excerpt(body, limit=152):
    # A short preview, kept separate from the subject and never used for addressing.
    snippet = text(body, limit + 1)
    if len(body) <= limit:
        return snippet
    return snippet[:limit].rstrip() + "…"


def summary(data):
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    urgency = meta.get("urgency")
    return {
        "id": data["id"],
        "from": data["from"],
        "to": data["to"],
        "kind": text(data.get("kind"), 20),
        "subject": text(data.get("subject")),
        "time": stamp(data.get("ts")),
        "thread": text(data.get("thread"), 180),
        "parent": text(data.get("in_reply_to"), 128),
        "urgency": urgency if urgency in ("fyi", "next-turn", "now") else "next-turn",
        "receipts": [receipt(data)],
        "attention": bool(mail.needs_attention(data)),
    }


def row_token(row):
    # Keep the private read cursor bounded even for long addresses and ids.
    return digest(row["key"])[:24]


def valid_cursor(cursor):
    return (
        isinstance(cursor, dict)
        and type(cursor.get("at")) is int
        and isinstance(cursor.get("ids"), list)
        and 0 < len(cursor["ids"]) <= MAX_MESSAGES
        and all(isinstance(key, str) and re.fullmatch("[a-f0-9]{24}", key) for key in cursor["ids"])
    )


def direct_cursor(items):
    """Only the final second can receive another tied message at the live end."""
    at = items[-1]["time"]
    ids = []
    for row in reversed(items):
        if row["time"] != at:
            break
        ids.append(row_token(row))
    return {"at": at, "ids": ids[::-1]}


def order_messages(items, previous=None):
    """Keep replies behind their actual parent for second-resolution timestamps.

    A copied id is only a parent if both endpoints match. Ignore cycles and missing
    references rather than dropping rows from partially archived conversations.
    """
    # Preserve the order already shown within the last second. Newly discovered
    # messages sort after it even if their random ids compare lower.
    if previous:
        rank = {key: i for i, key in enumerate(previous["ids"])}

        def position(row):
            index = rank.get(row_token(row), len(rank)) if row["time"] == previous["at"] else 0
            return row["time"], index, row["key"]

        items.sort(key=position)
    else:
        items.sort(key=lambda row: (row["time"], row["key"]))
    by_id = {(r["to"], r["from"], r["id"]): i for i, r in enumerate(items)}
    edges = collections.defaultdict(list)
    available = []
    for i, r in enumerate(items):
        p = by_id.get((r["from"], r["to"], r["parent"])) if r["parent"] else None
        if p is not None and items[p]["time"] == r["time"] and p != i:
            edges[p].append(i)
        else:
            available.append(i)
    if not edges:
        return
    ordered = []
    while available:
        i = heapq.heappop(available)
        ordered.append(i)
        for child in edges[i]:
            heapq.heappush(available, child)
    if len(ordered) != len(items):
        unresolved = set(range(len(items))).difference(ordered)
        ordered.extend(sorted(unresolved))
    items[:] = [items[i] for i in ordered]


def body_view(data):
    limit = 64000
    ack = data.get("ack") or {}
    history = data.get("receipt_history") or []
    normalized = data["body"].replace("\r\n", "\n").replace("\r", "\n")
    return {
        "body": text(normalized, limit),
        "files": data.get("_studio_files", []),
        "clipped": len(normalized) > limit,
        "bodyStamp": digest(data["body"]) if len(normalized) > limit else None,
        "note": text(ack.get("note"), 2000),
        "history": [
            {
                "by": text(r.get("by"), 180),
                "state": text(r.get("state"), 20),
                "at": stamp(r.get("ts")),
                "note": text(r.get("note"), 1500),
            }
            for r in history[-15:]
            if isinstance(r, dict)
        ]
        if isinstance(history, list)
        else [],
    }


@dataclass
class Box:
    """One published inbox or archive, already filtered to this Reader's selection."""

    version: tuple
    count: int = 0
    size: int = 0
    entries: dict = field(default_factory=dict)
    outside: set = field(default_factory=set)
    incomplete: bool = False


class Reader:
    def __init__(self, root, me, selected, lane_slugs, seen=None):
        self.root, self.me = root, me
        self.selected = list(selected)
        self.allowed = set(selected) | {me}
        self.slugs = list(lane_slugs)
        self.versions = None
        self.boxes = {}
        self.revision = 0
        self.views = {}
        self.sources = {}
        self.rooms = []
        self.records = {}
        self.lanes = []
        self.partial = False
        self.turns = {}
        self.reads = 0
        self.outside = set()
        self.hidden_rooms = {}
        self.tails = {
            rid: cursor for rid, cursor in (seen or {}).items() if rid.startswith("direct/") and valid_cursor(cursor)
        }

    def locations(self):
        for addr in [*self.selected, self.me, *(lanes.lane_address(s) for s in self.slugs)]:
            for sub in ("inbox", "done"):
                for directory in reversed(mail.boxes(addr, sub)):
                    yield addr, sub, directory

    def fingerprint(self):
        paths = [p for _, _, p in self.locations()]
        paths += [self.root / ".talks", *(lanes.manifest_path(s) for s in self.slugs)]
        return tuple(directory_version(p) for p in paths)

    def scan(self, force=False):
        versions = self.fingerprint()
        if not force and self.versions == versions:
            return False
        self.views, self.sources, self.turns, self.records, self.partial = {}, {}, {}, {}, False
        self.rooms, self.lanes = [], []
        self.outside.clear()
        self.hidden_rooms.clear()
        self.reads += 1
        self._talks()
        self._lanes()
        valid_lanes = {lane["address"] for lane in self.lanes}
        # Crossmail publishes messages with os.replace. Cache complete boxes by
        # directory identity & modification time, never by message id alone. A new
        # selection gets a new Reader. Manual refresh and write validation bypass it.
        previous, self.boxes = self.boxes if not force else {}, {}
        count = total = 0
        locations = list(self.locations())
        talks_changed = not self.versions or versions[len(locations)] != self.versions[len(locations)]
        # The inbox must precede done. Archiving publishes done before unlinking the inbox copy.
        for (addr, sub, directory), version in zip(locations, versions):
            if addr.startswith("lane:") and addr not in valid_lanes:
                continue
            if version is None:
                continue
            if not safe_tree(self.root, directory):
                self.partial = True
                continue
            box = previous.get(directory)
            if (
                not box
                or box.version != version
                or (addr == self.me and talks_changed)
                or box.count > MAX_MESSAGES - count
                or box.size > MAX_BYTES - total
            ):
                box = self._box(addr, sub, directory, version, MAX_MESSAGES - count, MAX_BYTES - total)
            self.records.update(box.entries)
            self.outside.update(box.outside)
            if count + box.count > MAX_MESSAGES or total + box.size > MAX_BYTES:
                self.partial = True
                break
            self.partial |= box.incomplete
            if not box.incomplete:
                self.boxes[directory] = box
            count += box.count
            total += box.size
        self._group()
        self.versions = versions
        self.revision += 1
        return True

    def _box(self, addr, sub, directory, version, max_count, max_bytes):
        box = Box(version)
        try:
            for path in directory.iterdir():
                if not path.name.endswith(".json") or path.name.startswith("."):
                    continue
                box.count += 1
                if box.count > max_count:
                    break
                try:
                    info = path.lstat()
                    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
                        raise ValueError("not a message")
                    box.size += info.st_size
                    if box.size > max_bytes:
                        break
                    data = mail.envelope(path)
                    if data["to"] != addr:
                        raise ValueError("recipient mismatch")
                    if addr == self.me:
                        # Keep only addresses for messages beyond the visible workspace.
                        if data["from"] not in self.allowed:
                            box.outside.add(exact(data["from"]))
                        meta = data.get("meta")
                        if isinstance(meta, dict) and isinstance(meta.get("talk"), str):
                            hidden = self.hidden_rooms.get(meta["talk"])
                            if hidden and valid_turn(data, hidden):
                                box.outside.update(set(hidden["members"]) - self.allowed)
                    if data["from"] not in self.allowed and not addr.startswith("lane:"):
                        continue
                    if data.get("kind") != "ack":
                        attachments.normalize(data, self.root, self.me)
                        box.entries[(addr, data["id"])] = data
                except FileNotFoundError:
                    if sub != "inbox":
                        box.incomplete = True
                except BAD_ROW:
                    box.incomplete = True
        except BAD_ROW:
            box.incomplete = True
        return box

    def _talks(self):
        directory = self.root / ".talks"
        if not safe_tree(self.root, directory):
            self.partial = True
            return
        if not directory.is_dir():
            return
        total = 0
        for n, path in enumerate(directory.glob("talk-*.json"), start=1):
            if n > MAX_MESSAGES:
                self.partial = True
                break
            try:
                if not talks.ID.fullmatch(path.stem) or not file_ok(path):
                    raise ValueError("bad talk")
                total += path.stat().st_size
                if total > MAX_BYTES:
                    self.partial = True
                    break
                data = talks.load(path.stem)
                if not set(data["members"]) <= self.allowed and self.me not in data["members"]:
                    continue
                if not 2 <= len(set(data["members"])) == len(data["members"]) <= 6:
                    raise ValueError("members")
                # Limits bound automatic replies, not lifetime human turns.
                # Bound the read by the same file and message limits as mail.
                if not isinstance(data["topic"], str) or not 1 <= len(data["turns"]) <= MAX_MESSAGES:
                    raise ValueError("topic")
                if not (
                    isinstance(data.get("until"), (float, int))
                    and 0 < data["until"] < 1e11
                    and math.isfinite(data["until"])
                    and type(data.get("max_turns")) is int
                    and len(data["turns"]) <= data["max_turns"] <= len(data["turns"]) + 40
                ):
                    raise ValueError("expiry")
                data["_by_operation"] = {t["op"]: t for t in data["turns"]}
                if len(data["_by_operation"]) != len(data["turns"]):
                    raise ValueError("duplicated turn")
                if not all(
                    type(t.get("audience", 2)) is int
                    and 2 <= t.get("audience", 2) <= len(data["members"])
                    and t["by"] in data["members"][: t.get("audience")]
                    and t["to"] in data["members"][: t.get("audience")]
                    and t["by"] != t["to"]
                    and isinstance(t["op"], str)
                    and re.fullmatch("[a-f0-9]{24}", t["op"])
                    for t in data["turns"]
                ):
                    raise ValueError("turn")
                if data.get("closed_by") and (
                    data["closed_by"] not in data["members"] or not isinstance(data.get("closed_op"), str)
                ):
                    raise ValueError("closure")
                talks.status(data)
                if not set(data["members"]) <= self.allowed:
                    if all(exact(a) == a for a in data["members"]):
                        self.hidden_rooms[data["id"]] = data
                    continue
                self.turns[data["id"]] = data
            except BAD_ROW:
                self.partial = True

    def _lanes(self):
        for slug in self.slugs:
            path = lanes.manifest_path(slug)
            try:
                if not safe_tree(self.root, path) or not file_ok(path):
                    raise ValueError("lane unavailable")
                item = lanes.load_manifest(slug)
                history = [
                    {
                        "action": text(h.get("action"), 36),
                        "when": stamp(h.get("ts")),
                        "owner": text(h.get("owner"), 180),
                        "by": text(h.get("by"), 180),
                        "reason": text(h.get("reason"), 480),
                    }
                    for h in item["history"][-10:]
                    if isinstance(h, dict)
                ]
                self.lanes.append(
                    {
                        "slug": slug,
                        "address": lanes.lane_address(slug),
                        "owner": item["owner"],
                        "version": item["version"],
                        "history": history,
                        "pending": 0,
                        "claimed": 0,
                    }
                )
            except BAD_ROW:
                self.partial = True

    def _group(self):
        groups = {lane["address"]: lane for lane in self.lanes}
        headers = {}
        for peer in self.selected:
            headers[thread_id(peer, self.me, self.me)] = {"type": "direct", "members": [peer, self.me]}
        for lane in self.lanes:
            headers[lane["address"]] = {"type": "lane", "members": [], "title": lane["slug"]}
        operations = collections.defaultdict(list)
        for key, data in self.records.items():
            addr, mid = key
            try:
                meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
                if "talk" in meta:
                    tid = meta["talk"]
                    talk = self.turns.get(tid)
                    if talk and (op := valid_turn(data, talk)):
                        operations[(tid, op)].append(data)
                    elif talk or not isinstance(tid, str):
                        self.partial = True
                    continue
                row = summary(data)
                if addr in groups:
                    rid = addr
                    job = data.get("claim") or {}
                    row["claimedBy"] = text(job.get("by"), 180)
                    seen_by = data.get("seen_by") or {}
                    if not isinstance(seen_by, dict):
                        raise ValueError("invalid views")
                    row["seen"] = [text(k, 180) for k in seen_by]
                    if lanes.is_unclaimed_open(data):
                        groups[addr]["pending"] += 1
                    elif job.get("state") == "accepted":
                        groups[addr]["claimed"] += 1
                else:
                    if data["from"] == addr == self.me:
                        continue
                    rid = thread_id(data["from"], addr, self.me)
                    headers.setdefault(rid, {"type": "pair", "members": sorted({data["from"], addr})})
                row["key"] = addr + "/" + mid
                self.views.setdefault(rid, []).append(row)
                self.sources[row["key"]] = data
            except BAD_ROW:
                self.partial = True
        for tid, talk in self.turns.items():
            headers[tid] = {
                "type": "talk",
                "title": text(talk["topic"], 160),
                "members": talk["members"],
                "until": talk["until"] * 1000,
                "left": max(0, talk["max_turns"] - len(talk["turns"])),
                "state": talks.status(talk),
            }
            turns = list(talk["turns"])
            if talk.get("closed_by"):
                turns.append(
                    {
                        "op": talk.get("closed_op"),
                        "by": talk["closed_by"],
                        "to": None,
                        "at": talk.get("closed_at"),
                    }
                )
            previous = None
            for turn in turns:
                audience = talk["members"][: turn.get("audience")]
                added = audience[-1] if previous is not None and len(audience) > previous else None
                previous = len(audience)
                if self.me in talk["members"] and self.me not in audience:
                    continue
                copies = operations.get((tid, turn["op"]), [])
                if len(copies) != len(audience) - 1:
                    self.partial = headers[tid]["incomplete"] = True
                if not copies:
                    continue
                if len({c["body"] for c in copies}) > 1 or not all(
                    c.get("_studio_files") == copies[0].get("_studio_files") for c in copies
                ):
                    self.partial = headers[tid]["incomplete"] = True
                    continue
                data = next((d for d in copies if d["to"] == turn["to"]), copies[0])
                try:
                    row = summary(data)
                    row["key"] = tid + "/" + turn["op"]
                    row["target"] = turn["to"]
                    if added:
                        row["invited"] = added
                    row["time"] = stamp(turn.get("at"))
                    row["receipts"] = [receipt(c) for c in copies]
                    row["closing"] = turn["to"] is None
                    mine = next((c for c in copies if c["to"] == self.me), None)
                    row["mine"] = mine is not None
                    if mine and not row["closing"]:
                        row["replyId"] = mine["id"]
                    self.views.setdefault(tid, []).append(row)
                    self.sources[row["key"]] = data
                except BAD_ROW:
                    self.partial = True
        for rid, room in headers.items():
            items = self.views.setdefault(rid, [])
            if room["type"] == "direct" and items:
                order_messages(items, self.tails.get(rid))
                tail = self.tails[rid] = direct_cursor(items)
                if len(tail["ids"]) > 1:
                    # Even if a delayed parent must sort before a previously
                    # rendered reply, its arrival invalidates the old page.
                    items[-1]["readStamp"] = digest(*tail["ids"])
            elif room["type"] != "talk":
                order_messages(items)
            for item in items:
                item["room"] = rid
            if items:
                items[-1]["preview"] = excerpt(self.sources[items[-1]["key"]]["body"])
            room.update(id=rid, count=len(items), last=items[-1] if items else None)
            self.rooms.append(room)
        self.rooms.sort(key=lambda r: (-((r["last"] or {}).get("time", 0)), r["id"]))

    def body(self, room, key, stamp_value, offset):
        check(
            room in self.views and any(r["key"] == key for r in self.views[room]),
            "The original message is no longer in this workspace.",
        )
        raw = self.sources[key]["body"]
        check(stamp_value and digest(raw) == stamp_value, "The original message changed. Reopen it.")
        value = raw.replace("\r\n", "\n").replace("\r", "\n")
        check(type(offset) is int and 0 <= offset < len(value) and offset % 64000 == 0)
        return {"body": text(value[offset : offset + 64000], 64000), "offset": offset, "length": len(value)}

    def original(self, room, sender, recipient, parent):
        """Only quote a visible message in the reverse direction of this same conversation."""
        if not parent:
            return None
        if room in self.turns:
            # Each participant has a distinct copy. Quote only the copy addressed
            # to this speaker, and link to the single rendered turn for the room.
            original = self.records.get((sender, parent))
            if not original or not isinstance(original.get("meta"), dict) or original["meta"].get("talk") != room:
                return None
            op = valid_turn(original, self.turns[room])
            if not op:
                return None
            key = room + "/" + op
            if key not in self.sources or self.sources[key]["body"] != original["body"]:
                return None
        elif room.startswith(("direct/", "pair/")) and thread_id(recipient, sender, self.me) == room:
            key = sender + "/" + parent
            original = self.sources.get(key)
        else:
            return None
        if original and original["from"] == recipient and original["to"] == sender:
            return {
                "parentPreview": excerpt(original["body"]) or text(original.get("subject")),
                "parentKey": key,
            }
        return None

    def detail(self, room, before=None, around=None, after=None, topic=None):
        check(room in self.views, "This conversation is no longer in your selection.")
        rows = self.views[room]
        # Filter the whole pair before paging. Use the raw label as the grouping key,
        # never its sanitized / shortened presentation, which can collide.
        topics = []
        other_topics = 0
        if room.startswith("pair/"):

            def raw(row):
                label = self.sources[row["key"]].get("thread")
                return label if isinstance(label, str) else ""

            counts = collections.Counter(raw(row) for row in reversed(rows))
            # A high-volume automated pair can have a fresh tag for every message.
            # Keep this menu bounded while retaining any anchored or selected tag.
            tags = list(counts)[:100]
            if around:
                hit = next((raw(row) for row in rows if row["key"] == around), None)
                if hit is not None and hit not in tags:
                    tags.append(hit)
            if topic is not None:
                selected = next((tag for tag in counts if digest(tag) == topic), None)
                check(selected is not None, "This thread is no longer in this conversation.")
                if selected not in tags:
                    tags.append(selected)
                rows = [row for row in rows if raw(row) == selected]
            other_topics = len(counts) - len(tags)
            display = collections.Counter(text(tag, 90) or "Untagged" for tag in tags)
            for tag in tags:
                label = text(tag, 90) or "Untagged"
                key = digest(tag)
                if display[label] > 1:
                    label += " · " + key[:6]
                topics.append({"key": key, "label": label, "count": counts[tag]})
        else:
            check(topic is None)
        end = len(rows)
        check(sum(bool(v) for v in (before, around, after)) <= 1)
        if before or around or after:
            index = next((i for i, r in enumerate(rows) if r["key"] == (before or around or after)), None)
            check(index is not None, "This message changed. Reopen the conversation.")
            end = index if before else index + 1
        # Always include a search hit. Grow a contiguous window around it, even
        # when a single large message dominates the page's text budget.
        items = collections.deque()
        start, total = end, 0
        earlier = bool(not after and start > 0)
        later = bool((after or around) and end < len(rows))
        while len(items) < PAGE_SIZE and (earlier or later):
            right = later and (not earlier or len(items) % 2 == 1)
            row = rows[end if right else start - 1]
            detail = body_view(self.sources[row["key"]])
            if row["parent"]:
                detail.update(self.original(room, row["from"], row["to"], row["parent"]) or {})
            size = len(detail["body"]) + sum(len(h["note"]) for h in detail["history"])
            if items and total + size > 220000:
                if right:
                    later = False
                else:
                    earlier = False
                continue
            total += size
            if right:
                items.append(row | detail)
                end += 1
                later = end < len(rows)
            else:
                items.appendleft(row | detail)
                start -= 1
                earlier = start > 0
        return {
            "id": room,
            "items": list(items),
            "earlier": start > 0,
            "later": end < len(rows),
            "topics": topics,
            "otherTopics": other_topics,
            "latest": rows[-1]["key"] if rows else None,
        }

    def find(self, query, rooms=None):
        needle = text(query, 160).casefold()
        check(needle, "Type a phrase to search.")
        found = []
        if rooms is not None:
            check(isinstance(rooms, list) and all(isinstance(r, str) for r in rooms))
            rooms = set(rooms)
        for room in self.rooms:
            if rooms is not None and room["id"] not in rooms:
                continue
            for row in reversed(self.views[room["id"]]):
                d = self.sources[row["key"]]
                if any(needle in value.casefold() for value in (row["subject"], row["thread"], d["body"])):
                    found.append(row)
        matches = []
        for row in sorted(found, key=lambda r: -r["time"])[:100]:
            body = self.sources[row["key"]]["body"]
            pos = body.casefold().find(needle)
            start = max(0, pos - 52)
            matches.append(row | {"preview": ("…" if start else "") + excerpt(body[start:])})
        return matches
