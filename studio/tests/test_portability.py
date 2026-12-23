"""Synthetic home directories only, including the standalone bridge subprocess."""

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from harness import Workspace
import attachments


class RecoveryTests(Workspace):
    def test_broken_identity_returns_a_response_for_each_request(self):
        home = self.home / "broken"
        home.mkdir(mode=0o700)
        identity = home / "identity.json"
        for payload in ('{"id":"broken"}', "{"):
            identity.write_text(payload)
            command = Path(attachments.__file__).with_name("main.py")
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-S", str(command), str(home), "--offline"],
                input='{"op":"restore"}\n' * 2,
                capture_output=True,
                text=True,
                env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"},
                timeout=10,
            )
            self.assertEqual(result.returncode, 0)
            self.assertEqual(len(result.stdout.splitlines()), 2)
            for line in result.stdout.splitlines():
                answer = json.loads(line)
                self.assertFalse(answer["ok"])
                self.assertIn("identity", answer["error"])
                self.assertNotIn(str(home), answer["error"])
            self.assertEqual(identity.read_text(), payload)

    def test_bad_manifest_does_not_stop_sweep_or_select_a_fresh_file(self):
        store = self.s.store
        files = []
        for name in ("bad", "wrong", "unused", "draft", "sending", "fresh"):
            source = self.home / name
            source.write_text(name)
            files.append(attachments.stage(store, [str(source)], [])[0])
        paths = [attachments.folder(store, item["id"]) for item in files]
        for path in paths[:-1]:
            os.utime(path, (1, 1))
        (paths[0] / "file.json").write_text("{")
        (paths[1] / "file.json").write_text(json.dumps(files[-1]))
        store.prefs["drafts"] = {"saved": {"files": files[3:4]}}
        with patch.object(Path, "iterdir", return_value=iter(paths)):
            attachments.collect_unused(store, self.root, [{"files": files[4:5]}], sweep=True)
        self.assertEqual([p.exists() for p in paths], [True, True, False, True, True, True])


class PresenceTests(Workspace):
    def test_only_explicit_absolute_executable_and_minimal_child_environment(self):
        from presence import Observer, installed_herdr

        command = self.home / "herdr"
        command.write_text("#!/bin/sh\nexit 1\n")
        with patch.dict(
            os.environ,
            HOME=str(self.home),
            PATH=f".:relative::{self.home}",
            CROSSMAIL_HERDR_BIN=str(command),
            CODEX_HOME=str(self.home / "profile"),
            CLAUDE_CONFIG_DIR=str(self.home / "config"),
            EXTRA_SETTING="ignored",
        ):
            self.assertIsNone(installed_herdr())
            command.chmod(0o700)
            observer = Observer(self.s.project)
            self.assertEqual(observer.command, str(command))
            with patch("presence.subprocess.run") as run:
                run.return_value.stdout = "[]"
                self.assertEqual(observer.query("list"), [])
                self.assertEqual(run.call_args.args[0], [str(command), "list"])
                env = run.call_args.kwargs["env"]
                self.assertLessEqual(set(env), {"HOME", "PATH", "TMPDIR", "LANG", "USER"})
                self.assertTrue(all(Path(p).is_absolute() for p in env["PATH"].split(os.pathsep)))
            with patch.dict(os.environ, CROSSMAIL_HERDR_BIN="relative/herdr"):
                self.assertIsNone(installed_herdr())
            with patch.dict(os.environ, CROSSMAIL_HERDR_BIN=""):
                self.assertNotEqual(installed_herdr(), str(command))
