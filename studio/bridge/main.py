"""Newline-delimited JSON over inherited private pipes. No socket, network port, or project imports."""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from core import Problem
from service import Service


def run():
    os.umask(0o077)
    home = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "Library/Application Support/Crossmail"
    offline = "--offline" in sys.argv
    if offline:
        # Fixture runners override HOME but may still inherit a developer's active profiles.
        for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "CROSSMAIL_HERDR_BIN"):
            os.environ.pop(name, None)
    service = None
    for line in sys.stdin.buffer:
        try:
            if len(line) > 1024 * 1024:
                raise Problem("This request is too large. Try a shorter message.")
            request = json.loads(line)
            # Startup failures must travel over the same pipe as action failures.
            # Retry on the next request if the operator repairs the identity.
            if service is None:
                try:
                    service = Service(home, observe=not offline)
                except (Problem, OSError):
                    raise Problem(
                        "Crossmail cannot load its identity. Check local settings permissions or restore the identity file."
                    ) from None
            result = service.handle(request["op"], request.get("data", {}))
            response = {"ok": True, "result": result}
        except Problem as error:
            response = {"ok": False, "error": str(error)}
        except Exception as error:  # noqa: BLE001 - the pipe must survive unexpected local errors
            print("Crossmail action failed:", type(error).__name__, file=sys.stderr)
            response = {
                "ok": False,
                "error": "Crossmail could not complete this action. Refresh and check the workspace.",
            }
        try:
            data = json.dumps(response, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
            if len(data) > 12 * 1024 * 1024:
                raise ValueError("response too large")
        except (TypeError, ValueError):
            data = json.dumps({"ok": False, "error": "This view exceeds local limits. Select fewer sessions."})
        print(data, flush=True)


if __name__ == "__main__":
    run()
