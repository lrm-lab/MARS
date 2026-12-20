"""Explicit, audience-bound publication of a hand-written conclusion."""
from contextlib import closing
from hashlib import sha256
import hmac
import json
from time import time
from . import revisions, schedule
from .knowledge import event_timestamp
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


def publication_binding(owner, source, entry, target):
    return sha256(canonical([*owner, source, entry, target])).hexdigest()


def proposal_proof(catalog, binding, audience, context, draft):
    # Domain separation: this is a handoff, never the publisher's confirmation.
    payload = canonical(["mars-proposal-v1", binding, audience, context, draft])
    return hmac.digest(catalog.preview_key, payload, "sha256").hex()


def check_proposal_schedule(record, draft):
    """Bound a machine proposal by its versioned source, not a claimed human message."""
    if draft.get("action") == "withdraw":
        return
    verdict = schedule.check_schedule(record["body"], title=draft["title"], body=draft["body"])
    if verdict in schedule.ERRORS:
        raise ValueError("Schedule conflicts with the current source. Review the proposal.")


def publish(viewer, source, entry, data):
    if not isinstance(data, dict):
        raise ValueError("Expected a destination and a manual conclusion")
    handoff = None
    if "proposal" in data:
        if (set(data) - {"confirmation"} != {"proposal", "context", "proof"}
                or not isinstance(data["proposal"], dict) or "confirmation" in data["proposal"]
                or "history" in data["proposal"] or not isinstance(data["context"], dict)
                or not isinstance(data["proof"], str) or not data["proof"].isascii()):
            raise ValueError("Invalid proposal")
        handoff = data
        data = dict(data["proposal"])
        if "confirmation" in handoff:
            data["confirmation"] = handoff["confirmation"]
    target = string(data.get("target"), "target", 36, True)
    history = set(data) == {"target", "history"} and data["history"] is True
    action = data.get("action")
    withdrawal = action == "withdraw"
    fields = {"target", "entry", "action", "expected_version", "reason"} if action else {"target"}
    # A shared event instant belongs to this version only. Do not infer it
    # from the private record, a previous version, or an Agent proposal.
    instant = ""
    if not withdrawal:
        fields.update(("title", "body"))
        if "event_time" in data and not history and not handoff:
            instant = event_timestamp(data["event_time"])
            if not instant:
                raise ValueError("Expected a confirmed event time in a graph group")
            fields.add("event_time")
    if not history and set(data) - {"confirmation"} != fields:
        raise ValueError("Expected a conclusion or a revision proposal")
    if action:
        expected_version, event, _ = revisions.revision_input(
            {k:v for k,v in data.items() if k not in ("target", "entry", "confirmation", "event_time")})
    title = "" if history or withdrawal else string(data["title"], "title", 200, True)
    body = "" if history or withdrawal else string(data["body"], "body", 4000, True)
    confirmation = data.get("confirmation")
    if "confirmation" in data and (not isinstance(confirmation, str) or not confirmation.isascii()):
        raise ValueError("Invalid confirmation")

    catalog = viewer.catalog
    # Keep the roster fixed through the target commit. The private record stays
    # in its original DB. Neither its ID nor its text appears in the group view.
    with closing(catalog.connect()) as acl, acl:
        catalog.begin_write(acl, target)
        private = viewer.require_space(acl, source)
        group = viewer.require_space(acl, target)
        if (private["kind"] != "user" or not private["owns"]
                or group["kind"] != "shared" or group["role"] != "write"):
            raise KeyError(target)
        if instant and target not in getattr(catalog, "graph_groups", ()):
            raise ValueError("Event time requires a graph group")
        audience = recipients(acl, target)
        with catalog.publication_records(acl, source, target, entry) as (record, shared, db, private_version):
            binding = publication_binding(viewer.owner, source, entry, target)
            if handoff:
                context = handoff["context"]
                proof = proposal_proof(catalog, binding, audience, context, handoff["proposal"])
                if (not hmac.compare_digest(proof, handoff["proof"]) or context["source"] != entry
                        or context["version"] != private_version or context["action"] != (action or "publish")
                        or time() >= context["expires_at"]):
                    raise PreviewChanged("Proposal changed. Request a new proposal.")
            # A private withdrawal must not strand a separately confirmed publication.
            if record["collection"] != "memories" and not (
                    record["collection"] == "withdrawn" and (history or withdrawal)):
                raise KeyError(entry)
            row = db.execute("SELECT * FROM publications WHERE binding=?", (binding,)).fetchone()
            revision = row["revision"] if row else 0
            preview = {"title": title, "body": body, "group": group["name"],
                       "recipients": audience, "revision": revision}
            if instant:
                preview["event_time"] = instant
            if handoff:
                preview["proposal_context"] = context
            if history:
                if not row:
                    return {"items": []}
                current = shared.need_entry(db, row["entry"])
                items = []
                if current["collection"] == "memories":
                    items.append({"version": revision, "state": "current", "title": current["title"],
                                  "body": current["body"], "recorded_from": current["updated_at"]})
                for past in db.execute("""SELECT * FROM versions WHERE entry=?
                        ORDER BY revision DESC LIMIT 100""", (row["entry"],)):
                    old = json.loads(past["snapshot"])
                    if old["collection"] == "memories" and old["body"]:
                        items.append({"version": past["revision"], "state": "historical",
                                      "title": old["title"], "body": old["body"],
                                      "recorded_from": old["updated_at"], "recorded_until": past["change_time"],
                                      "ended_by": old.get("_change")})
                return {"entry": row["entry"], "version": revision, "items": items}
            if action:
                if not row or row["entry"] != data["entry"]:
                    raise PreviewChanged("Choose the original publication")
                preview.update(event, entry=row["entry"], expected_version=expected_version)
            stamp = sha256(canonical(dict(record))).hexdigest()

            def sign(number):
                payload = canonical([binding, stamp, {**preview, "revision": number}])
                return hmac.new(catalog.preview_key, payload, sha256).hexdigest()

            expected = sign(revision)
            if (confirmation is not None and row and hmac.compare_digest(confirmation, row["confirmation"])
                    and hmac.compare_digest(confirmation, sign(revision - 1))):
                return receipt(row["entry"], revision, withdrawal)
            if handoff and revision != context["revision"]:
                raise PreviewChanged("Publication changed. Request a new proposal.")
            if action and (revision != expected_version or shared.need_entry(db, row["entry"])["collection"] != "memories"):
                raise PreviewChanged("Publication changed. Preview again.")
            if handoff:
                # Also recheck proposals issued before this validation existed.
                check_proposal_schedule(record, data)
            if confirmation is None:
                return {**preview, "confirmation": expected}
            if not hmac.compare_digest(expected, confirmation):
                raise PreviewChanged("Publication changed. Preview again.")
            content = {"title": title, "body": body, "event_time": instant}
            if action:
                published = row["entry"]
                revisions.change(db, shared, published, content,
                                 {**event, "client": "publisher"})
            else:
                if row:
                    # A fresh, independently confirmed publication after a withdrawal.
                    db.execute("UPDATE entries SET collection='memories' WHERE id=? AND collection='withdrawn'",
                               (row["entry"],))
                published = shared.save_entry(db, content,
                                              row["entry"] if row else None)
            db.execute("""INSERT INTO publications VALUES (?, ?, ?, ?)
                ON CONFLICT(binding) DO UPDATE SET revision=excluded.revision,
                confirmation=excluded.confirmation""", (binding, published, revision + 1, expected))
            return receipt(published, revision + 1, withdrawal)


def receipt(entry, revision, withdrawal):
    if withdrawal:
        return {"published": False, "withdrawn": True, "entry": entry, "revision": revision}
    return {"published": True, "entry": entry, "revision": revision}
