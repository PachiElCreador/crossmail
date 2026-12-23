"""Durable local cross-harness mail; notifications only wake the recipient.

One mailbox per repository, shared by its worktrees (or CROSSMAIL_ROOT).
Addresses are harness:session-id; claude is an alias of cc. IDs are opaque;
this local, same-user mailbox is not an authentication or remote-sync service.

send --to cc:ID --from codex:ID --subject TEXT --body TEXT --requires-ack
inbox --me cc:ID [--json] [--attention]
read MSG --me cc:ID
ack MSG --me cc:ID [--state received|accepted|rejected|completed] [--note TEXT]
status --to cc:ID [--json]
nudge MSG --to cc:ID [--herdr-session NAME] [--role peer] [--pane ID] [--retry]
nudge MSG --to codex:UUID --via codex-queue [--role peer] [--retry]

ack defaults to RECEIVED, never acceptance of work. Repeating send with --id or
ack is safe. Completion/rejection needs a note or evidence ref. read is read-only.
"""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

from . import cards, herdr, lanes, store, wake


def validate_send_addresses(args):
    args.frm = store.require_session_only(args.frm, "--from")
    args.to = store.require_session_only(args.to, "--to")
    short = {store.address(a) for a in (args.to, args.frm) if store.uuid_prefix(a)}
    if not short:
        return
    if not args.legacy:
        raise ValueError(
            "new mail needs complete session IDs: "
            + ", ".join(sorted(short))
            + "; only established short mailboxes may use --legacy with live Herdr verification"
        )
    # Compatibility is explicit and cannot bootstrap a new abbreviated box.
    for addr in short:
        if not any(
            p.is_file()
            for sub in ("inbox", "done", "acks")
            for directory in store.boxes(addr, sub)
            for p in directory.glob("*.json")
        ):
            raise ValueError(f"legacy mailbox is not established: {addr}; use the complete session ID")
    if os.environ.get("HERDR_ENV") != "1":
        raise ValueError("legacy send needs live Herdr verification; use complete session IDs offline")
    live = herdr.herdr_call("list").get("agents")
    if not isinstance(live, list):
        raise ValueError("invalid Herdr agent list")
    for addr in short:
        harness, sid = addr.split(":", 1)
        matches = [
            a
            for a in live
            if store.ALIASES.get(a.get("agent"), a.get("agent")) == harness
            and ((a.get("agent_session") or {}).get("value") or "").startswith(sid)
        ]
        if len(sid) < 8 or len(matches) != 1:
            raise ValueError(f"legacy address missing or ambiguous: {addr}; use the complete session ID")


def warn(errors):
    for error in errors:
        print(f"MAIL ERROR: {error}", file=sys.stderr)
    return 2 if errors else 0


def already_sent(data):
    mid = data["id"]
    for sub in ("done", "inbox"):
        for existing in store.root().glob(f"*/{sub}/{mid}.json"):
            old = store.envelope(existing)
            if any(old.get(k) != v for k, v in data.items() if k != "ts"):
                raise ValueError("message id already exists with different content")
            store.remember_sent(old)
            print(f"SENT {mid} -> {data['to']} (already persisted; {store.state(old)})")
            return True
    return False


def cmd_send(args):
    body = Path(args.body_file).read_text(encoding="utf-8") if args.body_file else (args.body or "")
    args.frm = store.require_session_only(args.frm, "--from")
    if store.is_lane_address(args.to):
        if args.legacy:
            raise ValueError("--legacy cannot be used with a lane address")
        meta = json.loads(args.meta) if args.meta else None
        res = lanes.send_to_lane(
            args.to,
            args.frm,
            args.subject,
            body,
            kind=args.kind,
            thread=args.thread or "",
            refs=args.ref or [],
            in_reply_to=args.in_reply_to,
            requires_ack=args.requires_ack,
            meta=meta,
            mid=args.id,
        )
        owner_txt = res["lane_owner"] or "unassigned"
        print(f"SENT {res['id']} -> {res['to']} (lane; owner={owner_txt}; wake={res['wake']})")
        return 0
    mid = store.message_id(args.id) if args.id else datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:12]
    if args.kind == "ack" and args.requires_ack:
        raise ValueError("kind=ack cannot require another ACK; use the ack command for receipts")
    data = {
        "id": mid,
        "ts": store.now(),
        "from": store.address(args.frm),
        "to": store.address(args.to),
        "kind": args.kind,
        "subject": args.subject,
        "requires_ack": args.requires_ack,
        "thread": args.thread,
        "refs": args.ref or [],
        "in_reply_to": store.message_id(args.in_reply_to) if args.in_reply_to else None,
        "meta": json.loads(args.meta) if args.meta else None,
        "body": body,
    }
    if data["meta"] is not None and not isinstance(data["meta"], dict):
        raise ValueError("meta must be a JSON object")
    with store.locked():
        if already_sent(data):
            return 0
    # Herdr discovery must never hold the shared mail lock.
    validate_send_addresses(args)
    with store.locked():
        if already_sent(data):
            return 0
        store.atomic_json(store.box(args.to, "inbox") / f"{mid}.json", data)
        store.remember_sent(data)
    print(f"SENT {mid} -> {data['to']} inbox ({len(body)} chars)" + ("  [requires ack]" if args.requires_ack else ""))
    return 0


def cmd_inbox(args):
    args.me = store.require_session_only(args.me, "--me")
    items, errors = store.collect(args.me)
    if args.attention:
        items = [d for d in items if store.needs_attention(d)]
    else:
        items = [d for d in items if store.state(d) == "pending"]
    if args.thread:
        items = [d for d in items if d.get("thread") == args.thread]
    if args.json_out:
        print(json.dumps(items, ensure_ascii=False, indent=1))
    else:
        for data in items:
            print(
                f"{data['id']}  {data.get('kind', 'message'):<9} from {data['from']:<14} "
                f"[{store.state(data)}] «{cards.safe(data['subject'])}»" + ("  ack" if data.get("requires_ack") else "")
            )
        if not items:
            print("inbox empty" if not errors else "inbox incomplete: check the errors")
    return warn(errors)


def cmd_read(args):
    args.me = store.require_session_only(args.me, "--me")
    data = store.locate(args.me, args.msg_id)
    if args.json_out:
        print(json.dumps(data, ensure_ascii=False, indent=1))
    else:
        header = json.dumps({k: v for k, v in data.items() if k != "body"}, ensure_ascii=False, indent=1)
        print(cards.printable(f"{header}\n---BODY---\n{data['body']}"))
    return 0


def route_ack(args):
    with store.locked():
        slug = lanes.update_target(args.me, args.msg_id)
        if slug is None:
            return cmd_ack(args)
    # Rechecks the current claimant under its own lock, including for old owners after handoff.
    result = lanes.update_claimed_message(slug, args.msg_id, args.me, args.state, note=args.note, refs=args.ref)
    print(f"ACK {args.msg_id} [{result['state']}] (lane:{slug})")
    return 0


def cmd_ack(args):
    args.me = store.require_session_only(args.me, "--me")
    data = store.locate(args.me, args.msg_id)
    before, after = store.state(data), args.state
    transitions = {
        "pending": {"received", "accepted", "rejected"},
        "received": {"accepted", "rejected"},
        "accepted": {"completed"},
        "rejected": set(),
        "completed": set(),
    }
    replay = (
        after == before
        or (after == "received" and before != "pending")
        or (after == "accepted" and before == "completed")
    )
    if not replay:
        if after not in transitions[before]:
            raise ValueError(f"invalid receipt transition: {before} -> {after}")
        if after in store.TERMINAL and not (args.note or args.ref):
            raise ValueError("completion/rejection requires a note or evidence ref")
        receipt = {
            "ts": store.now(),
            "by": store.address(args.me),
            "state": after,
            "note": args.note,
            "refs": args.ref or [],
        }
        history = list(data.get("receipt_history") or [])
        if not history and data.get("ack"):
            history.append(data["ack"])
        history.append(receipt)
        data["receipt_history"], data["ack"] = history, receipt
    # Durable commit point first; rerunning repairs missing sender mirrors and
    # leftover inbox copies after a kill between these operations.
    store.atomic_json(store.box(args.me, "done") / f"{data['id']}.json", data)
    store.atomic_json(
        store.box(data["from"], "acks") / f"{data['id']}.json",
        data["ack"] | {"id": data["id"], "subject": data["subject"], "to": data["to"]},
    )
    if (store.box(data["from"], "sent") / f"{data['id']}.json").exists():
        store.remember_sent(data, receipt_only=True)
    for directory in store.boxes(args.me, "inbox"):
        path = directory / f"{data['id']}.json"
        if path.exists():
            path.unlink()
            store.sync_directory(directory)
    print(f"ACK {data['id']} [{store.state(data)}] (mirrored to {data['from']})")
    return 0


def cmd_status(args):
    args.to = store.require_session_only(args.to, "--to")
    items, errors = store.collect(args.to)
    acks = {}
    for directory in store.boxes(args.to, "acks"):
        for path in sorted(directory.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or not isinstance(data.get("id"), str):
                    raise ValueError("invalid mirrored receipt")
                acks[data["id"]] = data
            except (OSError, ValueError) as error:
                errors.append(f"{path}: {error}")
    summary = {
        "address": store.address(args.to),
        "root": str(store.root()),
        "messages": [
            {k: d.get(k) for k in ("id", "from", "to", "subject", "thread", "requires_ack", "ack")}
            | {"state": store.state(d), "last_nudge": (d.get("nudge_attempts") or [None])[-1]}
            for d in items
        ],
        "acks_received": list(acks.values()),
        "errors": errors,
    }
    if args.json_out:
        print(json.dumps(summary, ensure_ascii=False, indent=1))
    else:
        print(f"mailbox {summary['address']} ({summary['root']})")
        for item in summary["messages"]:
            print(f"  {item['id']} [{item['state']}] {cards.safe(item['subject'])}")
        print(f"acks received: {len(acks)}")
        for data in list(acks.values())[-5:]:
            print(f"  {data['id']} [{data.get('state', 'received')}] {cards.safe(data.get('note'))}")
    return warn(errors)


def parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest="cmd", required=True)
    s = commands.add_parser("send")
    s.add_argument("--to", required=True)
    s.add_argument("--from", dest="frm", required=True)
    s.add_argument(
        "--kind", default="message", choices=["dispatch", "report", "question", "correction", "ack", "message"]
    )
    s.add_argument("--subject", required=True)
    body = s.add_mutually_exclusive_group()
    body.add_argument("--body")
    body.add_argument("--body-file")
    s.add_argument("--ref", action="append")
    s.add_argument("--thread")
    s.add_argument("--requires-ack", action="store_true")
    s.add_argument("--meta")
    s.add_argument(
        "--legacy",
        action="store_true",
        help="continue established UUID-prefix mailboxes only after unique live Herdr verification",
    )
    s.add_argument("--id")
    s.add_argument("--in-reply-to")
    s.set_defaults(f=cmd_send)
    i = commands.add_parser("inbox")
    i.add_argument("--me", required=True)
    i.add_argument("--json", dest="json_out", action="store_true")
    i.add_argument("--attention", action="store_true")
    i.add_argument("--thread")
    i.set_defaults(f=cmd_inbox)
    r = commands.add_parser("read")
    r.add_argument("msg_id")
    r.add_argument("--me", required=True)
    r.add_argument("--json", dest="json_out", action="store_true")
    r.set_defaults(f=cmd_read)
    a = commands.add_parser("ack")
    a.add_argument("msg_id")
    a.add_argument("--me", required=True)
    a.add_argument("--state", choices=store.STATES, default="received")
    a.add_argument("--note")
    a.add_argument("--ref", action="append")
    a.set_defaults(f=route_ack)
    t = commands.add_parser("status")
    t.add_argument("--to", required=True)
    t.add_argument("--json", dest="json_out", action="store_true")
    t.set_defaults(f=cmd_status)
    n = commands.add_parser("nudge")
    n.add_argument("msg_id")
    n.add_argument("--to", required=True)
    n.add_argument("--via", choices=["herdr", "cc", "codex-queue"], default="herdr")
    n.add_argument("--role", default="peer")
    n.add_argument("--pane")
    n.add_argument("--herdr-session", help="explicit named Herdr session; required outside Herdr")
    n.add_argument(
        "--input-wait", type=float, default=2, help="bounded composer wait in seconds (0.3–5, default 2); no bypass"
    )
    n.add_argument(
        "--notice",
        choices=("legacy", "agent-line"),
        default="legacy",
        help="agent-line is the receiver-granted wake pointer",
    )
    n.add_argument("--wake-batch-file", help=argparse.SUPPRESS)
    n.add_argument("--retry", action="store_true")
    n.set_defaults(f=wake.nudge_cli)
    lanes.register_cli(commands)
    return p


def main():
    args = parser().parse_args()
    try:
        if args.cmd in {"nudge", "send", "lane", "ack"}:
            return args.f(args)
        with store.locked():
            return args.f(args)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"MAIL ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
