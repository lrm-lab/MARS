"""Personal memory timelines. All records, times and model output are synthetic."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger.intelligence import Intelligence
from ledger.store import Store, now


class Offline:
    def configured(self):
        return {"chat": False, "semantic": False}

    def chat(self, prompt, data):
        self.payload = data
        return "capture only"


class Timeline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root / "timeline.db")
        self.model = Offline()
        with patch.dict(os.environ, LEDGER_AUTO_CRYSTAL="0", LEDGER_AUTO_KNOWLEDGE="0"):
            self.ai = Intelligence(self.store, self.model, auto_distill=False)
        self.addCleanup(self.ai.stop.set)
        self.k = self.ai.knowledge

    def add(self, name, value, *, body="", project="/sales", scope="", **extra):
        body = body or f"客户评审会的时间是{value}。"
        thread = self.store.capture({"source": "pi", "native_id": name, "project": project,
            "messages": [{"id": "m", "role": "user", "text": body}, {"id": "a", "role": "assistant", "text": "ok"}]})
        if scope:
            extra["knowledge"] = {"claims": [{"entity": "客户评审会", "property": "时间",
                "value": value, "scope": scope, "quote": body}]}
        return self.store.save({"title": name, "body": body, "kind": "decision",
                                "origin": thread["id"], "origin_message": "m", **extra})["id"]

    def pairs(self):
        return self.k.overview("default")["conflicts"]

    def pair(self, a, b):
        return next(p for p in self.pairs() if p["older"]["id"] == a and p["newer"]["id"] == b)

    def decide(self, a, b, how="newer_current", **opts):
        return self.k.review("default", self.pair(a, b)["id"], how, **opts)

    def summary(self, key="project_summary"):
        return " ".join(m["body"] for m in self.store.context("default", "/sales")[key])

    def scan(self):
        with self.store.connect(write=True) as db:
            db.execute("UPDATE background_scans SET due=unixepoch()")
        self.assertTrue(self.ai.background.run_pending())
        with self.store.connect() as db:
            self.assertTrue(db.execute("SELECT generation=completed FROM background_scans").fetchone()[0])

    def test_chain_prevents_stale_review_and_preserves_sources(self):
        a, b, c = [self.add(x, x) for x in ("周三", "周四", "周五")]
        stale = self.pair(a, c)
        self.decide(a, b)
        self.decide(b, c)
        self.assertEqual(len(self.pairs()), 2)
        with self.assertRaises(KeyError):
            self.k.review("default", stale["id"], "older_current")
        self.assertEqual(self.summary(), "客户评审会 · 时间 = 周五")
        self.scan()
        self.assertEqual(self.summary(), "客户评审会 · 时间 = 周五")
        self.assertIn("周三", self.store.get(a)["body"])
        self.ai.ask("default", "周三")
        evidence = self.model.payload["evidence"]
        old = next(row for row in evidence if row["id"] == a)
        current = old["facts"][0]["successors"][0]
        self.assertEqual(evidence[current - 1]["id"], c)

    def test_legacy_cycle_recovers_and_rejects_new_loop(self):
        a, b, c = [self.add(x, x) for x in ("周三", "周四", "周五")]
        stale = self.pair(a, c)
        self.decide(a, b)
        self.decide(b, c)
        with self.store.connect(write=True) as db:
            db.execute("INSERT INTO knowledge_resolutions VALUES (?,?,?,?,?)",
                       (stale["id"], "default", a, c, "older_current"))
        self.assertTrue(all(p.get("cycle") for p in self.pairs()))
        self.assertIn("待核对", self.summary())
        with self.assertRaisesRegex(ValueError, "循环"):
            self.decide(a, c, "older_current")
        self.decide(a, c, "open")
        self.assertEqual(self.summary(), "客户评审会 · 时间 = 周五")

    def test_confirmation_then_change_and_return(self):
        a = self.add("初定", "周三", pinned=True)
        b = self.add("改期", "周四")
        self.decide(a, b)
        b2 = self.add("确认", "周四")
        self.assertFalse(any(p["resolution"] == "open" for p in self.pairs()))
        for key in ("pinned", "recent_memories", "project_summary"):
            self.assertNotIn("周三", self.summary(key))
        self.ai.ask("default", "客户评审会 时间")
        self.assertEqual([p["resolution"] for p in self.model.payload["comparisons"]], ["newer_current"])
        c = self.add("再次改期", "周五")
        self.decide(b2, c)
        self.assertNotIn("周四", self.summary())
        d = self.add("恢复原定", "周三")
        self.assertEqual(self.pair(c, d)["resolution"], "open")
        self.assertFalse(any(e["type"] == "confirms" and e["from"]["id"] == d
                             for e in self.k.overview("default")["evolution"]))
        self.decide(c, d)
        self.assertEqual(self.summary(), "客户评审会 · 时间 = 周三")

    def test_two_meetings_share_one_record(self):
        a = self.add("初定", "", body="客户评审会的时间是周三。内部例会的时间是周二。\n客户评审会的地点是302。")
        b = self.add("改期", "周四")
        self.scan()
        self.decide(a, b)
        for key in ("project_summary", "recent_memories", "space_summary"):
            self.assertIn("内部例会 · 时间 = 周二", self.summary(key))
            self.assertIn("302", self.summary(key))
            self.assertNotIn("周三", self.summary(key))
        self.scan()
        self.assertIn("周二", self.summary())
        self.assertEqual(self.k.timeline("default", entry=a)["total"], 3)
        self.assertEqual(self.k.timeline("default", query="内部")["total"], 1)

    def test_scope_project_and_space(self):
        self.add("甲", "周三", scope="上午")
        self.add("乙", "周五", scope="上午", project="/other")
        self.add("丙", "周六", scope="下午")
        self.assertFalse(self.pairs())
        self.assertFalse(self.k.overview("default")["evolution"])
        self.store.save_space({"id": "other", "name": "Other"})
        self.assertEqual(self.k.timeline("other")["total"], 0)

    def test_two_axes_preview_undo_and_backup(self):
        early = "2026-02-01T09:00:00+08:00"
        cutoff = "2026-02-01T01:30:00Z"
        b = self.add("先录入", "周四", event_time="2026-02-01T02:00:00Z")
        before = now()
        a = self.add("后补录", "周三", event_time=early)
        before_review = now()
        preview = self.decide(a, b, preview=True)
        self.assertEqual(preview["values"], ["周四"])
        self.assertEqual(self.pair(a, b)["resolution"], "open")
        self.decide(a, b, expected=preview["revision"])
        reviewed = now()
        with self.assertRaises(ValueError):
            self.decide(a, b, "open", expected=preview["revision"])
        self.decide(a, b, "open")
        self.assertEqual(self.k.timeline("default", until=cutoff)["items"][0]["values"], ["周三"])
        self.assertTrue(self.k.timeline("default")["items"][0]["disputed"])
        clone = Store(self.root / "restored.db")
        clone.restore(self.store.export())
        for k in (self.k, type(self.k)(clone)):
            def snapshot(t):
                return k.timeline("default", axis="recorded", until=t)["items"][0]
            self.assertEqual(snapshot(before)["values"], ["周四"])
            self.assertTrue(snapshot(before_review)["disputed"])
            self.assertEqual(snapshot(reviewed)["values"], ["周四"])
            self.assertEqual(k.timeline("default")["items"][0]["events"][0]["basis"], "event_time")
        with self.assertRaises(ValueError):
            self.store.save({"event_time": "2026-02-01T02:00"}, a)

    def test_changed_evidence_does_not_reactivate_old_review(self):
        a = self.add("初定", "周三")
        b = self.add("改期", "周四")
        self.decide(a, b)
        for value in ("周五", "周四"):
            self.store.save({"body": f"客户评审会的时间是{value}。"}, b)
            self.assertEqual(self.pair(a, b)["resolution"], "open")
        self.decide(a, b, "separate_contexts")
        self.assertIn("周三", self.summary())
        self.assertIn("周四", self.summary())
        self.store.delete(b)
        self.assertEqual(self.summary(), "客户评审会 · 时间 = 周三")

    def test_edit_other_meeting_keeps_valid_decision(self):
        a = self.add("初定", "", body="客户评审会的时间是周三。内部例会的时间是周二。")
        b = self.add("改期", "周四")
        self.decide(a, b)
        self.store.save({"body": "客户评审会的时间是周三。内部例会的时间是周一。"}, a)
        self.assertEqual(self.pair(a, b)["resolution"], "newer_current")
        self.assertIn("周一", self.summary())
        self.assertNotIn("周三", self.summary())

    def test_decision_changed_during_answer(self):
        a = self.add("初定", "周三")
        b = self.add("改期", "周四")
        self.decide(a, b)
        def change(prompt, data):
            self.decide(a, b, "older_current")
            return "stale"
        self.model.chat = change
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            self.ai.ask("default", "客户评审会")

    def test_date_graph_and_detail_filter(self):
        a = self.add("初定", "周三", event_time="2025-05-05T12:00:00Z")
        b = self.add("改期", "周四", event_time="2025-05-06T12:00:00Z")
        self.decide(a, b)
        cutoff = "2025-05-06T00:00:00Z"
        subset = self.k.timeline("default", until=cutoff)
        self.assertEqual([row["id"] for row in subset["graph"]["nodes"]], [a])
        self.assertFalse(subset["graph"]["edges"])
        self.assertEqual(self.k.timeline("default", entry=b, until=cutoff)["items"][0]["values"], ["周三"])
        for n in range(13):
            self.add(str(n), "", body=f"活动{n}的地点是上海。")
        first = self.k.timeline("default")
        second = self.k.timeline("default", offset=12)
        self.assertEqual(first["total"], 14)
        self.assertEqual(len({row["id"] for row in first["items"] + second["items"]}), 14)

    def test_old_backup(self):
        self.add("旧数据", "周三")
        backup = self.store.export()
        del backup["review_events"]
        for row in backup["entries"]:
            del row["event_time"]
        clone = Store(self.root / "old.db")
        clone.restore(backup)
        self.assertEqual(type(self.k)(clone).timeline("default")["items"][0]["events"][0]["basis"], "created_at")


if __name__ == "__main__":
    unittest.main()
