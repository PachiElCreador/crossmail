"""Live talks: a bounded exchange where the members who joined wake each other in seconds.

A talk is one small file beside the mailboxes. Every turn travels as ordinary mail, so nothing is lost if a
member is busy, cold or gone. The bounds (turns, minutes, one addressee per turn) are what keep it from
becoming noise; when they run out, mail between the members goes back to the usual policy.
"""

import hashlib
import json
import re
import time

from . import store

ID = re.compile(r"talk-[0-9a-f]{12}")
TURNS, MINUTES = 12, 30  # defaults; a member can open with other limits
WAKE_AFTER = 15  # seconds: groups a burst, still feels like an answer


def path_of(talk):
    if not isinstance(talk, str) or not ID.fullmatch(talk):
        raise ValueError("talk must be an id returned by talk(action='open')")
    return store.root() / ".talks" / f"{talk}.json"


def load(talk):
    try:
        data = json.loads(path_of(talk).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"no such talk: {talk}") from None
    if (
        not isinstance(data, dict)
        or data.get("id") != talk
        or not isinstance(data.get("members"), list)
        or not isinstance(data.get("turns"), list)
        or not isinstance(data.get("joined"), list)
    ):
        raise ValueError(f"damaged talk file: {talk}")
    return data


def status(data, at=None):
    if data.get("closed_by"):
        return "closed"
    if (time.time() if at is None else at) >= data["until"]:
        return "expired"
    return "spent" if len(data["turns"]) >= data["max_turns"] else "open"


def copy_key(op, member):
    return f"{op}-{hashlib.sha256(member.encode()).hexdigest()[:8]}"


def audience(data, op):
    """Who gets this turn: the members it had when it was taken. Newcomers are appended, so a count is enough;
    a retry after an invitation must not hand them what was said before."""
    turn = next((turn for turn in data["turns"] if turn["op"] == op), {})
    return data["members"][: turn.get("audience", len(data["members"]))]


def talk_of(envelope, me):
    """The talk this envelope is a recorded turn of, or None. Its metadata is the sender's word: it counts only
    when both are members, the talk lists that turn, and the id is the one delivery gives my copy."""
    meta, sender = envelope.get("meta"), envelope.get("from")
    if not isinstance(meta, dict) or not isinstance(meta.get("talk"), str):
        return None
    try:
        data, op = load(meta["talk"]), meta.get("talk_op")
        turn = next((t for t in data["turns"] if t["op"] == op and t["by"] == sender), None)
        mid = "mcp-" + hashlib.sha256(f"{sender}\0{copy_key(op, me)}".encode()).hexdigest()[:32]
        genuine = turn and turn["to"] == meta.get("talk_to") and envelope.get("id") == mid
        members = audience(data, op)
        return data if genuine and me in members and sender in members else None
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def quick_wake(envelope, me, at=None):
    """Seconds after which this turn may wake me, or None when the usual policy applies.
    Only for its addressee, and only once it has joined by speaking: nobody is pulled into a talk."""
    data = talk_of(envelope, me)
    if not data or envelope["meta"]["talk_to"] != me or me not in data["joined"]:
        return None
    # the last allowed turn still wakes its addressee, who may have to close
    return WAKE_AFTER if status(data, at) in ("open", "spent") else None


def summary(data, at=None):
    return {
        "talk": data["id"],
        "topic": data["topic"],
        "state": status(data, at),
        "members": data["members"],
        "joined": data["joined"],
        "turns_left": max(0, data["max_turns"] - len(data["turns"])),
        "minutes_left": max(0, int((data["until"] - (time.time() if at is None else at)) // 60)),
        "last_turn": data["turns"][-1] if data["turns"] else None,
        "outcome": data.get("outcome"),
    }


def operation(me, request_id):
    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
        raise ValueError("request_id must be a stable key of 1-128 characters; reuse on retry.")
    return hashlib.sha256((me + "\0" + request_id).encode()).hexdigest()[:24]


def deliver(box, data, op, to, subject, body, kind, reply_to=None):
    """One call, one copy per member. The addressee is asked; the rest get it to read, never to be woken."""
    for member in audience(data, op):
        if member == box.identity():
            continue
        asked = member == to
        box.send(
            member,
            subject[:240],
            body,
            copy_key(op, member),
            data["id"],
            kind if asked else "message",
            reply_to if asked else None,
            "next-turn" if asked else "fyi",
            extra_meta={"talk": data["id"], "talk_to": to, "talk_op": op},
        )


def check_body(body, missing):
    """Before the talk file changes: a turn that mail would refuse must not be recorded as said."""
    if not body:
        raise ValueError(missing)
    if len(body) > store.BODY_LIMIT:
        raise ValueError(f"a talk message holds {store.BODY_LIMIT} characters at most")


def check_member(member):
    if member.startswith("lane:") or store.uuid_prefix(member):
        raise ValueError("talk members are complete session addresses from contacts")


def refuse_second(members, own=None):
    """One live talk per group: a second one is how a budget would stop meaning anything. Call under store.locked()."""
    for path in (store.root() / ".talks").glob("talk-*.json"):
        try:
            other = load(path.stem)
            live = other["id"] != own and set(other["members"]) == set(members) and status(other) == "open"
        except (OSError, ValueError, KeyError, TypeError):
            continue  # one damaged file must not stop every other talk
        if live:
            raise ValueError(
                f"these members already have a live talk, {other['id']} "
                f"({other['topic']}): continue it or close it first"
            )


def open_talk(box, to, topic, body, request_id, max_turns=TURNS, minutes=MINUTES):
    me = box.identity()
    members = list(dict.fromkeys([me, *(to or [])]))
    if len(members) < 2 or len(members) > 6:
        raise ValueError("a talk needs one to five other members, by full session address")
    for member in members:
        check_member(member)
    if not topic or len(topic) > 160:
        raise ValueError("a talk needs a topic (1-160 characters)")
    check_body(body, "a talk needs an opening message")
    if not 2 <= max_turns <= 40 or not 5 <= minutes <= 120:
        raise ValueError("max_turns must be 2-40 and minutes 5-120")
    op = operation(me, request_id)
    talk = "talk-" + op[:12]
    with store.locked(timeout=5):
        if path_of(talk).exists():
            data = load(talk)
            if (data["topic"], audience(data, op)) != (topic, members):
                raise ValueError("request_id already used for a different talk")
        else:
            refuse_second(members)
            data = {
                "id": talk,
                "topic": topic,
                "members": members,
                "joined": [me],
                "opened_by": me,
                "until": time.time() + minutes * 60,
                "max_turns": max_turns,
                "outcome": None,
                "closed_by": None,
                "turns": [{"op": op, "by": me, "to": members[1], "at": store.now(), "audience": len(members)}],
            }
            store.atomic_json(path_of(talk), data)
    deliver(box, data, op, members[1], f"[talk] {topic}", body, "question")
    return summary(data)


def same_audience(data, expected):
    """A person who confirmed who would read this must not reach somebody who came in meanwhile."""
    if expected is not None and set(expected) != set(data["members"]):
        raise ValueError("the members of this talk changed; review who will read this and send it again")


def say(
    box,
    talk,
    body,
    request_id,
    to=None,
    reply_to=None,
    invite=False,
    expected_members=None,
    renew=False,
    *,
    expected_topic=None,
    direct_if_paused=False,
):
    """Take a turn. With invite, its addressee is somebody new, who has read nothing: the body is their context.
    expected_members includes the guest. expected_topic pins the name shown in an invitation,
    including when the caller is repairing a partial delivery.
    renew is for a person's turn, which starts the limits again: they bound agents, so no MCP tool offers it.
    For respond, return None if this reply belongs in direct mail, even on a retry after a human renewal."""
    me, op = box.identity(), operation(box.identity(), request_id)
    check_body(body, "say needs a message")
    with store.locked(timeout=5):
        data = load(talk)
        if me not in data["members"]:
            raise ValueError("only members speak in a talk")
        if expected_topic is not None and data["topic"] != expected_topic:
            raise ValueError("the topic of this talk changed; review the invitation again")
        if data["turns"][0]["op"] == op:
            raise ValueError("request_id already used to open this talk; use a new one for each turn")
        done = next((turn for turn in data["turns"] if turn["op"] == op), None)
        if done is None:
            # Choose the audience under the same lock as renew and the turn commit. A private reply
            # must stay private even if this process dies before the mail file is written.
            if op in data.get("direct_replies", []):
                if direct_if_paused:
                    return None
                raise ValueError("request_id already used for a direct reply")
            if direct_if_paused and status(data) != "open":
                if not data.get("closed_by"):  # a closed talk can never reopen
                    data.setdefault("direct_replies", []).append(op)
                    store.atomic_json(path_of(talk), data)
                return None
            if renew and not data.get("closed_by"):
                if status(data) != "open":
                    refuse_second(data["members"], own=talk)  # another may have opened since this one ran out
                data["until"] = max(data["until"], time.time() + MINUTES * 60)
                data["max_turns"] = max(data["max_turns"], len(data["turns"]) + TURNS)
            state = status(data)
            if state != "open":
                raise ValueError(f"this talk is {state}; close it with its outcome, or send ordinary mail")
            others = [turn["by"] for turn in reversed(data["turns"]) if turn["by"] != me]
            to = to or (others[0] if others else next(m for m in data["members"] if m != me))
            if invite and to not in data["members"]:
                check_member(to)
                if len(data["members"]) >= 6:
                    raise ValueError("a talk holds six members at most")
                refuse_second([*data["members"], to])
                for turn in data["turns"]:  # talks opened before turns recorded it
                    turn.setdefault("audience", len(data["members"]))
                data["members"].append(to)
            if to == me or to not in data["members"]:
                raise ValueError("address the turn to another member of the talk")
            same_audience(data, expected_members)
            joined = to in data["joined"]
            done = {"op": op, "by": me, "to": to, "at": store.now(), "joined": joined, "audience": len(data["members"])}
            data["turns"].append(done)
            if me not in data["joined"]:
                data["joined"].append(me)
            store.atomic_json(path_of(talk), data)
    # asking somebody in is a question; between members who joined, a turn is plain talk with nothing to close
    deliver(
        box,
        data,
        op,
        done["to"],
        f"[talk] {data['topic']}",
        body,
        "message" if done["joined"] else "question",
        reply_to,
    )
    return summary(data)


def close(box, talk, outcome, request_id, expected_members=None):
    me, op = box.identity(), operation(box.identity(), request_id)
    check_body(outcome, "close needs the outcome: what was agreed, what was not, and who does what")
    with store.locked(timeout=5):
        data = load(talk)
        if me not in data["members"]:
            raise ValueError("only members close a talk")
        if any(turn["op"] == op for turn in data["turns"]) or op in data.get("direct_replies", []):
            raise ValueError("request_id already used for another operation; use a new one to close")
        if data.get("closed_by") and data.get("closed_op") != op:
            raise ValueError(f"already closed by {data['closed_by']}: {data.get('outcome')}")
        if data.get("closed_by") and data.get("outcome") != outcome:
            raise ValueError("request_id already used with a different outcome")
        if not data.get("closed_by"):
            same_audience(data, expected_members)
            data.update(closed_by=me, closed_op=op, closed_at=store.now(), outcome=outcome)
            store.atomic_json(path_of(talk), data)
    deliver(box, data, op, None, f"[talk closed] {data['topic']}", outcome, "message")
    return summary(data)


def show(box, talk=None):
    me = box.identity()
    if talk:
        data = load(talk)
        if me not in data["members"]:
            raise ValueError("only members can read a talk")
        return summary(data)
    found = []
    for path in sorted((store.root() / ".talks").glob("talk-*.json")):
        try:
            data = load(path.stem)
            if me in data["members"] and status(data) in ("open", "spent"):
                found.append(summary(data))
        except (OSError, ValueError, KeyError, TypeError):
            continue  # one damaged file must not hide every other talk
    return {"talks": found}
