"""Versioned projection of approved team records into one Space."""
import json
from hashlib import sha256
from time import time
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
CREATE TABLE IF NOT EXISTS team_mirror_receipts (
    source_id TEXT PRIMARY KEY REFERENCES team_mirror(source_id),
    revision INTEGER NOT NULL,
    content_digest TEXT NOT NULL,
    refreshed_until REAL
);
"""
ENTRY_FIELDS = {"title", "body", "kind", "tags", "pinned"}


class MirrorConflict(ValueError):
    pass


def provenance(db, entry, now, *, require_lease=False):
    row = db.execute("""SELECT m.source_id, coalesce(r.revision,m.source_version) AS source_version, m.source_url
        FROM team_mirror m LEFT JOIN team_mirror_receipts r ON r.source_id=m.source_id
        WHERE m.entry=? AND m.state='active' AND ((? AND r.refreshed_until IS NULL) OR r.refreshed_until>?)""",
                     (entry, not require_lease, now)).fetchone()
    return dict(row) if row else None


def public_state(source_id, row):
    return {"source_id": source_id, "version": row["source_version"],
            "state": row["state"], "entry_id": row["entry"]}


def status(store, source_id):
    with store.connect() as db:
        row = db.execute("""SELECT m.*, r.revision FROM team_mirror m
            LEFT JOIN team_mirror_receipts r ON r.source_id=m.source_id WHERE m.source_id=?""",
                         (source_id,)).fetchone()
    if row is None:
        raise KeyError(source_id)
    return {**public_state(source_id, row), "source_revision": row["revision"] or row["source_version"]}


def apply_event(store, source_id, event):
    if not isinstance(event, dict):
        raise ValueError("Expected an event object")
    version = event.get("version")
    expected = event.get("if_version")
    source_revision = event.get("source_revision", version)
    lease = event.get("lease_seconds")
    state = event.get("state")
    if type(version) is not int or not 1 <= version <= 2**63 - 1:
        raise ValueError("Expected a positive integer source version")
    if state not in ("active", "archived", "deleted"):
        raise ValueError("Unknown team record state")
    if (type(source_revision) is not int or not 1 <= source_revision <= 2**63 - 1
            or expected is not None and (type(expected) is not int or expected < 0 or version != expected + 1)
            or lease is not None and (type(lease) is not int or not 30 <= lease <= 3600)):
        raise ValueError("Invalid source revision, expected version, or lease")
    metadata = {"version", "state", "source_revision", "if_version"}
    if state == "active":
        metadata |= ENTRY_FIELDS | {"source_url", "lease_seconds"}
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
        old = db.execute("""SELECT m.*, r.revision, r.content_digest FROM team_mirror m
            LEFT JOIN team_mirror_receipts r ON r.source_id=m.source_id WHERE m.source_id=?""",
                         (source_id,)).fetchone()
        if old is not None and version <= old["source_version"]:
            if version == old["source_version"] and stamp != old["event_digest"]:
                raise MirrorConflict("Source version was used with different content")
            return public_state(source_id, old)
        if expected is not None and expected != (old["source_version"] if old else 0):
            raise MirrorConflict("Projection changed; reread the current version")
        if old and source_revision < (old["revision"] or old["source_version"]):
            raise MirrorConflict("CoForge source revision went backwards")
        previous = old["entry"] if old else None
        entry = None
        content_digest = ""
        if state == "active":
            fields = {key: value for key, value in event.items() if key in ENTRY_FIELDS}
            if not {"title", "body"} <= fields.keys():
                raise ValueError("Active events require title and body")
            data = {"kind": "fact", "tags": [], "pinned": False, **fields, "source": "coforge-team"}
            content_digest = sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()
            if (previous and old["content_digest"] and source_revision == old["revision"]
                    and content_digest != old["content_digest"]):
                raise MirrorConflict("CoForge source revision was reused with different content")
            entry = previous
            if not previous or content_digest != old["content_digest"]:
                entry = store.save_entry(db, data, previous)
        db.execute("""INSERT INTO team_mirror VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id) DO UPDATE SET
                source_version=excluded.source_version, event_digest=excluded.event_digest,
                state=excluded.state, source_url=excluded.source_url, entry=excluded.entry""",
                   (source_id, version, stamp, state, source_url, entry))
        db.execute("""INSERT INTO team_mirror_receipts VALUES (?, ?, ?, ?)
            ON CONFLICT(source_id) DO UPDATE SET revision=excluded.revision, content_digest=excluded.content_digest,
                refreshed_until=excluded.refreshed_until""",
                   (source_id, source_revision, content_digest, time() + lease if lease else None))
        if previous and state != "active":
            store.delete_entry(db, previous)
        return {"source_id": source_id, "version": version, "state": state, "entry_id": entry}
