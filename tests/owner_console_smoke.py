"""Exercise the local owner UI on disposable directories only."""
from contextlib import redirect_stdout
from io import StringIO
import json
from unittest import main
from unittest.mock import patch
from uuid import uuid4

from private_owner_smoke import OwnerFixture, B, INSTALL, GOLD, FIELDS
from ledger.owner_console import Console
from ledger.private_records import RevisionConflict
from ledger import workspace_transfer


class OwnerConsoleTest(OwnerFixture):
    def setUp(self):
        super().setUp()
        self.path = self.root / "owner.json"
        self.cfg = dict(version=1, workspaceRoot=str(self.root), data=str(self.data),
                        binding=B, installation=INSTALL, legacy=GOLD["settings"][0])
        self.save()
        self.output = StringIO()
        self.enterContext(redirect_stdout(self.output))

    def save(self, **changes):
        self.path.write_text(json.dumps({**self.cfg, **changes}))
        self.path.chmod(0o600)

    def step(self, action):
        console = Console(self.path)
        state, actions = console.describe()
        self.assertIn(action, actions)
        return console.apply(state, action)

    def test_confirm_and_cancel(self):
        with patch("builtins.input", side_effect=["stop", "stop 7", "q"]):
            Console(self.path).interact()
        self.assertEqual(self.run_local("status")["revision"], 0)
        with patch("builtins.input", side_effect=["stop", "stop 0", "switch", "switch 1", "q"]):
            Console(self.path).interact()
        self.assertEqual(self.step("cancel")["backend"], "native")
        self.step("switch")
        self.step("confirm")
        self.assertNotIn("stop", self.step("started"))
        self.memory("save", key="first", revision="new", **FIELDS)
        self.step("stop")
        self.step("restore")
        self.assertEqual(self.step("cancel")["backend"], "mars")
        self.step("restore")
        native = self.step("confirm")
        self.assertEqual(native["backend"], "native")
        self.assertTrue((self.agent / native["backup"]).is_dir())
        self.assertEqual(native["manifest"]["count"], 1)
        self.step("switch")
        self.step("confirm")
        self.assertEqual(self.memory("get", key="first")["entries"][0]["content"], FIELDS["content"])
        self.assertNotIn(FIELDS["content"], self.output.getvalue())

    def test_partial_restore_only_resume(self):
        self.activate()
        self.memory("save", key="first", revision="new", **FIELDS)
        self.step("restore")
        move = workspace_transfer.move

        def fail(src, dst):
            move(src, dst)
            raise InterruptedError

        with patch.object(workspace_transfer, "move", fail), self.assertRaises(InterruptedError):
            self.step("confirm")
        self.assertEqual(Console(self.path).describe()[1], ["confirm"])
        self.assertEqual(self.step("confirm")["backend"], "native")

    def test_old_receipt_and_preparation(self):
        self.activate()
        console = Console(self.path)
        old, _ = console.describe()
        self.step("started")
        self.step("stop")
        with self.assertRaises(RevisionConflict):
            console.apply(old, "restore")
        with patch("ledger.private_owner.prepare", side_effect=OSError), self.assertRaises(OSError):
            self.step("restore")
        self.assertEqual(Console(self.path).describe()[0]["backend"], "preparing")
        self.assertEqual(self.step("confirm")["backend"], "rollback")
        self.step("cancel")

    def test_invalid_profile_or_changed_binding(self):
        console = Console(self.path)
        old, _ = console.describe()
        for field in ("workspace", "agent"):
            self.save(binding={**B, field: str(uuid4())})
            with self.assertRaises(RevisionConflict):
                console.apply(old, "stop")
        self.assertEqual(self.run_local("status")["revision"], 0)
        for legacy in [None, {}, *GOLD["settings"][1:]]:
            self.save(legacy=legacy)
            with self.assertRaises(PermissionError):
                Console(self.path)
        self.save()
        self.path.chmod(0o644)
        with self.assertRaises(PermissionError):
            Console(self.path)
        self.activate()
        self.save(installation=str(uuid4()))
        with self.assertRaises(PermissionError):
            Console(self.path).describe()


if __name__ == "__main__":
    main()
