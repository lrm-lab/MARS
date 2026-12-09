import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from itertools import combinations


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


def direct_profile(item):
    entities = [{"name": name, "aliases": []} for name in item["tags"]]
    claims = []
    relations = []
    patterns = (
        r"(?m)^([^\n|]{1,85})\|[ \t]*([^=\n]{1,85})=[ \t]*([^\n]{1,160})$",
        r"(?m)^([^。；！\n|]{1,38})的([^。；！\n|]{1,30}?)[ \t]*(?:设为|改为|为|是)[ \t]*([^。；！\n]{1,110})[。；！]?$",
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
    return {"entities": entities, "claims": claims[:30], "relations": relations[:30]}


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


def evidence_order(item):
    for value in (item.get("evidence_time"), item["created_at"]):
        if not value:
            continue
        try:
            instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return (instant.replace(tzinfo=timezone.utc) if instant.tzinfo is None else instant).timestamp(), item["id"]
        except ValueError:
            continue
    return 0, item["id"]


def matches_name(query, value):
    return (len(value) >= 2 and re.search(r"(?<![a-z0-9])" + re.escape(value) + r"(?![a-z0-9])", query) is not None)


class Knowledge:
    def __init__(self, store):
        self.store = store

    def read(self, space):
        with self.store.connect() as db:
            items = [self.store.unpack(row) for row in db.execute("""SELECT e.*,p.metadata,
                (SELECT time FROM messages m WHERE m.thread=e.origin AND m.id=e.origin_message) AS evidence_time FROM entries e
                LEFT JOIN knowledge_profiles p ON p.entry=e.id AND p.stamp=e.updated_at
                WHERE e.space=? AND e.collection='memories' ORDER BY e.created_at,e.id""", (space,))]
        by_id, names, aliases, mentions, relations, claims = {}, {}, defaultdict(set), defaultdict(set), [], []
        for item in items:
            identifier = item["id"]
            by_id[identifier] = item
            profile = direct_profile(item)
            metadata = item.pop("metadata")
            explicit = json.loads(metadata) if metadata else {}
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
        for claim in claims:
            claim["entity_key"] = resolved.get(normalize(claim["entity"]), normalize(claim["entity"]))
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
        return {"inferred": direct_profile(item), "explicit": json.loads(row["metadata"]) if row else None}

    def conflicts(self, space, by_id, claims):
        groups = defaultdict(dict)
        for claim in claims:
            entry = by_id[claim["entry"]]
            key = (claim["entity_key"], normalize(claim["property"]), normalize(claim["scope"] or entry["project"]))
            value = equal_value(claim["value"])
            groups[key][(entry["id"], value)] = claim
        with self.store.connect() as db:
            reviews = dict(db.execute("SELECT id,resolution FROM knowledge_resolutions WHERE space=?", (space,)))
        result = []
        for (entity, attribute, scope), members in groups.items():
            for (left, left_value), (right, right_value) in combinations(members, 2):
                if left == right or left_value == right_value:
                    continue
                older, newer = sorted((members[(left, left_value)], members[(right, right_value)]),
                    key=lambda part: evidence_order(by_id[part["entry"]]))
                signature = [entity, attribute, scope, older["entry"], equal_value(older["value"]), newer["entry"], equal_value(newer["value"])]
                identifier = hashlib.sha256(json.dumps(signature).encode()).hexdigest()[:32]
                result.append({"id": identifier, "entity": newer["entity"], "property": newer["property"], "scope": scope,
                    "older": {**compact_record(by_id[older["entry"]]), "value": older["value"], "quote": older["quote"]},
                    "newer": {**compact_record(by_id[newer["entry"]]), "value": newer["value"], "quote": newer["quote"]},
                    "resolution": reviews.get(identifier, "open")})
        result.sort(key=lambda row: evidence_order(by_id[row["newer"]["id"]]), reverse=True)
        return sorted(result, key=lambda row: row["resolution"] != "open")

    def review(self, space, identifier, resolution):
        if resolution not in ("open", "newer_current", "older_current", "separate_contexts"):
            raise ValueError("Unknown conflict resolution")
        items, _, _, _, _, claims = self.read(space)
        match = next((row for row in self.conflicts(space, items, claims) if row["id"] == identifier), None)
        if not match:
            raise KeyError("Conflict no longer exists")
        with self.store.connect(write=True) as db:
            db.execute("""INSERT INTO knowledge_resolutions VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET resolution=excluded.resolution""",
                (identifier, space, match["older"]["id"], match["newer"]["id"], resolution))
        return {**match, "resolution": resolution}

    def overview(self, space):
        items, names, aliases, mentions, relations, claims = self.read(space)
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
        return {"entities": entities[:100], "relations": relations[:100], "conflicts": self.conflicts(space, items, claims)[:100],
                "suggestions": suggestions[:24]}

    def search(self, space, collection, query, source):
        if not query or collection not in ("", "memories", "topics"):
            return [], {}
        items, names, aliases, mentions, relations, claims = self.read(space)
        query = normalize(query)
        direct = {aliases.get(name, name) for name in names.keys() | aliases.keys() if matches_name(query, name)}
        scores = {}
        for key in sorted(direct):
            for identifier in mentions.get(key, ()):
                scores[identifier] = (3, {"entity": names[key]})
        for edge in relations:
            subject, target = edge["subject_key"], edge["object_key"]
            if (subject in direct) != (target in direct):
                adjacent = target if subject in direct else subject
                explanation = {"entity": names[adjacent], "relation": edge["relation"],
                               "via": names[subject if subject in direct else target], "source_id": edge["entry"]}
                for identifier in mentions.get(adjacent, ()):
                    scores.setdefault(identifier, (2, explanation))
        ranks = []
        if collection != "topics":
            for identifier, (score, match) in scores.items():
                item = items[identifier]
                if not source or item["source"] == source:
                    ranks.append((score, {**item, "excerpt": item["body"][:850], "graph_match": match}))
        if scores and collection != "memories":
            with self.store.connect() as db:
                for row in db.execute("""SELECT e.*,s.memory FROM entries e JOIN topic_sources s ON s.topic=e.id
                    WHERE e.space=? AND (?='' OR e.source=?) ORDER BY e.updated_at DESC,s.position""", (space, source, source)):
                    if row["memory"] in scores:
                        item = self.store.unpack(row)
                        item.pop("memory")
                        ranks.append((1, {**item, "excerpt": item["body"][:850], "graph_match": scores[row["memory"]][1]}))
        relevant = defaultdict(list)
        for pair in self.conflicts(space, items, claims):
            for key in ("older", "newer"):
                relevant[pair[key]["id"]].append(pair)
        out = {}
        for _, item in sorted(ranks, key=lambda row: (-row[0], row[1]["updated_at"], row[1]["id"])):
            item.pop("body", None)
            out.setdefault(item["id"], item)
        return list(out.values())[:200], relevant

    def topic_sources(self, item):
        with self.store.connect() as db:
            rows = list(db.execute("""SELECT s.memory,s.stamp,e.id,e.title,e.collection,e.source,e.origin,e.origin_message,
                e.updated_at,e.space FROM topic_sources s LEFT JOIN entries e ON e.id=s.memory
                WHERE s.topic=? ORDER BY s.position""", (item["id"],)))
        items, _, _, _, _, claims = self.read(item["space"])
        decisions = self.conflicts(item["space"], items, claims)
        result = []
        for index, row in enumerate(rows, 1):
            if row["id"] and row["space"] == item["space"]:
                current = self.topic_stamp(row, decisions)
                status = "current" if row["stamp"] in (current, row["updated_at"]) else "changed"
                result.append({**compact_record(row), "number": index, "status": status})
            else:
                result.append({"number": index, "status": "missing"})
        return result

    @staticmethod
    def topic_stamp(item, conflicts):
        basis = sorted((pair["id"], pair["resolution"]) for pair in conflicts
                       if item["id"] in (pair["older"]["id"], pair["newer"]["id"]))
        return item["updated_at"] + ":" + hashlib.sha256(json.dumps(basis).encode()).hexdigest()

    def save_topic(self, space, title, expected, body, conflicts, topic_id=None):
        with self.store.connect(write=True) as db:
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
            db.executemany("INSERT INTO topic_sources VALUES (?,?,?,?)", [(topic_id, row["id"], self.topic_stamp(row, conflicts), index)
                for index, row in enumerate(expected)])
        topic = self.store.get(topic_id)
        return {**topic, "sources": self.topic_sources(topic)}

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
