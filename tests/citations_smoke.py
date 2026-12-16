"""Local answer citations with synthetic records and deterministic model replies."""
import unittest

import basic_deep_smoke as base
from ledger import deep


class Citations(unittest.TestCase):
    setUp = base.BasicDeep.setUp
    save = base.BasicDeep.save

    def test_final_order_including_rerank_and_fallback(self):
        for i in range(12):
            self.save(f"北京会议 {i}")

        def chat(prompt, data):
            if prompt == deep.RANK:
                return self.model.rank
            return f"周四 [{data['evidence'][-1]['id']}]"

        self.model.chat = chat
        self.model.rank = str(list(reversed(range(10))))
        for mode in ("basic", "deep", "deep6", "ces"):
            with self.subTest(mode=mode):
                result = self.engine.ask("default", "北京会议", mode)
                count = 8 if mode == "basic" else 10
                self.assertEqual(len(result["sources"]), count)
                self.assertEqual(result["answer"], f"周四 [{count}]")
        self.model.rank = "[]"
        result = self.engine.ask("default", "北京会议", "deep")
        self.assertEqual(result["fallback"], "invalid_ranking")
        self.assertEqual(result["answer"], "周四 [8]")

    def test_mixed_references_and_excluded_record(self):
        other = self.save("会议安排", space="private")
        entry = self.save("会议安排")
        self.model.answer = f"周四 [1，{entry}、99][0][-1]【{other}】［1］[备注] {entry}"
        result = self.engine.ask("default", "会议安排")
        self.assertEqual(result["answer"], f"周四 [1][1][?][?][?][?][1][备注] {entry}")
        self.assertEqual([r["id"] for r in result["sources"]], [entry])
        self.model.answer = "证据不足"
        self.assertEqual(self.engine.ask("default", "会议安排")["answer"], self.model.answer)

    def test_literal_brackets_are_preserved(self):
        self.save("部署说明保留选项 [read-only]。")
        self.model.answer = "部署时使用 [read-only] 选项。[1] [deadbeef] [x, 1] [2026-01-01]"
        self.assertEqual(self.engine.ask("default", "部署说明")["answer"], self.model.answer)

    def test_each_clause_uses_its_own_citations(self):
        ids = [self.save("编号 9，周四复核"), self.save("编号 8，周五复核")]
        hits = [{**self.store.get(key), "excerpt": self.store.get(key)["body"]} for key in ids]
        self.model.answer = "编号 8 在周四 [1]，编号 9 在周五 [2]。"
        result = self.engine.answer_from("周几复核？", hits)
        self.assertEqual(result["answer"], "编号[?] 在周四 [1]，编号[?] 在周五 [2]。")
        for text in ("编号 9 在周四 [1]，编号 8 在周五 [2]。", "编号 9、8 [1][2]", "编号 9，8 [1,2]"):
            self.model.answer = text
            self.assertEqual(self.engine.answer_from("周几复核？", hits)["answer"], text.replace("[1,2]", "[1][2]"))

    def test_two_passages_cannot_share_an_id_citation(self):
        thread = self.store.capture({"source": "pi", "native_id": "discussion", "messages": [
            {"id": "a", "role": "user", "text": "周几？"}, {"id": "b", "role": "assistant", "text": "周四"}]})
        item = self.store.get(thread["id"])
        hits = [{**item, "message_id": m["id"], "excerpt": m["text"]} for m in item["messages"]]
        self.model.answer = f"周四 [{item['id']}][2]"
        result = self.engine.answer_from("周几？", hits)
        self.assertEqual(result["answer"], "周四 [?][2]")
        self.assertEqual([r["message_id"] for r in result["sources"]], ["a", "b"])

    def test_direct_answer_discards_stale_evidence(self):
        entry = self.save("会议安排")
        hits = self.engine.keyword_search("default", "", "会议安排", "", 12, 0)["items"]

        def edit(prompt, data):
            self.store.save({"body": "已取消"}, entry)
            return f"周四 [{entry}]"

        self.model.chat = edit
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            self.engine.answer_from("会议安排", hits)

    def test_record_labels_are_not_source_positions(self):
        for i in range(12):
            self.save(f"北辰项目 北京 会议 计划 编号 {i}，周四复核第 {i} 项。", title=f"北辰项目 · 会议 {i}",
                      tags=["actor:demo", "channel:sample", f"sent:2026-01-01T12:{i:02d}:00Z"])
        question = "北辰项目 北京 会议 计划，周几复核？"
        hits = self.engine.keyword_search("default", "", question, "", 12, 0)["items"]
        self.assertEqual(len(hits), 12)
        self.model.answer = "周四。编号 1、5、9、12 的记录均如此 [1][5][9][12]。"
        result = self.engine.answer_from(question, hits)
        self.assertEqual(result["answer"], "周四。编号[?] 的记录均如此 [1][5][9][12]。")
        first = hits[0]["title"].split()[-1]
        self.model.answer = f"周四，编号 {int(first) + 1}的记录 [1]。"
        self.assertEqual(self.engine.answer_from(question, hits)["answer"], "周四，编号[?]的记录 [1]。")
        self.model.answer = f"周四，编号 {first} [1]。"
        self.assertEqual(self.engine.answer_from(question, hits)["answer"], self.model.answer)


if __name__ == "__main__":
    unittest.main()
