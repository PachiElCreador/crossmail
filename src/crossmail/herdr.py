"""Talk to Herdr, and tell from a terminal screen whether an agent's prompt is empty.

Anything the reader does not recognize is "unknown", and nothing is typed into an unknown prompt.
"""

import json
import re
import subprocess
import time


# Captured from AGY 1.6.1 in Herdr 0.9.5: empty idle prompts show one of these three mode
# placeholders in muted slate alongside "? for shortcuts". Typed input uses the default
# foreground and clears that hint.
AGY_161_PLACEHOLDERS = (
    "Auto mode: edits & safe commands auto-approved (shift+tab to cycle)",
    "Accept-edits mode: file edits auto-approved (shift+tab to cycle)",
    "Plan mode: research & plan only (shift+tab to cycle)",
)
AGY_161_MUTED_FG = (126, 134, 173)
AGY_161_FOOTER = re.compile(
    r"^(?!esc to cancel.*task\(s\))(?:(?:\? for shortcuts|esc to cancel)\s+)?"
    r"(?:auto|accept-edits|plan)\s*·\s*"
    r"(?:Gemini|Claude|Orchestrator)[^·\n]+?"
    r"(?:\s*·\s*(?:none|low|medium|high|xhigh|max))?"
    r"(?:\s*·\s*\d+ task\(s\) · /tasks)?$"  # background tasks, captured 2026-12-22
)


def herdr_command(session=None):
    return ["herdr", "--session", session] if session else ["herdr"]


def herdr_call(*args, session=None):
    result = subprocess.run([*herdr_command(session), "agent", *args], capture_output=True, text=True, timeout=10)
    if result.returncode:
        raise ValueError(f"Herdr {args[0]} failed: {result.stderr.strip() or result.stdout.strip()}")
    data = json.loads(result.stdout)
    if "error" in data or not isinstance(data.get("result"), dict):
        raise ValueError(f"invalid Herdr {args[0]} response")
    return data["result"]


def styled_lines(screen):
    """Decode Herdr's rendered SGR, retaining dim/background/bold evidence.

    This is not a terminal emulator. Unknown controls fail closed; RGB/indexed
    color components must never be mistaken for SGR 2 (dim) or 0 (reset).
    Nothing from the composer is logged or persisted.
    """
    lines, chars, dim, background, bold, fg = [], [], False, False, False, None
    pos = 0
    while pos < len(screen):
        char = screen[pos]
        if char == "\x1b":
            match = re.match(r"\x1b\[([0-9;]*)m", screen[pos:])
            if not match:
                return None
            codes = [int(c or 0) for c in match[1].split(";")]
            i = 0
            while i < len(codes):
                code = codes[i]
                if code in {38, 48, 58}:
                    count = {2: 3, 5: 1}.get(codes[i + 1] if i + 1 < len(codes) else None)
                    if count is None or i + 2 + count > len(codes):
                        return None
                    if code == 48:
                        background = True
                    elif code == 38:
                        fg = tuple(codes[i + 2 : i + 2 + count]) if count == 3 else codes[i + 2]
                    i += 2 + count
                    continue
                if code == 0:
                    dim, background, bold, fg = False, False, False, None
                elif code == 1:
                    bold = True
                elif code == 2:
                    dim = True
                elif code == 22:
                    dim, bold = False, False
                elif code == 39:
                    fg = None
                elif 30 <= code <= 37 or 90 <= code <= 97:
                    fg = code
                elif code == 49:
                    background = False
                elif 40 <= code <= 47 or 100 <= code <= 107:
                    background = True
                i += 1
            pos += match.end()
            continue
        if char == "\n":
            lines.append(chars)
            chars = []
        elif char == "\r" and screen[pos : pos + 2] == "\r\n":
            pass
        elif ord(char) < 32 or ord(char) == 127:
            return None
        else:
            chars.append((char, dim, background, bold, fg))
        pos += 1
    lines.append(chars)
    while lines and not any(c[0].strip() for c in lines[-1]):
        lines.pop()
    return lines


# Every mode as Claude Code 2.1.357 shows it, captured with no settings of its own.
CLAUDE_MODE = re.compile(
    r"(?:⏵⏵|⏸) (?:auto mode|accept edits|bypass permissions|manual mode|plan mode) on"
    r"(?: \(shift\+tab to cycle\))?(?:\s*·[^\n]*)?"
)
PLAIN_BORDER = r"\s*─{12,}\s*"
# Claude puts the session name in the TOP border, with one trailing rule glyph. composer_state includes
# these in the earlier-region scan too: pasted titled borders must not conceal the start of a draft.
TITLED_BORDER = r"\s*─{12,} [^\s─❯>](?:[^─❯>]*[^\s─❯>])? ─\s*"
SUBAGENT_TIME = re.compile(
    r"(?<!\S)\d+[smh](?: \d+[ms]){0,2}(?: · ↓ \d+(?:\.\d+)?[kM]? tokens)?"
    r"(?: · \d+ queued)?$"
)


def agy_placeholder_text(content):
    """Exact AGY 1.6.1 placeholder or its Bubbletea ellipsis-truncated prefix (>=16 chars)."""
    for full in AGY_161_PLACEHOLDERS:
        if content == full:
            return True
        if content.endswith("...") and len(content) >= 16 and full.startswith(content[:-3]):
            return True
    return False


def subagent_row(row):
    """One row of Claude's subagent panel: ◯ <agent>  <free text>  <time>[ · ↓ N tokens][ · N queued].
    Parsed in steps, each linear in the row, because the guard reads every frame: one regex with a
    free-text column between whitespace runs backtracks polynomially on a malformed row."""
    if len(row) > 400 or any(glyph in row[1:] for glyph in "❯>─⏺◯"):
        return False
    head = re.match(r"◯ [A-Za-z0-9][A-Za-z0-9_.:-]* ", row)
    if not head:
        return False
    rest = " ".join(row[head.end() :].split())  # Claude pads columns with runs of spaces
    time_column = SUBAGENT_TIME.search(rest)
    return bool(time_column and rest[: time_column.start()].strip())


def claude_footer(footer):
    """Whether these rows belong under a Claude Code prompt: a person's own status line, if any, then the
    permission mode, then the remote-control mark or the subagent panel. The status line can say anything,
    so the mode row identifies the layout. Anything after it that is not known (a question, a menu) does not pass."""
    at = next((i for i, row in enumerate(footer) if CLAUDE_MODE.fullmatch(row)), None)
    if at is None:  # older versions hide the mode row when there is a status line
        return len(footer) == 1 and bool(re.search(r"\b(?:Fable|Opus|Sonnet|Haiku|Claude)\b", footer[0]))
    status, trailing = footer[:at], footer[at + 1 :]
    if len(status) > 5 or any("❯" in row for row in status):
        return False
    if not trailing:
        return True
    if trailing == ["/rc"]:  # shown inline or on its own row, never both
        return not any(row.endswith("/rc") for row in status)
    # Main must be the selected row: with a subagent selected (◯ main, ⏺ agent) typed input goes to it.
    # Up to four subagents seen; allow eight.
    return 2 <= len(trailing) <= 9 and trailing[0] == "⏺ main" and all(subagent_row(row) for row in trailing[1:])


def composer_state(screen, harness):
    """Known CLI layouts only: empty, busy, or unknown. This is a heuristic,
    not an authenticated input-buffer query. A changed TUI disables nudging.
    """
    rows = styled_lines(screen)
    if not rows:
        return "unknown"
    texts = ["".join(c[0] for c in row) for row in rows]
    if harness == "codex":
        return codex_composer(rows, texts)
    return bordered_composer(rows, texts, harness) if harness in {"cc", "agy"} else "unknown"


def bordered_composer(rows, texts, harness):
    """Claude Code and Antigravity: the prompt sits between two horizontal rules."""
    plain_border, titled_border = PLAIN_BORDER, TITLED_BORDER
    borders = [
        i
        for i, text in enumerate(texts)
        if re.fullmatch(plain_border, text) or (harness == "cc" and re.fullmatch(titled_border, text))
    ]
    if len(borders) < 2:
        return "unknown"
    top, bottom = borders[-2:]
    if not re.fullmatch(plain_border, texts[bottom]):
        return "unknown"
    footer = [t.strip() for t in texts[bottom + 1 :] if t.strip()]
    # Claude's exact transcript-write warning is outside the composer.
    # Ignore only its own first footer row; all remaining footer checks
    # and composer-body checks stay unchanged.
    if (
        harness == "cc"
        and bottom + 1 < len(texts)
        and texts[bottom + 1].strip()
        == "⚠ Transcript writes are failing (disk full — ENOSPC) · recent messages may not be saved for resume"
    ):
        footer = footer[1:]
    if harness == "cc":
        known = claude_footer(footer)
    elif not 1 <= len(footer) <= 3:
        return "unknown"
    else:
        agy_legacy = bool(re.search(r"🆔\s*[a-fA-F0-9]{8}\b", footer[0]))
        agy_161_full = bool(AGY_161_FOOTER.fullmatch(footer[0]))
        agy_161_narrow = footer[0] == "? for shortcuts"
        known = (agy_legacy or agy_161_full or agy_161_narrow) and all(
            re.fullmatch(r"↳ \d+ background tasks?", t) for t in footer[1:]
        )
    if not known or bottom <= top + 1:
        return "unknown"
    if harness == "agy" and len(borders) >= 3:
        # AGY 1.1.27 can place one running-task row BELOW the composer,
        # followed by a third border. Only this observed shape qualifies;
        # wrapped rows, other task states and arbitrary panels stay unknown.
        panel = texts[top + 1 : bottom]
        if len(panel) == 1 and re.fullmatch(r"  ● \[(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d\] \S.* running\s*", panel[0]):
            if len({len(texts[i].strip()) for i in borders[-3:]}) != 1:
                return "unknown"
            top, bottom = borders[-3:-1]
    body = texts[top + 1 : bottom]
    if not body:
        return "unknown"
    marker = "❯" if harness == "cc" else ">"
    first = body[0].lstrip()
    if not first.startswith(marker):
        return "unknown"
    # A pasted separator can make the tail of a draft look like another
    # empty composer, with or without a taskbar. Inspect earlier regions.
    # Historical AGY prompts are bold in the captured layout; ambiguous
    # unbolded prompt-looking output conservatively disables nudging.
    # Claude has no evidenced bold-history exception: fail closed there.
    for i in borders:
        if i >= top:
            break
        glyphs = [c for c in rows[i + 1] if c[0].strip()]
        if glyphs and glyphs[0][0] == marker and (harness == "cc" or not glyphs[0][3]):
            return "unknown"
    if len(body) > 1:
        return "busy"
    content = first[1:].strip()
    if harness == "agy":
        if not content:
            # A narrow "? for shortcuts"-only footer without mode+model requires a styled
            # AGY placeholder to confirm this is an empty AGY composer; bare ">" fails closed.
            return "unknown" if agy_161_narrow else "empty"
        prompt_glyphs = [c for c in rows[top + 1] if c[0].strip()][1:]
        styled_placeholder = (
            (agy_161_full or agy_161_narrow)
            and footer[0].startswith("? for shortcuts")
            and agy_placeholder_text(content)
            and bool(prompt_glyphs)
            and all(c[1] or c[4] == AGY_161_MUTED_FG for c in prompt_glyphs)
        )
        return "empty" if styled_placeholder else "busy"
    # A new session suggests a first prompt. Someone may type the same words, but typed text is never dim.
    hint = [c for c in rows[top + 1] if c[0].strip()][1:]
    if re.fullmatch(r'Try ".+"', content) and all(c[1] for c in hint):
        return "empty"
    return "busy" if content else "empty"


def codex_composer(rows, texts):
    """Codex: the prompt is a shaded block above the status line."""
    # The shaded composer includes blank padding rows. Inspect the entire
    # block, not the last prompt-looking line (a multiline draft may mimic it).
    footer = len(rows) - 1
    agents_hint = False
    if re.fullmatch(r"\s*tab to queue message\s+\d+% context left\s*", texts[footer]):
        footer -= 1
    # Only the right-hand notes seen on an idle session; any other text there (a running goal) stays unknown.
    elif re.fullmatch(
        r"\s*(?:← for agents(?: · \? for shortcuts)?|\? for shortcuts)"
        r"(?:\s{2,}Goal achieved \([\w ]+\))?(?:(?:\s+| · )⚠ \d+ warnings? · f2 to view)?\s*",
        texts[footer],
    ) and not any(c[2] for c in rows[footer]):
        agents_hint = texts[footer].lstrip().startswith("←")
        footer -= 1
    if footer < 0:
        return "unknown"
    # Codex 0.179 can wrap a session name above the agents shortcut.
    # A selected child shares the pane. Only the observed main target
    # qualifies, never skip a generic continuation, prompt or menu row.
    status = texts[footer].strip()
    plain_model = re.fullmatch(r"(?:gpt-|codex-)[\w.-]+ [\w -]+ · [^·\[\]\n]+", status, re.I)  # no other target exists
    if (agents_hint and not plain_model) or re.search(r" · [^·]*\[[^]]+\]$", status):
        if not status.endswith(" · Main [default]"):
            return "unknown"
        if re.fullmatch(r"[\w.-]+ · Main \[default\]", status) and footer > 0:
            footer -= 1
        if not re.fullmatch(
            r"\s*(?:gpt-|codex-)[\w.-]+ [\w -]+ · [^·\n]+ ·"
            r"(?: [\w.-]+(?: · Main \[default\])?)?\s*",  # a wrap may leave the whole name on the next row
            texts[footer],
            re.I,
        ):
            return "unknown"
    if not re.search(r"\b(?:gpt-|codex-)[\w.-]+.*·", texts[footer], re.I):
        return "unknown"
    end = footer - 1
    while end >= 0 and not texts[end].strip() and not any(c[2] for c in rows[end]):
        end -= 1
    start = end
    while start >= 0 and any(c[2] for c in rows[start]):
        start -= 1
    start += 1
    if end - start < 2 or texts[start].strip() or texts[end].strip():
        return "unknown"
    body = rows[start + 1 : end]
    first = "".join(c[0] for c in body[0]).lstrip()
    if not first.startswith("›"):
        return "unknown"
    if len(body) > 1:
        return "busy"
    content = first[1:].strip()
    if not content:
        return "empty"
    # A user may literally type the placeholder. Only the known text AND
    # dim style together qualify; color alone provides no such distinction.
    glyphs = [c for c in body[0] if c[0].strip()][1:]
    if content == "Ask Codex to do anything" and all(c[1] for c in glyphs):
        return "empty"
    return "busy"


def read_composer(target, harness, timeout, session=None):
    # A scrolled 'visible' viewport can show an old empty prompt over a live
    # draft. Herdr's detection frame is anchored to the bottom, but is plain
    # text. Pair its full height with a passive ANSI read of those same rows.
    command = [*herdr_command(session), "agent", "read", target, "--source"]
    deadline = time.monotonic() + timeout
    try:
        bottom = subprocess.run([*command, "detection"], capture_output=True, text=True, timeout=timeout)
        if bottom.returncode or not bottom.stdout.strip():
            return "unknown"
        rows = bottom.stdout.removesuffix("\n").split("\n")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "unknown"
        result = subprocess.run(
            [*command, "recent", "--format", "ansi", "--lines", str(len(rows))],
            capture_output=True,
            text=True,
            timeout=remaining,
        )
        if result.returncode or time.monotonic() >= deadline:
            return "unknown"
        # Herdr trims right padding (including Claude's NBSP) in plain text.
        # Compare every row, then classify the original styles and margins.
        plain = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout).removesuffix("\n").split("\n")
        if [r.rstrip(" \u00a0") for r in plain] != [r.rstrip(" \u00a0") for r in rows]:
            return "unknown"
        return composer_state(result.stdout, harness)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        # Do not include a raw frame/error: it may contain a private draft.
        return "unknown"


def wait_for_empty(target, harness, wait_seconds, session=None):
    deadline, consecutive, last = time.monotonic() + wait_seconds, 0, "unknown"
    while time.monotonic() < deadline:
        last = read_composer(target, harness, max(0.001, deadline - time.monotonic()), session=session)
        consecutive = consecutive + 1 if last == "empty" else 0
        if consecutive >= 2:
            return "empty"
        time.sleep(min(0.15, max(0, deadline - time.monotonic())))
    # One empty frame at expiry does not establish a stable composer.
    return last if last != "empty" else "unknown"
