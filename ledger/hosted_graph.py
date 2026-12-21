"""Bounded knowledge graph over the group's current, confirmed publications only."""
from urllib.parse import parse_qs
from uuid import UUID

from .coforge_app import ID
from .knowledge import direct_profile, event_timestamp, normalize
from .revisions import Conflict
from .store import string

PAGE = 8
ACTION = {
    "name": "graph.query", "effect": "read", "idempotency": "safe", "required_scopes": [],
    "description": "Query published entities and relations in one enabled group. Follow each source via memory.read with its revision.",
    "endpoint": {"method": "GET", "path": "/spaces/{space}/graph"},
    "input_schema": {"type": "object", "properties": {
        "space": ID, "q": {"type": "string", "maxLength": 160},
        "offset": {"type": "integer", "minimum": 0},
        "axis": {"type": "string", "enum": ["event", "recorded"],
                 "description": "Order current publications by confirmed event time or first publication time."},
        "until": {"type": "string", "maxLength": 48,
                  "description": "Inclusive ISO timestamp with timezone. Requires axis. Event excludes undated records, recorded excludes later edits."}},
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
    params = parse_qs(raw_query, keep_blank_values=True, strict_parsing=True, max_num_fields=4)
    if any(len(values) != 1 for values in params.values()):
        raise ValueError("Repeated field")
    with store.connect() as db:
        db.execute("BEGIN")
        axis = params.get("axis", [None])[0]
        clocks = ", e.event_time, e.created_at, e.updated_at" if axis and not entry else ""
        query = f"""SELECT e.id,e.title,e.body,p.revision{clocks} FROM publications p JOIN entries e ON p.entry=e.id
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
        order, args = "e.updated_at DESC,e.id", ()
        if "axis" in params:
            if axis not in ("event", "recorded"):
                raise ValueError("Unknown time axis")
            order = "e.event_time DESC,e.id" if axis == "event" else "e.created_at DESC,e.id"
            until = event_timestamp(params.pop("until", [""])[0])
            if until:
                # Only currently visible publications. A later edit cannot
                # stand in for the content known at an earlier recording cutoff.
                query += (" AND e.event_time<>'' AND e.event_time<=?" if axis == "event"
                          else " AND e.created_at<=? AND e.updated_at<=?")
                args = (until,) if axis == "event" else (until, until)
            del params["axis"]
        if params.keys() - {"q", "offset"}:
            raise ValueError("Unexpected graph query")
        q = normalize(string(params.get("q", [""])[0], "q", 160))
        offset = int(params.get("offset", ["0"])[0])
        if offset < 0:
            raise ValueError("Invalid offset")
        rows = db.execute(query+" ORDER BY "+order, args)
        return project(rows, space, q, offset, clocks=bool(axis))


def project(rows, space, q, offset, *, clocks=False, size=PAGE):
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
        profile = direct_profile({"body": row["body"], "tags": []}, limit=None)
        triples = [(r["subject"], r["relation"], r["object"]) for r in profile["relations"]]
        triples.extend((c["entity"], c["property"], c["value"]) for c in profile["claims"])
        title_hit = q in normalize(row["title"])
        triples = [t for t in triples if title_hit or q in normalize(" ".join(t))]
        for triple in triples or [None]:
            matched += 1
            if matched <= offset:
                continue
            if matched > offset + size:
                break
            sources[key] = {"space": space, "id": key, "revision": row["revision"]}
            if clocks:
                sources[key].update(event_time=row["event_time"] or None, recorded_at=row["created_at"],
                                    effective_at=row["updated_at"])
            nodes[key] = {"id": key, "title": row["title"], "collection": "publication"}
            if triple:
                a, label, b = triple
                edge(entity(a, key), entity(b, key), label, key)
        if matched > offset + size:
            break
    return {"space": space, "nodes": list(nodes.values()), "edges": edges, "sources": list(sources.values()),
            "next_offset": offset + size if matched > offset + size else None}


# Count every current publication once (publications.entry is unique). Never
# turn a truncated graph or a partial date series into a group-wide total.
OVERVIEW_LIMIT = 200
PROFILE_CHARS = 120_000
EVIDENCE_LIMIT = 512


def overview(store, space, graph):
    scope = """ FROM publications p JOIN entries e ON p.entry=e.id
                WHERE e.space='default' AND e.collection='memories'"""
    with store.connect() as db:
        db.execute("BEGIN")
        total = db.execute("SELECT count(*)" + scope).fetchone()[0]
        # Match the unfiltered published list so a reader without graph access
        # can verify the corresponding excerpt via that same endpoint.
        fields = ",e.updated_at AS effective_at" if graph else ""
        rows = db.execute("SELECT e.id,e.title,p.revision" + fields + scope +
                          " ORDER BY e.pinned DESC,e.updated_at DESC,e.id LIMIT ?", (OVERVIEW_LIMIT,))
        items = [dict(row) for row in rows]
        if len(items) != min(total, OVERVIEW_LIMIT):
            raise Conflict("Publications changed")
        result = dict(space=space, total=total, items=items, source="mars-publication",
                      graph="disabled", entities=None, edges=None)
        if not graph:
            return result
        result["graph"] = "limited"
        if total > OVERVIEW_LIMIT:
            return result
        # At most one bounded current snapshot. No personal source, history,
        # embeddings, model calls, or bodies in the response.
        lengths = db.execute("SELECT length(e.body) AS n" + scope + " LIMIT ?", (OVERVIEW_LIMIT + 1,))
        if sum(row["n"] for row in lengths) > PROFILE_CHARS:
            return result
        rows = db.execute("SELECT e.id,e.title,e.body,p.revision" + scope +
                          " ORDER BY e.id LIMIT ?", (OVERVIEW_LIMIT + 1,))
        graph_page = project(rows, space, "", 0, size=EVIDENCE_LIMIT)
        if graph_page["next_offset"] is not None:
            return result
        if {s["id"]: s["revision"] for s in graph_page["sources"]} != {s["id"]: s["revision"] for s in items}:
            raise Conflict("Graph sources changed")
        entities = [node for node in graph_page["nodes"] if node["collection"] == "entity"]
        return dict(result, graph="ready", entities=entities, edges=graph_page["edges"])
