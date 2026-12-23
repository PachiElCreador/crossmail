"""Test helpers. Every mailbox operation requires an explicit temporary directory."""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from core import MAX_FILE, Problem, cli, exact, lanes, mail, talks
from directory import Directory
from outbox import Operator
from service import Service

__all__ = ["Directory", "MAX_FILE", "Problem", "exact", "lanes", "mail", "talks"]

A = "cc:06f37de9-b18c-47e6-ad10-51d32ed3aa01"
B = "codex:01a11076-8ecf-47aa-8502-ab2c7de4bb02"
C = "agy:f032c84d-f1cb-4322-b72d-3cc31309cc03"
D = "codex:01a11076-c342-4b51-a274-21661111dd04"
E = "cc:7be14d56-b808-4996-8d40-97f27110ee05"


def api(s, op, **kw):
    return s.handle(op, {"scope": s.scope, **kw})


def commit(s, **spec):
    record = api(s, "preview", spec=spec)
    final = api(s, "confirm", key=record["key"])["record"]
    assert final["complete"], final.get("error")
    return final


class Participant(Operator):
    """An ordinary local sender using Crossmail's file format in the temporary workspace."""

    def __init__(self, root, me, others):
        assert root == mail.root() and (root.parent.parent / ".studio-fixture").is_file()
        from types import SimpleNamespace

        super().__init__(SimpleNamespace(root=root, me=me, selected=others, lanes=[]))

    def write(self, to, message, key, kind="message", parent=None, subject=None, thread=""):
        return self.send(to, subject or message[:100], message, key, thread, kind, parent)["id"]

    def update(self, mid, state="received", note=""):
        command = cli.parser().parse_args(["ack", mid, "--me", self.identity(), "--state", state, "--note=" + note])
        with contextlib.redirect_stdout(io.StringIO()):
            command.f(command)


def project(home, agents, name="Lighthouse"):
    path = home / name
    path.mkdir(exist_ok=False)
    (path / ".studio-fixture").touch()
    root = path / ".agents" / "mail"
    root.mkdir(parents=True)
    svc = Service(home / "settings", observe=False)
    svc.handle("open", {"path": str(path)})
    svc.configure(agents, [], "")
    return svc


class Workspace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="studio-synthetic-")
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.s = project(self.home, [A, B, C])
        self.me, self.root = self.s.store.me, self.s.root
        self.a, self.b, self.c = [self.peer(p) for p in (A, B, C)]

    def tearDown(self):
        os.environ.pop("CROSSMAIL_ROOT", None)
        mail.root.cache_clear()

    def peer(self, a):
        return Participant(self.root, a, [self.me, A, B, C, D, E])

    def restart(self):
        self.s = Service(self.home / "settings", observe=False)
        return self.s.restore()["snapshot"]

    def api(self, op, **kw):
        return api(self.s, op, **kw)

    def send(self, **kw):
        return commit(self.s, **kw)

    def read(self, room):
        return self.api("detail", room=room)["items"]

    def files(self):
        return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def snap(self):
        return self.api("refresh")
