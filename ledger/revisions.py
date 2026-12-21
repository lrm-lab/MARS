"""Versioned memory edits and explicit, local-only audit ranking.

A version number denotes the body *before* the next transition. A withdrawal
has a head number but no current text. History never enters the model index.
"""
from contextlib import nullcontext
from heapq import nlargest
import json
import re
from unicodedata import normalize

from .mcp_rpc import BODY_PAGE_SIZE
from .schedule import inherited_tags
from .store import keyword_terms, matching_excerpt, string, tags


class Conflict(ValueError):
    pass


def version_number(db, entry):
    return db.execute("SELECT coalesce(max(revision),0)+1 FROM versions WHERE entry=?", (entry,)).fetchone()[0]


def revision_input(data, *, sources=False, private=False, allow_tags=False):
    allowed = {"action", "expected_version", "reason", "title", "body"}
    if sources:
        allowed.update(("origin", "origin_message"))
    if allow_tags:
        allowed.add("tags")
    if not isinstance(data, dict) or data.keys() - allowed:
        raise ValueError("Invalid revision fields")
    action = data.get("action")
    if action not in ("correct", "withdraw"):
        raise ValueError("Choose correct or withdraw")
    version = data.get("expected_version")
    if private:
        from .private_records import revision_name
        revision_name(version)
    elif type(version) is not int or version < 1:
        raise ValueError("Read the current version first")
    reason = string(data.get("reason"), "reason", 500, True)
    edit = {}
    if action == "withdraw":
        if data.keys() - {"action", "expected_version", "reason"}:
            raise ValueError("Withdrawal cannot supply replacement text")
    else:
        edit["body"] = string(data.get("body"), "body", 400000, True)
        if "title" in data:
            edit["title"] = string(data["title"], "title", 240, True)
        if "tags" in data:
            edit["tags"] = tags(data["tags"])
        for name in ("origin", "origin_message"):
            if name in data:
                edit[name] = string(data[name], name, 300, True)
    return version, {"action": action, "reason": reason}, edit


def change(db, store, key, edit, event):
    """Caller holds the space write lock. Preserve the entire previous snapshot."""
    if event["action"] == "withdraw":
        # Keep the id for existing receipts, foreign keys and audit reads. No
        # searchable words, pinned content, old embedding or active knowledge.
        store.save_entry(db, dict(title="[withdrawn]", body="[withdrawn]", origin=None,
                                  origin_message=None, tags=[], event_time="", pinned=False), key, change=event)
        db.execute("UPDATE entries SET collection='withdrawn',title='',body='' WHERE id=?", (key,))
        db.execute("DELETE FROM links WHERE a=? OR b=?", (key, key))
        db.execute("DELETE FROM knowledge_profiles WHERE entry=?", (key,))
        db.execute("DELETE FROM knowledge_resolutions WHERE older=? OR newer=?", (key, key))
        db.execute("DELETE FROM consolidated_memories WHERE duplicate=? OR canonical=?", (key, key))
        store.unindex(db, key)
    else:
        # An edited statement cannot inherit a citation to a contrary statement.
        store.save_entry(db, {"origin": None, "origin_message": None, "event_time": "", **edit}, key, change=event)
    # The embedding cache exists only on local stores with Intelligence.
    if hasattr(db, "executescript") and db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='embedding_cache'").fetchone():
        db.execute("DELETE FROM embedding_cache WHERE entry=?", (key,))


def revise(store, space, key, data, *, client, scoped=False, connection=None, dm_source="coforge-dm"):
    # Only full memory edits support this precondition, never withdrawals or group proposals.
    length = None
    if isinstance(data, dict) and "expected_body_length" in data:
        data = dict(data)
        length = data.pop("expected_body_length")
        if data.get("action") != "correct" or type(length) is not int or length < 1:
            raise ValueError("Invalid expected_body_length")
    expected, event, edit = revision_input(data, sources=not scoped, allow_tags=not scoped)
    with store.connect(write=True) if connection is None else nullcontext(connection) as db:
        row = store.need_entry(db, key)
        if row["space"] != space or row["collection"] != "memories":
            raise KeyError("Memory not found")
        if client == "personal-device" and row["source"] != "":
            if not edit or dm_source == "coforge-dm" or dm_source != row["source"]:
                raise KeyError("No correction permission for this version")
        if client == "coforge-dm":
            allowed = ("", "coforge-dm") if dm_source == "coforge-dm" else (dm_source,)
            if row["source"] not in allowed:
                raise KeyError("Memory not found")
        if (client == "personal-web" and row["source"] not in ("", "coforge-dm")
                and not re.fullmatch(r"dm-(product|development)-[a-z2-7]{25}", row["source"])):
            raise KeyError("Not a direct personal note")
        if scoped and not db.execute("SELECT 1 FROM scoped_creates WHERE entry=?", (key,)).fetchone():
            raise KeyError("Memory not found")
        if version_number(db, key) != expected:
            raise Conflict("Memory changed, read the same ID again and reconcile changes. Do not create a duplicate.")
        size = len(row["body"])
        if length is not None and length != size:
            raise Conflict("Body length mismatch. Re-read the same ID and copy its current body_length. Do not create a duplicate.")
        if edit and size > BODY_PAGE_SIZE and len(edit["body"]) < size and length is None:
            raise Conflict("Read all body pages before shortening a long memory and supply expected_body_length")
        if edit and row["title"] == row["body"]:
            edit.setdefault("title", edit["body"][:240])
        if edit and not scoped and "tags" not in edit:
            edit["tags"] = inherited_tags(json.loads(row["tags"]), row["title"] + "\n" + row["body"],
                                         edit.get("title", row["title"]) + "\n" + edit["body"])
        change(db, store, key, edit, {**event, "client": client})
        return {"id": key, "version": expected + 1, "state": "withdrawn" if not edit else "current"}


def read_version(store, space, key, version, *, connection=None, source=""):
    number = int(version)
    if number < 1 or number > 2**63-1:
        raise ValueError("Invalid version")
    with (store.connect() if connection is None else nullcontext(connection)) as db:
        if connection is None:
            db.execute("BEGIN")
        head = dict(store.need_entry(db, key))
        if (head["space"] != space or head["collection"] not in ("memories", "withdrawn")
                or (source and head["source"] != source)):
            raise KeyError("Memory not found")
        current = version_number(db, key)
        if number == current and head["collection"] == "memories":
            item = store.unpack(head)
            until, transition = None, None
        else:
            row = db.execute("SELECT * FROM versions WHERE entry=? AND revision=?", (key, number)).fetchone()
            if not row:
                raise KeyError("Version not found")
            item = json.loads(row["snapshot"])
            if (item.get("space") != space or item.get("id") != key
                    or (source and item.get("source") != source)):
                raise KeyError("Version not found")
            until, transition = row["change_time"], item.pop("_change", None)
        return {**item, "version": number, "head_version": current,
                "head_state": "withdrawn" if head["collection"] == "withdrawn" else "current",
                "state": "current" if number == current else "historical",
                "recorded_from": item["updated_at"], "recorded_until": until, "ended_by": transition,
                "change": previous_change(db, key, number, space)}


def previous_change(db, key, number, space):
    if number > 1:
        row = db.execute("SELECT snapshot FROM versions WHERE entry=? AND revision=?", (key, number-1)).fetchone()
        if row:
            prior = json.loads(row["snapshot"])
            if prior.get("space") == space:
                return prior.get("_change")
    return None


def history_hits(records, query, limit=12, offset=0):
    """Bounded top-k over the authorized stream. Rank literal old clues ahead
    of fuzzy CJK fragments, then prefer current and more recent ties."""
    query = string(query, "query", 400, True)
    def fold(value):
        return normalize("NFKC", value).casefold()
    terms = keyword_terms(fold(query))
    grams = {word[i:i+2] for word in re.findall(r"[\u3400-\u9fff]{2,}", fold(query))
             for i in range(len(word)-1)}
    limit = max(1, min(int(limit), 100))
    offset = int(offset)
    if not 0 <= offset <= 10000:
        raise ValueError("Invalid history offset")

    def matches():
        for row in records:
            text = fold(row["title"] + " " + row["body"])
            exact = [term for term in terms if term in text]
            partial = sorted(gram for gram in grams if gram in text)
            if not exact and not partial:
                continue
            _, snippet, _ = matching_excerpt(row["body"], exact + partial)
            score = (len(exact) == len(terms), len(exact), len(partial),
                     row["state"] == "current", row["updated_at"], row["id"])
            yield score, {**{k: v for k, v in row.items() if k != "body"},
                          "excerpt": snippet or row["body"][:350]}
    top = nlargest(offset + limit + 1, matches(), key=lambda pair: pair[0])
    return {"mode": "history", "items": [hit for _, hit in top[offset:offset+limit]],
            "next_offset": offset + limit if len(top) > offset + limit else None}


def search_history(store, space, query, *, source="", limit=12, offset=0, connection=None):
    with (store.connect() if connection is None else nullcontext(connection)) as db:
        if connection is None:
            db.execute("BEGIN")
        def records():
            for head in db.execute("""SELECT e.*,
                    (SELECT coalesce(max(revision),0)+1 FROM versions WHERE entry=e.id) AS head
                    FROM entries e WHERE space=? AND collection IN ('memories','withdrawn')
                    AND (?='' OR source=?)""", (space, source, source)):
                active = head["collection"] == "memories"
                meta = {"id": head["id"], "space": space, "collection": "memories",
                        "head_version": head["head"], "head_state": "current" if active else "withdrawn"}
                if active:
                    yield dict(meta, title=head["title"], body=head["body"], updated_at=head["updated_at"],
                               version=head["head"], state="current")
                if head["head"] == 1:
                    continue
                for row in db.execute("SELECT * FROM versions WHERE entry=?", (head["id"],)):
                    old = json.loads(row["snapshot"])
                    if (old.get("space") == space and old.get("id") == head["id"]
                            and (not source or old.get("source") == source)):
                        yield dict(meta, title=old["title"], body=old["body"], updated_at=old["updated_at"],
                                   version=row["revision"], state="historical", recorded_until=row["change_time"],
                                   ended_by=old.get("_change"))
        return history_hits(records(), query, limit, offset)
