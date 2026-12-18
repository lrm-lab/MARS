"""Run the same signed-login and published-only contracts against disposable PostgreSQL."""
from contextlib import closing, contextmanager, ExitStack
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql

import agent_invites_smoke
import group_pairing_smoke
import coforge_access_sync_smoke as access
import coforge_identity_smoke as identity
import coforge_login_smoke as login
import hosted_search_smoke
import staging_private_smoke
import team_source_smoke
import published_clients_smoke
import personal_devices_smoke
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
            with ExitStack() as stack:
                def factory(root, **kwargs):
                    return stack.enter_context(closing(PostgresCatalog(root, dsn, **kwargs)))

                for module in (login, identity, access, staging_private_smoke, team_source_smoke):
                    stack.enter_context(patch.object(module, "SpaceCatalog", factory))
                stack.callback(case.doCleanups)
                case.debug()


def add_contracts():
    for suite in (group_pairing_smoke.GroupPairing, agent_invites_smoke.Invitations, personal_devices_smoke.PersonalDevices, staging_private_smoke.Trial, login.BrowserLoginSmoke, hosted_search_smoke.HostedSearch,
                  published_clients_smoke.PublishedClients, team_source_smoke.Choice, access.AccessSyncSmoke):
        for method in unittest.defaultTestLoader.getTestCaseNames(suite):
            setattr(Contracts, method, lambda self, cls=suite, name=method: self.run_contract(cls(name)))
    # No local Agent-private transfer or private store activation in the hosted API.
    for method in ("test_standard_hosted_dispatch_never_injects_task_recall",
                   "test_hosted_app_lists_only_authorized_spaces_and_uses_signed_identity",
                   "test_overlapping_groups_revoke_independently",
                   "test_signed_identity_and_independent_switches",
                   "test_wrong_tokens_fail_closed",
                   "test_inventory_paginates_tied_names_and_rechecks_both_grants_by_id"):
        setattr(Contracts, method, lambda self, name=method: self.run_contract(identity.IdentitySmoke(name)))


add_contracts()

if __name__ == "__main__":
    unittest.main(verbosity=2)
