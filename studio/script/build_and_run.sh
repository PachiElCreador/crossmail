#!/bin/bash
# Build a local, ad hoc signed app. No install, project choice or send during a build.
set -euo pipefail
cd "$(dirname "$0")/.."
mode="${1:---run}"
case "$mode" in
  --build|--run|--verify|--qa) ;;
  *) printf '%s\n' "Usage: ./script/build_and_run.sh [--build|--run|--verify|--qa]" >&2; exit 2;;
esac
if [[ "$(uname -sm)" != "Darwin arm64" ]]; then
  echo "This local bundle targets Apple silicon on macOS." >&2
  exit 1
fi
export CLANG_MODULE_CACHE_PATH="$PWD/.build/ModuleCache"
mkdir -p .build/{bin,ModuleCache,Studio.iconset}
python="${STUDIO_PYTHON:-../.venv/bin/python}"
if [[ ! -x "$python" ]]; then
  echo "Run uv sync --frozen --managed-python --python 3.13 in the parent project first." >&2
  exit 1
fi
product='Crossmail'
features=()
if [[ "$mode" == --qa ]]; then
  product='Crossmail Local Check'
  features=(-D STUDIO_QA)
fi
if [[ "${STUDIO_WEB_READY:-}" != 1 || ! -e .build/web/desktop.html ]]; then
  pnpm desktop
fi
if [[ ! -e .build/Studio.icns || script/icon.swift -nt .build/Studio.icns ]]; then
  xcrun swiftc -swift-version 5 -module-cache-path "$CLANG_MODULE_CACHE_PATH" script/icon.swift -o .build/bin/icon
  .build/bin/icon .build/Studio.iconset
  iconutil -c icns .build/Studio.iconset -o .build/Studio.icns
fi
app="$PWD/.build/$product.app"
if [[ -d "$app" ]]; then
  if pgrep -f "^$app/Contents/MacOS/CrossmailStudio" >/dev/null; then
    echo "Close the development copy of $product first." >&2
    exit 1
  fi
fi
stage="$(mktemp -d "$PWD/.build/stage.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
building="$stage/$product.app"
"$python" -B script/stage.py "$building" "$mode"
xcrun swiftc -swift-version 5 -O -target arm64-apple-macosx14.0 -module-cache-path "$CLANG_MODULE_CACHE_PATH" \
  -framework AppKit -framework WebKit -framework Quartz ${features[@]+"${features[@]}"} native/*.swift -o "$building/Contents/MacOS/CrossmailStudio"
codesign --force --sign - --identifier local.crossmail.python "$building/Contents/MacOS/StudioPython"
codesign --force --sign - "$building"
codesign --verify --strict --deep "$building"
"$building/Contents/MacOS/StudioPython" -I -S -B - <<'PY'
import fcntl, hashlib, json, sys, sysconfig
from pathlib import Path
home = Path(sys.executable).parent.parent
assert Path(sys.prefix) == home
for key in ("prefix", "exec_prefix", "LIBDIR", "BINDIR"):
    assert Path(sysconfig.get_config_var(key)).is_relative_to(home), key
PY
"$building/Contents/MacOS/StudioPython" -I -S -B -u "$building/Contents/Resources/bridge/main.py" "$stage/test-settings" --offline \
  <<< '{"op":"restore"}' | grep -Fq '"result":null'
if [[ -d "$app" ]]; then mv "$app" "$stage/previous.app"; fi
mv "$building" "$app"
echo "Built $app"
if [[ "$mode" == --run ]]; then
  /usr/bin/open -n "$app"
elif [[ "$mode" == --verify ]]; then
  # Test delivery of the first WKWebView request through Launch Services. A
  # running PID alone cannot distinguish a healthy window from a blocked drive.
  log="$(mktemp "${TMPDIR:-/tmp}/check-launch.XXXXXX")"
  /usr/bin/open -n --env CROSSMAIL_STUDIO_METRICS=1 --stdout "$log" "$app"
  for i in {1..300}; do
    if grep -q '^studio restore ' "$log"; then
      head -1 "$log"
      grep -q '^studio restore ok ' "$log"
      unlink "$log"
      exit 0
    fi
    sleep 0.1
  done
  echo 'The first workspace request did not complete. Check the window and drive permissions.' >&2
  exit 1
fi
