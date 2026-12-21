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

    def test_implicit_tag_cleanup_and_history(self):
        labels = ["监测", "周一", "07:13", "仅一次", "每日报表"]
        self.key = self.store.save(dict(title="监测", body="周一 07:13 仅一次", tags=labels))["id"]
        self.revise(1, "周一 16:48 仅一次")
        current = [t for t in labels if t != "07:13"]
        self.assertEqual(self.store.get(self.key)["tags"], current)
        self.assertFalse(self.store.search(query="07:13")["items"])
        self.assertEqual(self.store.search(query="监测")["items"][0]["tags"], current)
        self.assertEqual(revisions.read_version(self.store, "default", self.key, 1)["tags"], labels)
        self.revise(2, "每周一 16:48 执行")
        self.assertEqual(self.store.get(self.key)["tags"], [t for t in current if t != "仅一次"])
        self.assertEqual(revisions.read_version(self.store, "default", self.key, 2)["tags"], current)

    def test_cancelled_explanation_remains_verbatim(self):
        self.key = self.store.save(dict(title="每日 13:20 交接", body="每天 13:20 交接",
                                        tags=["交接", "每日任务", "13:20", "每日任务看板"]))["id"]
        body = "仅周三 14:30 交接一次；原每日 13:20 交接安排已取消。"
        self.revise(1, body, title="交接")
        row = self.store.get(self.key)
        self.assertEqual(row["body"], body)
        self.assertEqual(row["tags"], ["交接", "每日任务看板"])
        self.assertEqual(self.store.search(query="13:20")["items"][0]["id"], self.key)

    def test_keep_valid_ambiguous_and_unrelated_tags(self):
        labels = ["09:10", "每日任务", "展览", "13:45", "每周", "每月计划", "10:10 组"]
        self.key = self.store.save(dict(title="展览", body="每天 09:10 点名，每周二 10:10 巡检", tags=labels))["id"]
        self.revise(1, "每日 9：10 点名，每周二 11:00 巡检")
        self.assertEqual(self.store.get(self.key)["tags"], labels)
        self.assertEqual(self.store.search(query="10:10 组")["items"][0]["tags"], labels)
        # Dropping the inspection clause gives no replacement for its weekly rate.
        self.revise(2, "每天 09:10 点名，另有一次性纸杯")
        self.assertEqual(self.store.get(self.key)["tags"], labels)
        self.revise(3, "时间待定，是否取消尚未确定")
        self.assertEqual(self.store.get(self.key)["tags"], labels)

    def test_only_confirmed_schedule_replacements_drop_tags(self):
        tags = ["点名", "09:30", "每日任务"]
        daily = "每日 09:30 点名"
        both = daily + "，11:00 开会"
        for before, after, keep in (
            (both, "每日 9点30分点名，11:00 开会", tags),
            (both, "每日九点半点名，11:00 开会", tags),
            (daily + "，另每周一开会", "一天一次 09:30 点名，另每周一开会", tags),
            (daily + "，另每周一开会", "一天一次九点半点名，另每月 12:00 开会", tags),
            (daily, "点名时间还没定，可能改为每周一 11:00。", tags),
            (daily, "不要改为每周一 11:00 点名", tags),
            (daily, "建议改为每周一 11:00 点名，待确认", tags),
            (daily, "若通过审批，改为每周一 11:00 点名", tags),
            (daily + "，另有培训", "09:30 点名，另有每周培训", tags),
            (daily, "原每日 09:30 点名已取消。每周一 11:00 点名的方案未通过。", tags),
            (daily, "仅在本周一 11:00 点名一次。", ["点名"]),
            (daily, "每日 11:00 点名", ["点名", "每日任务"]),
            (daily, "每周三 09:30 点名", ["点名", "09:30"]),
            (daily, "每周三 11:00 点名", ["点名"]),
        ):
            with self.subTest(before=before, after=after):
                self.key = self.store.save(dict(title="点名", body=before, tags=tags))["id"]
                self.revise(1, after)
                self.assertEqual(self.store.get(self.key)["tags"], keep)
                self.assertEqual(revisions.read_version(self.store, "default", self.key, 1)["tags"], tags)

    def test_cancellation_requires_one_matching_event(self):
        tags = ["每日提醒", "09:30", "点名"]
        daily = "每日 09:30 点名"
        both = daily + "，每日 09:30 早会"
        ended = "原每日 09:30 点名已取消。"
        other = "原每日 09:30 早会已取消。"
        weekly = "每周一 11:00 点名。"
        for before, after, keep in (
            (both, "一天一次九点半点名。" + other + "每周一 11:00 开会。", tags),
            (both, ended + weekly, tags),
            (daily + "和每日 09:30 早会", ended + weekly, tags),
            (daily + "和早会", ended + weekly, tags),
            (daily, ended + weekly + "每周一 11:00 早会。", tags),
            (daily, other + weekly, tags),
            (daily, ended + "每周一 11:00 早会。", tags),
            (daily, "原每日 09:30 已取消。" + weekly, tags),
            (daily, ended + weekly, ["点名"]),
            (daily, "改成" + weekly, ["点名"]),
            (daily, "改为" + weekly, ["点名"]),
            (daily, "不要改成" + weekly, tags),
        ):
            with self.subTest(before=before, after=after):
                self.key = self.store.save(dict(title="点名", body=before, tags=tags))["id"]
                self.revise(1, after)
                self.assertEqual(self.store.get(self.key)["tags"], keep)
                self.assertEqual(revisions.read_version(self.store, "default", self.key, 1)["tags"], tags)

    def test_schedule_echoes_must_describe_one_task(self):
        tags = ["每日提醒", "08:15", "巡检"]
        heading = "甲每日 08:15 巡检机房"
        old = "甲每天 08:15 负责机房巡检。\n\n- 任务：巡检\n- 时间：08:15"
        new = ("甲仅在 2026-12-23（本周三）10:00 巡检机房一次；原每日 08:15 巡检安排已取消。"
               "\n\n- 任务：巡检\n- 频次：仅一次\n- 时间：10:00")
        for title, body, keep in (
            (heading, old, ["巡检"]),
            (heading + "，08:15 集合", old, tags),
            (heading, old + "\n- 时间：08:15", tags),
            (heading, old + "\n- 集合：08:15", tags),
            (heading, old.replace("甲", "乙"), tags),
        ):
            with self.subTest(title=title, body=body):
                self.key = self.store.save(dict(title=title, body=body, tags=tags))["id"]
                self.revise(1, new, title="甲本周三 10:00 单次巡检机房")
                self.assertEqual(self.store.get(self.key)["tags"], keep)

    def test_old_clock_also_used_by_a_current_event(self):
        self.key = self.store.save(dict(title="交班", body="每日 08:11 交班", tags=["每日提醒", "08:11"]))["id"]
        body = "原每日 08:11 交班已取消。每周三 10:25 交班。补录时间：08:11。"
        self.revise(1, body)
        self.assertEqual(self.store.get(self.key)["tags"], ["08:11"])

    def test_explicit_tags_conflict_and_withdrawal(self):
        self.key = self.store.save(dict(title="周报", body="每天 14:33", tags=["14:33", "每天"]))["id"]
        explicit = ["14:33", "每天", "案卷"]
        self.revise(1, "周五 15:00 仅一次", tags=explicit + ["案卷"])
        self.assertEqual(self.store.get(self.key)["tags"], explicit)
        with self.assertRaises(revisions.Conflict):
            self.revise(1, "旧请求", tags=[])
        with self.assertRaises(ValueError):
            self.revise(2, tags=[])
        self.assertEqual(self.store.get(self.key)["version"], 2)
        self.revise(2)
        self.assertFalse(self.store.search(query="案卷")["items"])
        self.assertEqual(revisions.read_version(self.store, "default", self.key, 2)["tags"], explicit)

    def test_invalid_tags_and_scoped_requests_never_change_head(self):
        for labels in [None, {}, "tag", [None], [" "], ["x" * 61], ["a"] * 21]:
            with self.assertRaises(ValueError):
                self.revise(1, "变更", tags=labels)
        data = dict(action="correct", body="变更", expected_version=1, reason="更正", tags=["项目"])
        with self.assertRaises(ValueError):
            revisions.revise(self.store, "default", self.key, data, client="space", scoped=True)
        with self.assertRaises(ValueError):
            revisions.revision_input(dict(data, expected_version="a" * 64), private=True)
        self.store.save_space(dict(id="other", name="Other"))
        with self.assertRaises(KeyError):
            revisions.revise(self.store, "other", self.key, data, client="codex")
        self.assertEqual(self.store.get(self.key)["version"], 1)
        self.assertFalse(self.store.versions(self.key))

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
