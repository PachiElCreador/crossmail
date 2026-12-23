"""Optional, project-scoped display metadata. Never infer routing, activity or delivery from a name."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from core import PROVIDERS, check, policy, text

# Provider stores are implementation details. Limit both discovery and resource use.
WINDOW = 14 * 86400
RECENT = 30
BLOCK = 64 * 1024
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
TITLES = {"custom-title": "customTitle", "agent-name": "agentName", "ai-title": "aiTitle"}
TITLE_PREFIXES = tuple(b'{"type":"' + t.encode() + b'"' for t in TITLES)


def regular(path):
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except FileNotFoundError:
        return False


def rows(path, table, query, args):
    """No migrations, plugin loading, journal setup or schema-defined views."""
    if not regular(path):
        return
    wal = path.with_name(path.name + "-wal")
    shm = path.with_name(path.name + "-shm")
    mode = "?mode=ro"
    if not wal.exists() and not shm.exists():
        # A detached WAL-mode database would otherwise acquire new sidecars.
        mode += "&immutable=1"
    elif not (regular(wal) and regular(shm)):
        raise OSError("Incomplete database")
    deadline = time.monotonic() + 1.5
    with closing(sqlite3.connect(path.as_uri() + mode, uri=True, timeout=0.05)) as db:
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 8 * 1024 * 1024)
        db.execute("PRAGMA query_only = ON")
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("PRAGMA temp_store = MEMORY")
        if not db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name=? AND sql LIKE 'CREATE TABLE%'",
            (table,),
        ).fetchone():
            raise ValueError("Unknown database layout")
        yield from db.execute(query, args)


def restrict(column, provider, selected):
    if selected is None:
        return "", ()
    ids = tuple(a.partition(":")[2] for a in selected if a.startswith(provider + ":"))
    return f" AND {column} IN ({','.join('?' for _ in ids)})", ids


def codex(project, folder, selected):
    # 'title' may contain a complete first prompt. Only select the display name,
    # never a preview, transcript path, prompt, token count or account field.
    condition, ids = restrict("id", "codex", selected)
    yield from rows(
        folder / "state_5.sqlite",
        "threads",
        """SELECT id, substr(name,1,160), updated_at FROM threads
           WHERE cwd=? AND archived=0 AND source IN ('cli','vscode','appServer','app_server')
           AND agent_role IS NULL"""
        + condition
        + " ORDER BY updated_at DESC LIMIT 2000",
        (str(project), *ids),
    )


def antigravity(project, folder, selected):
    condition, ids = restrict("conversation_id", "agy", selected)
    for sid, title, modified, workspaces in rows(
        folder / "conversation_summaries.db",
        "conversation_summaries",
        """SELECT conversation_id, substr(title,1,160), last_modified_time, workspace_uris
           FROM conversation_summaries WHERE coalesce(parent_conversation_id,'')=''
           AND coalesce(nesting_depth,0)=0 AND title<>'' AND length(workspace_uris)<=8192"""
        + condition
        + " ORDER BY last_modified_time DESC LIMIT 2000",
        ids,
    ):
        try:
            places = json.loads(workspaces)
            if isinstance(places, list) and project.as_uri() in places:
                yield sid, title, datetime.fromisoformat(modified).timestamp()
        except (ValueError, TypeError, OverflowError, RecursionError):
            continue


def claude_title(path, project):
    # Claude stores renames alongside messages. Inspect only bounded bookends
    # and require a matching, top-level cwd record, not just its lossy folder slug.
    sid = path.stem
    tags = {}
    verified = False
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode):
            return ""
        head = file.read(BLOCK)
        chunks = [head]
        if info.st_size > BLOCK:
            file.seek(max(0, info.st_size - BLOCK))
            chunks.append(file.read(BLOCK).partition(b"\n")[2])
        for chunk in chunks:
            for line in chunk.splitlines():
                if not line.startswith(TITLE_PREFIXES) and (verified or b'"cwd":' not in line):
                    continue
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(row, dict) or row.get("sessionId") != sid or row.get("isSidechain"):
                    continue
                if row.get("cwd") == str(project):
                    verified = True
                kind = row.get("type")
                if isinstance(kind, str) and kind in TITLES:
                    value = text(row.get(TITLES[kind]), 160)
                    if value:
                        tags[kind] = value
    return next((tags[t] for t in TITLES if t in tags), "") if verified else ""


def transcript_path(path):
    # Some Macs move history to a second disk with one link per transcript.
    # Only allow same-user mirrors preserving the complete projects/slug/UUID path.
    if not path.is_symlink():
        return path
    target = path.resolve(strict=True)
    if (
        target.parts[-3:] != path.parts[-3:]
        or target.stat().st_uid != os.geteuid()
        or path.lstat().st_uid != os.geteuid()
    ):
        return None
    return target


def claude(project, folder, known, discover):
    base = folder / "projects" / re.sub("[^a-zA-Z0-9]", "-", str(project))
    if not base.is_dir() or base.is_symlink() or base.parent.is_symlink():
        return
    # Use a path from a known address only after strict UUID validation.
    ids = {a[3:] for a in known if a.startswith("cc:") and UUID.fullmatch(a[3:])}
    candidates = []
    paths = base.glob("*.jsonl") if discover else (base / (sid + ".jsonl") for sid in ids)
    for path in paths:
        if not UUID.fullmatch(path.stem):
            continue
        try:
            candidates.append((path.stat().st_mtime, path))
        except OSError:
            continue
    # Resolve links and open files only for the short list.
    candidates.sort(key=lambda x: (x[1].stem not in ids, -x[0]))
    for modified, path in candidates[: 2 * RECENT + min(len(ids), 80)]:
        try:
            target = transcript_path(path)
            if target and regular(target) and (label := claude_title(target, project)):
                yield path.stem, label, modified
        except (OSError, RuntimeError):
            continue


def profile_directory(path):
    """The host supplies this folder only after a native user choice."""
    folder = Path(path).resolve()
    check(
        folder.is_dir() and regular(folder / "state_5.sqlite"),
        "Choose a Codex profile folder that contains its session index.",
    )
    return str(folder)


def profile_root(variable, default):
    path = Path(os.environ.get(variable, ""))
    return path if path.is_absolute() else Path.home() / default


class Directory:
    def __init__(self, enabled=False, profile=""):
        self.enabled = enabled is True
        self.profile = profile if self.enabled else ""
        self.entries = {}
        self.recent = set()
        self.issues = []

        self.turns = {}

    def finished(self, project, addr):
        """Only inspect an opted-in, project-verified Claude session which Herdr considers busy."""
        if not self.enabled or not addr.startswith("cc:") or addr not in self.entries:
            return False
        sid = addr[3:]
        if not UUID.fullmatch(sid):
            return False
        try:
            # A mailbox may describe arbitrary external files. Derive the path
            # independently from the local profile instead of trusting those hints.
            base = profile_root("CLAUDE_CONFIG_DIR", ".claude").resolve() / "projects"
            base = base / re.sub("[^a-zA-Z0-9]", "-", str(project))
            if base.is_symlink() or base.parent.is_symlink():
                return False
            path = transcript_path(base / (sid + ".jsonl"))
            if not path or not regular(path):
                return False
            st = path.lstat()
            version = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
            cached = self.turns.get(addr)
            if cached and cached[0] == version:
                return cached[1]
            if not cached or cached[0][:2] != version[:2]:
                if not claude_title(path, project):
                    return False
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or not os.path.samestat(st, info):
                    return False
                size = 4 * BLOCK
                stream.seek(max(0, info.st_size - size))
                lines = stream.read(size).splitlines()
                if info.st_size > size:
                    lines = lines[1:]
                done = policy.turn_ended(reversed(lines))
            self.turns[addr] = (version, done)
            return done
        except (OSError, RuntimeError, ValueError, TypeError):
            return False

    def options(self):
        return {"enabled": self.enabled, "profile": self.profile, "issues": self.issues}

    def read(self, project, known, *, discover=True):
        """Once per explicit refresh, workspace selection or restart. Never a polling source."""
        self.entries, self.recent, self.issues = {}, set(), []
        if not self.enabled:
            return
        home = Path.home()
        sources = [
            ("codex", codex, Path(self.profile) if self.profile else profile_root("CODEX_HOME", ".codex")),
            ("cc", claude, profile_root("CLAUDE_CONFIG_DIR", ".claude")),
            ("agy", antigravity, home / ".gemini/antigravity-cli"),
            ("agy", antigravity, home / ".gemini/antigravity"),
        ]
        now = time.time()
        for kind, fetch, folder in sources:
            if not discover and not any(a.startswith(kind + ":") for a in known):
                continue
            try:
                folder = folder.resolve()
                if kind == "codex" and self.profile and not regular(folder / "state_5.sqlite"):
                    raise OSError("Unavailable profile")
                records = (
                    claude(project, folder, known, discover)
                    if kind == "cc"
                    else fetch(project, folder, None if discover else known)
                )
                for sid, title, stamp in records:
                    if not isinstance(sid, str) or not UUID.fullmatch(sid):
                        continue
                    address = kind + ":" + sid
                    if not isinstance(stamp, (int, float)) or not 0 < stamp <= now + 300:
                        continue
                    label = text(title, 160)
                    if stamp > self.entries.get(address, (0, ""))[0]:
                        self.entries[address] = (int(stamp), label)
            except (sqlite3.Error, OSError, RuntimeError, ValueError, OverflowError):
                provider = PROVIDERS[kind]
                if provider not in self.issues:
                    self.issues.append(provider)
        counts = {}
        for addr, (updated, _) in sorted(self.entries.items(), key=lambda item: -item[1][0]):
            kind = addr.split(":")[0]
            if updated < now - WINDOW or counts.get(kind, 0) >= RECENT:
                continue
            self.recent.add(addr)
            counts[kind] = counts.get(kind, 0) + 1
