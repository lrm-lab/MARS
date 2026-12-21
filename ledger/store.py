import json
import re
import sqlite3
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path

from .evolution import active_body, claim_states
from .knowledge import Knowledge, event_timestamp, validate_profile

COLLECTIONS = {"threads", "memories", "library", "topics"}
KINDS = {"decision", "preference", "procedure", "fact", "insight"}
SPACE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}\Z")
SOURCE_ID = SPACE_ID
QUERY_STOP_WORDS = frozenset("about after are before can could did does find for from had has have how into please that the their them then there these they this those was were what when where which who why will with would you your".split())


def personal_filter(dm_source, shared=()):
    """Only a trusted receiver can select a DM scope. None is the owner's device."""
    direct = "e.source IN ('','coforge-dm')"
    if dm_source is None:
        return f"({direct} OR substr(e.source,1,11)='dm-product-' OR substr(e.source,1,15)='dm-development-')", ()
    if dm_source == "coforge-dm":
        return direct, ()
    if shared:
        versions = json.dumps([f"{key}:{version}" for key, version, _ in shared])
        return """(e.source=? OR (e.source='' AND e.id||':'||CAST(
            (SELECT coalesce(max(revision),0)+1 FROM versions WHERE entry=e.id) AS TEXT)
            IN (SELECT value FROM json_each(?))))""", (dm_source, versions)
    return "e.source=?", (dm_source,)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def string(value, field, limit, required=False):
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    value = value.strip()
    if len(value) > limit or (required and not value):
        raise ValueError(f"{field} must contain {'1–' if required else 'at most '}{limit} characters")
    return value


def tags(value):
    if not isinstance(value, list) or len(value) > 20:
        raise ValueError("tags must contain at most 20 entries")
    return list(dict.fromkeys(string(item, "tag", 60, True) for item in value))


def rows(cursor):
    return [dict(row) for row in cursor]


def keyword_terms(query, relaxed=False):
    if not relaxed:
        return list(dict.fromkeys(query.split()))[:8]
    terms = []
    for word in re.findall(r"[\u3400-\u9fff]+|(?:(?![\u3400-\u9fff])[\w.-])+", query):
        if "\u3400" <= word[0] <= "\u9fff":
            terms.extend(word[i:i + 3] for i in range(max(1, len(word) - 2)))
        else:
            term = word.strip(".-")
            if len(term) >= 3 and term.lower() not in QUERY_STOP_WORDS:
                terms.append(term)
    return list(dict.fromkeys(terms))[:32]


def keyword_filter(parts, relaxed):
    conditions, values = [], []
    long_parts = [term for term in parts if len(term) >= 3]
    if long_parts:
        conditions.append("entry_fts MATCH ?")
        operator = " OR " if relaxed else " AND "
        values.append(operator.join('"' + term.replace('"', '""') + '"' for term in long_parts))
    for term in parts:
        if len(term) < 3:
            conditions.append("(instr(lower(e.title),lower(?))>0 OR instr(lower(f.body),lower(?))>0 OR instr(lower(f.tags),lower(?))>0)")
            values.extend([term] * 3)
    return conditions, values


def matching_excerpt(body, terms, size=850):
    lowered = body.lower()
    positions = [lowered.find(term.lower()) for term in terms]
    positions = [position for position in positions if position >= 0]
    if not positions:
        return 0, "", 0
    start = max(0, min(positions) - 150)
    return len(positions), body[start:start + size], start


SCHEMA = """
CREATE TABLE IF NOT EXISTS spaces (id TEXT PRIMARY KEY, name TEXT NOT NULL, briefing TEXT NOT NULL DEFAULT '');
INSERT OR IGNORE INTO spaces (id, name) VALUES ('default','个人空间');
CREATE TABLE IF NOT EXISTS entries (
 id TEXT PRIMARY KEY, collection TEXT NOT NULL, space TEXT NOT NULL REFERENCES spaces(id),
 title TEXT NOT NULL, body TEXT NOT NULL, source TEXT NOT NULL DEFAULT '', native_id TEXT,
 project TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '[]',
 origin TEXT REFERENCES entries(id) ON DELETE SET NULL, origin_message TEXT,
 pinned INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 revision INTEGER NOT NULL DEFAULT 0, UNIQUE(source, native_id)
);
CREATE INDEX IF NOT EXISTS entries_space_recent ON entries(space, collection, updated_at DESC);
CREATE TABLE IF NOT EXISTS messages (
 thread TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
 id TEXT NOT NULL, ordinal INTEGER NOT NULL, role TEXT NOT NULL,
 text TEXT NOT NULL, time TEXT NOT NULL, PRIMARY KEY(thread, id)
);
CREATE TABLE IF NOT EXISTS versions (
 entry TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
 revision INTEGER NOT NULL, change_time TEXT NOT NULL, snapshot TEXT NOT NULL,
 PRIMARY KEY(entry, revision)
);
CREATE TABLE IF NOT EXISTS links (
 a TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
 b TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
 relation TEXT NOT NULL, PRIMARY KEY(a,b), CHECK(a < b)
);
CREATE TABLE IF NOT EXISTS ignored_threads (
 source TEXT NOT NULL, native_id TEXT NOT NULL, PRIMARY KEY(source,native_id)
);
CREATE TABLE IF NOT EXISTS connector_events (
 source TEXT PRIMARY KEY, last_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS distillation_progress (
 thread TEXT PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE,
 cursor INTEGER NOT NULL, prefix TEXT NOT NULL, completed_stamp TEXT NOT NULL,
 retry_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS trace_summaries (
 thread TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
 cursor INTEGER NOT NULL, evidence TEXT NOT NULL, PRIMARY KEY(thread,cursor)
);
CREATE TABLE IF NOT EXISTS distilled_evidence (
 entry TEXT PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE,
 thread TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
 signature TEXT NOT NULL, quote TEXT NOT NULL, UNIQUE(thread,signature)
);
CREATE TABLE IF NOT EXISTS knowledge_retries (
 entry TEXT PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE,
 stamp TEXT NOT NULL, due INTEGER NOT NULL, failures INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge_turns (
 space TEXT PRIMARY KEY REFERENCES spaces(id), checked REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge_profiles (
 entry TEXT PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE,
 stamp TEXT NOT NULL, metadata TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge_resolutions (
 id TEXT PRIMARY KEY, space TEXT NOT NULL REFERENCES spaces(id),
 older TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
 newer TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE, resolution TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_events (
 conflict TEXT NOT NULL REFERENCES knowledge_resolutions(id) ON DELETE CASCADE,
 changed_at TEXT NOT NULL, resolution TEXT NOT NULL, PRIMARY KEY(conflict, changed_at)
);
CREATE TABLE IF NOT EXISTS topic_sources (
 topic TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
 memory TEXT NOT NULL, stamp TEXT NOT NULL, position INTEGER NOT NULL,
 PRIMARY KEY(topic,memory), UNIQUE(topic,position)
);
CREATE TABLE IF NOT EXISTS background_scans (
 space TEXT PRIMARY KEY REFERENCES spaces(id), generation INTEGER NOT NULL DEFAULT 1,
 completed INTEGER NOT NULL DEFAULT 0, due INTEGER NOT NULL, scanned INTEGER NOT NULL DEFAULT 0,
 failures INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS topic_reviews (
 topic TEXT PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE,
 space TEXT NOT NULL REFERENCES spaces(id), cluster TEXT NOT NULL, state TEXT NOT NULL
 CHECK(state IN ('pending','confirmed','dismissed')), proposed TEXT NOT NULL DEFAULT '[]',
 UNIQUE(space,cluster)
);
CREATE TABLE IF NOT EXISTS project_briefs (
 space TEXT NOT NULL REFERENCES spaces(id), project TEXT NOT NULL, summary TEXT NOT NULL,
 PRIMARY KEY(space,project)
);
CREATE TABLE IF NOT EXISTS knowledge_drafts (
 id TEXT PRIMARY KEY, space TEXT NOT NULL REFERENCES spaces(id), kind TEXT NOT NULL,
 proposal TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','applied','dismissed'))
);
CREATE TABLE IF NOT EXISTS consolidated_memories (
 duplicate TEXT PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE,
 canonical TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE, CHECK(duplicate!=canonical)
);
CREATE TABLE IF NOT EXISTS suppressed_crystals (
 space TEXT NOT NULL REFERENCES spaces(id), cluster TEXT NOT NULL, PRIMARY KEY(space,cluster)
);
CREATE VIRTUAL TABLE IF NOT EXISTS entry_fts USING fts5(id UNINDEXED, title, body, tags, tokenize='trigram');
"""

def scan_triggers():
    enqueue = """INSERT INTO background_scans(space,due)
        SELECT space,unixepoch()+4 FROM ({spaces}) WHERE space IS NOT NULL
        ON CONFLICT(space) DO UPDATE SET generation=generation+1,due=excluded.due,failures=0;"""
    for table in ("entries", "knowledge_profiles", "knowledge_resolutions"):
        for event, versions in (("INSERT", ("NEW",)), ("DELETE", ("OLD",)), ("UPDATE", ("OLD", "NEW"))):
            if table == "entries":
                parts = [f"SELECT {version}.space AS space WHERE {version}.collection='memories'" for version in versions]
            elif table == "knowledge_profiles":
                parts = [f"SELECT space FROM entries WHERE id={version}.entry" for version in versions]
            else:
                parts = [f"SELECT {version}.space AS space" for version in versions]
            spaces = " UNION ".join(parts)
            yield f"""CREATE TRIGGER IF NOT EXISTS scan_{table}_{event.lower()} AFTER {event} ON {table}
                BEGIN {enqueue.format(spaces=spaces)} END;"""


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path.touch(mode=0o600, exist_ok=True)
        self.initialize()

    def initialize(self):
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            db.executescript("\n".join(scan_triggers()))
        with self.connect(write=True) as db:
            if "event_time" not in {row["name"] for row in db.execute("PRAGMA table_info(entries)")}:
                db.execute("ALTER TABLE entries ADD COLUMN event_time TEXT NOT NULL DEFAULT ''")
                db.execute("UPDATE background_scans SET generation=generation+1,due=unixepoch()")

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        finally:
            db.close()

    @staticmethod
    def unpack(row):
        result = dict(row)
        result["tags"] = json.loads(result["tags"])
        result["pinned"] = bool(result["pinned"])
        return result

    @staticmethod
    def need_space(db, space):
        if not db.execute("SELECT 1 FROM spaces WHERE id=?", (space,)).fetchone():
            raise ValueError("Space does not exist")

    @staticmethod
    def need_entry(db, entry_id):
        row = db.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone()
        if not row:
            raise KeyError("Record not found")
        return row

    @staticmethod
    def index(db, entry_id, title, body, labels, *, replace=True):
        if replace:
            db.execute("DELETE FROM entry_fts WHERE id=?", (entry_id,))
        db.execute("INSERT INTO entry_fts VALUES (?,?,?,?)", (entry_id, title, body, " ".join(labels)))

    @staticmethod
    def messages(db, entry_id):
        return rows(db.execute("SELECT id, role, text, time FROM messages WHERE thread=? ORDER BY ordinal", (entry_id,)))

    def spaces(self):
        with self.connect() as db:
            return rows(db.execute("""SELECT s.*, (SELECT count(*) FROM entries e WHERE e.space=s.id AND e.collection!='withdrawn') AS entry_count
                FROM spaces s ORDER BY s.id != 'default', s.name"""))

    def save_space(self, data, space=None):
        requested = space or data.get("id", "")
        if not isinstance(requested, str) or not SPACE_ID.fullmatch(requested):
            raise ValueError("Space ID must use lowercase letters, digits, underscores or hyphens")
        with self.connect(write=True) as db:
            old = db.execute("SELECT * FROM spaces WHERE id=?", (requested,)).fetchone()
            if space and not old:
                raise KeyError("Space not found")
            if not space and old:
                raise ValueError("Space ID already exists")
            name = string(data.get("name", old["name"] if old else ""), "name", 80, True)
            briefing = string(data.get("briefing", old["briefing"] if old else ""), "briefing", 12000)
            db.execute("""INSERT INTO spaces VALUES (?,?,?)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name, briefing=excluded.briefing""",
                (requested, name, briefing))
        return {"id": requested, "name": name, "briefing": briefing}

    def activity(self, source):
        if not isinstance(source, str) or not SOURCE_ID.fullmatch(source):
            raise ValueError("Invalid connector ID")
        with self.connect(write=True) as db:
            db.execute("""INSERT INTO connector_events VALUES (?,?)
                ON CONFLICT(source) DO UPDATE SET last_seen=excluded.last_seen""", (source, now()))

    def stats(self, space):
        with self.connect() as db:
            counts = {item: 0 for item in COLLECTIONS}
            for row in db.execute("SELECT collection, count(*) n FROM entries WHERE space=? AND collection!='withdrawn' GROUP BY collection", (space,)):
                counts[row["collection"]] = row["n"]
            sources = rows(db.execute("""SELECT source, count(*) count, max(updated_at) latest FROM entries
                WHERE space=? AND collection='threads' GROUP BY source""", (space,)))
            events = rows(db.execute("SELECT * FROM connector_events ORDER BY source"))
        return {"counts": counts, "sources": sources, "connectors": events}

    def capture(self, data):
        source = data.get("source")
        if not isinstance(source, str) or not SOURCE_ID.fullmatch(source):
            raise ValueError("Invalid connector ID")
        native = string(data.get("native_id", ""), "native_id", 300, True)
        space = data.get("space", "default")
        project = string(data.get("project", ""), "project", 4096)
        incoming = data.get("messages")
        if not isinstance(incoming, list) or len(incoming) > 25000:
            raise ValueError("Expected at most 25000 messages")
        revision = data.get("revision", 0)
        if type(revision) is not int or revision < 0 or revision >= 2**63:
            raise ValueError("Invalid capture revision")
        base = data.get("base_revision")
        if base is not None and (type(base) is not int or base < 0 or base >= revision):
            raise ValueError("Delta requires an earlier base_revision")
        base_count = data.get("base_count")
        if base is not None and (type(base_count) is not int or not 0 < base_count <= 25000):
            raise ValueError("Delta requires a base_count")
        checkpoint = string(data.get("base_checkpoint", ""), "base_checkpoint", 90, True) if base is not None else ""
        messages = {}
        for item in incoming:
            if not isinstance(item, dict) or item.get("role") not in ("user", "assistant"):
                continue
            msg_id = string(item.get("id", ""), "message id", 300, True)
            text = string(item.get("text", ""), "message", 1500000)
            if text:
                messages[msg_id] = (msg_id, item["role"], text, string(item.get("time", ""), "time", 90))
        if base is None and {item[1] for item in messages.values()} != {"user", "assistant"}:
            return {"saved": False, "reason": "incomplete conversation"}
        title = string(data.get("title", ""), "title", 240)
        timestamp = now()
        with self.connect(write=True) as db:
            if db.execute("SELECT 1 FROM ignored_threads WHERE source=? AND native_id=?", (source, native)).fetchone():
                return {"saved": False, "reason": "deleted conversation"}
            old = db.execute("SELECT * FROM entries WHERE source=? AND native_id=?", (source, native)).fetchone()
            if base is not None and (not old or old["revision"] != base or old["updated_at"] != checkpoint):
                return {"saved": False, "reason": "checkpoint mismatch"}
            start = 0
            if old:
                entry_id = old["id"]
                if old["space"] != space:
                    return {"saved": False, "reason": "conversation belongs to another Space"}
                if revision < old["revision"]:
                    return {"id": entry_id, "saved": False, "reason": "older snapshot"}
                old_messages = self.messages(db, entry_id)
                if base is not None:
                    start = len(old_messages)
                    if start != base_count or any(row["id"] in messages for row in old_messages):
                        return {"saved": False, "reason": "checkpoint mismatch"}
                    if not messages or start + len(messages) > 25000:
                        raise ValueError("Delta would exceed 25000 messages or adds none")
                elif [(r["id"], r["role"], r["text"]) for r in old_messages] == [m[:3] for m in messages.values()]:
                    if revision > old["revision"]:
                        db.execute("UPDATE entries SET revision=? WHERE id=?", (revision, entry_id))
                    return {"id": entry_id, "saved": False, "reason": "unchanged", "revision": revision,
                            "count": len(messages), "checkpoint": old["updated_at"]}
                elif revision == old["revision"]:
                    return {"id": entry_id, "saved": False, "reason": "revision conflict"}
                title = old["title"]
                labels = json.loads(old["tags"])
                db.execute("UPDATE entries SET updated_at=?, revision=? WHERE id=?", (timestamp, revision, entry_id))
                if base is None:
                    db.execute("DELETE FROM messages WHERE thread=?", (entry_id,))
            else:
                self.need_space(db, space)
                entry_id = str(uuid.uuid4())
                labels = []
                if not title:
                    user_first = next(item[2] for item in messages.values() if item[1] == "user")
                    title = user_first.splitlines()[0][:160]
                db.execute("""INSERT INTO entries(id,collection,space,title,body,source,native_id,project,created_at,updated_at,revision)
                    VALUES (?,'threads',?,?,'',?,?,?,?,?,?)""",
                    (entry_id, space, title, source, native, project, timestamp, timestamp, revision))
            db.executemany("INSERT INTO messages VALUES (?,?,?,?,?,?)",
                [(entry_id, item[0], ordinal, *item[1:]) for ordinal, item in enumerate(messages.values(), start)])
            if old and base is None:
                if source == "codex":
                    message_ids = {}
                    for missing in old_messages:
                        if missing["id"] in messages or not missing["id"].startswith("turn-final-"):
                            continue
                        mapped = [item[0] for item in messages.values() if item[1:3] == (missing["role"], missing["text"])]
                        if len(mapped) == 1:
                            message_ids[missing["id"]] = mapped[0]
                            db.execute("UPDATE entries SET origin_message=? WHERE origin=? AND origin_message=?",
                                       (mapped[0], entry_id, missing["id"]))
                    if message_ids:
                        stages = db.execute("SELECT cursor,evidence FROM trace_summaries WHERE thread=?", (entry_id,)).fetchall()
                        for stage in stages:
                            evidence = json.loads(stage["evidence"])
                            for point in evidence:
                                point["message_id"] = message_ids.get(point["message_id"], point["message_id"])
                            db.execute("UPDATE trace_summaries SET evidence=? WHERE thread=? AND cursor=?",
                                       (json.dumps(evidence, ensure_ascii=False), entry_id, stage["cursor"]))
                db.execute("""UPDATE entries SET origin_message=NULL WHERE origin=? AND origin_message IS NOT NULL
                    AND NOT EXISTS (SELECT 1 FROM messages WHERE thread=? AND id=entries.origin_message)""", (entry_id, entry_id))
            full_text = (row["text"] for row in self.messages(db, entry_id)) if start else (item[2] for item in messages.values())
            self.index(db, entry_id, title, "\n".join(full_text), labels, replace=old is not None)
            db.execute("""INSERT INTO connector_events VALUES (?,?)
                ON CONFLICT(source) DO UPDATE SET last_seen=excluded.last_seen""", (source, timestamp))
        return {"id": entry_id, "saved": True, "count": start + len(messages), "revision": revision, "checkpoint": timestamp}

    def get(self, entry_id, message_id="", text_offset=0, *, connection=None):
        with self.connect() if connection is None else nullcontext(connection) as db:
            if connection is None:
                db.execute("BEGIN")
            item = self.unpack(self.need_entry(db, entry_id))
            if item["collection"] == "withdrawn":
                raise KeyError("Memory not found")
            if item["collection"] == "memories":
                from .revisions import version_number
                item["version"] = version_number(db, entry_id)
            if message_id:
                message = db.execute("SELECT id,role,text,time,ordinal FROM messages WHERE thread=? AND id=?",
                                     (entry_id, message_id)).fetchone()
                if not message:
                    raise KeyError("Source message was not found")
                start = max(0, int(text_offset))
                end = start + 4000
                item["message"] = {**message, "text": message["text"][start:end], "text_offset": start,
                                   "next_text_offset": end if end < len(message["text"]) else None}
            elif item["collection"] == "threads":
                item["messages"] = self.messages(db, entry_id)
            if item["origin"]:
                origin = db.execute("SELECT id, title, collection FROM entries WHERE id=?", (item["origin"],)).fetchone()
                evidence = db.execute("""SELECT m.role,d.quote FROM messages m LEFT JOIN distilled_evidence d
                    ON d.entry=? AND d.thread=m.thread AND instr(m.text,d.quote)>0
                    WHERE m.thread=? AND m.id=?""", (entry_id, item["origin"], item["origin_message"])).fetchone()
                if evidence:
                    item["origin_role"] = evidence["role"]
                    if evidence["quote"]:
                        item["origin_quote"] = evidence["quote"]
                if origin:
                    item["origin_record"] = dict(origin)
            item["links"] = rows(db.execute("""SELECT entries.id, entries.title, entries.collection, links.relation
                FROM links JOIN entries ON entries.id=CASE WHEN a=? THEN b ELSE a END
                WHERE a=? OR b=? ORDER BY entries.title""", (entry_id, entry_id, entry_id)))
            return item

    def search(self, space="default", collection="", query="", source="", limit=50, offset=0, relaxed=False,
               *, connection=None, team_visible_at=None, require_lease=False, fill=False, exclude_ids=(),
               published_only=False, personal_only=False, dm_source=None, shared=(), recent=False):
        if collection and collection not in COLLECTIONS:
            raise ValueError("Unknown collection")
        query = string(query, "search", 400)
        limit = min(200, max(1, int(limit)))
        offset = max(0, int(offset))
        where = ["e.space=?", "e.collection!='withdrawn'"]
        args = [space]
        if collection:
            where.append("e.collection=?")
            args.append(collection)
        if source:
            where.append("e.source=?")
            args.append(source)
        if exclude_ids:
            # Filter the already fused prefix before either branch computes offsets.
            where.append("e.id NOT IN (SELECT value FROM json_each(?))")
            args.append(json.dumps(list(exclude_ids)))
        if personal_only:
            predicate, values = personal_filter(dm_source, shared)
            where.extend([predicate, "e.id IN (SELECT entry FROM scoped_creates)"])
            args.extend(values)
        if published_only:
            where.append("EXISTS (SELECT 1 FROM publications p WHERE p.entry=e.id)")
        if team_visible_at is not None:
            where.append("""EXISTS (SELECT 1 FROM team_mirror m
                LEFT JOIN team_mirror_receipts r ON r.source_id=m.source_id
                WHERE m.entry=e.id AND m.state='active'
                    AND ((? AND r.refreshed_until IS NULL) OR r.refreshed_until>?))""")
            args.extend((not require_lease, team_visible_at))
        if query:
            where.append("NOT EXISTS (SELECT 1 FROM topic_reviews r WHERE r.topic=e.id AND r.state='dismissed')")
            where.append("NOT EXISTS (SELECT 1 FROM consolidated_memories d WHERE d.duplicate=e.id)")
        with self.connect() if connection is None else nullcontext(connection) as db:
            if query and fill and connection is None:
                db.execute("BEGIN")
            hits = self._search_hits(db, query, where, args, limit + 1, offset, relaxed, recent=recent)
            if query and fill and not relaxed and len(hits) <= limit:
                # Fetch one extra even on an exact page boundary to discover a relaxed next page.
                hits.extend(self._search_hits(db, query, where, args, limit + 1 - len(hits), offset,
                                              relaxed=True, exclude_strict=bool(hits or offset)))
        return {"items": hits[:limit], "next_offset": offset + limit if len(hits) > limit else None}

    def _search_hits(self, db, query, where, args, count, offset, relaxed, exclude_strict=False, *, recent=False):
        where, args = list(where), list(args)
        prefix, skip = "", "?"
        if query:
            parts = keyword_terms(query, relaxed)
            if relaxed:
                parts = [term for term in parts if len(term) >= 3]
                if not parts:
                    return []
            from_table = "entry_fts f JOIN entries e ON e.id=f.id"
            if exclude_strict:
                # Remove strict hits from all pages, using the same visibility filters for the
                # count and for the candidates. The public offset spans both result sets.
                conditions, values = keyword_filter(keyword_terms(query), False)
                prefix = f"WITH strict_ids AS (SELECT e.id FROM {from_table} WHERE {' AND '.join(where + conditions)})"
                where.append("e.id NOT IN (SELECT id FROM strict_ids)")
                skip = "max(0, ? - (SELECT count(*) FROM strict_ids))"
                args = [*args, *values, query, *args]
            else:
                args.insert(0, query)
            conditions, values = keyword_filter(parts, relaxed)
            where.extend(conditions)
            args.extend(values)
            ranked = any(len(term) >= 3 for term in parts)
            excerpts = "snippet(entry_fts,2,'','',' … ',18)" if ranked else "substr(f.body,1,350)"
            select = f"""e.*, {excerpts} AS excerpt,
                CASE WHEN instr(lower(e.title), lower(?))>0 THEN 0 ELSE 1 END AS title_rank"""
            order = "title_rank, bm25(entry_fts,0,5,1,2), e.updated_at DESC" if ranked else "title_rank, e.updated_at DESC"
        else:
            select = """e.*, CASE WHEN e.collection='threads' THEN
                (SELECT substr(m.text,1,350) FROM messages m WHERE m.thread=e.id ORDER BY ordinal LIMIT 1)
                ELSE substr(e.body,1,350) END AS excerpt"""
            from_table = "entries e"
            order = "e.updated_at DESC" if recent else "e.pinned DESC, e.updated_at DESC"
        cursor = db.execute(f"""{prefix} SELECT {select}, (SELECT state FROM topic_reviews WHERE topic=e.id) AS topic_state
            , (SELECT count(*) FROM topic_sources s WHERE s.topic=e.id) AS topic_source_count
            FROM {from_table} WHERE {' AND '.join(where)}
            ORDER BY {order}, e.id LIMIT ? OFFSET {skip}""", (*args, count, offset))
        hits = []
        for row in cursor:
            item = self.unpack(row)
            if query and item["collection"] != "threads":
                _, passage, _ = matching_excerpt(item["body"], parts)
                item["excerpt"] = passage or item["body"][:350]
            if query and relaxed:
                item["relaxed"] = True
            item.pop("body")
            item.pop("title_rank", None)
            hits.append(item)
        return hits

    def keyword_evidence(self, items, query, relaxed=False):
        exact_terms = keyword_terms(query)
        broad_terms = [term for term in keyword_terms(query, True) if len(term) >= 3]
        with self.connect() as db:
            for item in items:
                if item["collection"] != "threads":
                    continue
                terms = broad_terms if item.get("relaxed", relaxed) else exact_terms
                best = 0
                for row in db.execute("SELECT id,ordinal,text FROM messages WHERE thread=? ORDER BY ordinal", (item["id"],)):
                    score, excerpt, start = matching_excerpt(row["text"], terms)
                    if score > best:
                        item.update(excerpt=excerpt, message_id=row["id"], message_offset=row["ordinal"], text_offset=start)
                        best = score

    def save(self, data, entry_id=None):
        with self.connect(write=True) as db:
            saved_id = self.save_entry(db, data, entry_id)
        return self.get(saved_id)

    @staticmethod
    def check_edit(old, data):
        if (("expected_space" in data and old.get("space") != data["expected_space"]) or
                ("expected_updated_at" in data and old.get("updated_at") != data["expected_updated_at"])):
            raise ValueError("记录已变化，请刷新后重新核对。")

    def save_entry(self, db, data, entry_id=None, *, change=None):
        timestamp = now()
        old = self.unpack(self.need_entry(db, entry_id)) if entry_id else {}
        self.check_edit(old, data)
        def val(key, default=""):
            return data.get(key, old.get(key, default))
        collection = old.get("collection") or data.get("collection", "memories")
        if collection not in COLLECTIONS or (collection == "threads" and not old):
            raise ValueError("Threads are created by the connectors or history import")
        space = val("space", "default")
        self.need_space(db, space)
        title = string(val("title"), "title", 240, True)
        body = old["body"] if collection == "threads" else string(val("body"), "body", 400000, True)
        event_time = event_timestamp(val("event_time"))
        if event_time and collection != "memories":
            raise ValueError("Event time requires a memory")
        profile = None
        if "knowledge" in data:
            if collection != "memories" or not isinstance(data["knowledge"], dict):
                raise ValueError("Knowledge metadata requires a memory and an object")
            profile = validate_profile(data["knowledge"], body)
        labels = tags(val("tags", []))
        kind = val("kind", "fact") if collection == "memories" else ""
        if collection == "memories" and kind not in KINDS:
            raise ValueError("Unknown memory category")
        source = old.get("source", data.get("source", ""))
        if source and (not isinstance(source, str) or not SOURCE_ID.fullmatch(source)):
            raise ValueError("Invalid source ID")
        if not old and collection == "memories" and data.get("deduplicate"):
            same = db.execute("""SELECT id FROM entries
                WHERE space=? AND collection='memories' AND title=? AND body=? AND event_time=? LIMIT 1""",
                (space, title, body, event_time)).fetchone()
            if same:
                if profile is not None:
                    matching = self.need_entry(db, same["id"])
                    self.save_profile(db, same["id"], matching["updated_at"], profile)
                return same["id"]
        origin = val("origin", None)
        origin_message = val("origin_message", None)
        project = ""
        if origin:
            origin_row = self.need_entry(db, origin)
            if origin_row["space"] != space or origin == entry_id:
                raise ValueError("Choose a source record in the same Space")
            if origin_message and not db.execute("SELECT 1 FROM messages WHERE thread=? AND id=?", (origin, origin_message)).fetchone():
                raise ValueError("Source message was not found")
            project = origin_row["project"]
        elif origin_message:
            raise ValueError("A source message requires its source thread")
        pinned = val("pinned", False)
        if type(pinned) is not bool:
            raise ValueError("pinned must be true or false")
        entry_id = entry_id or str(uuid.uuid4())
        if old and old["space"] != space:
            if db.execute("SELECT 1 FROM entries WHERE origin=?", (entry_id,)).fetchone():
                raise ValueError("This record is a source for another record in its Space")
            if collection == "topics" and db.execute("SELECT 1 FROM topic_sources WHERE topic=?", (entry_id,)).fetchone():
                raise ValueError("The topic and its evidence must stay in the same Space")
            db.execute("DELETE FROM links WHERE a=? OR b=?", (entry_id, entry_id))
        fields = (space, title, body, kind, json.dumps(labels, ensure_ascii=False), origin, origin_message, int(pinned), event_time)
        if old and collection in ("memories", "topics"):
            version = db.execute("SELECT coalesce(max(revision),0)+1 FROM versions WHERE entry=?", (entry_id,)).fetchone()[0]
            if change:
                old["_change"] = change
            if collection == "topics":
                old["sources"] = rows(db.execute("SELECT memory,stamp,position FROM topic_sources WHERE topic=? ORDER BY position", (entry_id,)))
            db.execute("INSERT INTO versions VALUES (?,?,?,?)",
                (entry_id, version, timestamp, json.dumps(old, ensure_ascii=False)))
        if old:
            db.execute("""UPDATE entries SET space=?,title=?,body=?,kind=?,tags=?,origin=?,origin_message=?,pinned=?,event_time=?,updated_at=?,project=?
                WHERE id=?""", (*fields, timestamp, old["project"] if collection == "threads" else project, entry_id))
            if collection == "memories" and (old["space"], old["origin"], old["origin_message"],
                    old["event_time"]) != (space, origin, origin_message, event_time):
                db.execute("DELETE FROM knowledge_resolutions WHERE older=? OR newer=?", (entry_id, entry_id))
            if old["space"] != space or old["body"] != body:
                db.execute("DELETE FROM consolidated_memories WHERE duplicate=? OR canonical=?", (entry_id, entry_id))
            if old["body"] != body or old["origin"] != origin or old["origin_message"] != origin_message:
                db.execute("DELETE FROM distilled_evidence WHERE entry=?", (entry_id,))
        else:
            db.execute("""INSERT INTO entries(id,collection,source,space,title,body,kind,tags,origin,origin_message,pinned,event_time,created_at,updated_at,project)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (entry_id, collection, source, *fields, timestamp, timestamp, project))
        indexed_body = "\n".join(m["text"] for m in self.messages(db, entry_id)) if collection == "threads" else body
        self.index(db, entry_id, title, indexed_body, labels, replace=bool(old))
        if profile is not None:
            self.save_profile(db, entry_id, timestamp, profile)
        elif old and old["body"] == body:
            db.execute("UPDATE knowledge_profiles SET stamp=? WHERE entry=? AND stamp=?",
                       (timestamp, entry_id, old["updated_at"]))
        elif old and collection == "memories":
            Knowledge(self).prune_reviews(db, entry_id)
        if old and collection == "topics" and (old["title"] != title or old["body"] != body):
            db.execute("UPDATE topic_reviews SET state='confirmed' WHERE topic=?", (entry_id,))
        return entry_id

    def save_profile(self, db, entry_id, stamp, profile):
        db.execute("""INSERT INTO knowledge_profiles VALUES (?,?,?) ON CONFLICT(entry)
            DO UPDATE SET stamp=excluded.stamp,metadata=excluded.metadata""",
            (entry_id, stamp, json.dumps({**profile, "recorded_at": now()}, ensure_ascii=False)))
        Knowledge(self).prune_reviews(db, entry_id)

    def delete(self, entry_id, expected=None):
        with self.connect(write=True) as db:
            if expected:
                self.check_edit(dict(self.need_entry(db, entry_id)), expected)
            self.delete_entry(db, entry_id)

    def delete_entry(self, db, entry_id):
        old = self.need_entry(db, entry_id)
        if old["collection"] == "threads":
            db.execute("INSERT OR IGNORE INTO ignored_threads VALUES (?,?)", (old["source"], old["native_id"]))
        if old["collection"] == "topics":
            db.execute("""INSERT OR IGNORE INTO suppressed_crystals(space,cluster)
                SELECT space,cluster FROM topic_reviews WHERE topic=?""", (entry_id,))
        db.execute("UPDATE entries SET origin_message=NULL WHERE origin=?", (entry_id,))
        self.unindex(db, entry_id)
        db.execute("DELETE FROM entries WHERE id=?", (entry_id,))

    @staticmethod
    def unindex(db, entry_id):
        db.execute("DELETE FROM entry_fts WHERE id=?", (entry_id,))

    def versions(self, entry_id):
        with self.connect() as db:
            self.need_entry(db, entry_id)
            result = rows(db.execute("SELECT * FROM versions WHERE entry=? ORDER BY revision DESC", (entry_id,)))
            for item in result:
                item["snapshot"] = json.loads(item["snapshot"])
            return result

    def link(self, data, remove=False):
        a, b = sorted((string(data.get("a", ""), "a", 100, True), string(data.get("b", ""), "b", 100, True)))
        if a == b:
            raise ValueError("Choose two different records")
        with self.connect(write=True) as db:
            left, right = self.need_entry(db, a), self.need_entry(db, b)
            if left["space"] != right["space"]:
                raise ValueError("Links must stay in one Space")
            if remove:
                db.execute("DELETE FROM links WHERE a=? AND b=?", (a,b))
            else:
                relation = string(data.get("relation", "related"), "relation", 80, True)
                db.execute("INSERT INTO links VALUES (?,?,?) ON CONFLICT(a,b) DO UPDATE SET relation=excluded.relation", (a,b,relation))
        return {"a": a, "b": b}

    def graph(self, space):
        with self.connect() as db:
            nodes = rows(db.execute("""SELECT id,title,collection,tags,origin FROM entries
                WHERE space=? AND collection!='withdrawn' ORDER BY pinned DESC,updated_at DESC LIMIT 80""", (space,)))
            edges = rows(db.execute("""SELECT a,b,relation FROM links JOIN entries ON entries.id=a WHERE entries.space=?""", (space,)))
            topic_sources = rows(db.execute("""SELECT s.topic AS a,s.memory AS b,'专题证据' AS relation
                FROM topic_sources s JOIN entries e ON e.id=s.topic WHERE e.space=?""", (space,)))
        lookup = {node["id"] for node in nodes}
        links = {tuple(sorted((item["a"], item["b"]))): item for item in [*edges, *topic_sources]
                 if item["a"] in lookup and item["b"] in lookup}
        groups = {}
        for node in nodes:
            for label in json.loads(node["tags"]):
                groups.setdefault(label, []).append(node["id"])
            if node["origin"] in lookup:
                a, b = sorted((node["id"], node["origin"]))
                links.setdefault((a,b), {"a": a, "b": b, "relation": "source"})
        for label, ids in groups.items():
            for previous, current in zip(ids, ids[1:]):
                a, b = sorted((previous, current))
                links.setdefault((a,b), {"a": a, "b": b, "relation": label})
        return {"nodes": nodes, "edges": list(links.values())}

    def context(self, space, project="", query=""):
        from .background import project_summaries

        knowledge = Knowledge(self)
        with self.connect() as db:
            db.execute("BEGIN")
            self.need_space(db, space)
            brief = db.execute("SELECT briefing FROM spaces WHERE id=?", (space,)).fetchone()[0]
            threads = rows(db.execute("""SELECT id,title,source FROM entries WHERE space=? AND collection='threads'
                AND (?='' OR project=?) ORDER BY updated_at DESC LIMIT 4""", (space, project, project)))
            sources = {row[0] for row in db.execute(
                "SELECT id FROM entries WHERE space=? AND collection='threads' AND project=?", (space, project))} if project else set()
            items, *_, claims = knowledge.read(space, active_only=True, connection=db)
            pairs = knowledge.conflicts(space, items, claims, connection=db)
            pending = db.execute("SELECT 1 FROM background_scans WHERE space=? AND generation>completed", (space,)).fetchone()
            if pending:
                summaries = project_summaries(items, claims, pairs)
            else:
                summaries = {row["project"]: json.loads(row["summary"]) for row in db.execute(
                    "SELECT project,summary FROM project_briefs WHERE space=?", (space,))}
            matches = self.search(space, query=query, limit=5, connection=db)["items"] if query else []
        states = claim_states(claims, pairs)
        pinned, recent = [], []
        for item in sorted(items.values(), key=lambda row: row["updated_at"], reverse=True):
            if item["pinned"] and len(pinned) < 5:
                target = pinned
            elif (not item["pinned"] and item["origin"] in sources and item["project"] == project
                  and item["kind"] in ("decision", "procedure", "preference") and len(recent) < 4):
                target = recent
            else:
                continue
            facts = states[item["id"]]
            # Preserve original wording unless a reviewed or disputed claim
            # requires a scoped excerpt in the startup context.
            body = item["body"]
            if any(f["status"] != "current" for f in facts):
                body = active_body(facts, body)
            if not body:
                continue
            record = {"id": item["id"], "title": item["title"], "body": body}
            if target is recent:
                record.update({k: item[k] for k in ("kind", "origin", "origin_message")})
            flags = [p for p in pairs if p["resolution"] == "open" and
                     item["id"] in (p["older"]["id"], p["newer"]["id"])][:3]
            if flags:
                record["conflicts"] = flags
            target.append(record)
        space_summary = [{**item, "project": key} for key, summary in summaries.items() for item in summary]
        space_summary.sort(key=lambda item: item.get("updated_at", ""), reverse=True)
        for hit in matches:
            if hit["id"] in states:
                hit["facts"] = states[hit["id"]]
        return {"space": space, "project": project, "briefing": brief, "pinned": pinned, "recent_threads": threads,
                "recent_memories": recent, "project_summary": summaries.get(project, []),
                "space_summary": space_summary[:6], "projects": sorted(key for key in summaries if key)[:40],
                "matches": matches}

    def export(self):
        with self.connect() as db:
            db.execute("BEGIN")
            entries = rows(db.execute("SELECT * FROM entries ORDER BY created_at,id"))
            return {"format": "memory-ledger/v1", "exported_at": now(),
                "spaces": rows(db.execute("SELECT * FROM spaces")), "entries": entries,
                "messages": rows(db.execute("SELECT * FROM messages ORDER BY thread,ordinal")),
                "versions": rows(db.execute("SELECT * FROM versions")),
                "links": rows(db.execute("SELECT * FROM links")),
                "ignored_threads": rows(db.execute("SELECT * FROM ignored_threads")),
                "knowledge_profiles": rows(db.execute("SELECT * FROM knowledge_profiles")),
                "knowledge_resolutions": rows(db.execute("SELECT * FROM knowledge_resolutions")),
                "review_events": rows(db.execute("SELECT * FROM review_events")),
                "topic_sources": rows(db.execute("SELECT * FROM topic_sources")),
                "topic_reviews": rows(db.execute("SELECT * FROM topic_reviews")),
                "trace_summaries": rows(db.execute("SELECT * FROM trace_summaries")),
                "distilled_evidence": rows(db.execute("SELECT * FROM distilled_evidence")),
                "distillation_progress": rows(db.execute("SELECT * FROM distillation_progress")),
                "knowledge_drafts": rows(db.execute("SELECT * FROM knowledge_drafts")),
                "consolidated_memories": rows(db.execute("SELECT * FROM consolidated_memories")),
                "suppressed_crystals": rows(db.execute("SELECT * FROM suppressed_crystals"))}

    def restore(self, payload, mode="strict"):
        if mode not in ("strict", "merge"):
            raise ValueError("Invalid restore mode")
        if payload.get("format") != "memory-ledger/v1":
            raise ValueError("Choose a Memory Ledger backup")
        columns = {
            "spaces": ("id","name","briefing"),
            "entries": ("id","collection","space","title","body","source","native_id","project","kind","tags",
                        "origin","origin_message","pinned","created_at","updated_at","revision","event_time"),
            "messages": ("thread","id","ordinal","role","text","time"),
            "versions": ("entry","revision","change_time","snapshot"),
            "links": ("a","b","relation"),
            "ignored_threads": ("source","native_id"),
            "knowledge_profiles": ("entry", "stamp", "metadata"),
            "knowledge_resolutions": ("id", "space", "older", "newer", "resolution"),
            "review_events": ("conflict", "changed_at", "resolution"),
            "topic_sources": ("topic", "memory", "stamp", "position"),
            "topic_reviews": ("topic", "space", "cluster", "state", "proposed"),
            "trace_summaries": ("thread", "cursor", "evidence"),
            "distilled_evidence": ("entry", "thread", "signature", "quote"),
            "distillation_progress": ("thread", "cursor", "prefix", "completed_stamp", "retry_at"),
            "knowledge_drafts": ("id", "space", "kind", "proposal", "state"),
            "consolidated_memories": ("duplicate", "canonical"),
            "suppressed_crystals": ("space", "cluster"),
        }
        payload = {**payload}
        for optional in ("review_events", "knowledge_profiles", "knowledge_resolutions", "topic_sources", "topic_reviews",
                         "trace_summaries", "distilled_evidence", "distillation_progress", "knowledge_drafts", "consolidated_memories",
                         "suppressed_crystals"):
            payload.setdefault(optional, [])
        if any(not isinstance(payload.get(table), list) for table in columns):
            raise ValueError("Backup is missing a collection")
        # v1 backups made before event dates have no event_time column.
        payload["entries"] = [{**item, "event_time": event_timestamp(item.get("event_time", ""))}
                              if isinstance(item, dict) else item for item in payload["entries"]]
        for table, names in columns.items():
            if any(not isinstance(item, dict) or set(item) != set(names) for item in payload[table]):
                raise ValueError(f"Invalid {table} in backup")
        remapped = {}
        inserted = set()
        skipped = set()
        with self.connect(write=True) as db:
            restored = {}
            imported_reviews = set()
            db.execute("PRAGMA defer_foreign_keys=ON")
            for table, names in columns.items():
                if table == "entries":
                    for item in payload[table]:
                        if item["collection"] not in COLLECTIONS | {"withdrawn"}:
                            raise ValueError("Unknown collection in backup")
                        if mode == "merge":
                            row = db.execute(
                                "SELECT id FROM entries WHERE id=? OR (source=? AND native_id=?) ORDER BY id!=? LIMIT 1",
                                (item["id"], item["source"], item["native_id"], item["id"])).fetchone()
                            if row:
                                remapped[item["id"]] = row["id"]
                                skipped.add(item["id"])
                count = 0
                for original in payload[table]:
                    item = dict(original)
                    if table == "entries":
                        if item["id"] in skipped:
                            continue
                        if item["origin"] in remapped:
                            item["origin"] = remapped[item["origin"]]
                            if item["origin_message"] and not db.execute(
                                "SELECT 1 FROM messages WHERE thread=? AND id=?", (item["origin"], item["origin_message"])
                            ).fetchone():
                                item["origin_message"] = None
                        inserted.add(item["id"])
                    if table in ("messages", "versions", "knowledge_profiles", "topic_sources", "topic_reviews",
                                 "trace_summaries", "distilled_evidence", "distillation_progress"):
                        parent = "thread" if table in ("messages", "trace_summaries", "distillation_progress") else "entry"
                        if table == "topic_sources":
                            parent = "topic"
                            item["memory"] = remapped.get(item["memory"], item["memory"])
                        if table == "topic_reviews":
                            parent = "topic"
                            proposed = json.loads(item["proposed"])
                            if not isinstance(proposed, list) or any(not isinstance(identifier, str) for identifier in proposed):
                                raise ValueError("Invalid proposed topic sources")
                            item["proposed"] = json.dumps([remapped.get(identifier, identifier) for identifier in proposed])
                        if item[parent] in skipped:
                            continue
                        if table == "distilled_evidence":
                            item["thread"] = remapped.get(item["thread"], item["thread"])
                    if table == "knowledge_resolutions" and (item["older"] in remapped or item["newer"] in remapped):
                        continue
                    if table == "review_events" and item["conflict"] not in imported_reviews:
                        continue
                    if table == "consolidated_memories":
                        item = {key: remapped.get(value, value) for key, value in item.items()}
                        if item["duplicate"] == item["canonical"]:
                            continue
                    if table == "knowledge_drafts" and remapped:
                        proposal = json.loads(item["proposal"])
                        if any(source["id"] in skipped for source in proposal["sources"]):
                            continue
                    if table == "links":
                        item["a"], item["b"] = sorted((remapped.get(item["a"], item["a"]), remapped.get(item["b"], item["b"])))
                        if item["a"] == item["b"]:
                            continue
                        if mode == "merge":
                            linked = db.execute("SELECT DISTINCT space FROM entries WHERE id IN (?,?)", (item["a"], item["b"])).fetchall()
                            if len(linked) != 1:
                                continue
                    if table == "spaces" and item["id"] == "default" and mode == "strict":
                        db.execute("UPDATE spaces SET name=?,briefing=? WHERE id='default'", (item["name"],item["briefing"]))
                    params = ",".join("?" for _ in names)
                    op = "INSERT OR IGNORE" if table == "spaces" or mode == "merge" else "INSERT"
                    cursor = db.execute(f"{op} INTO {table} ({','.join(names)}) VALUES ({params})",
                                        [item[key] for key in names])
                    if table == "knowledge_resolutions" and cursor.rowcount:
                        imported_reviews.add(item["id"])
                    count += cursor.rowcount
                restored[table] = count
            for entry in payload["entries"]:
                if entry["id"] not in inserted or entry["collection"] == "withdrawn":
                    continue
                body = ("\n".join(m["text"] for m in self.messages(db,entry["id"]))
                        if entry["collection"] == "threads" else entry["body"])
                self.index(db,entry["id"],entry["title"],body,tags(json.loads(entry["tags"])))
            restored["skipped_entries"] = len(skipped)
        return restored
