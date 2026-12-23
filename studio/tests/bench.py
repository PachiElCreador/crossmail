"""Reproducible local read check. Uses disposable messages only and never probes Herdr."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from harness import Service, api, mail, project


def timed(fn, n=1):
    samples = []
    for _ in range(n):
        start = time.perf_counter()
        result = fn()
        samples.append((time.perf_counter() - start) * 1000)
    return round(statistics.median(samples), 2), result


def check(directory, sessions, total):
    people = [("cc", "codex", "agy")[i % 3] + ":" + str(UUID(int=i + 1, version=4)) for i in range(sessions)]
    targets = [*people]
    service = project(directory, people)
    root = service.root
    me = service.store.me
    for addr in [me, *targets]:
        mail.box(addr, "inbox").mkdir(parents=True, exist_ok=True)
    start = datetime.now(UTC) - timedelta(seconds=total)

    def append(i):
        to = me if i % 7 == 0 else targets[i % sessions]
        sender = targets[(i + 1) % sessions]
        stamp = (start + timedelta(seconds=i)).isoformat()
        uid = f"note-{i}"
        item = {
            "id": uid,
            "from": sender,
            "to": to,
            "ts": stamp,
            "kind": "message",
            "body": "The quoted city stayed in one column. " * 16 + uid,
            "subject": "Export check",
            "meta": {"urgency": "fyi"},
        }
        box = mail.box(to, "inbox")
        tmp = box / f".{uid}"
        tmp.write_text(json.dumps(item))
        os.replace(tmp, box / f"{uid}.json")

    for i in range(total):
        append(i)

    def cold():
        app = Service(directory / "settings", observe=False)
        view = app.restore()["snapshot"]
        assert not view["incomplete"] and sum(room["count"] for room in view["rooms"]) == total
        return app, view

    startup, (app, view) = timed(cold, 3)
    assert app.root == root and app.reader.reads == 1
    before = sorted((str(p), p.stat().st_mtime_ns) for p in root.rglob("*"))
    idle, unchanged = timed(lambda current=view["version"]: api(app, "refresh", version=current), 50)
    assert unchanged is None and app.reader.reads == 1
    lookup, hits = timed(lambda: api(app, "search", query=f"note-{total - 1}"), 5)
    assert len(hits) == 1
    assert sorted((str(p), p.stat().st_mtime_ns) for p in root.rglob("*")) == before
    updates = []
    for i in range(5):
        append(total + i)
        elapsed, view = timed(lambda current=view["version"]: api(app, "refresh", version=current))
        assert sum(room["count"] for room in view["rooms"]) == total + i + 1
        updates.append(elapsed)
    return {
        "sessions": sessions,
        "messages": total,
        "restore_ms": startup,
        "unchanged_ms": idle,
        "rescans_in_50_idle_checks": 0,
        "search_ms": lookup,
        "one_new_ms": statistics.median(updates),
        "snapshot_bytes": len(json.dumps(view).encode()),
        "mailbox_writes_observing": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--messages", type=int, default=2400)
    parser.add_argument("--sessions", type=int, default=40)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="studio-stress-") as tmp:
        print(json.dumps(check(Path(tmp).resolve(), args.sessions, args.messages), indent=2))
