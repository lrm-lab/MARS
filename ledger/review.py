import hashlib
import json
import re
from collections import defaultdict

from .knowledge import compact_record, equal_value, evidence_order, independent, normalize


def proposals(items, names, aliases, claims, relations, conflicts, space):
    def proposal(kind, key, title, body, identifiers, **options):
        fingerprint = hashlib.sha256(json.dumps([space, kind, key], ensure_ascii=False).encode()).hexdigest()
        sources = [{**compact_record(items[identifier]), "stamp": items[identifier]["updated_at"]}
                   for identifier in identifiers]
        return fingerprint, {"kind": kind, "title": title[:240], "body": body, "sources": sources, **options}

    by_body, by_label, repeated = defaultdict(list), defaultdict(lambda: defaultdict(set)), defaultdict(set)
    by_entity = defaultdict(set)
    open_entries = {pair[side]["id"] for pair in conflicts if pair["resolution"] == "open" for side in ("older", "newer")}
    for identifier, item in items.items():
        by_body[(item["project"], normalize(item["body"]))].append(identifier)
        for label in item["tags"]:
            key = normalize(label)
            by_label[aliases.get(key, key)][label].add(identifier)
    for claim in claims:
        by_entity[claim["entity_key"]].add(claim["entry"])
        item = items[claim["entry"]]
        if claim["quote"] and item["kind"] in {"procedure", "preference"} and item["id"] not in open_entries:
            key = (item["kind"], item["project"], claim["entity_key"], normalize(claim["scope"]),
                   normalize(claim["property"]), equal_value(claim["value"]))
            repeated[key].add(item["id"])
    for key, identifiers in repeated.items():
        sources = independent(items, identifiers)
        if len(sources) >= 2:
            kind = "skill" if key[0] == "procedure" else "rule"
            title = items[sources[0]]["title"]
            body = "\n\n".join(f"[{index}] {items[identifier]['body'][:1800]}" for index, identifier in enumerate(sources[:5], 1))
            yield proposal(kind, key, title, body, sources[:5])
    for (_, body), identifiers in by_body.items():
        if len(identifiers) >= 2:
            canonical, *duplicates = sorted(identifiers, key=lambda identifier: (
                not items[identifier]["pinned"], not items[identifier]["origin"], evidence_order(items[identifier])))
            yield proposal("duplicate_memory", [canonical, *sorted(duplicates)], items[canonical]["title"],
                           items[canonical]["body"][:850], [canonical, *duplicates])
    for key, labels in by_label.items():
        if len(labels) >= 2:
            canonical = next((label for label in labels if label == names.get(key)),
                             max(labels, key=lambda label: (len(labels[label]), label)))
            identifiers = sorted(set().union(*labels.values()))
            yield proposal("duplicate_label", [key, sorted(labels)], canonical, " / ".join(sorted(labels)),
                           identifiers, canonical=canonical, labels=sorted(labels))
    for identifier, item in items.items():
        if item["kind"] != "fact":
            continue
        text = item["body"]
        match = re.match(r"^(?:已?确认(?:的)?决定|决策|Decision)\s*[:：]", text, re.IGNORECASE)
        procedural = re.match(r"^(?:操作流程|Procedure|Runbook)\s*[:：]", text, re.IGNORECASE)
        if match or procedural:
            kind = "decision" if match else "procedure"
            yield proposal("memory_type", [identifier, kind], item["title"], item["body"][:850], [identifier], target=kind)
    for edge in relations:
        if not edge["quote"]:
            continue
        left, right = edge["subject_key"], edge["object_key"]
        sources = independent(items, by_entity[left] | by_entity[right] | {edge["entry"]})
        domains = {items[identifier]["project"] for identifier in sources} - {""}
        if len(sources) >= 3 and len(domains) >= 2:
            title = f"{edge['subject']} · {edge['object']}"
            evidence = "\n".join(f"[{index}] {items[identifier]['body'][:420]}" for index, identifier in enumerate(sources, 1))
            yield proposal("insight", [left, normalize(edge["relation"]), right], title,
                           f"{edge['quote']}\n\n{evidence}", sources)


def list_drafts(store, space):
    with store.connect() as db:
        return [{"id": row["id"], "state": row["state"], "revision": revision(row["proposal"]), **json.loads(row["proposal"])}
                for row in db.execute("""SELECT * FROM knowledge_drafts WHERE space=?
                    ORDER BY state!='pending',kind,id LIMIT 100""", (space,))]


def revision(proposal):
    return hashlib.sha256(proposal.encode()).hexdigest()


def review_draft(store, space, identifier, state, edited):
    if state not in {"applied", "dismissed", "pending"}:
        raise ValueError("Unknown suggestion review state")
    with store.connect(write=True) as db:
        row = db.execute("SELECT * FROM knowledge_drafts WHERE space=? AND id=?", (space, identifier)).fetchone()
        if not row:
            raise KeyError("Suggestion not found")
        draft = json.loads(row["proposal"])
        if row["state"] == "applied":
            if state != "applied":
                raise ValueError("An accepted suggestion cannot be reopened")
            return {"state": state, "result": draft.get("result")}
        if edited.get("revision") != revision(row["proposal"]):
            raise ValueError("Suggestion was refreshed. Reload before reviewing")
        if state == "applied":
            sources = [store.need_entry(db, item["id"]) for item in draft["sources"]]
            if any(item["space"] != space or item["updated_at"] != snapshot["stamp"]
                   for item, snapshot in zip(sources, draft["sources"])):
                raise ValueError("Suggestion sources changed. Review the refreshed suggestion")
            kind = row["kind"]
            if kind in {"rule", "skill", "insight"}:
                target = {"rule": "preference", "skill": "procedure", "insight": "insight"}[kind]
                draft["result"] = store.save_entry(db, {"space": space, "title": edited.get("title", draft["title"]),
                    "body": edited.get("body", draft["body"]), "kind": target, "pinned": kind == "rule"})
                for item in sources:
                    a, b = sorted((draft["result"], item["id"]))
                    db.execute("INSERT INTO links VALUES (?,?,?)", (a, b, "支持来源"))
            elif kind == "memory_type":
                store.save_entry(db, {"kind": draft["target"]}, sources[0]["id"])
            elif kind == "duplicate_label":
                for item in sources:
                    updated = [draft["canonical"] if tag in draft["labels"] else tag for tag in json.loads(item["tags"])]
                    store.save_entry(db, {"tags": list(dict.fromkeys(updated))}, item["id"])
            elif kind == "duplicate_memory":
                canonical = sources[0]["id"]
                for item in sources[1:]:
                    duplicate = item["id"]
                    db.execute("INSERT OR IGNORE INTO consolidated_memories VALUES (?,?)", (duplicate, canonical))
                    a, b = sorted((duplicate, canonical))
                    db.execute("INSERT OR IGNORE INTO links VALUES (?,?,?)", (a, b, "重复证据"))
                db.execute("UPDATE background_scans SET generation=generation+1,due=unixepoch() WHERE space=?", (space,))
        db.execute("UPDATE knowledge_drafts SET state=?,proposal=? WHERE id=?",
                   (state, json.dumps(draft, ensure_ascii=False), identifier))
        return {"state": state, "result": draft.get("result")}
