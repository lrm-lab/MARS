"""Opt-in synthetic staging trial. The signed principal is an Agent, never a DM sender."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
from time import time
from urllib.parse import parse_qs
from uuid import UUID, uuid5

from . import revisions, staging_tools
from .coforge_app import APP_PREFIX, ID
from .coforge_identity import InvalidAgentToken
from .scoped import RequestError, uuid_argument
from .store import string

ISSUER = "https://staging.coforge.cn/oidc"
PREFIX = APP_PREFIX + "/private/"
BODY = {"type": "string", "minLength": 1, "maxLength": 2000}


def actions(extended=False):
    def spec(name, description, effect, fields, required):
        return {"name": "private." + name, "description": description, "effect": effect,
                "endpoint": {"method": "GET" if effect == "read" else "POST", "path": "/private/" + name},
                "idempotency": {"read": "safe", "create": "key_required", "update": "non_idempotent"}[effect],
                **({"idempotency_header": "Idempotency-Key"} if effect == "create" else {}),
                "required_scopes": [], "input_schema": {"type": "object", "properties": fields,
                                                        "required": required, "additionalProperties": False}}

    base = [
        spec("remember", "Dedicated QA only. Save one synthetic fact privately, never publish.",
             "create", {"body": BODY}, ["body"]),
        spec("recall", "Dedicated QA only. Find current private facts by short keyword. No history.",
             "read", {"q": {"type": "string", "minLength": 1, "maxLength": 100}}, ["q"]),
        spec("revise", "Dedicated QA only. On explicit instruction correct (full body) or withdraw a private fact."
             " Published copies require separate publisher confirmation.", "update",
             {"id": ID, "expected_version": {"type": "integer", "minimum": 1},
              "action": {"type": "string", "enum": ["correct", "withdraw"]},
              "reason": {"type": "string", "minLength": 1, "maxLength": 500}, "body": BODY},
             ["id", "expected_version", "action", "reason"]),
    ]
    return base + staging_tools.actions(spec) if extended else base


def configure(env, app, path=Path("/run/secrets/mars_private_trial")):
    extended = "MARS_PRIVATE_TOOLS" in env
    if extended and (env["MARS_PRIVATE_TOOLS"] != "enabled" or "MARS_PRIVATE_TRIAL" not in env):
        raise ValueError("Extended tools require the dedicated staging overlay")
    if "MARS_PRIVATE_TRIAL" not in env:
        return {}
    if (env["MARS_PRIVATE_TRIAL"] != "enabled" or env.get("MARS_MODE") != "hosted"
            or env.get("COFORGE_ISSUER") != ISSUER or env.get("COFORGE_CLIENT_ID") != "mars-staging"
            or app["app_origin"] != "https://mars-staging.coforge.cn"):
        raise ValueError("Private trial requires the staging deployment")
    rows = json.loads(path.read_text())
    if not isinstance(rows, list) or not 1 <= len(rows) <= 8:
        raise ValueError("Expected dedicated staging bindings")
    bindings = {}
    spaces = set()
    for row in rows:
        ids = {"workspace", "owner", "agent", "space", "group"}
        if not isinstance(row, dict) or row.keys() != ids | {"expires_at"}:
            raise ValueError("Invalid trial binding")
        for key in ids:
            uuid_argument(row[key], key)
        until = row["expires_at"]
        if type(until) is not int or until > time() + 86400:
            raise ValueError("Trial expiry must be within 24 hours")
        if row["agent"] in bindings or row["space"] in spaces or row["space"] == row["group"]:
            raise ValueError("Use one dedicated Agent per private space")
        bindings[row["agent"]] = row
        spaces.add(row["space"])
    app["actions"].extend(actions(extended))
    return bindings


def authorize(db, row):
    # The same group lock as BrowserSpaces.grant is held through the private commit.
    allowed = db.execute("""SELECT 1 FROM browser_personal_spaces p
        JOIN spaces s ON s.id=p.space AND s.kind='user' AND s.workspace=p.workspace
        JOIN browser_personal_spaces g ON g.issuer=p.issuer AND g.workspace=p.workspace AND g.member=p.member
        JOIN spaces t ON t.id=g.space AND t.kind='shared' AND t.workspace=g.workspace
        JOIN browser_space_agents a ON a.space=g.space AND a.role='write'
        JOIN browser_app_readers r ON r.space=g.space AND r.member=a.member
        WHERE p.issuer=? AND p.workspace=? AND p.member=? AND p.space=? AND g.space=? AND a.member=?""",
        (ISSUER, row["workspace"], row["owner"], row["space"], row["group"], row["agent"])).fetchone()
    if not allowed:
        raise RequestError(403, "Private trial denied")


def invoke(handler, name, query):
    catalog = handler.server.catalog
    try:
        issuer, workspace, agent = catalog.coforge.verify(handler.headers.get("Authorization", ""))
    except InvalidAgentToken:
        raise RequestError(403, "Private trial denied") from None
    row = catalog.private_trial.get(agent)
    if not row or issuer != ISSUER or workspace != row["workspace"] or time() >= row["expires_at"]:
        raise RequestError(403, "Private trial denied")
    extra = name in staging_tools.NAMES
    if extra:
        if not any(a["name"] == "private." + name for a in handler.server.app_manifest["actions"]):
            raise RequestError(404, "Unknown trial action")
        data = staging_tools.arguments(handler, name, query)
    elif name == "recall" and handler.command == "GET":
        params = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=1)
        data = string(params.get("q", [None])[0], "q", 100, True)
    elif name in ("remember", "revise") and handler.command == "POST" and not query:
        data = handler.read_memory()
        if not isinstance(data, dict):
            raise ValueError("Expected a private action")
    else:
        raise RequestError(404, "Unknown trial action")
    # No request body or identity hints from the caller select an owner or a destination.
    scope = json.dumps([issuer, workspace, row["owner"], agent, row["space"], row["group"]])
    source = "qa-" + sha256(scope.encode()).hexdigest()[:32]
    with closing(catalog.connect()) as acl, acl:
        catalog.begin_write(acl, row["group"])
        authorize(acl, row)
        if name in ("publication", "propose"):
            return staging_tools.publication(catalog, acl, row, source, issuer, name, data)
        store = catalog.store(row["space"])
        with catalog.locked_records(acl, row["space"]) as db:
            if time() >= row["expires_at"]:
                raise RequestError(403, "Private trial denied")
            if extra:
                result = staging_tools.execute(store, db, source, name, data,
                                               handler.headers.get("Idempotency-Key", ""))
                if time() >= row["expires_at"]:
                    raise RequestError(403, "Private trial denied")
                return {"visibility": "private", **result}
            if name == "recall":
                hits = store.search(collection="memories", source=source, query=data, limit=8, connection=db)
                items = []
                for hit in hits["items"]:
                    entry = store.get(hit["id"], connection=db)
                    items.append({key: entry[key] for key in ("id", "version", "body", "updated_at")})
                return {"visibility": "private", "items": items}
            if name == "remember":
                return remember(store, db, source, data, handler.headers.get("Idempotency-Key", ""))
            return revise(store, db, source, data)


def content(data):
    body = string(data.get("body"), "body", 2000, True)
    return {"title": body[:120], "body": body}


def remember(store, db, source, data, key):
    if set(data) != {"body"} or not re.fullmatch(r"[!-~]{1,128}", key):
        raise ValueError("Expected a body and idempotency key")
    fields = content(data)
    request = str(uuid5(UUID(hex=source[3:]), key))
    digest = sha256(fields["body"].encode()).hexdigest()
    previous = db.execute("SELECT payload_digest,entry FROM scoped_creates WHERE request_id=?", (request,)).fetchone()
    if previous:
        if (previous["payload_digest"] != digest
                or store.need_entry(db, previous["entry"])["source"] != source):
            raise revisions.Conflict("Idempotency key already used")
        entry = previous["entry"]
        if revisions.version_number(db, entry) != 1:
            raise revisions.Conflict("Private record changed")
    else:
        entry = store.save_entry(db, {**fields, "source": source})
        db.execute("INSERT INTO scoped_creates VALUES (?, ?, ?)", (request, digest, entry))
    return {"visibility": "private", "id": entry, "version": 1, "state": "current"}


def revise(store, db, source, data):
    key = uuid_argument(data.pop("id", None), "id")
    if "title" in data:
        raise ValueError("Private trial derives the title from the body")
    expected, event, edit = revisions.revision_input(data)
    row = store.need_entry(db, key)
    if row["collection"] != "memories" or row["source"] != source or row["space"] != "default":
        raise KeyError(key)
    if revisions.version_number(db, key) != expected:
        raise revisions.Conflict("Recall the latest private version")
    revisions.change(db, store, key, content(edit) if edit else {}, {**event, "client": "staging-trial"})
    return {"visibility": "private", "id": key, "version": expected + 1,
            "state": "current" if edit else "withdrawn"}
