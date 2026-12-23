#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
TMP="$(mktemp -d "${STUDIO_QA_TMP:-${TMPDIR:-/tmp}}/studio-native.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
export STUDIO_CHECK_OUTPUT="${OUT:-$PWD/.build/checks}"
export STUDIO_CHECK_HOME="$TMP/sandbox/settings"
unset STUDIO_CHECK_RESTART STUDIO_CHECK_EMPTY STUDIO_CHECK_DAMAGED
if [[ "${STUDIO_QA_READY:-}" != 1 ]]; then ./script/build_and_run.sh --qa; fi
app=".build/Crossmail Local Check.app/Contents/MacOS/CrossmailStudio"
"${STUDIO_PYTHON:-../.venv/bin/python}" -B tests/fixture.py "$TMP/sandbox" >"$TMP/fixture.json"
"${STUDIO_PYTHON:-../.venv/bin/python}" -B - "$app" "$TMP" <<'PY'
import os, json, subprocess, sys
from pathlib import Path
app, tmp = sys.argv[1:]
subprocess.run([app], check=True, env=os.environ | {"STUDIO_CHECK_EMPTY":"1","STUDIO_CHECK_HOME":tmp+"/empty"}, timeout=70)
broken = Path(tmp) / "damaged"
broken.mkdir()
(broken / "preferences.json").write_text("{")
subprocess.run([app], check=True, env=os.environ | {"STUDIO_CHECK_EMPTY":"1","STUDIO_CHECK_DAMAGED":"1",
    "STUDIO_CHECK_HOME":str(broken)}, timeout=70)
assert json.loads((broken / "preferences.json").read_text())["reviewAll"] is False
subprocess.run([app], check=True, timeout=110)
settings=next(Path(os.environ["STUDIO_CHECK_HOME"]).glob("*/settings.json"))
preferences = settings.parent.parent / "preferences.json"
assert json.loads(preferences.read_text()) == {"theme":"apricot","size":"large","reduceMotion":False,
    "enterSends":True,"reviewAll":True,"quietDelivery":False}
assert any(d["body"] == "Last draft ☕" for d in json.loads(settings.read_text())["drafts"].values())
subprocess.run([app], check=True, env=os.environ | {"STUDIO_CHECK_RESTART":"1"}, timeout=70)
assert json.loads(preferences.read_text())["theme"] == "original"
assert json.loads(preferences.read_text())["reviewAll"] is False
assert any(d["body"] == "Still editing offline" for d in json.loads(settings.read_text())["drafts"].values())
print("Quit, last draft and restart checks passed.")
PY
