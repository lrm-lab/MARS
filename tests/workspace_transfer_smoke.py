"""Offline, disposable workspace. The golden bundle was exported with Computer 0.1.48."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from private_records_smoke import FIELDS, export_doc
from ledger import workspace_transfer as bridge
from ledger.coforge_transfer import prepare, workspace_operation
from ledger.private_records import RevisionConflict, PrivateRecords
from ledger.scoped import SpaceCatalog

GOLD = json.loads((Path(__file__).parent / "fixtures/computer-0.1.48.json").read_bytes())
B = GOLD["transfer"]["binding"]


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.catalog = SpaceCatalog(self.root / "mars")
        self.agent = self.root / B["workspace"] / "agents" / B["agent"]
        self.agent.mkdir(parents=True)
        self.notes = self.agent / "notes"
        self.notes.mkdir()
        (self.notes / "other.md").write_text("keep")
        (self.agent / "MEMORY.md").write_text("index")
        blocker = patch("subprocess.run", side_effect=AssertionError("unexpected subprocess"))
        blocker.start()
        self.addCleanup(blocker.stop)

    def seed(self):
        for record in GOLD["transfer"]["records"]:
            key = record["key"]
            folder = self.notes / "history" / key
            folder.mkdir(parents=True)
            for old in record["history"]:
                (folder / (old["revision"] + ".md")).write_bytes(old["document"].encode())
            (self.notes / "knowledge").mkdir(exist_ok=True)
            (self.notes / "knowledge" / (key + ".md")).write_bytes(record["current"]["document"].encode())

    def setup_restore(self):
        self.seed()
        result = prepare(self.catalog, B, None, self.root, activate=True)
        self.assertEqual(result["manifest"], GOLD["receipt"])
        self.records = self.catalog.private_records(result["space"])
        self.records.save("extra", "new", fields=FIELDS)
        epoch = self.records.freeze()["freezeId"]
        receipt = prepare(self.catalog, B, None, self.root, restore=True, freeze_id=epoch)
        self.stage = self.agent / receipt["stage"]
        self.args = dict(space=receipt["space"], stage=receipt["stage"], freeze_id=epoch,
                         digest=receipt["manifest"]["sha256"])

    def commit(self, **changes):
        return workspace_operation(self.catalog, B, self.root, **{**self.args, **changes})

    def test_empty_and_nonempty_round_trip_without_computer(self):
        for which in ("empty", "receipt"):
            with self.subTest(which=which):
                if which == "receipt":
                    self.seed()
                result = prepare(self.catalog, B, None, self.root, activate=True)
                self.assertEqual(result["manifest"], GOLD[which])
                epoch = self.catalog.private_records(result["space"]).freeze()["freezeId"]
                staged = prepare(self.catalog, B, None, self.root, restore=True, freeze_id=epoch)
                args = dict(space=result["space"], stage=staged["stage"], freeze_id=epoch,
                            digest=GOLD[which]["sha256"])
                for _ in range(2):
                    out = workspace_operation(self.catalog, B, self.root, **args)
                    self.assertEqual(out["manifest"], GOLD[which])
                self.assertEqual(prepare(self.catalog, B, None, self.root, activate=True,
                                         freeze_id=epoch)["manifest"], GOLD[which])
                self.assertEqual((self.agent / "MEMORY.md").read_text(), "index")
                self.assertEqual((self.notes / "other.md").read_text(), "keep")

    def test_golden_export_and_binding(self):
        self.seed()
        path = self.root / "bundle"
        self.assertEqual(workspace_operation(self.catalog, B, self.root, path=path), GOLD["receipt"])
        self.assertEqual(json.loads(path.read_bytes()), GOLD["transfer"])
        with self.assertRaises(FileExistsError):
            workspace_operation(self.catalog, B, self.root, path=path)
        with self.assertRaises(ValueError):
            PrivateRecords.read_transfer(path, {**B, "agent": str(uuid4())})
        with self.assertRaises(RevisionConflict):
            self.setup_for_wrong_freeze()

    def setup_for_wrong_freeze(self):
        result = prepare(self.catalog, B, None, self.root)
        self.catalog.private_records(result["space"]).freeze()
        prepare(self.catalog, B, None, self.root, restore=True, freeze_id=str(uuid4()))

    def test_resume_each_directory_rename(self):
        self.setup_restore()
        real = bridge.move
        for step in range(4):
            def interrupt(src, dst):
                real(src, dst)
                raise InterruptedError
            with patch.object(bridge, "move", interrupt), self.assertRaises(InterruptedError):
                self.commit()
            with self.assertRaises(RevisionConflict):
                prepare(self.catalog, B, None, self.root)
        self.assertEqual(self.commit(), self.commit())
        backup = self.stage / "previous"
        self.assertEqual(bridge.snapshot(backup / "knowledge", backup / "history", B)[1], GOLD["receipt"])
        self.assertEqual(bridge.live(self.agent, B)[1]["count"], 3)
        self.assertEqual(self.records.manifest(B)["freezeId"], self.args["freeze_id"])

    def test_wrong_receipts_or_changed_live_records(self):
        self.setup_restore()
        for change in (dict(freeze_id=str(uuid4())), dict(digest="0"*64)):
            with self.assertRaises(RevisionConflict):
                self.commit(**change)
        with self.assertRaises(ValueError):
            workspace_operation(self.catalog, {**B, "issuer": "https://other.test/oidc"}, self.root, **self.args)
        (self.notes / "knowledge/trip.md").write_text(export_doc("trip", "changed", scope="33333333-3333-4333-8333-333333333333")["document"])
        with self.assertRaises(RevisionConflict):
            self.commit()
        self.assertFalse((self.notes / "knowledge/extra.md").exists())

    def test_tampered_stage_and_lock(self):
        self.setup_restore()
        with bridge.locked(self.agent), self.assertRaises(BlockingIOError):
            self.commit()
        next((self.stage / "notes/history/trip").iterdir()).write_text("broken")
        with self.assertRaises(ValueError):
            self.commit()
        self.assertEqual(bridge.live(self.agent, B)[1], GOLD["receipt"])

    def test_repeated_freeze_same_data(self):
        self.setup_restore()
        self.records.thaw(self.args["freeze_id"])
        with self.assertRaises(RevisionConflict):
            self.commit(freeze_id=self.records.freeze()["freezeId"])

    def test_damage_oversize_and_link(self):
        self.seed()
        path = self.root / "bad"
        with path.open("wb") as fp:
            fp.truncate(128 * 1024 ** 2 + 1)
        with self.assertRaises(ValueError):
            PrivateRecords.read_transfer(path, B)
        with patch("ledger.private_records.MAX_TRANSFER_BYTES", 50), self.assertRaises(ValueError):
            prepare(self.catalog, B, None, self.root)
        old = next((self.notes / "history/trip").iterdir())
        old.write_text("broken")
        with self.assertRaises(ValueError):
            prepare(self.catalog, B, None, self.root)
        old.unlink()
        old.symlink_to(path)
        with self.assertRaises(ValueError):
            prepare(self.catalog, B, None, self.root)


if __name__ == "__main__":
    unittest.main()
