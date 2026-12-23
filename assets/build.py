#!/usr/bin/env python3
"""Generate the README artwork. Usage: uv run --no-project --with fonttools python assets/build.py [NAME] --font MartianMono.ttf

Everything visible is drawn here, so a new product name is one argument away.
The font (Martian Mono, OFL) is only read to outline the wordmark; it is not shipped.
"""

import argparse
from html import escape
from pathlib import Path

OUT = Path(__file__).parent
THEMES = {
    "dark": dict(
        frame="#11151C",
        bar="#1A2029",
        pane="#171C25",
        line="#2C3542",
        ink="#E8EDF5",
        dim="#8E9BAE",
        hit="#212A38",
        ok="#5BD19A",
        idle="#E9B44C",
        claude="#FF9A73",
        codex="#7FB4FF",
        agy="#60D5B6",
    ),
    "light": dict(
        frame="#F6F8FA",
        bar="#EAEEF2",
        pane="#FFFFFF",
        line="#D0D7DE",
        ink="#1B2230",
        dim="#5B6675",
        hit="#EEF3F9",
        ok="#16794F",
        idle="#8F5B00",
        claude="#B8471B",
        codex="#1F62C9",
        agy="#0B7A62",
    ),
}
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace"
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
LOOP = 15.0
WORDS = {
    "en": dict(
        label="Antigravity sends Claude Code a finding. Claude is busy, so it arrives with its next tool call. "
        "Claude then asks Codex for a review. Codex is idle, so it is woken once.",
        box="Shared mailbox",
        working="working",
        idle="idle",
        pending="waiting",
        received="received",
        s0=("They write to each other.", "You stop copying and pasting."),
        s1=("Claude is busy. The note waits", "for its next tool call."),
        s2=("Codex is idle. It is woken once,", "for everything waiting."),
    ),
    "es": dict(
        label="Antigravity le manda un hallazgo a Claude Code. Claude está ocupado, así que llega con su siguiente "
        "herramienta. Después Claude le pide una revisión a Codex, que está en reposo y despierta una sola vez.",
        box="Buzón compartido",
        working="trabajando",
        idle="en reposo",
        pending="en espera",
        received="recibido",
        s0=("Se escriben entre ellos.", "Tú dejas de copiar y pegar."),
        s1=("Claude está ocupado. La nota", "espera su siguiente herramienta."),
        s2=("Codex está en reposo. Despierta", "una vez, para todo lo pendiente."),
    ),
}


def wordmark(name, font, size):
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.ttLib import TTFont

    ttf = TTFont(font)
    glyphs, cmap, scale, x, parts = ttf.getGlyphSet(), ttf.getBestCmap(), size / ttf["head"].unitsPerEm, 0, []
    for char in name:
        glyph = glyphs[cmap[ord(char)]]
        pen = SVGPathPen(glyphs, ntos=lambda v: f"{v:.0f}")
        glyph.draw(pen)
        parts.append(
            f'<path transform="translate({x:.1f} 0) scale({scale:.5f} {-scale:.5f})" d="{pen.getCommands()}"/>'
        )
        x += glyph.width * scale - size * 0.035
    return "".join(parts), x


def svg(w, h, label, body, style=""):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h:.0f}" width="{w:.0f}" height="{h:.0f}" role="img" '
        f'aria-label="{escape(label)}"><title>{escape(label)}</title>'
        + (f"<style>{style}</style>" if style else "")
        + body
        + "</svg>\n"
    )


class Scene:
    """Collects timed elements that share one loop. still=False hides an element when motion is reduced."""

    def __init__(self):
        self.css, self.n = [], 0

    def _wrap(self, body, frames, still, extra=""):
        self.n += 1
        self.css.append(f"@keyframes k{self.n}{{{frames}}}.k{self.n}{{animation:k{self.n} {LOOP}s infinite;{extra}}}")
        return f'<g class="k{self.n}{"" if still else " m"}">{body}</g>'

    def show(self, body, t0, t1=LOOP - 0.4, still=True):
        a, b, f = t0 / LOOP * 100, t1 / LOOP * 100, 0.25 / LOOP * 100
        start = "0%" if t0 == 0 else f"0%,{a:.2f}%{{opacity:0}}{a + f:.2f}%"
        return self._wrap(body, f"{start},{b:.2f}%{{opacity:1}}{min(b + f, 100):.2f}%,100%{{opacity:0}}", still)

    def fly(self, body, stops):
        """stops: (time, x, y). Moves with easing, holds between equal stops."""
        at = lambda t: f"{t / LOOP * 100:.2f}%"
        pos = lambda s, o: f"{{opacity:{o};transform:translate({s[1]:.0f}px,{s[2]:.0f}px)}}"
        frames = (
            f"0%,{at(stops[0][0] - 0.2)}{pos(stops[0], 0)}"
            + "".join(at(s[0]) + pos(s, 1) for s in stops)
            + f"{at(stops[-1][0] + 0.2)},100%{pos(stops[-1], 0)}"
        )
        return self._wrap(body, frames, False, "animation-timing-function:cubic-bezier(.5,0,.2,1)")


def painter(c):
    def text(x, y, value, fill="ink", size=20, family=MONO, weight=400, anchor="start"):
        return (
            f'<text x="{x}" y="{y}" fill="{c.get(fill, fill)}" font-size="{size}" font-family="{family}" '
            f'font-weight="{weight}" text-anchor="{anchor}">{escape(value)}</text>'
        )

    def rect(x, y, w, h, fill, r=12, stroke=None):
        edge = f' stroke="{c[stroke]}" stroke-width="1.5"' if stroke else ""
        return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{c.get(fill, fill)}"{edge}/>'

    def window(w, h, title):
        """A terminal window: the place where all of this happens."""
        lights = "".join(
            f'<circle cx="{28 + i * 24}" cy="25" r="7.5" fill="{k}"/>'
            for i, k in enumerate(("#FF5F57", "#FEBC2E", "#28C840"))
        )
        return (
            rect(1, 1, w - 2, h - 2, "frame", 16, "line")
            + f'<path d="M2 50V17A15 15 0 0 1 17 2H{w - 17}A15 15 0 0 1 {w - 2} 17V50z" fill="{c["bar"]}"/>'
            + lights
            + text(w / 2, 32, title, "dim", 18, anchor="middle")
        )

    return text, rect, window


def hero(c, words, small=False):
    s, (text, rect, window) = Scene(), painter(c)
    if small:
        W, H, panes, box = 640, 1000, [(24, 74 + i * 234, 592, 218) for i in range(3)], (24, 778, 592, 198)
    else:
        W, H, panes, box = 1280, 560, [(24 + i * 416, 74, 400, 264) for i in range(3)], (24, 356, 1232, 180)
    claude, codex, agy = panes
    b = window(W, H, "~/your-project")
    for (x, y, w, h), name, key in zip(panes, ("Claude Code", "Codex", "Antigravity"), ("claude", "codex", "agy")):
        b += rect(x, y, w, h, "pane", 12, "line") + f'<circle cx="{x + 24}" cy="{y + 27}" r="6" fill="{c[key]}"/>'
        b += text(x + 40, y + 34, name, size=21, family=SANS, weight=600)
    chip = lambda p, word, tone: text(p[0] + p[2] - 18, p[1] + 33, words[word], tone, 17, SANS, 500, "end")
    line = lambda p, n, value, tone="ink": text(p[0] + 18, p[1] + 74 + n * 33, value, tone)

    def arrived(p, n, who, key, kind, what):
        x, y = p[0] + 10, p[1] + 50 + n * 33
        return (
            rect(x, y, p[2] - 20, 68, "hit", 8)
            + rect(x, y, 4, 68, key, 2)
            + text(x + 16, y + 28, f"← {who} · {kind}", key, 19, weight=600)
            + text(x + 16, y + 55, what, size=19)
        )

    # Antigravity finds something and sends it
    b += chip(agy, "working", "ok") + line(agy, 0, "● Open /login at 320 px", "dim")
    b += s.show(line(agy, 1, "● Button is cut off"), 0.8) + s.show(line(agy, 2, "● send → claude"), 1.8)
    # Claude keeps working, and the note rides along with its next tool call
    b += chip(claude, "working", "ok") + line(claude, 0, "● Run tests", "dim")
    b += s.show(line(claude, 1, "✓ 48 passed", "ok"), 4.4)
    b += s.show(arrived(claude, 2, "antigravity", "agy", "report", "Button is cut off"), 5.0)
    b += s.show(line(claude, 4, "● Fixed. send → codex"), 7.0)
    # Codex is idle: one wake
    b += s.show(chip(codex, "idle", "idle"), 0, 10.4, still=False) + s.show(chip(codex, "working", "ok"), 10.6)
    b += line(codex, 0, "● Last task done", "dim")
    b += s.show(arrived(codex, 1, "claude", "claude", "question", "Can you review the fix?"), 10.6)
    b += s.show(line(codex, 3, "● Reading the diff"), 11.8)
    # The mailbox underneath
    x, y, w, h = box
    b += rect(x, y, w, h, "pane", 12, "line") + text(x + 20, y + 36, words["box"], size=21, family=SANS, weight=600)
    b += text(x + w - 20, y + 36, ".agents/mail/", "dim", 18, anchor="end")
    left, right = (x + 10, x + w - 10) if small else (x + 420, x + w - 10)
    rows = [y + (54 if small else 58) + i * (42 if small else 50) for i in range(2)]
    for top, frm, to, (k1, k2), what, t0, t1 in (
        (rows[0], "antigravity", "claude", ("agy", "claude"), "Button is cut off", 2.6, 5.0),
        (rows[1], "claude", "codex", ("claude", "codex"), "Can you review the fix?", 7.8, 10.6),
    ):
        body = rect(left, top, right - left, 38 if small else 42, "hit", 8)
        who = f'<tspan fill="{c[k1]}">{frm}</tspan> → <tspan fill="{c[k2]}">{to}</tspan>'
        body += text(left + 16, top + (25 if small else 27), "\0", "dim", 18).replace("\0", who)
        if not small:
            body += text(left + 280, top + 27, what, size=18)
        b += s.show(body, t0)
        status = lambda word, tone: text(
            right - 16, top + (25 if small else 27), words[word], tone, 17, SANS, 500, "end"
        )
        b += s.show(status("pending", "idle"), t0, t1 - 0.1, still=False) + s.show(status("received", "ok"), t1 + 0.1)
    say = lambda pair: "".join(
        text(x + 20, (y + 160 if small else y + 82) + i * 28, v, "dim", 20, SANS) for i, v in enumerate(pair)
    )
    b += (
        s.show(say(words["s0"]), 0, 3.0)
        + s.show(say(words["s1"]), 3.4, 7.3, still=False)
        + s.show(say(words["s2"]), 7.7, still=False)
    )
    # A letter travels: sender, mailbox, receiver
    letter = (
        f'<rect width="44" height="30" rx="4" fill="{c["ink"]}"/><path d="M4 5l18 13 18-13" fill="none" '
        f'stroke="{c["frame"]}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>'
    )
    mid = lambda p: (p[0] + p[2] / 2 - 22, p[1] + p[3] - 54)
    slot = lambda i: ((left + right) / 2 - 22, rows[i] + 5)
    for src, dst, i, t0, t1 in ((agy, claude, 0, 1.9, 5.0), (claude, codex, 1, 7.1, 10.6)):
        b += s.fly(letter, [(t0, *mid(src)), (t0 + 0.7, *slot(i))]) + s.fly(
            letter, [(t1 - 0.8, *slot(i)), (t1, *mid(dst))]
        )
    return svg(
        W,
        H,
        words["label"],
        b,
        "".join(s.css) + "@media(prefers-reduced-motion:reduce){g{animation:none!important}.m{opacity:0}}",
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("name", nargs="?", default="crossmail")
    ap.add_argument("--font", required=True)
    a = ap.parse_args()
    paths, width = wordmark(a.name, a.font, 92)
    # The app's icon, drawn by studio/scripts/art.mjs. It lines up with the tall letters.
    mark = (OUT / "mark.svg").read_text().split(">", 1)[1].rsplit("</svg>", 1)[0].strip()
    for theme, c in THEMES.items():
        (OUT / f"logo-{theme}.svg").write_text(
            svg(
                width + 120,
                116,
                a.name,
                f'<g transform="translate(0 10)">{mark}</g><g fill="{c["ink"]}" transform="translate(120 92)">{paths}</g>',
            )
        )
        for lang, words in WORDS.items():
            suffix = "" if lang == "en" else f"-{lang}"
            (OUT / f"hero{suffix}-{theme}.svg").write_text(hero(c, words))
            (OUT / f"hero{suffix}-small-{theme}.svg").write_text(hero(c, words, small=True))


if __name__ == "__main__":
    main()
