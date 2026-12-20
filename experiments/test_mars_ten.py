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
