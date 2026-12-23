"""Build a small real mailbox for UI checks. Use only a new temporary folder."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta
from pathlib import Path

from harness import A, B, C, D, E, Participant, commit, lanes, mail, project, talks


def fixture(folder, empty=False):
    assert not folder.exists(), "Choose a fresh fixture directory."
    folder.mkdir(mode=0o700, parents=True)
    ids = [A, B, C, D, E]
    s = project(folder, ids)
    root, me = s.root, s.store.me
    a, b, c, d, e = [Participant(root, addr, [me, *ids]) for addr in ids]
    labels = {}
    for index, (addr, alias) in enumerate(
        zip(
            ids,
            ["Export lead", "CSV writer", "Export QA", "Search lead", "Index builder"],
        )
    ):
        labels[addr] = {
            "alias": alias,
            "look": 0 if index < 3 else index - 2,
            "folder": "~/Lighthouse/" + ("export" if index < 3 else "search"),
        }
    s.store.save(labels=labels)
    if not empty:
        prompt = "How should we fix the CSV export without changing the file format?"
        batch = commit(s, action="separate", to=[A, B, C], body=prompt)
        for index, addr in enumerate([A, B, C]):
            sender = [a, b, c][index]
            sender.update(batch["stored"][addr], "received")
            sender.write(
                me,
                [
                    "**Keep the column order.** Quote any field with a comma so `Lima, Peru` stays in one cell.",
                    "Use the CSV writer for every row. It already escapes quotes, commas and line breaks.",
                    "I’ll open and reimport the spreadsheet. All twelve cities should stay intact.",
                ][index],
                "reply",
                "report",
                batch["stored"][addr],
                "Re: CSV export",
            )
        q = a.write(
            B,
            "Can we reuse the writer without changing the column order?",
            "shape",
            "question",
            subject="CSV compatibility",
        )
        b.update(q)
        b.write(
            A,
            "Yes. I’ll send the sample file to QA.",
            "answer",
            "report",
            q,
            "Writer compatibility",
        )
        commit(s, action="createLane", slug="csv-import")
        commit(
            s,
            action="lane",
            room="lane:csv-import",
            kind="dispatch",
            body="Check the first import on a clean project.",
        )
        commit(s, action="createLane", slug="release-notes")
        lanes.take_lane("release-notes", B, 1, "Export and search", request_id="take")
        commit(
            s,
            action="lane",
            room="lane:release-notes",
            kind="message",
            body="Document the new separator behavior.",
        )
        d.write(
            me,
            "Should “München” find “Munich” too?",
            "request",
            "question",
            subject="Should “München” find “Munich” too?",
        )
        exp = talks.open_talk(a, [B, C], "CSV export", "The first fixture is ready for review.", "export")
        talks.say(
            b,
            exp["talk"],
            "Updated the quoting rules. Could you check the file?",
            "test",
            C,
        )
        talks.say(
            c,
            exp["talk"],
            "**All 12 tests passed.** The city fits in one cell. I checked `cities.csv` in both readers.\n\n"
            "| City | Field type | Round trip |\n"
            "| --- | --- | ---: |\n"
            "| Lima, Peru | Quoted | Passed |\n"
            "| München | UTF-8 | Passed |\n\n"
            '```csv\ncity,country\n"Lima, Peru",PE\nMünchen,DE\n```',
            "verified",
            A,
        )
        srch = talks.open_talk(d, [E], "City search", "Keep existing queries working.", "search")
        talks.say(
            e,
            srch["talk"],
            "Aliases are in place. Accent handling is unchanged.",
            "tested",
            D,
        )
        # Fixture clocks use whole seconds like the production CLI. Space messages for predictable order.
        base = datetime.now().astimezone()
        files = {}
        for path in root.glob("*/inbox/*.json"):
            files[path] = mail.envelope(path)
        for path in root.glob("*/done/*.json"):
            files[path] = mail.envelope(path)
        ids_by_time = sorted(files.keys(), key=lambda p: p.stat().st_mtime_ns)
        for i, path in enumerate(ids_by_time):
            files[path]["ts"] = (base - timedelta(minutes=len(files) - i + 8)).isoformat(timespec="seconds")
            mail.atomic_json(path, files[path])
        for i, tid in enumerate([exp["talk"], srch["talk"]]):
            doc = talks.load(tid)
            for j, turn in enumerate(doc["turns"]):
                turn["at"] = (base - timedelta(minutes=6 - 3 * i - j)).isoformat(timespec="seconds")
            mail.atomic_json(talks.path_of(tid), doc)
    print(
        json.dumps(
            {
                "project": str(s.project),
                "home": str(folder / "settings"),
                "me": me,
                "addresses": ids,
            }
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("--empty", action="store_true")
    args = p.parse_args()
    fixture(args.folder.resolve(), args.empty)
