"""Extra actions for the isolated staging trial. No owner impersonation or model calls."""
from hashlib import sha256
import re
from time import time
from urllib.parse import parse_qs
from uuid import UUID, uuid5

from . import publications, revisions
from .coforge_app import ID
from .knowledge import normalize
from .scoped import RequestError, uuid_argument
from .store import string

NAMES = {"read", "history", "working", "synthesize", "publication", "propose"}
VERSION = {"type": "integer", "minimum": 1}
TITLE = {"type": "string", "minLength": 1, "maxLength": 200}


def actions(spec):
    return [
        spec("read", "Read a current private fact or topic. Only for explicit audits pass a fact version.",
             "read", {"id": ID, "version": VERSION}, ["id"]),
        spec("history", "Explicit private audit only, includes superseded and withdrawn facts. Never use for recall.",
             "read", {"q": {"type": "string", "minLength": 1, "maxLength": 100},
                      "offset": {"type": "integer", "minimum": 0, "maximum": 10000}}, ["q"]),
        spec("working", "Briefing of this writer's current private facts, pinned first then recent.",
             "read", {}, []),
        spec("synthesize", "Create a private extractive topic from 3-12 independent current facts with versions.",
             "create", {"title": TITLE, "sources": {"type": "array", "minItems": 3, "maxItems": 12,
                 "items": {"type": "object", "properties": {"id": ID, "version": VERSION},
                           "required": ["id", "version"], "additionalProperties": False}}}, ["title", "sources"]),
        spec("publication", "Check this private fact's publication status in the dedicated group. No history.",
             "read", {"id": ID}, ["id"]),
        spec("propose", "Prepare a private proposal only. The original publisher must preview and confirm in MARS.",
             "update", {"id": ID, "expected_version": VERSION, "revision": {"type": "integer", "minimum": 0},
                        "action": {"type": "string", "enum": ["publish", "correct", "withdraw"]},
                        "title": TITLE, "body": {"type": "string", "minLength": 1, "maxLength": 4000},
                        "reason": {"type": "string", "minLength": 1, "maxLength": 500}},
             ["id", "expected_version", "revision", "action"]),
    ]


def arguments(handler, name, query):
    if name in ("synthesize", "propose"):
        if handler.command != "POST" or query:
            raise RequestError(404, "Unknown trial action")
        data = handler.read_memory()
        if not isinstance(data, dict):
            raise ValueError("Expected object")
        return data
    if handler.command != "GET":
        raise RequestError(404, "Unknown trial action")
    fields = {"read": {"id", "version"}, "history": {"q", "offset"}, "working": set(), "publication": {"id"}}
    params = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
    if params.keys() - fields[name] or any(len(v) != 1 for v in params.values()):
        raise ValueError("Unexpected parameters")
    return {key: val[0] for key, val in params.items()}


def owned(db, source, key, collections=("memories",)):
    row = db.execute("SELECT * FROM entries WHERE id=? AND source=? AND space='default'", (key, source)).fetchone()
    if not row or row["collection"] not in collections:
        raise KeyError(key)
    return row


def fact(db, row):
    return {"id": row["id"], "body": row["body"], "version": revisions.version_number(db, row["id"]),
            "updated_at": row["updated_at"], "state": "current"}


def execute(store, db, source, name, data, request):
    if name == "working":
        rows = db.execute("""SELECT * FROM entries WHERE source=? AND space='default' AND collection='memories'
            ORDER BY pinned DESC,updated_at DESC,id LIMIT 8""", (source,))
        return {"items": [dict(fact(db, row), pinned=bool(row["pinned"])) for row in rows]}
    if name == "history":
        result = revisions.search_history(store, "default", string(data.get("q"), "q", 100, True),
                                          source=source, limit=8, offset=data.get("offset", 0), connection=db)
        for item in result["items"]:
            item.pop("space")
            item.pop("ended_by", None)
        return result
    if name == "synthesize":
        return synthesize(store, db, source, data, request)
    key = uuid_argument(data.get("id"), "id")
    if "version" in data:
        item = revisions.read_version(store, "default", key, data["version"], source=source, connection=db)
        return {k: item[k] for k in ("id", "body", "version", "state", "head_version", "head_state",
                                      "recorded_from", "recorded_until")}
    row = owned(db, source, key, ("memories", "topics"))
    return topic(db, source, row) if row["collection"] == "topics" else fact(db, row)


def topic(db, source, row):
    # A changed or withdrawn source invalidates the whole extract, including retries.
    refs = []
    for link in db.execute("SELECT * FROM topic_sources WHERE topic=? ORDER BY position", (row["id"],)):
        item = owned(db, source, link["memory"])
        if item["updated_at"] != link["stamp"]:
            raise revisions.Conflict("Topic source changed")
        refs.append({"id": item["id"], "version": revisions.version_number(db, item["id"])})
    if not 3 <= len(refs) <= 12:
        raise KeyError(row["id"])
    return {**fact(db, row), "title": row["title"], "sources": refs, "kind": "extractive_topic"}


def synthesize(store, db, source, data, key):
    if set(data) != {"title", "sources"} or not re.fullmatch(r"[!-~]{1,128}", key):
        raise ValueError("Expected a title, sources and idempotency key")
    title = string(data["title"], "title", 200, True)
    refs = data["sources"]
    if not isinstance(refs, list) or not 3 <= len(refs) <= 12:
        raise ValueError("Expected 3-12 sources")
    items = []
    for ref in refs:
        if (not isinstance(ref, dict) or set(ref) != {"id", "version"}
                or type(ref["version"]) is not int or ref["version"] < 1):
            raise ValueError("Expected a versioned source")
        item = owned(db, source, uuid_argument(ref["id"], "id"))
        if revisions.version_number(db, item["id"]) != ref["version"]:
            raise revisions.Conflict("Read current versions")
        items.append(item)
    if (len({normalize(item["body"]) for item in items}) != len(items)
            or len({item["origin"] or item["id"] for item in items}) != len(items)):
        raise ValueError("Expected independent facts")

    request = str(uuid5(UUID(hex=source[3:]), "topic\n" + key))
    digest = sha256(publications.canonical([title, refs])).hexdigest()
    previous = db.execute("SELECT * FROM scoped_creates WHERE request_id=?", (request,)).fetchone()
    if previous:
        if previous["payload_digest"] != digest:
            raise revisions.Conflict("Idempotency key already used")
        entry = previous["entry"]
    else:
        body = "\n".join(f"[{i}] {item['body'][:460]}" for i, item in enumerate(items, 1))
        entry = store.save_entry(db, dict(source=source, title=title, body=body, collection="topics"))
        for pos, item in enumerate(items, 1):
            db.execute("INSERT INTO topic_sources VALUES (?,?,?,?)", (entry, item["id"], item["updated_at"], pos))
        db.execute("INSERT INTO scoped_creates VALUES (?,?,?)", (request, digest, entry))
    return topic(db, source, owned(db, source, entry, ("topics",)))


def publication(catalog, acl, row, source, issuer, name, data):
    """Hold the grant lock through both reads. Never create or sign a publication here."""
    key = uuid_argument(data.get("id"), "id")
    target = row["group"]
    audience = publications.recipients(acl, target)
    owner = (issuer, row["workspace"], row["owner"])
    binding = publications.publication_binding(owner, row["space"], key, target)
    with catalog.locked_records(acl, row["space"]) as db:
        private = owned(db, source, key, ("memories", "withdrawn"))
        version = revisions.version_number(db, key)
    with catalog.locked_records(acl, target) as db:
        pub = db.execute("""SELECT p.entry,p.revision,e.collection FROM publications p
            JOIN entries e ON e.id=p.entry WHERE binding=?""", (binding,)).fetchone()
    if time() >= row["expires_at"]:
        raise RequestError(403, "Private trial denied")
    active = bool(pub and pub["collection"] == "memories")
    revision = pub["revision"] if pub else 0
    result = {"visibility": "private", "id": key, "version": version, "target": target,
              "published": active, "revision": revision, "entry": pub["entry"] if pub else None,
              "state": "withdrawn" if private["collection"] == "withdrawn" else "current"}
    if name == "publication":
        return result
    action = data.get("action")
    fields = {"id", "action", "expected_version", "revision"}
    if action != "withdraw":
        fields.update(("title", "body"))
    if action != "publish":
        fields.add("reason")
    if (action not in ("publish", "correct", "withdraw") or set(data) != fields
            or type(data["expected_version"]) is not int or type(data["revision"]) is not int):
        raise ValueError("Invalid proposal")
    if (version != data["expected_version"] or revision != data["revision"]
            or active == (action == "publish") or (private["collection"] == "withdrawn" and action != "withdraw")):
        raise revisions.Conflict("Read current publication status")
    draft = {"target": target}
    if action != "withdraw":
        draft.update(title=string(data["title"], "title", 200, True), body=string(data["body"], "body", 4000, True))
    if action != "publish":
        draft.update(action=action, entry=pub["entry"], expected_version=revision,
                     reason=string(data["reason"], "reason", 500, True))
    publications.check_proposal_schedule(private, draft)
    context = dict(source=key, version=version, revision=revision, action=action, expires_at=row["expires_at"])
    handoff = dict(proposal=draft, context=context,
                   proof=publications.proposal_proof(catalog, binding, audience, context, draft))
    return dict(result, proposal=handoff, recipient_grants=len(audience), requires_publisher_confirmation=True)
