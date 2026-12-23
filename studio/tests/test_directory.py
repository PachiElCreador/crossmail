"""Provider data is optional. Fixtures here never consult an installed profile."""

import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from harness import A, B, C, D, E, Directory, Problem, Workspace


class DirectoryTests(Workspace):
    def setUp(self):
        profiles = patch.dict(os.environ, CLAUDE_CONFIG_DIR="", CODEX_HOME="")
        profiles.start()
        self.addCleanup(profiles.stop)
        super().setUp()
        self.local = self.home / "profile"
        self.profile = self.local / ".codex"
        self.profile.mkdir(parents=True)
        self.cwd = str(self.s.project)
        self.clock = int(time.time())
        patcher = patch.object(Path, "home", return_value=self.local)
        patcher.start()
        self.addCleanup(patcher.stop)

    def codex(self, rows, folder=None):
        file = (folder or self.profile) / "state_5.sqlite"
        with closing(sqlite3.connect(file)) as db:
            db.execute("""CREATE TABLE threads (id, name, updated_at, source, agent_role, archived, cwd,
                           title DEFAULT 'Private first prompt', first_user_message DEFAULT 'Question')""")
            db.executemany(
                "INSERT INTO threads (id,name,updated_at,source,agent_role,archived,cwd) VALUES (?,?,?,?,?,?,?)",
                rows,
            )
            db.commit()
        return file

    def claude(self, addr, name, mirror=False, cwd=None):
        base = self.local / ".claude/projects" / re.sub("[^a-zA-Z0-9]", "-", self.cwd)
        base.mkdir(parents=True, exist_ok=True)
        sid = addr[3:]
        path = base / (sid + ".jsonl")
        rows = [
            {"type": "user", "sessionId": sid, "cwd": cwd or self.cwd, "content": "Sensitive prompt"},
            {"type": "ai-title", "aiTitle": "Old title", "sessionId": sid},
            {"type": "assistant", "sessionId": sid, "content": "x" * 250000},
            {"type": "custom-title", "customTitle": name, "sessionId": sid},
            {"type": "agent-name", "agentName": "Generated name", "sessionId": sid},
            {"type": "custom-title", "customTitle": "Foreign", "sessionId": str(uuid.uuid4())},
        ]
        if mirror:
            target = self.local / "archive/projects" / base.name / path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(target)
        path.write_text("\n".join(json.dumps(r, separators=(",", ":")) for r in rows))
        return path

    def test_working_presence_uses_only_opted_in_and_verified_session_records(self):
        active = self.claude(A, "Research", mirror=True)
        self.claude(E, "Not this folder", cwd=str(self.home))
        observer = self.s.observer

        def append(path, kind):
            with path.open("a") as stream:
                stream.write("\n" + json.dumps({"type": kind, "sessionId": A[3:], "subtype": "turn_duration"}))

        append(active, "system")
        observer.seen = {A: {"state": "working"}, E: {"state": "working"}}
        observer.verify_activity([A])
        self.assertEqual(observer.seen[A]["state"], "working")
        observer.directory = Directory(True)
        observer.directory.read(self.s.project, {A, E}, discover=False)
        observer.verify_activity([E])
        self.assertEqual(observer.seen[E]["state"], "working")
        self.assertEqual(observer.seen[A]["state"], "working")
        observer.verify_activity([A])
        self.assertEqual(observer.seen[A]["state"], "idle")
        self.assertNotIn("Sensitive prompt", str(observer.directory.turns))
        append(active, "user")
        observer.seen[A]["state"] = "working"
        observer.verify_activity([A])
        self.assertEqual(observer.seen[A]["state"], "working")

    def agy(self):
        folder = self.local / ".gemini/antigravity-cli"
        folder.mkdir(parents=True)
        with closing(sqlite3.connect(folder / "conversation_summaries.db")) as db:
            db.execute("""CREATE TABLE conversation_summaries (conversation_id, title, last_modified_time,
                          workspace_uris, nesting_depth, parent_conversation_id)""")
            for sid, project, depth in [
                (C[4:], self.s.project, 0),
                (str(uuid.uuid4()), self.s.project.parent, 0),
                (str(uuid.uuid4()), self.s.project, 1),
            ]:
                db.execute(
                    "INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?)",
                    (
                        sid,
                        "Camera",
                        datetime.now(UTC).isoformat(),
                        json.dumps([project.as_uri()]),
                        depth,
                        "",
                    ),
                )
            db.commit()

    def test_single_configured_profile_per_provider_and_explicit_workspace_precedence(self):
        def thread(address, name):
            return (address[6:], name, self.clock, "cli", None, 0, self.cwd)

        self.codex([thread(D, "Default")])
        other = self.local / "codex custom"
        other.mkdir()
        self.codex([thread(B, "Custom")], other)
        active = self.claude(A, "From custom profile")
        with active.open("a") as stream:
            stream.write("\n" + json.dumps({"type": "system", "sessionId": A[3:], "subtype": "turn_duration"}))
        custom = (self.local / ".claude").rename(self.local / "claude custom")
        self.claude(E, "Default")
        with patch.dict(os.environ, CODEX_HOME=str(other), CLAUDE_CONFIG_DIR=str(custom)):
            directory = Directory(True)
            directory.read(self.s.project, set())
            self.assertEqual(set(directory.entries), {A, B})
            self.assertTrue(directory.finished(self.s.project, A))
            pinned = Directory(True, str(self.profile))
            pinned.read(self.s.project, set())
            self.assertEqual(set(pinned.entries), {A, D})
            self.assertEqual(directory.options()["profile"], "")
        with patch.dict(os.environ, CODEX_HOME="relative", CLAUDE_CONFIG_DIR="../other"):
            directory = Directory(True)
            directory.read(self.s.project, set())
            self.assertEqual(set(directory.entries), {E, D})

    def test_off_by_default_preview_only_until_confirm_and_read_only(self):
        self.claude(A, "Plan de cámara", mirror=True)
        self.claude(E, "Other folder", cwd=str(self.home))
        self.agy()
        file = self.codex(
            [
                (B[6:], "Camera QA", self.clock, "cli", None, 0, self.cwd),
                (D[6:], "Before first mail", self.clock, "vscode", None, 0, self.cwd),
                (str(uuid.uuid4()), "Different project", self.clock, "cli", None, 0, self.cwd + "/Other"),
                (str(uuid.uuid4()), "Archived", self.clock, "cli", None, 1, self.cwd),
                (str(uuid.uuid4()), "Subagent", self.clock, '{"subagent":{}}', None, 0, self.cwd),
                (str(uuid.uuid4()), "Temporary job", self.clock, "exec", None, 0, self.cwd),
                (str(uuid.uuid4()), "Stale", self.clock - 16 * 86400, "cli", None, 0, self.cwd),
                ("bad-address", "Invalid", self.clock, "cli", None, 0, self.cwd),
            ]
        )
        mail_before = self.files()
        original = file.read_bytes()
        with patch("directory.sqlite3.connect", side_effect=AssertionError):
            self.assertFalse(self.api("catalog")["directory"]["enabled"])
        result = self.api("catalog", localNames=True)
        self.assertEqual(result["directory"]["issues"], [])
        by_addr = {r["address"]: r for r in result["sessions"]}
        self.assertEqual(
            {k: r["name"] for k, r in by_addr.items()},
            {
                A: "Plan de cámara",
                B: "Camera QA",
                C: "Camera",
                D: "Before first mail",
            },
        )
        self.assertTrue(all(r["recentAt"] and not r["observed"] for r in by_addr.values()))
        self.assertNotIn("prompt", json.dumps(result))
        self.assertFalse(self.api("catalog")["directory"]["enabled"])
        self.api("catalog", localNames=True)
        self.api("select", selected=[A, B, C], lanes=[])
        self.assertEqual(file.read_bytes(), original)
        self.assertEqual(list(self.profile.iterdir()), [file])
        self.assertEqual(self.files(), mail_before)
        with patch("directory.Path.glob", wraps=Path.glob) as glob:
            # Selected sessions need no local history scan on explicit refresh.
            self.s.observer.directory.read(self.s.project, {A, B, C}, discover=False)
            glob.assert_not_called()
        view = self.restart()
        self.assertEqual([a["name"] for a in view["sessions"]], ["Plan de cámara", "Camera QA", "Camera"])
        self.assertNotIn("Camera QA", (self.s.store.project / "settings.json").read_text())
        with patch.object(Directory, "read", side_effect=AssertionError):
            for _ in range(12):
                self.api("refresh", version=view["version"])

    def test_host_only_profile_change_rename_and_opt_out(self):
        other = self.local / "work"
        other.mkdir()
        path = self.codex([(B[6:], "Beta", self.clock, "cli", None, 0, self.cwd)], other)
        before = self.api("catalog", localNames=True, path=str(other), codexProfile=str(other))
        self.assertEqual(before["directory"]["profile"], "")
        self.assertNotIn("Beta", json.dumps(before))
        with self.assertRaises(Problem):
            self.api("openProfile", path=str(self.local))
        self.api("openProfile", path=str(other))
        self.api("catalog", editing=True, server="")
        self.api("select", selected=[B], lanes=[])
        self.api("profile", address=B, look=2, alias="Local")
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE threads SET name='Gamma'")
            db.commit()
        row = self.api("refresh", force=True)["sessions"][0]
        self.assertEqual((row["providerName"], row["alias"], row["name"]), ("Gamma", "Local", "Local"))
        self.assertEqual(self.restart()["sessions"][0]["providerName"], "Gamma")
        path.unlink()
        result = self.api("catalog")
        self.assertEqual(result["directory"]["issues"], ["Codex"])
        self.api("catalog", localNames=False)
        self.api("select", selected=[B], lanes=[])
        self.assertEqual(self.s.store.prefs["codexProfile"], "")
        self.assertEqual(self.restart()["sessions"][0]["providerName"], "")

    def test_unknown_databases_and_mismatched_links_fail_locally(self):
        file = self.profile / "state_5.sqlite"
        file.write_bytes(b"unsupported")
        path = self.claude(A, "Not a verified mirror")
        moved = path.rename(self.home / path.name)
        path.symlink_to(moved)
        result = self.api("catalog", localNames=True)
        self.assertEqual(result["directory"]["issues"], ["Codex"])
        self.assertNotIn("Not a verified mirror", json.dumps(result))
        self.assertEqual(result["selected"], [A, B, C])

    def test_unnamed_session_does_not_borrow_first_prompt_or_a_different_address(self):
        self.codex([(D[6:], None, self.clock, "vscode", None, 0, self.cwd)])
        result = self.api("catalog", localNames=True)
        row = next(a for a in result["sessions"] if a["address"] == D)
        self.assertEqual(row["providerName"], "")
        self.assertIsNone(row["observed"])
        self.assertEqual(row["name"], "Codex " + D[-6:])
        self.assertNotIn("Private first prompt", json.dumps(result))
