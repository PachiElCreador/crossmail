"""Run the Swift pipe client without AppKit windows, application settings or real mail."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


NATIVE = Path(__file__).resolve().parents[1] / "native"
DRIVER = """
import Foundation
import Darwin

signal(SIGPIPE, SIG_IGN)
let mailbox = LocalMailbox(home: URL(fileURLWithPath: CommandLine.arguments[1]))
func request(_ op: String) async -> Bool {
    await withCheckedContinuation { reply in
        mailbox.handle(op, data: [:]) { reply.resume(returning: $0["ok"] as? Bool == true) }
    }
}
Task { @MainActor in
    guard await request("restore") else { exit(1) }
    #if STUDIO_QA
        guard await mailbox.stallCheckHelper() else { exit(2) }
        var responsive = false
        DispatchQueue.main.asyncAfter(deadline: .now() + .milliseconds(100)) { responsive = true }
        guard !(await request("refresh")), responsive else { exit(3) }
        guard await request("restore") else { exit(4) }
    #endif
    mailbox.finish { exit(0) }
}
CFRunLoopRun()
"""

HELPER = """
import fcntl, json, os, signal, sys, time
from pathlib import Path

home = Path(sys.argv[1])
qa = "--offline" in sys.argv
names = ["CODEX_HOME", "CLAUDE_CONFIG_DIR", "CROSSMAIL_HERDR_BIN", "CROSSMAIL_ROOT"]
paths = {k: os.environ[k] for k in names if k in os.environ}
expected = {} if qa else json.loads((home / "expected").read_text())
writer = (home / "writer").open("a")
first = not (home / "started").exists()
if first and qa:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
try:
    fcntl.flock(writer, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    (home / "overlap").touch()
(home / "started").touch()
for line in sys.stdin:
    print(json.dumps({"ok": paths == expected and not (home / "overlap").exists()}), flush=True)
    if first and qa:
        # Keep the original writer alive despite EOF and SIGTERM until the replacement probes it.
        until = time.monotonic() + 5
        while not (home / "overlap").exists() and time.monotonic() < until:
            time.sleep(0.01)
        (home / "gave-up").touch()
        break
"""


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "requires macOS with Swift")
class NativeHelperTests(unittest.TestCase):
    def test_reconnect_and_helper_environment(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "StudioPython").symlink_to(sys.executable)
            (root / "bridge").mkdir()
            (root / "bridge/main.py").write_text(HELPER)
            (root / "main.swift").write_text(DRIVER)
            driver = root / "test-client"
            paths = {key: str(root / key) for key in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "CROSSMAIL_HERDR_BIN")}
            for qa in (True, False):
                subprocess.run(
                    [
                        "swiftc",
                        "-swift-version",
                        "5",
                        "-module-cache-path",
                        root / "cache",
                        *(["-D", "STUDIO_QA"] if qa else []),
                        NATIVE / "Attachments.swift",
                        NATIVE / "Bridge.swift",
                        root / "main.swift",
                        "-o",
                        driver,
                    ],
                    check=True,
                    timeout=120,
                )
                for mode in ["isolated"] if qa else ["absolute", "relative"]:
                    home = root / mode
                    home.mkdir()
                    (home / "expected").write_text(json.dumps(paths if mode == "absolute" else {}))
                    overrides = paths if mode != "relative" else dict.fromkeys(paths, "relative")
                    result = subprocess.run(
                        [driver, home], env={"CROSSMAIL_ROOT": str(root / "forbidden"), **overrides}, timeout=12
                    )
                    self.assertFalse((home / "overlap").exists(), "two helpers held the same workspace")
                    self.assertFalse((home / "gave-up").exists(), "reconnect waited for a stuck helper to quit")
                    self.assertEqual(result.returncode, 0, mode)
