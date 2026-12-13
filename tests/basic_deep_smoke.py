"""Local retrieval and answering regressions. No network."""
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger import deep
from ledger.intelligence import Intelligence, ModelError
from ledger.store import Store


class Model:
    def __init__(self):
        self.ready = True
        self.calls = []
        self.answer = "已核验 [1]"
        self.rank = "[10,2,4,0]"

    def configured(self):
        return {"chat": self.ready, "semantic": False}

    def chat(self, prompt, payload):
        self.calls.append((prompt, payload))
        if prompt == deep.ANCHOR:
            return "[0]"
        if prompt == deep.RANK:
            if isinstance(self.rank, Exception):
                raise self.rank
            return self.rank
        return self.answer


class BasicDeep(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "ledger.db")
        self.model = Model()
        with patch.dict(os.environ, {"LEDGER_AUTO_CRYSTAL": "0"}, clear=True):
            self.engine = Intelligence(self.store, self.model, auto_distill=False)
        self.addCleanup(self.engine.stop.set)
        self.store.save_space({"id": "private", "name": "Other"})

    def save(self, body, **extra):
        return self.store.save(dict({"title": "记录", "body": body, "source": "chat"}, **extra))["id"]

    def search(self, q="施工安排", mode="deep"):
        return self.engine.search("default", "memories", q, "chat", 40, 0, mode)

    def retention(self):
        first = self.save("Redis | TTL = 10 min", title="AlphaRetention")
        second = self.save("Redis 的 TTL 改为 20 分钟。", title="BetaRetention")
        return first, second

    def test_single_conflict_hit_includes_both_citations(self):
        ids = self.retention()
        for mode in ("basic", "deep"):
            answer = self.engine.ask("default", "AlphaRetention", mode)
            self.assertEqual({s["id"] for s in answer["sources"]}, set(ids))
            self.assertEqual(self.model.calls[-1][1]["evidence"], answer["sources"])
            self.assertFalse(any("space" in s or "updated_at" in s for s in answer["sources"]))

    def test_conflict_peer_moved_before_answer_is_not_sent(self):
        _, peer = self.retention()
        result = self.engine.deep_search("default", "", "AlphaRetention", "")
        self.assertEqual(len(result[0]["items"]), 1)
        self.store.save({"space": "private"}, peer)
        with patch.object(self.engine, "deep_search", return_value=result):
            with self.assertRaisesRegex(ValueError, "Evidence changed"):
                self.engine.ask("default", "AlphaRetention", "deep")
        self.assertFalse(self.model.calls)

    def test_conflict_peer_changed_during_answer(self):
        _, peer = self.retention()

        def edit(prompt, payload):
            self.store.save({"body": "Redis | TTL = 30 min"}, peer)
            return "旧证据 [2]"

        self.model.chat = edit
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            self.engine.ask("default", "AlphaRetention", "deep")

    def test_move_during_role_check_discards_main_answer(self):
        entry = self.save("发布负责人是甲")
        calls = []

        def move(prompt, payload):
            calls.append(payload)
            if len(calls) == 2:
                self.store.save({"space": "private"}, entry)
            return "甲 [1]"

        self.model.chat = move
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            self.engine.ask("default", "发布负责人是谁", "deep")
        self.assertEqual(len(calls), 2)

    def test_later_hit_cannot_overwrite_an_earlier_version(self):
        entry = self.save("发布负责人是甲")
        first = self.store.get(entry)
        self.store.save({"body": "发布负责人是乙"}, entry)
        second = self.store.get(entry)
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            deep.ensure_current(self.store, [first, second])

    def test_failed_role_check_revalidates_before_returning_main_answer(self):
        entry = self.save("发布负责人是甲")
        calls = []

        def interrupted(prompt, payload):
            calls.append(payload)
            if len(calls) == 2:
                self.store.save({"space": "private"}, entry)
                raise TimeoutError()
            return "甲 [1]"

        self.model.chat = interrupted
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            self.engine.ask("default", "发布负责人是谁", "deep")

    def test_default_and_legacy(self):
        self.save("施工安排")
        self.assertEqual(self.search(mode="basic"), self.search(mode="hybrid"))
        self.assertEqual(self.engine.ask("default","施工安排"), self.engine.ask("default","施工安排","basic"))
        with self.assertRaises(ValueError):
            self.engine.ask("default","test","invented")

    def test_rank_and_scope(self):
        for n in range(14):
            self.save(f"施工安排 {n}")
        for more in [{"space":"private"}, {"source":"mirror"}, {"collection":"library"}]:
            self.save("施工安排 SECRET", **more)
        r = self.search()
        self.assertEqual(len(r["items"]), 10)
        self.assertIsNone(r["next_offset"])
        rows = self.model.calls[-1][1]["rows"]
        self.assertEqual(len(rows),14)
        self.assertNotIn("SECRET",json.dumps(rows))
        self.assertEqual(rows[10][2], r["items"][0]["excerpt"])
        self.assertEqual(len({i["id"] for i in r["items"]}),10)

    def test_move_during_rerank_rejects_stale_response(self):
        ids = [self.save(f"施工安排 {n}") for n in range(12)]

        def move(prompt, payload):
            self.store.save({"space":"private"},ids[-1])
            return "[0]"

        self.model.chat = move
        with self.assertRaisesRegex(ValueError,"Evidence changed"):
            self.search()

    def test_missing_model_or_malformed_reply(self):
        for n in range(11):
            self.save(f"施工安排 {n}")
        basic = self.search(mode="basic")["items"][:10]
        for output in ["[]","[true,-1,999]","invalid",ModelError("bad"),TimeoutError()]:
            self.model.rank = output
            result = self.search()
            self.assertEqual(result["mode"],"basic")
            self.assertEqual(result["items"],basic)
        self.model.ready = False
        self.assertEqual(self.search()["fallback"],"no_chat")

    def test_keyword_only_few_or_no_documents(self):
        self.assertEqual(self.engine.ask("default","施工安排","deep")["sources"],[])
        self.save("施工安排")
        self.assertEqual(self.search()["mode"],"deep")
        self.assertFalse(self.model.calls)

    def test_orders_stable_unique_local_positions(self):
        self.assertEqual(deep.positions('[true,"2",2,3,0,99,-1]', 3),[2,0])
        self.assertEqual(deep.positions('[["2"]]', 3),[])
        vec, lex = [[{"id": x} for x in lane] for lane in ("ab","cb")]
        self.assertEqual([r["id"] for r in deep.merged(vec,lex)],["b","a","c"])

    def test_follow_is_scoped_and_rejects_future_outside_window(self):
        def entry(body, who="a1", group="B", day="2026-03-08", **kw):
            return self.save(body, tags=["actor:"+who,"channel:"+group,"sent:"+day+"T08:00:00+08:00"], **kw)
        first = entry("支付改造已完成",group="A",day="2026-03-06")
        second = entry("开始盘点库存")
        for more in [dict(who="a2"),dict(group="A"),dict(space="private"),dict(source="other"),
                     dict(day="2026-03-05"),dict(day="2026-06-06"),dict(day="invalid")]:
            entry("开始其他工作",**more)
        dup = entry("开始已经合并的任务")
        with self.store.connect(write=True) as db:
            db.execute("insert into consolidated_memories(duplicate,canonical) values(?,?)", (dup,second))
        q = "支付改造完成后，隔了多久在另一个群开始下一项任务"
        self.assertEqual([i["id"] for i in self.search(q)["items"]],[first,second])
        response = self.engine.ask("default",q,"deep")
        self.assertEqual([i["id"] for i in response["sources"]],[first,second])
        self.assertIn("channel:B",response["sources"][1]["event"])

    def test_calendar_and_refusal(self):
        self.save("施工安排推迟")
        self.engine.ask("default", "施工安排推迟到几号", "deep")
        self.assertIn(deep.CALENDAR,self.model.calls[-1][0])
        self.model.answer = "证据不足"
        self.model.calls.clear()
        self.engine.ask("default","施工安排是谁做的","deep")
        self.assertEqual(len(self.model.calls),1)

    def test_refusal_replaces_sources_together(self):
        primary = {"answer":"甲","sources":[{"id":"a"}]}
        basic = {"answer":"证据不足","sources":[{"id":"b"}]}
        alt = {"answer":"未提及","sources":[{"id":"c"}]}
        with patch.object(self.engine,"deep_search",return_value=({"items":[1]}, {"lexical":[2],"vector":[3]})), \
                patch.object(self.engine,"answer_from",side_effect=[primary,basic,alt,alt]):
            got = self.engine.ask("default","是谁负责？","deep")
        self.assertEqual((got["answer"],got["sources"]), (basic["answer"],basic["sources"]))

if __name__ == "__main__":
    main()
