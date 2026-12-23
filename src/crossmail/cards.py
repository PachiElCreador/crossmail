"""How a message looks: cards for people, fenced blocks for models. Sender text is data and cannot close its fence."""

import re
import shlex
import unicodedata

from . import lanes, store, talks


def safe(value, limit=1200):
    """Untrusted text cannot emit ANSI, OSC, bidi controls or extra UI rows."""
    if not isinstance(value, str):
        return ""
    value = value[:limit]
    result = []
    for char in value:
        if char.isspace():
            result.append(" ")
        elif unicodedata.category(char).startswith("C") and char not in JOINERS:
            result.append(f"[U+{ord(char):04X}]")
        else:
            result.append(char)
    return " ".join("".join(result).split())


JOINERS = "\u200c\u200d\u200e\u200f"  # Persian spelling, joined emoji and direction marks; not hidden text


def printable(value):
    """Untrusted text for a terminal: keeps its lines and tabs, drops every other control character."""
    return "".join(c if c in "\n\t" + JOINERS or not unicodedata.category(c).startswith("C") else " " for c in value)


def cells(char):
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1


def clip(text, width):
    if sum(map(cells, text)) <= width:
        return text
    result, size = [], 0
    for char in text:
        if size + cells(char) > width - 1:
            break
        result.append(char)
        size += cells(char)
    return "".join(result).rstrip() + "…"


def preview(text, width, count=3):
    clean = safe(text)
    truncated = isinstance(text, str) and len(text) > 1200
    rows, row, size = [], "", 0
    for word in clean.split():
        word_size = sum(map(cells, word))
        if row and size + 1 + word_size > width:
            rows.append(row)
            row, size = "", 0
        if row:
            row += " "
            size += 1
        for char in word:
            if size + cells(char) > width:
                rows.append(row)
                row, size = "", 0
            row += char
            size += cells(char)
    if row:
        rows.append(row.rstrip())
    if len(rows) > count or truncated:
        rows = rows[:count]
        if rows:
            rows[-1] = clip(rows[-1] + " …", width)
    return rows or ["No preview."]


def card(data, role=None):
    meta = data.get("meta")
    display = meta.get("display") if isinstance(meta, dict) else None
    display = display if isinstance(display, dict) else {}
    subject = safe(data.get("subject"), 300)
    tagged = re.match(r"^\[([a-z][a-z0-9_-]*):([a-z][a-z0-9_-]*)\]\s*", subject)
    harness = data["from"].split(":", 1)[0]
    if tagged and store.ALIASES.get(tagged[1], tagged[1]) == harness:
        role = role or tagged[2]
        subject = subject[tagged.end() :]
    attempts = data.get("nudge_attempts")
    last_attempt = attempts[-1] if isinstance(attempts, list) and attempts else {}
    last_attempt = last_attempt if isinstance(last_attempt, dict) else {}
    return {
        "schema_version": "1.0",
        "id": data["id"],
        "from": data["from"],
        "to": data["to"],
        "harness": harness,
        "role": safe(role or display.get("role") or "peer", 48),
        "sender_name": safe(display.get("sender_name"), 120),
        "lane": safe(display.get("lane"), 120),
        "thread": safe(data.get("thread"), 120),
        "kind": safe(data.get("kind", "message"), 24),
        "state": store.state(data),
        "requires_ack": bool(data.get("requires_ack")),
        "subject": subject,
        "timestamp": safe(data.get("ts"), 48),
        "preview": safe(data.get("body")),
        "preview_truncated": len(data.get("body", "")) > 1200,
        "identity_basis": "local envelope; display metadata is sender-declared",
        "transport": safe(last_attempt.get("outcome", "not_attempted"), 48),
    }


STATES = {
    "pending": "not received yet",
    "received": "received",
    "accepted": "accepted",
    "completed": "completed",
    "rejected": "rejected",
}


def render(data, width=76, color=False, details=False, role=None):
    width = max(32, min(width, 120))
    item = card(data, role)

    def styled(text, code):
        return f"\x1b[{code}m{text}\x1b[0m" if color else text

    header = f"{item['harness']} · {item['role']}"
    if item["sender_name"]:
        header += f" · {item['sender_name']}"
    rows = [
        styled(clip(header, width), "1;36"),
        styled(
            clip(
                f"{item['kind']} · {STATES[item['state']]}" + (" · receipt requested" if item["requires_ack"] else ""),
                width,
            ),
            "33",
        ),
    ]
    context = " · ".join(filter(None, (item["thread"], item["lane"])))
    if context:
        rows.append(styled(clip(context, width), "2"))
    rows.append(styled(clip(item["subject"], width), "1"))
    rows.extend(styled("│ " + row, "2") for row in preview(data.get("body"), width - 2))
    rows.append(styled(clip("Agent message · preview; open the full envelope", width), "2"))
    if details:
        rows.extend(
            [
                "ID: " + item["id"],
                "From: " + item["from"],
                "To: " + item["to"],
                "Created: " + item["timestamp"],
                "Transport: " + item["transport"],
                "Name and lane are declared by the sender; they do not prove identity.",
            ]
        )
    return "\n".join(rows)


def mail_command(*args):
    # Text a model may run: the installed console script, never a path into the package.
    return shlex.join(["crossmail", *args])


def pending(items):
    return sorted(
        (d for d in items if store.needs_attention(d)), key=lambda d: (safe(d.get("ts")), d["id"]), reverse=True
    )


INLINE_LIMIT = 800  # channel events and the fallback below
# Over ~10,000 the harness replaces or cuts hook context, and a cut one never proves receipt, so it would be
# offered forever. Codex counts bytes and Claude Code characters: bytes bound both.
HOOK_BODY, HOOK_CONTEXT = 4000, 9500
KINDS = {"dispatch", "report", "question", "correction", "ack", "message"}


def kind_of(data):
    """A damaged kind costs its label, not the message."""
    kind = data.get("kind")
    return kind if isinstance(kind, str) and kind in KINDS else "message"


# Characters that draw nothing yet are not control characters, so they reach a model inside a word.
UNSEEN = JOINERS + "\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef"


def _spelled(word):
    """The word even with unseen characters between its letters."""
    return f"[{UNSEEN}]*".join(word)


FENCES = "|".join(
    map(_spelled, ("crossmail", "channel", *(f"system{a}{b}" for a in "-_" for b in ("message", "reminder"))))
)
FENCE = re.compile(rf"<(?=[\s/{UNSEEN}]*(?:{FENCES}))", re.I)


def unfence(value):
    """No sender text may open or close a delivery wrapper: ours (<crossmail>) or a harness's
    (Claude's <channel> and <system-reminder>, Antigravity's <SYSTEM_MESSAGE>)."""
    return FENCE.sub("‹", value)


def body_text(value, nonce, limit=INLINE_LIMIT):
    """Untrusted body: keeps line breaks, drops control chars, cannot close its own fence."""
    if not isinstance(value, str):
        return "", False
    clipped = len(value) > limit
    value = unfence(printable(value[:limit]).replace("\t", " ")).replace(nonce, "·")
    value = value.strip() + (" …" if clipped else "")
    # Like Claude Code's native subagent hand-back: every body line is indented, so a
    # frame-like line at column zero inside the body would be visibly forged.
    return "\n".join("  " + line for line in value.splitlines()), clipped


def passive_blocks(items, addr, nonce, room):
    """Whole bodies when they fit in room bytes: reading the rest of a cut message costs another call."""
    for limit in (HOOK_BODY, HOOK_BODY // 2, INLINE_LIMIT, 400, 150):
        text = "\n\n".join(passive_block(d, addr, nonce, limit) for d in items)
        if len(text.encode()) <= room:
            return text
    raise ValueError("Agent mail headers exceed the hook context budget. Inspect receive().")


def passive_block(data, addr, nonce, limit=INLINE_LIMIT):
    body, clipped = body_text(data.get("body"), nonce, limit)
    subject = unfence(safe(data.get("subject"), 200)).replace(nonce, "·")
    # safe() may expand a single code point to ten ASCII characters. Keep
    # the rendered subject within the UTF-8 budget of 200 normal characters.
    if len(subject.encode()) > 800:
        subject = subject.encode()[:797].decode("utf-8", "ignore") + "…"
    kind = kind_of(data)
    to_addr = data.get("to") or ""
    lane_slug = lanes.lane_slug(to_addr) if lanes.is_lane(to_addr) else None
    lane_attr = f' lane="{lane_slug}"' if lane_slug else ""
    talk = (data.get("meta") or {}).get("talk") if isinstance(data.get("meta"), dict) else None
    lane_attr += f' talk="{talk}"' if isinstance(talk, str) and talks.ID.fullmatch(talk) else ""
    lines = [
        f'<crossmail nonce="{nonce}" id="{data["id"]}" from="{data["from"]}" '
        f'kind="{kind}" requires_ack="{str(bool(data.get("requires_ack"))).lower()}"{lane_attr}>',
        f"Subject: {subject}",
        body or "(empty body)",
    ]
    if clipped:
        full_cmd = (
            mail_command("lane", "show", lane_slug, "--message-id", data["id"])
            if lane_slug
            else mail_command("read", data["id"], "--me", addr)
        )
        lines.append(f"[truncated at {limit} chars; full text: {full_cmd}]")
    lines.append(f'</crossmail nonce="{nonce}">')
    return "\n".join(lines)


def short_subject(data, width=60):
    """The subject as every surface shows it: sender's [harness:role] tag dropped, one line, clipped."""
    return clip(re.sub(r"^\[[^\]]+\]\s*", "", safe(data.get("subject"), 200)), width)
