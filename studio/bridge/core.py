"""Shared primitives. Only import Crossmail code shipped with Studio, never the chosen project."""

from __future__ import annotations

import functools
import hashlib
import json
import os
import stat
import subprocess
import sys
import unicodedata
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE if (HERE / "crossmail").is_dir() else HERE.parents[1] / "src"))
from crossmail import cli, lanes, policy, store as mail, talks  # noqa: E402 (bundle path must be selected first)

__all__ = ["cli", "lanes", "mail", "policy", "talks"]

# The CLI's ordinary send takes an unbounded lock. This private serial helper uses
# the same 5 s budget as the MCP and talk endpoints, including those two acquisitions.
mail.locked = functools.partial(mail.locked, timeout=5)
MAX_FILE = 2 * 1024 * 1024
MAX_SESSIONS = 40
MAX_LANES = 80
PROVIDERS = {
    "cc": "Claude Code",
    "codex": "Codex",
    "agy": "Antigravity",
    "studio": "Crossmail app",
    "devspace": "DevSpace",
    "opencode": "OpenCode",
    "chatgpt": "ChatGPT",
    "cursor": "Cursor",
}


class Problem(Exception):
    """A short, operator-facing message, never raw mailbox or process output."""


def check(condition, message="This action is unavailable. Refresh the workspace and try again."):
    if not condition:
        raise Problem(message)


def text(value, limit=240):
    if not isinstance(value, str):
        return ""
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    # Leave natural writing intact (joined emoji, Persian spelling, direction marks), but make control sequences,
    # directional overrides and invisible tag characters inert.
    readable = "".join(
        c if c in "\n\t\u200c\u200d\u200e\u200f" or unicodedata.category(c) not in ("Cc", "Cs", "Cf") else "�"
        for c in value[:limit]
    )
    return readable if limit > 500 else " ".join(readable.split())


def digest(*parts):
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


def exact(value):
    if not isinstance(value, str):
        raise TypeError("missing address")
    addr = mail.require_session_only(value, "session")
    if mail.uuid_prefix(addr):
        raise ValueError("short address")
    return addr


def short(addr):
    kind, sid = addr.split(":", 1)
    return f"{PROVIDERS.get(kind, kind)} {sid[-6:]}"


def file_ok(path, limit=MAX_FILE):
    return not path.is_symlink() and path.is_file() and path.stat().st_size <= limit


def safe_tree(root, path):
    """Refuse a symbolic-link hop, including a link inside the same workspace."""
    try:
        parts = path.relative_to(root).parts
        return not root.is_symlink() and root.resolve() == root and ".." not in parts and path.resolve() == path
    except (ValueError, OSError, RuntimeError):
        return False


def read_json(path, limit=MAX_FILE):
    if not file_ok(path, limit):
        raise ValueError("not a bounded regular file")
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise TypeError("object required")
    return data


def private_dir(directory):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    st = directory.lstat()
    check(
        stat.S_ISDIR(st.st_mode) and st.st_uid == os.geteuid() and not directory.is_symlink(),
        "Crossmail cannot open its local settings folder.",
    )
    if stat.S_IMODE(st.st_mode) & 0o077:
        directory.chmod(0o700)
    return directory


def state_file(path, default=None, *, limit=MAX_FILE):
    if not path.exists() and not path.is_symlink():
        return default
    try:
        return read_json(path, limit)
    except (OSError, ValueError, TypeError, RecursionError):
        raise Problem("Crossmail could not read its local settings. Check the file before retrying.") from None


class Store:
    """Operator data is local to this installation, separate from project mail."""

    def __init__(self, home):
        # AppKit can pass /var/... for a temporary home, even after resolving
        # aliases. Python normalizes that prefix to /private/var/... on macOS.
        self.home = private_dir(home).resolve(strict=True)
        identity = self.home / "identity.json"
        data = state_file(identity)
        if data is None:
            data = {"id": str(uuid.uuid4())}
            mail.atomic_json(identity, data)
        try:
            self.me = "studio:" + str(uuid.UUID(data["id"]))
        except (KeyError, TypeError, ValueError, AttributeError):
            raise Problem("Crossmail cannot load its identity. Restore the local identity file.") from None

    def bind(self, root):
        # A replacement directory at the same path must never inherit pending sends,
        # names or drafts. A volume can get a different device number after remount.
        self.project = private_dir(self.home / digest(str(root), str(root.stat().st_ino)))
        # Older builds measured compact JSON before writing indented settings.
        # Allow those workspaces to reopen so the operator can remove drafts.
        self.prefs = state_file(self.project / "settings.json", {}, limit=2 * MAX_FILE)
        check(
            isinstance(self.prefs.get("server", ""), str)
            and isinstance(self.prefs.get("localNames", False), bool)
            and isinstance(self.prefs.get("codexProfile", ""), str)
            and (not self.prefs.get("codexProfile") or Path(self.prefs["codexProfile"]).is_absolute())
            and all(isinstance(self.prefs.get(field, {}), dict) for field in ("labels", "drafts", "seen"))
            and isinstance(self.prefs.get("dismissed", []), list)
            and all(isinstance(key, str) for key in self.prefs.get("dismissed", []))
            and all(
                isinstance(value, dict)
                and type(value.get("look", 0)) is int
                and 0 <= value.get("look", 0) <= 3
                and all(isinstance(value.get(key, ""), str) for key in ("alias", "name", "folder"))
                for value in self.prefs.get("labels", {}).values()
            ),
            "Crossmail could not read the workspace preferences. Check your local settings.",
        )
        self.outbox = private_dir(self.project / "sends")

    def save(self, **updates):
        new = self.prefs | updates
        # Match atomic_json including indentation and its final newline.
        size = len(json.dumps(new, ensure_ascii=False, indent=1).encode()) + 1
        path = self.project / "settings.json"
        check(
            size <= MAX_FILE or (path.is_file() and size <= path.stat().st_size <= 2 * MAX_FILE),
            "Local settings are full. Remove an unused draft and try again.",
        )
        mail.atomic_json(path, new)
        self.prefs = new

    def remember(self, project, root, picked=False):
        mail.atomic_json(
            self.home / "last.json",
            {"project": str(project), "root": str(root), "inode": root.stat().st_ino, "picked": picked},
        )


def git_root(folder):
    """Git common directory is shared by linked worktrees. Never import or run project code."""
    result = subprocess.run(
        [
            "/usr/bin/git",
            "-C",
            str(folder),
            "rev-parse",
            "--is-bare-repository",
            "--path-format=absolute",
            "--git-common-dir",
        ],
        env={
            "HOME": str(Path.home()),
            "PATH": "/usr/bin:/bin",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_OPTIONAL_LOCKS": "0",
        },
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    bare, _, raw = result.stdout.strip().partition("\n")
    common = Path(raw)
    if result.returncode or bare != "false" or not common.is_absolute() or common.name != ".git":
        return None
    return common.resolve().parent


def resolve_project(path, mailbox=False):
    folder = Path(path).expanduser().resolve()
    check(folder.is_dir(), "This folder is unavailable. Reconnect the drive or choose another project.")
    if mailbox or (folder.name == "mail" and folder.parent.name == ".agents"):
        root = folder
        project = folder.parent.parent if folder.parent.name == ".agents" else folder
    else:
        project = folder if (folder / ".agents" / "mail").is_dir() else git_root(folder) or folder
        root = project / ".agents" / "mail"
    check(
        root.is_dir() and safe_tree(project, root),
        "No Crossmail inbox here. Choose a project that has mail, or select its mailbox folder.",
    )
    return project, root


def checked_string(val, limit=32000):
    check(
        isinstance(val, str) and val.strip() and len(val) <= limit and "\x00" not in val,
        "Enter a shorter, non-empty message.",
    )
    return val
