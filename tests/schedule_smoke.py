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
                    intent = json.loads(json.dumps(schedule.schedule_intent(prompt)))
                    self.assertEqual(schedule.check_intent(intent, **fields), want)
                    prior = schedule.snapshot(fields.pop("previous", None))
                    self.assertEqual(schedule.check_snapshot(intent, prior=prior, **fields), want)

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
