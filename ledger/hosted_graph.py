"""Bounded knowledge graph over the group's current, confirmed publications only."""
from urllib.parse import parse_qs
from uuid import UUID

from .coforge_app import ID
from .knowledge import direct_profile, normalize
from .revisions import Conflict
from .store import string

PAGE = 8
ACTION = {
    "name": "graph.query", "effect": "read", "idempotency": "safe", "required_scopes": [],
    "description": "Query published entities and relations in one enabled group. Follow each source via memory.read with its revision.",
    "endpoint": {"method": "GET", "path": "/spaces/{space}/graph"},
    "input_schema": {"type": "object", "properties": {
        "space": ID, "q": {"type": "string", "maxLength": 160},
        "offset": {"type": "integer", "minimum": 0, "maximum": 10000}},
        "required": ["space"], "additionalProperties": False},
}


def configure(env, app):
    if "MARS_GRAPH_GROUPS" not in env:
        return frozenset()
    groups = env["MARS_GRAPH_GROUPS"].split(",")
    if (env.get("MARS_MODE") != "hosted" or app["app_origin"] != "https://mars-staging.coforge.cn"
            or env.get("COFORGE_ISSUER") != "https://staging.coforge.cn/oidc"
            or env.get("COFORGE_CLIENT_ID") != "mars-staging"
            or not 1 <= len(groups) <= 16 or any(str(UUID(s)) != s for s in groups)):
        raise ValueError("Expected explicit staging graph groups")
    app["actions"].append(ACTION)
    return frozenset(groups)


def page(store, space, raw_query, entry=None):
    params = parse_qs(raw_query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
    if any(len(values) != 1 for values in params.values()):
        raise ValueError("Repeated field")
    with store.connect() as db:
        db.execute("BEGIN")
        query = """SELECT e.id,e.title,e.body,p.revision FROM publications p JOIN entries e ON p.entry=e.id
            WHERE e.space='default' AND e.collection='memories'"""
        if entry:
            if set(params) != {"revision"} or int(params["revision"][0]) < 1:
                raise ValueError("Expected source revision")
            row = db.execute(query+" AND e.id=?", (entry,)).fetchone()
            if not row:
                raise KeyError(entry)
            if row["revision"] != int(params["revision"][0]):
                raise Conflict("Published source changed")
            return dict(row, space=space)
        if params.keys() - {"q", "offset"}:
            raise ValueError("Unexpected graph query")
        q = normalize(string(params.get("q", [""])[0], "q", 160))
        offset = int(params.get("offset", ["0"])[0])
        if not 0 <= offset <= 10000:
            raise ValueError("Invalid offset")
        rows = db.execute(query+" ORDER BY e.updated_at DESC,e.id")
        return project(rows, space, q, offset)


def project(rows, space, q, offset):
    # Page by evidence, keeping both endpoints and their source together.
    nodes, edges, sources = {}, [], {}
    seen = set()
    matched = 0

    def edge(a, b, label, key):
        value = (a, b, label, key)
        if value not in seen:
            seen.add(value)
            edges.append({"a": a, "b": b, "relation": label, "entry": key})

    def entity(label, key):
        identifier = "entity:" + normalize(label)
        nodes.setdefault(identifier, {"id": identifier, "title": label, "collection": "entity"})
        edge(identifier, key, "mentions", key)
        return identifier

    for row in rows:
        key = row["id"]
        if q and q not in normalize(row["title"] + " " + row["body"]):
            continue
        profile = direct_profile({"body": row["body"], "tags": []})
        triples = [(r["subject"], r["relation"], r["object"]) for r in profile["relations"]]
        triples.extend((c["entity"], c["property"], c["value"]) for c in profile["claims"])
        title_hit = q in normalize(row["title"])
        triples = [t for t in triples if title_hit or q in normalize(" ".join(t))]
        for triple in triples or [None]:
            matched += 1
            if matched <= offset:
                continue
            if matched > offset + PAGE:
                break
            sources[key] = {"space": space, "id": key, "revision": row["revision"]}
            nodes[key] = {"id": key, "title": row["title"], "collection": "publication"}
            if triple:
                a, label, b = triple
                edge(entity(a, key), entity(b, key), label, key)
        if matched > offset + PAGE:
            break
    return {"space": space, "nodes": list(nodes.values()), "edges": edges, "sources": list(sources.values()),
            "next_offset": offset + PAGE if matched > offset + PAGE and offset + PAGE <= 10000 else None}
