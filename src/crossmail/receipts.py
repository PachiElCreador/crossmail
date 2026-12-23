"""Proof of delivery: a message is received only when the receiver's own transcript shows it."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

from . import lanes, store


FRAMING = "Peer agent mail,"
BLOCK = re.compile(
    r'^<crossmail nonce="(?P<nonce>[0-9a-f]{8})" id="(?P<id>[A-Za-z0-9_-]+)" '
    r'from="(?P<sender>[^"\n]+)" [^\n]*>\n.*?^</crossmail nonce="(?P=nonce)">(?=\n|$)',
    re.M | re.S,
)
REOFFER = 20  # seconds; the slowest repeat measured was 13


def offer(addr, items, limit=3):
    """(what this hook call delivers, how many wait). Call under store.locked(). Parallel tool calls run one hook
    each before the transcript records the first delivery: without this note every one hands over the same mail.
    It only delays a repeat; an offer that never reached the conversation is made again after REOFFER."""
    path = store.root() / (".offers-" + hashlib.sha256(addr.encode()).hexdigest() + ".json")
    now = time.time()
    try:
        noted = {k: v for k, v in json.loads(path.read_text(encoding="utf-8")).items() if 0 <= now - v < REOFFER}
    except (OSError, ValueError, TypeError, AttributeError):
        noted = {}  # unreadable: a repeat is better than silence
    fresh = [d for d in items if d["id"] not in noted]
    if fresh:
        store.atomic_json(path, noted | {d["id"]: now for d in fresh[:limit]})
    return fresh[:limit], max(len(fresh) - limit, 0)


def mark_received(addr, mid):
    """Delivery receipt; only called with evidence that the receiver's conversation holds the message."""
    try:
        result = subprocess.run(
            store.cli_command("ack", mid, "--me", addr, "--state", "received"),
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def transcript_for(sid, path=None):
    if path:
        return Path(path) if Path(path).is_file() else None
    # A missing record in a selected profile does not authorize a receipt from a different profile.
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    found = sorted(base.glob(f"projects/*/{sid}.jsonl"))
    return found[0] if len(found) == 1 else None


def tag_attrs(text, tag):
    """Attributes of the OUTER wrapper only: the text must start with the tag (nested/quoted ones don't count)."""
    match = re.match(r"<" + tag + r'((?:\s+[a-z_-]+="[^"]*")*)\s*>', text)
    return dict(re.findall(r'([a-z_-]+)="([^"]*)"', match[1])) if match else None


def consumed_ids(path, items, sid, transport, server=None, tail=8 << 20):
    """Ids whose delivery is structurally IN this session's conversation, by this transport.

    channel: Claude's own record of a channel event, i.e. a user entry or queued_command attachment
    with isMeta and origin {kind: channel, server}, whose outer <channel> carries source=server,
    the envelope's canonical sender and its id. hook: a hook_additional_context attachment from
    PostToolUse/UserPromptSubmit whose text is our framing and whose column-0 <crossmail> block
    carries the id and canonical sender. Human quotes, other sources/sessions, summaries, nested
    body tags and queue-operation enqueue records are never evidence.
    """
    want = {d["id"]: d["from"] for d in items}
    if not path or not want:
        return set()
    # Known limit: this scans the tail only; a message delivered >8 MB of transcript ago is simply re-offered once.
    with open(path, "rb") as handle:
        handle.seek(max(0, handle.seek(0, 2) - tail))
        lines = handle.read().decode("utf-8", "ignore").split("\n")
    found = set()
    for line in lines:
        if not any(mid in line for mid in want):
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("sessionId") != sid or entry.get("isCompactSummary"):
            continue
        att = entry.get("attachment") or {}
        if transport == "channel":
            if entry.get("type") == "user" and entry.get("isMeta") is True:
                origin, text = entry.get("origin") or {}, (entry.get("message") or {}).get("content")
            elif att.get("type") == "queued_command" and att.get("isMeta") is True:
                origin, text = att.get("origin") or {}, att.get("prompt")
            else:
                continue
            if origin != {"kind": "channel", "server": server} or not isinstance(text, str):
                continue
            attrs = tag_attrs(text, "channel") or {}
            mid = attrs.get("message_id")
            if attrs.get("source") == server and mid in want and attrs.get("sender") == want[mid]:
                found.add(mid)
        elif (
            transport == "hook"
            and att.get("type") == "hook_additional_context"
            and att.get("hookEvent") in {"PostToolUse", "UserPromptSubmit"}
        ):
            for text in att.get("content") or []:
                if not isinstance(text, str) or not text.startswith(FRAMING):
                    continue
                for block in BLOCK.finditer(text):
                    if want.get(block["id"]) == block["sender"]:
                        found.add(block["id"])
    return found


def confirm_item_delivery(addr, data):
    """Confirm transcript delivery: direct mail -> received; owned-lane mail -> seen_by[addr]."""
    to_addr = data.get("to") or ""
    if lanes.is_lane(to_addr):
        try:
            return lanes.mark_seen(lanes.lane_slug(to_addr), data["id"], addr)
        except (OSError, ValueError, TypeError):
            return False
    return mark_received(addr, data["id"])


def confirm_received(addr, path, items, transport, server=None):
    """Mark received only what the transcript proves; a failed receipt is not counted."""
    sid = addr.split(":", 1)[1]
    by_id = {d["id"]: d for d in items}
    return {mid for mid in consumed_ids(path, items, sid, transport, server) if confirm_item_delivery(addr, by_id[mid])}
