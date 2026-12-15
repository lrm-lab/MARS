"""Explicit, audience-bound publication of a hand-written conclusion."""
from contextlib import closing
from hashlib import sha256
import hmac
import json
from .store import string

SCHEMA = """
CREATE TABLE IF NOT EXISTS publications (
    binding TEXT PRIMARY KEY,
    entry TEXT NOT NULL UNIQUE REFERENCES entries(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    confirmation TEXT NOT NULL
);
"""


class PreviewChanged(Exception):
    pass


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def recipients(db, target):
    rows = db.execute("""SELECT member, 'user' AS kind, 'write' AS role
        FROM browser_personal_spaces WHERE space=?
        UNION ALL SELECT member, 'user', role FROM browser_space_members WHERE space=?
        UNION ALL SELECT member, 'agent', role FROM browser_space_agents WHERE space=?
        UNION ALL SELECT member, 'app_agent', 'read' FROM browser_app_readers WHERE space=?
        ORDER BY kind, member""", (target,) * 4)
    return [dict(row) for row in rows]


def publish(viewer, source, entry, data):
    if not isinstance(data, dict) or set(data) not in (
            {"target", "title", "body"}, {"target", "title", "body", "confirmation"}):
        raise ValueError("Expected a destination and a manual conclusion")
    target = string(data["target"], "target", 36, True)
    title = string(data["title"], "title", 200, True)
    body = string(data["body"], "body", 4000, True)
    confirmation = data.get("confirmation")
    if "confirmation" in data and (not isinstance(confirmation, str) or not confirmation.isascii()):
        raise ValueError("Invalid confirmation")

    catalog = viewer.catalog
    # Keep the roster fixed through the target commit. The private record stays
    # in its original DB. Neither its ID nor its text appears in the group view.
    with closing(catalog.connect()) as acl, acl:
        acl.execute("BEGIN IMMEDIATE")
        private = viewer.require_space(acl, source)
        group = viewer.require_space(acl, target)
        if (private["kind"] != "user" or not private["owns"]
                or group["kind"] != "shared" or group["role"] != "write"):
            raise KeyError(target)
        audience = recipients(acl, target)
        original, shared = catalog.store(source), catalog.store(target)
        with original.connect(write=True) as src, shared.connect(write=True) as db:
            record = original.need_entry(src, entry)
            if record["collection"] != "memories":
                raise KeyError(entry)
            binding = sha256(canonical([*viewer.owner, source, entry, target])).hexdigest()
            row = db.execute("SELECT * FROM publications WHERE binding=?", (binding,)).fetchone()
            revision = row["revision"] if row else 0
            preview = {"title": title, "body": body, "group": group["name"],
                       "recipients": audience, "revision": revision}
            stamp = sha256(canonical(dict(record))).hexdigest()

            def sign(number):
                payload = canonical([binding, stamp, {**preview, "revision": number}])
                return hmac.new(catalog.preview_key, payload, sha256).hexdigest()

            expected = sign(revision)
            if confirmation is None:
                return {**preview, "confirmation": expected}
            if (row and hmac.compare_digest(confirmation, row["confirmation"])
                    and hmac.compare_digest(confirmation, sign(revision - 1))):
                return {"published": True, "revision": revision, "entry": row["entry"]}
            if not hmac.compare_digest(expected, confirmation):
                raise PreviewChanged("Publication changed. Preview again.")
            published = shared.save_entry(db, {"title": title, "body": body},
                                          row["entry"] if row else None)
            db.execute("""INSERT INTO publications VALUES (?, ?, ?, ?)
                ON CONFLICT(binding) DO UPDATE SET revision=excluded.revision,
                confirmation=excluded.confirmation""", (binding, published, revision + 1, expected))
            return {"published": True, "revision": revision + 1, "entry": published}
