"""Offline, full-snapshot conversion. Never update an existing destination."""
import argparse
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

import psycopg
from psycopg import sql

from . import agent_invites, documents, dm_grants, pg_schema as layout
from .browser_spaces import DEFAULT_SCHEMA, WRITER_SCHEMA
from .publications import REFERENCE_SCHEMA
from .postgres import read_config
from .scoped import SpaceCatalog
from .store import Store


class Mismatch(Exception):
    """Messages must never include row values or connection details."""


def tables(ddl):
    return re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", ddl)


CATALOG = tables(layout.CATALOG_DDL)
SPACE = tables(layout.SPACE_DDL)
# These tables are initialized lazily on the first open of a new SQLite space.
DOCUMENTS = set(tables(documents.SCHEMA))
ADDITIVE = DOCUMENTS | set(tables(REFERENCE_SCHEMA))
LAZY = ADDITIVE | {"publications", "team_mirror", "team_mirror_receipts"}
FTS = {"entry_fts", "entry_fts_config", "entry_fts_data", "entry_fts_idx",
       "entry_fts_content", "entry_fts_docsize"}


def fingerprint(rows):
    # Independent of row order, includes duplicates and SQL NULLs.
    hashes = sorted(sha256(json.dumps(tuple(row), ensure_ascii=False, allow_nan=False,
                                      separators=(",", ":")).encode()).digest() for row in rows)
    return len(hashes), sha256(b"".join(hashes)).hexdigest()


@contextmanager
def source(path):
    # Use a stopped copy including its WAL. Do not use immutable=1, which skips WAL.
    if not path.is_file() or path.is_symlink():
        raise Mismatch("Missing SQLite file or unexpected symlink")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute(
                "PRAGMA foreign_key_check").fetchone():
            raise Mismatch("SQLite integrity or foreign key check failed")
        yield db


def names(pg):
    return {row[0] for row in pg.execute(
        "SELECT nspname FROM pg_namespace WHERE nspname='mars_catalog' OR nspname LIKE 'mars\\_s\\_%'")}


def compare(pg, local, schema, *, load=False, export=False):
    layout.select_schema(pg, schema)
    catalog = schema == layout.CATALOG
    expected = CATALOG if catalog else SPACE
    present = {row[0] for row in local.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    optional = ({"browser_agent_invites", "browser_personal_defaults", "browser_dm_grants",
                 "browser_dm_notes", "publication_writer_epochs"} if catalog else LAZY)
    if present - set(expected) - (set() if catalog else FTS) or set(expected) - present - optional:
        raise Mismatch("Unsupported SQLite tables or missing required tables")
    remote = {row[0] for row in pg.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname=%s", (schema,))}
    # Only known additive tables can be absent before offline upgrade.
    missing = (optional if catalog else ADDITIVE) - remote
    for table in missing:
        if table in present and local.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            label = "invitation" if table == "browser_agent_invites" else table
            raise Mismatch("Cannot reconcile " + label + " rows with legacy PostgreSQL")
    remote.update(missing)
    if remote != set(expected) | ({"schema_version"} if catalog else set()):
        raise Mismatch("Unsupported PostgreSQL schema")
    if export:
        local.execute("PRAGMA defer_foreign_keys=ON")
        if not catalog:
            local.execute("DELETE FROM spaces")  # Empty destination has a default row.
    report = {}
    for table in expected:
        if table in missing:
            report[table] = fingerprint(())
            continue
        # Table names come exclusively from the bundled DDL. Columns are
        # selected in PostgreSQL order so older SQLite ALTERs don't affect hashes.
        query = sql.SQL("SELECT * FROM {}").format(sql.Identifier(table))
        fields = [col.name for col in pg.execute(query + sql.SQL(" LIMIT 0")).description]
        if table in present:
            if {r[1] for r in local.execute(f'PRAGMA table_info("{table}")')} != set(fields):
                raise Mismatch("Column mismatch in " + table)
            select = "SELECT " + ",".join('"' + col + '"' for col in fields) + " FROM " + table
            if load:
                with pg.cursor() as cur, cur.copy(sql.SQL("COPY {} FROM STDIN").format(sql.Identifier(table))) as copy:
                    for row in local.execute(select):
                        copy.write_row(row)
            if export:
                # SQLite scan triggers fire while entries and profiles are loaded.
                if table == "background_scans":
                    local.execute("DELETE FROM background_scans")
                marks = ",".join("?" for _ in fields)
                local.executemany(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({marks})", pg.execute(query))
            left = fingerprint(local.execute(select))
        else:
            left = fingerprint(())
        right = fingerprint(pg.execute(query))
        if left != right:
            raise Mismatch("Data mismatch in " + table)
        report[table] = left
    if export and not catalog:
        for entry, title, body, tags, kind in local.execute(
                "SELECT id,title,body,tags,collection FROM entries WHERE collection!='withdrawn'"):
            if kind == "threads":
                body = "\n".join(m["text"] for m in Store.messages(local, entry))
            Store.index(local, entry, title, body, json.loads(tags), replace=False)
    return report


def inventory(pg, directory, load=False):
    root = directory / "scoped"
    if root.is_symlink():
        raise Mismatch("Unexpected catalog symlink")
    with source(root / "catalog.sqlite3") as db:
        report = {"catalog": compare(pg, db, layout.CATALOG, load=load)}
        spaces = [r[0] for r in db.execute("SELECT id FROM spaces ORDER BY id")]
    if {p.parent.name for p in root.glob("*/memories.sqlite3")} != set(spaces):
        raise Mismatch("Space inventory mismatch")
    if load:
        pg.execute("""SELECT setval(pg_get_serial_sequence('mars_catalog.published_client_events','id'),
            coalesce(max(id),1),count(*)>0) FROM mars_catalog.published_client_events""")
    for space in spaces:
        schema = layout.schema(space)
        if (root / space).is_symlink():
            raise Mismatch("Unexpected space symlink")
        if load:
            layout.create(pg, schema)
        with source(root / space / "memories.sqlite3") as db:
            report[space] = compare(pg, db, schema, load=load)
    if names(pg) != {layout.CATALOG, *map(layout.schema, spaces)}:
        raise Mismatch("Unexpected PostgreSQL space inventory")
    return report


def restore(pg, directory):
    catalog = SpaceCatalog(directory)
    with closing(catalog.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        compare(pg, db, layout.CATALOG, export=True)
        spaces = [r[0] for r in db.execute("SELECT id FROM spaces ORDER BY id")]
    for space in spaces:
        schema = layout.schema(space)
        catalog.initialize_space(None, space)
        with catalog.store(space).connect(write=True) as db:
            compare(pg, db, schema, export=True)
    return inventory(pg, directory)


def migrate(dsn, action, directory):
    with psycopg.connect(dsn, connect_timeout=5, prepare_threshold=None) as pg:
        pg.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        pg.execute("SET LOCAL search_path TO pg_catalog")
        if not pg.execute("SELECT pg_try_advisory_xact_lock(%s)", (layout.MAINTENANCE,)).fetchone()[0]:
            raise Mismatch("Stop all hosted PostgreSQL processes before migration")
        existing = names(pg)
        if action == "init" or (action == "import" and not existing):
            if existing:
                raise Mismatch("Database already initialized")
            layout.create(pg, layout.CATALOG)
            if action == "init":
                return {}
        elif layout.CATALOG not in existing or pg.execute(
                "SELECT version FROM mars_catalog.schema_version").fetchall() != [(layout.VERSION,)]:
            raise Mismatch("Missing or unsupported catalog")
        if action in ("add-documents", "add-references"):
            spaces = pg.execute("SELECT id FROM mars_catalog.spaces").fetchall()
            schemas = {layout.schema(row[0]) for row in spaces}
            if existing != schemas | {layout.CATALOG}:
                raise Mismatch("Unexpected PostgreSQL space inventory")
            if action == "add-references":
                pg.execute("SET LOCAL search_path TO mars_catalog, pg_temp")
                pg.execute(WRITER_SCHEMA.replace(" INTEGER", " BIGINT"))
            for schema in sorted(schemas):
                pg.execute(sql.SQL("SET LOCAL search_path TO {}, pg_temp").format(sql.Identifier(schema)))
                ddl = documents.SCHEMA if action == "add-documents" else REFERENCE_SCHEMA
                pg.execute(ddl.replace(" INTEGER", " BIGINT"))
            return {}
        if action == "add-personal":
            pg.execute("SET LOCAL search_path TO mars_catalog, pg_temp")
            pg.execute(DEFAULT_SCHEMA + dm_grants.SCHEMA.replace(" INTEGER", " BIGINT"))
            return {}
        if action == "add-invites":
            pg.execute("SET LOCAL search_path TO mars_catalog, pg_temp")
            pg.execute(agent_invites.SCHEMA.replace(" INTEGER", " BIGINT"))
            return {}
        if action in ("verify", "import"):
            # A retry against an initialized database is verification only.
            return inventory(pg, directory, load=not existing)
        if action != "export":
            raise Mismatch("Unknown operation")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = directory / "scoped"
        if target.exists():
            return inventory(pg, directory)
        with TemporaryDirectory(dir=directory) as scratch:
            report = restore(pg, Path(scratch))
            (Path(scratch) / "scoped").rename(target)
            return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "import", "export", "verify", "add-invites", "add-personal", "add-documents", "add-references"))
    parser.add_argument("--offline", action="store_true", required=True)
    parser.add_argument("--directory", type=Path, default=Path("/data"))
    args = parser.parse_args()
    os.umask(0o077)
    try:
        result = migrate(read_config(), args.action, args.directory)
    except Mismatch as exc:
        raise SystemExit(str(exc)) from None
    except Exception as exc:
        raise SystemExit("Migration failed: " + type(exc).__name__) from None
    print(json.dumps({"operation": args.action, "spaces": max(0, len(result)-1),
                      "sha256": sha256(json.dumps(result, sort_keys=True).encode()).hexdigest(),
                      "tables": result}, sort_keys=True))


if __name__ == "__main__":
    main()
