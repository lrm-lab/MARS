"""Run the same signed-login and published-only contracts against disposable PostgreSQL."""
from contextlib import contextmanager
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql

import coforge_login_smoke as login
import hosted_search_smoke
import team_source_smoke
import published_clients_smoke
from ledger import pg_schema
from ledger.postgres import PostgresCatalog


@contextmanager
def database():
    # Created only by deploy/check-postgres.sh, with no TCP listener.
    socket = os.environ["MARS_TEST_SOCKET"]
    if not socket.startswith("/"):
        raise RuntimeError("Expected local socket")
    dsn = psycopg.conninfo.make_conninfo(host=socket, user="postgres", dbname="postgres", port=5432)
    with psycopg.connect(dsn, autocommit=True) as admin:
        if admin.execute("SHOW listen_addresses").fetchone()[0]:
            raise RuntimeError("Expected isolated test server")
        name = "test_" + uuid4().hex
        ident = sql.Identifier(name)
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(ident))
        try:
            admin.execute(sql.SQL("GRANT CREATE ON DATABASE {} TO mars").format(ident))
            yield psycopg.conninfo.make_conninfo(dsn, user="mars", dbname=name)
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(ident))


class Contracts(unittest.TestCase):
    def run_contract(self, case):
        with database() as dsn:
            with psycopg.connect(dsn) as conn:
                pg_schema.create(conn, pg_schema.CATALOG)
            catalogs = []

            def factory(root, **kwargs):
                catalog = PostgresCatalog(root, dsn, **kwargs)
                catalogs.append(catalog)
                return catalog

            try:
                with patch.object(login, "SpaceCatalog", factory), patch.object(team_source_smoke, "SpaceCatalog", factory):
                    case.debug()
            finally:
                for catalog in catalogs:
                    catalog.close()


for suite in (login.BrowserLoginSmoke, hosted_search_smoke.HostedSearch, published_clients_smoke.PublishedClients, team_source_smoke.Choice):
    for method in unittest.defaultTestLoader.getTestCaseNames(suite):
        setattr(Contracts, method, lambda self, cls=suite, name=method: self.run_contract(cls(name)))

del suite

if __name__ == "__main__":
    unittest.main(verbosity=2)
