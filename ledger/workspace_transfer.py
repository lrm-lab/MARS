"""Offline v1 structured-memory bridge. The owner must stop other workspace writers."""
from contextlib import contextmanager
import json
import os
import re
import secrets
import stat
from tempfile import NamedTemporaryFile

from . import private_records as private
from .private_records import RevisionConflict, transfer_manifest

STAGE = re.compile(r"\.private-memory-restore-[a-zA-Z0-9]{6}")
NAMES = ("knowledge", "history")
PENDING = ".mars-restore-pending"


def directory(path, *, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    try:
        if not stat.S_ISDIR(path.lstat().st_mode):
            raise ValueError("Expected ordinary directory")
    except FileNotFoundError:
        return False
    return True


def read(path, limit):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Expected ordinary file")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError("Expected ordinary file")
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError("File exceeds transfer limit")
    return data


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write(path, data):
    with NamedTemporaryFile(dir=path.parent) as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
        os.link(out.name, path)
    sync_dir(path.parent)


@contextmanager
def locked(agent, *, resume=None):
    import fcntl
    fd = os.open(agent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not os.path.samestat(os.fstat(fd), agent.lstat()):
            raise RevisionConflict("Workspace changed")
        try:
            pending = read(agent / PENDING, 128).decode()
        except FileNotFoundError:
            pending = None
        if pending is not None and pending != resume:
            raise RevisionConflict("Finish the pending restore first")
        yield
    finally:
        os.close(fd)


def snapshot(knowledge, history, binding):
    """Allow each half of an interrupted swap to live in a different directory."""
    records = []
    size = 0

    def load(path, key, expected=None):
        nonlocal size
        raw = read(path, 512 * 1024)
        size += len(raw)
        if size > private.MAX_TRANSFER_BYTES:
            raise ValueError("Private memory transfer is too large")
        text = raw.decode("utf-8")
        item = private.decode_document(text)[0]
        if item["key"] != key or expected and expected != item["revision"]:
            raise ValueError("Wrong record key or history digest")
        return {"revision": item["revision"], "document": text}, item.get("conversationId")

    previous = {private.key_name(p.name): p for p in history.iterdir()} if directory(history) else {}
    for path in sorted(knowledge.iterdir()) if directory(knowledge) else ():
        if path.suffix != ".md":
            raise ValueError("Unexpected structured record file")
        key = private.key_name(path.stem)
        head, scope = load(path, key)
        revisions = []
        folder = previous.pop(key, None)
        if folder is not None:
            if not directory(folder):
                raise RevisionConflict("History directory changed")
            for p in sorted(folder.iterdir()):
                if p.suffix != ".md":
                    raise ValueError("Unexpected history file")
                entry, other = load(p, key, private.revision_name(p.stem))
                if other != scope:
                    raise ValueError("History scope changed")
                revisions.append(entry)
        records.append({"key": key, "current": head, "history": revisions})
    if previous:
        raise ValueError("History has no current record")
    return records, transfer_manifest(records, binding)


def live(agent, binding):
    notes = agent / "notes"
    directory(notes)
    return snapshot(notes / "knowledge", notes / "history", binding)


def export(agent, binding, path):
    records, receipt = live(agent, binding)
    data = json.dumps({"version": 1, "binding": binding, "records": records},
                      separators=(",", ":"), ensure_ascii=False).encode()
    if len(data) > private.MAX_TRANSFER_BYTES:
        raise ValueError("Private memory transfer is too large")
    if live(agent, binding)[1] != receipt:
        raise RevisionConflict("Source changed during export")
    write(path, data)
    return receipt


def stage(agent, binding, path):
    records = private.PrivateRecords.read_transfer(path, binding)
    receipt = transfer_manifest(records, binding)
    target = agent / (".private-memory-restore-" + secrets.token_hex(3))
    target.mkdir(mode=0o700)
    notes = target / "notes"
    for name in NAMES:
        (notes / name).mkdir(parents=True, mode=0o700)
    for record in records:
        key = record["key"]
        write(notes / "knowledge" / (key + ".md"), record["current"]["document"].encode())
        if record["history"]:
            folder = notes / "history" / key
            folder.mkdir(mode=0o700)
            for item in record["history"]:
                write(folder / (item["revision"] + ".md"), item["document"].encode())
    if live(target, binding)[1] != receipt:
        raise RevisionConflict("Staged copy differs from source")
    write(target / "restore-manifest.json", json.dumps({"binding": binding, "sha256": receipt["sha256"]}).encode())
    return {**receipt, "stage": target.name}


def move(source, destination):
    source.rename(destination)
    sync_dir(source.parent)
    sync_dir(destination.parent)


def commit(agent, records, binding, name, freeze_id, digest):
    """Resume only the same fenced operation. Never overwrite a previous backup."""
    if not isinstance(name, str) or not STAGE.fullmatch(name) or not freeze_id:
        raise ValueError("Missing freeze or invalid restore stage")
    private.revision_name(digest)
    stage_dir = agent / name
    with locked(agent, resume=name), records.store.connect(write=True) as db:
        records.require_freeze(db, freeze_id)
        expected = transfer_manifest(records.export_records(db), binding)
        if expected["sha256"] != digest or not directory(stage_dir):
            raise RevisionConflict("Frozen copy or stage changed")
        marker = json.loads(read(stage_dir / "restore-manifest.json", 4096))
        if marker != {"binding": binding, "sha256": digest}:
            raise RevisionConflict("Wrong restore receipt")
        info = json.loads(read(stage_dir / "mars-restore.json", 4096))
        if info["freezeId"] != freeze_id:
            raise RevisionConflict("Stage belongs to a different freeze")
        notes, incoming, previous = agent / "notes", stage_dir / "notes", stage_dir / "previous"
        directory(notes, create=True)
        if not directory(incoming):
            raise ValueError("Missing staged notes")
        directory(previous, create=True)
        source, original = [], []
        for key in NAMES:
            ready, current, backup = [directory(folder / key) for folder in (incoming, notes, previous)]
            if (not ready and not current) or (ready and current and backup):
                raise RevisionConflict("Ambiguous restore state")
            source.append((incoming if ready else notes) / key)
            original.append((notes if ready and current else previous) / key)
        if snapshot(*source, binding)[1] != expected or snapshot(*original, binding)[1] != info["before"]:
            raise RevisionConflict("Restore files changed")
        pending = agent / PENDING
        if any(path.parent == incoming for path in source):
            if not pending.exists():
                write(pending, name.encode())
            for key in NAMES:
                if incoming / key in source:
                    if notes / key in original:
                        move(notes / key, previous / key)
                    move(incoming / key, notes / key)
        if live(agent, binding)[1] != expected:
            raise RevisionConflict("Installed records failed verification")
        pending.unlink(missing_ok=True)
        sync_dir(agent)
        return {"manifest": expected, "stage": name, "backup": name + "/previous", "freezeId": freeze_id}
