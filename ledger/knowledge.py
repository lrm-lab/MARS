import hashlib
import json
import re
import unicodedata
from collections import defaultdict, deque
from contextlib import nullcontext
from datetime import datetime, timezone
from decimal import Decimal
from itertools import combinations, product

from .evolution import claim_states, project


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def field(data, name, limit=160, *, optional=False):
    value = data.get(name, "")
    if not isinstance(value, str) or len(value.strip()) > limit or not (optional or value.strip()):
        raise ValueError(f"Invalid knowledge field: {name}")
    return value.strip()


def records(data, name, maximum):
    values = data.get(name, [])
    if not isinstance(values, list) or len(values) > maximum or any(not isinstance(value, dict) for value in values):
        raise ValueError(f"Expected at most {maximum} {name}")
    return values


def equal_value(value):
    key = normalize(value)
    match = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)\s*(s|sec|seconds?|秒|min|minutes?|分钟|小时|h|hours?|天|d|days?)", key)
    if match:
        number, unit = match.groups()
        scale = 60 if unit in {"min", "minute", "minutes", "分钟"} else 3600 if unit in {"h", "hour", "hours", "小时"} else 86400 if unit in {"d", "day", "days", "天"} else 1
        return str((Decimal(number) * scale).normalize()) + " seconds"
    return key


def direct_profile(item, *, limit=30):
    """Limit local index profiles by default. The hosted graph pages full publications."""
    entities = [{"name": name, "aliases": []} for name in item["tags"]]
    claims = []
    relations = []
    patterns = (
        r"(?m)^([^\n|]{1,85})\|[ \t]*([^=\n]{1,85})=[ \t]*([^\n]{1,160})$",
        # Keep the last possessive for nested subjects, but skip the internal 的
        # in 的目的地. Checking both sides preserves 项目的地点.
        r"(?m)(?:^|(?<=[。；！]))([^。；！\n|]{1,38})"
        r"(?:(?<!的目)的|的(?!地))"
        r"([^。；！\n|]{1,30}?)[ \t]*(?:设为|改为|为|是)[ \t]*([^。；！\n]{1,110})(?:[。；！]|$)",
        r"(?im)^([\w.-]{1,35})[ \t]+([a-z][a-z _-]{0,35}?)[ \t]+(?:is now|is|was set to|is set to)[ \t]+([^\n.!?]{1,110})[.!]?$",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, item["body"]):
            entity, property_name, value = (part.strip() for part in match.groups())
            if entity and property_name and value:
                claims.append({"entity": entity, "property": property_name, "value": value, "scope": "", "quote": match[0].strip()})
    for match in re.finditer(r"(?m)^([^\n>]{1,80}?)[ \t]*->[ \t]*([^\n>]{1,60}?)[ \t]*->[ \t]*([^\n>]{1,80})$", item["body"]):
        subject, relation, target = (part.strip() for part in match.groups())
        if subject and relation and target:
            relations.append({"subject": subject, "relation": relation, "object": target, "quote": match[0].strip()})
    return {"entities": entities, "claims": claims[:limit], "relations": relations[:limit]}


def validate_profile(data, body, *, require_quotes=False):
    result = {"entities": [], "claims": [], "relations": []}
    for item in records(data, "entities", 30):
        raw_aliases = item.get("aliases", [])
        if not isinstance(raw_aliases, list) or len(raw_aliases) > 8:
            raise ValueError("Expected up to eight aliases per entity")
        aliases = [field({"alias": alias}, "alias", 100) for alias in raw_aliases]
        result["entities"].append({"name": field(item, "name", 100), "aliases": list(dict.fromkeys(aliases))})
    for name, names in (("claims", ("entity", "property", "value")), ("relations", ("subject", "relation", "object"))):
        for item in records(data, name, 30):
            evidence = field(item, "quote", 850, optional=not require_quotes)
            if evidence and evidence not in body:
                raise ValueError("Knowledge quote must occur in the memory body")
            record = {key: field(item, key) for key in names}
            record["quote"] = evidence
            if name == "claims":
                record["scope"] = field(item, "scope", optional=True)
            result[name].append(record)
    return result


def compact_record(item):
    return {key: item[key] for key in ("id", "title", "source", "collection", "origin", "origin_message")}


def digest(parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:32]


def event_timestamp(value):
    if value == "":
        return ""
    if not isinstance(value, str) or len(value) > 48:
        raise ValueError("Invalid event time")
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError("Event time must include a timezone")
    try:
        return instant.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except OverflowError as exc:
        raise ValueError("Invalid event time") from exc


def event_clock(item):
    for key in ("event_time", "evidence_time", "created_at"):
        value = item.get(key)
        if not value:
            continue
        try:
            instant = datetime.fromisoformat(value)
            if instant.tzinfo is None:
                instant = instant.replace(tzinfo=timezone.utc)
            return instant.astimezone(timezone.utc).isoformat(timespec="microseconds"), key
        except (ValueError, OverflowError):
            continue
    return "1970-01-01T00:00:00.000000+00:00", "unknown"


def evidence_order(item):
    return datetime.fromisoformat(event_clock(item)[0]).timestamp(), item["created_at"], item["id"]


def independent(items, identifiers):
    chosen, origins, bodies = [], set(), set()
    for identifier in sorted(identifiers, key=lambda key: evidence_order(items[key]), reverse=True):
        item = items[identifier]
        origin = item["origin"] or identifier
        body = normalize(item["body"])
        if origin not in origins and body not in bodies:
            chosen.append(identifier)
            origins.add(origin)
            bodies.add(body)
        if len(chosen) == 12:
            break
    return chosen


def matches_name(query, value):
    return (len(value) >= 2 and re.search(r"(?<![a-z0-9])" + re.escape(value) + r"(?![a-z0-9])", query) is not None)


class Knowledge:
    def __init__(self, store):
        self.store = store

    def read(self, space, *, active_only=False, connection=None, axis="event", cutoff=""):
        with self.store.connect() if connection is None else nullcontext(connection) as db:
            items = [self.store.unpack(row) for row in db.execute("""SELECT e.*,p.metadata,
                (SELECT time FROM messages m WHERE m.thread=e.origin AND m.id=e.origin_message) AS evidence_time FROM entries e
                LEFT JOIN knowledge_profiles p ON p.entry=e.id AND p.stamp=e.updated_at
                WHERE e.space=? AND e.collection='memories' AND (?=0 OR NOT EXISTS (
                    SELECT 1 FROM consolidated_memories d WHERE d.duplicate=e.id))
                ORDER BY e.created_at,e.id""", (space, int(active_only)))]
        return self.collect(items, axis, cutoff)

    def collect(self, items, axis, cutoff):
        by_id, names, aliases, mentions, relations, claims = {}, {}, defaultdict(set), defaultdict(set), [], []
        for item in items:
            if cutoff and (event_clock(item)[0] if axis == "event" else item["updated_at"]) > cutoff:
                continue
            identifier = item["id"]
            by_id[identifier] = item
            profile = direct_profile(item)
            metadata = item.pop("metadata")
            item["profile_analyzed"] = metadata is not None
            explicit = json.loads(metadata) if metadata else {}
            if axis == "recorded" and cutoff and explicit.get("recorded_at", "") > cutoff:
                explicit = {}
            scoped = {(normalize(claim["entity"]), normalize(claim["property"]), equal_value(claim["value"]))
                      for claim in explicit.get("claims", []) if claim["scope"]}
            profile["claims"] = [claim for claim in profile["claims"] if
                (normalize(claim["entity"]), normalize(claim["property"]), equal_value(claim["value"])) not in scoped]
            for category in profile:
                profile[category].extend(explicit.get(category, []))
            for claim in profile["claims"]:
                profile["entities"].append({"name": claim["entity"], "aliases": []})
                claims.append({**claim, "entry": identifier})
            for relation in profile["relations"]:
                profile["entities"].extend({"name": relation[key], "aliases": []} for key in ("subject", "object"))
                relations.append({**relation, "entry": identifier})
            for entity in profile["entities"]:
                key = normalize(entity["name"])
                names.setdefault(key, entity["name"])
                mentions[key].add(identifier)
                for alias in entity["aliases"]:
                    if normalize(alias) != key:
                        aliases[normalize(alias)].add(key)
        resolved = {alias: next(iter(keys)) for alias, keys in aliases.items() if len(keys) == 1 and alias not in keys}
        resolved = {alias: key for alias, key in resolved.items() if key not in resolved}
        for alias, key in resolved.items():
            if alias in mentions:
                mentions[key].update(mentions.pop(alias))
        for relation in relations:
            relation.update({f"{key}_key": resolved.get(normalize(relation[key]), normalize(relation[key]))
                             for key in ("subject", "object")})
        # Consecutive confirmations share a decision. A different intervening
        # value starts another run, so changing back remains a fresh report.
        last = {}
        for claim in sorted(claims, key=lambda c: evidence_order(by_id[c["entry"]])):
            claim["entity_key"] = resolved.get(normalize(claim["entity"]), normalize(claim["entity"]))
            claim["fact_id"] = digest([by_id[claim["entry"]]["project"], claim["entity_key"],
                                       normalize(claim["property"]), normalize(claim["scope"])])
            key, value = claim["fact_id"], equal_value(claim["value"])
            claim["claim_id"] = digest([key, claim["entry"], value])
            if key not in last or last[key][0] != value:
                last[key] = (value, claim["claim_id"])
            claim["run_id"] = last[key][1]
        return by_id, names, resolved, mentions, relations, claims

    def save_profile(self, entry_id, data, expected=None):
        with self.store.connect(write=True) as db:
            entry = self.store.need_entry(db, entry_id)
            if entry["collection"] != "memories":
                raise ValueError("Knowledge is extracted from long-term memories")
            if expected is not None and entry["updated_at"] != expected:
                raise ValueError("Memory changed during analysis. Retry with the current version")
            profile = validate_profile(data, entry["body"], require_quotes=expected is not None)
            self.store.save_profile(db, entry_id, entry["updated_at"], profile)
            return profile

    def profile(self, item):
        with self.store.connect() as db:
            row = db.execute("SELECT metadata FROM knowledge_profiles WHERE entry=? AND stamp=?",
                             (item["id"], item["updated_at"])).fetchone()
        explicit = json.loads(row["metadata"]) if row else None
        if explicit:
            explicit.pop("recorded_at", None)
        return {"inferred": direct_profile(item), "explicit": explicit}

    def prune_reviews(self, db, entry):
        """Retain decisions on unrelated facts when one record contains several."""
        saved = db.execute("SELECT id,space FROM knowledge_resolutions WHERE older=? OR newer=?",
                           (entry, entry)).fetchall()
        if not saved:
            return
        space = saved[0]["space"]
        items, *_, claims = self.read(space, connection=db)
        keys = {c["fact_id"] for c in claims if c["entry"] == entry}
        pairs = self.conflicts(space, items, [c for c in claims if c["fact_id"] in keys], connection=db)
        valid = {pair["id"] for pair in pairs}
        db.executemany("DELETE FROM knowledge_resolutions WHERE id=?",
                       [(row["id"],) for row in saved if row["id"] not in valid])

    def conflicts(self, space, by_id, claims, *, connection=None, recorded_until=None, proposed=None):
        groups = defaultdict(lambda: defaultdict(dict))
        for claim in claims:
            groups[claim["fact_id"]][equal_value(claim["value"])][claim["entry"]] = claim
        with self.store.connect() if connection is None else nullcontext(connection) as db:
            if recorded_until:
                # Old databases have no review timestamps. Never backdate an
                # undated judgment into a recorded-time snapshot.
                reviews = {r[0]: r[1] for r in db.execute("""SELECT e.conflict,e.resolution FROM review_events e
                    JOIN knowledge_resolutions r ON r.id=e.conflict
                    WHERE r.space=? AND e.changed_at<=? ORDER BY e.changed_at""", (space, recorded_until))}
            else:
                reviews = {r[0]: r[1] for r in db.execute("SELECT id,resolution FROM knowledge_resolutions WHERE space=?", (space,))}
        if proposed:
            reviews.update([proposed])
        order = {key: evidence_order(item) for key, item in by_id.items()}
        result = []
        for fact_id, groups_by_value in groups.items():
            for left_claim, right_claim in (pair for left, right in combinations(groups_by_value.values(), 2)
                                             for pair in product(left.values(), right.values())):
                if left_claim["entry"] == right_claim["entry"]:
                    continue
                older, newer = sorted((left_claim, right_claim), key=lambda part: order[part["entry"]])
                project_name = by_id[newer["entry"]]["project"]
                scope = normalize(newer["scope"] or project_name)
                # Preserve review IDs from existing databases.
                signature = [newer["entity_key"], normalize(newer["property"]), scope,
                             older["entry"], equal_value(older["value"]), newer["entry"], equal_value(newer["value"])]
                identifier = digest(signature)
                pair = {"id": identifier, "fact_id": fact_id, "entity": newer["entity"],
                        "property": newer["property"], "scope": scope, "project": project_name,
                        "resolution": reviews.get(identifier, "open")}
                for side, claim in (("older", older), ("newer", newer)):
                    item = by_id[claim["entry"]]
                    pair[side] = {**compact_record(item), "value": claim["value"], "quote": claim["quote"],
                                  "run_id": claim["run_id"], "updated_at": item["updated_at"], "space": space}
                result.append(pair)
        result.sort(key=lambda row: order[row["newer"]["id"]], reverse=True)
        visible = project(result, checking=proposed[0] if proposed else None)
        # Hash evidence once per claim, not once per pair.
        revisions = defaultdict(list)
        for claim in claims:
            revisions[claim["fact_id"]].append((claim["claim_id"], claim["run_id"], claim["quote"],
                                                by_id[claim["entry"]]["updated_at"]))
        for row in result:
            if row["id"] in reviews:
                revisions[row["fact_id"]].append((row["id"], reviews[row["id"]]))
        tokens = {key: digest(values) for key, values in revisions.items()}
        for row in visible:
            row["revision"] = tokens[row["fact_id"]]
        return visible

    def review(self, space, identifier, resolution, *, preview=False, expected=None, connection=None, entry=None):
        if resolution not in ("open", "newer_current", "older_current", "separate_contexts"):
            raise ValueError("Unknown conflict resolution")
        # Serialize the graph check with the write, including decisions on other
        # edges. Checking just the two record revisions permits concurrent cycles.
        with self.store.connect(write=not preview) if connection is None else nullcontext(connection) as db:
            if preview and connection is None:
                db.execute("BEGIN")
            items, *_, claims = self.read(space, active_only=True, connection=db)
            before = self.conflicts(space, items, claims, connection=db)
            match = next((row for row in before if row["id"] == identifier), None)
            if not match or (entry and not any(c["entry"] == entry and c["fact_id"] == match["fact_id"] for c in claims)):
                raise KeyError("分歧已变化或被后续判断解决，请刷新。")
            token = match["revision"]
            if expected is not None and expected != token:
                raise ValueError("分歧已变化，请刷新后重新核对。")
            after = self.conflicts(space, items, claims, connection=db, proposed=(identifier, resolution))
            if preview:
                states = claim_states(claims, after)
                active = [f for facts in states.values() for f in facts
                          if f["fact_id"] == match["fact_id"] and f["status"] != "historical"]
                return {"values": list({equal_value(f["value"]): f["value"] for f in active}.values()),
                        "disputed": any(f["status"] == "disputed" for f in active), "revision": token}
            db.execute("""INSERT INTO knowledge_resolutions VALUES (?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET resolution=excluded.resolution""",
                (identifier, space, match["older"]["id"], match["newer"]["id"], resolution))
            db.execute("INSERT INTO review_events VALUES (?,?,?)",
                       (identifier, datetime.now(timezone.utc).isoformat(timespec="microseconds"), resolution))
        return next((row for row in after if row["id"] == identifier), {**match, "resolution": resolution})

    def timeline(self, space, *, entry="", axis="event", until="", query="", offset=0, connection=None):
        if axis not in ("event", "recorded"):
            raise ValueError("Unknown timeline axis")
        cutoff = event_timestamp(until)
        offset = max(0, int(offset))
        with self.store.connect() if connection is None else nullcontext(connection) as db:
            if connection is None:
                db.execute("BEGIN")
            items, *_, claims = self.read(space, active_only=True, connection=db, axis=axis, cutoff=cutoff)
            selection = claims
            if entry and cutoff and entry not in items:
                *_, selection = self.read(space, active_only=True, connection=db)
            pairs = self.conflicts(space, items, claims, connection=db,
                                   recorded_until=cutoff if axis == "recorded" else None)
        selected = {claim["fact_id"] for claim in selection if claim["entry"] == entry} if entry else None
        groups = {}
        for key, facts in claim_states(claims, pairs).items():
            item = items[key]
            instant, basis = event_clock(item)
            for claim in facts:
                fact_id = claim["fact_id"]
                if selected is not None and fact_id not in selected:
                    continue
                group = groups.setdefault(fact_id, {"id": fact_id, "entity": claim["entity"],
                    "property": claim["property"], "scope": claim["scope"], "project": item["project"],
                    "events": [], "conflicts": []})
                group["events"].append({**compact_record(item), "value": claim["value"], "quote": claim["quote"],
                    "status": claim["status"], "event_time": instant, "basis": basis, "run_id": claim["run_id"],
                    "recorded_at": item["created_at"]})
        for pair in pairs:
            if not cutoff and pair["fact_id"] in groups:
                groups[pair["fact_id"]]["conflicts"].append(pair)
        rows = []
        for group in groups.values():
            events = group["events"]
            if query and normalize(query) not in normalize(" ".join([group[k] for k in ("entity", "property", "scope", "project")]
                    + [e["title"] + " " + e["value"] for e in events])):
                continue
            events.sort(key=lambda e: (e["recorded_at"] if axis == "recorded" else e["event_time"],
                                      e["recorded_at"], e["id"]))
            group["values"] = list({equal_value(e["value"]): e["value"] for e in events
                                    if e["status"] != "historical"}.values())
            group["disputed"] = any(e["status"] == "disputed" for e in events)
            rows.append(group)
        time_key = "recorded_at" if axis == "recorded" else "event_time"
        rows.sort(key=lambda group: (len(group["events"]) > 1, group["events"][-1][time_key]), reverse=True)
        result = {"items": rows[offset:offset + 12], "total": len(rows)}
        if not entry and (cutoff or query):
            # Only draw facts in the filtered result. Restrict both ends of
            # every edge before sending it to the canvas.
            visible = {event["id"] for group in rows for event in group["events"]}
            ordered = sorted(visible, key=lambda key: items[key]["created_at"] if axis == "recorded"
                             else event_clock(items[key])[0], reverse=True)[:80]
            shown = set(ordered)
            facts = {group["id"] for group in rows}
            links = self.evolution(items, [c for c in claims if c["fact_id"] in facts],
                                   [p for p in pairs if p["fact_id"] in facts])
            result["graph"] = {"nodes": [compact_record(items[key]) for key in ordered],
                               "edges": [{"a": edge["from"]["id"], "b": edge["to"]["id"], "relation": edge["type"]}
                                         for edge in links if {edge["from"]["id"], edge["to"]["id"]} <= shown]}
        return result

    def overview(self, space):
        items, names, aliases, mentions, relations, claims = self.read(space, active_only=True)
        entities = [{"key": key, "name": names[key], "aliases": sorted(alias for alias in aliases if aliases[alias] == key),
            "memories": [compact_record(items[identifier]) for identifier in sorted(ids)]}
            for key, ids in sorted(mentions.items(), key=lambda part: (-len(part[1]), part[0]))]
        suggestions = []
        for entity in entities:
            unique = {}
            for memory in entity["memories"]:
                unique.setdefault(memory["origin"] or memory["id"], memory["id"])
            if len(unique) >= 3:
                suggestions.append({"title": entity["name"], "sources": list(unique.values())[:12]})
        conflicts = self.conflicts(space, items, claims)
        return {"entities": entities[:100], "relations": relations[:100], "conflicts": conflicts[:100],
                "evolution": self.evolution(items, claims, conflicts)[:100], "suggestions": suggestions[:24],
                "communities": self.communities(names, mentions, relations)[:24]}

    @staticmethod
    def communities(names, mentions, relations):
        neighbors = defaultdict(set)
        for edge in relations:
            if edge["quote"] and edge["subject_key"] != edge["object_key"]:
                neighbors[edge["subject_key"]].add(edge["object_key"])
                neighbors[edge["object_key"]].add(edge["subject_key"])
        visited, groups = set(), []
        for root in sorted(neighbors):
            if root in visited:
                continue
            connected = [root]
            visited.add(root)
            for identifier in connected:
                fresh = neighbors[identifier] - visited
                visited.update(fresh)
                connected.extend(sorted(fresh))
            evidence = set().union(*(mentions[key] for key in connected))
            connected.sort(key=lambda key: (-len(neighbors[key]), -len(mentions[key]), key))
            groups.append({"entities": [{"key": key, "name": names[key]} for key in connected[:15]],
                           "evidence_count": len(evidence)})
        return sorted(groups, key=lambda group: -group["evidence_count"])

    @staticmethod
    def evidence_status(item, items, evolution):
        links = [edge for edge in evolution if item["id"] in (edge["from"]["id"], edge["to"]["id"])]
        supporting = {item["origin"] or item["id"]}
        for edge in links:
            if edge["type"] in {"confirms", "enriches"}:
                other = items[edge["to"]["id"] if edge["from"]["id"] == item["id"] else edge["from"]["id"]]
                supporting.add(other["origin"] or other["id"])
        return {"source_count": len(supporting),
                "superseded": any(edge["type"] == "replaces" and edge["to"]["id"] == item["id"] for edge in links),
                "disputed": any(edge["type"] == "challenges" for edge in links),
                "evidence_time": item.get("evidence_time") or item["created_at"]}

    @staticmethod
    def evolution(items, claims, conflicts):
        edges = {}
        disagreements = set()
        for pair in conflicts:
            older, newer = pair["older"], pair["newer"]
            disagreements.add(frozenset((older["id"], newer["id"])))
            if pair["resolution"] == "separate_contexts":
                continue
            relation = "challenges" if pair["resolution"] == "open" else "replaces"
            head, tail = (older, newer) if pair["resolution"] == "older_current" else (newer, older)
            edges[(head["id"], tail["id"], relation, pair["fact_id"])] = {"from": head, "to": tail, "type": relation,
                "entity": pair["entity"], "property": pair["property"], "scope": pair["scope"], "conflict": pair["id"]}
        groups = defaultdict(dict)
        for claim in claims:
            record = items[claim["entry"]]
            if not claim["quote"]:
                continue
            scope = normalize(claim["scope"] or record["project"])
            groups[(claim["entity_key"], record["project"], normalize(claim["scope"]))].setdefault(record["id"], {})[
                (normalize(claim["property"]), equal_value(claim["value"]))] = claim
        for (_, project_name, explicit_scope), members in groups.items():
            scope = explicit_scope or normalize(project_name)
            previous = defaultdict(dict)
            recent = {}
            for identifier in sorted(members, key=lambda key: evidence_order(items[key])):
                origin = items[identifier]["origin"] or identifier
                current = members[identifier]
                connected = set()
                for key, claim in current.items():
                    prior = next((entry for other, entry in reversed(previous[key].items()) if other != origin), None)
                    previous[key][origin] = identifier
                    if not prior or members[prior][key]["run_id"] != claim["run_id"]:
                        continue
                    connected.add(prior)
                    related = members[prior][key]
                    added = {prop for prop, _ in current} - {prop for prop, _ in members[prior]}
                    relation = "enriches" if added else "confirms"
                    edges.setdefault((identifier, prior, relation), {"from": {**compact_record(items[identifier]), "quote": claim["quote"]},
                        "to": {**compact_record(items[prior]), "quote": related["quote"]}, "type": relation,
                        "entity": claim["entity"], "property": claim["property"], "scope": scope})
                for other, prior in list(recent.items())[-8:][::-1]:
                    if origin == other or prior in connected or frozenset((identifier, prior)) in disagreements:
                        continue
                    seen = {prop for prop, _ in members[prior]}
                    extra = next((claim for (prop, _), claim in current.items() if prop not in seen), None)
                    if extra:
                        prior_claim = next(iter(members[prior].values()))
                        edges[(identifier, prior, "enriches")] = {
                            "from": {**compact_record(items[identifier]), "quote": extra["quote"]},
                            "to": {**compact_record(items[prior]), "quote": prior_claim["quote"]}, "type": "enriches",
                            "entity": extra["entity"], "property": extra["property"], "scope": scope}
                        break
                recent.pop(origin, None)
                recent[origin] = identifier
        return sorted(edges.values(), key=lambda row: (row["type"] != "challenges", -evidence_order(items[row["from"]["id"]])[0]))

    def search(self, space, collection, query, source):
        if not query or collection not in ("", "memories", "topics"):
            return [], {}, {}, {}
        with self.store.connect() as db:
            db.execute("BEGIN")
            items, names, aliases, mentions, relations, claims = self.read(space, active_only=True, connection=db)
            conflicts = self.conflicts(space, items, claims, connection=db)
        query = normalize(query)
        direct = {aliases.get(name, name) for name in names.keys() | aliases.keys() if matches_name(query, name)}
        scores, adjacency = {}, defaultdict(list)
        for edge in relations:
            subject, target = edge["subject_key"], edge["object_key"]
            adjacency[subject].append((target, edge))
            adjacency[target].append((subject, edge))
        paths = deque((key, []) for key in sorted(direct))
        visited = set(direct)
        while paths and len(scores) < 350:
            key, path = paths.popleft()
            explanation = {"entity": names[key]}
            if path:
                explanation.update(path[-1], path=path)
            for identifier in sorted(mentions.get(key, ())):
                scores.setdefault(identifier, (4 - len(path), explanation))
            if len(path) == 3:
                continue
            for target, edge in adjacency[key][:50]:
                if target not in visited:
                    visited.add(target)
                    paths.append((target, [*path, {"via": names[key], "to": names[target],
                                                  "relation": edge["relation"], "source_id": edge["entry"]}]))
        ranks = []
        if collection != "topics":
            for identifier, (score, match) in scores.items():
                item = items[identifier]
                if not source or item["source"] == source:
                    ranks.append((score, {**item, "excerpt": item["body"][:850], "graph_match": match}))
        if scores and collection != "memories":
            with self.store.connect() as db:
                for row in db.execute("""SELECT e.*,s.memory,r.state AS topic_state FROM entries e JOIN topic_sources s ON s.topic=e.id
                    LEFT JOIN topic_reviews r ON r.topic=e.id
                    WHERE e.space=? AND (?='' OR e.source=?) AND NOT EXISTS
                    (SELECT 1 FROM topic_reviews r WHERE r.topic=e.id AND r.state='dismissed')
                    ORDER BY e.updated_at DESC,s.position""", (space, source, source)):
                    if row["memory"] in scores:
                        item = self.store.unpack(row)
                        item.pop("memory")
                        ranks.append((1, {**item, "excerpt": item["body"][:850], "graph_match": scores[row["memory"]][1]}))
        relevant = defaultdict(list)
        states = claim_states(claims, conflicts)
        # Attach terminal evidence as well as the direct comparison. A query
        # might match only the title of the first record in a long chain.
        active = defaultdict(dict)
        for identifier, facts in states.items():
            item = items[identifier]
            for fact in facts:
                if fact["status"] != "historical":
                    active[fact["fact_id"]][equal_value(fact["value"])] = {
                        **compact_record(item), "value": fact["value"], "quote": fact["quote"],
                        "space": space, "updated_at": item["updated_at"], "status": fact["status"]}
        for pair in conflicts:
            for side in ("older", "newer"):
                relevant[pair[side]["id"]].append(pair)
        for facts in states.values():
            for fact in facts:
                if fact["status"] == "historical":
                    fact["successors"] = list(active[fact["fact_id"]].values())[:4]
        evolution = defaultdict(list)
        for edge in self.evolution(items, claims, conflicts):
            left, right = edge["from"]["id"], edge["to"]["id"]
            evolution[left].append(edge)
            evolution[right].append(edge)
            if collection != "topics" and (left in scores) != (right in scores):
                start, target = (left, right) if left in scores else (right, left)
                item = items[target]
                if not source or item["source"] == source:
                    ranks.append((1, {**item, "excerpt": item["body"][:850], "graph_match": {**scores[start][1],
                        "evolution": edge["type"], "source_id": start}}))
        out = {}
        for _, item in sorted(ranks, key=lambda row: (-row[0], row[1]["updated_at"], row[1]["id"])):
            item.pop("body", None)
            out.setdefault(item["id"], item)
        return list(out.values())[:200], relevant, evolution, states

    def topic_review(self, item, sources=None):
        with self.store.connect() as db:
            review = db.execute("SELECT state,proposed FROM topic_reviews WHERE topic=?", (item["id"],)).fetchone()
        sources = self.topic_sources(item) if sources is None else sources
        proposed = json.loads(review["proposed"]) if review else []
        current = [source.get("id") for source in sources]
        return {"state": review["state"] if review else "confirmed", "automatic": review is not None,
                "stale": any(source["status"] != "current" for source in sources)
                         or bool(proposed and set(current) != set(proposed)), "proposed": proposed}

    def review_topic(self, space, topic_id, state, expected):
        if state not in ("pending", "confirmed", "dismissed"):
            raise ValueError("Unknown topic review state")
        with self.store.connect(write=True) as db:
            topic = self.store.need_entry(db, topic_id)
            if topic["space"] != space or topic["collection"] != "topics":
                raise KeyError("Topic not found")
            if topic["updated_at"] != expected:
                raise ValueError("Topic changed during review. Reload before submitting")
            changed = db.execute("UPDATE topic_reviews SET state=? WHERE topic=?", (state, topic_id))
            if not changed.rowcount:
                raise ValueError("This topic was created manually")
        return self.topic_review(self.store.get(topic_id))

    def topic_sources(self, item):
        with self.store.connect() as db:
            rows = list(db.execute("""SELECT s.memory,s.stamp,e.id,e.title,e.collection,e.source,e.origin,e.origin_message,
                e.updated_at,e.space,p.metadata FROM topic_sources s LEFT JOIN entries e ON e.id=s.memory
                LEFT JOIN knowledge_profiles p ON p.entry=e.id AND p.stamp=e.updated_at
                WHERE s.topic=? ORDER BY s.position""", (item["id"],)))
        items, _, _, _, _, claims = self.read(item["space"])
        decisions = self.conflicts(item["space"], items, claims)
        result = []
        for index, row in enumerate(rows, 1):
            if row["id"] and row["space"] == item["space"]:
                current = self.topic_stamp(row, decisions)
                legacy = self.topic_stamp(row, decisions, legacy=True)
                compatible = (current, legacy, row["updated_at"]) if not row["metadata"] else (current, legacy)
                status = "current" if row["stamp"] in compatible else "changed"
                result.append({**compact_record(row), "number": index, "status": status})
            else:
                result.append({"number": index, "status": "missing"})
        return result

    @staticmethod
    def topic_stamp(item, conflicts, legacy=False):
        basis = sorted((pair["id"], pair["resolution"]) for pair in conflicts
                       if item["id"] in (pair["older"]["id"], pair["newer"]["id"]))
        metadata = item["metadata"] if "metadata" in item.keys() else None
        return item["updated_at"] + ":" + hashlib.sha256(json.dumps(basis if legacy else [basis, metadata]).encode()).hexdigest()

    def save_topic(self, space, title, expected, body, conflicts, topic_id=None, discovery=None):
        with self.store.connect(write=True) as db:
            if discovery:
                cluster, generation = discovery
                current = db.execute("SELECT generation FROM background_scans WHERE space=?", (space,)).fetchone()
                if not current or current[0] != generation:
                    raise ValueError("Topic discovery changed during synthesis")
                if db.execute("SELECT 1 FROM topic_reviews WHERE space=? AND cluster=?", (space, cluster)).fetchone():
                    raise ValueError("Topic already discovered")
            if topic_id:
                topic = self.store.need_entry(db, topic_id)
                if topic["collection"] != "topics" or topic["space"] != space:
                    raise ValueError("Choose a topic from the same Space")
            for source in expected:
                live = self.store.need_entry(db, source["id"])
                if live["updated_at"] != source["updated_at"] or live["space"] != space:
                    raise ValueError("A topic source changed during synthesis. Try again")
            topic_id = self.store.save_entry(db, {"space": space, "collection": "topics", "title": title, "body": body}, topic_id)
            db.execute("DELETE FROM topic_sources WHERE topic=?", (topic_id,))
            for index, row in enumerate(expected):
                profile = db.execute("SELECT metadata FROM knowledge_profiles WHERE entry=? AND stamp=?",
                                     (row["id"], row["updated_at"])).fetchone()
                metadata = profile[0] if profile else None
                if metadata != row.get("metadata"):
                    raise ValueError("A topic source profile changed during synthesis. Try again")
                db.execute("INSERT INTO topic_sources VALUES (?,?,?,?)",
                           (topic_id, row["id"], self.topic_stamp({**row, "metadata": metadata}, conflicts), index))
            if discovery:
                db.execute("INSERT INTO topic_reviews(topic,space,cluster,state) VALUES (?,?,?,'pending')", (topic_id, space, cluster))
            else:
                db.execute("UPDATE topic_reviews SET state='pending',proposed='[]' WHERE topic=?", (topic_id,))
        topic = self.store.get(topic_id)
        sources = self.topic_sources(topic)
        return {**topic, "sources": sources, "review": self.topic_review(topic, sources)}

    def restore_topic_version(self, space, topic_id, revision):
        with self.store.connect(write=True) as db:
            topic = self.store.need_entry(db, topic_id)
            if topic["collection"] != "topics" or topic["space"] != space:
                raise ValueError("Choose a topic from the same Space")
            version = db.execute("SELECT snapshot FROM versions WHERE entry=? AND revision=?", (topic_id, revision)).fetchone()
            if not version:
                raise KeyError("Topic version does not exist")
            snapshot = json.loads(version["snapshot"])
            if not snapshot.get("sources"):
                raise ValueError("This version does not have archived sources")
            self.store.save_entry(db, {key: snapshot[key] for key in ("title", "body", "tags")}, topic_id)
            db.execute("DELETE FROM topic_sources WHERE topic=?", (topic_id,))
            db.executemany("INSERT INTO topic_sources VALUES (?,?,?,?)", [(topic_id, entry["memory"], entry["stamp"], entry["position"])
                for entry in snapshot["sources"]])
        topic = self.store.get(topic_id)
        return {**topic, "sources": self.topic_sources(topic)}
