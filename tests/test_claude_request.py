"""Claude Code without Herdr: which session the MCP server serves, and whom it can write to."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import Implementation

STARTED = "11111111-1111-4111-8111-111111111111"
CLEARED = "22222222-2222-4222-8222-222222222222"
PEER = "33333333-3333-4333-8333-333333333333"
# The server's parent is this test, so a hook run here stands for one run by the same Claude Code.
HOOK = "import json, sys; from unittest.mock import patch; from crossmail import claude_hook, codex_hook\n"
HOOK += "with patch('os.getppid', return_value=int(sys.argv[2])):\n"
HOOK += "    (claude_hook if sys.argv[1] == 'cc' else codex_hook).hook(json.load(sys.stdin))"


class ClaudeRequestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {
            "CROSSMAIL_ROOT": tmp.name,
            "HERDR_ENV": "0",
            "CROSSMAIL_PASSIVE": "1",
            "CLAUDE_CODE_SESSION_ID": STARTED,
        }

    async def me(self, name="claude-code", args=()):
        params = StdioServerParameters(command=sys.executable, args=["-m", "crossmail.server", *args], env=self.env)
        async with stdio_client(params) as (reader, writer):
            info = Implementation(name=name, version="2.1.357")
            async with ClientSession(reader, writer, client_info=info) as client:
                await client.initialize()
                result = await client.call_tool("contacts", {})
                return result.content[0].text if result.isError else json.loads(result.content[0].text)

    def hook(self, harness, sid):
        import subprocess

        transcript = self.root / f"{sid}.jsonl"
        transcript.write_text("{}\n")
        payload = {"hook_event_name": "UserPromptSubmit", "session_id": sid, "prompt": "hi"}
        subprocess.run(
            [sys.executable, "-c", HOOK, harness, str(os.getpid())],
            input=json.dumps(payload | {"transcript_path": str(transcript)}),
            text=True,
            check=True,
            env=os.environ | self.env,
        )

    async def test_the_session_comes_from_claude_code_and_follows_clear(self):
        self.assertEqual((await self.me())["me"], "cc:" + STARTED)
        self.hook("cc", CLEARED)  # after /clear the environment of a running server still names the old session
        self.assertEqual((await self.me())["me"], "cc:" + CLEARED)

    async def test_reused_parent_pid_cannot_select_a_previous_conversation(self):
        note = self.root / f".claude-{os.getpid()}.json"
        for stale in ({"session": PEER}, {"session": PEER, "started": "previous process"}):
            note.write_text(json.dumps(stale))
            self.assertEqual((await self.me())["me"], "cc:" + STARTED)
        self.hook("cc", CLEARED)
        self.assertEqual((await self.me())["me"], "cc:" + CLEARED)

    async def test_another_client_never_takes_an_inherited_claude_session(self):
        for name in ("antigravity", "codex-mcp-client"):
            self.assertIsInstance(await self.me(name), str)
        self.assertEqual((await self.me(args=["--me", "agy:" + PEER]))["me"], "agy:" + PEER)

    async def test_contacts_lists_sessions_whose_hook_ran_here(self):
        self.hook("cc", STARTED)
        self.hook("codex", PEER)
        self.assertEqual([c["address"] for c in (await self.me())["contacts"]], ["codex:" + PEER])
        os.utime(self.root / f"{PEER}.jsonl", (0, 0))
        self.assertEqual((await self.me())["contacts"], [])


if __name__ == "__main__":
    unittest.main()
