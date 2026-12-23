"""The crossmail-view command, and the entry point of the Claude Code hook. Never sends mail or runs its text."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from . import cards, claude_hook, policy, store


RECENT = 900  # seconds a delivered message stays on the drawn surfaces


def recent(addr, at=None):
    """Mail that reached this receiver in the last minutes, newest first: delivery is quick, so without this
    trail a person never sees it. Reads only recently written files; a damaged one is skipped."""
    at, rows = time.time() if at is None else at, []
    for directory in store.boxes(addr, "done"):
        for path in directory.glob("*.json"):
            try:
                if at - path.stat().st_mtime > RECENT:
                    continue
                data = store.envelope(path)
                stamp = datetime.fromisoformat((data.get("ack") or {})["ts"]).timestamp()
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
            if at - stamp <= RECENT and data.get("kind") != "ack":
                rows.append({"from": data["from"].split(":", 1)[0], "subject": cards.short_subject(data), "at": stamp})
    return sorted(rows, key=lambda r: -r["at"])


def band(addr, cache_ttl=policy.CACHE_TTL):
    """Read-only summary for drawn surfaces (the prompt band, a status line): what is pending, its class
    and when it may wake the receiver. Marks nothing received; changes no state. Raises on a pending
    envelope it cannot place in time (missing or invalid ts): --band then exits non-zero."""
    items, errors = store.collect(addr, subs=("inbox",))
    rank = {"now": 2, "next-turn": 1, "fyi": 0}
    rows = []
    load = policy.receiver_load(addr) if items else None
    for d in items:
        if store.state(d) != "pending" or d.get("kind") == "ack":
            continue
        level, delay = policy.wake_policy(
            d, addr, policy.replied_to(d, addr), policy.since_last_wake(addr, d["from"]), cache_ttl, load
        )
        # a pending envelope without a usable ts fails the summary (the band hides) instead of
        # showing a next-turn message that can never say when it wakes
        stamp = datetime.fromisoformat(d["ts"]).timestamp()
        wake_at = None if delay is None else stamp + delay
        rows.append(
            {
                "id": d["id"],
                "from": d["from"].split(":", 1)[0],
                "kind": cards.safe(d.get("kind", "message"), 24),
                "subject": cards.short_subject(d),
                "class": level,
                "wake_at": wake_at,
                "ts": str(d.get("ts") or ""),
            }
        )
    rows.sort(key=lambda r: (-rank[r["class"]], r["ts"]), reverse=False)
    latest = max(rows, key=lambda r: r["ts"]) if rows else None
    # a countdown is a promise: show it only while a waker is alive to keep it
    alive = bool(rows) and policy.waker_alive(addr)
    waits = [r["wake_at"] for r in rows if alive and r["class"] == "next-turn" and r["wake_at"] is not None]
    arrived = recent(addr)
    return {
        "schema_version": "1.1",
        "recent": arrived[:1],
        "recent_count": len(arrived),
        "count": len(rows),
        "top": rows[0]["class"] if rows else None,
        "latest": latest,
        "next_wake_at": min(waits) if waits else None,
        "senders": sorted({r["from"] for r in rows}),
        "waker": alive,
        "incomplete": bool(errors),
    }


def demo():
    return {
        "id": "example-review-ready",
        "ts": "2026-09-20T12:00:00Z",
        "from": "codex:11111111-1111-4111-8111-111111111111",
        "to": "cc:22222222-2222-4222-8222-222222222222",
        "kind": "report",
        "subject": "[codex:lead] Review ready",
        "thread": "Release review",
        "requires_ack": True,
        "meta": {"display": {"sender_name": "Architecture", "lane": "Message UX"}},
        "body": "I reviewed your proposal. The card keeps who is speaking and what they need. Still open: what happens when a session restarts. I left two concrete cases in the report.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--me")
    parser.add_argument("--message")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--hook", action="store_true")
    parser.add_argument("--band", action="store_true", help="read-only JSON summary for --me, for drawn surfaces")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--cwd", type=Path, help="Project directory (for UI adapters with their own working directory)."
    )
    parser.add_argument("--details", action="store_true")
    parser.add_argument("--width", type=int, default=shutil.get_terminal_size((76, 24)).columns)
    parser.add_argument("--color", choices=["auto", "always", "never"], default="auto")
    args = parser.parse_args()
    payload = None
    try:
        if args.cwd:
            os.chdir(args.cwd)
            store.root.cache_clear()
        if args.hook:
            payload = json.load(sys.stdin)
            if not isinstance(payload, dict):
                raise ValueError("hook payload")
            print(json.dumps(claude_hook.hook(payload), ensure_ascii=False))
            return 0
        if args.me:
            args.me = store.require_session_only(args.me, "--me")
        if args.band:
            if not args.me:
                parser.error("--band needs --me")
            print(json.dumps(band(args.me), ensure_ascii=False))
            return 0
        if args.demo:
            items, errors = [demo()], []
        elif args.me:
            if args.message:
                items, errors = [store.locate(args.me, args.message)], []
            else:
                items, errors = store.collect(args.me)
                items = cards.pending(items)
        else:
            parser.error("choose --demo or --me; --hook reads JSON from stdin")
        color = "NO_COLOR" not in os.environ and (
            args.color == "always" or (args.color == "auto" and sys.stdout.isatty())
        )
        if args.json:
            print(
                json.dumps(
                    {"schema_version": "1.0", "cards": [cards.card(d) for d in items], "incomplete": bool(errors)},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(
                "\n\n".join(cards.render(d, args.width, color, args.details) for d in items)
                or ("Mailbox incomplete." if errors else "No pending messages.")
            )
        if errors:
            print("Mailbox incomplete: run crossmail inbox to diagnose it.", file=sys.stderr)
        return 2 if errors else 0
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        if args.hook:
            store.log_hook_error(error, payload)
        if args.hook and isinstance(error, TimeoutError):
            print("{}")  # mailbox busy: the mail stays pending and rides on the next boundary
            return 0
        warning = "Mail could not be shown. Check it with crossmail inbox; its state did not change."
        if args.hook:
            print(json.dumps({"systemMessage": warning}))
            return 0  # presentation failure must never block a human prompt
        print(warning, file=sys.stderr)
        return 2


def claude_hook_main():
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    if project and os.path.isdir(project):
        os.chdir(project)  # the shell may have moved into another repository, which has another mailbox
    os.environ["CROSSMAIL_PASSIVE"] = "1"
    sys.argv[1:1] = ["--hook"]
    return main()


if __name__ == "__main__":
    sys.exit(main())
