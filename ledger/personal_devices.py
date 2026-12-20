"""Read-only devices paired by the signed-in owner of one hosted personal Space."""
from contextlib import closing
from hashlib import sha256
import re
from urllib.parse import parse_qs
from uuid import UUID, uuid4

from . import revisions
from .store import personal_filter

ROUTE = re.compile(r"/v1/personal/([a-f0-9-]{36})/entries(?:/([a-f0-9-]{36}))?")


def configure(env, app):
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


def fingerprint(code):
    # Separate this credential namespace from other Space grants.
    return sha256(("personal-device:" + code).encode()).hexdigest()


def register(db, owner, space, code):
    if not isinstance(code, str) or not re.fullmatch(r"M1\." + re.escape(space) + r"\.[0-9a-f]{64}", code):
        raise ValueError("Use the code from this Space")
    key = str(uuid4())
    changed = db.execute("""INSERT INTO credentials(id,token_digest,subject,space,role)
        VALUES (?,?,?,?,'personal') ON CONFLICT(token_digest) DO NOTHING""",
                         (key, fingerprint(code), owner, space)).rowcount
    if not changed:
        raise revisions.Conflict("Device already connected")
    return {"credential": key, "space": space, "role": "personal"}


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


def snapshot(store, space, key, query, dm_source=None):
    """Current notes with a creation receipt, from the owner or a delegated DM. No raw threads."""
    def view(item):
        fields = ("id", "title", "body", "excerpt", "updated_at")
        purpose = item["source"].split("-")[1] if item["source"].startswith("dm-") else None
        return {**{k: item[k] for k in fields if k in item}, "space": space,
                **({"scope": purpose} if purpose else {}),
                "version": revisions.version_number(db, item["id"])}

    with store.connect() as db:
        db.execute("BEGIN")
        if key:
            if query:
                raise ValueError("Current records only")
            predicate, values = personal_filter(dm_source)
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
                              offset=int(params.get("offset", [0])[0]), personal_only=True, dm_source=dm_source,
                              connection=db, fill=True)
        return {"items": [view(item) for item in result["items"]], "next_offset": result["next_offset"]}
