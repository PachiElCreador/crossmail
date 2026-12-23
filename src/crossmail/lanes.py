"""Logical lane mailboxes (lane:<slug>) for cross-session and cross-harness continuity.

Reuses the repository's existing .agents/mail/ root, flock lock, and atomic JSON writes.
No extra daemon, no parallel task board. Direct session mail stays private and uninherited.
"""

from datetime import datetime
import difflib
import hashlib
import json
import os
import re
import subprocess
import time
import uuid

from . import herdr, store

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")
CLAIM_STATES = ("accepted", "completed", "rejected")
TERMINAL = {"completed", "rejected"}
ACTION_KINDS = {"dispatch", "question", "correction"}
OPS_LIMIT = 50
ABANDONED_AFTER = 1800  # seconds without a word before a claim whose session cannot be checked may be taken over


def is_lane(value):
    return isinstance(value, str) and value.startswith("lane:")


def lane_slug(value):
    if not isinstance(value, str):
        raise ValueError("lane name must be a string")
    raw = value[5:] if value.startswith("lane:") else value
    if not SLUG_RE.fullmatch(raw):
        raise ValueError("lane slug must be 3-64 lowercase letters, digits, or hyphens (e.g. csv-export)")
    return raw


def lane_address(value):
    return "lane:" + lane_slug(value)


def require_session_address(value, label="address"):
    canonical = store.address(value)
    if is_lane(canonical):
        raise ValueError(f"{label} must be a session address, never a lane: {canonical}")
    if store.uuid_prefix(canonical):
        raise ValueError(f"{label} must use a complete session ID: {canonical}")
    return canonical


def lane_dir(slug):
    return store.root() / ("lane_" + lane_slug(slug))


def manifest_path(slug):
    return lane_dir(slug) / "lane.json"


def _has_any_entries(directory):
    if not directory.is_dir():
        return False
    return any(directory.iterdir())


def _validate_manifest(slug, data):
    if not isinstance(data, dict):
        raise ValueError("lane manifest must be a JSON object")
    if data.get("slug") != slug:
        raise ValueError("lane manifest slug mismatch")
    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("lane manifest version must be a positive integer")
    if "owner" not in data:
        raise ValueError("lane manifest must declare an owner or explicit null")
    owner = data["owner"]
    if owner is not None:
        if not isinstance(owner, str):
            raise ValueError("lane manifest owner must be a session address or null")
        canonical = require_session_address(owner, "lane owner")
        if canonical != owner:
            raise ValueError("lane manifest owner is not canonical")
    history = data.get("history")
    if not isinstance(history, list):
        raise ValueError("lane manifest history must be a list")
    ops = data.get("ops")
    if "ops" in data and not isinstance(ops, dict):
        raise ValueError("lane manifest ops must be an object")
    refs = data.get("refs")
    if refs is not None and (not isinstance(refs, list) or any(not isinstance(r, str) for r in refs)):
        raise ValueError("lane manifest refs must be a list of strings")
    return data


def inspect_state(slug):
    """Distinguish nonexistent, unassigned, owned, and corrupt_or_orphaned explicitly."""
    slug = lane_slug(slug)
    directory = lane_dir(slug)
    mpath = manifest_path(slug)
    if not mpath.exists():
        if _has_any_entries(directory):
            return "corrupt_or_orphaned", None, "lane directory has entries without lane.json manifest"
        return "nonexistent", None, None
    try:
        data = _validate_manifest(slug, json.loads(mpath.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError) as error:
        return "corrupt_or_orphaned", None, f"invalid lane.json: {error}"
    return ("owned" if data["owner"] is not None else "unassigned"), data, None


def _missing_lane_message(slug):
    base = store.root()
    existing = []
    if base.is_dir():
        for mpath in sorted(base.glob("lane_*/lane.json")):
            cand = mpath.parent.name[5:]
            if SLUG_RE.fullmatch(cand):
                existing.append(cand)
    close = difflib.get_close_matches(slug, existing, n=3, cutoff=0.5)
    sub = [s for s in existing if s not in close and (slug in s or s in slug)]
    suggestions = (close + sub)[:3]
    parts = [f"lane does not exist: lane:{slug}."]
    if suggestions:
        parts.append("Similar lanes: " + ", ".join(f"lane:{s}" for s in suggestions) + ".")
    elif existing:
        shown = ", ".join(f"lane:{s}" for s in existing[:5])
        extra = f" (+{len(existing) - 5} more)" if len(existing) > 5 else ""
        parts.append(f"Existing lanes: {shown}{extra}.")
    parts.append(
        f"Create it first with lanes(action='create', lane='{slug}') "
        f"or crossmail lane create {slug} --me <your-session>."
    )
    return " ".join(parts)


def load_manifest(slug):
    slug = lane_slug(slug)
    st, data, err = inspect_state(slug)
    if st == "nonexistent":
        raise ValueError(_missing_lane_message(slug))
    if st == "corrupt_or_orphaned":
        raise ValueError(f"lane:{slug} is corrupt or orphaned: {err}")
    return data


def _claim_key_path(slug, op_id):
    return lane_dir(slug) / ".claim-keys" / (store.message_id(op_id) + ".json")


def _prune_ops(manifest, limit=OPS_LIMIT):
    """Bound lane.json growth while preserving any op with an unrepaired pending_notify."""
    ops = manifest.get("ops")
    if not isinstance(ops, dict) or len(ops) <= limit:
        return
    pinned = {k for k, v in ops.items() if isinstance(v, dict) and v.get("pending_notify") is not None}
    unpinned = [k for k in ops if k not in pinned]
    keep_recent = set(unpinned[-max(0, limit - len(pinned)) :]) if limit > len(pinned) else set()
    manifest["ops"] = {k: ops[k] for k in ops if k in pinned or k in keep_recent}
    # A closed claim can be retried long after it left this bounded index. Preserve the key
    # before publishing the shorter manifest so hooks need never read the archive.
    for key in ops.keys() - manifest["ops"].keys():
        if isinstance(ops[key], dict) and "id" in ops[key]:
            store.atomic_json(_claim_key_path(manifest["slug"], key), ops[key])


def _op_id(actor, action, request_id):
    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
        raise ValueError("request_id must be a stable key of 1-128 characters")
    return hashlib.sha256(f"{actor}\0{action}\0{request_id}".encode()).hexdigest()[:24]


def _fingerprint(action, params):
    blob = json.dumps({"action": action, "params": params}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()


def is_pure_fyi(data):
    if data.get("requires_ack") or data.get("kind", "message") in ACTION_KINDS:
        return False
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    return meta.get("urgency", "fyi") == "fyi"


def lane_message_state(data):
    claim = data.get("claim")
    if isinstance(claim, dict) and claim.get("state") in CLAIM_STATES:
        return claim["state"]
    seen = data.get("seen_by") if isinstance(data.get("seen_by"), dict) else {}
    if is_pure_fyi(data) and seen:
        return "received"
    return store.state(data)


def is_unclaimed_open(data):
    if data.get("kind") == "ack":
        return False
    if data.get("claim") is not None:
        return False
    if lane_message_state(data) in TERMINAL:
        return False
    seen = data.get("seen_by") if isinstance(data.get("seen_by"), dict) else {}
    if is_pure_fyi(data) and seen:
        return False
    return True


def collect_lane_messages(slug, subs=("inbox", "done")):
    addr = lane_address(slug)
    items, errors = store.collect(addr, subs=subs)
    if "inbox" in subs and "done" not in subs:
        # A terminal write commits before the sender mirrors and inbox unlink.
        # Ignore leftover copies even before the next repair, without reading
        # every historical body in done/ on the regular hook path.
        done = store.box(addr, "done")
        if done.is_dir():
            items = [d for d in items if not (done / (d["id"] + ".json")).exists()]
    return items, errors


def locate_lane_message(slug, mid):
    return store.locate(lane_address(slug), mid)


def _write_fyi_notice(to_addr, notice_id, from_addr, subject, body, thread=""):
    """Idempotently persist an informational FYI notice to a session mailbox under store.locked()."""
    to_addr = require_session_address(to_addr, "notify recipient")
    from_addr = require_session_address(from_addr, "notify sender")
    store.message_id(notice_id)
    data = {
        "id": notice_id,
        "ts": store.now(),
        "from": from_addr,
        "to": to_addr,
        "kind": "message",
        "subject": subject[:240],
        "requires_ack": False,
        "thread": thread,
        "refs": [],
        "in_reply_to": None,
        "meta": {"urgency": "fyi"},
        "body": body,
    }
    for sub in ("done", "inbox"):
        for directory in store.boxes(to_addr, sub):
            path = directory / f"{notice_id}.json"
            if path.exists():
                old = store.envelope(path)
                if any(old.get(k) != v for k, v in data.items() if k != "ts"):
                    raise ValueError("existing lane notice differs from this operation")
                sent = store.box(from_addr, "sent") / path.name
                if not sent.exists():
                    store.remember_sent(old)
                return False
    store.atomic_json(store.box(to_addr, "inbox") / f"{notice_id}.json", data)
    store.remember_sent(data)
    return True


def _repair_pending_notify(slug, manifest, op_id):
    ops = manifest.get("ops") or {}
    entry = ops.get(op_id)
    if not isinstance(entry, dict):
        return False
    pending = entry.get("pending_notify")
    if not isinstance(pending, dict):
        return False
    _write_fyi_notice(
        pending["to"],
        pending["id"],
        pending["from"],
        pending["subject"],
        pending["body"],
        pending.get("thread", ""),
    )
    entry["pending_notify"] = None
    store.atomic_json(manifest_path(slug), manifest)
    return True


def check_session_not_working(addr, role="lane owner", presence_fn=None):
    """Run OUTSIDE store.locked(). Never hold the global mailbox lock during Herdr I/O."""
    if addr is None:
        return "unassigned"
    addr = require_session_address(addr, role)
    if presence_fn is not None:
        status = presence_fn(addr)
    elif os.environ.get("HERDR_ENV") == "1":
        try:
            agents = herdr.herdr_call("list").get("agents")
        except (OSError, ValueError, subprocess.SubprocessError):
            agents = None
        if not isinstance(agents, list):
            status = "unknown"
        else:
            expected_h, expected_sid = addr.split(":", 1)
            matches = [
                a
                for a in agents
                if store.ALIASES.get(a.get("agent"), a.get("agent")) == expected_h
                and ((a.get("agent_session") or {}).get("value") or "") == expected_sid
            ]
            if any(a.get("agent_status") == "working" for a in matches):
                status = "working"
            elif len(matches) == 1:
                raw = matches[0].get("agent_status")
                status = "idle" if raw in {"idle", "done"} else "unknown"
            else:
                status = "unknown"
    else:
        status = "unknown"
    if status == "working":
        raise ValueError(f"conflict: {role} {addr} is currently working; wait or ask for release/handoff")
    return status


def check_owner_not_working(owner_addr, presence_fn=None):
    return check_session_not_working(owner_addr, role="lane owner", presence_fn=presence_fn)


def create_lane(slug, actor, own=False, refs=None, request_id=None):
    slug = lane_slug(slug)
    actor = require_session_address(actor, "actor")
    owner = actor if own else None
    refs = list(refs or [])
    if any(not isinstance(r, str) for r in refs):
        raise ValueError("refs must be strings")
    op_id = _op_id(actor, "create", request_id) if request_id else None
    fp = _fingerprint("create", {"slug": slug, "owner": owner, "refs": refs}) if op_id else None
    with store.locked(timeout=5):
        st, existing, err = inspect_state(slug)
        if st == "corrupt_or_orphaned":
            raise ValueError(f"cannot create lane:{slug}: existing directory is corrupt or orphaned ({err})")
        if st in ("owned", "unassigned"):
            if op_id:
                prior = (existing.get("ops") or {}).get(op_id)
                if isinstance(prior, dict):
                    if prior.get("fingerprint") != fp:
                        raise ValueError("request_id already used with different arguments")
                    return prior["result"]
            raise ValueError(
                f"lane already exists: lane:{slug} (owner={existing['owner']}, version={existing['version']})"
            )
        ts = store.now()
        result = {"slug": slug, "address": lane_address(slug), "version": 1, "owner": owner, "refs": refs}
        manifest = {
            "slug": slug,
            "version": 1,
            "owner": owner,
            "owner_since": ts if owner else None,
            "refs": refs,
            "ops": {op_id: {"fingerprint": fp, "result": result, "pending_notify": None}} if op_id else {},
            "history": [
                {
                    "version": 1,
                    "op_id": op_id,
                    "ts": ts,
                    "action": "create",
                    "by": actor,
                    "owner": owner,
                    "reason": "",
                }
            ],
        }
        store.atomic_json(manifest_path(slug), manifest)
        return result


def send_to_lane(
    slug,
    sender,
    subject,
    body,
    kind="message",
    thread="",
    refs=None,
    in_reply_to=None,
    requires_ack=False,
    meta=None,
    mid=None,
):
    slug = lane_slug(slug)
    sender = require_session_address(sender, "from")
    target = lane_address(slug)
    if kind == "ack":
        raise ValueError("kind=ack cannot be sent to a lane")
    if meta is not None and not isinstance(meta, dict):
        raise ValueError("meta must be a JSON object")
    eff_meta = dict(meta) if isinstance(meta, dict) else {}
    eff_meta.setdefault("urgency", "fyi")
    eff_meta["lane"] = slug
    msg_id = store.message_id(mid) if mid else (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:12])
    data = {
        "id": msg_id,
        "ts": store.now(),
        "from": sender,
        "to": target,
        "kind": kind,
        "subject": subject,
        "requires_ack": bool(requires_ack),
        "thread": thread or slug,
        "refs": list(refs or []),
        "in_reply_to": store.message_id(in_reply_to) if in_reply_to else None,
        "meta": eff_meta,
        "body": body,
        "seen_by": {},
        "claim": None,
    }
    with store.locked(timeout=5):
        manifest = load_manifest(slug)
        # Idempotent retry check against existing lane or session mailboxes.
        for sub in ("done", "inbox"):
            for existing in store.root().glob(f"*/{sub}/{msg_id}.json"):
                old = store.envelope(existing)
                compare_keys = (
                    "id",
                    "from",
                    "to",
                    "kind",
                    "subject",
                    "body",
                    "thread",
                    "refs",
                    "requires_ack",
                    "in_reply_to",
                    "meta",
                )
                if any(old.get(k) != data.get(k) for k in compare_keys):
                    raise ValueError("message id already exists with different content")
                store.remember_sent(old)
                return {
                    "id": msg_id,
                    "to": target,
                    "lane": slug,
                    "stored": True,
                    "state": lane_message_state(old),
                    "lane_owner": manifest["owner"],
                    "notification": "on_resume",
                    "wake": "on_resume",
                }
        store.atomic_json(store.box(target, "inbox") / f"{msg_id}.json", data)
        store.remember_sent(data)
        return {
            "id": msg_id,
            "to": target,
            "lane": slug,
            "stored": True,
            "state": "pending",
            "lane_owner": manifest["owner"],
            "notification": "on_resume",
            "wake": "on_resume",
        }


def list_lanes():
    base = store.root()
    if not base.is_dir():
        return {"lanes": [], "incomplete": False}
    now_ts = time.time()
    lanes_out, incomplete = [], False
    for directory in sorted(base.glob("lane_*")):
        if not directory.is_dir():
            continue
        slug = directory.name[5:]
        if not SLUG_RE.fullmatch(slug):
            incomplete = True
            lanes_out.append({"slug": slug, "state": "corrupt_or_orphaned", "error": "invalid lane directory name"})
            continue
        st, manifest, err = inspect_state(slug)
        if st == "nonexistent":
            continue
        if st == "corrupt_or_orphaned":
            incomplete = True
            lanes_out.append({"slug": slug, "address": lane_address(slug), "state": st, "error": err})
            continue
        items, errs = collect_lane_messages(slug, subs=("inbox",))
        if errs:
            incomplete = True
        unclaimed = [d for d in items if is_unclaimed_open(d)]
        claimed = [d for d in items if isinstance(d.get("claim"), dict) and d["claim"].get("state") not in TERMINAL]
        ages = []
        for d in unclaimed:
            try:
                stamp = datetime.fromisoformat(d["ts"]).timestamp()
                ages.append(max(0, int(now_ts - stamp)))
            except (KeyError, TypeError, ValueError):
                incomplete = True
        lanes_out.append(
            {
                "slug": slug,
                "address": lane_address(slug),
                "state": st,
                "owner": manifest["owner"],
                "version": manifest["version"],
                "unclaimed_count": len(unclaimed),
                "claimed_count": len(claimed),
                "oldest_age_seconds": max(ages) if ages else None,
                "subjects": [
                    d["subject"][:120] for d in sorted(unclaimed, key=lambda x: (str(x.get("ts") or ""), x["id"]))[:5]
                ],
                "claimed": [
                    {
                        "id": d["id"],
                        "subject": d["subject"][:120],
                        "by": d["claim"]["by"],
                        "since": d["claim"].get("at"),
                        "revision": d["claim"].get("revision", 1),
                    }
                    for d in sorted(claimed, key=lambda x: (str((x.get("claim") or {}).get("at") or ""), x["id"]))[:10]
                ],
                "refs": manifest.get("refs") or [],
            }
        )
    return {"lanes": lanes_out, "incomplete": incomplete}


def show_lane(slug, message_id=None):
    slug = lane_slug(slug)
    with store.locked(timeout=5):
        manifest = load_manifest(slug)
        if message_id:
            data = locate_lane_message(slug, message_id)
            return {
                "slug": slug,
                "address": lane_address(slug),
                "owner": manifest["owner"],
                "version": manifest["version"],
                "message": {
                    "id": data["id"],
                    "from": data["from"],
                    "to": data["to"],
                    "ts": data.get("ts"),
                    "kind": data.get("kind", "message"),
                    "subject": data["subject"],
                    "body": data["body"],
                    "thread": data.get("thread"),
                    "in_reply_to": data.get("in_reply_to"),
                    "requires_ack": data.get("requires_ack"),
                    "state": lane_message_state(data),
                    "seen_by": data.get("seen_by") or {},
                    "claim": data.get("claim"),
                },
            }
        items, errs = collect_lane_messages(slug, subs=("inbox", "done"))
        messages = []
        for d in sorted(items, key=lambda x: (str(x.get("ts") or ""), x["id"]), reverse=True):
            st = lane_message_state(d)
            if st in TERMINAL:
                continue
            seen = d.get("seen_by") if isinstance(d.get("seen_by"), dict) else {}
            messages.append(
                {
                    "id": d["id"],
                    "from": d["from"],
                    "ts": d.get("ts"),
                    "kind": d.get("kind", "message"),
                    "subject": d["subject"],
                    "state": st,
                    "claim": d.get("claim"),
                    "seen_by_count": len(seen),
                    "unclaimed": is_unclaimed_open(d),
                }
            )
        return {
            "slug": slug,
            "address": lane_address(slug),
            "state": "owned" if manifest["owner"] else "unassigned",
            "owner": manifest["owner"],
            "owner_since": manifest.get("owner_since"),
            "version": manifest["version"],
            "refs": manifest.get("refs") or [],
            "messages": messages,
            "history": manifest["history"][-10:],
            "incomplete": bool(errs),
        }


def _repair_claim_side_effects(slug, data):
    """Ensure sender ACK mirror, sent copy, and owner/previous-claimer FYIs exist for a committed claim."""
    claim = data.get("claim")
    if not isinstance(claim, dict):
        return False
    store.atomic_json(
        store.box(data["from"], "acks") / f"{data['id']}.json",
        data["ack"] | {"id": data["id"], "subject": data["subject"], "to": data["to"], "lane": slug},
    )
    if (store.box(data["from"], "sent") / f"{data['id']}.json").exists():
        store.remember_sent(data, receipt_only=True)
    notified = False
    notify_prev = claim.get("notify_prev_claimer")
    if isinstance(notify_prev, str) and notify_prev != claim["by"]:
        # the revision too: the same session may take the same message over again, for the same reason
        takeover_id = f"lane-takeover-{slug}-{claim['op_id']}-{claim['claimed_revision']}"
        notified = (
            _write_fyi_notice(
                notify_prev,
                takeover_id,
                claim["by"],
                f"[lane:{slug}] {data['id']} taken over by {claim['by']}",
                f'Session {claim["by"]} took over {data["id"]} ("{data["subject"]}") in lane:{slug} '
                f"(rev {claim['claimed_revision']}).\n"
                f"Reason: {claim.get('reason') or '(none)'}",
                thread=slug,
            )
            or notified
        )
    notify_to = claim.get("notify_owner")
    if isinstance(notify_to, str) and notify_to != claim["by"] and notify_to != notify_prev:
        notice_id = f"lane-claim-{slug}-{claim['op_id']}-{claim['claimed_revision']}"
        notified = (
            _write_fyi_notice(
                notify_to,
                notice_id,
                claim["by"],
                f"[lane:{slug}] {data['id']} claimed by {claim['by']}",
                f'Session {claim["by"]} claimed {data["id"]} ("{data["subject"]}") in lane:{slug}.\n'
                f"Reason: {claim.get('reason') or '(none)'}",
                thread=slug,
            )
            or notified
        )
    if claim["state"] in TERMINAL:
        inbox = store.box(lane_address(slug), "inbox") / f"{data['id']}.json"
        if inbox.exists():
            inbox.unlink()
            store.sync_directory(inbox.parent)
    return notified


def _claim_result(slug, data):
    """Reconstruct the original response from the durable claim, even after handoff."""
    claim = data["claim"]
    notify_prev = claim.get("notify_prev_claimer")
    owner_notified = bool(claim.get("notify_owner") or (notify_prev and notify_prev == claim.get("lane_owner")))
    res = {
        "slug": slug,
        "id": data["id"],
        "claimed_by": claim["by"],
        "state": "accepted",
        "revision": claim["claimed_revision"],  # later updates bump revision; a replay answers as it did
        "lane_owner": claim["lane_owner"],
        "owner_presence": claim["owner_presence"],
        "owner_notified": owner_notified,
        "message": {
            "id": data["id"],
            "from": data["from"],
            "subject": data["subject"],
            "body": data["body"],
            "kind": data.get("kind", "message"),
            "thread": data.get("thread"),
            "in_reply_to": data.get("in_reply_to"),
        },
    }
    if claim.get("taken_over_from"):
        res["taken_over_from"] = claim["taken_over_from"]
        res["prev_claimer_notified"] = bool(notify_prev)
    return res


def _claim_entry(slug, manifest, op_id):
    ops = manifest.get("ops", {})
    if op_id in ops:
        entry = ops[op_id]
    else:
        try:
            entry = json.loads(_claim_key_path(slug, op_id).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
    if not isinstance(entry, dict) or not isinstance(entry.get("fingerprint"), str):
        raise ValueError("invalid lane claim index")
    return entry


def _index_claim(slug, manifest, data):
    # Only the operation index belongs in the routing manifest. Storing message
    # bodies here would force every unrelated hook to parse the full history.
    claim = data["claim"]
    prior = _claim_entry(slug, manifest, claim["op_id"])
    if prior is not None:
        if prior.get("fingerprint") != claim["fingerprint"]:
            raise ValueError("request_id already used with different arguments")
    else:
        ops = manifest.setdefault("ops", {})
        ops[claim["op_id"]] = {"fingerprint": claim["fingerprint"], "id": data["id"]}
        _prune_ops(manifest)
        store.atomic_json(manifest_path(slug), manifest)


def _finish_claim(slug, manifest, data, *, fail_after_commit=False):
    _index_claim(slug, manifest, data)
    if fail_after_commit:
        raise RuntimeError("simulated crash after canonical claim commit")
    _repair_claim_side_effects(slug, data)
    return _claim_result(slug, data)


def _claim_snapshot(slug, manifest, mid, actor, op_id, fp, take_over_from, explicit_key):
    """Read under the lock. A committed claim always precedes new-operation checks."""
    prior = _claim_entry(slug, manifest, op_id)
    if prior is not None and prior.get("fingerprint") != fp:
        raise ValueError("request_id already used with different arguments")
    data = locate_lane_message(slug, mid)
    claim = data.get("claim")
    if claim is None:
        if prior is not None:
            raise ValueError("inconsistent lane claim index")
        if take_over_from is not None:
            raise ValueError(f"conflict: message {mid} is unclaimed; claim it without take_over_from")
        return data, None
    if not isinstance(claim, dict):
        raise ValueError("invalid lane claim")
    if claim.get("by") == actor and claim.get("op_id") == op_id:
        if claim.get("fingerprint") != fp:
            raise ValueError("request_id already used with different arguments")
        return data, _finish_claim(slug, manifest, data)
    if take_over_from is not None:
        if claim.get("by") != take_over_from:
            raise ValueError(f"conflict: message {mid} is claimed by {claim.get('by')}, not {take_over_from}")
        # After A -> B -> A, a delayed retry by B must not acquire the task a second time.
        if explicit_key and prior is not None:
            raise ValueError("claim was superseded; use a new request_id to take it over again")
        if claim.get("state") in TERMINAL:
            raise ValueError(f"message {mid} is already terminal ({claim.get('state')})")
        return data, None
    raise ValueError(
        f"conflict: message {mid} already claimed by {claim.get('by')}; "
        f"if abandoned, pass take_over_from={claim.get('by')!r} with a reason"
    )


def claim_message(
    slug,
    mid,
    actor,
    reason="",
    expected_version=None,
    request_id=None,
    take_over_from=None,
    presence_fn=None,
    _fail_after_commit=False,
):
    slug = lane_slug(slug)
    actor = require_session_address(actor, "actor")
    mid = store.message_id(mid)
    reason = (reason or "").strip()
    if expected_version is not None and (isinstance(expected_version, bool) or not isinstance(expected_version, int)):
        raise ValueError("expected_version must be an integer")
    if take_over_from is not None:
        take_over_from = require_session_address(take_over_from, "take_over_from")
        if take_over_from == actor:
            raise ValueError("cannot take over your own claim")
        if not reason:
            raise ValueError(f"taking over a claim from {take_over_from} requires a non-empty reason")
    fp = _fingerprint(
        "claim",
        {
            "slug": slug,
            "mid": mid,
            "reason": reason,
            "expected_version": expected_version,
            "take_over_from": take_over_from,
        },
    )
    op_id = _op_id(actor, "claim", request_id if request_id is not None else fp)

    # Step 1 (outside lock): inspect owner/claimer and fence against a live working session.
    with store.locked(timeout=5):
        snap = load_manifest(slug)
        observed_owner = snap["owner"]
        snap_data, replay = _claim_snapshot(slug, snap, mid, actor, op_id, fp, take_over_from, request_id is not None)
        if replay is not None:
            return replay
        observed_claim_rev = int(snap_data["claim"].get("revision", 1)) if take_over_from is not None else None

    if take_over_from is not None:
        owner_presence = check_session_not_working(take_over_from, role="claim holder", presence_fn=presence_fn)
        if owner_presence == "unknown":
            held = snap_data["claim"].get("updated_at") or snap_data["claim"].get("at")
            age = time.time() - datetime.fromisoformat(held).timestamp()
            if age < ABANDONED_AFTER:
                raise ValueError(
                    f"conflict: {take_over_from} claimed {mid} {int(age // 60)} min ago and cannot be checked here; "
                    f"it may be working on it. Ask it, or take over after {ABANDONED_AFTER // 60} min without an update"
                )
    else:
        owner_presence = "self" if observed_owner == actor else "unassigned"
        if observed_owner is not None and observed_owner != actor:
            if not reason:
                raise ValueError(f"claiming from lane:{slug} owned by {observed_owner} requires a non-empty reason")
            owner_presence = check_session_not_working(observed_owner, role="lane owner", presence_fn=presence_fn)

    # Step 2 (under lock): re-verify lane owner, version, and message claim atomically.
    with store.locked(timeout=5):
        manifest = load_manifest(slug)
        data, replay = _claim_snapshot(slug, manifest, mid, actor, op_id, fp, take_over_from, request_id is not None)
        if replay is not None:
            return replay
        if manifest["version"] != snap["version"] or manifest["owner"] != observed_owner:
            raise ValueError(f"conflict: lane:{slug} changed during claim; re-read and retry")
        if expected_version is not None and manifest["version"] != expected_version:
            raise ValueError(f"conflict: lane:{slug} version is {manifest['version']}, expected {expected_version}")
        if take_over_from is not None:
            prev = data.get("claim")
            if (
                not isinstance(prev, dict)
                or prev.get("by") != take_over_from
                or int(prev.get("revision", 1)) != observed_claim_rev
                or prev.get("state") in TERMINAL
            ):
                raise ValueError(f"conflict: claim on {mid} changed during takeover; re-read and retry")
        elif lane_message_state(data) in TERMINAL:
            raise ValueError(f"message {mid} is already terminal ({lane_message_state(data)})")
        # A different message may have committed the same explicit key just
        # before a crash. Only open envelopes can lack an index: closing a
        # claim repairs its index first. Never scan the archive or the hooks.
        if request_id is not None:
            open_items, errors = collect_lane_messages(slug, subs=("inbox",))
            if errors:
                raise ValueError("cannot verify claim key in an incomplete lane inbox")
            for item in open_items:
                other = item.get("claim")
                if isinstance(other, dict) and other.get("op_id") == op_id:
                    raise ValueError("request_id already used with different arguments")
        ts = store.now()
        if take_over_from is not None:
            prev = data["claim"]
            # Repair the key and any interrupted notification before replacing the durable claim.
            _index_claim(slug, manifest, data)
            _repair_claim_side_effects(slug, data)
            prior_history = list(prev.get("history") or [])
            prior_history.append(
                {
                    "by": prev["by"],
                    "at": prev.get("at"),
                    "revision": observed_claim_rev,
                    "reason": prev.get("reason", ""),
                    "replaced_at": ts,
                    "replaced_by": actor,
                }
            )
            notify_owner = (
                observed_owner if (observed_owner and observed_owner not in (actor, take_over_from)) else None
            )
            claim = {
                "by": actor,
                "at": ts,
                "revision": observed_claim_rev + 1,
                "claimed_revision": observed_claim_rev + 1,
                "op_id": op_id,
                "fingerprint": fp,
                "state": "accepted",
                "reason": reason,
                "taken_over_from": take_over_from,
                "notify_prev_claimer": take_over_from,
                "notify_owner": notify_owner,
                "lane_owner": observed_owner,
                "owner_presence": owner_presence,
                "history": prior_history,
            }
            receipt = {
                "ts": ts,
                "by": actor,
                "state": "accepted",
                "note": f"Takeover from {take_over_from}: {reason}",
                "refs": [],
                "lane": slug,
            }
        else:
            notify_owner = observed_owner if (observed_owner and observed_owner != actor) else None
            claim = {
                "by": actor,
                "at": ts,
                "revision": 1,
                "claimed_revision": 1,
                "op_id": op_id,
                "fingerprint": fp,
                "state": "accepted",
                "reason": reason,
                "notify_owner": notify_owner,
                "lane_owner": observed_owner,
                "owner_presence": owner_presence,
            }
            receipt = {"ts": ts, "by": actor, "state": "accepted", "note": reason or None, "refs": [], "lane": slug}
        history = list(data.get("receipt_history") or [])
        if not history and data.get("ack"):
            history.append(data["ack"])
        history.append(receipt)
        data["claim"] = claim
        data["ack"] = receipt
        data["receipt_history"] = history
        # Canonical write first: envelope in lane inbox + op record in manifest.
        store.atomic_json(store.box(lane_address(slug), "inbox") / f"{mid}.json", data)
        return _finish_claim(slug, manifest, data, fail_after_commit=_fail_after_commit)


def update_claimed_message(slug, mid, actor, new_state, note="", refs=None):
    """Transition a claimed lane message (only the claimer may complete or reject it)."""
    slug = lane_slug(slug)
    actor = require_session_address(actor, "actor")
    mid = store.message_id(mid)
    if new_state not in ("accepted", "completed", "rejected"):
        raise ValueError("claimed lane messages support accepted, completed, or rejected")
    with store.locked(timeout=5):
        manifest = load_manifest(slug)
        data = locate_lane_message(slug, mid)
        claim = data.get("claim")
        if not isinstance(claim, dict) or claim.get("by") != actor:
            owner_txt = claim.get("by") if isinstance(claim, dict) else "unclaimed"
            hint = "; claim it first with lanes(action='claim', ...)" if owner_txt == "unclaimed" else ""
            raise ValueError(f"only the current claimer may update {mid} in lane:{slug} (current: {owner_txt}){hint}")
        _index_claim(slug, manifest, data)
        before = claim["state"]
        # accepting again says "still on it": it renews the claim, so nobody takes it over as abandoned
        if new_state == before and before in TERMINAL:
            _repair_claim_side_effects(slug, data)
            return {"slug": slug, "id": mid, "state": before, "claimed_by": actor}
        if before in TERMINAL:
            raise ValueError(f"invalid claim transition: {before} -> {new_state}")
        if new_state in TERMINAL and not (note or refs):
            raise ValueError("completion/rejection requires a note or evidence ref")
        ts = store.now()
        claim["state"] = new_state
        claim["revision"] = int(claim.get("revision", 1)) + 1
        claim["updated_at"] = ts
        receipt = {
            "ts": ts,
            "by": actor,
            "state": new_state,
            "note": note or None,
            "refs": list(refs or []),
            "lane": slug,
        }
        history = list(data.get("receipt_history") or [])
        history.append(receipt)
        data["claim"] = claim
        data["ack"] = receipt
        data["receipt_history"] = history
        target_sub = "done" if new_state in TERMINAL else "inbox"
        store.atomic_json(store.box(lane_address(slug), target_sub) / f"{mid}.json", data)
        _repair_claim_side_effects(slug, data)
        return {"slug": slug, "id": mid, "state": new_state, "claimed_by": actor, "revision": claim["revision"]}


def _mutate_owner(
    slug,
    actor,
    action,
    new_owner,
    expected_version,
    reason,
    request_id,
    require_owner=False,
    allow_owned=False,
    presence_fn=None,
    _fail_after_commit=False,
):
    slug = lane_slug(slug)
    actor = require_session_address(actor, "actor")
    if new_owner is not None:
        new_owner = require_session_address(new_owner, "new owner")
    if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 1:
        raise ValueError("expected_version must be a positive integer")
    reason = (reason or "").strip()
    if action == "take" and not reason:
        raise ValueError("take requires a non-empty reason citing the user's request")
    fp = _fingerprint(
        action,
        {
            "slug": slug,
            "new_owner": new_owner,
            "expected_version": expected_version,
            "reason": reason,
        },
    )
    op_id = _op_id(actor, action, request_id if request_id is not None else fp)

    # Step 1 (outside lock): snapshot owner for fencing and fast-path idempotency.
    with store.locked(timeout=5):
        snap = load_manifest(slug)
        prior_op = (snap.get("ops") or {}).get(op_id)
        if isinstance(prior_op, dict):
            if prior_op.get("fingerprint") != fp:
                raise ValueError("request_id already used with different arguments")
            _repair_pending_notify(slug, snap, op_id)
            return prior_op["result"]
        observed_owner = snap["owner"]

    owner_presence = "self" if observed_owner == actor else "unassigned"
    if action == "take" and observed_owner is not None and observed_owner != actor:
        owner_presence = check_owner_not_working(observed_owner, presence_fn=presence_fn)

    # Step 2 (under lock): CAS on expected_version + owner, canonical write first, repairable FYI second.
    with store.locked(timeout=5):
        manifest = load_manifest(slug)
        prior_op = (manifest.get("ops") or {}).get(op_id)
        if isinstance(prior_op, dict):
            if prior_op.get("fingerprint") != fp:
                raise ValueError("request_id already used with different arguments")
            _repair_pending_notify(slug, manifest, op_id)
            return prior_op["result"]
        if manifest["version"] != expected_version:
            raise ValueError(
                f"conflict: lane:{slug} version is {manifest['version']} (owner={manifest['owner']}), "
                f"expected {expected_version}"
            )
        prev_owner = manifest["owner"]
        if prev_owner != observed_owner:
            raise ValueError(f"conflict: lane:{slug} owner changed to {prev_owner}; re-read and retry")
        if require_owner and prev_owner != actor:
            raise ValueError(f"only current owner ({prev_owner}) may {action} lane:{slug}")
        if not allow_owned and not require_owner and prev_owner is not None:
            raise ValueError(f"conflict: lane:{slug} is owned by {prev_owner}")
        if action == "take" and prev_owner == actor:
            raise ValueError(f"lane:{slug} is already owned by {actor}")
        if action == "handoff" and new_owner == actor:
            raise ValueError("handoff target must be a different session")

        ts = store.now()
        new_version = manifest["version"] + 1
        manifest["version"] = new_version
        manifest["owner"] = new_owner
        manifest["owner_since"] = ts if new_owner else None
        manifest["history"].append(
            {
                "version": new_version,
                "op_id": op_id,
                "ts": ts,
                "action": action,
                "by": actor,
                "prev_owner": prev_owner,
                "owner": new_owner,
                "reason": reason,
            }
        )

        items, _ = collect_lane_messages(slug, subs=("inbox",))
        unclaimed_count = sum(1 for d in items if is_unclaimed_open(d))
        preserved_claims = sum(
            1 for d in items if isinstance(d.get("claim"), dict) and d["claim"].get("state") not in TERMINAL
        )

        notify_spec = None
        if action == "take" and prev_owner and prev_owner != actor:
            notify_spec = {
                "id": f"lane-take-{slug}-{op_id}",
                "to": prev_owner,
                "from": actor,
                "subject": f"[lane:{slug}] ownership taken by {actor}",
                "body": (
                    f"Session {actor} took ownership of lane:{slug} (v{expected_version} -> v{new_version}).\n"
                    f"Reason: {reason}\n"
                    f"Your already-claimed tasks ({preserved_claims}) remain assigned to you."
                ),
                "thread": slug,
            }
        elif action == "handoff" and new_owner:
            notify_spec = {
                "id": f"lane-handoff-{slug}-{op_id}",
                "to": new_owner,
                "from": actor,
                "subject": f"[lane:{slug}] ownership handed off by {actor}",
                "body": (
                    f"Session {actor} handed off ownership of lane:{slug} to you (v{expected_version} -> v{new_version}).\n"
                    f"Unclaimed items: {unclaimed_count}. Reason: {reason or '(none)'}\n"
                    f"If you cannot take it, run lanes(action='release', lane='{slug}', expected_version={new_version})."
                ),
                "thread": slug,
            }

        result = {
            "slug": slug,
            "address": lane_address(slug),
            "action": action,
            "version": new_version,
            "prev_owner": prev_owner,
            "owner": new_owner,
            "owner_presence": owner_presence,
            "unclaimed_count": unclaimed_count,
            "preserved_claims_count": preserved_claims,
            "notified": notify_spec["to"] if notify_spec else None,
        }
        manifest.setdefault("ops", {})[op_id] = {
            "fingerprint": fp,
            "result": result,
            "pending_notify": notify_spec,
        }
        _prune_ops(manifest)
        store.atomic_json(manifest_path(slug), manifest)
        if _fail_after_commit:
            raise RuntimeError("simulated crash after canonical lane owner commit")
        if notify_spec:
            _repair_pending_notify(slug, manifest, op_id)
        return result


def take_lane(slug, actor, expected_version, reason, request_id=None, presence_fn=None, _fail_after_commit=False):
    return _mutate_owner(
        slug,
        actor,
        "take",
        actor,
        expected_version,
        reason,
        request_id,
        require_owner=False,
        allow_owned=True,
        presence_fn=presence_fn,
        _fail_after_commit=_fail_after_commit,
    )


def release_lane(slug, actor, expected_version, reason="", request_id=None):
    return _mutate_owner(
        slug,
        actor,
        "release",
        None,
        expected_version,
        reason,
        request_id,
        require_owner=True,
        allow_owned=True,
    )


def handoff_lane(slug, actor, to_session, expected_version, reason="", request_id=None, _fail_after_commit=False):
    return _mutate_owner(
        slug,
        actor,
        "handoff",
        to_session,
        expected_version,
        reason,
        request_id,
        require_owner=True,
        allow_owned=True,
        _fail_after_commit=_fail_after_commit,
    )


# --- Hook & MCP helpers (owned-lane discovery, seen_by receipts, lookup by message_id) ---


def owned_slugs_fast(addr):
    """Lock-free scan for lanes currently owned by addr; skips corrupt manifests cleanly."""
    addr = store.address(addr)
    if is_lane(addr):
        return []
    base = store.root()
    if not base.is_dir():
        return []
    owned = []
    for mpath in sorted(base.glob("lane_*/lane.json")):
        slug = mpath.parent.name[5:]
        if not SLUG_RE.fullmatch(slug):
            continue
        try:
            data = json.loads(mpath.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("slug") == slug and data.get("owner") == addr:
            owned.append(slug)
    return owned


def has_owned_pending_fast(addr):
    """Lock-free fast path for hooks: True only if an owned lane has an unclaimed envelope unseen by addr."""
    addr = store.address(addr)
    for slug in owned_slugs_fast(addr):
        inbox = lane_dir(slug) / "inbox"
        if not inbox.is_dir():
            continue
        for path in inbox.glob("*.json"):
            try:
                data = store.envelope(path)
            except (OSError, ValueError, TypeError):
                return True  # surface corrupt inbox file under lock
            if is_unclaimed_open(data):
                seen = data.get("seen_by") if isinstance(data.get("seen_by"), dict) else {}
                if addr not in seen:
                    return True
    return False


def collect_owned_deliverable(addr):
    """Call under store.locked(): unclaimed envelopes in owned lanes not yet seen by addr."""
    addr = require_session_address(addr, "receiver")
    deliverable, errors = [], []
    for slug in owned_slugs_fast(addr):
        st, manifest, err = inspect_state(slug)
        if st != "owned" or manifest["owner"] != addr:
            if st == "corrupt_or_orphaned":
                errors.append(f"lane:{slug}: {err}")
            continue
        items, errs = collect_lane_messages(slug, subs=("inbox",))
        errors.extend(errs)
        for d in items:
            if not is_unclaimed_open(d):
                continue
            seen = d.get("seen_by") if isinstance(d.get("seen_by"), dict) else {}
            if addr in seen:
                continue
            deliverable.append(d)
    return deliverable, errors


def collect_owned_attention(addr):
    """Call under store.locked(): open unclaimed items in owned lanes + items claimed by addr in any lane."""
    addr = require_session_address(addr, "receiver")
    base = store.root()
    if not base.is_dir():
        return [], []
    found, errors = [], []
    for directory in sorted(base.glob("lane_*")):
        if not directory.is_dir():
            continue
        slug = directory.name[5:]
        if not SLUG_RE.fullmatch(slug):
            continue
        st, manifest, err = inspect_state(slug)
        if st == "corrupt_or_orphaned":
            errors.append(f"lane:{slug}: {err}")
            continue
        if st == "nonexistent":
            continue
        items, errs = collect_lane_messages(slug, subs=("inbox",))
        errors.extend(errs)
        is_owner = manifest["owner"] == addr
        for d in items:
            claim = d.get("claim")
            if isinstance(claim, dict):
                if claim.get("by") == addr and claim.get("state") not in TERMINAL:
                    found.append(d)
            elif is_owner and is_unclaimed_open(d):
                found.append(d)
    return found, errors


def mark_seen(slug, mid, addr):
    """Record hook delivery for this session WITHOUT moving to done/ or hiding from successors."""
    slug = lane_slug(slug)
    addr = require_session_address(addr, "receiver")
    mid = store.message_id(mid)
    with store.locked(timeout=5):
        manifest = load_manifest(slug)
        path = store.box(lane_address(slug), "inbox") / f"{mid}.json"
        if not path.is_file():
            return False  # already terminal/moved to done
        data = locate_lane_message(slug, mid)
        if lane_message_state(data) in TERMINAL:
            return False
        seen = dict(data.get("seen_by") or {})
        if addr in seen:
            return True
        seen[addr] = {"ts": store.now(), "lane_version": manifest["version"]}
        data["seen_by"] = seen
        store.atomic_json(path, data)
        return True


def find_message_for_actor(actor, mid):
    """Locate a lane message that actor claimed, or an unclaimed message in a lane actor owns."""
    actor = require_session_address(actor, "actor")
    mid = store.message_id(mid)
    base = store.root()
    if not base.is_dir():
        return None, None
    for directory in sorted(base.glob("lane_*")):
        if not directory.is_dir():
            continue
        slug = directory.name[5:]
        if not SLUG_RE.fullmatch(slug):
            continue
        st, manifest, _ = inspect_state(slug)
        if st not in ("owned", "unassigned"):
            continue
        for sub in ("done", "inbox"):
            path = directory / sub / f"{mid}.json"
            if path.is_file():
                data = locate_lane_message(slug, mid)
                claim = data.get("claim")
                if (isinstance(claim, dict) and claim.get("by") == actor) or (
                    claim is None and manifest["owner"] == actor
                ):
                    return slug, data
                break
    return None, None


def update_target(actor, mid):
    """Resolve a CLI or MCP update under the lock. A direct envelope always takes precedence."""
    actor = store.require_session_only(actor)
    mid = store.message_id(mid)
    if any((d / f"{mid}.json").exists() for sub in ("done", "inbox") for d in store.boxes(actor, sub)):
        return None
    base = store.root()
    if not base.is_dir():
        return None
    for directory in sorted(base.glob("lane_*")):
        if not directory.is_dir():
            continue
        slug = directory.name[5:]
        if not SLUG_RE.fullmatch(slug):
            continue
        st, _, _ = inspect_state(slug)
        if st not in ("owned", "unassigned"):
            continue
        for sub in ("done", "inbox"):
            if (directory / sub / f"{mid}.json").is_file():
                return slug
    return None


# --- CLI subcommand surface (`crossmail lane ...`) ---


def register_cli(subparsers):
    lane = subparsers.add_parser("lane", help="Manage logical lane mailboxes (lane:<slug>)")
    ops = lane.add_subparsers(dest="lane_cmd", required=True)

    p_list = ops.add_parser("list")
    p_list.add_argument("--json", dest="json_out", action="store_true")

    p_show = ops.add_parser("show")
    p_show.add_argument("lane")
    p_show.add_argument("--message-id")
    p_show.add_argument("--json", dest="json_out", action="store_true")

    p_create = ops.add_parser("create")
    p_create.add_argument("lane")
    p_create.add_argument("--me", required=True)
    p_create.add_argument(
        "--own", action="store_true", help="Assign the calling session as initial lane owner (default: unassigned)."
    )
    p_create.add_argument("--ref", action="append")
    p_create.add_argument("--request-id")

    p_claim = ops.add_parser("claim")
    p_claim.add_argument("lane")
    p_claim.add_argument("msg_id")
    p_claim.add_argument("--me", required=True)
    p_claim.add_argument("--reason", default="")
    p_claim.add_argument("--expected-version", type=int)
    p_claim.add_argument(
        "--take-over-from", help="Take over an abandoned claim held by this session address (requires --reason)."
    )
    p_claim.add_argument("--request-id")

    p_take = ops.add_parser("take")
    p_take.add_argument("lane")
    p_take.add_argument("--me", required=True)
    p_take.add_argument("--expected-version", type=int, required=True)
    p_take.add_argument("--reason", required=True)
    p_take.add_argument("--request-id")

    p_rel = ops.add_parser("release")
    p_rel.add_argument("lane")
    p_rel.add_argument("--me", required=True)
    p_rel.add_argument("--expected-version", type=int, required=True)
    p_rel.add_argument("--reason", default="")
    p_rel.add_argument("--request-id")

    p_ho = ops.add_parser("handoff")
    p_ho.add_argument("lane")
    p_ho.add_argument("--me", required=True)
    p_ho.add_argument("--to", required=True)
    p_ho.add_argument("--expected-version", type=int, required=True)
    p_ho.add_argument("--reason", default="")
    p_ho.add_argument("--request-id")

    lane.set_defaults(f=run_cli)


def run_cli(args):
    cmd = args.lane_cmd
    if cmd == "list":
        with store.locked(timeout=5):
            res = list_lanes()
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 2 if res["incomplete"] else 0
    if cmd == "show":
        res = show_lane(args.lane, message_id=args.message_id)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 2 if res.get("incomplete") else 0
    if cmd == "create":
        res = create_lane(args.lane, args.me, own=args.own, refs=args.ref, request_id=args.request_id)
    elif cmd == "claim":
        res = claim_message(
            args.lane,
            args.msg_id,
            args.me,
            reason=args.reason,
            expected_version=args.expected_version,
            request_id=args.request_id,
            take_over_from=args.take_over_from,
        )
    elif cmd == "take":
        res = take_lane(args.lane, args.me, args.expected_version, reason=args.reason, request_id=args.request_id)
    elif cmd == "release":
        res = release_lane(args.lane, args.me, args.expected_version, reason=args.reason, request_id=args.request_id)
    elif cmd == "handoff":
        res = handoff_lane(
            args.lane, args.me, args.to, args.expected_version, reason=args.reason, request_id=args.request_id
        )
    else:
        raise ValueError(f"unknown lane command: {cmd}")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0
