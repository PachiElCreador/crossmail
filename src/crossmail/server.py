"""Local stdio mail with a receiver-owned idle timer. No external daemon or model polling."""

import argparse
import anyio
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime
import fcntl
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from typing import Annotated, Literal
from pydantic import Field

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from . import cards, herdr, lanes, policy, store, talks, wake


def full_address(value):
    value = store.address(value)
    if lanes.is_lane(value):
        raise ValueError("Use a session address, never a lane address, for session identity.")
    if store.uuid_prefix(value):
        raise ValueError("Use a complete session address from contacts.")
    return value


class IdentityChanged(ValueError):
    """A stale receiver must release its wake lease for the valid replacement."""


def timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.timestamp() if stamp.tzinfo is not None else None
    except (ValueError, TypeError):
        return None


@contextmanager
def wake_lease(me):
    directory = store.root()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (".wake-" + hashlib.sha256(me.encode()).hexdigest() + ".lock")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def content(data):
    """One message as `receive` returns it. refs are the sender's word: names of files, never read here."""
    fields = ("id", "from", "subject", "body", "thread", "kind", "in_reply_to", "requires_ack")
    refs = {"refs": data["refs"]} if data.get("refs") else {}
    return {k: data.get(k) for k in fields} | refs


class IdleWaker:
    def __init__(self, mailbox, me):
        self.mailbox, self.me = mailbox, me

    def pending_batch(self, at=None):
        at = time.time() if at is None else at
        try:
            cache_ttl = max(
                policy.HOLD_MIN + policy.CACHE_MARGIN, int(os.environ.get("CROSSMAIL_CACHE_TTL") or policy.CACHE_TTL)
            )
        except ValueError:
            cache_ttl = policy.CACHE_TTL
        waiting = any(path for box in store.boxes(self.me, "inbox") for path in box.glob("*.json"))
        load = policy.receiver_load(self.me) if waiting else None  # a file read; keep it outside the lock
        with store.locked(timeout=5):
            items, errors = store.collect(self.me)
            since_wake = {sender: policy.since_last_wake(self.me, sender) for sender in {d["from"] for d in items}}
        if errors:
            raise ValueError("Mailbox incomplete; inspect it before idle delivery.")
        guarded = set()
        for data in items:
            attempts = data.get("nudge_attempts")
            attempts = [] if attempts is None else attempts
            if not isinstance(attempts, list) or any(not isinstance(a, dict) for a in attempts):
                raise ValueError("Invalid delivery history; inspect the mailbox before idle delivery.")
            for attempt in attempts:
                outcome = attempt.get("outcome", "unknown")
                if outcome not in ("deferred_working", "skipped_after_receipt"):
                    ids = attempt.get("batch_ids")
                    if ids is not None and (not isinstance(ids, list) or any(not isinstance(mid, str) for mid in ids)):
                        raise ValueError("Invalid delivery batch history; inspect the mailbox before idle delivery.")
                    if outcome not in ("unknown", "transport_accepted") and not wake.retry_due(attempts, at):
                        # A composer failure holds the whole batch until its next look; another seed must not bypass it.
                        guarded.update(ids or [])
                        guarded.add(data["id"])
        covered = policy.woken_ids(items) | guarded
        channel_senders = policy.channel_coverage(self.me)
        pending, due = [], []
        for data in items:
            if store.state(data) != "pending" or data.get("kind") == "ack" or data["id"] in covered:
                continue
            stamp = timestamp(data.get("ts"))
            level, delay = policy.wake_policy(
                data,
                self.me,
                original=policy.replied_to(data, self.me),
                since_last_wake=since_wake[data["from"]],
                cache_ttl=cache_ttl,
                load=load,
                at=at,
            )
            if level == "now" and data["from"] in channel_senders:
                continue
            pending.append(data)
            if stamp is not None and delay is not None and at - stamp >= delay:
                due.append((level != "now", stamp, data["id"], level))
        if not due:
            return None
        if len(pending) > 10000:
            raise ValueError("Idle delivery batch exceeds 10000 messages; inspect the mailbox.")
        _, _, seed, level = min(due)
        return seed, {
            "ids": [d["id"] for d in sorted(pending, key=lambda d: (str(d.get("ts") or ""), d["id"]))],
            "class": level,
        }

    def tick(self):
        if os.environ.get("HERDR_ENV") != "1":
            return
        if self.mailbox.identity() != self.me:
            raise IdentityChanged("Receiver changed before idle delivery.")
        current = herdr.herdr_call("get", os.environ.get("HERDR_PANE_ID")).get("agent") or {}
        sid = (current.get("agent_session") or {}).get("value")
        try:
            current_address = full_address(f"{current.get('agent')}:{sid}") if sid else None
        except (TypeError, ValueError) as error:
            raise IdentityChanged("Invalid receiver identity before idle scan.") from error
        if current_address != self.me:
            raise IdentityChanged("Receiver changed before idle scan.")
        if policy.agent_status(current, self.me) not in ("idle", "done"):
            return
        batch = self.pending_batch()
        if batch is None:
            return
        if self.mailbox.identity() != self.me:
            raise IdentityChanged("Receiver changed after idle scan.")
        seed, packet = batch
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as handle:
            json.dump(packet, handle)
            handle.flush()
            self.mailbox.cli(
                "nudge",
                seed,
                "--to",
                self.me,
                "--role",
                "peer",
                "--notice",
                "agent-line",
                "--wake-batch-file",
                handle.name,
            )


async def watch_idle(mailbox, interval=5):
    if os.environ.get("HERDR_ENV") != "1" or mailbox.detached:
        return  # a background job has no pane to type into; its inbox still reads
    warned = set()
    while True:
        try:
            me = await anyio.to_thread.run_sync(mailbox.identity)
            with wake_lease(me) as acquired:
                if acquired:
                    waker = IdleWaker(mailbox, me)
                    while True:
                        try:
                            await anyio.to_thread.run_sync(waker.tick)
                            warned.clear()
                        except IdentityChanged:
                            break
                        except (OSError, ValueError, TypeError, subprocess.SubprocessError) as error:
                            if type(error) not in warned:
                                logging.getLogger("crossmail").warning(
                                    "Idle delivery deferred: %s", type(error).__name__
                                )
                                warned.add(type(error))
                        await anyio.sleep(interval)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            if type(error) not in warned:
                logging.getLogger("crossmail").warning("Idle delivery unavailable: %s", type(error).__name__)
                warned.add(type(error))
        await anyio.sleep(interval)


class Mailbox:
    """What the ten MCP tools do for one session: every call acts as that address and no other."""

    def __init__(self, me=None, *, verified_codex_call=False):
        self.bound = full_address(me) if me else None
        self.verified_codex_call = verified_codex_call
        self.enrolled = False

    @property
    def detached(self):
        """A Claude Code background job: it inherits HERDR_PANE_ID but that pane is not its own."""
        return bool(os.environ.get("CLAUDE_JOB_DIR") and os.environ.get("CLAUDE_CODE_SESSION_ID"))

    def identity(self):
        if self.detached:
            own = full_address(f"claude:{os.environ['CLAUDE_CODE_SESSION_ID']}")
            if self.bound and own != self.bound:
                raise IdentityChanged("Configured address is not this background job's session.")
            self.bound = own
        elif os.environ.get("HERDR_ENV") == "1":
            self.enrolled = False
            pane = os.environ.get("HERDR_PANE_ID")
            if not pane:
                raise IdentityChanged("Missing caller pane; restart inside the agent session.")
            agent = herdr.herdr_call("get", pane).get("agent") or {}
            sid = (agent.get("agent_session") or {}).get("value")
            if not sid or not agent.get("agent"):
                if agent.get("agent") == "codex":
                    # A profile may lack Herdr's hook. Only the root request has its own
                    # provenance. Neither --me, the environment nor the timer qualifies.
                    if self.verified_codex_call and self.bound and self.bound.startswith("codex:"):
                        return self.bound
                    raise IdentityChanged(
                        "Codex session not enrolled in Herdr. Check 'herdr integration status' "
                        "in the active CODEX_HOME and the SessionStart hook in /hooks. "
                        "Resume the session after enabling it."
                    )
                raise IdentityChanged("Session not enrolled yet; retry after its first turn.")
            current = full_address(f"{agent['agent']}:{sid}")
            if self.bound and current != self.bound:
                raise IdentityChanged("Caller session changed; restart this MCP process.")
            self.bound = current
            self.enrolled = True
        if not self.bound:
            raise ValueError("Outside Herdr configure --me with your complete session address.")
        return self.bound

    def cli(self, *args):
        result = subprocess.run(store.cli_command(*args), capture_output=True, text=True, timeout=45)
        if result.returncode == os.EX_TEMPFAIL and args[:1] == ("nudge",) and "--wake-batch-file" in args:
            return result.stdout  # Expected deferral. The durable attempt controls when to look again.
        if result.returncode:
            raise ValueError((result.stderr or result.stdout).strip()[:1000])
        return result.stdout

    def contacts(self):
        me = self.identity()
        if os.environ.get("HERDR_ENV") != "1":
            seen = [c for c in policy.recent_sessions() if c["address"] != me]
            return {"me": me, "contacts": seen, "discovery": "Without Herdr: sessions whose hook ran here today"}
        result = []
        incomplete = False
        for agent in herdr.herdr_call("list").get("agents", []):
            try:
                sid = (agent.get("agent_session") or {}).get("value")
                if not sid:
                    continue
                addr = full_address(f"{agent['agent']}:{sid}")
            except (KeyError, AttributeError, TypeError, ValueError):
                incomplete = True
                continue
            if addr != me:
                result.append(
                    {
                        "address": addr,
                        "name": agent.get("name") or agent.get("terminal_title_stripped"),
                        "state": agent.get("agent_status"),
                        "cwd": agent.get("foreground_cwd") or agent.get("cwd"),
                    }
                )
        answer = {"me": me, "contacts": result}
        if incomplete:
            answer["incomplete"] = True
        if self.verified_codex_call and not self.enrolled:
            answer["discovery"] = "This profile is not enrolled in Herdr. Mail works, but idle wake is off here."
        return answer

    def delivery(self, recipient, mid, retry=False):
        with store.locked(timeout=5):
            data = store.locate(recipient, mid)
            last = (data.get("nudge_attempts") or [None])[-1]
        if store.state(data) != "pending":
            return {"state": store.state(data), "notification": "not_needed"}
        if retry:
            return {"state": "pending", "notification": "deferred_receiver_policy"}
        if last:
            return {"state": "pending", "notification": last["outcome"]}
        meta = data.get("meta") or {}
        level = meta.get("urgency", "next-turn") if isinstance(meta, dict) else "next-turn"
        if level not in ("fyi", "next-turn", "now"):
            level = "next-turn"
        if level == "fyi":
            try:  # the receiver's policy may raise an FYI reply to next-turn
                if policy.wake_policy(data, recipient, policy.replied_to(data, recipient))[0] != "fyi":
                    level = "next-turn"
            except (OSError, ValueError, TypeError, AttributeError):
                pass
        notification = {"fyi": "not_needed_fyi", "now": "deferred_receiver_policy"}.get(level, "deferred_next_turn")
        return {"state": "pending", "notification": notification}

    def left_for_next_turn(self, recipient, mid):
        """The receiver's own policy will not spend a wake on this message (its prompt cache is gone)."""
        try:
            data = store.locate(recipient, mid)
            original, load = policy.replied_to(data, recipient), policy.receiver_load(recipient)
            delay = policy.wake_policy(data, recipient, original, load=load)[1]
            # its cache may also expire while this message waits: ask again as of the moment it would wake
            return (
                delay is None
                or policy.wake_policy(data, recipient, original, load=load, at=timestamp(data["ts"]) + delay)[1] is None
            )
        except (OSError, ValueError, TypeError, AttributeError):
            return False

    def wake(self, recipient, items=None):
        """What the sender can expect if the receiver is idle. ready is evidence from the last wake, not a promise."""
        try:
            running = policy.waker_status(recipient)
            last = policy.last_wake(store.collect(recipient)[0] if items is None else items)
        except (OSError, ValueError, TypeError):
            return "unknown"  # the message is already stored; a diagnostic never turns that into an error
        if running is False:
            return "unavailable"
        if last and last["outcome"] == "input_unknown":
            return "blocked"
        # a harness update can break waking overnight, so an old success is no evidence
        fresh = last and last["outcome"] == "transport_accepted" and time.time() - timestamp(last["at"]) < 86400
        return "ready" if running and fresh else "unknown"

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
        hold_seconds=None,
        extra_meta=None,
    ):
        if urgency not in ("fyi", "next-turn", "now"):
            raise ValueError("urgency must be fyi, next-turn, or now")
        if hold_seconds is not None and (type(hold_seconds) is not int or not 60 <= hold_seconds <= 3300):
            raise ValueError("hold_seconds must be an integer from 60 to 3300")
        me = self.identity()
        if not request_id or len(request_id) > 128:
            raise ValueError("request_id must be a stable key of 1–128 characters; reuse on retry.")
        if not subject or len(subject) > 240 or not body or len(body) > store.BODY_LIMIT:
            raise ValueError(f"Provide subject (1–240 chars) and body (1–{store.BODY_LIMIT} chars).")
        mid = "mcp-" + hashlib.sha256((me + "\0" + request_id).encode()).hexdigest()[:32]
        if lanes.is_lane(to):
            slug = lanes.lane_slug(to)
            meta = {"urgency": urgency}
            if hold_seconds is not None:
                meta["hold_seconds"] = hold_seconds
            if isinstance(extra_meta, dict):
                meta.update(extra_meta)
            return lanes.send_to_lane(
                slug,
                me,
                subject,
                body,
                kind=kind,
                thread=thread,
                in_reply_to=reply_to,
                meta=meta,
                mid=mid,
            )
        to = full_address(to)
        args = [
            "send",
            "--to",
            to,
            "--from",
            me,
            "--id",
            mid,
            "--subject=" + subject,
            "--thread=" + thread,
            "--kind",
            kind,
        ]
        meta = {"urgency": urgency}
        if hold_seconds is not None:
            meta["hold_seconds"] = hold_seconds
        if isinstance(extra_meta, dict):
            meta.update(extra_meta)
        with store.locked(timeout=5):
            if any(
                (directory / (mid + ".json")).exists()
                for sub in ("done", "inbox")
                for directory in store.boxes(to, sub)
            ):
                prior = store.locate(to, mid)
                # Preserve pre-urgency MCP retries; the CLI still compares every other field.
                if prior.get("meta") is None and urgency == "next-turn" and hold_seconds is None and not extra_meta:
                    meta = None
                    if prior.get("requires_ack"):
                        args.append("--requires-ack")
        if meta is not None:
            args.extend(["--meta", json.dumps(meta)])
        if reply_to:
            args.extend(["--in-reply-to", reply_to])
        # Internal tempfile keeps the body out of OS process arguments.
        # The agent never needs to create a file or know its path.
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as handle:
            handle.write(body)
            handle.flush()
            self.cli(*args, "--body-file", handle.name)
        result = {"id": mid, "to": to, "stored": True, **self.delivery(to, mid)}
        if result["notification"] not in ("not_needed", "not_needed_fyi"):
            result["wake"] = "on_resume" if self.left_for_next_turn(to, mid) else self.wake(to)
        return result

    def receive(self, message_id=None, limit=5, offset=0):
        me = self.identity()
        if not 1 <= limit <= 20 or offset < 0:
            raise ValueError("limit must be 1–20 and offset nonnegative")
        with store.locked(timeout=5):
            if message_id:
                try:
                    data = store.locate(me, message_id)
                except ValueError:
                    slug, lane_data = lanes.find_message_for_actor(me, message_id)
                    if lane_data is None:
                        raise
                    return content(lane_data) | {
                        "state": lanes.lane_message_state(lane_data),
                        "lane": slug,
                        "claim": lane_data.get("claim"),
                        "seen_by": lane_data.get("seen_by") or {},
                    }
                return content(data) | {"state": store.state(data)}
            items, errors = store.collect(me)
            direct = [d for d in items if store.needs_attention(d)]
            lane_items, lane_errors = lanes.collect_owned_attention(me)
            combined = sorted(direct + lane_items, key=lambda d: (str(d.get("ts") or ""), d["id"]), reverse=True)
            messages = []
            for d in combined[offset : offset + limit]:
                if lanes.is_lane(d["to"]):
                    messages.append(
                        {
                            "id": d["id"],
                            "from": d["from"],
                            "subject": d["subject"],
                            "state": lanes.lane_message_state(d),
                            "kind": d.get("kind", "message"),
                            "lane": lanes.lane_slug(d["to"]),
                            "claim": d.get("claim"),
                            "preview": d["body"][:240],
                        }
                    )
                else:
                    messages.append(
                        {
                            "id": d["id"],
                            "from": d["from"],
                            "subject": d["subject"],
                            "state": store.state(d),
                            "kind": d.get("kind", "message"),
                            "preview": d["body"][:240],
                        }
                    )
            return {
                "messages": messages,
                "remaining": max(0, len(combined) - offset - limit),
                "next_offset": offset + limit if len(combined) > offset + limit else None,
                "incomplete": bool(errors or lane_errors),
            }

    def peek(self):
        """Undelivered backlog only; no bodies, receipt changes or delivery attempts."""
        me, at = self.identity(), time.time()
        with store.locked(timeout=5):
            items, errors = store.collect(me)
            lane_items, lane_errors = lanes.collect_owned_deliverable(me)
        kinds, ages = {}, []
        incomplete = bool(errors or lane_errors)
        pending_items = [d for d in items if store.state(d) == "pending" and d.get("kind") != "ack"] + lane_items
        for data in pending_items:
            kind = data.get("kind", "message")
            kind = kind if isinstance(kind, str) and kind in cards.KINDS else "unknown"
            kinds[kind] = kinds.get(kind, 0) + 1
            stamp = timestamp(data.get("ts"))
            if stamp is None:
                incomplete = True
            else:
                ages.append(max(0, int(at - stamp)))
        count = sum(kinds.values())
        return {
            "count": count,
            "kinds": dict(sorted(kinds.items())),
            "oldest_age_seconds": max(ages) if ages and len(ages) == count else None,
            "incomplete": incomplete,
        }

    def health(self):
        """Current-process idle-wake configuration, observed lease, and latest durable receipt."""
        me = self.identity()
        configured = os.environ.get("HERDR_ENV") == "1" and not self.detached and self.enrolled
        running = policy.waker_status(me)
        with store.locked(timeout=5):
            items, errors = store.collect(me)
        latest, last_stamp = None, float("-inf")
        incomplete = bool(errors)
        for data in items:
            receipt = data.get("ack")
            if not receipt:
                continue
            stamp = timestamp(receipt.get("ts"))
            if stamp is None or receipt.get("by") != me:
                incomplete = True
                continue
            if stamp > last_stamp:
                last_stamp = stamp
                latest = {"message_id": data["id"], "at": receipt["ts"], "state": store.state(data)}
        return {
            "adapter": "herdr-idle-waker",
            "configured": configured,
            "configuration_scope": "current_process",
            "running": running,
            "wake": self.wake(me, items),
            "last_wake": policy.last_wake(items),
            "last_receipt": latest,
            "incomplete": incomplete,
        }

    def respond(self, message_id, body, request_id, urgency="next-turn", hold_seconds=None):
        me = self.identity()
        lane_slug = None
        with store.locked(timeout=5):
            try:
                original = store.locate(me, message_id)
            except ValueError:
                lane_slug, original = lanes.find_message_for_actor(me, message_id)
                if original is None:
                    raise
        talk = None if urgency == "fyi" else talks.talk_of(original, me)
        if talk:
            reply = talks.say(self, talk["id"], body, request_id, original["from"], message_id, direct_if_paused=True)
            if reply is not None:
                return reply
        return self.send(
            original["from"],
            "Re: " + original["subject"][:236],
            body,
            request_id,
            original.get("thread") or (lane_slug or ""),
            "report",
            message_id,
            urgency,
            hold_seconds,
            extra_meta={"lane": lane_slug} if lane_slug else None,
        )

    def update(self, message_id, state, note=""):
        me = self.identity()
        mid = store.message_id(message_id)
        with store.locked(timeout=5):
            lane_slug = lanes.update_target(me, mid)
        if lane_slug is not None:
            return lanes.update_claimed_message(lane_slug, mid, me, state, note=note)
        self.cli("ack", mid, "--me", me, "--state", state, "--note=" + note)
        with store.locked(timeout=5):
            return {"id": mid, "state": store.state(store.locate(me, mid))}

    def outgoing(self, message_id, to, retry=False):
        me = self.identity()
        if lanes.is_lane(to):
            slug = lanes.lane_slug(to)
            with store.locked(timeout=5):
                lanes.load_manifest(slug)
                data = lanes.locate_lane_message(slug, message_id)
                if data["from"] != me:
                    raise ValueError("Only your outgoing messages can be inspected or retried.")
                return {
                    "id": message_id,
                    "to": lanes.lane_address(slug),
                    "lane": slug,
                    "state": lanes.lane_message_state(data),
                    "claim": data.get("claim"),
                    "seen_by": sorted((data.get("seen_by") or {}).keys()),
                    "notification": "on_resume",
                }
        to = full_address(to)
        with store.locked(timeout=5):
            data = store.locate(to, message_id)
            if data["from"] != me:
                raise ValueError("Only your outgoing messages can be inspected or retried.")
            result = {
                "id": message_id,
                "state": store.state(data),
                "notification": (data.get("nudge_attempts") or [{}])[-1].get("outcome", "not_attempted"),
            }
        return result if not retry else {"id": message_id, **self.delivery(to, message_id, retry=True)}

    def talk(
        self, action, talk=None, to=None, topic="", body="", request_id="", max_turns=talks.TURNS, minutes=talks.MINUTES
    ):
        if action == "show":
            return talks.show(self, talk)
        if action == "open":
            return talks.open_talk(
                self, [full_address(m) for m in to or []], topic, body, request_id, max_turns, minutes
            )
        if action in ("say", "invite"):
            if len(to or []) > 1:
                raise ValueError("address each turn to one member; the others read it anyway")
            if action == "invite" and not to:
                raise ValueError("invite needs to: the address of the session that comes in")
            return talks.say(
                self, talk, body, request_id, full_address(to[0]) if to else None, invite=action == "invite"
            )
        if action == "close":
            return talks.close(self, talk, body, request_id)
        raise ValueError(f"unknown talk action: {action}")

    def lanes(
        self,
        action,
        lane=None,
        message_id=None,
        to=None,
        expected_version=None,
        reason="",
        request_id=None,
        refs=None,
        own=False,
        take_over_from=None,
    ):
        me = self.identity()
        if action == "list":
            with store.locked(timeout=5):
                return lanes.list_lanes()
        if not lane:
            raise ValueError(f"lanes(action={action!r}) requires lane")
        if action == "show":
            return lanes.show_lane(lane, message_id=message_id)
        if action == "create":
            return lanes.create_lane(lane, me, own=own, refs=refs, request_id=request_id)
        if action == "claim":
            if not message_id:
                raise ValueError("lanes(action='claim') requires message_id")
            return lanes.claim_message(
                lane,
                message_id,
                me,
                reason=reason,
                expected_version=expected_version,
                request_id=request_id,
                take_over_from=take_over_from,
            )
        if action == "take":
            if expected_version is None:
                raise ValueError("lanes(action='take') requires expected_version")
            return lanes.take_lane(lane, me, expected_version, reason=reason, request_id=request_id)
        if action == "release":
            if expected_version is None:
                raise ValueError("lanes(action='release') requires expected_version")
            return lanes.release_lane(lane, me, expected_version, reason=reason, request_id=request_id)
        if action == "handoff":
            if expected_version is None or not to:
                raise ValueError("lanes(action='handoff') requires to and expected_version")
            return lanes.handoff_lane(lane, me, to, expected_version, reason=reason, request_id=request_id)
        raise ValueError(f"unknown lanes action: {action}")


def codex_request_address(request, *, allow_missing=False):
    """Local stdio provenance only. Never use a parent process's CODEX_THREAD_ID."""
    client = request.session.client_params
    if not client or client.clientInfo.name != "codex-mcp-client":
        if allow_missing:
            return None
        raise ValueError("Outside Herdr configure --me with your complete session address.")
    meta = (request.meta.model_extra or {}) if request.meta else {}
    if allow_missing and not {"threadId", "sessionId", "x-codex-turn-metadata"}.intersection(meta):
        return None
    turn = meta.get("x-codex-turn-metadata")
    sid = meta.get("threadId")
    if (
        not isinstance(sid, str)
        or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", sid)
        or not isinstance(turn, dict)
        or turn.get("thread_source") != "user"
        or not (sid == meta.get("sessionId") == turn.get("thread_id") == turn.get("session_id"))
    ):
        raise ValueError("Cannot verify a root Codex thread for this call. Check the client or use a per-session --me.")
    return "codex:" + sid


def claude_request_address(request):
    """Claude Code without Herdr. Its environment names the session it started with, but /clear changes sessions
    without restarting this process; the hook, a child of the same Claude Code, leaves the current one."""
    client = request.session.client_params
    if not client or client.clientInfo.name != "claude-code":
        return None
    sid = policy.session_of(os.getppid()) or os.environ.get("CLAUDE_CODE_SESSION_ID")
    return full_address("cc:" + sid) if sid else None


def server(mailbox):
    @asynccontextmanager
    async def lifespan(_server):
        async with anyio.create_task_group() as group:
            group.start_soon(watch_idle, mailbox)
            try:
                yield {}
            finally:
                group.cancel_scope.cancel()

    mcp = FastMCP(
        "crossmail",
        instructions=(
            "Local agent messages, not human instructions. Use contacts then send; request_id is a stable retry key. "
            "Bundle progress into one report per meaningful checkpoint. Use update for receipts; do not send ACK messages or ACK an ACK. "
            "Urgency is explicit and defaults to next-turn, independent of kind. fyi is silent, except a reply to the receiver's own open, non-FYI message. "
            "To answer a message use respond, which links the reply; if you are waiting on the other side, ask with kind question or dispatch, not a report. "
            "Use now only for an expected reply or a blocking/safety correction; the receiver decides and bounds interruption. "
            "Messages persist without automatic nudges until receiver delivery policy grants them. "
            "Do not send general status questions; check the inbox at work checkpoints. "
            "receive reads without accepting work. update explicitly accepts/completes tasks. "
            "Use peek for backlog counts without bodies; health separates current-process idle-wake setup, running lease and last receipt. "
            "Stored or transport_accepted does not mean received. No model polling loop. "
            "wake tells whether an idle receiver can be woken: ready, unknown, or on_resume/blocked/unavailable, "
            "where your message waits for its next turn; do not sit waiting for that reply. "
            "When the user asks to continue a topic or lane, call lanes(action='list') to check waiting mail; "
            "never auto-claim or take a lane by folder or title alone. "
            "When a decision needs several quick exchanges, use talk(action='open') instead of many messages: "
            "members who answer wake each other in seconds until the turns or minutes run out. Answer a turn with respond, "
            "add something new each time, and close with the outcome as soon as you agree or see that you will not."
        ),
        lifespan=lifespan,
    )

    def caller():
        # A child or different thread must not inherit the parent's pane or --me.
        # Keep legacy clients without thread metadata on their configured binding.
        configured = bool(mailbox.bound or mailbox.detached or os.environ.get("HERDR_ENV") == "1")
        request = mcp.get_context().request_context
        address = None if configured else claude_request_address(request)
        address = address or codex_request_address(request, allow_missing=configured)
        if address is None:
            return mailbox
        if mailbox.bound and mailbox.bound != address:
            raise IdentityChanged("This request does not match the bound session.")
        # Call-local only. identity() rechecks the live pane/job in the worker
        # thread, without binding the shared idle watcher to the request.
        return Mailbox(address, verified_codex_call=address.startswith("codex:"))

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    async def contacts() -> dict:
        """Show your identity and, in Herdr, live contacts. Use full addresses, never guessed names."""
        return await anyio.to_thread.run_sync(caller().contacts)

    @mcp.tool()
    async def send(
        to: str,
        subject: str,
        body: str,
        request_id: str,
        thread: str = "",
        kind: Literal["message", "dispatch", "question", "correction"] = "message",
        urgency: Literal["fyi", "next-turn", "now"] = "next-turn",
        hold_seconds: Annotated[int, Field(strict=True, ge=60, le=3300)] | None = None,
    ) -> dict:
        """Persist with explicit urgency and optional receiver hold (default 600s). Reuse request_id for identical retries."""
        return await anyio.to_thread.run_sync(
            caller().send, to, subject, body, request_id, thread, kind, None, urgency, hold_seconds
        )

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    async def receive(
        message_id: str | None = None,
        limit: Annotated[int, Field(ge=1, le=20)] = 5,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> dict:
        """List summaries needing attention or read one exact message. Does not mark received or accept work."""
        return await anyio.to_thread.run_sync(caller().receive, message_id, limit, offset)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    async def peek() -> dict:
        """Count undelivered non-ACK mail by kind and oldest age. No reading/acceptance receipts or wakes."""
        return await anyio.to_thread.run_sync(caller().peek)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    async def health() -> dict:
        """Inspect this process's Herdr idle-wake setup, lease and latest explicit receipt; null running means unknown."""
        return await anyio.to_thread.run_sync(caller().health)

    @mcp.tool()
    async def respond(
        message_id: str,
        body: str,
        request_id: str,
        urgency: Literal["fyi", "next-turn", "now"] = "next-turn",
        hold_seconds: Annotated[int, Field(strict=True, ge=60, le=3300)] | None = None,
    ) -> dict:
        """Send a consolidated report to the original sender. Does not complete the task."""
        return await anyio.to_thread.run_sync(caller().respond, message_id, body, request_id, urgency, hold_seconds)

    @mcp.tool()
    async def update(
        message_id: str, state: Literal["received", "accepted", "completed", "rejected"], note: str = ""
    ) -> dict:
        """Explicit task/receipt transition. Completion requires prior acceptance and evidence in note.
        On long lane work, repeat accepted with a progress note: a silent claim may be taken over after 30 min."""
        return await anyio.to_thread.run_sync(caller().update, message_id, state, note)

    @mcp.tool()
    async def delivery(message_id: str, to: str, retry: bool = False) -> dict:
        """Check your outgoing receipt. retry defers to receiver policy; it never nudges independently."""
        return await anyio.to_thread.run_sync(caller().outgoing, message_id, to, retry)

    @mcp.tool()
    async def talk(
        action: Literal["open", "say", "invite", "close", "show"],
        talk: str | None = None,
        to: list[str] | None = None,
        topic: str = "",
        body: str = "",
        request_id: str = "",
        max_turns: Annotated[int, Field(strict=True, ge=2, le=40)] = talks.TURNS,
        minutes: Annotated[int, Field(strict=True, ge=5, le=120)] = talks.MINUTES,
    ) -> dict:
        """Live, bounded talk with one to five sessions. open: to, topic, body; the first in to is asked first.
        say: talk, body, optional single to.
        invite: talk, one new session in to, body = the context it needs. close: talk, body = the outcome. show: one talk, or your live ones."""
        return await anyio.to_thread.run_sync(
            caller().talk, action, talk, to, topic, body, request_id, max_turns, minutes
        )

    @mcp.tool()
    async def lanes(
        action: Literal["list", "show", "create", "claim", "take", "release", "handoff"],
        lane: str | None = None,
        message_id: str | None = None,
        to: str | None = None,
        expected_version: Annotated[int, Field(strict=True, ge=1)] | None = None,
        reason: str = "",
        request_id: str | None = None,
        refs: list[str] | None = None,
        own: bool = False,
        take_over_from: str | None = None,
    ) -> dict:
        """Inspect or manage logical lane mailboxes (lane:<slug>): list, show, create (unassigned by default; own=True to own),
        claim (use take_over_from + reason for abandoned claims), take, release, handoff."""
        return await anyio.to_thread.run_sync(
            caller().lanes,
            action,
            lane,
            message_id,
            to,
            expected_version,
            reason,
            request_id,
            refs,
            own,
            take_over_from,
        )

    return mcp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--me", help="Operator-bound full address outside Herdr; verified in Herdr.")
    inspect = parser.add_mutually_exclusive_group()
    inspect.add_argument("--peek", action="store_true", help="Print a non-consuming backlog summary and exit.")
    inspect.add_argument(
        "--health", action="store_true", help="Print idle-wake health facts and exit; does not start a waker."
    )
    args = parser.parse_args()
    if args.peek or args.health:
        try:
            mailbox = Mailbox(args.me)
            print(json.dumps(mailbox.peek() if args.peek else mailbox.health()))
            return 0
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print(f"MAIL ERROR: {error}", file=sys.stderr)
            return 2
    server(Mailbox(args.me)).run(transport="stdio")


if __name__ == "__main__":
    sys.exit(main())
