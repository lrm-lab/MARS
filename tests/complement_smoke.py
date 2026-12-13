"""Exercise complementary selection with actual SQL, local ranking and mock chat."""
import unittest
from unittest.mock import patch
import basic_deep_smoke as base
from six_smoke import installed
from ledger import deep, six


class Complementary(unittest.TestCase):
    setUp = base.BasicDeep.setUp
    save = base.BasicDeep.save
    search = base.BasicDeep.search

    def test_missing_dependencies_and_chat(self):
        self.save("施工安排")
        with patch.object(six, "tokenizer", side_effect=ImportError):
            for result in (self.search(mode="ces"),self.engine.ask("default","施工安排","ces")):
                self.assertEqual(result["mode"],"deep")
                self.assertTrue(result["six_unavailable"])
                self.assertNotIn("selection",result)
        self.model.ready = False
        self.assertEqual(self.search(mode="ces")["fallback"],"no_chat")

    def test_full_window_offsets(self):
        selector = six.Complement()
        chats = ["A","B","A","A","A","A","B",None]
        selector.prepare([0,5,6,7],chats,[(i,i,"doc") for i in range(8)],"q",{"doc":[],"q":[]})
        self.assertEqual(selector.turns,[0,4,1,0])
        self.assertEqual(selector.groups,["A","A","B",None])

    @unittest.skipUnless(installed, "requires requirements-deep6.txt")
    def test_real_substitution_and_pure_control(self):
        for n in range(10):
            self.save(f"北京项目 {n}", tags=["channel:g", "actor:a", f"sent:2026-01-01T00:{n:02d}:00Z"])
        extra = self.save("北京项目 审批",tags=["channel:g","actor:b","sent:2026-01-01T00:11:00Z"])
        q = "北京项目 审批"
        calls = []
        def chat(prompt, payload):
            calls.append(prompt)
            if prompt == deep.RANK:
                rows = payload["rows"]
                self.assertEqual(len(rows),11)
                return str([i for i,_,body,_ in rows if "审批" not in body])
            return "回答 [1]"
        self.model.chat = chat
        original = self.search(q, "deep6")
        result = self.search(q, "ces")
        self.assertEqual(calls,[deep.RANK, deep.RANK])
        self.assertNotIn("selection",original)
        self.assertEqual(result["selection"],"replaced")
        self.assertEqual(original["items"][:8],result["items"][:8])
        self.assertNotIn(extra,[r["id"] for r in original["items"]])
        self.assertEqual(result["items"][-1]["id"],extra)
        answer = self.engine.ask("default",q,"ces")
        self.assertEqual(answer["selection"],"replaced")
        self.assertEqual(answer["sources"][-1]["id"],extra)
        self.assertEqual(len(calls),4)

    @unittest.skipUnless(installed, "requires requirements-deep6.txt")
    def test_short_untagged_and_changed(self):
        ids = [self.save(f"施工安排 {n}") for n in range(12)]
        self.model.rank = "[0,1]"
        self.assertEqual(self.search(mode="ces")["selection"],"insufficient")
        self.model.rank = str(list(range(10)))
        self.assertEqual(self.search(mode="ces")["selection"],"no_context")
        self.model.rank = "[]"
        self.assertEqual(self.search(mode="ces")["fallback"],"invalid_ranking")
        def edit(prompt,payload):
            self.store.save({"space":"private"},ids[-1])
            return str(list(range(10)))
        self.model.chat = edit
        with self.assertRaisesRegex(ValueError,"Evidence changed"):
            self.search(mode="ces")

    def test_cross_dialogue_does_not_protect_a_removed_turn(self):
        from ledger import evidence_pack
        chosen = list(range(10))
        docs = [["start"]]*10 + [["finish"]]
        with patch.object(evidence_pack,"pack",return_value=chosen[:9]+[10]):
            for group in ("other",None):
                kept = evidence_pack.guarded(chosen,list(range(11)),docs,["start","finish"],
                                             groups=["g"]*9+[group,"g"])
                self.assertEqual(kept,chosen)


if __name__ == "__main__":
    unittest.main()
