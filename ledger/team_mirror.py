"""Versioned projection of approved team records into one Space."""
import json
from hashlib import sha256
from urllib.parse import urlsplit

from .store import string


SCHEMA = """
CREATE TABLE IF NOT EXISTS team_mirror (
    source_id TEXT PRIMARY KEY,
    source_version INTEGER NOT NULL,
    event_digest TEXT NOT NULL,
    state TEXT NOT NULL,
    source_url TEXT NOT NULL,
    entry TEXT UNIQUE REFERENCES entries(id)
);
"""
ENTRY_FIELDS = {"title", "body", "kind", "tags", "pinned"}


class MirrorConflict(ValueError):
    pass


def provenance(db, entry):
    row = db.execute("""SELECT source_id, source_version, source_url FROM team_mirror
        WHERE entry=? AND state='active'""", (entry,)).fetchone()
    return dict(row) if row else None


def public_state(source_id, row):
    return {"source_id": source_id, "version": row["source_version"],
            "state": row["state"], "entry_id": row["entry"]}


def apply_event(store, source_id, event):
    if not isinstance(event, dict):
        raise ValueError("Expected an event object")
    version = event.get("version")
    state = event.get("state")
    if type(version) is not int or not 1 <= version <= 2**63 - 1:
        raise ValueError("Expected a positive integer source version")
    if state not in ("active", "archived", "deleted"):
        raise ValueError("Unknown team record state")
    metadata = {"version", "state"}
    if state == "active":
        metadata |= ENTRY_FIELDS | {"source_url"}
    if event.keys() - metadata:
        raise ValueError("Unexpected event field")
    source_url = ""
    if state == "active":
        source_url = string(event.get("source_url"), "source_url", 2000, True)
        url = urlsplit(source_url)
        if url.scheme != "https" or not url.hostname or url.username is not None or any(c.isspace() for c in source_url):
            raise ValueError("Expected an HTTPS source link without credentials")
    stamp = sha256(json.dumps(event, sort_keys=True, allow_nan=False).encode()).hexdigest()
    with store.connect(write=True) as db:
        old = db.execute("SELECT * FROM team_mirror WHERE source_id=?", (source_id,)).fetchone()
        if old is not None and version <= old["source_version"]:
            if version == old["source_version"] and stamp != old["event_digest"]:
                raise MirrorConflict("Source version was used with different content")
            return public_state(source_id, old)
        previous = old["entry"] if old else None
        entry = None
        if state == "active":
            fields = {key: value for key, value in event.items() if key in ENTRY_FIELDS}
            if not {"title", "body"} <= fields.keys():
                raise ValueError("Active events require title and body")
            entry = store.save_entry(db, {"kind": "fact", "tags": [], "pinned": False,
                                          **fields, "source": "coforge-team"}, previous)
        db.execute("""INSERT INTO team_mirror VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id) DO UPDATE SET
                source_version=excluded.source_version, event_digest=excluded.event_digest,
                state=excluded.state, source_url=excluded.source_url, entry=excluded.entry""",
                   (source_id, version, stamp, state, source_url, entry))
        if previous and state != "active":
            store.delete_entry(db, previous)
        return {"source_id": source_id, "version": version, "state": state, "entry_id": entry}
