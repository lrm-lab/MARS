"""Portal-only history for direct notes. Never mount on device, group or App routes."""
from contextlib import closing
import hmac
import json
import re

from . import revisions
from .knowledge import Knowledge, event_timestamp


def direct(row):
    return (row["space"] == "default" and row["collection"] == "memories"
            and (row["source"] in ("", "coforge-dm")
                 or re.fullmatch(r"dm-(product|development)-[a-z2-7]{25}", row["source"])))


class PersonalFacts(Knowledge):
    def __init__(self, store, source):
        super().__init__(store)
        # Partition before alias resolution, claim grouping and replay. Two bindings
        # with the same display purpose need not represent the same conversation.
        self.source = source

    def read(self, space, *, active_only=False, connection=None, axis="event", cutoff=""):
        # Start with live, owner-visible notes only. A withdrawn note disappears on both axes.
        rows = connection.execute("""SELECT e.*, p.metadata,
            (SELECT v.snapshot FROM versions v WHERE v.entry=e.id AND v.change_time>?
             ORDER BY v.revision LIMIT 1) AS prior
            FROM entries e LEFT JOIN knowledge_profiles p ON p.entry=e.id AND p.stamp=e.updated_at
            WHERE e.space=? AND e.source=? AND e.collection='memories'
              AND EXISTS (SELECT 1 FROM scoped_creates c WHERE c.entry=e.id)
              AND NOT EXISTS (SELECT 1 FROM consolidated_memories d WHERE d.duplicate=e.id)
            ORDER BY e.created_at,e.id""", (cutoff if axis == "recorded" and cutoff else None, space, self.source))
        items = []
        for row in rows:
            if not direct(row):
                continue
            if row["prior"]:
                item = json.loads(row["prior"])
                if not direct(item) or item["id"] != row["id"] or item["source"] != row["source"]:
                    raise KeyError("Invalid version")
                item["metadata"] = None  # Do not apply today's annotations to older text.
            else:
                item = self.store.unpack(row)
            # A correction without an explicit event must not backdate the replacement text.
            item["created_at"] = item["updated_at"]
            items.append(item)
        return self.collect(items, axis, cutoff)


def snapshot(store, db, key, number, source):
    item = revisions.read_version(store, "default", key, number, connection=db)
    if not direct(item) or item["source"] != source:
        raise KeyError(key)
    return {k: item[k] for k in ("version", "title", "body", "recorded_from", "recorded_until")}


def review(viewer, space, key, data):
    catalog = viewer.catalog
    if viewer.owner[1:] not in catalog.personal_accounts:
        raise KeyError(space)
    if not isinstance(data, dict) or type(data.get("head")) is not int:
        raise ValueError("Expected current version")
    with closing(catalog.connect()) as acl, acl:
        catalog.begin_write(acl, space)
        private = viewer.require_space(acl, space)
        if private["kind"] != "user" or not private["owns"]:
            raise KeyError(space)
        store = catalog.store(space)
        with catalog.locked_records(acl, space) as db:
            if db is acl:
                # PostgreSQL shares one transaction and pool slot. Pin the owner row under
                # READ COMMITTED as well as the Space lock. SQLite holds BEGIN IMMEDIATE.
                with catalog.catalog_view(space, db) as check:
                    if not check.execute("""SELECT 1 FROM browser_personal_spaces
                            WHERE space=? AND issuer=? AND workspace=? AND member=? FOR SHARE""",
                            (space, *viewer.owner)).fetchone():
                        raise KeyError(space)
            note = store.need_entry(db, key)
            if not direct(note) or not db.execute(
                    "SELECT 1 FROM scoped_creates WHERE entry=?", (key,)).fetchone():
                raise KeyError(key)
            head = revisions.version_number(db, key)
            if head != data["head"]:
                raise revisions.Conflict("Reload the current note")
            source = note["source"]
            purpose = source.split("-")[1] if source.startswith("dm-") else source or "owner"
            context = [viewer.owner, space, key, head, source]

            def seal(*values):
                return hmac.digest(catalog.preview_key, json.dumps([context, *values]).encode(), "sha256").hex()

            def confirm(token):
                supplied = data.get("confirmation")
                if not isinstance(supplied, str) or not hmac.compare_digest(supplied.encode(), token.encode()):
                    raise revisions.Conflict("Preview changed")

            action = data.get("action")
            if action in ("compare", "restore"):
                fields = {"head", "action", "version"}
                if action == "restore":
                    fields.add("confirmation")
                number = data.get("version")
                if set(data) != fields or type(number) is not int or not 1 <= number < head:
                    raise ValueError("Choose an earlier version")
                old = snapshot(store, db, key, number, source)
                current = snapshot(store, db, key, head, source)
                token = seal("restore", old, current)
                if action == "compare":
                    return dict(purpose=purpose, previous=old, current=current, confirmation=token)
                confirm(token)
                return revisions.revise(store, "default", key, dict(
                    action="correct", title=old["title"], body=old["body"], expected_version=head,
                    expected_body_length=len(current["body"]), reason=f"Owner restored title and body from v{number}"),
                    client="personal-web", scoped=True, connection=db)

            facts = PersonalFacts(store, source)
            if action == "timeline" and data.keys() == {"head", "action", "axis", "until", "offset"}:
                axis, offset = data["axis"], data["offset"]
                if type(offset) is not int or not 0 <= offset <= 100000:
                    raise ValueError("Invalid offset")
                cutoff = event_timestamp(data["until"])
                # A recorded-time view must never substitute a later head for an absent note.
                selected = None
                if axis == "recorded" and cutoff:
                    row = db.execute("""SELECT revision FROM versions WHERE entry=? AND change_time>?
                        ORDER BY revision LIMIT 1""", (key, cutoff)).fetchone()
                    selected = snapshot(store, db, key, row[0] if row else head, source)
                    if selected["recorded_from"] > cutoff:
                        return dict(items=[], total=0, selected=None, purpose=purpose)
                page = facts.timeline("default", entry=key, axis=axis, until=cutoff, offset=offset, connection=db)
                return dict(page, selected=selected, purpose=purpose)

            if action in ("preview", "resolve"):
                fields = {"action", "head", "conflict", "resolution", "revision"}
                if action == "resolve":
                    fields.add("confirmation")
                if set(data) != fields or not all(isinstance(data[k], str) and data[k]
                                                  for k in ("revision", "resolution", "conflict")):
                    raise ValueError("Review the current conflict")
                # A decision followed by its undo can reproduce the same visible graph.
                history = db.execute("SELECT count(*) FROM review_events WHERE conflict=?",
                                     (data["conflict"],)).fetchone()[0]
                token = seal("resolve", data["conflict"], data["resolution"], data["revision"], history)
                if action == "resolve":
                    confirm(token)
                try:
                    result = facts.review("default", data["conflict"], data["resolution"],
                                          preview=action == "preview", expected=data["revision"],
                                          entry=key, connection=db)
                except (KeyError, ValueError):
                    raise revisions.Conflict("Review current evidence and decisions") from None
                if action == "preview":
                    return dict(result, confirmation=token)
                return dict(resolution=result["resolution"])
            raise ValueError("Unknown review request")
