"""Owner-only evidence from current snapshots. No paths, indexing or model calls."""
import base64
from contextlib import closing
import hmac
import json
from pathlib import Path
import re
import subprocess
import sys
from threading import BoundedSemaphore

from . import documents, revisions

WORKERS = BoundedSemaphore(2)
MAX_PDF = 2 << 20
LIMIT = 10
MEMORIES = """SELECT e.id,e.title,e.body FROM entries e
    WHERE e.space='default' AND e.collection='memories'
      AND NOT EXISTS (SELECT 1 FROM topic_reviews r WHERE r.topic=e.id AND r.state='dismissed')
      AND NOT EXISTS (SELECT 1 FROM consolidated_memories d WHERE d.duplicate=e.id)
    """
HAN = r"\u3400-\u9fff"
WORDS = re.compile(rf"[{HAN}]+|[^\W_{HAN}]+(?:-[^\W_{HAN}]+)*")
STOP = set("的 是 在 与 是否 如何 哪些 什么 多少 需要 可以 以及 请问 有没有 "
           "and are for from how is of on or the to what when where which who with".split())


def proof(viewer, space, body):
    binding = json.dumps(["pdf-pages-v1", viewer.owner, space, documents.checksum(body)]).encode()
    return hmac.digest(viewer.catalog.preview_key, binding, "sha256").hex()


def extract(viewer, space, payload):
    documents.require(set(payload) == {"action", "data"})
    raw = base64.b64decode(documents.text(payload["data"], 4*((MAX_PDF+2)//3)), validate=True)
    documents.require(raw.startswith(b"%PDF-") and len(raw) <= MAX_PDF)
    if not WORKERS.acquire(blocking=False):
        return dict(status="busy")
    try:
        result = subprocess.run([sys.executable, "-IB", str(Path(__file__).with_name("source_reader.py")),
                                 "library"], input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=6, env={})
    except (OSError, subprocess.TimeoutExpired):
        return dict(status="unavailable")
    finally:
        WORKERS.release()
    if result.returncode:
        return dict(status={2: "reader_missing", 3: "no_text", 4: "limit"}.get(result.returncode, "unavailable"))
    # Preserve page numbers (including empty pages) through the existing plain
    # text version, citation, export and rollback paths. No binary persistence.
    body = result.stdout.decode()
    if len(body.encode()) > 262144:
        return dict(status="limit")
    pages = body.split("\n")
    return dict(status="ready", body=body, pages=len(pages), empty=pages.count(""),
                pdf_proof=proof(viewer, space, body))


def keywords(q):
    tokens = []
    for word in WORDS.findall(q.casefold()):
        if len(word) > 2 and re.fullmatch(f"[{HAN}]+", word):
            tokens.extend(word[i:i+2] for i in range(len(word)-1))
        else:
            tokens.append(word)
    return tuple(dict.fromkeys(t for t in tokens if t not in STOP))[:32]


# ASCII identifiers may touch Han text. Keep hyphenated codes intact in
# phrases, keyword matches and indirect evidence (including repeated hits).
CODE = re.compile(r"(?<![a-z0-9_-])[a-z0-9_]+(?:-[a-z0-9_]+)+(?![a-z0-9_-])")
EDGE = re.compile("[a-z0-9_-]")


def identifiers(text):
    return (match[0] for match in CODE.finditer(text) if any(c.isdecimal() for c in match[0]))


def matcher(term):
    if not CODE.search(term) and not any(c.isdecimal() for c in term):
        return term
    left = r"(?<![a-z0-9_-])" if EDGE.match(term) else ""
    right = r"(?![a-z0-9_-])" if EDGE.match(term[-1]) else ""
    return re.compile(left+re.escape(term)+right)


def position(text, token, start=0):
    if isinstance(token, str):
        return text.find(token, start)
    match = token.search(text, start)
    return match.start() if match else -1


def excerpt(line, pos, matched):
    if len(line) <= 240:
        return line
    folded = line.casefold()
    if len(matched) > 1:
        # Score overlapping windows without slicing identifiers at their edges.
        # A long page's first header may have only one of many matching words.
        def coverage(start):
            # Keep the adjacent characters so lookarounds see a continuation.
            offset = min(1, start)
            window = folded[start-offset:start+193]
            starts = [p for token in matched if offset <= (p := position(window, token, offset)) < 192+offset]
            # Overlapping Han bigrams in a short header can tie a longer clause.
            covered = {index for p in starts for index in (p, p+1)}
            return len(starts), len(covered)
        pos = max(range(0, len(folded), 96), key=coverage)
    if pos and len(folded) != len(line):
        boundary = 0
        for i, char in enumerate(line):
            boundary += len(char.casefold())
            if boundary > pos:
                pos = i
                break
    start = max(0, pos-48)
    return line[start:start+240]


def rank(line, terms, phrase, related, codes):
    folded = line.casefold()
    pos = position(folded, phrase)
    if pos >= 0:
        return (4, 0, 0), pos, ()
    exact = any(position(folded, code) >= 0 for code in codes)
    if codes and not exact and any(identifiers(folded)):
        return (), 0, ()
    for level, tokens in ((2, terms), (1, related)):
        matches = [(term, p) for term in tokens if (p := position(folded, term)) >= 0]
        if matches:
            score = sum(position(folded, t, p+1) >= 0 for t, p in matches)
            value = (3 if exact else level, len(matches)+score, len(matches))
            return value, min(p for _, p in matches), [term for term, _ in matches]
    return (), 0, ()


def hits(db, query, terms, phrase, memory, related=()):
    # Best body paragraph per source so a repeated header cannot displace
    # every other document. Title-only matches are not body evidence.
    codes = tuple(map(matcher, identifiers(phrase)))
    phrase = matcher(phrase)
    terms = tuple(map(matcher, terms))
    related = tuple(map(matcher, related))
    found = []
    remaining = 4 << 20
    lines_left = 50000
    limited = False
    with db.stream(query, ()) if hasattr(db, "stream") else closing(db.execute(query)) as rows:
        for n, row in enumerate(rows):
            body = row["body"]
            remaining -= len(body.encode())
            lines_left -= body.count("\n")+1
            if n >= 512 or remaining < 0 or lines_left < 0:
                limited = True
                break
            best = ()
            for i, line in enumerate(body.split("\n"), 1):
                score, pos, matched = rank(line, terms, phrase, related, codes)
                if score > best:
                    best = score
                    hit = dict(id=row["id" if memory else "document"], title=row["title"],
                               paragraph=i, excerpt=excerpt(line, pos, matched), related=score[0] == 1)
                    if not memory:
                        hit["version"] = row["version"]
            if best:
                found.append((best, hit))
    found.sort(key=lambda pair: pair[0], reverse=True)
    items = [item for _, item in found[:LIMIT]]
    for item in items:
        if memory:
            item["version"] = revisions.version_number(db, item["id"])
        elif documents.pdf_version(db, item["id"], item["version"]):
            item["page"] = item["paragraph"]
    return dict(items=items, limited=limited or len(found)>LIMIT)


def passage(db, space, payload):
    from .scoped import uuid_argument
    documents.require(set(payload) == {"action", "id", "version", "paragraph"})
    key = uuid_argument(payload["id"], "memory")
    version = documents.number(payload["version"])
    paragraph = documents.number(payload["paragraph"])
    row = db.execute(MEMORIES+" AND e.id=?", (key,)).fetchone()
    if not row:
        raise KeyError(key)
    if revisions.version_number(db, key) != version:
        raise revisions.Conflict("Memory changed")
    lines = row["body"].split("\n")
    if paragraph > len(lines):
        raise KeyError(key)
    return dict(space=space, id=key, title=row["title"], version=version, paragraph=paragraph,
                text=lines[paragraph-1])


def lookup(db, space, payload):
    if payload["action"] == "passage":
        return passage(db, space, payload)
    documents.require(set(payload) == {"action", "q"})
    q = documents.text(payload["q"], 160).strip().casefold()
    terms = keywords(q)
    if not terms:
        terms = (q,)
    memories = hits(db, MEMORIES+" ORDER BY e.updated_at DESC,e.id", terms, q, True)
    # One hop only. Keep indirect matches visibly separate from question hits.
    related = tuple(dict.fromkeys(term for item in memories["items"][:3]
                                  for term in keywords(item["excerpt"])
                                  if term not in terms and len(term) > 1 and not term.isnumeric()))[:24]
    docs = hits(db, documents.CURRENT+" ORDER BY h.updated DESC,h.document", terms, q, False, related)
    return dict(space=space, documents=docs, memories=memories)
