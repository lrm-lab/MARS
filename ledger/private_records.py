"""Lossless CoForge structured-memory migration and private revision storage.

The caller supplies a Store already bound to a single authorized Agent Space.
Conversation scope is a host-verified value, independent of the memory document.
"""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import re
from tempfile import NamedTemporaryFile
from unicodedata import normalize
from uuid import UUID, uuid4


KEY = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")
REVISION = re.compile(r"[a-f0-9]{64}")
KINDS = {"fact", "decision", "preference", "experience"}
MAX_TRANSFER_BYTES = 128 * 1024 * 1024
SEARCH_SCAN_SIZE = 1024
SEARCH_RESULT_SIZE = 10
MAX_SEARCH_OFFSET = 10_000_000  # CoForge local memory command limit
COMMAND_FIELDS = {
    "list": {"offset", "archived", "kind", "conversationId", "allConversations"},
    "search": {"query", "offset", "archived", "conversationId"},
    "get": {"key", "revision", "conversationId", "allConversations"},
    "history": {"key", "offset", "conversationId", "allConversations"},
    "save": {"key", "revision", "title", "content", "source", "kind", "applicability", "conversationId"},
    "archive": {"key", "revision"},
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS private_revisions (
    key TEXT NOT NULL, revision TEXT NOT NULL, conversation TEXT,
    updated_at REAL NOT NULL, state TEXT NOT NULL, document TEXT NOT NULL,
    PRIMARY KEY (key, revision)
);
CREATE TABLE IF NOT EXISTS private_heads (
    key TEXT PRIMARY KEY, revision TEXT NOT NULL,
    FOREIGN KEY (key, revision) REFERENCES private_revisions(key, revision)
);
CREATE TABLE IF NOT EXISTS private_write_freeze (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    id TEXT NOT NULL
);
"""


class RevisionConflict(Exception):
    """The submitted expected revision differs from the current version."""


class PrivateWriteFrozen(Exception):
    """A prepared rollback holds the structured memory at its verified revision."""


def key_name(value):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise ValueError("Invalid memory key")
    return value


def revision_name(value):
    if not isinstance(value, str) or not REVISION.fullmatch(value):
        raise ValueError("Invalid memory revision")
    return value


def scope_uuid(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Invalid conversation scope")
    return str(UUID(value))


def bounded_text(data, field, maximum, *, optional=False):
    value = data.get(field)
    if (not isinstance(value, str) or "\0" in value or not optional and not value.strip()
            or len(value.encode("utf-16-le")) // 2 > maximum):
        raise ValueError(f"Invalid memory {field}")
    return value


def record_fields(data):
    kind = data.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        raise ValueError("Invalid memory kind")
    return {
        "key": key_name(data.get("key")),
        "title": bounded_text(data, "title", 200),
        "source": bounded_text(data, "source", 1000),
        "kind": kind,
        "applicability": bounded_text(data, "applicability", 300, optional=True),
        "content": bounded_text(data, "content", 16000),
    }


def decode_document(document):
    if not isinstance(document, str) or not document.startswith("---\n") or len(document.encode()) > 128 * 1024:
        raise ValueError("Invalid CoForge memory document")
    header, delimiter, content = document[4:].partition("\n---\n")
    if not delimiter or "\n" in header:
        raise ValueError("Invalid CoForge memory header")
    values = json.loads(header)
    if not isinstance(values, dict):
        raise ValueError("Invalid CoForge memory header")
    format_name = values.get("format")
    scope = scope_uuid(values.get("conversationId"))
    if format_name not in ("coforge-memory-v1", "coforge-memory-v2") or (
            format_name == "coforge-memory-v2" and scope is None):
        raise ValueError("Unknown CoForge memory format")
    stamp = values.get("updatedAt")
    if not isinstance(stamp, str):
        raise ValueError("Invalid memory update time")
    updated = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if updated.tzinfo is None:
        raise ValueError("Memory update time must include an offset")
    state = values.get("status")
    if state not in ("active", "archived"):
        raise ValueError("Invalid memory state")
    result = record_fields({**values, "content": content.rstrip()})
    change = values.get("memoryChange")
    if isinstance(change, dict) and change.get("action") in ("correct", "withdraw"):
        result["memoryChange"] = {k: change[k] for k in ("action", "client", "reason") if isinstance(change.get(k), str)}
    result.update(updatedAt=stamp, status=state, revision=sha256(document.encode()).hexdigest())
    if scope:
        result["conversationId"] = scope
    return result, updated.timestamp()


def make_document(fields, scope, state):
    content = fields["content"]
    metadata = {"format": "coforge-memory-v2" if scope else "coforge-memory-v1",
                **{key: value for key, value in fields.items() if key != "content"}}
    if scope:
        metadata["conversationId"] = scope
    metadata["status"] = state
    metadata["updatedAt"] = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    return "---\n" + json.dumps(metadata, ensure_ascii=False, separators=(",", ":")) + "\n---\n" + content + "\n"


def visible(record, conversation, inspect_all=False):
    scope = record.get("conversationId")
    return inspect_all or scope is None or scope == conversation


def normalized(text):
    return normalize("NFKC", text).casefold()


def score(entry, query, terms):
    text = normalized(" ".join(entry[name] for name in ("title", "content", "source", "applicability")))
    return 10 * (query in text) + sum((3 if len(term) > 2 else 1) for term in terms if term in text)


def transfer_manifest(records, binding):
    keys = set()
    ordered = []
    size = 0
    for record in records:
        key = key_name(record["key"])
        if key in keys or not isinstance(record["history"], list):
            raise ValueError("Invalid private memory revision set")
        keys.add(key)
        revisions = []
        for value in (record["current"], *record["history"]):
            revision = revision_name(value["revision"])
            document = value["document"]
            if not isinstance(document, str):
                raise ValueError("Invalid private memory revision document")
            encoded = document.encode()
            size += len(encoded)
            if size > MAX_TRANSFER_BYTES:
                raise ValueError("Private memory transfer is too large")
            if sha256(encoded).hexdigest() != revision:
                raise ValueError("Invalid private memory revision digest")
            revisions.append(revision)
        if len(set(revisions)) != len(revisions):
            raise ValueError("Duplicate private memory revision")
        ordered.append([key, revisions[0], sorted(revisions[1:])])
    ordered.sort()
    encoded = json.dumps(["coforge-private-memory/v1", binding["issuer"], binding["workspace"],
                          binding["agent"], ordered], ensure_ascii=False, separators=(",", ":")).encode()
    return {"count": len(ordered), "revisions": sum(1 + len(record[2]) for record in ordered),
            "sha256": sha256(encoded).hexdigest()}


class PrivateRecords:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.executescript(SCHEMA)

    @staticmethod
    def freeze_id(db):
        row = db.execute("SELECT id FROM private_write_freeze WHERE singleton=1").fetchone()
        return row["id"] if row is not None else None

    def require_writes(self, db):
        if self.freeze_id(db) is not None:
            raise PrivateWriteFrozen("Private memory writes are paused for rollback")

    def require_freeze(self, db, freeze_id):
        if self.freeze_id(db) != freeze_id:
            raise RevisionConflict("Private memory freeze has changed")

    def freeze(self):
        with self.store.connect(write=True) as db:
            current = self.freeze_id(db)
            if current is None:
                current = str(uuid4())
                db.execute("INSERT INTO private_write_freeze VALUES (1, ?)", (current,))
        return {"freezeId": current}

    def thaw(self, freeze_id):
        with self.store.connect(write=True) as db:
            deleted = db.execute("DELETE FROM private_write_freeze WHERE singleton=1 AND id=?",
                                 (freeze_id,)).rowcount
        return {"thawed": bool(deleted)}

    @staticmethod
    def record(db, key, revision=None):
        if revision is None:
            return db.execute("""SELECT r.* FROM private_heads h
                JOIN private_revisions r ON (r.key,r.revision)=(h.key,h.revision) WHERE h.key=?""",
                              (key,)).fetchone()
        return db.execute("SELECT * FROM private_revisions WHERE key=? AND revision=?", (key, revision)).fetchone()

    @staticmethod
    def insert(db, document, entry, stamp):
        db.execute("""INSERT INTO private_revisions VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(key, revision) DO NOTHING""",
                   (entry["key"], entry["revision"], entry.get("conversationId"), stamp, entry["status"], document))

    @staticmethod
    def set_head(db, entry):
        db.execute("""INSERT INTO private_heads VALUES (?,?)
            ON CONFLICT(key) DO UPDATE SET revision=excluded.revision""", (entry["key"], entry["revision"]))

    def get(self, key, *, revision=None, conversation=None, inspect_all=False):
        key = key_name(key)
        if revision is not None:
            revision_name(revision)
        with self.store.connect() as db:
            db.execute("BEGIN")
            current = self.record(db, key)
            historical = revision is not None and (current is None or current["revision"] != revision)
            row = self.record(db, key, revision) if historical else current
        if row is None:
            raise KeyError("Memory not found")
        entry, _ = decode_document(row["document"])
        if not visible(entry, scope_uuid(conversation), inspect_all):
            raise KeyError("Memory not found")
        return self.result(entry, historical=historical)

    @staticmethod
    def result(entry, *, historical=False, preview=False):
        name = entry["key"]
        path = f"notes/history/{name}/{entry['revision']}.md" if historical else f"notes/knowledge/{name}.md"
        if preview:
            entry = {**entry, "content": entry["content"][:600], "source": entry["source"][:200],
                     "applicability": entry["applicability"][:150]}
        return {**entry, "path": path}

    def list(self, *, conversation=None, inspect_all=False, archived=False, offset=0, limit=5, key=None, kind=None):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid memory page")
        scope = scope_uuid(conversation)
        where = "(r.conversation IS NULL OR r.conversation=? OR ?)"
        args = [scope, inspect_all]
        if key is None:
            source = """private_revisions r JOIN private_heads h ON (r.key,r.revision)=(h.key,h.revision)"""
            where += " AND r.state=?"
            args.append("archived" if archived else "active")
            if kind:
                where += " AND json_extract(substr(r.document, 5, instr(substr(r.document, 5), char(10))-1), '$.kind')=?"
                args.append(kind)
        else:
            source = "private_revisions r LEFT JOIN private_heads h ON h.key=r.key"
            where += " AND r.key=? AND h.revision<>r.revision"
            args.append(key_name(key))
        with self.store.connect() as db:
            rows = db.execute(f"""SELECT r.document FROM {source} WHERE {where}
                ORDER BY r.updated_at DESC, r.key, r.revision LIMIT ? OFFSET ?""", (*args, limit + 1, offset)).fetchall()
        output = {"entries": [self.result(decode_document(row["document"])[0], historical=key is not None, preview=True)
                              for row in rows[:limit]]}
        if len(rows) > limit:
            output["nextOffset"] = offset + limit
        return output

    def search(self, query, *, conversation=None, archived=False, offset=0):
        wanted = normalized(query).strip()
        terms = set(re.findall(r"[\w.:/-]+", wanted))
        for term in list(terms):
            if re.search(r"[\u3400-\u9fff]", term):
                terms.update(term[index:index + 2] for index in range(len(term) - 1))
        scope = scope_uuid(conversation)
        # Preserve offsets within the first scan and encode later scans in the same integer.
        stride = SEARCH_SCAN_SIZE + 1
        scan_page, match_offset = divmod(offset, stride)
        with self.store.connect() as db:
            rows = db.execute("""SELECT r.document FROM private_revisions r
                JOIN private_heads h ON (r.key,r.revision)=(h.key,h.revision)
                WHERE (r.conversation IS NULL OR r.conversation=?) AND r.state=?
                ORDER BY r.updated_at DESC, r.key LIMIT ? OFFSET ?""",
                              (scope, "archived" if archived else "active",
                               SEARCH_SCAN_SIZE + 1, scan_page * SEARCH_SCAN_SIZE)).fetchall()
        matches = []
        for row in rows[:SEARCH_SCAN_SIZE]:
            entry, stamp = decode_document(row["document"])
            rank = score(entry, wanted, terms)
            if rank > 0:
                matches.append((rank, stamp, entry))
        matches.sort(key=lambda match: (-match[0], -match[1], match[2]["key"]))
        next_match = match_offset + SEARCH_RESULT_SIZE
        result = {"entries": [self.result(entry, preview=True) for _, _, entry in matches[match_offset:next_match]]}
        has_more_to_scan = len(rows) > SEARCH_SCAN_SIZE
        next_offset = None
        if next_match < len(matches):
            next_offset = offset + SEARCH_RESULT_SIZE
        elif has_more_to_scan:
            next_offset = (scan_page + 1) * stride
        if next_offset is not None and next_offset <= MAX_SEARCH_OFFSET:
            result["nextOffset"] = next_offset
        if has_more_to_scan or (next_offset is not None and next_offset > MAX_SEARCH_OFFSET):
            result["incomplete"] = True
        return result

    def save(self, key, expected, *, fields=None, archive=False, conversation=None, inspect_all=False, change=None):
        key = key_name(key)
        if expected != "new":
            revision_name(expected)
        scope = scope_uuid(conversation)
        with self.store.connect(write=True) as db:
            self.require_writes(db)
            existing = self.record(db, key)
            previous = decode_document(existing["document"])[0] if existing else None
            if previous and not visible(previous, scope, inspect_all):
                raise KeyError("Memory not found")
            if expected != (previous["revision"] if previous else "new"):
                raise RevisionConflict("Memory revision changed")
            if archive:
                if previous is None:
                    raise KeyError("Memory not found")
                data = record_fields(previous)
            elif isinstance(fields, dict):
                data = record_fields({**fields, "key": key})
            else:
                raise ValueError("Missing memory fields")
            if change:
                data["memoryChange"] = change
            document = make_document(data, previous.get("conversationId") if previous else scope,
                                     "archived" if archive else "active")
            entry, stamp = decode_document(document)
            self.insert(db, document, entry, stamp)
            self.set_head(db, entry)
        return self.result(entry)

    def import_bundle(self, bundle, *, freeze_id=None, binding=None, exact=False):
        """Import exported structured records atomically and retain source-byte revisions."""
        if not isinstance(bundle, list):
            raise ValueError("Expected a list of exported memory records")
        with self.store.connect(write=True) as db:
            if freeze_id is None:
                self.require_writes(db)
            else:
                self.require_freeze(db, freeze_id)
            if exact and freeze_id is None and db.execute("SELECT 1 FROM private_heads LIMIT 1").fetchone():
                # A retry can reuse an identical copy, never merge into an unfrozen live Space.
                self.verify_manifest(db, transfer_manifest(bundle, binding), binding)
                return {"count": len(bundle)}
            seen = set()
            for item in bundle:
                key = key_name(item["key"])
                if key in seen or not isinstance(item["history"], list):
                    raise ValueError("Invalid exported record set")
                seen.add(key)
                current = item["current"]
                head, _ = decode_document(current["document"])
                head_scope = head.get("conversationId")
                existing = self.record(db, key)
                if existing is not None and existing["revision"] != head["revision"]:
                    if freeze_id is None or not any(
                        value["revision"] == existing["revision"] for value in item["history"]
                    ):
                        raise RevisionConflict("Imported key has changed since export")
                for value in [current, *item["history"]]:
                    entry, stamp = decode_document(value["document"])
                    if (entry["key"] != key or entry["revision"] != revision_name(value["revision"])
                            or entry.get("conversationId") != head_scope):
                        raise ValueError("Exported memory failed integrity or scope validation")
                    self.insert(db, value["document"], entry, stamp)
                self.set_head(db, head)
            if exact or freeze_id is not None:
                self.verify_manifest(db, transfer_manifest(bundle, binding), binding)
        return {"count": len(seen)}

    def export_bundle(self):
        """Export exact original and historical documents from an authorized Agent Space."""
        with self.store.connect() as db:
            return self.export_records(db)

    @staticmethod
    def export_records(db):
        result = {}
        size = 0
        for row in db.execute("""SELECT r.*, r.revision=h.revision AS is_current FROM private_heads h
                JOIN private_revisions r ON r.key=h.key ORDER BY r.key, r.updated_at, r.revision"""):
            size += len(row["document"].encode())
            if size > MAX_TRANSFER_BYTES:
                raise ValueError("Private memory transfer is too large")
            doc = {"revision": row["revision"], "document": row["document"]}
            memory = result.setdefault(row["key"], {"key": row["key"], "history": []})
            if row["is_current"]:
                memory["current"] = doc
            else:
                memory["history"].append(doc)
        return list(result.values())

    @staticmethod
    def read_transfer(path, binding):
        with path.open("rb") as source:
            raw = source.read(MAX_TRANSFER_BYTES + 1)
        if len(raw) > MAX_TRANSFER_BYTES:
            raise ValueError("Private memory transfer is too large")
        bundle = json.loads(raw)
        if (not isinstance(bundle, dict) or bundle.keys() != {"binding", "version", "records"}
                or bundle.get("binding") != binding
                or type(bundle.get("version")) is not int or bundle["version"] != 1
                or not isinstance(bundle.get("records"), list)):
            raise ValueError("Private memory transfer belongs to another Agent or workspace")
        for item in bundle["records"]:
            if (not isinstance(item, dict) or item.keys() != {"key", "current", "history"}
                    or not isinstance(item["history"], list)):
                raise ValueError("Invalid v1 memory record")
            for value in [item["current"], *item["history"]]:
                if not isinstance(value, dict) or value.keys() != {"revision", "document"}:
                    raise ValueError("Invalid v1 memory revision")
        transfer_manifest(bundle["records"], binding)
        return bundle["records"]

    def import_file(self, path, binding, *, freeze_id=None):
        return self.import_bundle(self.read_transfer(path, binding), freeze_id=freeze_id, binding=binding)

    def verify_file(self, path, binding):
        expected = transfer_manifest(self.read_transfer(path, binding), binding)
        with self.store.connect() as db:
            self.verify_manifest(db, expected, binding)
        return expected

    def manifest(self, binding):
        with self.store.connect() as db:
            db.execute("BEGIN")
            frozen = self.freeze_id(db)
            manifest = transfer_manifest(self.export_records(db), binding)
        if frozen:
            manifest["freezeId"] = frozen
        return manifest

    def verify_manifest(self, db, expected, binding):
        actual = transfer_manifest(self.export_records(db), binding)
        if expected != actual:
            raise RevisionConflict("Destination does not match the source private memory snapshot")

    def export_file(self, path, binding):
        records = self.export_bundle()
        data = json.dumps({"version": 1, "binding": binding, "records": records}, ensure_ascii=False).encode()
        if len(data) > MAX_TRANSFER_BYTES:
            raise ValueError("Private memory transfer is too large")
        with NamedTemporaryFile(dir=path.parent) as target:
            target.write(data)
            target.flush()
            os.fsync(target.fileno())
            os.link(target.name, path)
        return {"count": len(records)}

    def execute(self, command):
        if not isinstance(command, dict):
            raise ValueError("Expected a memory command object")
        operation = command.get("operation")
        if not isinstance(operation, str) or operation not in COMMAND_FIELDS:
            raise ValueError("Unknown memory operation")
        if command.keys() - {"operation"} - COMMAND_FIELDS[operation]:
            raise ValueError("Unexpected memory field")
        conversation = scope_uuid(command.get("conversationId"))
        inspect_all = command.get("allConversations", False)
        archived = command.get("archived", False)
        offset = command.get("offset", 0)
        kind = command.get("kind")
        max_offset = MAX_SEARCH_OFFSET if operation == "search" else 100_000
        if (type(inspect_all) is not bool or inspect_all and conversation or type(archived) is not bool
                or type(offset) is not int or not 0 <= offset <= max_offset
                or kind is not None and (not isinstance(kind, str) or kind not in KINDS)):
            raise ValueError("Invalid memory scope or options")
        if operation == "list":
            return self.list(conversation=conversation, inspect_all=inspect_all, archived=archived,
                             offset=offset, kind=kind)
        if operation == "search":
            query = bounded_text(command, "query", 500)
            return self.search(query, conversation=conversation, archived=archived, offset=offset)
        key = key_name(command.get("key"))
        revision = command.get("revision")
        if operation == "get":
            return {"entries": [self.get(key, revision=revision, conversation=conversation, inspect_all=inspect_all)]}
        if operation == "history":
            return self.list(key=key, conversation=conversation, inspect_all=inspect_all, offset=offset)
        return {"entries": [self.save(key, revision, fields=command, archive=operation == "archive",
                                      conversation=conversation, inspect_all=operation == "archive")]}
