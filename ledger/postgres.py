"""PostgreSQL backend for HostedHandler. Private workstation stores stay local."""
from contextlib import closing, contextmanager
from functools import lru_cache
import json
from pathlib import Path
import secrets

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import pg_schema as layout, revisions
from .scoped import SpaceCatalog
from .store import Store


class Row(dict):
    """The shared scoped queries use both named columns and positional scalars."""
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


def row_factory(cursor):
    make = dict_row(cursor)
    return lambda values: Row(make(values))


def statement(query):
    # Only internal, parameterized scoped queries use this small dialect adapter.
    # Bind values separately, including search terms and opaque identifiers.
    if query == "BEGIN":
        return "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"
    if query.startswith("INSERT OR IGNORE INTO"):
        query = query.replace("INSERT OR IGNORE INTO", "INSERT INTO", 1) + " ON CONFLICT DO NOTHING"
    epoch = "floor(extract(epoch from statement_timestamp()))::bigint"
    return (query.replace("unixepoch('now', '+7 days')", "(" + epoch + " + 604800)")
            .replace("unixepoch()", epoch)
            .replace("SELECT value FROM json_each(?)", "SELECT json_array_elements_text(?::json)")
            .replace("instr(m.text,d.quote)", "strpos(m.text,d.quote)")
            .replace("? IS NULL", "?::text IS NULL").replace("?", "%s"))


@contextmanager
def database_errors():
    try:
        yield
    except psycopg.Error:
        # Driver errors may include credentials, parameters or failing rows.
        raise OSError("Hosted database unavailable") from None


class Session:
    """One checkout, returned on close even for read-only catalog operations."""
    def __init__(self, pool, schema=layout.CATALOG):
        self.pool = pool
        with database_errors():
            self.conn = pool.getconn()
            try:
                layout.select_schema(self.conn, schema)
            except BaseException:
                self.close()
                raise

    def execute(self, query, args=()):
        with database_errors():
            return self.conn.execute(statement(query), args)

    @contextmanager
    def stream(self, query, args):
        with database_errors(), self.conn.cursor(name="mars_keyword") as cur:
            cur.itersize = 32
            cur.execute(statement(query), args)
            yield cur

    def executemany(self, query, args):
        with database_errors(), self.conn.cursor() as cur:
            cur.executemany(statement(query), args)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if exc_type is None:
            with database_errors():
                self.conn.commit()

    def close(self):
        try:
            with database_errors():
                self.conn.rollback()
        finally:
            self.pool.putconn(self.conn)


def lock(conn, scope):
    # A catalog ACL change and a publish confirmation lock the same group.
    # At READ COMMITTED the *next* statement sees changes by the previous holder.
    with database_errors():
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (json.dumps(scope),))


class SpaceStore(Store):
    def __init__(self, catalog, space):
        self.pool = catalog.pool
        self.schema = layout.schema(space)
        self.space = space
        # Only the optional, rebuildable published-search projection uses this directory.
        self.path = catalog.root / space / "source"

    @contextmanager
    def connect(self, write=False):
        with closing(Session(self.pool, self.schema)) as db, db:
            if write:
                lock(db.conn, self.space)
            yield db

    @staticmethod
    def index(*args, **kwargs):
        pass  # Search reads the authorized entry rows in the current snapshot.

    unindex = index

    def _search_hits(self, db, query, where, args, count, offset, relaxed, exclude_strict=False, *, recent=False):
        if not query:
            return super()._search_hits(db, query, where, args, count, offset, relaxed, exclude_strict, recent=recent)
        from .pg_search import hits
        return hits(self, db, query, where, args, count, offset, relaxed, exclude_strict)


def reserve(conn):
    # Session lock lives until this pooled connection is closed. No extra
    # connection is needed. An offline migration takes the exclusive lock.
    conn.execute("SET SESSION default_transaction_isolation TO 'read committed'")
    conn.execute("SET SESSION search_path TO pg_catalog")
    conn.execute("SELECT pg_advisory_lock_shared(%s)", (layout.MAINTENANCE,))
    conn.commit()


class PostgresCatalog(SpaceCatalog):
    def __init__(self, directory, conninfo, *, coforge=None):
        self.root = Path(directory) / "pg-search"
        self.store = lru_cache(maxsize=128)(self.store)
        self.coforge = coforge
        self.group_search = {}
        self.published_clients = False
        self.preview_key = secrets.token_bytes(32)
        self.pool = ConnectionPool(conninfo, open=False, configure=reserve, min_size=1, max_size=12, timeout=5,
                                   kwargs={"prepare_threshold": None, "row_factory": row_factory, "connect_timeout": 5,
                                           "options": "-c statement_timeout=30000 -c lock_timeout=5000"})
        try:
            self.pool.open(wait=True, timeout=8)
            self.check()
        except BaseException:
            self.close()
            raise

    def check(self):
        with closing(self.connect()) as db:
            if [r[0] for r in db.execute("SELECT version FROM schema_version")] != [layout.VERSION]:
                raise RuntimeError("Unsupported MARS database version")
            if db.execute("""
                    SELECT to_regclass('mars_catalog.publication_writer_epochs') IS NULL OR EXISTS (
                        SELECT 1 FROM spaces s WHERE NOT EXISTS (
                            SELECT 1 FROM pg_tables t WHERE t.tablename='publication_details'
                            AND t.schemaname='mars_s_' || replace(s.id,'-','')))""").fetchone()[0]:
                raise RuntimeError("Stop MARS and run offline add-references before serving")
            self.has_note_table = db.execute(
                "SELECT to_regclass('mars_catalog.browser_dm_notes') IS NOT NULL").fetchone()[0]
            self.has_dm_table = db.execute(
                "SELECT to_regclass('mars_catalog.browser_dm_grants') IS NOT NULL").fetchone()[0]
            self.has_default_table = db.execute(
                "SELECT to_regclass('mars_catalog.browser_personal_defaults') IS NOT NULL").fetchone()[0]
            self.has_invite_table = db.execute(
                "SELECT to_regclass('mars_catalog.browser_agent_invites') IS NOT NULL").fetchone()[0]

    def close(self):
        self.pool.close()

    def connect(self):
        return Session(self.pool)

    @staticmethod
    def begin_write(db, scope, *related):
        lock(db.conn, scope)
        for space in related:
            lock(db.conn, space)

    def initialize_space(self, db, space):
        with database_errors():
            layout.create(db.conn, layout.schema(space))
            layout.select_schema(db.conn, layout.schema(space))
            db.execute("INSERT INTO spaces(id,name) VALUES ('default','个人空间')")
            layout.select_schema(db.conn, layout.CATALOG)

    def store(self, space):
        return SpaceStore(self, space)

    @contextmanager
    def catalog_view(self, space, records=None):
        if records is None:
            with closing(self.connect()) as db:
                yield db
            return
        # Mirror locked_records in reverse. Never wait for a second pool slot
        # while holding the Space lock. An exception aborts the outer transaction.
        with database_errors():
            layout.select_schema(records.conn, layout.CATALOG)
        yield records
        with database_errors():
            layout.select_schema(records.conn, layout.schema(space))

    def dm_commit_view(self, space, records, locks):
        # The grant advisory lock lasts through the same transaction's commit.
        return self.catalog_view(space, records)

    @contextmanager
    def locked_records(self, acl, space):
        # Reuse the ACL transaction instead of waiting for a second pool slot.
        lock(acl.conn, space)
        with database_errors():
            layout.select_schema(acl.conn, layout.schema(space))
        yield acl

    @contextmanager
    def publication_records(self, acl, source, target, entry):
        # Same transaction as the roster check. Prevent a private edit until
        # the public revision and its original create receipt have committed.
        original, shared = self.store(source), self.store(target)
        with database_errors():
            layout.select_schema(acl.conn, original.schema)
        record = acl.execute("SELECT * FROM entries WHERE id=? FOR SHARE", (entry,)).fetchone()
        if not record:
            raise KeyError(entry)
        version = revisions.version_number(acl, entry)
        with database_errors():
            layout.select_schema(acl.conn, shared.schema)
        yield record, shared, acl, version


def read_config(path=Path("/run/secrets/mars_postgres")):
    try:
        raw = path.read_text().strip()
        params = psycopg.conninfo.conninfo_to_dict(raw)
        if not all(params.get(k) for k in ("host", "dbname", "user")):
            raise ValueError
        return raw
    except (psycopg.Error, OSError, ValueError):
        raise SystemExit("Invalid or missing PostgreSQL configuration") from None


def health_check():
    try:
        with psycopg.connect(read_config(), connect_timeout=3) as db:
            versions = db.execute("SELECT version FROM mars_catalog.schema_version").fetchall()
            if versions != [(layout.VERSION,)]:
                raise SystemExit("Unsupported MARS database version")
    except psycopg.Error:
        raise SystemExit("PostgreSQL health check failed") from None
