import hashlib
import json
import re
import unicodedata
from collections import defaultdict, deque
from datetime import datetime, timezone
from decimal import Decimal
from itertools import combinations, product


RECALL_REQUEST = re.compile(
    r"(?i)不含新事实|只读.{0,20}回查|(?:只|仅).{0,20}(?:依据|根据|使用).{0,20}(?:项目简报|启动简报|共享记忆|已有记忆)"
    r"|(?:查询|检索|回顾|复述|找出).{0,30}(?:共享记忆|项目简报|启动简报)"
    r"|\b(?:according to|from|using) (?:the )?(?:project briefing|startup briefing|working memory|shared memory|"
    r"stored memories|memory ledger)\b|\bwhat did we (?:previously )?(?:decide|record|remember)\b"
)
READONLY_RECAP = re.compile(r"(?:从|通过|用)\s*(?:共享记忆|已有记忆|历史记忆).{0,16}(?:复述|回查|回顾|查证)")
RECALL_SOURCE = re.compile(
    r"(?i)项目简报|启动简报|共享记忆|已有记忆|历史记忆|memory[ -]ledger|ledger_(?:search|read|working_memory)"
    r"|project briefing|startup briefing|working memory|shared memory|stored memories"
)
READONLY_SCOPE = re.compile(r"(?i)不含新事实|只读|(?:只|仅).{0,20}(?:依据|根据|使用)|\bread[ -]only\b|\bonly\b")


def recall_request(text, *, require_readonly=False):
    if require_readonly and not (RECALL_SOURCE.search(text) and READONLY_SCOPE.search(text)):
        return False
    return bool(RECALL_REQUEST.search(text) or ("只读" in text and READONLY_RECAP.search(text)))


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


def claim_key(claim, item):
    return (claim["entity_key"], normalize(claim["property"]), normalize(claim["scope"] or item["project"]))


def superseded_claims(items, claims, conflicts):
    cutoffs = {}
    for pair in conflicts:
        resolution = pair["resolution"]
        if resolution not in ("older_current", "newer_current"):
            continue
        loser = pair["newer" if resolution == "older_current" else "older"]
        key = (pair["entity_key"], normalize(pair["property"]), pair["scope"], equal_value(loser["value"]))
        cutoff = evidence_order(items[pair["newer"]["id"]])
        cutoffs[key] = max(cutoff, cutoffs.get(key, cutoff))
    superseded = defaultdict(set)
    for claim in claims:
        item = items[claim["entry"]]
        key = (*claim_key(claim, item), equal_value(claim["value"]))
        if key in cutoffs and evidence_order(item) <= cutoffs[key]:
            superseded[item["id"]].add(key)
    return superseded


def current_statements(items, claims, superseded):
    statements = defaultdict(list)
    for claim in claims:
        identifier = claim["entry"]
        key = (*claim_key(claim, items[identifier]), equal_value(claim["value"]))
        if key not in superseded.get(identifier, ()) and claim["quote"]:
            scope = f" ({claim['scope']})" if claim["scope"] else ""
            statements[identifier].append(f"{claim['entity']} · {claim['property']} = {claim['value']}{scope}")
    return {identifier: " · ".join(dict.fromkeys(lines)) for identifier, lines in statements.items()}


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

    def recall_echoes(self, space):
        with self.store.connect() as db:
            candidates = db.execute("""SELECT e.id,e.origin,(SELECT u.text FROM messages u
                WHERE u.thread=m.thread AND u.role='user' AND u.ordinal<m.ordinal
                ORDER BY u.ordinal DESC LIMIT 1) AS prompt
                FROM entries e JOIN messages m ON m.thread=e.origin AND m.id=e.origin_message
                WHERE e.space=? AND e.collection='memories' AND m.role='assistant'""", (space,))
            echoes = {row["id"]: row["origin"] for row in candidates
                      if row["prompt"] and recall_request(row["prompt"], require_readonly=True)}
            threads = set(echoes.values())
            if threads:
                for row in db.execute("""SELECT thread,text FROM messages WHERE role='user'
                    AND thread IN (SELECT value FROM json_each(?))""", (json.dumps(sorted(threads)),)):
                    if not recall_request(row["text"], require_readonly=True):
                        threads.discard(row["thread"])
        return set(echoes), threads

    def read(self, space, *, active_only=False, exclude=None):
        if exclude is None:
            exclude = self.recall_echoes(space)[0] if active_only else ()
        with self.store.connect() as db:
            items = [self.store.unpack(row) for row in db.execute("""SELECT e.*,p.metadata,
                (SELECT time FROM messages m WHERE m.thread=e.origin AND m.id=e.origin_message) AS evidence_time FROM entries e
                LEFT JOIN knowledge_profiles p ON p.entry=e.id AND p.stamp=e.updated_at
                WHERE e.space=? AND e.collection='memories' AND (?=0 OR NOT EXISTS (
                    SELECT 1 FROM consolidated_memories d WHERE d.duplicate=e.id))
                AND e.id NOT IN (SELECT value FROM json_each(?))
                ORDER BY e.created_at,e.id""", (space, active_only, json.dumps(sorted(exclude))))]
        by_id, names, aliases, mentions, relations, claims = {}, {}, defaultdict(set), defaultdict(set), [], []
        for item in items:
            identifier = item["id"]
            by_id[identifier] = item
            profile = direct_profile(item)
            metadata = item.pop("metadata")
            item["profile_analyzed"] = metadata is not None
            explicit = json.loads(metadata) if metadata else {}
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
        groups = defaultdict(lambda: defaultdict(dict))
        for claim in claims:
            entry = by_id[claim["entry"]]
            key = claim_key(claim, entry)
            value = equal_value(claim["value"])
            groups[key][value][entry["id"]] = claim
        with self.store.connect() as db:
            reviews = dict(db.execute("SELECT id,resolution FROM knowledge_resolutions WHERE space=?", (space,)))
        result = []
        for (entity, attribute, scope), groups_by_value in groups.items():
            for left_claim, right_claim in (pair for left, right in combinations(groups_by_value.values(), 2)
                                             for pair in product(left.values(), right.values())):
                if left_claim["entry"] == right_claim["entry"]:
                    continue
                older, newer = sorted((left_claim, right_claim),
                    key=lambda part: evidence_order(by_id[part["entry"]]))
                signature = [entity, attribute, scope, older["entry"], equal_value(older["value"]), newer["entry"], equal_value(newer["value"])]
                identifier = hashlib.sha256(json.dumps(signature).encode()).hexdigest()[:32]
                result.append({"id": identifier, "entity": newer["entity"], "entity_key": entity,
                    "property": newer["property"], "scope": scope,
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
            if any(self.store.need_entry(db, match[side]["id"])["updated_at"] != items[match[side]["id"]]["updated_at"]
                   for side in ("older", "newer")):
                raise ValueError("Conflict evidence changed. Reload before reviewing")
            db.execute("""INSERT INTO knowledge_resolutions VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET resolution=excluded.resolution""",
                (identifier, space, match["older"]["id"], match["newer"]["id"], resolution))
        return {**match, "resolution": resolution}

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
            edges[(head["id"], tail["id"], relation)] = {"from": head, "to": tail, "type": relation,
                "entity": pair["entity"], "property": pair["property"], "scope": pair["scope"], "conflict": pair["id"]}
        groups = defaultdict(dict)
        for claim in claims:
            record = items[claim["entry"]]
            if not claim["quote"]:
                continue
            scope = normalize(claim["scope"] or record["project"])
            groups[(claim["entity_key"], scope)].setdefault(record["id"], {})[
                (normalize(claim["property"]), equal_value(claim["value"]))] = claim
        for (_, scope), members in groups.items():
            previous = defaultdict(dict)
            recent = {}
            for identifier in sorted(members, key=lambda key: evidence_order(items[key])):
                origin = items[identifier]["origin"] or identifier
                current = members[identifier]
                connected = set()
                for key, claim in current.items():
                    prior = next((entry for other, entry in reversed(previous[key].items()) if other != origin), None)
                    previous[key][origin] = identifier
                    if not prior:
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

    def recall_exclusions(self, space, items, conflicts, superseded, echoes, recall_threads):
        excluded = set(superseded) | echoes | recall_threads
        excluded.update(items[identifier]["origin"] for identifier in superseded if items[identifier]["origin"])
        if not superseded and not echoes:
            return excluded
        with self.store.connect() as db:
            rows = db.execute("""SELECT s.topic,s.stamp,e.id,e.updated_at,p.metadata
                FROM topic_sources s JOIN entries e ON e.id=s.memory
                LEFT JOIN knowledge_profiles p ON p.entry=e.id AND p.stamp=e.updated_at
                WHERE e.space=?""", (space,))
            for row in rows:
                if row["id"] in echoes or (row["id"] in superseded and row["stamp"] != self.topic_stamp(row, conflicts)):
                    excluded.add(row["topic"])
        return excluded

    def search(self, space, collection, query, source, *, include_history=False):
        if not query or collection not in ("", "memories", "topics"):
            return [], {}, {}, set()
        echoes, recall_threads = (set(), set()) if include_history else self.recall_echoes(space)
        items, names, aliases, mentions, relations, claims = self.read(space, active_only=True, exclude=echoes)
        conflicts = self.conflicts(space, items, claims)
        superseded = {} if include_history else superseded_claims(items, claims, conflicts)
        excluded = self.recall_exclusions(space, items, conflicts, superseded, echoes, recall_threads)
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
            projections = current_statements(items, claims, superseded) if superseded else {}
            for identifier in superseded:
                if identifier in projections and query in normalize(projections[identifier]):
                    scores.setdefault(identifier, (3, {"entity": items[identifier]["title"]}))
            for identifier, (score, match) in scores.items():
                item = items[identifier]
                if source and item["source"] != source:
                    continue
                if identifier in superseded:
                    if identifier in projections:
                        current = projections[identifier]
                        ranks.append((score, {**item, "title": current[:160], "excerpt": current[:850],
                                              "graph_match": {**match, "entity": current[:160]}}))
                else:
                    ranks.append((score, {**item, "excerpt": item["body"][:850], "graph_match": match}))
        if scores and collection != "memories":
            with self.store.connect() as db:
                for row in db.execute("""SELECT e.*,s.memory,r.state AS topic_state FROM entries e JOIN topic_sources s ON s.topic=e.id
                    LEFT JOIN topic_reviews r ON r.topic=e.id
                    WHERE e.space=? AND (?='' OR e.source=?) AND NOT EXISTS
                    (SELECT 1 FROM topic_reviews r WHERE r.topic=e.id AND r.state='dismissed')
                    ORDER BY e.updated_at DESC,s.position""", (space, source, source)):
                    if row["memory"] in scores and row["id"] not in excluded:
                        item = self.store.unpack(row)
                        item.pop("memory")
                        ranks.append((1, {**item, "excerpt": item["body"][:850], "graph_match": scores[row["memory"]][1]}))
        relevant = defaultdict(list)
        for pair in conflicts:
            if not include_history and any(pair[side]["id"] in superseded for side in ("older", "newer")):
                continue
            for key in ("older", "newer"):
                relevant[pair[key]["id"]].append(pair)
        evolution = defaultdict(list)
        for edge in self.evolution(items, claims, conflicts):
            left, right = edge["from"]["id"], edge["to"]["id"]
            if left in excluded or right in excluded:
                continue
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
        return list(out.values())[:200], relevant, evolution, excluded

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
        echoes, _ = self.recall_echoes(item["space"])
        items, _, _, _, _, claims = self.read(item["space"], exclude=echoes)
        decisions = self.conflicts(item["space"], items, claims)
        result = []
        for index, row in enumerate(rows, 1):
            if row["id"] and row["space"] == item["space"]:
                current = self.topic_stamp(row, decisions)
                legacy = self.topic_stamp(row, decisions, legacy=True)
                compatible = (current, legacy, row["updated_at"]) if not row["metadata"] else (current, legacy)
                status = "current" if row["id"] not in echoes and row["stamp"] in compatible else "changed"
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
