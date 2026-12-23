"""Studio-local editor state. Drafts never change the mailbox or become automatic sends."""

from __future__ import annotations

import json

import attachments

from core import Problem, check, digest, mail, text
from reader import thread_id


def key_for(form, reader):
    if form.startswith("new/"):
        # One new-message draft per chosen team. Returning to another selection
        # cannot expose an old question to a new recipient or overwrite its draft.
        return digest("new", *sorted(reader.selected)) + "/" + form
    return form


def validate(form, data, reader):
    check(isinstance(form, str) and isinstance(data, dict))
    members = set(reader.selected)
    # An invitation outside this selection can hide the room during autosave.
    # Keep the operator's own edit private. visible() still requires a visible room.
    talk = reader.turns.get(form) or reader.hidden_rooms.get(form)
    if form.startswith("new/"):
        initial = form[4:].split("/") if form[4:] else []
        check(len(initial) <= 5 and set(initial) <= members)
    else:
        check(form in reader.views or talk)
        check(form.startswith(("direct/", "talk-", "lane:")))
        if talk:
            check(reader.me in talk["members"])
    body = data.get("body", "")
    topic = data.get("title", "")
    check(isinstance(body, str) and len(body) <= 32000 and isinstance(topic, str) and len(topic) <= 160)
    to = data.get("to", [])
    check(isinstance(to, list) and len(to) == len(set(to)) <= 5 and set(to) <= members)
    level = data.get("urgency", "next-turn")
    kind = data.get("kind", "message")
    check(level in ("fyi", "next-turn") and kind in ("message", "question", "dispatch"))
    result = {
        "body": body,
        "title": topic,
        "to": to,
        "separate": data.get("separate") is True,
        "urgency": level,
        "kind": kind,
    }
    if data.get("files"):
        attachments.validate(data["files"])
        result["files"] = data["files"]
    if talk and data.get("audience"):
        audience = data["audience"]
        check(
            isinstance(audience, list)
            and len(set(audience)) == len(audience) <= 5
            and set(audience) <= members
            and set(audience) <= set(talk["members"])
        )
        result["audience"] = audience
    if data.get("target"):
        target = data["target"]
        check(target in members and talk and target in talk["members"])
        result["target"] = target
    if data.get("parent"):
        check(form.startswith("direct/") or (talk and result.get("target")))
        result["parent"] = mail.message_id(data["parent"])
    return result


def visible(store, reader, staged=()):
    prefix = key_for("new/", reader).removesuffix("new/")
    hidden = {(r.get("draftKey"), r.get("draftStamp")) for r in staged if not r.get("complete")}
    result = {}
    for key, data in store.prefs.get("drafts", {}).items():
        form = key.removeprefix(prefix)
        if form not in reader.views and not form.startswith("new/"):
            continue
        try:
            entry = validate(form, data, reader)
            if (key, digest(json.dumps(entry, sort_keys=True))) not in hidden:
                result[form] = entry
        except (Problem, ValueError, TypeError):
            continue
    return result


def save(store, reader, form, data):
    entry = validate(form, data or {}, reader)
    key = key_for(form, reader)
    drafts = dict(store.prefs.get("drafts", {}))
    before = drafts.get(key, {}).get("files", [])
    if entry["body"] or entry["title"] or entry.get("files"):
        drafts[key] = entry
    else:
        drafts.pop(key, None)
    if drafts != store.prefs.get("drafts", {}):
        store.save(drafts=drafts)
    return [f for f in before if f not in entry.get("files", [])]


def attach(store, reader, record, form):
    """Track only the specific draft the operator sent. A later edit must survive a retry."""
    if form is None:
        return
    entry = visible(store, reader).get(form)
    check(entry, "Save this draft before reviewing the message.")
    files = record.get("files", [])
    check(entry.get("files", []) == files, "The attachments changed. Review the message again.")
    body = text(entry["body"], 32000)
    if files and not body.strip():
        body = attachments.fallback(files)
    check(body == record["body"], "The draft changed. Review the message again.")
    if form.startswith("new/"):
        if record["action"] == "say":
            check(
                len(entry["to"]) >= 2 and entry["to"][0] == record["target"] and set(entry["to"]) == set(record["to"]),
                "The room audience changed. Check the recipients and first reply.",
            )
        else:
            check(record["action"] in ("direct", "separate", "room") and entry["to"] == record["to"])
        if len(entry["to"]) > 1:
            check(
                (record["action"] == "separate") == entry["separate"],
                "Check the audience. This draft was saved with a different sharing option.",
            )
        if record["action"] == "room":
            check(not entry["title"].strip() or entry["title"].strip() == record["title"])
    else:
        check(form == record["room"] and record["action"] in ("direct", "say", "lane"))
        if record["action"] == "direct":
            check(form == thread_id(record["to"][0], reader.me, reader.me))
            check(entry.get("parent") == record.get("parent"))
        if record["action"] == "say":
            check(entry.get("target") == record.get("target"))
            check(entry.get("parent") == record.get("parent"))
    if record["action"] in ("lane", "direct"):
        check(entry["kind"] == record["kind"])
    if record["action"] in ("separate", "direct"):
        check(entry["urgency"] == record["urgency"])
    record["draftKey"] = key_for(form, reader)
    record["draftStamp"] = digest(json.dumps(entry, sort_keys=True))


def release(store, record):
    """Called after a durable outbox entry exists and before the first mail write."""
    key = record.get("draftKey")
    if key is None:
        return
    drafts = dict(store.prefs.get("drafts", {}))
    if key in drafts and digest(json.dumps(drafts[key], sort_keys=True)) == record.get("draftStamp"):
        drafts.pop(key)
        store.save(drafts=drafts)
