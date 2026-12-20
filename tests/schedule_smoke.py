"""Isolated recurrence contract. Shared cases from the frozen client acceptance matrix."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger import schedule


class ScheduleTests(unittest.TestCase):
    def test_shared_cases(self):
        cases = json.loads(Path(__file__).with_name("schedule_cases.json").read_text())
        self.assertEqual(sum(len(case["checks"]) for case in cases), 35)
        for case in cases:
            for data in case["checks"]:
                with self.subTest(case=case["case"], data=data):
                    fields = data.copy()
                    prompt = fields.pop("prompt")
                    want = fields.pop("expected")
                    self.assertEqual(schedule.check_schedule(prompt, **fields), want)
                    intent = json.loads(json.dumps(schedule.local_intent(prompt)))
                    self.assertEqual(schedule.check_intent(intent, **fields), want)
                    prior = schedule.snapshot(fields.pop("previous", None))
                    self.assertEqual(schedule.check_snapshot(intent, prior=prior, **fields), want)

    def test_reverse_order(self):
        prior = {"title": "训练", "body": "训练每周五 09:00 至 10:00"}
        for prompt in ("训练改为每天 14:00 至 15:00，取消每周重复。", "取消每周重复，训练改为每天 14:00 至 15:00。"):
            for phrase, outcome in (("", "missing"), ("每周五", "unsupported"), ("每天", "ok")):
                self.assertEqual(schedule.check_schedule(prompt, title="训练", body=phrase+"14:00 至 15:00", previous=prior), outcome)
        for prompt in ("训练改为仅这一次，取消每周重复。", "取消每周重复，训练改为仅这一次。"):
            self.assertEqual(schedule.check_schedule(prompt, title="训练", body="每周五训练", previous=prior), "unsupported")
            self.assertEqual(schedule.check_schedule(prompt, title="训练", body="本次训练", previous=prior), "ok")

    def test_completed_cancellations_are_not_active(self):
        for prompt, current, note, old, expected in (
            ("取消每周提醒，改为每天 09:00", "每天 09:00", "原每周提醒已取消", "每周", ["daily"]),
            ("取消每天重复，仅这一次 09:00", "仅这一次 09:00", "已取消每天重复", "每天", ["once"]),
        ):
            for body in (f"{current}，{note}。", f"{note}；{current}", f"{current}（{note}）"):
                record = dict(title="训练", body=body)
                with self.subTest(body=body):
                    self.assertEqual(schedule.check_schedule(prompt, **record), "ok")
                    self.assertEqual(schedule.snapshot(record)["body"], expected)
                    self.assertEqual(schedule.schedule_intent(body)["explicit"], expected)
                    for extra in (f"，{old}提醒", f"，{old}提醒已取消？", f"，如果{old}提醒已取消"):
                        self.assertEqual(schedule.check_schedule(prompt, title=None, body=body+extra), "unsupported")
                    self.assertEqual(schedule.check_schedule("只改时间到 14:00", title=None,
                                     body=old+" 14:00", previous=record), "unsupported")
                    self.assertEqual(schedule.check_schedule("只改时间到 14:00", title=None,
                                     body=current.replace("09", "14"), previous=record), "ok")
        self.assertEqual(schedule.check_schedule("每天 09:00 训练", title=None,
                         body="训练 09:00，已取消每天重复"), "missing")

    def test_cancellation_forms_and_ambiguous_alternatives(self):
        for note in ("原每周五 09:00 至 10:00 的每周提醒已取消", "每周重复的提醒已取消",
                     "取消每天重复", "不每天重复"):
            for body in (f"仅这一次 14:00（{note}）", f"仅这一次 14:00，{note}。"):
                record = dict(title="训练", body=body)
                self.assertEqual(schedule.snapshot(record)["body"], ["once"])
                self.assertEqual(schedule.check_schedule("仅这一次 14:00", **record), "ok")
                self.assertEqual(schedule.check_schedule("只改时间到 17:00", title=None,
                                 body="每天 17:00", previous=record), "unsupported")
        for note in ("原每天 09:00 的每周提醒已取消", "原每周提醒是否已取消", "取消每天重复吗",
                     "每周提醒已取消但改成每月", "不每天重复，改为每周五"):
            self.assertEqual(schedule.check_schedule("仅这一次 14:00", title=None,
                             body="仅这一次 14:00，"+note), "unsupported")

    def test_frequency_unknown_is_not_an_affirmation_or_cancellation(self):
        for note in ("未说明是否为每周重复", "未说明是否每周重复", "没有明确提及每月安排",
                     "是否每日提醒尚未确认", "未注明是否按每周重复"):
            with self.subTest(note=note):
                record = dict(title="周五训练", body="周五 09:00，" + note + "。")
                self.assertEqual(schedule.check_schedule("周五 09:00 训练", **record), "ok")
                self.assertEqual(schedule.snapshot(record)["body"], [])
                self.assertEqual(schedule.check_schedule("周五 09:00 训练", title=note, body="周五 09:00"), "ok")
                self.assertEqual(schedule.check_schedule("周五 09:00 训练", title=None,
                                 body=note + "，另每周练习"), "unsupported")
        prior = dict(title="练习", body="每天 09:00，未说明是否每周重复")
        prompt = "只改时间到 11:00，未说明是否每周重复"
        self.assertEqual(schedule.check_schedule(prompt, title=None, body="每天 11:00", previous=prior), "ok")
        self.assertEqual(schedule.check_schedule(prompt, title=None, body="11:00", previous=prior), "lost")

    def test_negated_frequency_and_positive_replacement(self):
        for note in ("不再使用每周提醒", "不按每天重复", "不再沿用每月安排", "不再设置每星期提醒"):
            self.assertEqual(schedule.check_schedule("仅这一次 11:00", title=None,
                             body="11:00（"+note+"）"), "ok")
            self.assertEqual(schedule.check_schedule("仅这一次 11:00", title=None,
                             body="11:00，"+note+"，每周仍有练习"), "unsupported")
        for note in ("未说明是否每周重复？", "如果不按每天重复", "是否不再使用每周提醒",
                     "未说明是否每周重复但每周五照常", "不按每天重复就每月提醒"):
            self.assertEqual(schedule.check_schedule("仅这一次 11:00", title=None,
                             body="11:00，"+note), "unsupported")
        for note in ("未说明是否每天重复", "不按每天重复", "已取消每天重复"):
            self.assertEqual(schedule.check_schedule("取消每周提醒，改为每天 11:00", title="每天练习",
                             body="11:00，"+note), "missing")
        prompt = "不再使用每周提醒，改为每天 11:00"
        self.assertEqual(schedule.check_schedule(prompt, title=None, body="每天 11:00，不再使用每周提醒"), "ok")
        self.assertEqual(schedule.check_schedule(prompt, title=None, body="每周 11:00"), "unsupported")

    def test_one_off_needs_evidence_in_either_field(self):
        prompt = "周四 16:30 完成盘点"
        for phrase in ("仅一次", "一次性完成", "一次性事件", "一次性签收", "一次性的", "不重复的事件",
                       "不重复", "不再重复", "不含周期性重复安排",
                       "只执行一次", "仅限本次", "one-off", "does not repeat"):
            for title, body in ((phrase, prompt), ("盘点", prompt+"，"+phrase)):
                with self.subTest(title=title, body=body):
                    self.assertEqual(schedule.check_schedule(prompt, title=title, body=body), "unsupported")
                    self.assertEqual(schedule.check_schedule(None, title=title, body=body), "unavailable")
        for plain in (prompt, prompt+"，是否每周重复（或仅某一次）尚未确认。",
                      prompt+"，未说明是否不重复", prompt+"，是否一次性未定"):
            self.assertEqual(schedule.check_schedule(prompt, title="盘点", body=plain), "ok")
        for prompt in ("明天 09:00 到站，是否每周重复或者只发生一次还不好说。", "每周还是仅一次还不确定",
                       "仅此一次还是每周？", "仅一次？"):
            for body in ("仅一次", "每周"):
                self.assertEqual(schedule.check_schedule(prompt, title=None, body=body), "unsupported")
        for query in ("是否仅一次？", "不确定是否为一次性事件", "未说明是否仅一次"):
            self.assertEqual(schedule.check_schedule(query, title=None, body="仅一次"), "unsupported")

    def test_one_off_current_version_and_changed_rate(self):
        record = dict(title="出发", body="仅一次 08:00")
        for prompt in ("只这一次 08:00 出发", "明天 08:00 出发，执行一次", "明早只执行一次"):
            self.assertEqual(schedule.check_schedule(prompt, **record), "ok")
        for phrase, outcome in (("14:00，不重复", "ok"), ("14:00", "lost"), ("每天 14:00", "unsupported")):
            self.assertEqual(schedule.check_schedule("只改时间到 14:00", previous=record,
                             title=None, body=phrase), outcome)
        self.assertEqual(schedule.check_schedule("改为每周五 14:00", previous=record,
                         title=None, body="每周五 14:00 出发"), "ok")
        self.assertEqual(schedule.check_schedule("改为每天 14:00", title="每天出发",
                         body="每天 14:00，已取消原每周五 09:00–10:00 的每周提醒"), "ok")
        self.assertEqual(schedule.check_schedule("改为每天 14:00", title=None,
                         body="每天 14:00，已取消原每周五 09:00–10:00 的每周提醒，另每周六 12:00"), "unsupported")
        for prompt in ("每周仅一次复查", "每周五 09:00 提醒一次", "取消一次性安排"):
            self.assertEqual(schedule.check_schedule(prompt, title=None, body="仅一次复查"), "unsupported")
        text = "每天 14:00 送件，已取消原每周五 09:00–10:00 的每周提醒"
        self.assertEqual(schedule.schedule_intent(text)["explicit"], ["daily"])
        self.assertEqual(schedule.check_schedule(text, title=None, body="每周五 14:00"), "unsupported")

    def test_non_schedule_and_quotations(self):
        for body in ("领取一次性用品", "买一次性餐具", "一次性 纸杯", "仅一次性用品", "领一次性口罩", "书名《仅一次》",
                     "引述“仅一次，不重复”", "one-time password"):
            self.assertEqual(schedule.check_schedule("保存购物及书目备注", title=None, body=body), "ok")
        self.assertEqual(schedule.check_schedule("引述“仅一次”", title=None, body="仅一次"), "unsupported")
        self.assertEqual(schedule.check_schedule("记下书名", title="《仅一次》", body="另安排周五，仅一次"), "unsupported")

    def test_separate_slots(self):
        prompt = "每天 09:00 至 10:00 训练，另记周五 16:00 接车"
        self.assertIsNone(schedule.schedule_intent(prompt))
        for body, outcome in (("每天 16:00 接车", "unsupported"), ("09:00 至 10:00 训练", "missing"),
                              ("16:00 接车", "ok"), ("训练", "unavailable"), ("周五 10:00 接车", "unavailable")):
            self.assertEqual(schedule.check_schedule(prompt, title=None, body=body), outcome)
        ambiguous = "每天 09:00 训练，另记周五 09:00 接车"
        self.assertEqual(schedule.check_schedule(ambiguous, title=None, body="每天 09:00", previous=None), "unavailable")

    def test_only_enums_and_flags(self):
        self.assertEqual(schedule.schedule_intent("训练编号 TNOTKEPT 每天 09:00 至 10:00"),
                         dict(explicit=["daily"], required=True, can_keep=False, time_only=True))
        self.assertEqual(schedule.snapshot(dict(title="my title", body="every Wednesday at 9am")),
                         dict(title=[], body=["weekly"]))

    def test_unavailable(self):
        good = schedule.schedule_intent("Every day 10am")
        for intent in (None, "", {}, {**good, "prompt": "every day"}, {**good, "required": 1},
                       {**good, "explicit": ["daily", "daily"]}, {**good, "explicit": [[]]},
                       {**good, "can_keep": True}):
            self.assertEqual(schedule.check_intent(intent, title="a", body="daily"), "unavailable")


if __name__ == "__main__":
    unittest.main()
