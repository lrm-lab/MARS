"""Current recall, historical clues, conditional writes and recovery."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger import revisions
from ledger.store import Store


class RevisionTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name)
        self.store = Store(self.path / "memory.db")
        self.key = self.store.save(dict(title="客户周报", body="周一提交", pinned=True))["id"]

    def revise(self, version, body=None, **fields):
        data = dict(expected_version=version, reason="新排期", action="withdraw", **fields)
        if body:
            data.update(body=body, action="correct")
        return revisions.revise(self.store, "default", self.key, data, client="test")

    def test_lifecycle(self):
        self.assertEqual(self.store.get(self.key)["version"], 1)
        self.assertEqual(self.revise(1, "周五提交")["version"], 2)
        self.assertFalse(self.store.search(query="周一")["items"])
        self.assertEqual(self.store.context("default")["pinned"][0]["body"], "周五提交")
        hits = revisions.search_history(self.store, "default", "以前周一提交的是什么")["items"]
        self.assertEqual((hits[0]["version"], hits[0]["head_version"]), (1,2))
        self.assertEqual(revisions.read_version(self.store,"default",self.key,1)["ended_by"]["reason"], "新排期")
        self.assertEqual(revisions.read_version(self.store,"default",self.key,2)["body"], "周五提交")
        self.revise(2)
        for q in ("周五", "周一", "", "周报"):
            self.assertFalse(self.store.search(query=q)["items"])
        self.assertFalse(self.store.context("default")["pinned"])
        self.assertFalse(self.store.graph("default")["nodes"])
        with self.assertRaises(KeyError):
            self.store.get(self.key)
        clone = Store(self.path / "clone.db")
        clone.restore(self.store.export())
        self.assertEqual(len(revisions.search_history(clone,"default","周报")["items"]), 2)
        self.assertFalse(clone.search(query="周报")["items"])
        self.assertEqual(revisions.read_version(clone,"default",self.key,2)["head_state"], "withdrawn")

    def test_body_page_boundaries_and_shortening(self):
        from ledger.mcp_rpc import body_page
        body = "长" * 12000
        self.assertEqual(body_page({"body": body}), {"body": body, "body_length": 12000})
        self.revise(1, body + "附录")
        for size in (None, False, -1, 0, "12002", 12000):
            with self.assertRaises(ValueError):
                self.revise(2, body, expected_body_length=size)
        with self.assertRaises(revisions.Conflict):
            self.revise(2, body)
        with self.assertRaises(ValueError):
            self.revise(2, expected_body_length=12002)
        self.assertEqual(self.revise(2, "短版", expected_body_length=12002)["version"], 3)
        self.assertEqual(self.store.get(self.key)["body"], "短版")

    def test_space_and_source(self):
        self.store.save_space({"id":"elsewhere","name":"Elsewhere"})
        origin = self.store.save(dict(title="来源",body="证据"))["id"]
        self.revise(1,"周二提交",origin=origin)
        self.revise(2,"周三提交")
        self.assertIsNone(self.store.get(self.key)["origin"])
        self.assertEqual(revisions.read_version(self.store,"default",self.key,2)["origin"],origin)
        self.store.save(dict(space="elsewhere"),self.key)
        for space in ("elsewhere","default"):
            self.assertFalse(revisions.search_history(self.store,space,"周二")["items"])
            with self.assertRaises(KeyError):
                revisions.read_version(self.store,space,self.key,2)
        with self.assertRaises(KeyError):
            self.revise(4,"test")

    def test_concurrent(self):
        def write(text):
            try:
                return self.revise(1,text)["version"]
            except revisions.Conflict:
                return 0
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(write, ["周二", "周三"])),[0,2])
        self.assertEqual(len(self.store.versions(self.key)),1)
        self.assertRaises(ValueError, self.revise, True, "bad")
        self.assertRaises(ValueError, self.revise, 2, title="bad")


if __name__ == "__main__":
    unittest.main()
