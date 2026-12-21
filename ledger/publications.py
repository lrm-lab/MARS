"""Explicit, audience-bound publication of a hand-written conclusion."""
from collections import deque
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


REFERENCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS publication_details (
    entry TEXT NOT NULL REFERENCES publications(entry) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    metadata TEXT NOT NULL,
    PRIMARY KEY(entry, revision)
);
"""
SCHEMA += REFERENCE_SCHEMA


def declaration(data):
    metadata = {}
    if "references" in data:
        refs = data["references"]
        if not isinstance(refs, list) or len(refs) > 20:
            raise ValueError("Expected up to 20 references")
        seen = set()
        for ref in refs:
            if (not isinstance(ref, dict) or set(ref) != {"entry", "revision"}
                    or not isinstance(ref["entry"], str) or len(ref["entry"]) != 36
                    or ref["entry"] in seen or type(ref["revision"]) is not int or ref["revision"] < 1):
                raise ValueError("Expected distinct published entries and positive revisions")
            seen.add(ref["entry"])
        metadata["references"] = refs
    if "change_kind" in data or "effective_at" in data:
        if data.get("action") != "correct" or data.get("change_kind") not in ("correction", "update"):
            raise ValueError("Choose correction or update")
        metadata["change_kind"] = data["change_kind"]
        if "effective_at" in data:
            instant = event_timestamp(data["effective_at"])
            if not instant:
                raise ValueError("Expected an effective time")
            metadata["effective_at"] = instant
    return metadata


class PublicationGraph:
    """One space snapshot. No private identifiers, reasons or historical text."""
    def __init__(self, db):
        self.heads = {}
        self.details = {}
        for row in db.execute("""
                SELECT p.entry,p.revision,d.metadata FROM publications p
                JOIN entries e ON e.id=p.entry
                LEFT JOIN publication_details d ON d.entry=p.entry AND d.revision=p.revision
                WHERE e.collection='memories' AND e.space='default'"""):
            key, version, metadata = row[0], row[1], row[2]
            self.heads[key] = version
            if metadata:
                self.details[key] = json.loads(metadata)

    def refs(self, key):
        return self.details.get(key, {}).get("references", ())

    def validate(self, key, metadata):
        if self.refs(key) and "references" not in metadata:
            raise ValueError("Explicitly review or remove the references")
        pending = []
        for ref in metadata.get("references", ()):
            if self.heads.get(ref["entry"]) != ref["revision"]:
                raise PreviewChanged("Reference unavailable or changed. Preview again.")
            pending.append(ref["entry"])
        seen = set()
        while pending:
            node = pending.pop()
            if node == key:
                raise ValueError("Circular publication reference")
            if node not in seen:
                seen.add(node)
                pending.extend(r["entry"] for r in self.refs(node))

        # A source revision is immutable. Bind every reachable head, including
        # a missing head, so even a second change at the same depth is noticed.
        return sorted((node, self.heads.get(node)) for node in seen)

    def depths(self):
        # Traverse current edges outwards from every broken edge. A shortest
        # path is enough, even with multiple independent sources or a diamond.
        parents = {}
        depth = {}
        for key in self.details:
            for ref in self.refs(key):
                source = ref["entry"]
                if self.heads.get(source) != ref["revision"]:
                    depth[key] = 1
                else:
                    parents.setdefault(source, []).append(key)
        queue = deque(depth)
        while queue:
            node = queue.popleft()
            for dependent in parents.get(node, ()):
                if dependent not in depth:
                    depth[dependent] = depth[node] + 1
                    queue.append(dependent)
        return depth

    def annotate(self, items, space):
        depth = self.depths()
        for item in items:
            key = item["id"]
            if key not in self.heads:
                continue
            refs = []
            for ref in self.refs(key):
                version = self.heads.get(ref["entry"])
                if version is None:
                    refs.append(dict(ref, status="withdrawn"))
                else:
                    status = "current" if version == ref["revision"] else "changed"
                    refs.append(dict(ref, status=status, current_revision=version))
            details = self.details.get(key, {})
            for field in ("change_kind", "effective_at"):
                if field in details:
                    item[field] = details[field]
            item.update(references=refs, needs_review=key in depth, review_depth=depth.get(key, 0),
                        provenance=dict(space=space, entry=key, revision=self.heads[key]))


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
    metadata = {}
    if not withdrawal and not history and not handoff:
        metadata = declaration(data)
        fields.update(metadata)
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
            {k: v for k, v in data.items()
             if k not in metadata and k not in ("target", "entry", "confirmation", "event_time")})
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
        epoch = acl.execute("SELECT epoch FROM publication_writer_epochs WHERE space=?", (target,)).fetchone()
        generation = epoch[0] if epoch else 0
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
            preview.update(metadata)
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
                details = {d[0]: json.loads(d[1]) for d in db.execute("""
                    SELECT revision,metadata FROM publication_details WHERE entry=? AND revision>=?""",
                    (row["entry"], revision - 100))}
                for item in items:
                    item.update(details.get(item["version"], {}))
                for newer, older in zip(items, items[1:]):
                    if older["version"] + 1 == newer["version"] and older["ended_by"]:
                        newer["reason"] = older["ended_by"]["reason"]
                return {"entry": row["entry"], "version": revision, "items": items}
            if action:
                if not row or row["entry"] != data["entry"]:
                    raise PreviewChanged("Choose the original publication")
                preview.update(event, entry=row["entry"], expected_version=expected_version)
            stamp = sha256(canonical(dict(record))).hexdigest()

            def sign(number):
                payload = canonical([binding, generation, stamp, {**preview, "revision": number}])
                return hmac.new(catalog.preview_key, payload, sha256).hexdigest()

            # The stored token binds the request and (for references) a second
            # snapshot. A completed retry only returns its receipt, even when
            # a source subsequently changed. A new write checks both parts.
            expected = sign(revision)
            if (confirmation is not None and row and hmac.compare_digest(confirmation, row["confirmation"])
                    and hmac.compare_digest(confirmation.partition(".")[0], sign(revision - 1))):
                return receipt(row["entry"], revision, withdrawal)
            if not withdrawal and (row or metadata.get("references")):
                graph = PublicationGraph(db)
                heads = graph.validate(row["entry"] if row else None, metadata)
                if heads:
                    depths = graph.depths()
                    affected = [r["entry"] for r in metadata["references"] if r["entry"] in depths]
                    preview.update(review_entries=affected, needs_review=bool(affected),
                                   review_depth=min((depths[k] + 1 for k in affected), default=0))
                    state = canonical(["publication-references-v1", expected, heads, preview])
                    expected += "." + hmac.digest(catalog.preview_key, state, "sha256").hex()
            if handoff and revision != context["revision"]:
                raise PreviewChanged("Publication changed. Request a new proposal.")
            if action and (revision != expected_version or shared.need_entry(db, row["entry"])["collection"] != "memories"):
                raise PreviewChanged("Publication changed. Preview again.")
            if handoff:
                # Also recheck proposals issued before this validation existed.
                check_proposal_schedule(record, data)
            if confirmation is None:
                return {"review_entries": [], "needs_review": False, "review_depth": 0,
                        **preview, "confirmation": expected}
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
            if metadata:
                db.execute("INSERT INTO publication_details VALUES (?, ?, ?)",
                           (published, revision + 1, json.dumps(metadata)))
            return receipt(published, revision + 1, withdrawal)


def receipt(entry, revision, withdrawal):
    if withdrawal:
        return {"published": False, "withdrawn": True, "entry": entry, "revision": revision}
    return {"published": True, "entry": entry, "revision": revision}
