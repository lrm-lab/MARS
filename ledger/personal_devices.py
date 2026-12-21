"""Independent devices paired by the signed-in owner of one hosted personal Space."""
from contextlib import closing, ExitStack
from hashlib import sha256
import json
import re
from urllib.parse import parse_qs
from uuid import UUID, uuid4

from . import revisions
from .store import personal_filter

ROUTE = re.compile(r"/v1/personal/([a-f0-9-]{36})/entries(?:/([a-f0-9-]{36}))?")
WRITE_ROUTE = re.compile(r"/v1/personal-write/([a-f0-9-]{36})/entries(?:/([a-f0-9-]{36})(/revise)?)?")


def configure(env, app):
    if "MARS_PERSONAL_WRITES" in env and (env["MARS_PERSONAL_WRITES"] != "enabled"
                                          or env.get("MARS_PERSONAL_CLIENTS") != "enabled"):
        raise ValueError("Personal writes require the approved hosted personal clients")
    if "MARS_PERSONAL_CLIENTS" not in env and "MARS_PERSONAL_ACCOUNTS" not in env:
        return frozenset()
    pairs = [tuple(item.split(":")) for item in env.get("MARS_PERSONAL_ACCOUNTS", "").split(",")]
    if (env.get("MARS_PERSONAL_CLIENTS") != "enabled" or env.get("MARS_MODE") != "hosted"
            or env.get("COFORGE_ISSUER") != "https://staging.coforge.cn/oidc"
            or env.get("COFORGE_CLIENT_ID") != "mars-staging"
            or app["app_origin"] != "https://mars-staging.coforge.cn"
            or not 1 <= len(pairs) <= 8 or len(set(pairs)) != len(pairs)
            or any(len(pair) != 2 or any(str(UUID(key)) != key for key in pair) for pair in pairs)):
        raise ValueError("Expected explicit staging workspace and owner pairs")
    return frozenset(pairs)


def pairing_code(space, token):
    # The browser sees only the fingerprint. It cannot be used as a bearer.
    return "M1." + space + "." + sha256(token.encode()).hexdigest()


def owner_label(owner, name):
    return "coforge-user:" + sha256(json.dumps((*owner, name)).encode()).hexdigest()


def writer_code(space, token):
    proof = sha256(("personal-write:" + space + ":" + token).encode()).hexdigest()
    return "M2." + space + "." + proof


def fingerprint(code):
    # Separate this credential namespace from other Space grants.
    return sha256(("personal-device:" + code).encode()).hexdigest()


def register(db, owner, space, code, role="personal"):
    prefix = {"personal": "M1", "personal-write": "M2"}[role]
    if not isinstance(code, str) or not re.fullmatch(prefix + r"\." + re.escape(space) + r"\.[0-9a-f]{64}", code):
        raise ValueError("Use the code from this Space")
    key = str(uuid4())
    changed = db.execute("""INSERT INTO credentials(id,token_digest,subject,space,role)
        VALUES (?,?,?,?,?) ON CONFLICT(token_digest) DO NOTHING""",
                         (key, fingerprint(code), owner, space, role)).rowcount
    if not changed:
        raise revisions.Conflict("Device already connected")
    return {"credential": key, "space": space, "role": role}


def require_writer(catalog, db, owner, space, credential):
    """Recheck a grant by ID only inside a trusted caller's Space-locked transaction.
    This does not authenticate a device or authorize any group operation.
    """
    if not catalog.personal_writes or owner[1:] not in catalog.personal_accounts or owner[0] != catalog.coforge.issuer:
        raise PermissionError
    row = db.execute("""SELECT c.id, c.subject, p.name FROM credentials c
        JOIN browser_personal_clients b ON b.credential=c.id
        JOIN browser_personal_spaces p ON p.space=c.space
        JOIN spaces s ON s.id=c.space AND s.workspace=p.workspace
        WHERE c.id=? AND c.role='personal-write' AND c.space=? AND c.subject=s.owner
          AND s.kind='user' AND p.issuer=? AND p.workspace=? AND p.member=?""",
                     (credential, space, *owner)).fetchone()
    if not row or row["subject"] != owner_label(owner, row["name"]):
        raise PermissionError
    return row["id"]


def writer(catalog, space, token):
    with closing(catalog.connect()) as db:
        row = db.execute("""SELECT c.id, p.issuer, p.workspace, p.member FROM credentials c
            JOIN browser_personal_spaces p ON p.space=c.space
            WHERE c.token_digest=? AND c.space=? AND c.role='personal-write'""",
                         (fingerprint(writer_code(space, token)), space)).fetchone()
        if not row:
            raise PermissionError
        owner = row["issuer"], row["workspace"], row["member"]
        return owner, require_writer(catalog, db, owner, space, row["id"])


def write(catalog, space, key, grant, data):
    owner, credential = grant

    def authorize(acl, enabled):
        require_writer(catalog, acl, owner, space, credential)
        if enabled and key and isinstance(data, dict) and data.get("action") == "correct":
            from .note_access import correction
            return correction(catalog, acl, owner, space, credential, key, data.get("expected_version"))

    return _commit(catalog, space, key, data, "personal-device", authorize)


def write_browser(viewer, space, key, data):
    catalog = viewer.catalog

    def authorize(acl, enabled):
        row = viewer.require_space(acl, space)
        if (row["kind"] != "user" or not row["owns"]
                or row["label"] != owner_label(viewer.owner, row["name"])
                or (key and viewer.owner[1:] not in catalog.personal_accounts)):
            raise KeyError(space)
        if hasattr(acl, "conn"):
            # Also serialize a direct change of the owner binding on PostgreSQL.
            if not acl.execute("""SELECT 1 FROM browser_personal_spaces
                    WHERE space=? AND issuer=? AND workspace=? AND member=? AND name=? FOR SHARE""",
                    (space, *viewer.owner, row["name"])).fetchone():
                raise KeyError(space)

    result = _commit(catalog, space, key, data, "personal-web", authorize)
    return result if key else {"id": result["id"]}


def _commit(catalog, space, key, data, client, authorize):
    """Recheck the authenticated channel before both receipt lookup and mutation."""
    from .scoped import save_memory
    store = catalog.store(space)
    # Keep the ACL lock through the record commit on SQLite and reuse one PG session.
    with ExitStack() as locks, store.connect(write=True) as records:
        with catalog.dm_commit_view(space, records, locks) as acl:
            enabled = client == "personal-device" and catalog.note_access and catalog.dm_pair
            catalog.begin_write(acl, space, *([("dm-grant", space)] if enabled else []))
            source = authorize(acl, enabled)
        if key:
            result = revisions.revise(store, "default", key, data, client=client,
                                      scoped=True, connection=records, dm_source=source)
            if source:
                from time import time
                if time() >= catalog.dm_pair.expires_at:
                    raise PermissionError
            return result
        if not isinstance(data, dict) or data.keys() != {"request_id", "title", "body"}:
            raise ValueError("Expected a new note")
        entry = save_memory(store, data, connection=records)["id"]
        return dict(id=entry, version=revisions.version_number(records, entry), state="current")


def authorized(catalog, space, token):
    with closing(catalog.connect()) as db:
        row = db.execute("""SELECT c.id, p.workspace, p.member FROM credentials c
            JOIN browser_personal_clients b ON b.credential=c.id
            JOIN browser_personal_spaces p ON p.space=c.space
            JOIN spaces s ON s.id=c.space AND s.workspace=p.workspace
            WHERE c.token_digest=? AND c.role='personal' AND c.space=?
              AND c.subject=s.owner AND s.kind='user' AND p.issuer=?""",
                         (fingerprint(pairing_code(space, token)), space, catalog.coforge.issuer)).fetchone()
        if row and (row["workspace"], row["member"]) in catalog.personal_accounts:
            return row["id"]
        return None


def snapshot(store, space, key, query, dm_source=None, shared=()):
    """Current notes with a creation receipt, from the owner or a delegated DM. No raw threads."""
    def view(item):
        fields = ("id", "title", "body", "excerpt", "updated_at")
        purpose = item["source"].split("-")[1] if item["source"].startswith("dm-") else None
        version = revisions.version_number(db, item["id"])
        if shared and not item["source"]:
            if not any(item["id"] == k and version == v for k, v, _ in shared):
                raise revisions.Conflict("Read access changed")
        return {**{k: item[k] for k in fields if k in item}, "space": space,
                **({"scope": purpose} if purpose else {}),
                **({"read_only": True} if shared and not item["source"] else {}),
                "version": version}

    with store.connect() as db:
        db.execute("BEGIN")
        if key:
            if query:
                raise ValueError("Current records only")
            predicate, values = personal_filter(dm_source, shared)
            row = db.execute(f"""SELECT id, title, body, updated_at, source FROM entries e
                WHERE e.id=? AND e.space='default' AND e.collection='memories' AND {predicate}
                  AND EXISTS (SELECT 1 FROM scoped_creates WHERE entry=e.id)""", (key, *values)).fetchone()
            if not row:
                raise KeyError(key)
            return view(dict(row))
        params = parse_qs(query, max_num_fields=3, strict_parsing=True, keep_blank_values=True)
        if params.keys() - {"q", "limit", "offset"} or any(len(v) != 1 for v in params.values()):
            raise ValueError("Expected a current memory query")
        result = store.search(collection="memories", query=params.get("q", [""])[0],
                              limit=min(20, int(params.get("limit", [12])[0])),
                              offset=int(params.get("offset", [0])[0]), personal_only=True, dm_source=dm_source, shared=shared,
                              connection=db, fill=True)
        return {"items": [view(item) for item in result["items"]], "next_offset": result["next_offset"]}
