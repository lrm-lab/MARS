"""Six-way retrieval with temporary local stores and deterministic model output."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import basic_deep_smoke as base
from ledger import fusion, six, deep

try:
    six.tokenizer()
    installed = True
except ImportError:
    installed = False


class Six(unittest.TestCase):
    setUp = base.BasicDeep.setUp
    save = base.BasicDeep.save
    search = base.BasicDeep.search

    def test_optional(self):
        self.save("施工安排")
        with patch.object(six, "tokenizer", side_effect=ImportError) as cut:
            self.search(mode="basic")
            expected = self.search()
            cut.assert_not_called()
            result = self.search(mode="deep6")
            self.assertTrue(result.pop("six_unavailable"))
            self.assertEqual(result, expected)
            answer = self.engine.ask("default", "施工安排", "deep6")
            self.assertEqual(answer["mode"], "deep")
            self.assertTrue(answer["six_unavailable"])
            self.model.ready = False
            self.assertEqual(self.search(mode="deep6")["fallback"], "no_chat")

    def test_interleaved_chats(self):
        rows = [(i, i, s) for i, s in enumerate(["交接", "无关", "同意", "备忘"])]
        tags = {s:[(s,"n")] for _,_,s in rows}
        lanes = fusion.signals(rows,"交接",tags,[],[],conversations=["A","B","A",None])
        self.assertEqual(lanes["graph"], [2])

    @unittest.skipUnless(installed, "requires requirements-deep6.txt")
    def test_scope_page_and_six_votes(self):
        ids = [self.save(f"北京项目 {n} 项目", tags=["channel:A", "actor:a",
                    f"sent:2026-06-01T00:{n:02d}:00Z"]) for n in range(14)]
        for fields in [{"space":"private"}, {"source":"mirror"}, {"collection":"library"}]:
            self.save("北京项目 SECRET", **fields)
        for _ in range(110):
            self.save("文档")
        with patch.object(self.model, "configured", return_value={"semantic":True, "chat":True}), \
             patch.object(self.model, "embed", create=True, return_value=[[1]]), \
             patch.object(self.engine, "semantic_matches",
                          return_value=[(1,{**self.store.get(ids[0]), "excerpt":"北京项目 项目"})]):
            r = self.engine.search("default","memories","北京项目","chat",3,0,"deep6")
        self.assertEqual(r["mode"], "deep6")
        self.assertEqual(r["next_offset"],3)
        self.assertEqual(len(r["items"]),3)
        self.assertEqual(set(r["signal_counts"]),set(fusion.WEIGHTS))
        self.assertTrue(all(r["signal_counts"].values()),r["signal_counts"])
        rows = self.model.calls[-1][1]["rows"]
        self.assertEqual(len(rows),14)
        self.assertNotIn("SECRET",str(rows))
        self.assertEqual(rows[10][2],r["items"][0]["excerpt"])
        self.model.rank = "invalid"
        self.assertEqual(self.search("北京项目", mode="deep6")["fallback"],"invalid_ranking")

    @unittest.skipUnless(installed, "requires requirements-deep6.txt")
    def test_new_candidates_and_stability(self):
        original = [self.save(f"施工安排 {n}") for n in range(30)]
        extra = self.save("北京 项目")
        with self.store.connect() as db:
            items = [self.store.unpack(row) for row in db.execute("SELECT * FROM entries")]
        hits = [{**m,"excerpt":m["body"]} for m in items if m["id"] in original]
        def run(_):
            pool, counts = six.candidates(self.store, "default", "memories", "chat",
                                          "北京项目", hits, [], hits)
            return [m["id"] for m in pool]
        with ThreadPoolExecutor(3) as workers:
            results = list(workers.map(run, range(6)))
        self.assertEqual(results, [results[0]]*6)
        self.assertIn(extra,results[0])
        self.assertEqual(len(set(results[0])),len(hits))
        with patch.object(six, "WINDOW", 1):
            self.assertEqual(len(six.history(self.store,"default","memories","chat",hits)),31)

    @unittest.skipUnless(installed, "requires requirements-deep6.txt")
    def test_evidence_and_conflict(self):
        ids = base.BasicDeep.retention(self)
        r = self.engine.ask("default","AlphaRetention","deep6")
        self.assertEqual(r["mode"],"deep6")
        self.assertEqual(r["signal_counts"]["vector"],0)
        self.assertEqual({i["id"] for i in r["sources"]},set(ids))
        ids = [self.save(f"施工安排 {n}") for n in range(14)]
        def move(prompt, payload):
            self.assertEqual(prompt,deep.RANK)
            self.store.save({"space":"private"},ids[-1])
            return "[0]"
        self.model.chat = move
        with self.assertRaisesRegex(ValueError,"Evidence changed"):
            self.search(mode="deep6")


if __name__ == "__main__":
    unittest.main()
