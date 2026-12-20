"""Exercise disk and catalog consistency after failed SQLite Space creation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ledger.browser_spaces import BrowserSpaces
from ledger.scoped import CatalogConnection, SpaceCatalog, save_memory


def fixture(root, member="one"):
    cat = SpaceCatalog(root)
    return BrowserSpaces(cat, "https://issuer.test/oidc", dict(workspace_id="w", sub=member))


def fail_at(cat, table):
    with closing(cat.connect()) as db, db:
        db.execute(f"""CREATE TRIGGER fail BEFORE INSERT ON {table}
            BEGIN SELECT RAISE(ABORT,'fixture'); END""")


def inventory(cat):
    with closing(cat.connect()) as db:
        known = {row[0] for row in db.execute("SELECT id FROM spaces")}
    files = {path.parent.name for path in cat.root.glob("*/memories.sqlite3")}
    return known, files


class Creation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.viewer = fixture(self.root)
        self.cat = self.viewer.catalog

    def verify(self, ids):
        self.assertEqual(inventory(self.cat), (set(ids), set(ids)))

    def test_default_and_manual_retry(self):
        for table in ("browser_personal_defaults", "browser_personal_spaces"):
            v = fixture(self.root/table)
            fail_at(v.catalog, table)
            create = v.personal_home if table.endswith("defaults") else lambda: v.create(dict(name="Team",kind="shared"))
            with self.assertRaises(sqlite3.IntegrityError):
                create()
            self.assertEqual(inventory(v.catalog), (set(), set()))
            with closing(v.catalog.connect()) as db:
                db.execute("DROP TRIGGER fail")
            self.assertEqual(create(), create())
            self.assertEqual(len(v.list()),1)
            self.assertEqual(inventory(v.catalog), ({v.list()[0]["space"]},)*2)

    def test_existing_survives_failed_default(self):
        key = self.viewer.create(dict(name="Old"))["space"]
        row = save_memory(self.cat.store(key), dict(request_id=str(uuid4()),title="Old",body="Keep"))
        fail_at(self.cat,"browser_personal_defaults")
        with self.assertRaises(sqlite3.IntegrityError):
            self.viewer.personal_home()
        self.verify([key])
        self.assertEqual(self.cat.store(key).get(row["id"])["body"], "Keep")
        with closing(self.cat.connect()) as db:
            db.execute("DROP TRIGGER fail")
        self.assertEqual(self.viewer.personal_home()["default_space"],key)
        self.verify([key])

    def test_commit_failure_and_collision(self):
        with self.assertRaises(sqlite3.IntegrityError):
            with closing(self.cat.connect()) as db, db:
                db.execute("PRAGMA defer_foreign_keys=ON")
                self.cat.insert_space(db,"w","user","fixture")
                db.execute("INSERT INTO browser_personal_spaces VALUES ('absent','issuer','w','m','X')")
        self.verify([])
        known = uuid4()
        path = self.cat.memory_path(str(known))
        path.parent.mkdir()
        path.write_bytes(b"untouched")
        with patch("ledger.scoped.uuid.uuid4",return_value=known), self.assertRaises(FileExistsError):
            self.viewer.create(dict(name="collision"))
        self.assertEqual(path.read_bytes(), b"untouched")

    def test_success_while_failed_writer_cleans(self):
        entered, resume = Event(), Event()
        cleanup = CatalogConnection.cleanup
        def delayed(db, created):
            entered.set()
            self.assertTrue(resume.wait(5))
            cleanup(db, created)
        fail_at(self.cat,"browser_personal_defaults")
        with patch.object(CatalogConnection,"cleanup",delayed), ThreadPoolExecutor(2) as pool:
            failure = pool.submit(self.viewer.personal_home)
            try:
                self.assertTrue(entered.wait(5))
                success = self.viewer.create(dict(name="Concurrent"))["space"]
            finally:
                resume.set()
            with self.assertRaises(sqlite3.IntegrityError):
                failure.result()
        self.verify([success])
        self.assertTrue(self.cat.memory_path(success).is_file())


if __name__ == "__main__":
    unittest.main()
