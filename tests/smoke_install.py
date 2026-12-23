#!/usr/bin/env python3
"""Install a pinned Git commit in a disposable HOME; no live MCP/config or provider access."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    checkout = Path(__file__).resolve().parents[1]
    prefix = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "--show-prefix"], text=True).strip()
    revision = subprocess.check_output(
        ["git", "-C", str(checkout), "rev-parse", args.ref + "^{commit}"], text=True
    ).strip()
    common = Path(
        subprocess.check_output(
            ["git", "-C", str(checkout), "rev-parse", "--path-format=absolute", "--git-common-dir"], text=True
        ).strip()
    )
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    env = dict(
        os.environ,
        HOME=str(out / "home"),
        UV_TOOL_DIR=str(out / "tools"),
        UV_TOOL_BIN_DIR=str(out / "bin"),
        UV_CACHE_DIR=str(out / "cache"),
        UV_PYTHON_DOWNLOADS="never",
        HERDR_ENV="0",
    )
    for key in ("CROSSMAIL_ROOT", "PYTHONPATH", "CLAUDE_JOB_DIR", "CLAUDE_CODE_SESSION_ID", "UV_PUBLISH_TOKEN"):
        env.pop(key, None)
    (out / "home").mkdir(exist_ok=True)
    uv = shutil.which("uv")
    if not uv:
        raise RuntimeError("uv is required")
    url = "git+" + common.parent.as_uri() + "@" + revision + (f"#subdirectory={prefix.rstrip('/')}" if prefix else "")
    command = [uv, "tool", "install", "--force", "--python", sys.executable, url]
    with (out / "install.log").open("w") as log:
        subprocess.run(command, env=env, cwd=out, check=True, timeout=600, stdout=log, stderr=subprocess.STDOUT)
    python = out / "tools/crossmail/bin/python"
    query = """import importlib.metadata as m, json, pathlib, crossmail
p=pathlib.Path(crossmail.__file__).parent
print(json.dumps({'package':str(p),'version':m.version('crossmail'),
 'direct_url':json.loads(m.distribution('crossmail').read_text('direct_url.json'))}))
"""
    installed = json.loads(subprocess.check_output([str(python), "-c", query], env=env, cwd=out, text=True))
    package = Path(installed["package"])
    if not package.is_relative_to(out / "tools"):
        raise AssertionError("Package resolved outside disposable tool directory")
    if installed["direct_url"]["vcs_info"]["commit_id"] != revision:
        raise AssertionError("Installed commit does not match requested commit")
    hashes = {}
    for file in sorted(package.glob("*.py")):
        expected = subprocess.check_output(
            ["git", "-C", str(checkout), "show", f"{revision}:{prefix}src/crossmail/{file.name}"]
        )
        if file.read_bytes() != expected:
            raise AssertionError("Installed file differs from commit: " + file.name)
        hashes[file.name] = hashlib.sha256(expected).hexdigest()
    commands = ("crossmail", "crossmail-mcp", "crossmail-view", "crossmail-channel")
    for name in commands:
        subprocess.run(
            [str(out / "bin" / name), "--help"],
            env=env,
            cwd=out,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            check=True,
            timeout=20,
        )
    for name in ("crossmail-claude-hook", "crossmail-codex-hook", "crossmail-agy-hook"):
        result = subprocess.run(
            [str(out / "bin" / name)],
            input="{}",
            env=env,
            cwd=out,
            capture_output=True,
            text=True,
            check=True,
            timeout=20,
        )
        if json.loads(result.stdout) != {}:
            raise AssertionError("Empty synthetic hook emitted unexpected context: " + name)
    for name in ("claude-mail-passive.settings.json", "codex-mail-passive.hooks.json", "agy-mail-passive.hooks.json"):
        json.loads((package / "integrations" / name).read_text())
    report = {
        "source_commit": revision,
        "installed": installed,
        "hashes": hashes,
        "entrypoints": list(commands) + ["crossmail-claude-hook", "crossmail-codex-hook", "crossmail-agy-hook"],
        "installed_python": str(python),
        "scope": "isolated install; no live session or real mail",
    }
    (out / "receipt.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"receipt": str(out / "receipt.json"), "package": str(package), "python": str(python)}))


if __name__ == "__main__":
    main()
