"""Browser-only plain text. No entries, links, embeddings or publication projection."""
from contextlib import closing
from hashlib import sha256
import hmac
import json
import re
from urllib.parse import parse_qs
from uuid import uuid4

from . import revisions
from .owner_history import direct
from .store import now

SCHEMA = """
CREATE TABLE IF NOT EXISTS document_versions (
    document TEXT NOT NULL, version INTEGER NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
    PRIMARY KEY(document,version)
);
CREATE TABLE IF NOT EXISTS document_heads (
    document TEXT PRIMARY KEY, version INTEGER NOT NULL, updated TEXT NOT NULL,
    FOREIGN KEY(document,version) REFERENCES document_versions(document,version)
);
CREATE TABLE IF NOT EXISTS document_citations (
    memory TEXT NOT NULL, memory_version INTEGER NOT NULL, document TEXT NOT NULL,
    version INTEGER NOT NULL, paragraph INTEGER NOT NULL, digest TEXT NOT NULL,
    PRIMARY KEY(memory,memory_version,document,version,paragraph),
    FOREIGN KEY(document,version) REFERENCES document_versions(document,version)
);
CREATE TABLE IF NOT EXISTS document_receipts (
    request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, action TEXT NOT NULL,
    document TEXT NOT NULL, version INTEGER NOT NULL, recorded TEXT NOT NULL
);
"""
PAGE = 10
CURRENT = """SELECT v.* FROM document_heads h JOIN document_versions v
             ON h.document=v.document AND h.version=v.version"""


def installed(db):
    if hasattr(db, "conn"):
        # pg_schema.select_schema sets pg_catalog first, then exactly this space.
        tables = db.execute("""SELECT count(*) FROM pg_tables WHERE schemaname=(current_schemas(false))[2]
            AND tablename IN ('document_versions','document_heads','document_citations','document_receipts')""")
        return tables.fetchone()[0] == 4
    return db.execute("""SELECT count(*) FROM sqlite_master WHERE type='table'
        AND name IN ('document_versions','document_heads','document_citations','document_receipts')""").fetchone()[0] == 4


def count(db):
    if hasattr(db, "conn") and not installed(db):
        return None
    return db.execute("SELECT count(*) FROM document_heads").fetchone()[0]


def require(ok):
    if not ok:
        raise ValueError("Invalid document request")


def number(n):
    require(type(n) is int and 0 < n <= 2**53-1)
    return n


def text(value, limit):
    require(isinstance(value, str) and value.strip() and len(value) <= limit and "\x00" not in value)
    value.encode()
    return value


def checksum(line):
    return sha256(line.encode()).hexdigest()


def current(db, key, version):
    row = db.execute(CURRENT + " WHERE h.document=?", (key,)).fetchone()
    if not row:
        raise KeyError(key)
    if row["version"] != version:
        raise revisions.Conflict("Document changed")
    return row


def note(db, key, version):
    from .scoped import uuid_argument
    uuid_argument(key, "memory")
    row = db.execute("""SELECT space,collection,source FROM entries WHERE id=? AND EXISTS
        (SELECT 1 FROM scoped_creates WHERE entry=entries.id)""", (key,)).fetchone()
    if not row or not direct(row):
        raise KeyError(key)
    if revisions.version_number(db, key) != number(version):
        raise revisions.Conflict("Memory changed")


def expired_reference(db, item):
    """Owner detail only. A changed or withdrawn head suffices, no document text needed."""
    if not direct(item) or not installed(db):
        return False
    return db.execute("""SELECT 1 FROM document_citations c
        LEFT JOIN document_heads h ON h.document=c.document
        WHERE c.memory=? AND c.memory_version=?
          AND EXISTS (SELECT 1 FROM scoped_creates WHERE entry=c.memory)
          AND (h.document IS NULL OR h.version<>c.version) LIMIT 1""",
        (item["id"], item["version"])).fetchone() is not None


def citations(db, memory, version):
    note(db, memory, version)
    items = []
    for ref in db.execute("""SELECT * FROM document_citations WHERE memory=? AND memory_version=?
            ORDER BY document,version,paragraph""", (memory, version)):
        item = dict(available=False)
        try:
            doc = current(db, ref["document"], ref["version"])
            line = doc["body"].split("\n")[ref["paragraph"]-1]
            if checksum(line) == ref["digest"]:
                item = dict(available=True, id=doc["document"], title=doc["title"],
                            version=doc["version"], paragraph=ref["paragraph"])
        except (KeyError, IndexError, revisions.Conflict):
            pass
        items.append(item)
    return dict(items=items)


def matches(row, needle):
    # A title-only hit opens the first nonblank paragraph. If there are body
    # hits, use only their real line numbers, including repeated lines.
    first = None
    found = False
    for i, line in enumerate(row["body"].split("\n"), 1):
        if first is None and line.strip():
            first = (i, line[:240])
            if not needle:
                yield first
                return
        if not needle:
            continue
        folded = line.casefold()
        pos = folded.find(needle)
        if pos < 0:
            continue
        found = True
        # Case folding can expand a character (e.g. ß -> ss). Translate the
        # start back into original code points before slicing, even for a match
        # starting inside an expansion. Never normalize the stored evidence.
        if len(folded) != len(line):
            boundary = 0
            for original, char in enumerate(line):
                boundary += len(char.casefold())
                if boundary > pos:
                    pos = original
                    break
        start = max(0, pos - 40)
        yield i, line[start:start + max(240, len(needle) + 40)]
    if not found and first and needle in row["title"].casefold():
        yield first


def search(db, q, offset):
    # A literal scan of current versions only. Never pass document text to memory search.
    query = CURRENT + " ORDER BY h.updated DESC,h.document"
    needle = q.strip().casefold()
    items = []
    with db.stream(query, ()) if hasattr(db, "stream") else closing(db.execute(query)) as rows:
        for row in rows:
            for i, excerpt in matches(row, needle):
                if offset:
                    offset -= 1
                    continue
                items.append(dict(id=row["document"], title=row["title"], version=row["version"],
                                  paragraph=i, excerpt=excerpt))
                if len(items) > PAGE:
                    return items
    return items


def pdf_version(db, key, version):
    # Only a verified import can mark this immutable version. Neither the
    # title nor an in-band text marker is evidence of a page boundary.
    return db.execute("""SELECT 1 FROM document_receipts WHERE document=? AND version=?
                      AND action IN ('pdf_create','pdf_correct') LIMIT 1""",
                      (key, version)).fetchone() is not None


def read(db, key, query, total):
    fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=2, errors="strict")
    require(all(len(v) == 1 for v in fields.values()))

    def integer(name):
        raw = fields.get(name, [""])[0]
        require(re.fullmatch("[1-9][0-9]{0,15}", raw))
        return number(int(raw))
    if key:
        require(set(fields) <= {"version", "paragraph"})
        version = integer("version")
        doc = current(db, key, version)
        lines = doc["body"].split("\n")
        selected = integer("paragraph") if "paragraph" in fields else None
        if selected and selected > len(lines):
            raise KeyError(key)
        paragraphs = [dict(paragraph=i, text=s) for i, s in enumerate(lines, 1) if not selected or selected == i]
        return dict(id=key, title=doc["title"], version=version, paragraphs=paragraphs,
                    **({"pdf": True} if pdf_version(db, key, version) else {}))
    if "memory" in fields:
        return citations(db, fields["memory"][0], integer("memory_version"))
    require(set(fields) <= {"q", "offset"})
    raw = fields.get("offset", ["0"])[0]
    q = fields.get("q", [""])[0]
    require(re.fullmatch("[0-9]{1,10}", raw) and len(q) <= 400)
    offset = int(raw)
    items = search(db, q, offset)
    return dict(items=items[:PAGE], next_offset=offset+PAGE if len(items)>PAGE else None,
                total_documents=total)


def write(db, key, data, viewer, space):
    from .scoped import uuid_argument
    require(isinstance(data, dict))
    request = uuid_argument(data.get("request_id"), "request_id")
    action = data.get("action") if key else "create"
    fields = {"request_id"}
    if key:
        require(action in ("correct", "withdraw", "cite"))
        fields.update(("action", "expected_version"))
        version = number(data.get("expected_version"))
    if action in ("create", "correct"):
        fields.update(("title", "body"))
        if "pdf_proof" in data:
            fields.add("pdf_proof")
    elif action == "cite":
        fields.update(("memory", "memory_version", "paragraph"))
    elif "confirmation" in data:
        fields.add("confirmation")
    require(set(data) == fields)
    payload = json.dumps([viewer.owner, space, key, data], sort_keys=True).encode()
    fingerprint = sha256(payload).hexdigest()
    receipt = db.execute("SELECT * FROM document_receipts WHERE request_id=?", (request,)).fetchone()
    if receipt:
        if fingerprint != receipt["fingerprint"]:
            raise revisions.Conflict("Request already used")
        return dict(id=receipt["document"], version=receipt["version"], action=receipt["action"].removeprefix("pdf_"))
    if key:
        row = current(db, key, version)
    if action in ("create", "correct"):
        title = text(data["title"], 240).strip()
        body = text(data["body"], 262144).replace("\r\n", "\n").replace("\r", "\n")
        require(len(body.encode()) <= 262144)
        if "pdf_proof" in data:
            from .document_lookup import proof
            if not hmac.compare_digest(text(data["pdf_proof"], 64).encode(), proof(viewer, space, body).encode()):
                raise revisions.Conflict("PDF preview changed")
        version = version+1 if key else 1
        key = key or str(uuid4())
        db.execute("INSERT INTO document_versions VALUES (?,?,?,?)", (key, version, title, body))
        db.execute("""INSERT INTO document_heads VALUES (?,?,?) ON CONFLICT(document)
                      DO UPDATE SET version=excluded.version,updated=excluded.updated""", (key, version, now()))
    elif action == "withdraw":
        binding = json.dumps(["withdraw-document", viewer.owner, space, key, version, request]).encode()
        token = hmac.digest(viewer.catalog.preview_key, binding, "sha256").hex()
        if "confirmation" not in data:
            return dict(id=key, title=row["title"], version=version, confirmation=token)
        if not hmac.compare_digest(text(data["confirmation"], 64).encode(), token.encode()):
            raise revisions.Conflict("Preview changed")
        db.execute("DELETE FROM document_heads WHERE document=?", (key,))
    else:
        note(db, data["memory"], data["memory_version"])
        index = number(data["paragraph"])
        lines = row["body"].split("\n")
        require(index <= len(lines))
        if not lines[index-1].strip() and pdf_version(db, key, version):
            raise ValueError("No extracted text on this page")
        db.execute("""INSERT INTO document_citations VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                   (data["memory"], data["memory_version"], key, version, index, checksum(lines[index-1])))
    recorded = "pdf_"+action if "pdf_proof" in data else action
    db.execute("INSERT INTO document_receipts VALUES (?,?,?,?,?,?)",
               (request, fingerprint, recorded, key, version, now()))
    return dict(id=key, version=version, action=action)


def handle(viewer, space, key, query, payload, recheck):
    from .scoped import uuid_argument
    catalog = viewer.catalog
    if key:
        uuid_argument(key, "document")

    def owner(db):
        row = viewer.require_space(db, space)
        if row["kind"] != "user" or not row["owns"]:
            raise KeyError(space)

    with closing(catalog.connect()) as acl:
        owner(acl)
    action = payload.get("action") if payload is not None else None
    lookup = action in ("lookup", "passage")
    if lookup or action == "extract_pdf":
        from . import document_lookup
        require(not key and not query)
        if not lookup:
            result = document_lookup.extract(viewer, space, payload)
            recheck()
            with closing(catalog.connect()) as acl:
                owner(acl)
            return result
    preview = (payload is not None and payload.get("action") == "withdraw"
               and "confirmation" not in payload)
    if payload is None or preview or lookup:
        store = catalog.store(space)

        def snapshot():
            with store.connect() as db:
                db.execute("BEGIN")
                total = count(db)
                if payload is None and key is None and query == "capability=1":
                    return dict(space=space, counts=dict(library=total))
                if total is None:
                    raise KeyError(space)
                if lookup:
                    return document_lookup.lookup(db, space, payload)
                if preview:
                    require(not query)
                    return write(db, key, payload, viewer, space)
                return read(db, key, query, total)

        # The first snapshot is the only candidate for release. Revalidate it
        # after the remote call, including changes to either side of citations.
        candidate = snapshot()
        recheck()
        with closing(catalog.connect()) as acl:
            owner(acl)
        if snapshot() != candidate:
            raise revisions.Conflict("Document view changed")
        with closing(catalog.connect()) as acl:
            owner(acl)
        return candidate

    # Mutations: refresh identity immediately before the locked owner check.
    # A session failure after commit suppresses the receipt, not the mutation.
    require(not query)
    recheck()
    with closing(catalog.connect()) as acl, acl:
        catalog.begin_write(acl, space)
        owner(acl)
        with catalog.locked_records(acl, space) as db:
            if db is acl:
                with catalog.catalog_view(space, db) as check:
                    if not check.execute("""SELECT 1 FROM browser_personal_spaces
                        WHERE space=? AND issuer=? AND workspace=? AND member=? FOR SHARE""",
                        (space, *viewer.owner)).fetchone():
                        raise KeyError(space)
            if count(db) is None:
                raise KeyError(space)
            result = write(db, key, payload, viewer, space)
    recheck()
    with closing(catalog.connect()) as acl:
        owner(acl)
    return result
