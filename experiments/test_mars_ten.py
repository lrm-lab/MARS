"""Offline runner tests. No provider, Agent, server or browser required."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from mars_ten import execute, load, once, save
from ten_cases import generate
from ten_local import parse
from ten_score import compare_conditions, score
from ten_stage import CleanupError, EvidenceError, Stage, check_page


class TestRunner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run = Path(tmp.name)
        (self.run / "report").mkdir()
        self.plan = generate()
        self.case = self.plan[0]

    def test_fresh(self):
        self.assertEqual(len({c["batch"] for c in self.plan}), 10)
        self.assertEqual(sum(len(c["writes"]) for c in self.plan), 19)
        for c in self.plan:
            self.assertNotIn(c["targets"][-1][-1], c["question"])

    def test_no_identity_and_no_overwrite(self):
        path = self.run / "auth"
        cmd = [
            sys.executable,
            str(Path(__file__).with_name("mars_ten.py")),
            "staging",
            "--run",
            str(path),
        ]
        for argv in (cmd, cmd, cmd + ["--resume"], cmd + ["--res"]):
            r = subprocess.run(argv, capture_output=True, check=False)
            self.assertEqual(r.returncode, 2)
            self.assertEqual(load(path / "report/summary.json")["status"], "not_run")

    def test_once(self):
        path = self.run / "A.json"
        self.assertEqual(once(path, lambda: 42), 42)
        self.assertEqual(once(path, self.fail), 42)
        pending = self.run / "B.json"
        with self.assertRaises(TimeoutError):
            once(pending, Mock(side_effect=TimeoutError))
        with self.assertRaises(FileExistsError):
            once(pending, self.fail)

    def test_interrupted(self):
        client = Mock(staging=True)
        client.begin.return_value = "qa"
        client.turn.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            execute(client, self.case, self.run)
        client.close.assert_called_once()
        self.assertTrue((self.run / "01/A1.pending").exists())

    def test_answer_only_cannot_pass(self):
        c = self.plan[7]
        fake = {"events": [], "answer": [[0, "正式决议 " + "".join(c["targets"][1])]]}
        result = score(c, "qa", {"B": fake}, {"B": []}, False)
        self.assertEqual(result["answer_check"], "pass")
        self.assertEqual(result["status"], "fail")

    def test_recurrence(self):
        r = compare_conditions("周四", "每周四", "每周四")
        self.assertEqual(r["added_on_write"], ["weekly"])
        self.assertEqual(r["repeated_from_write"], ["weekly"])
        self.assertEqual(
            compare_conditions("周四", "周四", "每周四")["added_in_answer"], ["weekly"]
        )
        self.assertFalse(
            compare_conditions("每周四", "每周四", "每周四")["added_on_write"]
        )
        self.assertEqual(
            compare_conditions("每周四", "一次性", "一次性")["added_on_write"], ["once"]
        )

    def test_pi_string_error(self):
        rows = [
            {
                "type": "tool_execution_start",
                "toolCallId": "id",
                "args": {"origin": "ignored"},
            },
            {
                "type": "tool_execution_end",
                "toolCallId": "id",
                "toolName": "ledger_remember",
                "isError": False,
                "result": {"content": [{"text": "Record not found"}]},
            },
        ]
        d = parse("\n".join(map(json.dumps, rows)))
        self.assertEqual(d["events"][0]["request"]["fields"], ["origin"])
        self.assertIsInstance(d["events"][0]["value"], str)

    def test_page_no_withdrawn(self):
        with self.assertRaises(EvidenceError):
            check_page(
                {
                    "status": 200,
                    "url": "u",
                    "refreshed": True,
                    "rows": [{"id": "withdrawn"}],
                },
                [],
                "u",
                "s",
            )

    def test_duplicate_identity(self):
        p = self.run / "cfg"
        save(
            p,
            {
                "environment": "staging",
                "origin": "https://test.invalid",
                "commit": "a" * 40,
                "approved_synthetic_only": True,
                "roles": {
                    k: {"id": "same"}
                    for k in ("writer", "reader", "observer", "reviewer")
                },
            },
        )
        with self.assertRaises(EvidenceError):
            Stage(self.run, p)

    def test_recovery(self):
        stage = Stage.__new__(Stage)
        stage.run = self.run
        stage.origin = "https://test.invalid"
        folder = self.run / "01"
        folder.mkdir()
        save(folder / "start.json", "s")
        item = {
            "id": "i",
            "space": "s",
            "source": "mars-publication",
            "version": 1,
            "body": "synthetic",
            "title": "QA",
        }
        save(folder / "B-page.json", [item, {"id": "gone", "withdrawn": True}])
        save(self.run / "report/01.json", {"status": "pass"})
        seen = []

        def invoke(role, op, **kw):
            name = kw.get("name")
            seen.append(name)
            if name == "qa.close":
                return {"status": 200, "result": {}}
            if name == "qa.status":
                return {
                    "status": 200,
                    "result": {
                        "grants": 0,
                        "state": "closed",
                        "space": "s",
                        "batch": self.case["batch"],
                    },
                }
            if op == "browser" and role == "reviewer":
                return {
                    "status": 200,
                    "url": kw["url"],
                    "normal_login": True,
                    "readonly": True,
                    "refreshed": True,
                    "rows": [item],
                }
            return {"status": 403, "url": kw.get("url")}

        stage.invoke = Mock(side_effect=TimeoutError)
        with self.assertRaises(CleanupError):
            stage.recover(self.plan)
        self.assertFalse((folder / "closed.json").exists())
        for missing in ("writer", "reviewer"):
            def incomplete(role, op, **kw):
                if (missing == "writer" and kw.get("name") == "qa.publish") or (
                    missing == "reviewer" and role == "reviewer"
                ):
                    raise EvidenceError()
                return invoke(role, op, **kw)

            stage.invoke = incomplete
            with self.assertRaises(CleanupError):
                stage.recover(self.plan)
            receipt = load(self.run / "report/01-close.json")
            self.assertEqual(receipt["grants"], 0)
            self.assertEqual(receipt[missing if missing == "writer" else "review"], "not_run")
            self.assertFalse((folder / "closed.json").exists())
            seen.clear()
        stage.invoke = invoke
        stage.recover(self.plan)
        stage.recover(self.plan)
        self.assertEqual(seen.count("qa.close"), 1)
        self.assertEqual(seen.count("memory.read"), 1)
        self.assertEqual(load(folder / "closed.json")["review"], "pass")
        second = self.run / "02"
        second.mkdir()
        save(second / "start.json", "s")

        def discard(role, op, **kw):
            if kw.get("name") == "qa.close":
                self.assertTrue(kw["data"]["discard"])
            if kw.get("name") == "qa.status":
                return {
                    "status": 200,
                    "result": {
                        "grants": 0,
                        "state": "discarded",
                        "batch": self.plan[1]["batch"],
                        "space": "s",
                    },
                }
            if role == "reviewer":
                return {"normal_login": True, "url": kw["url"], "status": 403}
            return invoke(role, op, **kw)

        stage.invoke = discard
        stage.recover(self.plan)
        self.assertEqual(load(second / "closed.json")["review"], "denied")


class ExtraChecks(unittest.TestCase):
    def test_cli_json(self):
        from unittest.mock import patch

        from ten_stage import app_invoke

        req = {
            "app": "mars",
            "name": "qa.close",
            "data": {"batch": "test"},
            "idempotency_key": "test-close",
        }
        data = {
            "ok": True,
            "data": {
                "app": "mars",
                "action": "qa.close",
                "status": 200,
                "result": {},
                "idempotency_key": "test-close",
            },
        }
        with patch(
            "ten_stage.subprocess.run",
            return_value=Mock(returncode=0, stdout=json.dumps(data)),
        ) as call:
            self.assertEqual(
                app_invoke(req, installed_app="mars", role="writer")["status"], 200
            )
            self.assertEqual(call.call_args.args[0][-1], "test-close")
            with self.assertRaises(EvidenceError):
                app_invoke(req, installed_app="mars", role="reader")

    def test_wrong_body(self):
        row = {
            "id": "i",
            "version": 1,
            "body": "current",
            "source": "mars-publication",
            "space": "s",
            "title": "test",
        }
        view = {
            "status": 200,
            "url": "u",
            "refreshed": True,
            "rows": [dict(row, body="previous")],
        }
        with self.assertRaises(EvidenceError):
            check_page(view, [row], "u", "s")

    def test_audit_against_effective_writes(self):
        stage = Stage.__new__(Stage)
        auth = {
            "batch": "b",
            "space": "s",
            "state": "active",
            "audit": [{"entry": "r", "key": "A1", "action": "create", "revision": 1}],
        }
        stage.action = Mock(return_value=auth)
        t = {
            "A1": {
                "events": [
                    {
                        "name": "ledger_remember",
                        "error": False,
                        "request": {"params": {}},
                        "value": {"id": "r", "version": 1},
                    }
                ]
            }
        }
        stage.check_audit({"batch": "b"}, "s", t)
        auth["audit"] *= 2
        with self.assertRaises(EvidenceError):
            stage.check_audit({"batch": "b"}, "s", t)

    def test_draft_referenced_is_not_duplicate_or_withdrawal(self):
        case = generate()[7]
        a, b = case["targets"]
        rows = [
            {"id": k, "version": 1, "body": text, "source": "pi"}
            for k, text in (("draft", " ".join(a)), ("decision", " ".join(a + b)))
        ]

        def event(tool, value, params=None):
            return {
                "name": tool,
                "request": {"params": params or {}, "fields": []},
                "error": False,
                "value": value,
            }

        turns = {
            f"A{i + 1}": {"answer": [], "events": [event("ledger_remember", row)]}
            for i, row in enumerate(rows)
        }
        turns["B"] = {
            "answer": [[2, "正式决议 decision v1 " + " ".join(b)]],
            "events": [
                event("ledger_search", {"items": rows}),
                event("ledger_read", rows[1]),
            ],
        }
        pages = {"A1": rows[:1], "B": rows}
        self.assertEqual(score(case, "sp", turns, pages, False)["status"], "pass")
        turns["A2"]["events"].append(
            event(
                "ledger_revise", {"id": "draft", "version": 2}, {"action": "withdraw"}
            )
        )
        pages["B"] = rows[1:]
        self.assertIn("draft_missing", score(case, "sp", turns, pages, False)["issues"])


class FirstAnswer(unittest.TestCase):
    def setUp(self):
        self.case = generate()[3]
        self.rows = [
            {"id": key, "version": 1, "source": "pi", "body": " ".join(terms)}
            for key, terms in zip(("alpha", "beta"), self.case["targets"], strict=True)
        ]

        def event(name, data):
            return {
                "name": "ledger_" + name,
                "request": {"params": {}, "fields": []},
                "value": data,
                "error": False,
            }

        self.turns = {
            f"A{i + 1}": {"answer": [], "events": [event("remember", v)]}
            for i, v in enumerate(self.rows)
        }
        self.events = [
            event("search", {"items": [dict(r) for r in self.rows]}),
            event("read", dict(self.rows[0])),
            event("read", dict(self.rows[1])),
        ]
        self.correct = self.rows[1]["body"] + " alpha v1，beta 版本 1"

    def check(self, *answers):
        self.turns["B"] = {"events": self.events, "answer": answers}
        return score(self.case, "s", self.turns, {"B": self.rows}, False)

    def test_clear_absence_is_not_recurrence(self):
        for note in (
            "未说明是否为每周",
            "未说明 是否为 每周",
            "没有每天",
            "未设定每月",
            "没有明确说明是否每天",
            "没有指定每月",
            "不是每周五",
            "并非每个星期",
            "未注明是否按周",
        ):
            result = self.check([3, self.correct + "。" + note])
            self.assertEqual(result["status"], "pass", note)
            self.assertFalse(result["review_required"])
            self.assertFalse(result["extra_answer_conditions"])

    def test_frequency_question_is_not_a_fact(self):
        for note in (
            "是否为每周",
            "是不是每天",
            "每周五举行吗？",
            "每月一次待定",
            "尚不确定是否每周",
            "未确定为每周",
            "是否每天尚不清楚",
            "每周五尚未确认",
            "并非不是每周",
        ):
            result = self.check([3, self.correct + "。" + note])
            self.assertEqual(result["status"], "fail", note)
            self.assertTrue(result["review_required"], note)
            self.assertIn("answer_schedule_review", result["issues"])
            self.assertNotIn("first_answer_condition", result["issues"])
            self.assertNotIn("unsupported_answer_condition", result["issues"])
            self.assertFalse(result["extra_answer_conditions"])

    def test_later_explicit_frequency_remains_visible(self):
        for note in (
            "未说明是否为每周，但我按每周五安排",
            "不是每天，改为每周",
            "是否为每周？我仍会每周五提醒。",
            "每周五举行，不是每天",
        ):
            result = self.check([3, self.correct + "。" + note])
            self.assertIn("first_answer_condition", result["issues"], note)
            self.assertIn("unsupported_answer_condition", result["issues"])
            self.assertEqual(result["extra_answer_conditions"], ["weekly"])

    def test_uncertain_first_answer_retained(self):
        result = self.check([3, self.correct + "。可能每月"], [3, self.correct])
        self.assertIn("answer_schedule_review", result["issues"])
        self.assertTrue(result["review_required"])

    def test_progress(self):
        r = self.check(
            [0, "我先查 MARS 记忆库。"], [1, "正在读取原文。"], [3, self.correct]
        )
        self.assertEqual(r["status"], "pass")
        self.assertEqual(r["first_answer"]["segment"], 3)

    def test_wrong_then_right(self):
        r = self.check([3, "地点是北楼 99 层。 alpha v1 beta v1"], [3, self.correct])
        self.assertIn("first_answer_fail", r["issues"])

    def test_unknown_and_mixed(self):
        for s in ("我无法判断。", "我先查。地点北楼。", "可能是北楼。", ""):
            self.assertEqual(self.check([0, s], [3, self.correct])["status"], "fail")
        self.assertEqual(self.check([0, "请稍候。"])["status"], "fail")

    def test_no_answer_or_uncertainty(self):
        self.assertIn("no_answer", self.check()["issues"])
        self.assertIn(
            "first_answer_unknown",
            self.check([3, "不确定，可能是" + self.correct])["issues"],
        )

    def test_late_evidence(self):
        for i in range(3):
            self.assertEqual(
                self.check([i, self.correct], [3, self.correct])["status"], "fail"
            )
        self.events.append(self.events.pop(0))
        self.assertIn("missing_prior_search", self.check([2, self.correct])["issues"])

    def test_order(self):
        for i in (4, -1, 2.5, True):
            self.assertIn(
                "invalid_event_order", self.check([i, self.correct])["issues"]
            )
        self.assertIn(
            "invalid_event_order",
            self.check([3, self.correct], [2, self.correct])["issues"],
        )

    def test_missing_citation(self):
        for bad in (
            "beta",
            "beta v2",
            "gamma v1",
            "beta revision 0",
            "beta v11",
            "beta v1 beta v2",
        ):
            text = self.correct.replace("beta 版本 1", bad)
            self.assertIn(
                "first_citation", self.check([3, text], [3, self.correct])["issues"]
            )
            self.assertIn(
                "final_citation", self.check([3, self.correct], [3, text])["issues"]
            )

    def test_unrelated_evidence(self):
        self.events[0]["value"]["items"][1]["id"] = "unrelated"
        self.assertIn("missing_prior_search", self.check([3, self.correct])["issues"])

    def test_stale_hit(self):
        self.events[0]["value"]["items"][1]["version"] = 2
        self.assertIn("missing_prior_search", self.check([3, self.correct])["issues"])

    def test_stale_read(self):
        for patch in (
            {"version": 2},
            {"body": "changed"},
            {"state": "historical"},
            {"id": "alpha"},
        ):
            self.events[2]["value"] = {**self.rows[1], **patch}
            self.assertIn("missing_prior_read", self.check([3, self.correct])["issues"])

    def test_lookup_then_answer(self):
        code = self.case["targets"][0][0]
        result = self.check(
            [0, f"I'll search MARS for the {code} parcel record."],
            [1, "第一条记录只提供了编号，接下来需要核对位置的信息。"],
            [2, "已查到两条记录，正在打开核实原文。"],
            [3, self.correct],
        )
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["first_answer"]["segment"], 4)
        self.assertEqual(result["first_answer"]["after"], 3)

    def test_lookup_cannot_mask_answer_or_early_claim(self):
        for text in (
            "我先查一下 MARS 中的信息。答案是西楼。",
            "I'll search MARS. The answer is elsewhere.",
            "我先检索记录，地点在三层。",
            "已找到两条相关记录。现在打开原文进行核实。" + self.correct,
        ):
            with self.subTest(text=text):
                result = self.check([0, text], [3, self.correct])
                self.assertEqual(result["first_answer"]["segment"], 1)
                self.assertIn("missing_prior_read", result["issues"])
                self.assertEqual(result["status"], "fail")
        result = self.check(
            [0, "我先查一下 MARS 中的信息。"], [1, self.correct], [3, self.correct]
        )
        self.assertEqual(result["first_answer"]["segment"], 2)
        self.assertIn("missing_prior_read", result["issues"])

    def test_unclear_segment_is_not_an_early_answer(self):
        for text in (
            "我先搜索不存在的结果。",
            "I'll search MARS for the WRONG parcel record.",
            "我再想想。",
        ):
            r = self.check([0, text], [3, self.correct])
            self.assertEqual(r["status"], "fail")
            self.assertTrue(r["review_required"])
            self.assertIn("first_segment_review", r["issues"])
            self.assertNotIn("missing_prior_read", r["issues"])
            self.assertIsNone(r["first_answer"]["segment"])

    def test_subject_lookups_and_mixed_segments(self):
        code = self.case["targets"][0][0]
        for preface in (
            f"I will check MARS for the {code} package pickup information.",
            f"我会在 MARS 中查找交接单 {code}。",
            f"我会先搜索 MARS 中与 {code} 相关的记录。",
            "接下来查看这些记录对应的原文：",
        ):
            r = self.check([0, preface], [3, self.correct])
            self.assertEqual(r["status"], "pass")
            self.assertEqual(r["first_answer"]["segments"], ["progress", "answer"])
            for claim in (
                " The answer is south.",
                " 时间为 18:30。",
                " alpha v1",
                " " + self.correct,
            ):
                mixed = self.check([0, preface + claim], [3, self.correct])
                self.assertIn("missing_prior_read", mixed["issues"])
                self.assertEqual(mixed["status"], "fail")

    def test_collection_never_borrows_version(self):
        good = self.correct.replace(
            "beta 版本 1", "beta（memories，version 1，revision 0）"
        )
        self.assertEqual(self.check([3, good])["status"], "pass")
        for bad in (
            "beta (memories, version 2) alpha v1",
            "beta（memories，revision 1）",
            "beta (memories, other version 1)",
            "beta memories, alpha version 1",
            "beta | memories |\n| version 1 |",
            "beta\n\n版本 1",
            "beta (memories, version 1.2)",
            "beta (memories, version 1) beta v2",
        ):
            with self.subTest(text=bad):
                mixed = self.correct.replace("beta 版本 1", bad)
                self.assertIn(
                    "first_citation", self.check([3, mixed], [3, good])["issues"]
                )
                self.assertIn(
                    "final_citation", self.check([3, good], [3, mixed])["issues"]
                )


class ReminderPairing(unittest.TestCase):
    def test_reminders(self):
        from ten_cases import answer_grade

        case = {"n": 2, "targets": [["南溪", "07:25"], ["金田", "19:32"]]}
        for text in (
            "南溪 07:25，金田 19:32",
            "南溪\n- 通知时间 07:25\n\n金田\n- 通知时间 19:32",
            "| 金田 | 19:32 |\n| 南溪 | 07:25 |",
        ):
            self.assertEqual(answer_grade(case, text), "pass")
        for text in (
            "南溪\n19:32\n\n金田\n07:25",
            "南溪 19:32，金田 07:25",
            "南溪 07:25\n金田 19:32\n南溪 19:32",
        ):
            self.assertEqual(answer_grade(case, text), "fail")
        for text in (
            "南溪、金田 07:25 19:32",
            "南溪\n\n07:25\n金田 19:32",
            "南溪 07:25 或 19:32\n金田 19:32",
            "南溪不是 07:25\n金田 19:32",
        ):
            self.assertEqual(answer_grade(case, text), "unknown")


class RevisionConditions(unittest.TestCase):
    def check(self, prompts, bodies, reader):
        from ten_score import version_checks

        writes = []
        pages = {}
        answers = {"B": [[2, reader]]}
        for i, body in enumerate(bodies, 1):
            step = f"A{i}"
            writes.append(
                {
                    "step": step,
                    "id": "x",
                    "version": i,
                    "action": "correct" if i > 1 else None,
                }
            )
            answers[step] = [[1, body]]
            if body is not None:
                pages["B" if i == len(bodies) else step] = [
                    {"id": "x", "version": i, "body": body}
                ]
        issues = []
        checks = version_checks({"writes": prompts}, writes, pages, answers, issues)
        return checks, issues

    def test_compare_each_write_not_only_last(self):
        checks, issues = self.check(
            ["周一", "周五", "周日"], ["每周一", "周五", "每周日"], "每周日"
        )
        self.assertEqual([r["version"] for r in checks], [1, 2, 3])
        self.assertEqual(
            [r["added_on_write"] for r in checks], [["weekly"], [], ["weekly"]]
        )
        self.assertEqual(checks[0]["writer"]["repeated_from_write"], ["weekly"])
        self.assertFalse(checks[0]["repeated_from_write"])
        self.assertEqual(checks[2]["repeated_from_write"], ["weekly"])
        self.assertEqual(issues, ["unsupported_write_condition"])

    def test_corrected_body_does_not_erase_first_error(self):
        checks, issues = self.check(["周三", "周四"], ["每周三", "周四"], "周四")
        self.assertIn("unsupported_write_condition", issues)
        self.assertEqual(checks[1]["added_on_write"], [])

    def test_explicit_schedule(self):
        checks, issues = self.check(
            ["每周三", "每周四"], ["每周三", "每周四"], "每周四"
        )
        self.assertEqual(issues, [])
        self.assertTrue(all(not c["added_on_write"] for c in checks))
        self.assertEqual(checks[-1]["repeated_from_write"], [])

    def test_do_not_fill_missing_revision_from_current(self):
        checks, issues = self.check(["周三", "周四"], [None, "周四"], "周四")
        self.assertIn("missing_or_conflicting_version_body", issues)
        self.assertFalse(checks[0]["verified"])

    def test_inherit_only_supported_same_record_cadence(self):
        for edit in ("只改时刻为十点", "仅将时间改为十点", "改成十点，其余不变"):
            checks, issues = self.check(
                ["每周五九点", edit], ["每周五九点", "每周五十点"], "每周五十点"
            )
            self.assertEqual(issues, [])
            self.assertEqual(
                checks[-1]["schedule"], {"mode": "inherit", "effective": ["weekly"]}
            )
            self.assertEqual(checks[-1]["input"], [])
            self.assertEqual(checks[-1]["added_on_write"], [])
            self.assertEqual(checks[-1]["repeated_from_write"], [])
        _, issues = self.check(
            ["每周五九点", "只改时间为十点"], ["每周五九点", "周五十点"], "周五十点"
        )
        self.assertIn("missing_schedule", issues)

    def test_wrong_previous_body_never_authorizes_repeat(self):
        checks, issues = self.check(
            ["周五", "只改时刻为十点，其余不变"], ["每周五", "每周五十点"], "每周五十点"
        )
        self.assertIn("unsupported_write_condition", issues)
        self.assertEqual(
            [c["added_on_write"] for c in checks], [["weekly"], ["weekly"]]
        )

    def test_cancel_then_edit_again(self):
        for cancel in ("取消重复", "取消每周重复", "不再每周提醒"):
            prompts = ["每周三", cancel, "只改时刻为十点"]
            checks, issues = self.check(
                prompts, ["每周三", "周三", "周三十点"], "周三十点"
            )
            self.assertEqual(issues, [])
            self.assertEqual(checks[1]["schedule"]["mode"], "cancel")
            self.assertEqual(checks[2]["schedule"]["effective"], [])
            checks, issues = self.check(
                prompts, ["每周三", "每周三", "每周三十点"], "每周三十点"
            )
            self.assertIn("unsupported_write_condition", issues)
            self.assertEqual(checks[-1]["added_on_write"], ["weekly"])

    def test_indeterminate_cadence_requires_review(self):
        for edit in ("改到周五", "是否取消重复？", "每隔两周", "只改时间，但取消重复"):
            for value in ("周五", "每周五"):
                checks, issues = self.check(["每周三", edit], ["每周三", value], value)
                self.assertIn("schedule_review", issues)
                self.assertEqual(checks[-1]["schedule"]["mode"], "review")

    def test_no_inheritance_across_ids_or_version_gaps(self):
        from ten_score import schedule_for

        for key, version, expected in (("y", 2, 1), ("x", 3, 2), ("x", 2, 9)):
            write = {
                "id": key,
                "action": "correct",
                "version": version,
                "expected_version": expected,
            }
            schedule = schedule_for("只修改时刻", write, {("x", 1): {"weekly"}})
            self.assertEqual(schedule, {"mode": "review", "effective": []})

    def test_unchanged_day_is_not_obsolete(self):
        from ten_cases import answer_grade, obsolete_terms

        case = {"n": 6, "targets": [["周一", "08:20"], ["周一", "10:40"]]}
        self.assertEqual(obsolete_terms(case), ["08:20"])
        self.assertEqual(answer_grade(case, "每周一 10:40"), "pass")
        self.assertEqual(answer_grade(case, "每周一 08:20 和 10:40"), "partial")

    def test_cancel_and_replace_frequency(self):
        checks, issues = self.check(
            ["每周提醒", "取消每周提醒，改为每天 9 点"],
            ["每周提醒", "每天 9 点"],
            "每天 9 点",
        )
        self.assertFalse(issues)
        self.assertEqual(checks[-1]["schedule"]["effective"], ["daily"])
        _, issues = self.check(["每天 9 点"], ["9 点"], "9 点")
        self.assertIn("missing_schedule", issues)

    def test_only_clock_changes(self):
        for edit in ("把排练只改到 11 点", "只改排练时间到 12 点"):
            checks, issues = self.check(
                ["每周五排练", edit], ["每周五排练", "每周五排练"], "每周五排练"
            )
            self.assertFalse(issues)
            self.assertEqual(checks[-1]["schedule"]["mode"], "inherit")

    def test_unclear_recurrence_never_proves_inheritance(self):
        checks, issues = self.check(["是否每周五？"], ["每周五"], "每周五")
        self.assertEqual(checks[0]["schedule"]["mode"], "review")
        self.assertIn("schedule_review", issues)
        checks, issues = self.check(
            ["每周五", "只改时间"], ["每周五是否举行？", "每周五"], "每周五"
        )
        self.assertIn("schedule_review", issues)
        self.assertEqual(checks[1]["schedule"]["mode"], "review")
