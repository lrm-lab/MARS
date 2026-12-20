"""Exercise the real owner lock. No live Pi profile or source messages."""
from contextlib import ExitStack
import os
from pathlib import Path
import sys
from unittest import main
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from private_startup_smoke import OwnerFixture, setup_profile, save
from ledger import private_recall as recall
from ledger.private_owner import LocalOwner


class PiReadConcurrency(OwnerFixture):
    def setUp(self):
        super().setUp()
        self.cfg = setup_profile(self)
        self.cfg["runtime"] = {"tools": True, "revisions": True}
        self.path = self.root / "startup.json"
        save(self.path, self.cfg)
        self.enterContext(patch.dict(os.environ, MARS_PRIVATE_STARTUP=str(self.path)))
        self.session_id = str(uuid4())
        self.owner = LocalOwner(self.data, self.root, self.cfg["binding"])
        self.call("remember", title="Class", body="Wednesday")
        self.hit, = self.call("search", query="Wednesday")["items"]
        self.edit = dict(id=self.hit["id"], action="correct", reason="requested",
                         expected_version=self.hit["revision"], body="Thursday")

    def call(self, op, client="pi", **args):
        return recall.tool(client, self.session_id, str(self.root), "ledger_" + op, args)

    def hold_until_wait(self, change=lambda: None):
        held = self.enterContext(ExitStack())
        held.enter_context(self.owner.session(startup=True))

        def release(_):
            held.close()
            change()

        clock = self.enterContext(patch("ledger.private_owner.time"))
        clock.monotonic.side_effect = [0, 0, 0, 0.01, 0.01]
        clock.sleep.side_effect = release
        return clock

    def test_current_body_after_release(self):
        clock = self.hold_until_wait()
        with patch.object(recall, "samples", wraps=recall.samples) as sample:
            row = self.call("read", id=self.hit["id"])
        self.assertEqual((row["body"], row["version"]), ("Wednesday", self.hit["revision"]))
        sample.assert_called_once()
        clock.sleep.assert_called_once()

    def test_revoke_while_waiting(self):
        def disable():
            self.cfg["runtime"]["tools"] = False
            save(self.path, self.cfg)

        self.hold_until_wait(disable)
        with patch.object(recall, "samples", side_effect=AssertionError), self.assertRaises(PermissionError):
            self.call("read", id=self.hit["id"])

    def test_stop_while_waiting(self):
        self.hold_until_wait(lambda: self.op("stop", confirmedStopped=True, reason="manual"))
        with patch.object(recall, "samples", side_effect=AssertionError), self.assertRaises(PermissionError):
            self.call("search", query="Wednesday")

    def test_identity_rechecked_before_read(self):
        clock = self.hold_until_wait()
        with patch.object(LocalOwner, "identity", side_effect=[self.owner.identity(), {}]), \
                patch.object(recall, "samples", side_effect=AssertionError), self.assertRaises(PermissionError):
            self.call("read", id=self.hit["id"])
        clock.sleep.assert_called_once()

    def test_changed_record_rejects_old_id(self):
        self.hold_until_wait(lambda: self.call("revise", **self.edit))
        with self.assertRaises(KeyError):
            self.call("read", id=self.hit["id"])

    def test_deadline_even_if_released_late(self):
        clock = self.hold_until_wait()
        clock.monotonic.side_effect = [0, 0, 0.099, 0.101]
        with patch.object(recall, "samples", side_effect=AssertionError), self.assertRaises(TimeoutError):
            self.call("read", id=self.hit["id"])
        self.assertLessEqual(clock.sleep.call_args.args[0], 0.005)

    def test_no_retry_of_business_errors(self):
        with patch.object(recall, "samples", side_effect=BlockingIOError) as sample:
            with self.assertRaises(BlockingIOError):
                self.call("read", id=self.hit["id"])
            sample.assert_called_once()

    def test_other_operations_stay_nonblocking_and_write_once(self):
        create = dict(title="New", body="Separate")
        with self.owner.session(startup=True), patch("ledger.private_owner.time.sleep", side_effect=AssertionError):
            for op, args in [("remember", create), ("revise", self.edit),
                             ("read", dict(client="codex", id=self.hit["id"]))]:
                with self.assertRaises(BlockingIOError):
                    self.call(op, **args)
        self.call("remember", **create)
        changed = self.call("revise", **self.edit)
        with self.owner.session(startup=True):
            records = self.owner.bound(self.cfg["space"])
            with records.store.connect() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM private_revisions").fetchone()[0], 3)
                self.assertEqual(db.execute("SELECT count(*) FROM private_heads").fetchone()[0], 2)
        self.assertNotEqual(self.hit["revision"], changed["version"])


if __name__ == "__main__":
    main()
