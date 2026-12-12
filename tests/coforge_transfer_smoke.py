"""Same-host preparation using a simulated Computer, without touching any live Agent."""
from contextlib import closing
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from private_records_smoke import export_doc
from ledger.coforge_identity import set_modes
from ledger.private_records import RevisionConflict, transfer_manifest
from ledger.scoped import SpaceCatalog


class TransferSmoke(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.catalog = SpaceCatalog(self.root)
        self.binding = {"issuer": "https://coforge.test/oidc", "workspace": str(uuid4()), "agent": str(uuid4())}
        self.snapshot = [{"key": "pilot", "current": export_doc("pilot", "Private sample"), "history": []}]
        self.receipt = transfer_manifest(self.snapshot, self.binding)
        self.files = []

    def computer(self, argv, **kwargs):
        self.assertEqual(argv[:2], ["/opt/coforge-computer", "memory-transfer"])
        flags = dict(zip(argv[3::2], argv[4::2]))
        self.assertEqual(flags["--workspace-id"], self.binding["workspace"])
        self.assertEqual(flags["--agent-id"], self.binding["agent"])
        self.assertEqual(flags["--issuer"], self.binding["issuer"])
        self.assertEqual(flags["--workspace-root"], str(self.root))
        path = Path(flags["--file"])
        self.files.append(path)
        receipt = dict(self.receipt)
        if argv[2] == "export":
            path.write_text(json.dumps({"version": 1, "binding": self.binding, "records": self.snapshot}))
        else:
            self.assertEqual(argv[2], "stage-restore")
            self.assertEqual(json.loads(path.read_text())["records"], self.snapshot)
            receipt["stage"] = ".private-memory-restore-aBcDeF"
        return CompletedProcess(argv, 0, stdout=json.dumps(receipt).encode())

    def move(self, *, restore=False, freeze_id=None, runner=None, activate=None):
        from ledger.coforge_transfer import prepare
        with patch("ledger.coforge_transfer.subprocess.run", side_effect=runner or self.computer):
            return prepare(self.catalog, self.binding, Path("/opt/coforge-computer"), self.root,
                           restore=restore, freeze_id=freeze_id, activate=not restore if activate is None else activate)

    def test_prepare_repeat_and_restore_staging_preserve_team_and_freeze(self):
        with closing(self.catalog.connect()) as db, db:
            set_modes(db, **self.binding, team=True)
        first = self.move()
        self.assertTrue(first["personal"])
        self.assertTrue(first["team"])
        self.assertEqual(first["manifest"], self.receipt)
        self.assertEqual(first, self.move())
        self.assertNotIn("Private sample", json.dumps(first))
        records = self.catalog.private_records(first["space"])
        epoch = records.freeze()["freezeId"]
        with self.assertRaises(RevisionConflict):
            self.move(restore=True, freeze_id=str(uuid4()))
        staged = self.move(restore=True, freeze_id=epoch)
        self.assertEqual(staged["stage"], ".private-memory-restore-aBcDeF")
        self.assertEqual(records.manifest(self.binding)["freezeId"], epoch)
        self.assertTrue(all(not path.parent.exists() for path in self.files))
        self.assertEqual(self.move(freeze_id=epoch), first)

    def test_different_issuer_or_missing_freeze_never_calls_computer(self):
        self.catalog.create_space(self.binding["workspace"], "agent", self.binding["agent"],
                                  issuer="https://another.test/oidc")
        with self.assertRaises(ValueError):
            self.move()
        with self.assertRaises(ValueError):
            self.move(restore=True)
        self.assertEqual(self.files, [])

    def test_invalid_receipt_never_activates_or_discloses_contents(self):
        self.receipt["sha256"] = "a" * 64
        with self.assertRaises(ValueError):
            self.move()
        with self.assertRaises(ValueError) as caught:
            self.move(runner=lambda *a, **kw: CompletedProcess([], 1, stdout=b"Private sample"))
        self.assertNotIn("Private sample", str(caught.exception))
        self.assertTrue(all(not path.parent.exists() for path in self.files))
        with closing(self.catalog.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM coforge_agent_settings").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM spaces").fetchone()[0], 0)

    def test_divergent_destination_is_not_merged(self):
        first = self.move()
        prior = self.snapshot
        self.snapshot = [{"key": "other", "current": export_doc("other", "Unrelated"), "history": []}]
        self.receipt = transfer_manifest(self.snapshot, self.binding)
        with self.assertRaises(RevisionConflict):
            self.move()
        self.assertEqual(self.catalog.private_records(first["space"]).export_bundle(), prior)

    def test_default_copy_does_not_enable_personal_access_or_thaw(self):
        first = self.move(activate=False)
        self.assertEqual(first["manifest"], self.receipt)
        records = self.catalog.private_records(first["space"])
        epoch = records.freeze()["freezeId"]
        self.assertEqual(self.move(freeze_id=epoch, activate=False), first)
        self.assertEqual(records.manifest(self.binding)["freezeId"], epoch)
        with closing(self.catalog.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM coforge_agent_settings").fetchone()[0], 0)

    def test_changed_freeze_and_untrusted_restore_receipts_are_rejected(self):
        first = self.move()
        records = self.catalog.private_records(first["space"])
        epoch = records.freeze()["freezeId"]

        def wrong_stage(*args, **kwargs):
            result = self.computer(*args, **kwargs)
            result.stdout = json.dumps({**self.receipt, "stage": "../another-agent"}).encode()
            return result

        def changed_epoch(*args, **kwargs):
            result = self.computer(*args, **kwargs)
            records.thaw(epoch)
            records.freeze()
            return result

        with self.assertRaises(ValueError):
            self.move(restore=True, freeze_id=epoch, runner=wrong_stage)
        with self.assertRaises(RevisionConflict):
            self.move(restore=True, freeze_id=epoch, runner=changed_epoch)
        self.assertTrue(all(not path.parent.exists() for path in self.files))
