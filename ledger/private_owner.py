"""Owner-operated, local-only personal backend selection. No HTTP or process control."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
from tempfile import NamedTemporaryFile
from uuid import uuid4

from . import workspace_transfer as workspace
from .coforge_identity import trusted_issuer
from .coforge_transfer import _agent_dir, prepare, workspace_operation
from .private_records import PrivateWriteFrozen, RevisionConflict, scope_uuid
from .scoped import SpaceCatalog, uuid_argument


def _lock_owner(fd, wait_for_read):
    # Only a Pi read may briefly wait. Never replay a tool or an authorization check.
    flags = fcntl.LOCK_EX | fcntl.LOCK_NB
    if not wait_for_read:
        return fcntl.flock(fd, flags)
    deadline = time.monotonic() + 0.1
    while time.monotonic() < deadline:
        try:
            fcntl.flock(fd, flags)
        except BlockingIOError:
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(0.005, remaining))
        else:
            if time.monotonic() < deadline:
                return
            break
    raise TimeoutError("Private owner lock timed out")


def owned(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise PermissionError("Use a local directory controlled by its owner")
    return [info.st_dev, info.st_ino]


def briefing(records, conversations, budget=4096):
    if not isinstance(conversations, list) or not all(isinstance(v, str) for v in conversations):
        raise ValueError("Supply a list of conversation IDs")
    ids = {scope_uuid(v) for v in conversations}
    scope = next(iter(ids)) if len(ids) == 1 else None
    if type(budget) is not int or not 128 <= budget <= 32768:
        raise ValueError("Invalid briefing byte budget")
    pages = [records.list(conversation=scope, kind=kind) for kind in ("preference", None)]
    seen, lines = set(), []
    incomplete = any("nextOffset" in page for page in pages)
    for page in pages:
        for item in page["entries"]:
            if item["key"] in seen or item["status"] != "active":
                continue
            seen.add(item["key"])
            line = json.dumps({k: item[k] for k in ("key", "revision", "title", "content")},
                              ensure_ascii=False, separators=(",", ":"))
            if len(line.encode()) + 1 > budget:
                incomplete = True
                continue
            budget -= len(line.encode()) + 1
            lines.append(line)
    return {"historical": True, "text": "\n".join(lines), "incomplete": incomplete}


class LocalOwner:
    """The trust boundary is a single owner's OS account, not an asserted web user ID."""
    def __init__(self, data, root, binding):
        if not data.is_absolute() or not root.is_absolute():
            raise ValueError("Use absolute local directories")
        trusted_issuer(binding["issuer"])
        for key in ("workspace", "agent"):
            uuid_argument(binding[key], key)
        self.root, self.binding = root, binding
        self.agent = _agent_dir(root, binding)
        self.state_path = self.agent / ".mars-personal.json"
        self.data = data

    def identity(self):
        for parent in (self.root, self.agent.parent.parent, self.agent.parent):
            owned(parent)
        return {"binding": self.binding, "uid": os.geteuid(), "directory": owned(self.agent),
                "catalog": owned(self.data / "scoped")}

    @contextmanager
    def session(self, *, startup=False, wait_for_read=False):
        for path in (self.data, self.root, self.agent.parent.parent, self.agent.parent, self.agent):
            owned(path)
        if workspace.directory(self.data / "scoped"):
            owned(self.data / "scoped")
        self.catalog = SpaceCatalog(self.data)
        identity = self.identity()
        fd = os.open(self.agent / ".mars-owner.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            _lock_owner(fd, wait_for_read)
            if wait_for_read and self.identity() != identity:
                raise PermissionError("Private owner changed")
            try:
                self.state = json.loads(workspace.read(self.state_path, 16384))
            except FileNotFoundError:
                self.state = {"version": 1, "identity": identity, "revision": 0, "backend": "native"}
            if self.state["version"] != 1 or self.state["identity"] != identity:
                raise PermissionError("Local owner, binding or workspace changed")
            # A crash after the state rename but before SQLite COMMIT can
            # leave our exact old freeze in place. Never thaw a later freeze.
            if not startup and self.state.get("release"):
                records = self.bound(self.state["space"])
                records.thaw(self.state["release"])
                self.state.pop("release")
            yield
        finally:
            os.close(fd)

    def save(self, **changes):
        state = {**self.state, **changes, "revision": self.state["revision"] + 1}
        if self.identity() != state["identity"]:
            raise RevisionConflict("Workspace changed")
        with NamedTemporaryFile(dir=self.agent, delete=False) as out:
            path = Path(out.name)
            try:
                out.write(json.dumps(state, separators=(",", ":")).encode())
                out.flush()
                os.fsync(out.fileno())
                os.replace(path, self.state_path)
                workspace.sync_dir(self.agent)
            finally:
                path.unlink(missing_ok=True)
        self.state = state
        return self.view()

    def view(self):
        return {k: v for k, v in self.state.items() if k not in ("identity", "release") and v is not None}

    def bound(self, space):
        if not space or self.catalog.agent_binding(uuid_argument(space, "space")) != self.binding:
            raise PermissionError("Private Space binding changed")
        return self.catalog.private_records(space)

    def run(self, request):
        if not isinstance(request, dict):
            raise ValueError("Expected a JSON object")
        with self.session():
            return self.apply(request)

    def stage(self, records):
        epoch = self.state["freezeId"]
        with records.store.connect(write=True) as db:
            if records.freeze_id(db) is None:
                db.execute("INSERT INTO private_write_freeze VALUES (1, ?)", (epoch,))
            records.require_freeze(db, epoch)
        copy = prepare(self.catalog, self.binding, None, self.root, restore=True, freeze_id=epoch)
        return self.save(backend="rollback", manifest=copy["manifest"], stage=copy["stage"])

    def apply(self, req):
        s = self.state
        action, mode = req["action"], s["backend"]
        if action == "status":
            return self.view()
        if type(req.get("revision")) is not int or req["revision"] != s["revision"]:
            raise RevisionConflict("Refresh the owner configuration")
        paused = mode in ("switching", "preparing", "rollback")
        stop = s.get("stop")
        if action == "stop":
            if paused or req.get("confirmedStopped") is not True or req.get("reason") not in ("manual", "configuration"):
                raise ValueError("Confirm the completed local stop first")
            return self.save(stop={"id": str(uuid4()), "reason": req["reason"], "epoch": s["revision"] + 1})
        if action in ("memory", "brief"):
            if mode != "mars" or req.get("installation") != s["installation"]:
                raise PermissionError("Personal storage unavailable")
            records = self.bound(s["space"])
            if action == "brief":
                return briefing(records, req["conversations"], req.get("budget", 4096))
            return records.execute(req["command"])
        if not stop or req.get("stopId") != stop["id"] or req.get("restartEpoch") != stop["epoch"]:
            raise RevisionConflict("Missing or outdated local stop receipt")
        if action == "started":
            if paused or req.get("confirmedStarted") is not True:
                raise ValueError("Confirm a manual start only after a completed transition")
            return self.save(stop=None)
        if action == "switch" and mode == "native":
            installation = uuid_argument(req["installation"], "installation")
            if s.get("space"):
                self.bound(s["space"])
            copy = prepare(self.catalog, self.binding, None, self.root, freeze_id=s.get("freezeId"))
            if s.get("space", copy["space"]) != copy["space"]:
                raise RevisionConflict("Unexpected private destination")
            return self.save(backend="switching", installation=installation, space=copy["space"],
                             manifest=copy["manifest"])
        if req.get("installation") != s.get("installation") or req.get("space") != s.get("space"):
            raise RevisionConflict("Refresh the installation and private Space")
        records = self.bound(s["space"])
        if action == "reconnect" and mode == "mars":
            return self.save(installation=uuid_argument(req["newInstallation"], "installation"))
        if action == "restore" and mode == "mars":
            # Persist intent before taking the freeze. A failed stage remains
            # explicitly retryable, even across process termination.
            self.save(backend="preparing", freezeId=str(uuid4()))
            return self.stage(records)
        if mode == "preparing" and action in ("cancel", "confirm"):
            if req.get("freezeId") != s["freezeId"]:
                raise RevisionConflict("Refresh the preparation receipt")
            if action == "cancel":
                records.thaw(s["freezeId"])
                return self.save(backend="mars", freezeId=None)
            return self.stage(records)
        if action not in ("cancel", "confirm") or not paused:
            raise ValueError("Invalid personal backend transition")
        if mode == "switching":
            if action == "cancel":
                return self.save(backend="native", manifest=None)
            with workspace.locked(self.agent), records.store.connect(write=True) as db:
                if workspace.live(self.agent, self.binding)[1] != s["manifest"]:
                    raise RevisionConflict("Local records changed after preparation")
                records.verify_manifest(db, s["manifest"], self.binding)
                if s.get("freezeId"):
                    records.require_freeze(db, s["freezeId"])
                    db.execute("DELETE FROM private_write_freeze WHERE id=?", (s["freezeId"],))
                else:
                    records.require_writes(db)
                return self.save(backend="mars", freezeId=None, release=s.get("freezeId"))
        if req.get("stage") != s["stage"] or req.get("freezeId") != s["freezeId"]:
            raise RevisionConflict("Verify the current restore receipt")
        if action == "cancel":
            with workspace.locked(self.agent), records.store.connect(write=True) as db:
                records.require_freeze(db, s["freezeId"])
                stage = self.agent / s["stage"]
                if not all(workspace.directory(stage / "notes" / key) for key in workspace.NAMES):
                    raise RevisionConflict("Finish the interrupted restore")
                db.execute("DELETE FROM private_write_freeze WHERE id=?", (s["freezeId"],))
                return self.save(backend="mars", stage=None, freezeId=None, manifest=None, release=s["freezeId"])
        done = workspace_operation(self.catalog, self.binding, self.root, space=s["space"],
                                   stage=s["stage"], freeze_id=s["freezeId"], digest=s["manifest"]["sha256"])
        return self.save(backend="native", stage=None, backup=done["backup"], manifest=done["manifest"])


def main():
    parser = argparse.ArgumentParser(description="One local personal-memory operation as JSON on stdin")
    for key in ("data", "workspace-root", "issuer", "workspace", "agent"):
        parser.add_argument("--" + key, required=True)
    args = parser.parse_args()
    try:
        owner = LocalOwner(Path(args.data), Path(args.workspace_root),
                           {k: vars(args)[k] for k in ("issuer", "workspace", "agent")})
        print(json.dumps(owner.run(json.load(sys.stdin)), ensure_ascii=False))
    except (OSError, sqlite3.DatabaseError, TypeError, KeyError, ValueError,
            RevisionConflict, PrivateWriteFrozen) as exc:
        parser.exit(1, f"Local owner operation failed ({type(exc).__name__}). Check status before retrying.\n")


if __name__ == "__main__":
    main()
