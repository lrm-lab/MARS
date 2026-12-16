"""One derived ledger per explicitly approved portal group.

Only the publication join may feed the model. Nothing from the derived ledger
can be read as a publication. Return original IDs for a fresh authorized read.
"""
from contextlib import closing
from hashlib import sha256
from time import monotonic
import json
import logging
import sqlite3
import threading
from urllib.parse import urlsplit

from . import six
from .intelligence import Intelligence, ModelClient
from .store import Store
from .knowledge import Knowledge

# Bound expensive graph construction across groups on the pilot service.
ranking = threading.BoundedSemaphore(2)


class Changed(Exception):
    pass


def publications(source):
    with source.connect() as db:
        return {r["id"]: dict(r) for r in db.execute("""
            SELECT e.id, e.title, e.body, e.created_at, e.updated_at, p.revision
            FROM publications p JOIN entries e ON e.id=p.entry
            WHERE e.space='default' AND e.collection='memories'
            ORDER BY e.id""")}


class GroupSearch:
    def __init__(self, catalog, space, model):
        with closing(catalog.connect()) as db:
            row = db.execute("""SELECT p.issuer FROM browser_personal_spaces p
                JOIN spaces s ON s.id=p.space WHERE s.kind='shared' AND s.id=?""", (space,)).fetchone()
        if not row or row["issuer"] != catalog.coforge.issuer:
            raise ValueError("Expected a portal collaboration group from this issuer")
        self.source = catalog.store(space)
        self.index = Store(self.source.path.with_name("published-search.sqlite3"))
        self.engine = Intelligence(self.index, model, auto_distill=False, start_workers=False)
        self.lock = threading.Lock()
        self.pages = {}
        self.conflicts = {}
        self.page_lock = threading.Lock()

    def sync(self):
        # A single scheduler writes the projection. Never copy private origins,
        # ACLs, tags, old versions, unconfirmed notes or other Space data.
        current = publications(self.source)
        with self.lock, self.index.connect(write=True) as db:
            old = {r["id"]: dict(r) for r in db.execute("""SELECT id,title,body,created_at,updated_at,revision
                FROM entries WHERE collection='memories'""")}
            removed = [key for key in old if old[key] != current.get(key)]
            if removed:
                # Discard stale generated material when a conclusion changes.
                for row in db.execute("SELECT id FROM entries WHERE collection='topics'").fetchall():
                    self.index.delete_entry(db, row["id"])
                db.execute("DELETE FROM suppressed_crystals")
                for key in removed:
                    self.index.delete_entry(db, key)
            for key, item in current.items():
                if old.get(key) == item:
                    continue
                db.execute("""INSERT INTO entries(id,title,body,created_at,updated_at,revision,
                    collection,space,source,kind) VALUES (:id,:title,:body,:created_at,:updated_at,:revision,
                    'memories','default','publication','fact')""", item)
                self.index.index(db, key, item["title"], item["body"], [], replace=False)

    def tick(self):
        self.sync()
        try:
            self.engine.index_pending(publications_only=True)
        finally:
            # A temporary embedding outage must not suspend knowledge analysis.
            self.engine.knowledge_pending()
            self.engine.background.schedule()
            self.engine.background.run_pending()
            # Build references once per background pass, only on the publication projection.
            knowledge = Knowledge(self.index)
            with self.index.connect() as db:
                db.execute("BEGIN")
                items, *_, claims = knowledge.read("default", active_only=True, connection=db)
                pairs = knowledge.conflicts("default", items, claims, connection=db)
                references = {}
                for pair in pairs:
                    if pair["resolution"] != "open":
                        continue
                    a, b = [(key, items[key]["revision"]) for key in
                            (pair["older"]["id"], pair["newer"]["id"])]
                    references.setdefault(a, set()).add(b)
                    references.setdefault(b, set()).add(a)
            self.conflicts = references

    def progress(self):
        with self.index.connect() as db:
            row = db.execute("""SELECT count(*) AS published,count(c.entry) AS indexed,
                count(k.entry) AS analyzed, (SELECT count(*) FROM project_briefs) AS briefs,
                (SELECT count(*) FROM topic_reviews) AS topics
                FROM entries e LEFT JOIN embedding_cache c ON c.entry=e.id AND c.stamp=e.updated_at
                AND c.model=? LEFT JOIN knowledge_profiles k ON k.entry=e.id AND k.stamp=e.updated_at
                WHERE e.collection='memories'""", (self.engine.model.index_key,)).fetchone()
            return dict(row)

    def page(self, text, limit, offset, reader):
        # The public API uses integer offsets. Retain only ordered IDs and
        # status for the latest first page per reader/query, never bearer tokens.
        key = sha256(json.dumps([reader, text]).encode()).digest()
        current = publications(self.source)
        stamp = sha256(json.dumps(current).encode()).digest()
        if offset:
            with self.page_lock:
                saved = self.pages.get(key)
            if not saved or saved[0] < monotonic() or saved[1] != stamp:
                raise Changed()
            _, _, ids, info = saved
        else:
            rows, info = self.search(text, 10, 0)
            if current != publications(self.source):
                raise Changed()
            ids = None if rows is None else [r["id"] for r in rows]
            with self.page_lock:
                self.pages.pop(key, None)
                if len(self.pages) >= 128:
                    del self.pages[next(iter(self.pages))]
                self.pages[key] = (monotonic() + 300, stamp, ids, info)
        if ids is None:
            return None, info
        end = offset + limit
        return [current[key] for key in ids[offset:end]], {**info, "next_offset": end if len(ids) > end else None}

    def search(self, text, limit, offset):
        if not ranking.acquire(blocking=False):
            return None, {"fallback": "busy"}
        try:
            with self.lock:
                snapshot = publications(self.source)
                with self.index.connect() as db:
                    indexed = {r["id"]: dict(r) for r in db.execute("""SELECT id,title,body,created_at,
                        updated_at,revision FROM entries WHERE collection='memories'""")}
                progress = self.progress()
                if snapshot != indexed or progress["indexed"] != len(snapshot):
                    return None, {"fallback": "index_incomplete"}
                result, _ = self.engine.deep_search("default", "memories", text, "publication",
                                                     limit, offset, mode="ces", documents=True)
                if publications(self.source) != snapshot:
                    raise Changed()
                if result["mode"] != "ces":
                    return None, {"fallback": result.get("fallback", "six_unavailable")}
                info = {k: result[k] for k in ("mode", "selection", "signal_counts", "next_offset")}
                if info["selection"] == "insufficient":
                    info["mode"] = "deep6"
                info.update(background=progress, selection_basis="query_terms")
                return [snapshot[item["id"]] for item in result["items"]], info
        except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
            return None, {"fallback": "search_unavailable"}
        finally:
            ranking.release()


def configure(catalog, file):
    try:
        config = json.loads(file.read_text())
        spaces = config["groups"]
        if not isinstance(spaces, list) or not spaces or not all(isinstance(s, str) for s in spaces):
            raise ValueError
        settings = config["models"]
        if not all(isinstance(value, str) for value in settings.values()):
            raise ValueError
        model = ModelClient(settings)
        if not all(model.configured().values()):
            raise ValueError
        for url in (model.url, model.embed_url):
            endpoint = urlsplit(url)
            if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username is not None
                    or endpoint.query or endpoint.fragment):
                raise ValueError
        if model.url != model.embed_url and "LEDGER_EMBED_KEY" not in settings:
            raise ValueError
        six.tokenizer()
        return {space: GroupSearch(catalog, space, model) for space in spaces}
    except (AttributeError, KeyError, ValueError, TypeError, OSError, ImportError):
        raise SystemExit("Invalid hosted search configuration, group or dependency") from None


def serve(groups, stop):
    while not stop.is_set():
        for group in groups.values():
            if stop.is_set():
                return
            try:
                group.tick()
            except (ValueError, TypeError, KeyError, OSError, sqlite3.Error):
                logging.warning("Hosted group indexing or analysis failed. Will retry.")
        stop.wait(5)
