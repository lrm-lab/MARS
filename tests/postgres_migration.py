"""Offline conversion, rollback, and real hosted HTTP on an isolated PG 18."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
import coforge_login_smoke as login
from postgres_hosted import database
from scoped_smoke import scoped_server, exchange, url
from deploy.hosted import HostedHandler, open_catalog
from ledger import revisions
from ledger.browser_spaces import BrowserSpaces
from ledger.coforge_app import APP_PREFIX, manifest
from ledger.pg_migrate import migrate, Mismatch
from ledger.pg_schema import MAINTENANCE
from ledger.postgres import PostgresCatalog
from ledger.publications import publish
from ledger.scoped import SpaceCatalog, save_memory


def wait_for_shutdown(dsn):
    # Pool.close() closes client sockets. PostgreSQL may still be releasing
    # the hosted sessions' shared locks. Synchronize before offline assertions
    # without changing the migrator's immediate refusal of a live database.
    with psycopg.connect(dsn, connect_timeout=5) as db:
        db.execute("SET LOCAL lock_timeout = '5s'")
        db.execute("SELECT pg_advisory_xact_lock(%s)", (MAINTENANCE,))


def owner(catalog):
    return BrowserSpaces(catalog, login.ISSUER, {"workspace_id": "workspace-a", "sub": "human-a"})


def commit(catalog, private, group, key, text):
    viewer = owner(catalog)
    draft = dict(target=group, title="北京会议", body=text)
    preview = publish(viewer, private, key, draft)
    return publish(viewer, private, key, dict(draft, confirmation=preview["confirmation"]))


class Migration(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.dsn = self.enterContext(database())

    def test_sqlite_rollback_while_another_writer_keeps_lock(self):
        import sqlite3
        from threading import Event
        from time import sleep
        from ledger.scoped import CatalogConnection
        from space_creation_smoke import fail_at, inventory
        cat = SpaceCatalog(self.root)
        viewer = owner(cat)
        entered, proceed = Event(), Event()
        cleanup = CatalogConnection.cleanup
        def overlap(db, created):
            entered.set()
            self.assertTrue(proceed.wait(10))
            cleanup(db, created)
        def write(key):
            return save_memory(cat.store(key),dict(request_id=str(uuid4()),title="Keep",body="Original"))["id"]
        original = cat.create_space("w","user","other")["space"]
        records = {original: write(original)}
        fail_at(cat,"browser_personal_defaults")
        with patch.object(CatalogConnection,"cleanup",overlap), ThreadPoolExecutor(2) as pool:
            failure = pool.submit(viewer.personal_home)
            self.assertTrue(entered.wait(10))
            with closing(cat.connect()) as other, other:
                other.execute("BEGIN IMMEDIATE")
                good = cat.insert_space(other,"w","user","concurrent")
                records[good] = write(good)
                proceed.set()
                sleep(5.2)  # Longer than SQLite's original writer timeout.
                with self.assertRaises(sqlite3.IntegrityError):
                    failure.result(timeout=2)
        def verify(expected):
            self.assertEqual(inventory(cat),(expected,expected))
            for key, note in records.items():
                self.assertEqual(cat.store(key).get(note)["body"],"Original")
            with database() as fresh:
                self.assertEqual(migrate(fresh,"import",self.root),migrate(fresh,"verify",self.root))
        verify(set(records))
        with closing(cat.connect()) as db:
            db.execute("DROP TRIGGER fail")
        with ThreadPoolExecutor(5) as pool:
            ids = set(pool.map(lambda _: viewer.personal_home()["default_space"], range(5)))
        self.assertEqual(len(ids),1)
        verify(set(records)|ids)

    def test_reference_upgrade_guards_and_recovery(self):
        from ledger import pg_schema
        migrate(self.dsn, "init", self.root)
        with closing(PostgresCatalog(self.root, self.dsn)) as pg:
            private = owner(pg).create(dict(name="Private"))["space"]
            group = owner(pg).create(dict(name="Team", kind="shared"))["space"]
            key = pg.store(private).save(dict(title="Before", body="Private"))["id"]
            entry = commit(pg, private, group, key, "Existing")["entry"]
            with self.assertRaises(Mismatch):
                migrate(self.dsn, "add-references", self.root)
        wait_for_shutdown(self.dsn)
        # A current catalog with one legacy space must also fail closed.
        with psycopg.connect(self.dsn) as db:
            pg_schema.select_schema(db, pg_schema.schema(group))
            db.execute("DROP TABLE publication_details")
        with self.assertRaisesRegex(RuntimeError, "add-references"):
            PostgresCatalog(self.root, self.dsn)
        wait_for_shutdown(self.dsn)
        with psycopg.connect(self.dsn) as db:
            db.execute("DROP TABLE mars_catalog.publication_writer_epochs")
        before = self.root / "before"
        baseline = migrate(self.dsn, "export", before)
        for _ in range(2):
            migrate(self.dsn, "add-references", self.root)
        self.assertEqual(baseline, migrate(self.dsn, "verify", before))
        with closing(PostgresCatalog(self.root, self.dsn)) as pg:
            self.assertEqual(pg.store(group).get(entry)["body"], "Existing")
            other = pg.store(private).save(dict(title="After", body="Private"))["id"]
            data = dict(target=group, title="Review", body="Published", references=[dict(entry=entry, revision=1)])
            preview = publish(owner(pg), private, other, data)
            publish(owner(pg), private, other, dict(data, confirmation=preview["confirmation"]))
        wait_for_shutdown(self.dsn)
        after = self.root / "after"
        report = migrate(self.dsn, "export", after)
        self.assertEqual(report[group]["publication_details"][0], 1)
        self.assertEqual(report, migrate(self.dsn, "verify", after))
        with database() as fresh:
            self.assertEqual(report, migrate(fresh, "import", after))

    def test_document_upgrade_and_roundtrip(self):
        from ledger import documents, personal_overview, pg_schema
        from ledger.pg_migrate import DOCUMENTS
        import sqlite3

        source = SpaceCatalog(self.root)
        space = owner(source).create(dict(name="Private"))["space"]
        key = save_memory(source.store(space), dict(request_id=str(uuid4()),title="Note",body="Fact"))["id"]
        # Exercise an existing schema without the four new relations.
        with closing(sqlite3.connect(source.memory_path(space))) as db, db:
            for table in DOCUMENTS:
                db.execute(f"DROP TABLE {table}")
        migrate(self.dsn, "import", self.root)
        with psycopg.connect(self.dsn) as db:
            pg_schema.select_schema(db, pg_schema.schema(space))
            db.execute("DROP TABLE document_citations,document_heads,document_receipts,document_versions")
        with closing(PostgresCatalog(self.root, self.dsn)) as pg:
            self.assertIsNone(personal_overview.read(owner(pg),space,"",lambda:None)["counts"]["library"])
            with self.assertRaises(Mismatch):
                migrate(self.dsn, "add-documents", self.root)
        wait_for_shutdown(self.dsn)
        for _ in range(2):
            migrate(self.dsn, "add-documents", self.root)
        with closing(PostgresCatalog(self.root, self.dsn)) as pg:
            viewer = owner(pg)
            data = dict(title="Brief",body="First\nSecond",request_id=str(uuid4()))
            receipt = documents.handle(viewer,space,None,"",data,lambda:None)
            citation = dict(action="cite",memory=key,memory_version=1,paragraph=2,
                            expected_version=1,request_id=str(uuid4()))
            documents.handle(viewer,space,receipt["id"],"",citation,lambda:None)
        wait_for_shutdown(self.dsn)
        dest = self.root/"reverse"
        report = migrate(self.dsn,"export",dest)
        again = owner(SpaceCatalog(dest))
        self.assertEqual(documents.handle(again,space,None,"",data,lambda:None), receipt)
        refs = documents.handle(again,space,None,f"memory={key}&memory_version=1",None,lambda:None)
        self.assertTrue(refs["items"][0]["available"])
        self.assertEqual(report,migrate(self.dsn,"verify",dest))

    def test_import_after_failed_sqlite_creation(self):
        import sqlite3
        from space_creation_smoke import fail_at, inventory
        for mode in ("new", "manual", "existing"):
            root = self.root/mode
            catalog = SpaceCatalog(root)
            viewer = owner(catalog)
            old = viewer.create(dict(name="Existing"))["space"] if mode == "existing" else None
            fail_at(catalog, "browser_personal_spaces" if mode == "manual" else "browser_personal_defaults")
            def create():
                if mode == "manual":
                    return viewer.create(dict(name="Group", kind="shared"))["space"]
                return viewer.personal_home()["default_space"]
            with self.assertRaises(sqlite3.IntegrityError):
                create()
            self.assertEqual(inventory(catalog), ({old} if old else set(),)*2)
            with database() as fresh:
                self.assertEqual(migrate(fresh,"import",root), migrate(fresh,"verify",root))
            with closing(catalog.connect()) as db:
                db.execute("DROP TRIGGER fail")
            key = create()
            self.assertEqual(create(), key)
            self.assertEqual(inventory(catalog), ({key},)*2)
            with database() as fresh:
                self.assertEqual(migrate(fresh,"import",root), migrate(fresh,"verify",root))

    def test_personal_upgrade_preserves_legacy_and_default(self):
        migrate(self.dsn, "init", self.root)
        with psycopg.connect(self.dsn) as db:
            db.execute("DROP TABLE mars_catalog.browser_dm_notes")
            db.execute("DROP TABLE mars_catalog.browser_dm_grants")
            db.execute("DROP TABLE mars_catalog.browser_personal_defaults")
        with closing(PostgresCatalog(self.root, self.dsn)) as pg:
            self.assertFalse(pg.has_default_table)
            space = owner(pg).create(dict(name="Previous"))["space"]
            with self.assertRaises(Mismatch):
                migrate(self.dsn, "add-personal", self.root)
        wait_for_shutdown(self.dsn)
        before = self.root / "legacy"
        report = migrate(self.dsn, "export", before)
        self.assertEqual(report, migrate(self.dsn, "verify", before))
        altered = self.root / "altered"
        migrate(self.dsn, "export", altered)
        self.assertEqual(owner(SpaceCatalog(altered)).personal_home()["default_space"], space)
        with self.assertRaisesRegex(Mismatch, "browser_personal_defaults"):
            migrate(self.dsn, "verify", altered)
        for _ in range(2):
            migrate(self.dsn, "add-personal", self.root)
        self.assertEqual(report, migrate(self.dsn, "verify", before))
        with closing(PostgresCatalog(self.root, self.dsn)) as pg:
            self.assertTrue(pg.has_default_table)
            self.assertTrue(pg.has_dm_table)
            self.assertTrue(pg.has_note_table)
            view = owner(pg).personal_home()
            self.assertEqual(view["default_space"], space)
            from ledger.dm_grants import Pair
            pair = Pair(owner(pg).owner, (("product", "a", "dm1"), ("development", "b", "dm2")), int(time())+120)
            pg.personal_accounts = {owner(pg).owner[1:]}
            def grants(catalog, action=None, **changes):
                return pair.manage(owner(catalog), space, "POST" if action else "GET", dict(action=action, **changes))
            connected = grants(pg, "confirm", revision=grants(pg)["revision"])
            from ledger import note_access
            pg.dm_pair = pair
            note = save_memory(pg.store(space), dict(title="Weekly",body="Brief",request_id=str(uuid4())))["id"]
            preview = note_access.manage(owner(pg), space, note, "GET", None)
            consent = note_access.manage(owner(pg), space, note, "POST", dict(action="allow", permission="read",
                recipient="b", version=1, revision=preview["revision"]))
            revoked = grants(pg, "revoke", agent="a", revision=connected["revision"])
        wait_for_shutdown(self.dsn)
        after = self.root / "upgraded"
        report = migrate(self.dsn, "export", after)
        restored = SpaceCatalog(after)
        self.assertEqual(owner(restored).personal_home(), view)
        restored.personal_accounts = {owner(restored).owner[1:]}
        self.assertEqual(grants(restored), revoked)
        restored.dm_pair = pair
        restored_view = note_access.manage(owner(restored), space, note, "GET", None)
        self.assertEqual(restored_view["items"], [item for item in consent["items"] if item["agent"] == "b"])
        with database() as fresh:
            self.assertEqual(report, migrate(fresh, "import", after))

    def test_invite_addition_to_existing_catalog_and_roundtrip(self):
        from ledger import agent_invites
        migrate(self.dsn, "init", self.root)
        with psycopg.connect(self.dsn) as db:
            db.execute("DROP TABLE mars_catalog.browser_agent_invites")
        with closing(PostgresCatalog(self.root, self.dsn)) as pg:
            self.assertFalse(pg.has_invite_table)
            group = owner(pg).create(dict(name="Existing", kind="shared"))["space"]
            owner(pg).grant(group, dict(kind="app_agent", member="existing", role="read"))
            source = owner(pg).create(dict(name="Private"))["space"]
            note = pg.store(source).save(dict(title="Original", body="Private"))["id"]
            entry = commit(pg, source, group, note, "Before upgrade")["entry"]
            with self.assertRaises(Mismatch):
                migrate(self.dsn, "add-invites", self.root)
        wait_for_shutdown(self.dsn)
        before = self.root / "before-upgrade"
        backup = migrate(self.dsn, "export", before)
        self.assertEqual(backup, migrate(self.dsn, "verify", before))
        old = SpaceCatalog(before)
        self.assertEqual(owner(old).members(group)[0]["member"], "existing")
        self.assertEqual(old.store(group).get(entry)["body"], "Before upgrade")
        self.assertEqual(backup["catalog"]["browser_agent_invites"][0], 0)
        # An existing target never imports new rows. Nonempty invitations cannot
        # be silently reconciled with a legacy catalog lacking the table.
        altered = self.root / "with-local-invite"
        migrate(self.dsn, "export", altered)
        actor = str(uuid4())
        agent_invites.create(owner(SpaceCatalog(altered)), group, dict(member=actor))
        for operation in ("import", "verify", "export"):
            with self.assertRaisesRegex(Mismatch, "invitation"):
                migrate(self.dsn, operation, altered)
        migrate(self.dsn, "add-invites", self.root)
        self.assertEqual(backup, migrate(self.dsn, "verify", before))
        self.assertEqual(backup, migrate(self.dsn, "export", self.root / "after-upgrade"))
        with closing(PostgresCatalog(self.root, self.dsn)) as pg:
            self.assertTrue(pg.has_invite_table)
            self.assertEqual(owner(pg).members(group)[0]["member"], "existing")
            invite = agent_invites.create(owner(pg), group, dict(member=actor))
        wait_for_shutdown(self.dsn)
        migrate(self.dsn, "add-invites", self.root)
        reverse = self.root / "with-invites"
        result = migrate(self.dsn, "export", reverse)
        self.assertEqual(result, migrate(self.dsn, "verify", reverse))
        restored = SpaceCatalog(reverse)
        self.assertEqual(agent_invites.pending(owner(restored), group), [invite])
        with database() as other:
            self.assertEqual(result, migrate(other, "import", reverse))

    def test_import_retry_reconcile_and_reverse_with_new_writes(self):
        catalog = SpaceCatalog(self.root)
        catalog.published_clients = True
        v = owner(catalog)
        a = v.create(dict(name="Private"))["space"]
        b = v.create(dict(name="Shared", kind="shared"))["space"]
        c = v.create(dict(name="Empty", kind="shared"))["space"]
        grant = dict(member="reader", role="read", kind="app_agent")
        v.grant(b, grant)
        v.grant(c, grant)
        v.grant(b, dict(member="person", role="write"))
        v.grant(b, dict(member="robot", role="read", kind="agent"))
        device = v.issue(b, dict(role="published", name="Phone"))
        original = dict(title="Private", body="Do not publish", tags=["北辰"], request_id=str(uuid4()))
        key = save_memory(catalog.store(a), original)["id"]
        entry = commit(catalog, a, b, key, "周一")["entry"]
        commit(catalog, a, b, key, "周二")
        deletion = catalog.store(a).save(dict(title="temp", body="delete"))["id"]
        other = commit(catalog, a, b, deletion, "删除前")["entry"]
        commit(catalog, a, b, deletion, "删除")
        # Inject a partial import error before commit. DDL must roll back as well.
        file = catalog.memory_path(b)
        file.rename(file.with_suffix(".missing"))
        with self.assertRaises(Mismatch):
            migrate(self.dsn, "import", self.root)
        file.with_suffix(".missing").rename(file)
        with psycopg.connect(self.dsn) as db:
            self.assertIsNone(db.execute("SELECT to_regnamespace('mars_catalog')").fetchone()[0])
        baseline = migrate(self.dsn, "import", self.root)
        self.assertEqual(baseline, migrate(self.dsn, "import", self.root))
        self.assertEqual(baseline, migrate(self.dsn, "verify", self.root))
        with closing(PostgresCatalog(self.root, self.dsn)) as pg:
            with self.assertRaises(Mismatch):
                migrate(self.dsn, "export", self.root / "live")
            self.assertEqual(save_memory(pg.store(a), original)["id"], key)
            self.assertEqual(pg.store(a).search(query="北辰")["items"][0]["id"], key)
            self.assertEqual(pg.store(b).versions(entry)[0]["snapshot"]["body"], "周一")
            self.assertEqual(commit(pg, a, b, key, "周四")["revision"], 3)
            pg.store(b).delete(other)
            pg.store(a).delete(deletion)
            owner(pg).grant(b, dict(grant, role=None))
            self.assertTrue(owner(pg).revoke(b, device["credential"])["revoked"])
            new = owner(pg).create(dict(name="After switch"))["space"]
            created = pg.store(new).save(dict(title="新记录", body="Cutover", tags=["新增"]))["id"]
            retired = pg.store(new).save(dict(title="Retired", body="Old revision"))["id"]
            revisions.revise(pg.store(new), "default", retired,
                             dict(action="withdraw", expected_version=1, reason="obsolete"), client="test")
        wait_for_shutdown(self.dsn)
        # Never overwrite changes in either direction.
        with self.assertRaises(Mismatch):
            migrate(self.dsn, "import", self.root)
        with self.assertRaises(Mismatch):
            migrate(self.dsn, "export", self.root)
        reverse = self.root / "restored"
        report = migrate(self.dsn, "export", reverse)
        self.assertEqual(report, migrate(self.dsn, "export", reverse))
        self.assertEqual(report, migrate(self.dsn, "verify", reverse))
        self.assertEqual(report[b]["versions"][0], 2)
        self.assertEqual(report[b]["publications"][0], 1)
        restored = SpaceCatalog(reverse)
        self.assertEqual(restored.store(new).search(query="新增")["items"][0]["id"], created)
        with restored.store(new).connect() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM entry_fts WHERE id=?", (retired,)).fetchone())
        self.assertEqual(revisions.read_version(restored.store(new), "default", retired, 1)["body"], "Old revision")
        self.assertEqual(restored.store(b).get(entry)["body"], "周四")
        self.assertEqual([r["snapshot"]["body"] for r in restored.store(b).versions(entry)], ["周二", "周一"])
        self.assertNotIn(grant, owner(restored).members(b))
        self.assertIn(grant, owner(restored).members(c))
        self.assertEqual(owner(restored).clients(b), [])
        with self.assertRaises(KeyError):
            restored.store(b).get(other)
        with self.assertRaises(KeyError):
            restored.store(a).get(deletion)
        self.assertEqual(save_memory(restored.store(a), original)["id"], key)
        self.assertEqual(commit(restored, a, b, key, "周五")["revision"], 4)

    def test_no_fallback_for_uninitialized_database_or_wrong_mode(self):
        with patch.dict("os.environ", MARS_MODE="hosted", MARS_STORAGE="postgres"), \
                patch("ledger.postgres.read_config", return_value=self.dsn):
            with self.assertRaises(SystemExit):
                open_catalog(self.root, None)
        with patch.dict("os.environ", MARS_MODE="registration", MARS_STORAGE="postgres"):
            with self.assertRaises(SystemExit):
                open_catalog(self.root, None)
        self.assertFalse((self.root / "scoped").exists())

    def test_keyword_boundaries_and_stable_pagination(self):
        migrate(self.dsn, "init", self.root)
        with closing(PostgresCatalog(self.root, self.dsn)) as pg:
            store = pg.store(owner(pg).create({"name": "notes"})["space"])
            keys = []
            for i in range(35):
                keys.append(store.save({"title": "ORBIT", "body": f"北京项目 {i:02}"})["id"])
            loose = store.save({"title": "ORBIT", "body": "partial 10%_?", "tags": ["试验"]})["id"]
            store.save({"title": "Background", "body": "10XA"})  # no wildcard match
            self.assertEqual([r["id"] for r in store.search(query="%_?")["items"]], [loose])
            self.assertEqual([r["id"] for r in store.search(query="验")["items"]], [loose])
            found = []
            offset = 0
            while offset is not None:
                page = store.search(query="orbit 北京项目", fill=True, limit=5, offset=offset)
                found.extend(r["id"] for r in page["items"])
                offset = page["next_offset"]
            self.assertEqual(found, list(reversed(keys)) + [loose])

    def test_hosted_api_and_concurrent_confirmations(self):
        client = login.BrowserLoginSmoke()
        self.addCleanup(client.doCleanups)
        client.setUp()
        migrate(self.dsn, "init", self.root)
        with patch.dict("os.environ", MARS_MODE="hosted", MARS_STORAGE="postgres"), \
                patch("ledger.postgres.read_config", return_value=self.dsn):
            pg = self.enterContext(closing(open_catalog(self.root, client.login.verifier)))
        self.assertFalse((self.root / "scoped").exists())
        client.endpoint = self.enterContext(scoped_server(pg, manifest(login.ORIGIN), client.login, handler=HostedHandler))
        human = client.browser("human-a")
        source = human("", {"name": "P"})["space"]
        group = human("", {"name": "G", "kind": "shared"})["space"]
        actor = str(uuid4())
        members = f"/{group}/members"
        grant = {"kind": "app_agent", "member": actor, "role": "read"}
        human(members, grant)
        app = client.app_token(actor)
        route = APP_PREFIX + "/spaces"
        self.assertEqual(exchange(client.endpoint, route, app)[1]["items"][0]["id"], group)
        self.assertEqual(exchange(client.endpoint, url(group), app)[0], 404)
        self.assertEqual(exchange(client.endpoint, f"/v1/spaces/{group}/task-recall", app, {})[0], 404)
        draft = dict(request_id=str(uuid4()), title="private", body="private")
        key = human(f"/{source}/entries", draft)["id"]
        path = f"/{source}/publications/{key}"
        proposals = []
        for body in ("北京会议 周一", "北京会议 周四"):
            data = dict(target=group, title="北辰", body=body)
            proposals.append(dict(data, confirmation=human(path, data)["confirmation"]))
        cookie, callback = client.begin()
        _, headers, _ = client.fetch(callback, cookie=cookie)
        session = headers["Set-Cookie"].split(";", 1)[0]

        def post(data):
            status, _, reply = client.fetch("/coforge/personal-spaces"+path, method="POST", cookie=session,
                origin=login.ORIGIN, workspace="workspace-a", member="human-a", data=data)
            return status, reply

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(post, proposals))
        self.assertEqual(sorted(r[0] for r in results), [200, 409])
        saved = next(r for s, r in results if s == 200)
        search = f"{route}/{group}/entries"
        item = exchange(client.endpoint, search+"?q=%E5%8C%97%E8%BE%B0", app)[1]["items"][0]
        self.assertEqual(item["citation"]["revision"], 1)
        ref = search+"/"+saved["entry"]+"?revision=1"
        self.assertEqual(exchange(client.endpoint, ref, app)[0], 200)
        human(members, dict(grant, role=None))
        self.assertEqual(exchange(client.endpoint, ref, app)[0], 403)
        human(members, dict(grant, kind="agent"))
        now = int(time())
        context = dict(purpose="inventory", version=1, requester="human-a")
        claims = dict(iss=login.ISSUER, aud=login.APP, sub=actor, client_id=login.APP, type="agent",
                      workspace_id="workspace-a", iat=now-1, exp=now+299, mars_context=json.dumps(context))
        token = login.jwt.encode(claims, client.provider.signing, algorithm="ES256",
                                 headers={"typ":"at+jwt", "kid":"fixture"})
        inventory = "/v1/agent-shared-spaces"
        self.assertEqual(exchange(client.endpoint, inventory, token)[1]["items"][0]["space"], group)
        self.assertEqual(exchange(client.endpoint, search, token)[0], 401)
        self.assertEqual(exchange(client.endpoint, search, app)[0], 403)
        human(members, dict(grant, kind="agent", role=None))
        self.assertEqual(exchange(client.endpoint, inventory, token)[1]["items"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
