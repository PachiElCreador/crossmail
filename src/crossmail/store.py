"""The mailbox: message files, addresses, states and the lock. Everything else is built on this module.

One mailbox per repository, shared by its worktrees (or CROSSMAIL_ROOT). A message is one JSON file that moves
from inbox/ to done/. Addresses are harness:session-id; claude is an alias of cc. This is a local, same-user
mailbox, not an authentication service.
"""

from contextlib import contextmanager
from datetime import datetime
import fcntl
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


ALIASES = {"claude": "cc"}
STATES = ("received", "accepted", "rejected", "completed")
TERMINAL = {"rejected", "completed"}
BODY_LIMIT = 32000  # characters
SESSION_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


def address(value):
    if not re.fullmatch(r"[a-z][a-z0-9_-]*:[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
        raise ValueError("address must be harness:session-id (no path separators)")
    harness, sid = value.split(":", 1)
    return f"{ALIASES.get(harness, harness)}:{sid}"


def is_lane_address(value):
    return address(value).startswith("lane:")


def require_session_only(value, label="address"):
    canonical = address(value)
    if canonical.startswith("lane:"):
        raise ValueError(f"{label} must be a session address, never a lane: {canonical}")
    return canonical


def message_id(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", value):
        raise ValueError("invalid message id")
    return value


def uuid_prefix(addr):
    """Recognize UUID-shaped abbreviations, leaving opaque harness IDs alone."""
    sid = address(addr).split(":", 1)[1]
    return (
        len(sid) >= 8
        and bool(re.fullmatch(r"[0-9a-fA-F-]+", sid))
        and not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", sid)
    )


@lru_cache(maxsize=1)
def root():
    override = os.environ.get("CROSSMAIL_ROOT")
    if override:
        path = Path(override).expanduser()
        if not path.is_absolute():
            raise ValueError("CROSSMAIL_ROOT must be absolute (or start with ~/)")
        return path.resolve()
    # Installed code is outside the repo. Cwd selects the project; its common
    # Git directory keeps linked worktrees on the existing main-tree mailbox.
    result = subprocess.run(
        [
            "git",
            "-C",
            str(Path.cwd()),
            "rev-parse",
            "--is-bare-repository",
            "--path-format=absolute",
            "--git-common-dir",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode:
        raise ValueError("cannot locate repository mailbox; set CROSSMAIL_ROOT explicitly")
    bare, separator, location = result.stdout.strip().partition("\n")
    common = Path(location).resolve()
    if not separator or bare != "false" or common.name != ".git":
        raise ValueError("bare or separate Git directories need an absolute CROSSMAIL_ROOT")
    return common.parent / ".agents" / "mail"


@contextmanager
def locked(timeout=None):
    base = root()
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    # All operations use the same lock. A killed process releases flock; writes
    # publish only complete JSON. This assumes a local filesystem with flock.
    lock = os.open(base / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock, "w") as handle:
        if timeout is None:
            fcntl.flock(handle, fcntl.LOCK_EX)
        else:
            if timeout <= 0:
                raise ValueError("lock timeout must be positive")
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("mailbox busy; retry after checking delivery state")
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    time.sleep(min(0.05, remaining))
        yield


def box(addr, sub):
    return root() / address(addr).replace(":", "_") / sub


def boxes(addr, sub):
    canonical = address(addr)
    paths = [box(canonical, sub)]
    harness, sid = canonical.split(":", 1)
    # Read legacy aliases without silently deleting or migrating old mail.
    paths += [root() / f"{alias}_{sid}" / sub for alias, target in ALIASES.items() if target == harness]
    return paths


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".mail-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=1)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        Path(temporary).unlink(missing_ok=True)


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def envelope(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("envelope must be an object")
    for key in ("id", "from", "to", "subject", "body"):
        if not isinstance(data.get(key), str):
            raise ValueError(f"missing/string field: {key}")
    message_id(data["id"])
    if path.stem != data["id"]:
        raise ValueError("message id differs from filename")
    data["from"], data["to"] = address(data["from"]), address(data["to"])
    receipt = data.get("ack")
    if receipt is not None:
        if not isinstance(receipt, dict) or receipt.get("state", "received") not in STATES:
            raise ValueError("invalid receipt")
    return data


def state(data):
    return (data.get("ack") or {}).get("state", "received" if data.get("ack") else "pending")


def needs_attention(data):
    """Receipt confirms delivery; actionable work remains open until terminal."""
    current = state(data)
    return current == "pending" or (
        current not in TERMINAL
        and (data.get("requires_ack") or data.get("kind") in ("dispatch", "question", "correction"))
    )


def collect(addr, subs=("inbox", "done")):
    """Return valid mail plus explicit errors; one damaged file hides no others."""
    found, errors = {}, []
    for sub in subs:
        for directory in reversed(boxes(addr, sub)):
            for path in sorted(directory.glob("*.json")):
                try:
                    data = envelope(path)
                    if data["to"] != address(addr):
                        raise ValueError("recipient differs from mailbox")
                    # done is the commit point if a crash leaves an inbox copy.
                    found[data["id"]] = data
                except (OSError, ValueError, TypeError) as error:
                    errors.append(f"{path}: {error}")
    return sorted(found.values(), key=lambda item: item["id"]), errors


def locate(addr, mid):
    message_id(mid)
    # A malformed candidate is an error, never silently treated as nonexistent.
    for sub in ("done", "inbox"):
        for directory in boxes(addr, sub):
            path = directory / f"{mid}.json"
            if path.exists():
                data = envelope(path)
                if data["to"] != address(addr):
                    raise ValueError("recipient differs from mailbox")
                return data
    raise ValueError(f"message does not exist in recipient mailbox: {mid}")


def remember_sent(data, receipt_only=False):
    """Keep the sender's own dispatch evidence; recipient receipts update only its state."""
    path = box(data["from"], "sent") / f"{data['id']}.json"
    saved = {k: v for k, v in data.items() if k != "nudge_attempts"}
    if path.exists():
        original = envelope(path)
        fields = (
            "id",
            "from",
            "to",
            "kind",
            "subject",
            "body",
            "thread",
            "refs",
            "requires_ack",
            "in_reply_to",
            "meta",
        )
        if receipt_only:
            fields = ("id", "from", "to")
        if any(original.get(k) != saved.get(k) for k in fields):
            raise ValueError("sent copy differs from canonical message; inspect before retry")
        saved = original
        for key in ("ack", "receipt_history"):
            if key in data:
                saved[key] = data[key]
    atomic_json(path, saved)


def cli_command(*args):
    """Child operations use this installed version, never a copy in the current folder."""
    return [sys.executable, "-P", "-m", "crossmail.cli", *args]


def log_hook_error(error, payload):
    """The visible warning cannot say why; this private line can. Callers never put message text in an error."""
    payload = payload if isinstance(payload, dict) else {}
    try:
        path = root() / ".hook-errors.log"
        if path.is_symlink():
            return
        if path.exists() and path.stat().st_size > 262144:
            os.replace(path, path.with_suffix(".log.1"))
        with os.fdopen(
            os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600), "a", encoding="utf-8"
        ) as stream:
            stream.write(
                json.dumps(
                    {
                        "ts": now(),
                        "error": type(error).__name__,
                        "detail": str(error)[:300],
                        "event": payload.get("hook_event_name"),
                        "session": payload.get("session_id"),
                    }
                )
                + "\n"
            )
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        pass  # diagnostics never block a prompt
