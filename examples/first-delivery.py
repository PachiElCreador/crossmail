"""Private smoke test of the local CLI. No hooks, model, or live session required."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    with TemporaryDirectory(prefix="crossmail-demo-") as tmp:
        env = dict(os.environ, CROSSMAIL_ROOT=str(Path(tmp).resolve()), HERDR_ENV="0")

        def mail(*args):
            return subprocess.run(
                [sys.executable, "-m", "crossmail.cli", *args], env=env, check=True, capture_output=True, text=True
            ).stdout

        sender = "cc:11111111-1111-4111-8111-111111111111"
        reader = "codex:22222222-2222-4222-8222-222222222222"
        mid = "export-review"
        send = (
            "send",
            "--from",
            sender,
            "--to",
            reader,
            "--id",
            mid,
            "--subject",
            "Check the CSV export",
            "--body",
            "Does it preserve commas?",
            "--kind",
            "dispatch",
            "--requires-ack",
        )
        mail(*send)
        mail(*send)  # Retry the same message before looking at the inbox.
        inbox = json.loads(mail("inbox", "--me", reader, "--json"))
        if [row["id"] for row in inbox] != [mid]:
            raise RuntimeError("Expected exactly one pending request")
        print("Claude Code  →  Codex    Check the CSV export    [pending]")
        for state, note in (("received", ""), ("accepted", ""), ("completed", "Quoted fields pass.")):
            mail("ack", mid, "--me", reader, "--state", state, "--note", note)
            status = json.loads(mail("status", "--to", sender, "--json"))
            if not any(r["id"] == mid and r["state"] == state for r in status["acks_received"]):
                raise RuntimeError(f"Missing sender receipt for {state}")
            print(f"Codex        →  Claude   {note:<23} [{state}]")
    print("One request, one retry, one copy. Temporary mailbox removed.")


if __name__ == "__main__":
    main()
