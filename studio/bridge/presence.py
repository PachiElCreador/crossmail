"""Herdr is optional. Only list named local servers and their current agents."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from core import PROVIDERS, exact, git_root, mail, short, text
from directory import Directory


def installed_herdr():
    # Studio has no shell search path. Only the host may opt into a different installation.
    override = os.environ.get("CROSSMAIL_HERDR_BIN", "")
    if override:
        path = Path(override)
        return str(path) if path.is_absolute() and path.is_file() and os.access(path, os.X_OK) else None
    candidates = (
        Path.home() / ".local/bin/herdr",
        Path("/opt/homebrew/bin/herdr"),
        Path("/usr/local/bin/herdr"),
        Path("/usr/bin/herdr"),
    )
    return next((str(p) for p in candidates if p.is_absolute() and p.is_file() and os.access(p, os.X_OK)), None)


class Observer:
    def __init__(self, project, enabled=True):
        self.project = project
        self.command = installed_herdr() if enabled else None
        self.status = "off"
        self.seen = {}
        self.sources = []
        self.server = ""
        self.folders = {}
        self.preferred = ""
        self.directory = Directory()

    def query(self, *args):
        env = {k: os.environ[k] for k in ("HOME", "TMPDIR", "LANG", "USER") if k in os.environ}
        env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
        result = subprocess.run([self.command, *args], env=env, capture_output=True, text=True, timeout=3, check=True)
        return json.loads(result.stdout)

    def servers(self, preferred=None):
        self.preferred = preferred or ""
        self.seen.clear()
        self.server = ""
        self.sources = []
        self.status = "off"
        if not self.command:
            if self.preferred:
                self.status = "unavailable"
            return
        try:
            available = self.query("session", "list", "--json")["sessions"]
            self.sources = [
                s["name"]
                for s in available
                if s.get("running") is True and isinstance(s.get("name"), str) and not s["name"].startswith("-")
            ]
        except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
            self.status = "unavailable"
            return
        # Only auto-select the sole live server for a new connection. Never silently switch.
        if preferred is None and len(self.sources) == 1:
            self.server = self.sources[0]
        elif preferred and preferred in self.sources:
            self.server = preferred
        elif preferred:
            self.status = "unavailable"
        if self.server:
            self.preferred = self.server
            self.refresh()

    def belongs(self, folder):
        if not isinstance(folder, str) or not Path(folder).is_absolute():
            return False
        path = Path(folder).resolve()
        if path == self.project:
            return True
        if path not in self.folders:
            self.folders[path] = git_root(path) == self.project if path.is_dir() else False
        return self.folders[path]

    def refresh(self):
        self.seen = {}
        if not self.server:
            if self.command and self.preferred:
                # Retry a saved space after a cold start, never select its replacement.
                self.servers(self.preferred)
            return
        try:
            agents = self.query("--session", self.server, "agent", "list")["result"]["agents"]
            if not isinstance(agents, list):
                raise TypeError("agent list")
            for row in agents:
                if not isinstance(row, dict):
                    continue
                identity = row.get("agent_session")
                if not isinstance(identity, dict) or not identity.get("value"):
                    continue
                try:
                    addr = exact(f"{row['agent']}:{identity['value']}")
                    if identity.get("agent") and mail.address(f"{identity['agent']}:{identity['value']}") != addr:
                        continue
                    if addr.startswith("studio:") or not self.belongs(row.get("foreground_cwd") or row.get("cwd")):
                        continue
                except (ValueError, TypeError, KeyError, OSError, RuntimeError):
                    continue
                state = row.get("agent_status")
                if state not in ("working", "idle", "done", "blocked") or addr in self.seen:
                    state = "unknown"
                self.seen[addr] = {
                    "name": text(row.get("name") or row.get("terminal_title_stripped"), 100) or short(addr),
                    "folder": text(row.get("foreground_cwd") or row.get("cwd"), 480),
                    "state": state,
                    "observed": mail.now(),
                }
            self.status = "connected"
        except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
            self.preferred = self.server
            self.server = ""
            self.status, self.seen = "unavailable", {}

    def verify_activity(self, selected):
        for addr in selected:
            row = self.seen.get(addr)
            if row and row["state"] == "working" and self.directory.finished(self.project, addr):
                row["state"] = "idle"

    def info(self, addr, prefs):
        kind = addr.partition(":")[0]
        previous = prefs.get("labels", {}).get(addr) or {}
        row = self.seen.get(addr) or {}
        updated, title = self.directory.entries.get(addr, (0, ""))
        pane = row.get("name") or previous.get("name") or ""
        return {
            "address": addr,
            "provider": PROVIDERS.get(kind, kind),
            "name": previous.get("alias") or title or pane or short(addr),
            "providerName": title,
            "paneName": pane if pane != short(addr) else "",
            "recentAt": updated * 1000 if addr in self.directory.recent else None,
            "alias": previous.get("alias", ""),
            "look": previous.get("look", 0),
            "folder": row.get("folder") or (str(self.project) if updated else previous.get("folder", "")),
            "state": row.get("state", "unknown"),
            "observed": row.get("observed"),
        }
