"""Local owner state and private editing, with no platform service or credentials."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
from uuid import uuid4

from private_records_smoke import FIELDS
from ledger.private_owner import LocalOwner
from ledger.private_records import RevisionConflict
from ledger import workspace_transfer

GOLD = json.loads((Path(__file__).parent / "fixtures/computer-0.1.48.json").read_bytes())
B = GOLD["transfer"]["binding"]
INSTALL = GOLD["settings"][2]["config"]["personal"]["installationId"]


class OwnerFixture(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.data = self.root / "data"
        self.agent = self.root / B["workspace"] / "agents" / B["agent"]
        for folder in [self.data, self.agent.parent.parent, self.agent.parent, self.agent]:
            folder.mkdir(mode=0o700)

    def run_local(self, action, **fields):
        return LocalOwner(self.data, self.root, B).run({"action": action, **fields})

    def op(self, action, **changes):
        state = self.run_local("status")
        args = {k: state[k] for k in ("revision", "installation", "space", "stage", "freezeId") if k in state}
        if stop := state.get("stop"):
            args.update(stopId=stop["id"], restartEpoch=stop["epoch"])
        return self.run_local(action, **{**args, **changes})

    def activate(self):
        self.op("stop", confirmedStopped=True, reason="manual")
        self.op("switch", installation=INSTALL)
        return self.op("confirm")

    def memory(self, operation, **fields):
        return self.op("memory", command={"operation": operation, **fields})

class OwnerTest(OwnerFixture):
    def test_ownership_binding_and_revision(self):
        self.activate()
        with patch("ledger.private_owner.os.geteuid", return_value=987654), self.assertRaises(PermissionError):
            self.run_local("status")
        with self.assertRaises(PermissionError):
            LocalOwner(self.data, self.root, {**B, "issuer": "https://another.test/oidc"}).run({"action": "status"})
        with self.assertRaises(RevisionConflict):
            self.op("restore", revision=0)
        with self.assertRaises(RevisionConflict):
            self.op("restore", restartEpoch=0)
        with self.assertRaises(RevisionConflict):
            self.op("restore", stopId=str(uuid4()))
        with self.assertRaises(RevisionConflict):
            self.op("reconnect", newInstallation=str(uuid4()), space=str(uuid4()))
        new = str(uuid4())
        result = self.op("reconnect", newInstallation=new)
        self.assertEqual(result["installation"], new)
        with self.assertRaises(PermissionError):
            self.op("memory", installation=INSTALL, command={"operation": "list"})

    def test_paused_actions_and_manual_stop(self):
        with self.assertRaises(RevisionConflict):
            self.op("switch", installation=INSTALL)
        self.op("stop", confirmedStopped=True, reason="manual")
        paused = self.op("switch", installation=INSTALL)
        self.assertEqual(paused["backend"], "switching")
        with self.assertRaises(PermissionError):
            self.memory("list")
        self.assertEqual(self.op("cancel")["backend"], "native")
        self.op("switch", installation=INSTALL)
        state = self.op("confirm")
        self.assertEqual(state["stop"]["reason"], "manual")
        self.assertNotIn("stop", self.op("started", confirmedStarted=True))
        with self.assertRaises(RevisionConflict):
            self.op("restore")
        self.op("stop", confirmedStopped=True, reason="configuration")
        self.op("restore")
        with self.assertRaises(RevisionConflict):
            self.op("confirm", stage=".private-memory-restore-wrong1")
        self.assertEqual(self.op("cancel")["backend"], "mars")
        self.memory("save", key="demo", revision="new", **FIELDS)
        self.op("restore")
        native = self.op("confirm")
        self.assertEqual(native["backend"], "native")
        self.assertTrue((self.agent / "notes/knowledge/demo.md").exists())
        self.op("switch", installation=INSTALL)
        self.op("confirm")
        self.assertEqual(self.memory("get", key="demo")["entries"][0]["title"], FIELDS["title"])

    def test_cold_and_resumed_briefings_and_owner_edits(self):
        self.activate()
        one, two = str(uuid4()), str(uuid4())
        entry = self.memory("save", revision="new", key="scoped", conversationId=one,
                            **{**FIELDS, "kind": "preference", "content": "AlphaOnly"})["entries"][0]
        self.memory("save", revision=entry["revision"], key="scoped", conversationId=one,
                    **{**FIELDS, "kind": "preference", "content": "AlphaNew"})
        with self.assertRaises(RevisionConflict):
            self.memory("save", revision=entry["revision"], key="scoped", conversationId=one, **FIELDS)
        self.assertEqual(self.memory("history", key="scoped", conversationId=one)["entries"][0]["content"], "AlphaOnly")
        with self.assertRaises(KeyError):
            self.memory("get", key="scoped", conversationId=two)
        for n in range(8):
            self.memory("save", key=f"global{n}", revision="new", **FIELDS)
        self.assertEqual(self.memory("list")["nextOffset"], 5)
        self.assertEqual(len(self.memory("list", offset=5)["entries"]), 3)
        for ids in ([one], [one, one], [one, two], [two], []):
            brief = self.op("brief", conversations=ids, budget=1900)
            self.assertTrue(brief["incomplete"])
            self.assertLessEqual(len(brief["text"].encode()), 1900)
            self.assertEqual(brief["text"].count("AlphaNew"), int(set(ids) == {one}))
            self.assertNotIn("AlphaOnly", brief["text"])
        self.assertEqual(self.op("brief", conversations=[one]), self.op("brief", conversations=[one]))

    def test_failed_stage_retry_and_cancel_leave_no_stranded_freeze(self):
        self.activate()
        for retry in (False, True):
            with patch("ledger.private_owner.prepare", side_effect=OSError), self.assertRaises(OSError):
                self.op("restore")
            self.assertEqual(self.run_local("status")["backend"], "preparing")
            if retry:
                self.assertEqual(self.op("confirm")["backend"], "rollback")
            self.assertEqual(self.op("cancel")["backend"], "mars")
            self.memory("save", key="demo" + str(int(retry)), revision="new", **FIELDS)

    def test_resume_after_partial_commit(self):
        self.activate()
        self.memory("save", revision="new", key="demo", **FIELDS)
        self.op("restore")
        move = workspace_transfer.move

        def fail(src, dst):
            move(src, dst)
            raise InterruptedError
        with patch.object(workspace_transfer, "move", fail), self.assertRaises(InterruptedError):
            self.op("confirm")
        self.assertEqual(self.run_local("status")["backend"], "rollback")
        with self.assertRaises(RevisionConflict):
            self.op("cancel")
        self.assertEqual(self.op("confirm")["backend"], "native")


if __name__ == "__main__":
    main()
