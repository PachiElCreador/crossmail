"""Codex stdio request identity, synthetic mail and no real harness or provider."""

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import Implementation

A = "11111111-1111-4111-8111-111111111111"
B = "22222222-2222-4222-8222-222222222222"


def meta(sid):
    # Common subset of two real tools/call frames from Codex 0.177.1 and 0.179.
    return {
        "threadId": sid,
        "sessionId": sid,
        "x-codex-turn-metadata": {"thread_id": sid, "session_id": sid, "thread_source": "user"},
    }


class CodexRequestTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def connect(self, *args, name="codex-mcp-client", pane=None):
        with tempfile.TemporaryDirectory() as root:
            argv = ["-m", "crossmail.server", *args]
            env = {"CROSSMAIL_ROOT": root, "HERDR_ENV": "0", "CODEX_THREAD_ID": B}
            if pane is not None:
                env.update(HERDR_ENV="1", HERDR_PANE_ID="synthetic", TEST_PANE_SID=pane)
                # Real stdio and waker, synthetic pane. No live Herdr commands.
                argv[:2] = [
                    "-c",
                    """
import os
from crossmail import herdr, server
herdr.herdr_call = lambda *a, **k: {'agent': {
    'agent': 'codex', 'agent_session': {'value': os.environ['TEST_PANE_SID']} if os.environ['TEST_PANE_SID'] else None,
    'agent_status': 'working'}}
server.main()
""",
                ]
            params = StdioServerParameters(command=sys.executable, args=argv, env=env)
            info = Implementation(name=name, version="0.177.1")
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer, client_info=info) as client:
                    await client.initialize()
                    yield client, Path(root)

    async def test_unregistered_profile_keeps_verified_mail_without_a_wake_lease(self):
        async with self.connect(pane="") as (client, root):

            async def call(sid, tool, **args):
                result = await client.call_tool(tool, args, meta=meta(sid))
                self.assertFalse(result.isError, result.content)
                return json.loads(result.content[0].text)

            self.assertEqual((await call(A, "contacts"))["me"], "codex:" + A)
            self.assertFalse((await call(A, "health"))["configured"])
            mail = await call(A, "send", to="codex:" + B, subject="Test", body="For B", request_id="post")
            self.assertEqual((await call(B, "receive", message_id=mail["id"]))["body"], "For B")
            self.assertEqual((await call(A, "peek"))["count"], 0)
            child = meta(A)
            child["x-codex-turn-metadata"]["thread_source"] = "subagent"
            for invalid in (None, child, {"threadId": A}, meta(A) | {"sessionId": B}):
                self.assertTrue((await client.call_tool("contacts", {}, meta=invalid)).isError)
            self.assertFalse(list(root.glob(".wake-*")))

        async with self.connect("--me", "codex:" + B, pane="") as (client, _):
            self.assertTrue((await client.call_tool("peek", {}, meta=meta(A))).isError)
            self.assertTrue((await client.call_tool("peek", {})).isError)

    async def test_concurrent_threads_on_one_connection_never_share_an_inbox(self):
        async with self.connect() as (client, root):

            async def call(sid, name, **args):
                result = await client.call_tool(name, args, meta=meta(sid))
                self.assertFalse(result.isError, result.content)
                return json.loads(result.content[0].text)

            async def send(sid):
                own = await call(sid, "contacts")
                self.assertEqual((own["me"], own["contacts"]), ("codex:" + sid, []))
                self.assertFalse((await call(sid, "health"))["configured"])
                return await call(
                    sid,
                    "send",
                    to="codex:" + (B if sid == A else A),
                    subject="Review",
                    body="For peer of " + sid,
                    request_id="same-key",
                    urgency="fyi",
                )

            ab, ba = await asyncio.gather(send(A), send(B))
            self.assertNotEqual(ab["id"], ba["id"])
            for sid, other, incoming, outgoing in ((A, B, ba, ab), (B, A, ab, ba)):
                self.assertEqual((await call(sid, "peek"))["count"], 1)
                msg = await call(sid, "receive", message_id=incoming["id"])
                self.assertEqual((msg["from"], msg["body"]), ("codex:" + other, "For peer of " + other))
                self.assertTrue(
                    (await client.call_tool("receive", {"message_id": outgoing["id"]}, meta=meta(sid))).isError
                )
            reply = await call(B, "respond", message_id=ab["id"], body="Done", request_id="reply")
            self.assertEqual((await call(A, "receive", message_id=reply["id"]))["in_reply_to"], ab["id"])
            await call(B, "update", message_id=ab["id"], state="received")
            self.assertEqual((await call(A, "delivery", message_id=ab["id"], to="codex:" + B))["state"], "received")
            self.assertEqual((await call(B, "delivery", message_id=ba["id"], to="codex:" + A))["state"], "pending")
            self.assertFalse(list(root.glob(".wake-*")))
            # Even after success the next request has to supply its own identity.
            self.assertTrue((await client.call_tool("contacts", {})).isError)

    async def test_incomplete_conflicting_and_child_identities_are_refused_before_io(self):
        async with self.connect() as (client, root):
            cases = [
                None,
                {},
                meta("11111111"),
                meta("arbitrary"),
                meta(A) | {"threadId": B},
                meta(A) | {"sessionId": B},
                meta(A) | {"x-codex-turn-metadata": "invalid"},
            ]
            for key, value in (
                ("thread_id", B),
                ("session_id", B),
                ("thread_source", "subagent"),
                ("thread_source", {"subagent": {"parent_thread_id": A}}),
                ("thread_source", None),
            ):
                data = meta(A)
                data["x-codex-turn-metadata"][key] = value
                cases.append(data)
            for case in cases:
                for name, args in (
                    ("send", {"to": "codex:" + A, "subject": "A", "body": "b", "request_id": "1"}),
                    ("receive", {}),
                    ("update", {"message_id": "1", "state": "received"}),
                ):
                    with self.subTest(name=name, case=case):
                        self.assertTrue((await client.call_tool(name, args, meta=case)).isError)
            self.assertEqual(list(root.iterdir()), [])

    async def test_other_clients_do_not_infer_codex_and_explicit_address_still_works(self):
        async with self.connect(name="other-client") as (client, _):
            self.assertTrue((await client.call_tool("contacts", {}, meta=meta(A))).isError)
        async with self.connect("--me", "cc:" + B, name="other-client") as (client, _):
            result = await client.call_tool("contacts", {}, meta=meta(A))
            self.assertEqual(json.loads(result.content[0].text)["me"], "cc:" + B)

    async def test_child_and_other_roots_cannot_act_as_bound_parent(self):
        for args, pane in ((("--me", "codex:" + A), None), ((), A)):
            async with self.connect(*args, pane=pane) as (client, root):
                child = meta(A)
                child["x-codex-turn-metadata"]["thread_source"] = "subagent"
                create = {"action": "create", "lane": "my-topic", "own": True, "request_id": "create"}
                self.assertFalse((await client.call_tool("lanes", create, meta=meta(A))).isError)
                release = {"action": "release", "lane": "my-topic", "expected_version": 1, "request_id": "release"}
                for bad in (child, meta(B), {"threadId": A}):
                    for tool, params in (("receive", {}), ("lanes", release)):
                        with self.subTest(pane=pane, bad=bad, tool=tool):
                            self.assertTrue((await client.call_tool(tool, params, meta=bad)).isError)
                self.assertEqual(json.loads((root / "lane_my-topic/lane.json").read_text())["owner"], "codex:" + A)
                # Clients predating metadata still work with an operator binding.
                self.assertFalse((await client.call_tool("peek", {})).isError)
                self.assertFalse((await client.call_tool("lanes", release, meta=meta(A))).isError)
