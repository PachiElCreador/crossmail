"""Installed-version and mailbox-root checks; every repository and message is synthetic."""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from crossmail import store


class PackageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.env = dict(os.environ, HERDR_ENV="0")
        for key in ("CROSSMAIL_ROOT", "CLAUDE_JOB_DIR", "CLAUDE_CODE_SESSION_ID"):
            self.env.pop(key, None)
        self.git(self.repo, "init", "-q")
        store.root.cache_clear()
        self.addCleanup(store.root.cache_clear)

    def git(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, timeout=20)

    def cli(self, module, *args, cwd=None, env=None):
        return subprocess.run(
            [sys.executable, "-m", "crossmail." + module, *args],
            cwd=cwd or self.repo,
            env=self.env if env is None else env,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def test_installed_cli_shares_existing_main_mailbox_with_linked_worktree(self):
        self.git(
            self.repo,
            "-c",
            "user.name=Synthetic",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--allow-empty",
            "-qm",
            "fixture",
        )
        linked = self.base / "linked"
        self.git(self.repo, "worktree", "add", "-qb", "linked", str(linked))
        sub = linked / "nested"
        sub.mkdir()
        sent = self.cli(
            "cli",
            "send",
            "--to",
            "cc:fixture",
            "--from",
            "codex:fixture",
            "--subject",
            "Shared existing root",
            "--id",
            "installed-root",
        )
        self.assertEqual(sent.returncode, 0, sent.stderr)
        read = self.cli("cli", "inbox", "--me", "cc:fixture", "--json", cwd=sub)
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertEqual(json.loads(read.stdout)[0]["id"], "installed-root")
        self.assertTrue((self.repo / ".agents/mail/cc_fixture/inbox/installed-root.json").is_file())
        self.assertFalse((linked / ".agents/mail").exists())

    def test_existing_mail_is_read_without_migration(self):
        box = self.repo / ".agents/mail/cc_fixture/inbox"
        box.mkdir(parents=True)
        record = {
            "id": "already-there",
            "from": "codex:fixture",
            "to": "cc:fixture",
            "subject": "Existing",
            "body": "Keep this",
            "kind": "message",
            "ts": "2026-10-20T07:00:00-06:00",
        }
        path = box / "already-there.json"
        path.write_text(json.dumps(record))
        before = path.read_bytes()
        read = self.cli("cli", "read", "already-there", "--me", "cc:fixture", "--json")
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertEqual(json.loads(read.stdout)["body"], "Keep this")
        self.assertEqual(path.read_bytes(), before)

    def test_non_git_cwd_never_infers_mailbox_from_installed_source(self):
        read = self.cli("cli", "inbox", "--me", "cc:fixture", "--json", cwd=self.base)
        self.assertEqual(read.returncode, 2)
        self.assertIn("CROSSMAIL_ROOT", read.stderr)
        self.assertFalse((self.base / ".agents").exists())

    def test_absolute_override_works_outside_git(self):
        root = self.base / "explicit"
        env = dict(self.env, CROSSMAIL_ROOT=str(root))
        sent = self.cli(
            "cli",
            "send",
            "--to",
            "cc:fixture",
            "--from",
            "codex:fixture",
            "--subject",
            "Explicit root",
            "--id",
            "explicit-root",
            cwd=self.base,
            env=env,
        )
        self.assertEqual(sent.returncode, 0, sent.stderr)
        self.assertTrue((root / "cc_fixture/inbox/explicit-root.json").is_file())

    def test_relative_override_is_rejected_instead_of_splitting_worktree_mailboxes(self):
        env = dict(self.env, CROSSMAIL_ROOT="relative/mail")
        read = self.cli("cli", "inbox", "--me", "cc:fixture", "--json", env=env)
        self.assertEqual(read.returncode, 2)
        self.assertIn("must be absolute", read.stderr)
        self.assertFalse((self.repo / "relative").exists())

    def test_explicit_shared_root_connects_different_repositories(self):
        other = self.base / "other"
        other.mkdir()
        self.git(other, "init", "-q")
        env = dict(self.env, CROSSMAIL_ROOT=str(self.base / "shared"))
        sent = self.cli(
            "cli",
            "send",
            "--to",
            "cc:fixture",
            "--from",
            "codex:fixture",
            "--subject",
            "Cross repo",
            "--id",
            "shared-root",
            env=env,
        )
        self.assertEqual(sent.returncode, 0, sent.stderr)
        read = self.cli("cli", "inbox", "--me", "cc:fixture", "--json", cwd=other, env=env)
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertEqual(json.loads(read.stdout)[0]["id"], "shared-root")

    def test_different_repositories_do_not_share_a_mailbox(self):
        other = self.base / "other"
        other.mkdir()
        self.git(other, "init", "-q")
        sent = self.cli(
            "cli",
            "send",
            "--to",
            "cc:fixture",
            "--from",
            "codex:fixture",
            "--subject",
            "One repo",
            "--id",
            "separate-repo",
        )
        self.assertEqual(sent.returncode, 0, sent.stderr)
        read = self.cli("cli", "inbox", "--me", "cc:fixture", "--json", cwd=other)
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertEqual(json.loads(read.stdout), [])

    def test_sibling_bare_repositories_fail_closed_without_override(self):
        a, b = self.base / "a.git", self.base / "b.git"
        self.git(self.base, "init", "--bare", "-q", str(a))
        self.git(self.base, "init", "--bare", "-q", str(b))
        sent = self.cli(
            "cli",
            "send",
            "--to",
            "cc:fixture",
            "--from",
            "codex:fixture",
            "--subject",
            "Must not leak",
            "--id",
            "bare-a",
            cwd=a,
        )
        read = self.cli("cli", "inbox", "--me", "cc:fixture", "--json", cwd=b)
        for run in (sent, read):
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn("absolute CROSSMAIL_ROOT", run.stderr)
        self.assertFalse((self.base / ".agents/mail").exists())

    def test_separate_git_directories_require_explicit_isolated_roots(self):
        storage = self.base / "gitdirs"
        storage.mkdir()
        a, b = self.base / "a", self.base / "b"
        self.git(self.base, "init", "-q", "--separate-git-dir", str(storage / "a.git"), str(a))
        self.git(self.base, "init", "-q", "--separate-git-dir", str(storage / "b.git"), str(b))
        sent = self.cli(
            "cli",
            "send",
            "--to",
            "cc:fixture",
            "--from",
            "codex:fixture",
            "--subject",
            "Must not leak",
            "--id",
            "separate-a",
            cwd=a,
        )
        read = self.cli("cli", "inbox", "--me", "cc:fixture", "--json", cwd=b)
        for run in (sent, read):
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn("absolute CROSSMAIL_ROOT", run.stderr)
        self.assertFalse((storage / ".agents/mail").exists())
        env_a = dict(self.env, CROSSMAIL_ROOT=str(self.base / "mail-a"))
        env_b = dict(self.env, CROSSMAIL_ROOT=str(self.base / "mail-b"))
        sent = self.cli(
            "cli",
            "send",
            "--to",
            "cc:fixture",
            "--from",
            "codex:fixture",
            "--subject",
            "Explicit",
            "--id",
            "explicit-a",
            cwd=a,
            env=env_a,
        )
        read = self.cli("cli", "inbox", "--me", "cc:fixture", "--json", cwd=b, env=env_b)
        self.assertEqual(sent.returncode, 0, sent.stderr)
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertEqual(json.loads(read.stdout), [])

    def test_internal_commands_use_current_version_even_when_old_repo_script_exists(self):
        old = self.repo / "scripts/agents/mail.py"
        old.parent.mkdir(parents=True)
        old.write_text("raise AssertionError('stale shared copy')\n")
        self.assertEqual(store.cli_command("inbox"), [sys.executable, "-P", "-m", "crossmail.cli", "inbox"])

    def test_band_uses_explicit_session_cwd(self):
        read = self.cli("view", "--cwd", str(self.repo), "--band", "--me", "cc:fixture", cwd=self.base)
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertEqual(json.loads(read.stdout)["count"], 0)

    def test_real_stdio_uses_harness_cwd_without_override(self):
        async def scenario():
            config = StdioServerParameters(
                command=sys.executable,
                args=["-m", "crossmail.server", "--me", "codex:11111111-1111-4111-8111-111111111111"],
                cwd=self.repo,
                env=self.env,
            )
            async with stdio_client(config) as (rx, tx):
                async with ClientSession(rx, tx) as client:
                    await client.initialize()
                    names = {t.name for t in (await client.list_tools()).tools}
                    self.assertEqual(
                        names,
                        {
                            "contacts",
                            "send",
                            "receive",
                            "respond",
                            "update",
                            "delivery",
                            "peek",
                            "health",
                            "lanes",
                            "talk",
                        },
                    )
                    sent = await client.call_tool(
                        "send",
                        {
                            "to": "cc:22222222-2222-4222-8222-222222222222",
                            "subject": "Installed",
                            "body": "Synthetic",
                            "request_id": "installed-sdk",
                            "urgency": "fyi",
                        },
                    )
                    self.assertFalse(sent.isError, sent)
                    self.assertEqual(json.loads(sent.content[0].text)["notification"], "not_needed_fyi")

        asyncio.run(scenario())
        self.assertEqual(len(list((self.repo / ".agents/mail").glob("*/inbox/*.json"))), 1)


if __name__ == "__main__":
    unittest.main()
