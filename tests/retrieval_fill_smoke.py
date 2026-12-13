"""Exercise strict-first keyword retrieval through local and scoped entry points."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from scoped_smoke import SpaceCatalog, Store, exchange, scoped_server, url
from ledger.intelligence import Intelligence
from ledger.team_mirror import apply_event


class RetrievalFill(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = Store(self.root / "ledger.db")
        with patch.dict(os.environ, {"LEDGER_AUTO_CRYSTAL": "0"}, clear=True):
            self.engine = Intelligence(self.store, auto_distill=False)
        self.addCleanup(self.engine.stop.set)

    def test_order_across_page_boundaries_is_strict_then_unique_relaxed(self):
        self.store.save_space({"id": "other", "name": "Other"})
        for i in range(12):
            text = "amber quartz" if i < 4 else "amber" if i < 8 else "quartz"
            self.store.save({"title": str(i), "body": text, "source": "pi"})
        self.store.save({"title": "unrelated source", "body": "quartz", "source": "codex"})
        self.store.save({"title": "private", "body": "amber quartz", "source": "pi", "space": "other"})
        self.store.save({"title": "library", "body": "quartz", "source": "pi", "collection": "library"})
        criteria = ("default", "memories", "amber quartz", "pi")
        strict = self.store.search(*criteria)["items"]
        relaxed = self.store.search(*criteria, relaxed=True)["items"]
        expected = list(dict.fromkeys(item["id"] for item in strict + relaxed))
        self.assertEqual((len(strict), len(expected)), (4, 12))
        for size in (1, 3, 4, 5, 7, 50):
            for offset in range(0, len(expected) + size, size):
                page = self.engine.search(*criteria, size, offset, "keyword")
                self.assertEqual([item["id"] for item in page["items"]], expected[offset:offset + size])
                next_offset = offset + size if offset + size < len(expected) else None
                self.assertEqual(page["next_offset"], next_offset)
                for pos, item in enumerate(page["items"], offset):
                    self.assertEqual(item.get("relaxed", False), pos >= len(strict))
                if page["items"]:
                    self.assertEqual(page["relaxed"], offset + len(page["items"]) > len(strict))

    def test_later_pages_exclude_strict_rows_beyond_first_two_hundred(self):
        with self.store.connect(write=True) as db:
            for i in range(204):
                self.store.save_entry(db, {"title": str(i), "body": "amber XY" if i < 202 else "amber"})
        first = self.store.search(query="amber XY", limit=200, fill=True)
        last = self.store.search(query="amber XY", limit=200, offset=first["next_offset"], fill=True)
        self.assertEqual(first["next_offset"], 200)
        self.assertIsNone(last["next_offset"])
        self.assertEqual(len({row["id"] for row in first["items"] + last["items"]}), 204)
        self.assertEqual([row.get("relaxed", False) for row in last["items"]], [False, False, True, True])
        self.assertEqual(self.store.search(query="amber XY", offset=203, fill=True)["items"], last["items"][-1:])

    def test_short_queries_empty_results_and_hidden_duplicates(self):
        exact = self.store.save({"title": "A", "body": "amber XY"})
        hidden = self.store.save({"title": "B", "body": "amber"})
        with self.store.connect(write=True) as db:
            db.execute("INSERT INTO consolidated_memories(duplicate,canonical) VALUES (?,?)",
                       (hidden["id"], exact["id"]))
        for query in ("XY", "amber XY", "amber absent", "absent", ""):
            with self.subTest(query=query):
                page = self.engine.keyword_search("default", "memories", query, "", 1, 0)
                self.assertEqual(bool(page["items"]), query != "absent")
                self.assertEqual(page["relaxed"], query == "amber absent")
                if query and page["items"]:
                    self.assertEqual(page["items"][0]["id"], exact["id"])
                self.assertEqual(page["next_offset"], 1 if not query else None)

    def test_fusion_keeps_paging_after_first_two_hundred_keyword_hits(self):
        self.store.save_space({"id": "other", "name": "Other"})
        with self.store.connect(write=True) as db:
            ids = {self.store.save_entry(db, {"title": str(i), "body": "amber" if i else "amber quartz",
                    "tags": [] if i else ["quartz"], "source": "pi"}) for i in range(205)}
            for extra in ({"source": "codex"}, {"space": "other"}, {"collection": "library"}):
                self.store.save_entry(db, {"title": "out", "body": "amber", "source": "pi", **extra})
        criteria = ("default", "memories", "amber quartz", "pi")
        first = self.engine.search(*criteria, 200, 0, "keyword")
        self.assertTrue(any(item.get("graph_match") for item in first["items"]))
        self.assertEqual(first["next_offset"], 200)
        last = self.engine.search(*criteria, 200, 200, "keyword")
        self.assertIsNone(last["next_offset"])
        self.assertEqual(len(last["items"]), 5)
        self.assertEqual({item["id"] for item in first["items"] + last["items"]}, ids)
        self.assertEqual(self.engine.search(*criteria, 7, 198, "keyword")["items"],
                         first["items"][-2:] + last["items"])
        # A semantic hit that would otherwise be on page two must not reappear.
        promoted = last["items"][-1]
        with patch.object(self.engine.model, "configured", return_value={"semantic": True}), \
             patch.object(self.engine.model, "embed", return_value=[[.1]]), \
             patch.object(self.engine, "semantic_matches", return_value=[(1., promoted)]):
            pages = [self.engine.search(*criteria, 41, offset, "hybrid") for offset in range(0, 205, 41)]
        self.assertEqual([page["next_offset"] for page in pages], [41, 82, 123, 164, None])
        self.assertEqual({item["id"] for page in pages for item in page["items"]}, ids)

    def test_fused_pages_span_multiple_strict_and_partial_windows(self):
        with self.store.connect(write=True) as db:
            for index in range(425):
                self.store.save_entry(db, {"title": str(index), "body": "amber quartz" if index < 207 else "amber",
                                           "tags": [] if index else ["quartz"]})
        criteria = ("default", "memories", "amber quartz", "")
        rows = []
        for offset in (0, 200, 400):
            page = self.engine.search(*criteria, 200, offset, "keyword")
            rows.extend(page["items"])
            self.assertEqual(page["next_offset"], offset + 200 if offset < 400 else None)
        self.assertEqual(len({item["id"] for item in rows}), 425)
        self.assertEqual([bool(item.get("relaxed")) for item in rows], [False] * 207 + [True] * 218)
        self.assertEqual(self.engine.search(*criteria, 5, 420, "keyword")["items"], rows[-5:])
        self.assertFalse(self.engine.search(*criteria, 200, 425, "keyword")["items"])

    def test_keyword_evidence_uses_the_matching_branch(self):
        for name, texts in (("strict", ["the amber", "quartz"]), ("partial", ["the", "quartz"])):
            self.store.capture({"source": "pi", "native_id": name, "title": name, "revision": 1,
                                "messages": [{"id": str(index), "role": ("user", "assistant")[index], "text": text}
                                             for index, text in enumerate(texts)]})
        result = self.engine.search("default", "threads", "the amber quartz", "pi", 5, 0, "keyword")
        self.assertEqual([(row["title"], row["message_id"]) for row in result["items"]],
                         [("strict", "0"), ("partial", "1")])
        self.assertTrue(result["relaxed"])
        self.assertIsNone(result["next_offset"])

    def test_graph_results_keep_precedence_and_are_not_duplicated(self):
        exact = self.store.save({"title": "green quartz", "body": "production"})
        linked = self.store.save({"title": "other", "body": "green", "knowledge": {
            "entities": [{"name": "Quartz"}]}})
        extra = self.store.save({"title": "green", "body": "field"})
        page = self.engine.search("default", "memories", "green quartz", "", 5, 0, "keyword")
        self.assertEqual([row["id"] for row in page["items"]], [exact["id"], linked["id"], extra["id"]])
        self.assertIn("graph_match", page["items"][1])
        self.assertTrue(page["items"][2]["relaxed"])

    def test_semantic_passage_keeps_precedence_over_partial_keyword_evidence(self):
        thread = self.store.capture({"source": "pi", "native_id": "t", "title": "thread", "revision": 1,
                                     "messages": [{"id": "a", "role": "user", "text": "amber"},
                                                  {"id": "b", "role": "assistant", "text": "semantic passage"}]})
        semantic = {"id": thread["id"], "collection": "threads", "message_id": "b", "excerpt": "semantic passage"}
        with patch.object(self.engine.model, "configured", return_value={"semantic": True}), \
             patch.object(self.engine.model, "embed", return_value=[[.1]]), \
             patch.object(self.engine, "semantic_matches", return_value=[(1., semantic)]):
            page = self.engine.search("default", "threads", "amber quartz", "", 5, 0, "hybrid")
        self.assertEqual(len(page["items"]), 1)
        self.assertEqual(page["items"][0]["message_id"], "b")
        self.assertEqual(page["items"][0]["excerpt"], "semantic passage")
        self.assertTrue(page["relaxed"])

    def test_team_pagination_honors_lease_and_revocation_on_relaxed_page(self):
        catalog = SpaceCatalog(self.root / "scoped")
        space = catalog.create_space("work", "team", "members")["space"]
        reader = catalog.issue(space, "reader", "read")
        store = catalog.store(space)
        expected = []
        for text in ("amber quartz", "quartz", "amber quartz old", "amber old"):
            source = str(uuid4())
            event = apply_event(store, source, {"version": 1, "state": "active", "title": text,
                                                "body": text, "source_url": "https://example.test/item"})
            if "old" in text:
                with store.connect(write=True) as db:
                    db.execute("UPDATE team_mirror_receipts SET refreshed_until=0 WHERE source_id=?", (source,))
            else:
                expected.append(event["entry_id"])
        store.save({"title": "not mirrored", "body": "amber", "source": "coforge-team"})
        path = url(space, "?q=amber+quartz&limit=1&offset=")
        with scoped_server(catalog) as endpoint:
            for offset, entry in enumerate(expected):
                status, page = exchange(endpoint, path + str(offset), reader["token"])
                self.assertEqual(status, 200)
                self.assertEqual([item["id"] for item in page["items"]], [entry])
                self.assertEqual(page["next_offset"], 1 if offset == 0 else None)
                self.assertIn("provenance", page["items"][0])
                self.assertEqual(page["items"][0].get("relaxed", False), offset == 1)
            catalog.revoke(reader["credential"])
            self.assertEqual(exchange(endpoint, path + "1", reader["token"])[0], 401)


if __name__ == "__main__":
    unittest.main()
