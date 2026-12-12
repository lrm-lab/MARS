"""Verify CoForge personal record migration without accessing real archives."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger.private_records import PrivateRecords, PrivateWriteFrozen, RevisionConflict
from ledger.store import Store

FIELDS = {"title": "例行发布 🛰️", "kind": "decision", "applicability": "测试项目",
          "source": "Decision log and signed review", "content": "Keep the test provenance."}


def export_doc(key, content, status="active", scope=None, stamp="2026-12-01T08:00:00.000Z"):
    metadata = {name: value for name, value in FIELDS.items() if name != "content"}
    metadata.update(key=key, status=status, updatedAt=stamp,
                    format="coforge-memory-v2" if scope else "coforge-memory-v1")
    if scope:
        metadata["conversationId"] = scope
    raw = "---\n" + json.dumps(metadata, ensure_ascii=False) + "\n---\n" + content + "\n"
    return {"document": raw, "revision": sha256(raw.encode()).hexdigest()}


class PrivateRecordsSmoke(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.memory = PrivateRecords(Store(self.root / "first.db"))

    def test_import_round_trip_preserves_original_bytes_scope_and_revision(self):
        conversation = str(uuid4())
        current = export_doc("launch", "Final decision.  ", "archived", conversation, "2026-12-02T08:00:00.000Z")
        earlier = export_doc("launch", "Initial decision.", scope=conversation)
        bundle = [{"key": "launch", "current": current, "history": [earlier]}]
        self.assertEqual(self.memory.import_bundle(bundle), {"count": 1})
        self.assertEqual(self.memory.import_bundle(bundle), {"count": 1})
        self.assertEqual(self.memory.export_bundle(), bundle)
        self.assertEqual(self.memory.list(), {"entries": []})
        with self.assertRaises(KeyError):
            self.memory.get("launch", revision=earlier["revision"])
        with self.assertRaises(KeyError):
            self.memory.get("launch", conversation=str(uuid4()))
        opened = self.memory.get("launch", conversation=conversation, revision=current["revision"])
        self.assertEqual(opened["path"], "notes/knowledge/launch.md")
        self.assertEqual(opened["status"], "archived")
        self.assertEqual(opened["content"], "Final decision.")
        history = self.memory.list(key="launch", conversation=conversation)
        self.assertEqual([item["revision"] for item in history["entries"]], [earlier["revision"]])
        reopened = PrivateRecords(Store(self.root / "restored.db"))
        reopened.import_bundle(self.memory.export_bundle())
        self.assertEqual(reopened.export_bundle(), bundle)

    def test_invalid_bundle_does_not_leave_partial_migration(self):
        example = {"key": "launch", "current": export_doc("launch", "Good content"), "history": []}
        mismatch = {"key": "review", "current": export_doc("review", "Good current content"),
                    "history": [export_doc("review", "Wrong conversation", scope=str(uuid4()))]}
        with self.assertRaises(ValueError):
            self.memory.import_bundle([example, mismatch])
        self.assertEqual(self.memory.export_bundle(), [])
        self.memory.import_bundle([example])
        updated = {"key": "launch", "current": export_doc("launch", "Overwriting state"), "history": []}
        with self.assertRaises(RevisionConflict):
            self.memory.import_bundle([updated])
        self.assertEqual(self.memory.export_bundle(), [example])

    def test_concurrent_updates_preserve_history_and_conversation(self):
        conversation = str(uuid4())
        current = self.memory.save("launch", "new", fields=FIELDS, conversation=conversation)

        def update(label):
            try:
                return self.memory.save("launch", current["revision"], fields={**FIELDS, "content": label},
                                        conversation=conversation)
            except RevisionConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(update, ["First update", "Second update"]))
        self.assertEqual(sum(result is not None for result in outcomes), 1)
        latest = next(result for result in outcomes if result is not None)
        with self.assertRaises(KeyError):
            self.memory.save("launch", latest["revision"], archive=True, conversation=str(uuid4()))
        archived = self.memory.save("launch", latest["revision"], archive=True, conversation=conversation)
        self.assertEqual(archived["conversationId"], conversation)
        self.assertEqual(archived["status"], "archived")
        self.assertEqual(self.memory.list(conversation=conversation)["entries"], [])
        self.assertEqual(self.memory.list(conversation=conversation, archived=True)["entries"][0], archived)
        self.assertEqual(len(self.memory.list(conversation=conversation, key="launch")["entries"]), 2)

    def test_records_from_distinct_agent_spaces_do_not_mix(self):
        other = PrivateRecords(Store(self.root / "other.db"))
        self.memory.save("launch", "new", fields=FIELDS)
        with self.assertRaises(KeyError):
            other.get("launch", inspect_all=True)
        self.assertEqual(other.export_bundle(), [])

    def test_search_can_continue_past_an_empty_scan_page_without_mixing_conversations(self):
        def record(key, content, stamp, scope=None):
            return {"key": key, "history": [], "current": export_doc(key, content, scope=scope, stamp=stamp)}

        newer = [record(f"daily-{i:04}", "Routine status", "2026-12-02T08:00:00.000Z") for i in range(1024)]
        older = [record(f"release-{i:02}", "Vesper launch threshold", "2026-12-01T08:00:00.000Z")
                 for i in range(12)]
        hidden = record("private", "Vesper launch threshold", "2026-12-01T08:00:00.000Z", str(uuid4()))
        self.memory.import_bundle([*newer, *older, hidden])

        command = {"operation": "search", "query": "vesper"}
        first = self.memory.execute(command)
        self.assertEqual(first["entries"], [])
        self.assertTrue(first["incomplete"])
        second = self.memory.execute({**command, "offset": first["nextOffset"]})
        third = self.memory.execute({**command, "offset": second["nextOffset"]})
        self.assertEqual(len(second["entries"]), 10)
        self.assertEqual([item["key"] for item in [*second["entries"], *third["entries"]]],
                         [item["key"] for item in older])
        self.assertNotIn("nextOffset", third)

    def test_transfer_file_is_bound_to_source_agent_and_never_overwrites(self):
        binding = {"issuer": "https://coforge.test/oidc", "workspace": "workspace-a", "agent": "agent-a"}
        self.memory.save("launch", "new", fields=FIELDS)
        path = self.root / "bundle.json"
        self.assertEqual(self.memory.export_file(path, binding), {"count": 1})
        original = path.read_bytes()
        with self.assertRaises(FileExistsError):
            self.memory.export_file(path, binding)
        self.assertEqual(path.read_bytes(), original)
        destination = PrivateRecords(Store(self.root / "second.db"))
        with self.assertRaises(ValueError):
            destination.import_file(path, {**binding, "agent": "agent-b"})
        self.assertEqual(destination.export_bundle(), [])
        self.assertEqual(destination.import_file(path, binding), {"count": 1})
        self.assertEqual(destination.export_bundle(), self.memory.export_bundle())

    def test_verification_detects_a_different_head_and_any_additional_destination_history(self):
        binding = {"issuer": "https://coforge.test/oidc", "workspace": "workspace-a", "agent": "agent-a"}
        created = self.memory.save("launch", "new", fields=FIELDS)
        path = self.root / "baseline.json"
        self.memory.export_file(path, binding)
        report = self.memory.verify_file(path, binding)
        self.assertEqual((report["count"], report["revisions"]), (1, 1))
        self.assertRegex(report["sha256"], "^[a-f0-9]{64}$")
        self.memory.save("launch", created["revision"], archive=True, inspect_all=True)
        with self.assertRaises(RevisionConflict):
            self.memory.verify_file(path, binding)
        destination = PrivateRecords(Store(self.root / "additional.db"))
        destination.import_file(path, binding)
        destination.save("unapproved", "new", fields=FIELDS)
        with self.assertRaises(RevisionConflict):
            destination.verify_file(path, binding)
        changed = json.loads(path.read_text())
        changed["records"][0]["current"]["document"] += "modified"
        path.write_text(json.dumps(changed))
        with self.assertRaises(ValueError):
            self.memory.verify_file(path, binding)

    def test_frozen_remote_stays_readable_and_a_stale_unfreeze_cannot_resume_writes(self):
        binding = {"issuer": "https://coforge.test/oidc", "workspace": "workspace-a", "agent": "agent-a"}
        entry = self.memory.save("release", "new", fields=FIELDS)
        before = self.memory.manifest(binding)
        hold = self.memory.freeze()["freezeId"]
        self.assertEqual(self.memory.freeze(), {"freezeId": hold})
        self.assertEqual(self.memory.manifest(binding), {**before, "freezeId": hold})
        with self.assertRaises(PrivateWriteFrozen):
            self.memory.save("release", entry["revision"], archive=True)
        with self.assertRaises(PrivateWriteFrozen):
            self.memory.import_bundle(self.memory.export_bundle())
        self.assertEqual(self.memory.get("release")["revision"], entry["revision"])
        self.assertEqual(self.memory.thaw(str(uuid4())), {"thawed": False})
        self.assertEqual(self.memory.thaw(hold), {"thawed": True})
        later_hold = self.memory.freeze()["freezeId"]
        self.assertNotEqual(hold, later_hold)
        self.assertEqual(self.memory.thaw(hold), {"thawed": False})

    def test_reimport_can_advance_a_frozen_space_only_with_full_original_history(self):
        binding = {"issuer": "https://coforge.test/oidc", "workspace": "workspace-a", "agent": "agent-a"}
        self.memory.save("release", "new", fields=FIELDS)
        original = self.memory.export_bundle()[0]
        freeze_id = self.memory.freeze()["freezeId"]
        snapshot = self.memory.manifest(binding)
        new_head = export_doc("release", "New local revision")
        path = self.root / "native.json"
        def write_bundle(history):
            candidate = {**original, "current": new_head, "history": history}
            path.write_text(json.dumps({"version": 1, "binding": binding, "records": [candidate]}))

        write_bundle([])
        with self.assertRaises(RevisionConflict):
            self.memory.import_file(path, binding, freeze_id=freeze_id)
        write_bundle([original["current"]])
        with self.assertRaises(RevisionConflict):
            self.memory.import_file(path, binding, freeze_id=str(uuid4()))
        self.assertEqual(self.memory.manifest(binding), snapshot)
        self.assertEqual(self.memory.import_file(path, binding, freeze_id=freeze_id), {"count": 1})
        self.assertEqual(self.memory.manifest(binding)["freezeId"], freeze_id)
        self.assertEqual(self.memory.get("release")["revision"], new_head["revision"])


if __name__ == "__main__":
    unittest.main()
