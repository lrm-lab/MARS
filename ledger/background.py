import hashlib
import json
import logging
import sqlite3
import time
from collections import defaultdict
from datetime import datetime

from .knowledge import compact_record, evidence_order, independent, normalize
from .review import proposals


def discover(items, names, mentions, relations, claims, evolution):
    candidates = defaultdict(set)
    scopes = defaultdict(set)
    for claim in claims:
        scope = normalize(claim["scope"])
        if scope:
            scopes[(claim["entity_key"], claim["entry"])].add(scope)
    for key, identifiers in mentions.items():
        if len(key) < 2:
            continue
        for identifier in identifiers:
            project = items[identifier]["project"]
            candidates[(key, project, "")].add(identifier)
            for scope in scopes.get((key, identifier), ()):
                candidates[(key, project, scope)].add(identifier)
    # Follow grounded relations within a project and scope. Two common tags
    # alone do not establish an edge between entities.
    for edge in relations:
        if not edge["quote"]:
            continue
        left, right = edge["subject_key"], edge["object_key"]
        project = items[edge["entry"]]["project"]
        candidates[(left, project, "")].update(
            identifier for identifier in mentions[right]
            if items[identifier]["project"] == project and not scopes.get((right, identifier)))
    for link in evolution:
        left, right = link["from"]["id"], link["to"]["id"]
        if items[left]["project"] == items[right]["project"]:
            project = items[left]["project"]
            scope = "" if normalize(project) == link["scope"] else link["scope"]
            candidates[(normalize(link["entity"]), project, scope)].update((left, right))
    output = []
    for (key, project, scope), identifiers in candidates.items():
        sources = independent(items, identifiers)
        if len(sources) < 3 or key not in names:
            continue
        cluster = hashlib.sha256(json.dumps([key, project, scope]).encode()).hexdigest()
        title = names[key] + (f" · {scope}" if scope else "")
        output.append({"cluster": cluster, "title": title[:240], "sources": sources,
                       "scope": scope,
                       "origins": {items[source]["origin"] or source for source in sources}})
    return sorted(output, key=lambda candidate: (-len(candidate["sources"]), bool(candidate["scope"]), candidate["cluster"]))


def project_summaries(items, claims, conflicts):
    summaries = defaultdict(list)
    replaced = {(pair["older"]["id"], normalize(pair["property"])) for pair in conflicts if pair["resolution"] == "newer_current"}
    replaced.update((pair["newer"]["id"], normalize(pair["property"])) for pair in conflicts if pair["resolution"] == "older_current")
    historical = {identifier for identifier, _ in replaced}
    open_issues = defaultdict(list)
    for pair in conflicts:
        if pair["resolution"] == "open":
            for side in ("older", "newer"):
                open_issues[pair[side]["id"]].append(pair["id"])
    statements = defaultdict(list)
    for claim in claims:
        if (claim["entry"], normalize(claim["property"])) not in replaced and claim["quote"]:
            statements[claim["entry"]].append(f"{claim['entity']} · {claim['property']} = {claim['value']}")
    for item in sorted(items.values(), key=lambda item: (not item["pinned"], -evidence_order(item)[0])):
        identifier = item["id"]
        if identifier in historical and not statements[identifier]:
            continue
        summary = summaries[item["project"]]
        if len(summary) < 8:
            body = " · ".join(dict.fromkeys(statements[identifier])) or item["body"]
            summary.append({**compact_record(item), "kind": item["kind"], "body": body[:450],
                            "open_conflicts": open_issues[identifier][:4], "updated_at": item["updated_at"]})
    return summaries


class Background:
    def __init__(self, intelligence):
        self.intelligence = intelligence
        self.store = intelligence.store
        self.knowledge = intelligence.knowledge

    def schedule(self):
        with self.store.connect(write=True) as db:
            db.execute("""INSERT INTO background_scans(space,due) SELECT id,unixepoch() FROM spaces WHERE true
                ON CONFLICT(space) DO UPDATE SET generation=generation+1,due=excluded.due
                WHERE generation=completed AND scanned<unixepoch()-86400""")

    def loop(self):
        while not self.intelligence.stop.is_set():
            pause = 3
            try:
                self.schedule()
                if self.run_pending():
                    pause = .25
            except sqlite3.Error:
                logging.exception("Background scheduling failed")
                pause = 15
            self.intelligence.stop.wait(pause)

    def run_pending(self):
        with self.store.connect() as db:
            job = db.execute("""SELECT * FROM background_scans WHERE due<=unixepoch() AND generation>completed
                ORDER BY due,space LIMIT 1""").fetchone()
        if job is None:
            return False
        try:
            self.scan(job["space"], job["generation"])
        except (ValueError, KeyError, OSError, sqlite3.Error) as error:
            logging.info("Background synthesis will retry (%s)", type(error).__name__)
            with self.store.connect(write=True) as db:
                db.execute("""UPDATE background_scans SET failures=failures+1,due=unixepoch()+?
                    WHERE space=? AND generation=?""", (min(600, 15 * 2 ** min(job["failures"], 6)), job["space"], job["generation"]))
        return True

    def scan(self, space, generation):
        items, names, _aliases, mentions, relations, claims = self.knowledge.read(space, active_only=True)
        conflicts = self.knowledge.conflicts(space, items, claims)
        evolution = self.knowledge.evolution(items, claims, conflicts)
        candidates = discover(items, names, mentions, relations, claims, evolution)
        summaries = project_summaries(items, claims, conflicts)
        drafts = dict(proposals(items, names, _aliases, claims, relations, conflicts, space))
        with self.store.connect(write=True) as db:
            if not db.execute("SELECT 1 FROM background_scans WHERE space=? AND generation=?", (space, generation)).fetchone():
                return
            db.execute("DELETE FROM project_briefs WHERE space=?", (space,))
            db.executemany("INSERT INTO project_briefs VALUES (?,?,?)",
                           [(space, project, json.dumps(summary, ensure_ascii=False)) for project, summary in summaries.items()])
            stale = db.execute("SELECT id FROM knowledge_drafts WHERE space=? AND state='pending'", (space,)).fetchall()
            db.executemany("DELETE FROM knowledge_drafts WHERE id=?", [(row["id"],) for row in stale if row["id"] not in drafts])
            db.executemany("""INSERT INTO knowledge_drafts(id,space,kind,proposal) VALUES (?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET proposal=excluded.proposal WHERE knowledge_drafts.state='pending'""",
                [(key, space, draft["kind"], json.dumps(draft, ensure_ascii=False)) for key, draft in drafts.items()])
            following = {row["cluster"]: row["topic"] for row in db.execute(
                "SELECT topic,cluster FROM topic_reviews WHERE space=?", (space,))}
            suppressed = {row["cluster"] for row in db.execute("SELECT cluster FROM suppressed_crystals WHERE space=?", (space,))}
            saved = defaultdict(set)
            for row in db.execute("""SELECT s.topic,s.memory FROM topic_sources s JOIN entries t ON t.id=s.topic
                WHERE t.space=?""", (space,)):
                item = items.get(row["memory"])
                if item:
                    saved[row["topic"]].add(item["origin"] or item["id"])
            for candidate in candidates:
                topic = following.get(candidate["cluster"])
                if topic:
                    db.execute("UPDATE topic_reviews SET proposed=? WHERE topic=?", (json.dumps(candidate["sources"]), topic))
        failures, waiting_for_analysis = False, False
        recent = {item["id"] for item in items.values() if not item["profile_analyzed"]
                  and datetime.fromisoformat(item["updated_at"]).timestamp() > time.time() - 300}
        for candidate in candidates:
            if self.intelligence.stop.is_set():
                return
            origins = candidate["origins"]
            if candidate["cluster"] in following or candidate["cluster"] in suppressed or any(
                    len(origins & prior) >= 3 and len(origins & prior) >= .75 * min(len(origins), len(prior))
                    for prior in saved.values()):
                continue
            if self.intelligence.auto_knowledge and recent.intersection(candidate["sources"]):
                waiting_for_analysis = True
                continue
            try:
                topic = self.intelligence.synthesize_topic({"space": space, **candidate},
                                                         discovery=(candidate["cluster"], generation))
            except ValueError:
                with self.store.connect() as db:
                    if not db.execute("SELECT 1 FROM background_scans WHERE space=? AND generation=?",
                                      (space, generation)).fetchone():
                        return
                failures = True
                continue
            saved[topic["id"]] = origins
        if failures:
            raise ValueError("One or more topic syntheses will be retried")
        with self.store.connect(write=True) as db:
            if waiting_for_analysis:
                db.execute("UPDATE background_scans SET due=unixepoch()+20 WHERE space=? AND generation=?",
                           (space, generation))
            else:
                db.execute("""UPDATE background_scans SET completed=generation,scanned=unixepoch(),failures=0
                    WHERE space=? AND generation=?""", (space, generation))
