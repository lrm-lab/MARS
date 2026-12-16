"""Local-only citations. Ordinary search, embeddings and backups never receive file bodies."""
from contextlib import contextmanager
from hashlib import sha256
import io
from itertools import islice
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import threading
from uuid import uuid4

MAX_FILE = 16 << 20
PAGE = 4000
FORMATS = {".md": "lines", ".txt": "lines", ".csv": "lines", ".pdf": "page", ".xlsx": "rows"}
WORKERS = threading.BoundedSemaphore(2)

# Only the standalone server creates this table. Restoring an ordinary backup cannot grant
# access to local files. Moving an entry out of its space drops the link permanently.
SCHEMA = """
CREATE TABLE IF NOT EXISTS local_references (
 id TEXT PRIMARY KEY, entry TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
 space TEXT NOT NULL, memory_hash TEXT NOT NULL, file_key TEXT NOT NULL,
 start INTEGER NOT NULL, end INTEGER NOT NULL, sheet TEXT NOT NULL, digest TEXT NOT NULL,
 UNIQUE(entry, file_key, start, end, sheet)
);
CREATE TRIGGER IF NOT EXISTS drop_moved_references AFTER UPDATE OF space ON entries
WHEN OLD.space <> NEW.space BEGIN
 DELETE FROM local_references WHERE entry=OLD.id;
END;
"""


def digest(value):
    return sha256(value).hexdigest()


def memory_hash(memory):
    return digest(json.dumps([memory[k] for k in ("space", "title", "body", "event_time")]).encode())


def read_regular(root, relative, limit):
    """Only traverse named, non-link components below the owner's manifest directory."""
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parts = relative.split("/")
        for i, part in enumerate(parts):
            if part in ("", ".", ".."):
                raise ValueError
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            child = os.open(part, flags | (os.O_DIRECTORY if i < len(parts)-1 else 0), dir_fd=fd)
            os.close(fd)
            fd = child
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > limit or before.st_nlink != 1:
            raise ValueError
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(limit + 1)
        if len(raw) != before.st_size or os.fstat(fd).st_ctime_ns != before.st_ctime_ns:
            raise ValueError
        return raw
    finally:
        os.close(fd)


def extract(raw, kind, start, end, sheet):
    if kind == "lines":
        if b"\x00" in raw:
            raise ValueError
        with io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig") as stream:
            lines = list(islice(stream, start - 1, end))
        if len(lines) != end - start + 1:
            raise ValueError
        return "".join(lines).removesuffix("\n")
    command = [sys.executable, "-I", str(Path(__file__).with_name("source_reader.py")),
               json.dumps([sheet if kind == "rows" else None, start, end])]
    result = subprocess.run(command, input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=6, env={"OPENBLAS_NUM_THREADS": "1"})
    if result.returncode == 2:
        raise ImportError
    if result.returncode:
        raise ValueError
    return result.stdout.decode()


class LocalSources:
    def __init__(self, store, manifest):
        self.store = store
        self.root = manifest.parent.resolve(strict=True)
        self.name = manifest.name
        with store.connect(write=True) as db:
            db.executescript(SCHEMA)

    def catalog(self, space):
        try:
            raw = read_regular(self.root, self.name, 128 * 1024)
            files = json.loads(raw)
            if not isinstance(files, dict):
                return {}
            paths = files.get(space, [])
            if not isinstance(paths, list) or len(paths) > 512:
                return {}
            result = {}
            for path in paths:
                if (not isinstance(path, str) or len(path) > 400 or "\\" in path
                        or any(p in ("", ".", "..") for p in path.split("/"))
                        or not path.isprintable() or path == self.name):
                    return {}
                kind = FORMATS.get(Path(path).suffix.lower())
                if not kind:
                    return {}
                key = digest(json.dumps([str(self.root), space, path]).encode())
                result[key] = dict(file_key=key, path=path, kind=kind)
            return result
        except (OSError, ValueError, RecursionError):
            return {}

    @contextmanager
    def snapshot(self, entry, space, write=False):
        with self.store.connect(write=write) as db:
            if not write:
                db.execute("BEGIN")
            row = db.execute("SELECT * FROM entries WHERE id=? AND space=? AND collection='memories'",
                             (entry, space)).fetchone()
            if not row:
                raise KeyError("Memory unavailable")
            links = db.execute("SELECT * FROM local_references WHERE entry=? AND space=? ORDER BY rowid",
                               (entry, space))
            yield db, memory_hash(row), {r["id"]: dict(r) for r in links}

    @staticmethod
    def describe(link, version, files):
        info = {"id": link["id"]}
        if link["file_key"] not in files:
            return dict(info, status="denied")
        file = files[link["file_key"]]
        return dict(info, path=file["path"], kind=file["kind"], start=link["start"], end=link["end"],
                    sheet=link["sheet"], version=link["digest"][:12],
                    status="unchecked" if version == link["memory_hash"] else "memory_changed")

    def listing(self, entry, space, owner=False):
        with self.snapshot(entry, space) as (_, version, links):
            files = self.catalog(space)
            result = {"references": [self.describe(link, version, files) for link in links.values()]}
            if owner:
                result.update(files=list(files.values()), memory_hash=version)
            return result

    def remove(self, entry, space, reference):
        with self.snapshot(entry, space, True) as (db, _, links):
            if reference not in links:
                raise KeyError("Unknown reference")
            db.execute("DELETE FROM local_references WHERE id=?", (reference,))
        return {"removed": True}

    def passage(self, entry, space, *, reference=None, draft=None, offset=0):
        """Preview or read one bound fragment. Verify grants and memory again after parsing."""
        if type(offset) is not int or offset < 0:
            raise ValueError("Invalid offset")
        with self.snapshot(entry, space) as (_, version, links):
            files = self.catalog(space)
            if reference is not None:
                if reference not in links:
                    raise KeyError("Unknown reference")
                link = links[reference]
                info = self.describe(link, version, files)
                if info["status"] != "unchecked":
                    return info
            else:
                if draft.get("memory_hash") != version:
                    return {"status": "memory_changed"}
                link = draft
            key = link.get("file_key")
            if not isinstance(key, str) or key not in files:
                return {"status": "denied"}
            file = files[key]
        start, end, sheet = link.get("start"), link.get("end"), link.get("sheet", "")
        if (type(start) is not int or type(end) is not int or not 1 <= start <= end <= 1000000
                or end - start >= 80 or (file["kind"] == "page" and start != end)
                or not isinstance(sheet, str) or len(sheet) > 31 or bool(sheet) != (file["kind"] == "rows")):
            raise ValueError("请指定有效的页码或最多 80 行的范围，表格需填工作表名")
        if not WORKERS.acquire(blocking=False):
            return {"status": "busy"}
        try:
            raw = read_regular(self.root, file["path"], MAX_FILE)
            stamp = digest(raw)
            if "digest" in link and stamp != link["digest"]:
                return {"status": "changed"}
            text = extract(raw, file["kind"], start, end, sheet)
            if not text.strip() or len(text) > 65536 or offset >= len(text):
                return {"status": "invalid_range"}
            if digest(read_regular(self.root, file["path"], MAX_FILE)) != stamp:
                return {"status": "changed"}
        except FileNotFoundError:
            return {"status": "missing"}
        except ImportError:
            return {"status": "reader_missing"}
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return {"status": "unavailable"}
        finally:
            WORKERS.release()
        save = reference is None and "digest" in draft
        with self.snapshot(entry, space, save) as (db, current, latest):
            if self.catalog(space).get(key) != file:
                return {"status": "denied"}
            if current != version:
                return {"status": "memory_changed"}
            if reference is not None and latest.get(reference) != link:
                return {"status": "denied"}
            if save:
                if any(r["file_key"] == key and r["start"] == start and r["end"] == end
                       and r["sheet"] == sheet for r in latest.values()):
                    raise ValueError("已关联同一位置。如需更新版本，请先解除原关联。")
                if len(latest) >= 32:
                    raise ValueError("每条记忆最多关联 32 个片段")
                reference = str(uuid4())
                db.execute("INSERT INTO local_references VALUES (?,?,?,?,?,?,?,?,?)",
                           (reference, entry, space, version, key, start, end, sheet, stamp))
                return dict(id=reference, status="linked")
            stop = offset + PAGE
            return dict(status="available", id=reference, path=file["path"], kind=file["kind"],
                        start=start, end=end, sheet=sheet, digest=stamp, text=text[offset:stop],
                        next_offset=stop if stop < len(text) else None)
