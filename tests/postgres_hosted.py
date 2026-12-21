"""Run the same signed-login and published-only contracts against disposable PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from contextlib import closing, contextmanager, ExitStack
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql

import agent_invites_smoke
import delegated_dm_smoke
import group_pairing_smoke
import first_device_smoke
import coforge_access_sync_smoke as access
import coforge_identity_smoke as identity
import coforge_login_smoke as login
import hosted_dm_smoke
import hosted_search_smoke
import staging_private_smoke
import staging_qa_smoke
import documents_smoke
import document_lookup_smoke
import team_source_smoke
import published_clients_smoke
import personal_devices_smoke
import personal_write_smoke
from ledger import pg_schema
from ledger.postgres import ConnectionPool, PostgresCatalog
from ledger import delegated_dm
from scoped_smoke import exchange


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
    class PoolCase(delegated_dm_smoke.DelegatedDM):
        def test_dm_pool_concurrent(self):
            # The two inserts must hold both pool slots *before* either final status check.
            # Distinct Spaces avoid serializing on the same advisory lock.
            inserted = Barrier(2, timeout=3)
            save = delegated_dm.save_memory

            def meet(*args, **kwargs):
                item = save(*args, **kwargs)
                inserted.wait()
                return item

            def create(user):
                return exchange(self.host, delegated_dm.ENTRIES, self.token(user),
                                {"title": "probe", "body": user}, headers={"Idempotency-Key": "probe"})

            pool = self.catalog.pool
            pool.pop_stats()
            with patch.object(delegated_dm, "save_memory", meet), ThreadPoolExecutor(2) as workers:
                results = list(workers.map(create, self.users))
            codes = [code for code, _ in results]
            stats = pool.get_stats()
            print("Concurrent DM", codes, "pool", stats["pool_max"], "checkouts", stats["requests_num"],
                  "pool errors", stats.get("requests_errors", 0), flush=True)
            self.assertEqual(codes, [200, 200])
            self.assertEqual(stats["requests_num"], 4)  # Preflight + write per request.
            self.assertEqual(stats.get("requests_errors", 0), 0)
            self.assertEqual(len(self.status.calls), 4)
            for user, (_, item) in zip(self.users, results):
                self.assertEqual(item["space"], self.spaces[user])
                self.assertEqual(self.personal(user, "/"+item["id"])["body"], user)

        def test_dm_owner_changed(self):
            # Commit an independent directory change after insert, before final authorization.
            # The existing READ COMMITTED transaction must see it and discard the new note.
            space = self.spaces["alice"]
            save = delegated_dm.save_memory

            def update_owner(member):
                with closing(self.catalog.connect()) as db, db:
                    self.assertEqual(db.execute("UPDATE browser_personal_spaces SET member=? WHERE space=?",
                                                (member, space)).rowcount, 1)

            def move(*args, **kwargs):
                item = save(*args, **kwargs)
                update_owner("replacement")
                return item

            with patch.object(delegated_dm, "save_memory", move):
                self.personal(data=dict(title="private", body="cancelled"), idem="owner", expect=403)
            update_owner("alice")
            self.assertEqual(self.personal()["items"], [])
            saved = self.personal(data=dict(title="new", body="kept"), idem="owner")
            self.assertEqual(saved["version"], 1)

        def test_dm_pool_single(self):
            data = dict(title="Solo", body="First")
            first = self.personal(data=data, idem="solo")
            self.assertEqual(self.personal(data=data, idem="solo"), first)
            path = "/"+first["id"]
            self.personal(suffix=path, data=dict(action="correct", expected_version=1, reason="change", body="Second"))
            self.assertEqual(self.personal(suffix=path)["body"], "Second")
            self.assertEqual(self.catalog.pool.get_stats().get("requests_errors", 0), 0)

    def test_grant_write_one_slot(self):
        self.run_contract(hosted_dm_smoke.HostedDM("test_pair_status_withdrawn_rolls_back_and_expiry_denies"), size=1)

    def test_dm_one_slot(self):
        self.run_contract(self.PoolCase("test_dm_pool_single"), size=1)

    def test_dm_two_slots(self):
        self.run_contract(self.PoolCase("test_dm_pool_concurrent"), size=2)

    def test_dm_recheck_directory(self):
        self.run_contract(self.PoolCase("test_dm_owner_changed"), size=2)

    def test_dm_one_slot_status_denied(self):
        self.run_contract(self.PoolCase("test_dm_status_uncached_strict_and_write_rollback"), size=1)

    def test_dm_one_slot_status_timeout(self):
        self.run_contract(self.PoolCase("test_dm_status_timeout_rolls_back"), size=1)

    def test_recall_single_slot_reuse(self):
        from ledger.postgres import Session
        execute = Session.execute
        seen = []

        def observe(session, query, *args):
            result = execute(session, query, *args)
            if query == "BEGIN":
                seen.append(tuple(session.conn.execute(
                    "SELECT pg_backend_pid(), current_setting('search_path') AS path, "
                    "current_setting('transaction_isolation')").fetchone().values()))
            return result

        from ledger.task_recall import task_recall

        def observed_recall(*args):
            with patch.object(Session, "execute", observe):
                return task_recall(*args)

        with patch("ledger.task_recall.task_recall", observed_recall):
            self.run_contract(identity.IdentitySmoke("test_recall_reuse"), size=1)
        self.assertEqual(len(seen), 9)
        self.assertEqual(len({row[0] for row in seen}), 1)
        self.assertEqual({row[2] for row in seen}, {"repeatable read"})
        paths = [row[1] for row in seen]
        catalog, a, b = paths[0], paths[1], paths[4]
        self.assertIn(pg_schema.CATALOG, catalog)
        self.assertEqual(len({catalog, a, b}), 3)
        self.assertEqual(paths, [catalog, a, catalog, catalog, b, catalog, catalog, a, catalog])

    def test_recall_single_slot_search_failure(self):
        self.run_contract(identity.IdentitySmoke("test_recall_search_failure"), size=1)

    def test_recall_single_slot_acl_failure(self):
        self.run_contract(identity.IdentitySmoke("test_recall_final_acl_failure"), size=1)

    def test_recall_revocation_during_search(self):
        self.run_contract(identity.IdentitySmoke(
            "test_task_recall_is_scoped_to_signed_audience_and_current_grants"), size=2)

    def run_contract(self, case, size=None):
        with database() as dsn:
            with psycopg.connect(dsn) as conn:
                pg_schema.create(conn, pg_schema.CATALOG)
            with ExitStack() as stack:
                if size:
                    def small_pool(*args, **kwargs):
                        return ConnectionPool(*args, **dict(kwargs, min_size=size, max_size=size, timeout=0.5))
                    stack.enter_context(patch("ledger.postgres.ConnectionPool", small_pool))

                def factory(root, **kwargs):
                    return stack.enter_context(closing(PostgresCatalog(root, dsn, **kwargs)))

                if isinstance(case, staging_qa_smoke.StagingQA):
                    # The QA catalog must never share the normal service database.
                    separate = stack.enter_context(database())
                    with psycopg.connect(separate) as conn:
                        pg_schema.create(conn, pg_schema.CATALOG)
                    sources = iter((dsn, separate))

                    def qa_factory(root, **kwargs):
                        return stack.enter_context(closing(PostgresCatalog(root, next(sources), **kwargs)))

                    stack.enter_context(patch.object(staging_qa_smoke, "SpaceCatalog", qa_factory))
                for module in (login, identity, access, staging_private_smoke, team_source_smoke):
                    stack.enter_context(patch.object(module, "SpaceCatalog", factory))
                stack.callback(case.doCleanups)
                case.debug()


def add_contracts():
    # Prefix the shared suite so its names cannot replace existing contracts.
    for method in unittest.defaultTestLoader.getTestCaseNames(personal_write_smoke.Writes):
        setattr(Contracts, "test_personal_write_" + method.removeprefix("test_"),
                lambda self, name=method: self.run_contract(personal_write_smoke.Writes(name), size=2))

    for method in unittest.defaultTestLoader.getTestCaseNames(document_lookup_smoke.Evidence):
        setattr(Contracts, "test_document_lookup_" + method.removeprefix("test_"),
                lambda self, name=method: self.run_contract(document_lookup_smoke.Evidence(name)))

    for suite in (documents_smoke.Documents, first_device_smoke.FirstDevice, delegated_dm_smoke.DelegatedDM, hosted_dm_smoke.HostedDM, group_pairing_smoke.GroupPairing,
                  agent_invites_smoke.Invitations, personal_devices_smoke.PersonalDevices,
                  staging_private_smoke.Trial, staging_qa_smoke.StagingQA, login.BrowserLoginSmoke, hosted_search_smoke.HostedSearch,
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
