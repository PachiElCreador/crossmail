"""Studio operator and three real MCP stdio clients on one throwaway mailbox.

A synthetic client stands in for a harness. This test exercises the shipped tools and
transport, including their independent identity rules, without a model or a live pane.
"""

import asyncio
import json
import sys
from contextlib import AsyncExitStack
from pathlib import Path

from harness import A, B, C, Workspace
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SOURCE = Path(__file__).resolve().parents[2] / "src"


class ToolInterop(Workspace):
    async def client(self, stack, address):
        self.assertTrue((self.root.parent.parent / ".studio-fixture").is_file())
        config = StdioServerParameters(
            command=sys.executable,
            args=["-B", "-P", "-m", "crossmail.server", "--me", address],
            cwd=self.home,
            env={
                "PYTHONPATH": str(SOURCE),
                "HOME": str(self.home),
                "TMPDIR": str(self.home),
                "CROSSMAIL_ROOT": str(self.root),
                "HERDR_ENV": "0",
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            },
        )
        stream = await stack.enter_async_context(stdio_client(config))
        client = await stack.enter_async_context(ClientSession(*stream))
        await client.initialize()

        async def call(tool, **params):
            result = await client.call_tool(tool, params)
            self.assertFalse(result.isError, str(result.content)[:500])
            return json.loads(result.content[0].text)

        return call

    def test_studio_with_three_independent_stdio_clients(self):
        asyncio.run(self.exchange())

    async def exchange(self):
        async with AsyncExitStack() as stack:
            people = {addr: await self.client(stack, addr) for addr in (A, B, C)}
            batch = self.send(action="separate", to=[A, B, C], body="Choose a fixture.\nOne idea per person.")

            async def answer(agent, text):
                call = people[agent]
                received = await call("receive", message_id=batch["stored"][agent])
                self.assertEqual(
                    (received["from"], received["state"], received["body"]),
                    (self.me, "pending", batch["body"]),
                )
                await call("update", message_id=received["id"], state="received")
                result = await call("respond", message_id=received["id"], body=text, request_id="proposal")
                self.assertTrue(result["stored"])
                return result["id"]

            answers = await asyncio.gather(
                answer(A, "A: Zürich"), answer(B, "B: private choice"), answer(C, "C: México")
            )
            view = self.restart()
            self.assertEqual((view["batches"][0]["answered"], view["sentCount"]), (3, 0))
            batch_view = self.api("compare", key=batch["key"])
            self.assertEqual([r["answers"][0]["id"] for r in batch_view["rows"]], answers)
            table = self.send(action="share", batch=batch["key"], quotes=[answers[0], answers[2]], target=C)
            for address, call in people.items():
                copy = await call("receive", message_id=table["stored"][address])
                self.assertIn("A: Zürich", copy["body"])
                self.assertIn("C: México", copy["body"])
                self.assertNotIn("private choice", copy["body"])
                self.assertEqual(copy["kind"], "question" if address == C else "message")
            reply = {
                "message_id": table["stored"][C],
                "body": "C: both examples",
                "request_id": "room-reply",
            }
            turn = await people[C]("respond", **reply)
            repeated = await people[C]("respond", **reply)
            self.assertEqual(turn["talk"], table["room"])
            self.assertEqual(repeated["turns_left"], turn["turns_left"])
            self.assertEqual(self.snap()["waitingCount"], 0)
            self.assertEqual([r["from"] for r in self.read(table["room"])], [self.me, C])
            self.send(action="say", room=table["room"], target=B, body="Any objections?")
            await people[B](
                "talk", action="say", talk=table["room"], body="No objections.", to=[A], request_id="accept"
            )
            self.send(action="close", room=table["room"], body="Use both examples.")
            restored = self.restart()
            self.assertEqual(restored["waitingCount"], 0)
            history = self.read(table["room"])
            self.assertEqual([row["from"] for row in history], [self.me, C, self.me, B, self.me])
            self.assertTrue(history[-1]["closing"])
            self.assertEqual((await people[B]("talk", action="show", talk=table["room"]))["state"], "closed")

            lane = "fixture-check"
            self.send(action="createLane", slug=lane)
            task = self.send(action="lane", room="lane:" + lane, body="Test both names", kind="dispatch")
            mid = task["stored"]["lane:" + lane]
            self.assertEqual(self.snap()["lanes"][0]["pending"], 1)
            await people[B](
                "lanes",
                action="take",
                lane=lane,
                expected_version=1,
                reason="Fixture test",
                request_id="take",
            )
            state = self.snap()["lanes"][0]
            self.assertEqual(state["owner"], B)
            await people[B](
                "lanes",
                action="claim",
                lane=lane,
                message_id=mid,
                expected_version=state["version"],
                reason="Checking",
                request_id="claim",
            )
            self.assertEqual(self.snap()["lanes"][0]["claimed"], 1)
            await people[B]("update", message_id=mid, state="completed", note="Both verified.")
            done = self.restart()
            self.assertFalse(done["incomplete"])
            self.assertEqual((done["lanes"][0]["pending"], done["lanes"][0]["claimed"]), (0, 0))
            self.assertEqual(self.read("lane:" + lane)[0]["receipts"][0]["state"], "completed")

            fixture = self.home / "Quarterly proof.png"
            fixture.write_bytes(b"sample")
            files = self.api("stageFiles", paths=[str(fixture)])
            sent = self.send(action="separate", to=[A, B], body="Review this image", files=files)
            for addr in [A, B]:
                card = await people[addr]("receive", message_id=sent["stored"][addr])
                self.assertEqual(len(card["refs"]), 1)
                path = Path(card["refs"][0])
                self.assertEqual(path.read_bytes(), b"sample")
                self.assertIn(path.as_posix(), card["body"])
                self.assertNotIn(fixture.as_posix(), card["body"])
                self.assertNotIn("sample", card["body"])
