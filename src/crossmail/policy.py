"""When a message may wake its receiver, and what that wake would cost. The receiver decides, not the sender.

The cost comes from the receiver's own transcript: how full its context is and whether its cache is still warm.
"""

from datetime import datetime
import fcntl
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import time

from . import store, talks


HOLD_DEFAULT, HOLD_MIN, HOLD_MAX = (
    600,
    60,
    3300,
)  # seconds a next-turn message waits before it may wake an idle receiver
SMALL_CONTEXT = 400_000  # tokens: a starting point, see small_context()
CACHE_TTL, CACHE_MARGIN = 3600, 300  # receiver's prompt-cache lifetime: a heuristic, never a guarantee
NOW_GAP = 600  # one granted now per sender per window; the rest ride as next-turn


def urgency(data):
    """Class the sender asked for: fyi (never wakes), next-turn (default) or now.
    A request only: wake_policy decides what the receiver grants. Kind no longer implies urgency."""
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    level = meta.get("urgency")
    return level if isinstance(level, str) and level in ("now", "next-turn", "fyi") else "next-turn"


def replied_to(data, me):
    """The envelope data answers, only from the receiver's OWN sent copies (send writes them):
    the counterparty's mailbox is the sender's to forge. None when absent or unreadable."""
    mid = data.get("in_reply_to")
    if not isinstance(mid, str):
        return None
    try:
        store.message_id(mid)
        for directory in store.boxes(me, "sent"):
            path = directory / f"{mid}.json"
            if path.exists():
                original = store.envelope(path)
                return original if original.get("from") == store.address(me) and original.get("id") == mid else None
    except (OSError, ValueError, TypeError):
        pass
    return None


def channel_offered(data):
    """The live channel already claimed this envelope in a woken batch and is waiting for receipt."""
    attempts = data.get("nudge_attempts")
    return isinstance(attempts, list) and any(
        isinstance(a, dict) and a.get("via") == "channel" and a.get("outcome") == "unknown" for a in attempts
    )


WOKEN = {"unknown", "transport_accepted"}  # the transport may have woken the receiver


def woken_ids(items):
    """Ids some transport (channel, Herdr, queue) already woke the receiver for, or may have.
    A batch claim may live only on its seed envelope (batch_ids), even after the seed is archived,
    so pass inbox AND done. Deferred outcomes (input_busy, input_unknown) never called the transport.
    A restart or an expired rate limit is no licence to repeat an uncertain transport; these
    envelopes still ride on the next busy or regular boundary."""
    covered = set()
    for data in items:
        attempts = data.get("nudge_attempts")
        for a in attempts if isinstance(attempts, list) else []:
            if isinstance(a, dict) and a.get("outcome", "unknown") in WOKEN:
                covered.add(data["id"])
                ids = a.get("batch_ids")
                covered.update(i for i in ids if isinstance(i, str)) if isinstance(ids, list) else None
    return covered


def last_wake(items):
    """Outcome and time of the latest attempt to wake this receiver, or None. A wake that was put off only
    because the receiver was working says nothing about whether it can be woken."""
    found = None
    for data in items:
        attempts = data.get("nudge_attempts")
        for a in attempts if isinstance(attempts, list) else []:
            if not isinstance(a, dict) or a.get("outcome") not in WOKEN | {"input_busy", "input_unknown"}:
                continue
            try:
                stamp = datetime.fromisoformat(a["ts"])
                if stamp.tzinfo is None:
                    continue
                stamp = stamp.timestamp()
            except (KeyError, TypeError, ValueError):
                continue
            if found is None or stamp > found[0]:
                found = stamp, {"outcome": a["outcome"], "at": a["ts"]}
    return found and found[1]


def wake_ledger(addr):
    return store.root() / (".wakes-" + hashlib.sha256(addr.encode()).hexdigest() + ".json")


def since_last_wake(addr, sender):
    """Seconds since sender's last granted now to addr, None if never. Durable: restarts and the
    passive hook see the same rate limit as the process that woke the receiver. A ledger that exists
    but cannot be read fails closed (0: just woke) until record_wake rewrites it."""
    path = wake_ledger(addr)
    try:
        ledger = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(ledger, dict):
            return 0.0
        last = ledger.get(sender)
        if last is None:
            return None
        if isinstance(last, bool) or not isinstance(last, (int, float)):
            return 0.0
        return max(0.0, time.time() - float(last))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, AttributeError):
        return 0.0


def record_wake(addr, sender):
    """Call under store.locked(). Expired entries are pruned; one small private file per receiver."""
    try:
        ledger = json.loads(wake_ledger(addr).read_text(encoding="utf-8"))
        ledger = ledger if isinstance(ledger, dict) else {}
    except (OSError, ValueError):
        ledger = {}
    now = time.time()
    ledger = {
        k: v
        for k, v in ledger.items()
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= now - v < NOW_GAP
    }
    ledger[sender] = now
    store.atomic_json(wake_ledger(addr), ledger)  # mkstemp: 0600, fsync, atomic replace


def receiver_file(addr):
    return store.root() / (".receiver-" + hashlib.sha256(addr.encode()).hexdigest() + ".json")


def note_transcript(addr, path):
    """Hooks know where their session is recorded; the waker needs it to weigh what a wake costs."""
    try:
        if not isinstance(path, str) or not Path(path).is_file():
            return
        note = receiver_file(addr)
        known = {"address": addr, "transcript": path}
        try:
            if json.loads(note.read_text(encoding="utf-8")) == known:
                return
        except (OSError, ValueError):
            pass  # absent or damaged: write it again
        store.atomic_json(note, known)
    except (OSError, ValueError, AttributeError):
        pass  # an estimate: without it the fixed hold applies


def recent_sessions(hours=24):
    """Sessions that ran a hook in this mailbox and whose transcript moved lately, newest first."""
    found = []
    for note in store.root().glob(".receiver-*.json"):
        try:
            data = json.loads(note.read_text(encoding="utf-8"))
            moved = os.stat(data["transcript"]).st_mtime
            if time.time() - moved < hours * 3600:
                found.append((moved, store.address(data["address"])))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    stamp = lambda at: datetime.fromtimestamp(at).astimezone().isoformat(timespec="seconds")
    return [{"address": addr, "last_active": stamp(at)} for at, addr in sorted(found, reverse=True)]


def session_file(pid):
    return store.root() / f".claude-{pid}.json"


@lru_cache(maxsize=1)
def parent_started(pid):
    """A PID can be reused after a restart. A live child keeps the same parent until it exits."""
    if pid <= 1 or pid != os.getppid():
        return None
    try:
        value = subprocess.check_output(
            ["/bin/ps", "-p", str(pid), "-o", "lstart="],
            env={"LC_ALL": "C", "TZ": "UTC"},
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=1,
        ).strip()
        return value or None
    except (OSError, subprocess.SubprocessError):
        return None


def note_session(pid, sid):
    """Without Herdr, tell the MCP server under the same Claude Code process which session it serves now."""
    try:
        if os.environ.get("HERDR_ENV") != "1" and (started := parent_started(pid)) and session_of(pid) != sid:
            store.atomic_json(session_file(pid), {"session": sid, "started": started})
    except OSError:
        pass  # the server falls back to the session Claude Code started with


def session_of(pid):
    try:
        note = json.loads(session_file(pid).read_text(encoding="utf-8"))
        if not note["started"] or note["started"] != parent_started(pid):
            return None
        sid = note["session"]
        return sid if store.SESSION_ID.fullmatch(sid) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def usage_of(entry):
    """(context tokens, prompt-cache lifetime or None) of one recorded model call, or None. One reader per harness."""
    message, payload = entry.get("message"), entry.get("payload")
    if entry.get("type") == "assistant" and isinstance(message, dict) and isinstance(message.get("usage"), dict):
        use = message["usage"]
        made = use.get("cache_creation") if isinstance(use.get("cache_creation"), dict) else {}
        ttl = 3600 if made.get("ephemeral_1h_input_tokens") else 300 if made.get("ephemeral_5m_input_tokens") else None
        return sum(
            use.get(k) or 0
            for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
        ), ttl
    if isinstance(payload, dict) and payload.get("type") == "token_count":
        return ((payload.get("info") or {}).get("last_token_usage") or {}).get("total_tokens") or 0, None
    if entry.get("source") == "MODEL" and "cache_read_tokens" in entry:
        return sum(entry.get(k) or 0 for k in ("input_tokens", "cache_read_tokens", "output_tokens")), None
    return None


def transcript_tail(addr, size=2 << 20):
    """The last lines of the receiver's own transcript, newest first; empty when unknown."""
    try:
        path = json.loads(receiver_file(addr).read_text(encoding="utf-8"))["transcript"]
        with open(path, "rb") as handle:
            handle.seek(max(0, handle.seek(0, 2) - size))
            return handle.read().decode("utf-8", "ignore").split("\n")[::-1]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def turn_ended(lines):
    """True when a Claude Code transcript, newest line first, says its last turn is over. Subagents do not count."""
    for line in lines:
        try:
            entry = json.loads(line)
            kind = None if entry.get("isSidechain") else entry.get("type")
        except (ValueError, AttributeError):
            continue
        if kind == "system" and entry.get("subtype") == "turn_duration":
            return True
        if kind in ("user", "assistant"):
            return False
    return False


def agent_status(agent, addr):
    """Herdr's status, corrected for one case: while a background task runs, Claude Code's title keeps spinning
    after its turn has ended, and Herdr reads that as working. The transcript says when a turn ended."""
    status = agent.get("agent_status")
    if status == "working" and addr.startswith("cc:") and turn_ended(transcript_tail(addr, 256 << 10)):
        return "idle"
    return status


def receiver_load(addr):
    """{tokens, last_call, ttl} from the end of the receiver's own transcript, or None when unknown.
    Only the numbers are used. ttl is None unless the harness records it."""
    load = None
    for line in transcript_tail(addr):
        if "_tokens" not in line:
            continue
        try:
            entry = json.loads(line)
            found = None if entry.get("isSidechain") else usage_of(entry)
            if not found or not found[0]:
                continue
            if load is None:
                stamp = datetime.fromisoformat((entry.get("timestamp") or entry["created_at"]).replace("Z", "+00:00"))
                load = {"tokens": found[0], "last_call": stamp.timestamp(), "ttl": None}
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
        if found[1]:
            load["ttl"] = found[1]
        if load["ttl"] or entry.get("type") != "assistant":
            break
    return load


def small_context():
    """Contexts under this size are cheap enough to wake quickly. A setting of the receiver, not a fact:
    0 never hurries; a very large value suits a provider that hardly charges for cached input."""
    try:
        return max(0, int(os.environ.get("CROSSMAIL_SMALL_CONTEXT") or SMALL_CONTEXT))
    except ValueError:
        return SMALL_CONTEXT


def wake_policy(data, me, original=None, since_last_wake=None, cache_ttl=CACHE_TTL, load=None, at=None):
    """Receiver-side policy, shared by every transport: (class, seconds after ts until the envelope
    may wake an IDLE receiver, None = never). Everything still rides along at the next hook boundary.
    original: the envelope data replies to, from replied_to(data, me): the receiver's own sent copy.
    since_last_wake: seconds since this sender last woke this receiver, None if never.
    FYI stays silent unless it answers the receiver's own open, non-FYI message; then it is held as next-turn.
    now is granted only when the receiver is waiting on it (a reply to its own open dispatch or
    question) or for a correction, at most once per sender per NOW_GAP; otherwise it degrades to next-turn.
    The next-turn hold is capped so the wake lands while the receiver's prompt cache is probably warm.
    load: receiver_load(me). With it, a next-turn message weighs what the wake costs: a small warm context wakes after
    HOLD_MIN, a large one waits the usual hold but not past its cache, and a cold one is left for its next
    turn unless somebody is waiting (a question, a dispatch, or the reply the receiver itself is due)."""
    level = urgency(data)
    receipt = (original.get("ack") or {}) if isinstance(original, dict) else {}
    # who may answer: the session it was sent to, or whoever took it when it was sent to a lane
    party = isinstance(original, dict) and data.get("from") in (
        original.get("to"),
        receipt.get("by") if str(original.get("to")).startswith("lane:") else None,
    )
    linked = party and original.get("id") == data.get("in_reply_to") and original.get("from") == me
    answers = linked and receipt.get("state") not in {"completed", "rejected"}
    # the result of a task or question of ours is awaited even if its author closed it before we read it
    awaited = linked and original.get("kind") in {"dispatch", "question"}
    # a reply to the receiver's own open message is never silent: it may be idle waiting on it.
    # Not when that message was itself an FYI: two FYI replies must not wake each other forever.
    expected = answers and urgency(original) != "fyi"
    if data.get("kind") == "ack" or (level == "fyi" and not expected):
        return "fyi", None
    if level == "now" and (since_last_wake is None or since_last_wake >= NOW_GAP):
        waited = answers and original.get("kind") in {"dispatch", "question"}
        if waited or data.get("kind") == "correction":
            return "now", 0
    hold = (data.get("meta") or {}).get("hold_seconds") if isinstance(data.get("meta"), dict) else None
    quick = talks.quick_wake(data, me, at)
    if quick is not None:
        return "next-turn", quick  # both sides agreed to talk now, within a budget
    chosen = not isinstance(hold, bool) and isinstance(hold, int) and HOLD_MIN <= hold <= HOLD_MAX
    hold = hold if chosen else HOLD_DEFAULT
    if load:
        if not os.environ.get("CROSSMAIL_CACHE_TTL"):
            cache_ttl = load["ttl"] or cache_ttl
        if (time.time() if at is None else at) - load["last_call"] >= cache_ttl:
            return "next-turn", hold if expected or awaited or data.get("kind") in {"dispatch", "question"} else None
        if not chosen and load["tokens"] < small_context():
            hold = HOLD_MIN
        try:
            warm = load["last_call"] + cache_ttl - min(CACHE_MARGIN, cache_ttl // 4)
            hold = min(hold, int(warm - datetime.fromisoformat(data["ts"]).timestamp()))
        except (KeyError, TypeError, ValueError):
            pass
        return "next-turn", max(HOLD_MIN, hold)
    return "next-turn", max(HOLD_MIN, min(hold, cache_ttl - CACHE_MARGIN))


def channel_coverage(addr):
    """Senders a live channel actually covers: lease held, window open, its allowlist. Else empty."""
    path = store.root() / (".channel-" + hashlib.sha256(addr.encode()).hexdigest() + ".lock")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return frozenset()
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return frozenset()  # nobody holds the lease
        except BlockingIOError:
            pass
        try:
            lease = json.loads(os.pread(fd, 4096, 0) or b"{}")
            if float(lease.get("until", 0)) <= time.time():
                return frozenset()
            return frozenset(s for s in lease.get("allow_from") or [] if isinstance(s, str))
        except (ValueError, AttributeError, TypeError):
            return frozenset()
    finally:
        os.close(fd)


def waker_status(addr):
    """Kernel observation of this receiver's idle-wake lease: held, free, or unknown.
    F_GETLK never takes the lock. macOS reports flock holders there; other platforms do not."""
    if sys.platform != "darwin":
        return None
    path = store.root() / (".wake-" + hashlib.sha256(addr.encode()).hexdigest() + ".lock")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    try:  # struct flock on Darwin: off_t l_start, off_t l_len, pid_t l_pid, short l_type, short l_whence
        probe = fcntl.fcntl(fd, fcntl.F_GETLK, struct.pack("qqihh", 0, 0, 0, fcntl.F_WRLCK, 0))
        return struct.unpack("qqihh", probe)[3] != fcntl.F_UNLCK
    except OSError:
        return None
    finally:
        os.close(fd)


def waker_alive(addr):
    return waker_status(addr) is True
