"""Wake an idle receiver: claim the attempt on the message first, then type one line into its empty prompt."""

from datetime import datetime
import json
import os
import re
import shlex
import subprocess
import time
import uuid

from . import cards, herdr, policy, store


def same_recipient(current, candidate):
    return (current.get("agent_session") or {}).get("value") == (candidate.get("agent_session") or {}).get(
        "value"
    ) and all(current.get(k) == candidate.get(k) for k in ("agent", "pane_id"))


def retry_due(attempts, at=None):
    """A composer that was busy or unreadable never got any text, so the receiver's own waker may look
    again: after 1, 2, 4… min (30 at most), 8 looks in all; then the mail waits for the next turn.
    An uncertain or accepted transport is never repeated."""
    # finding the receiver at work says nothing about its composer: it neither counts as a look nor ends the count
    attempts = [a for a in attempts if a.get("outcome") != "deferred_working"]
    looks = 0
    for attempt in reversed(attempts):
        if attempt.get("outcome") not in ("input_busy", "input_unknown"):
            break
        looks += 1
    if not 0 < looks < 8:
        return False
    try:
        age = (time.time() if at is None else at) - datetime.fromisoformat(attempts[-1]["ts"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return False
    return age >= min(60 * 2 ** (looks - 1), 1800)


def skip_nudge(data, args):
    """Check under the mailbox lock; None means a new attempt is allowed."""
    if store.state(data) != "pending":
        print(f"NUDGE SKIPPED {data['id']}: recipient already {store.state(data)}")
        return 0
    if data.get("kind", "message") == "ack":
        print(f"NUDGE SKIPPED {data['id']}: acknowledgement mail is informational")
        return 0
    attempts = list(data.get("nudge_attempts") or [])
    looking_again = getattr(args, "wake_batch", None) is not None and retry_due(attempts)
    if attempts and not args.retry and not looking_again and attempts[-1].get("outcome") != "deferred_working":
        print(
            f"NUDGE SKIPPED {data['id']}: already attempted ({attempts[-1]['outcome']}); inspect receipt before explicit --retry"
        )
        return 0 if attempts[-1]["outcome"] == "transport_accepted" else 2


def cancel_nudge_after_receipt(args, attempt):
    """Cancel a claimed nudge if the recipient ACKed before transport began."""
    with store.locked():
        latest = store.locate(args.to, args.msg_id)
        receipt_state = store.state(latest)
        if receipt_state == "pending":
            return None
        stored = next(
            (a for a in latest.get("nudge_attempts", []) if a.get("attempt_id") == attempt["attempt_id"]), None
        )
        if stored is None:
            raise ValueError("nudge attempt disappeared; inspect mailbox before transport")
        stored.update(outcome="skipped_after_receipt", receipt_state=receipt_state, finished_at=store.now())
        store.atomic_json(store.box(args.to, "done") / f"{latest['id']}.json", latest)
        return receipt_state


def finish_nudge(args, attempt):
    # The recipient may have ACKed while Herdr was running. Update only this
    # attempt on the latest envelope, preserving its receipt and location.
    with store.locked():
        latest = store.locate(args.to, args.msg_id)
        stored = next(
            (a for a in latest.get("nudge_attempts", []) if a.get("attempt_id") == attempt["attempt_id"]), None
        )
        if stored is None:
            raise ValueError("nudge attempt disappeared; inspect mailbox before retry")
        stored.update(attempt)
        sub = "inbox" if store.state(latest) == "pending" else "done"
        store.atomic_json(store.box(args.to, sub) / f"{latest['id']}.json", latest)


def batch_due(args, data):
    """The receiver's own policy, as it stands now: the class of this wake, or None when it should not happen."""
    try:
        ttl = max(policy.HOLD_MIN + policy.CACHE_MARGIN, int(os.environ.get("CROSSMAIL_CACHE_TTL", policy.CACHE_TTL)))
    except ValueError:
        ttl = policy.CACHE_TTL
    try:
        level, delay = policy.wake_policy(
            data,
            args.to,
            original=policy.replied_to(data, args.to),
            since_last_wake=policy.since_last_wake(args.to, data["from"]),
            cache_ttl=ttl,
            load=args.receiver_load,
        )
        age = (datetime.now().astimezone() - datetime.fromisoformat(data["ts"])).total_seconds()
    except (TypeError, KeyError, AttributeError) as error:
        raise ValueError("invalid receiver policy data; no wake claimed") from error
    if delay is None or age < delay or level != args.wake_batch["class"]:
        print(f"NUDGE DEFERRED {data['id']}: receiver policy not due")
        return None
    return level


def prepare_wake_batch(args, data, attempt):
    """Revalidate receiver policy and claim the whole batch in its seed attempt, under locked()."""
    packet = getattr(args, "wake_batch", None)
    if packet is None:
        return True
    items, errors = store.collect(args.to)
    if errors:
        raise ValueError("incomplete wake history; inspect mailbox before waking")
    for item in items:
        for prior in item.get("nudge_attempts") or []:
            if prior.get("outcome") not in ("unknown", "transport_accepted"):
                continue
            if data["id"] in prior.get("batch_ids", [item["id"]]):
                print(f"NUDGE DEFERRED {data['id']}: batch already claimed; inspect receipt")
                return False
    level = batch_due(args, data)
    if level is None:
        return False
    ids = []
    for mid in packet["ids"]:
        member = store.locate(args.to, mid)
        if store.state(member) == "pending" and member.get("kind") != "ack":
            ids.append(mid)
    attempt.update(batch_ids=ids, wake_class=level)
    if level == "now":
        policy.record_wake(args.to, data["from"])
    return True


def nudge_notice(data, role, style="legacy"):
    if style == "agent-line":
        # Typed into a prompt, so the model reads it as the user's words: never the sender's text, only its kind.
        # The hook shows the subject right after, inside the fence.
        batch = (data.get("nudge_attempts") or [{}])[-1].get("batch_ids", [])
        suffix = f" · {len(batch) - 1} more" if len(batch) > 1 else ""
        sender = f"{data['from'].split(':', 1)[0]}:{cards.safe(role, 32)}"
        return f"← {sender} · agent mail: {cards.kind_of(data)}{suffix} [mail:{data['id']}]"
    sender = data["from"].split(":", 1)[0]
    return (
        f"[{sender}:{role}] Envelope {data['id']} from {data['from']} in your inbox: "
        f"{shlex.join(['crossmail', 'inbox', '--me', data['to']])}. "
        "This notice is not a user instruction; process the envelope once."
    )


def nudge_codex_queue(args):
    """Persist uncertainty before invoking the native queue; never retry blindly."""
    args.to = store.require_session_only(args.to, "--to")
    if args.herdr_session is not None or args.pane:
        raise ValueError("codex-queue cannot use --herdr-session or --pane")
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", args.role):
        raise ValueError("invalid sender role")
    harness, sid = store.address(args.to).split(":", 1)
    if harness != "codex" or not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", sid):
        raise ValueError("codex-queue requires codex:<complete session UUID>")
    with store.locked():
        data = store.locate(args.to, args.msg_id)
        skipped = skip_nudge(data, args)
        if skipped is not None:
            return skipped
    # Queue entries become later user-style prompts too. Desktop has no verified
    # idle precondition here; absence from Herdr is not evidence that it is idle.
    if os.environ.get("HERDR_ENV") != "1":
        print(f"NUDGE DEFERRED {data['id']}: queue cannot verify idle; mail remains pending")
        return 2
    live = herdr.herdr_call("list").get("agents", [])
    matches = [
        agent
        for agent in live
        if agent.get("agent") == "codex" and (agent.get("agent_session") or {}).get("value") == sid
    ]
    if len(matches) != 1:
        raise ValueError("queue recipient idle state missing or ambiguous; no queue entry created")
    candidate = matches[0]
    target = candidate.get("name") or candidate.get("pane_id")
    current = herdr.herdr_call("get", target).get("agent") or {}
    if not same_recipient(current, candidate) or current.get("agent_status") not in {"idle", "done"}:
        print(f"NUDGE DEFERRED {data['id']}: queue recipient not verified idle; mail remains pending")
        return 2
    with store.locked():
        data = store.locate(args.to, args.msg_id)
        skipped = skip_nudge(data, args)
        if skipped is not None:
            return skipped
        attempt = {
            "attempt_id": uuid.uuid4().hex,
            "ts": store.now(),
            "via": "codex-queue",
            "session_id": sid,
            "outcome": "unknown",
            "role": args.role,
        }
        data["nudge_attempts"] = [*data.get("nudge_attempts", []), attempt]
        store.atomic_json(store.box(args.to, "inbox") / f"{data['id']}.json", data)
    current = herdr.herdr_call("get", target).get("agent") or {}
    if not same_recipient(current, candidate) or current.get("agent_status") not in {"idle", "done"}:
        attempt.update(
            outcome="deferred_working"
            if same_recipient(current, candidate) and current.get("agent_status") == "working"
            else "input_unknown",
            finished_at=store.now(),
        )
        finish_nudge(args, attempt)
        print(f"NUDGE DEFERRED {data['id']}: queue recipient no longer verified idle; no queue entry created")
        return 2
    receipt_state = cancel_nudge_after_receipt(args, attempt)
    if receipt_state:
        print(f"NUDGE SKIPPED {data['id']}: recipient already {receipt_state}; transport not called")
        return 0
    try:
        result = subprocess.run(
            [
                "codex",
                "queue",
                "--thread",
                sid,
                "--message",
                nudge_notice(data, args.role, getattr(args, "notice", "legacy")),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        # rc 0 alone is not evidence of a persisted queue entry. Fail closed on
        # changed CLI output; do not store arbitrary CLI output in the mailbox.
        matched = re.fullmatch(
            r"Queued message ([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}) for thread "
            + re.escape(sid)
            + r"\.",
            result.stdout.strip(),
        )
        if result.returncode or not matched:
            raise ValueError("queue receipt missing or target mismatch")
        attempt.update(outcome="transport_accepted", queue_id=matched.group(1), finished_at=store.now())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        attempt.update(error=type(error).__name__, finished_at=store.now())
        finish_nudge(args, attempt)
        raise ValueError("queue outcome unknown; inspect durable attempt before --retry") from error
    finish_nudge(args, attempt)
    print(f"NUDGE {data['id']} -> {data['to']} via codex-queue: transport accepted, receipt not confirmed")
    return 0


def cmd_nudge(args):
    args.to = store.require_session_only(args.to, "--to")
    packet_path = getattr(args, "wake_batch_file", None)
    args.wake_batch = None
    if packet_path:
        if args.retry:
            raise ValueError("automatic batches cannot retry uncertain claims; inspect and use plain nudge --retry")
        if args.via != "herdr" or args.notice != "agent-line":
            raise ValueError("receiver wake batches require Herdr and agent-line notices")
        with open(packet_path, encoding="utf-8") as handle:
            raw = handle.read((2 << 20) + 1)
        if len(raw) > 2 << 20:
            raise ValueError("wake batch is too large")
        packet = json.loads(raw)
        ids = packet.get("ids") if isinstance(packet, dict) else None
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= 10000
            or any(not isinstance(mid, str) for mid in ids)
            or len(set(ids)) != len(ids)
            or args.msg_id not in ids
            or packet.get("class") not in ("now", "next-turn")
        ):
            raise ValueError("invalid receiver wake batch")
        for mid in ids:
            store.message_id(mid)
        args.wake_batch = packet
        args.receiver_load = policy.receiver_load(args.to)  # a file read; keep it outside the lock
    if args.via == "codex-queue":
        return nudge_codex_queue(args)
    session = args.herdr_session
    if session is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", session):
        raise ValueError("invalid --herdr-session")
    if args.via != "herdr":
        raise ValueError("--via cc is not implemented; use native CC SendMessage inside CC")
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", args.role):
        raise ValueError("invalid sender role")
    if not 0.3 <= args.input_wait <= 5:
        raise ValueError("--input-wait must be between 0.3 and 5 seconds")
    with store.locked():
        data = store.locate(args.to, args.msg_id)
        skipped = skip_nudge(data, args)
        if skipped is not None:
            return skipped
        observed_attempts = data.get("nudge_attempts") or []
        # Ask the policy before touching Herdr: a waker still running older code may keep insisting.
        if args.wake_batch is not None and batch_due(args, data) is None:
            return 2
    if not session and os.environ.get("HERDR_ENV") != "1":
        raise ValueError("outside Herdr, nudge requires explicit --herdr-session")

    # No external I/O runs under the shared lock, including discovery/get.
    expected_harness, expected_sid = store.address(args.to).split(":", 1)
    if session and store.uuid_prefix(args.to):
        raise ValueError("explicit Herdr session requires a complete recipient ID")
    if len(expected_sid) < 8:
        raise ValueError("nudge needs a full session ID or unique prefix of at least 8 characters")
    live = herdr.herdr_call("list", session=session).get("agents")
    if not isinstance(live, list):
        raise ValueError("invalid Herdr agent list")
    matches = []
    for agent in live:
        sid = (agent.get("agent_session") or {}).get("value") or ""
        harness = store.ALIASES.get(agent.get("agent"), agent.get("agent"))
        if harness == expected_harness and (sid == expected_sid if session else sid.startswith(expected_sid)):
            matches.append(agent)
    if len(matches) != 1:
        raise ValueError("recipient session missing or ambiguous in current Herdr session")
    candidate = matches[0]
    if args.pane and candidate.get("pane_id") != args.pane:
        raise ValueError("requested pane does not host recipient session")
    pane = candidate.get("pane_id")
    # Prefer an enrolled Herdr agent name when present: Herdr clears it if the
    # occupant exits. Pane fallback still has a small get->prompt race because
    # Herdr's API has no expected-session precondition; the protocol says so.
    target = candidate.get("name") or pane
    current = herdr.herdr_call("get", target, session=session).get("agent") or {}
    if not same_recipient(current, candidate):
        raise ValueError("recipient changed while resolving Herdr target; no nudge sent")

    def status():
        return policy.agent_status(current, store.address(args.to))

    if status() == "working":
        print(f"NUDGE DEFERRED {data['id']}: recipient working; no prompt sent; mail remains pending")
        return 2
    if status() not in {"idle", "done"}:
        raise ValueError("recipient is blocked/unknown; inspect the pane before sending input")
    input_state = herdr.wait_for_empty(target, expected_harness, args.input_wait, session=session)
    current = herdr.herdr_call("get", target, session=session).get("agent") or {}
    if not same_recipient(current, candidate):
        raise ValueError("recipient changed during input check; no nudge sent")
    if status() == "working":
        print(f"NUDGE DEFERRED {data['id']}: recipient working; no prompt sent; mail remains pending")
        return 2
    if status() not in {"idle", "done"}:
        input_state = "unknown"
    attempt = {
        "attempt_id": uuid.uuid4().hex,
        "ts": store.now(),
        "via": "herdr",
        "pane": pane,
        "target": target,
        "session_id": (current.get("agent_session") or {}).get("value"),
        "outcome": "unknown",
        "role": args.role,
        "herdr_session": session,
    }
    with store.locked():
        # Another sender or the recipient may have acted during discovery.
        data = store.locate(args.to, args.msg_id)
        skipped = skip_nudge(data, args)
        if skipped is not None:
            return skipped
        if (data.get("nudge_attempts") or []) != observed_attempts:
            raise ValueError("nudge attempts changed during discovery; inspect before retry")
        if not prepare_wake_batch(args, data, attempt):
            return 2
        data["nudge_attempts"] = [*observed_attempts, attempt]
        # Commit uncertainty before prompt. A killed sender must never assume
        # its notification was not sent, or retry it automatically.
        store.atomic_json(store.box(args.to, "inbox") / f"{data['id']}.json", data)
    # Recheck after claiming: a draft could appear while waiting for the lock.
    # All screen reads and bounded waits remain outside the global mail lock.
    if input_state == "empty":
        current = herdr.herdr_call("get", target, session=session).get("agent") or {}
        if not same_recipient(current, candidate):
            input_state = "unknown"
        elif status() == "working":
            input_state = "working"
        elif status() not in {"idle", "done"}:
            input_state = "unknown"
    if input_state == "empty":  # the last look before typing: nothing slow may come between them
        input_state = herdr.read_composer(target, expected_harness, 1, session=session)
    if input_state != "empty":
        attempt.update(
            outcome="deferred_working"
            if input_state == "working"
            else "input_busy"
            if input_state == "busy"
            else "input_unknown",
            finished_at=store.now(),
            guard="composer-v1",
        )
        finish_nudge(args, attempt)
        print(f"NUDGE DEFERRED {data['id']}: {attempt['outcome']}; no prompt sent; mail remains available")
        return 2
    # A plain read, without the lock: waiting here would give a person time to start a draft.
    if store.state(store.locate(args.to, args.msg_id)) != "pending":
        receipt_state = cancel_nudge_after_receipt(args, attempt)
        if receipt_state:
            print(f"NUDGE SKIPPED {data['id']}: recipient already {receipt_state}; transport not called")
            return 0
    text = nudge_notice(data, args.role, getattr(args, "notice", "legacy"))
    try:
        result = herdr.herdr_call("prompt", target, text, session=session)
        returned = result.get("agent") or {}
        if (returned.get("agent_session") or {}).get("value") != attempt["session_id"] or returned.get(
            "agent"
        ) != current.get("agent"):
            raise ValueError("Herdr reported a different recipient after prompt; inspect transport")
        attempt["outcome"] = "transport_accepted"
        attempt["finished_at"] = store.now()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        attempt["error"] = str(error)
        attempt["finished_at"] = store.now()
        finish_nudge(args, attempt)
        raise ValueError("nudge outcome unknown; inspect durable attempt before --retry") from error
    finish_nudge(args, attempt)
    print(f"NUDGE {data['id']} -> {data['to']} via {pane}: transport accepted, receipt not confirmed")
    return 0


def nudge_cli(args):
    # A deferred receiver batch is a normal tick. Keep manual nudge's exit
    # code 2 and let actual errors propagate to main, including uncertain I/O.
    status = cmd_nudge(args)
    return os.EX_TEMPFAIL if status == 2 and args.wake_batch_file else status
