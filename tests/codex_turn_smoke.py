"""Synthetic sibling hook and MCP requests. Never read session history."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from connectors.codex_mcp import respond
from ledger import codex_turn as turn


class TurnTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch("os.getppid", return_value=7241))
        self.enterContext(patch("tempfile.gettempdir", return_value=self.directory))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.session = str(uuid4())
        self.guard = turn.TurnGuard()
        self.handler = Mock(return_value={"ok": True})
        self.key = str(uuid4())

    def submit(self, prompt, session=None):
        session = session or self.session
        token = str(uuid4())
        turn.hook(
            {"hook_event_name": "UserPromptSubmit", "session_id": session, "turn_id": token, "prompt": prompt}
        )
        return {"x-codex-turn-metadata": {"session_id": session, "thread_id": session, "turn_id": token}}

    def rpc(self, meta, name, args):
        params = {"name": name, "arguments": args, "_meta": meta}
        return respond(
            {"id": 1, "method": "tools/call", "params": params}, guard=self.guard, call_tool=self.handler
        )["result"]

    def check(self, meta, expected, body="每周五", title="训练", **kwargs):
        n = self.handler.call_count
        name = "mars" if "space" in kwargs else "ledger"
        name += "_revise" if "action" in kwargs else "_remember"
        result = self.rpc(meta, name, dict(body=body, title=title, **kwargs))
        self.assertEqual(result["_meta"]["mars/schedule"], expected)
        blocked = expected in ("unsupported", "missing", "lost")
        self.assertEqual(bool(result.get("isError")), blocked)
        self.assertEqual(self.handler.call_count, n + int(not blocked))

    def read(self, meta, *, alias=None, version=1, args=None, **fields):
        self.handler.return_value = dict(
            id=self.key, version=version, title="private label", body="每天 09:00", **fields
        )
        params = {"id": self.key, **(args or {})}
        if alias:
            params["space"] = alias
        self.rpc(meta, "mars_read" if alias else "ledger_read", params)

    def test_one_off_evidence_round_trip(self):
        meta = self.submit("请记住周一 09:00 签收")
        self.check(meta, "unsupported", body="周一 09:00 签收，不重复")
        self.check(meta, "ok", body="周一 09:00 签收")
        self.check(self.submit("只执行一次 09:00 签收"), "ok", body="仅一次 09:00 签收")
        meta = self.submit("只改时间到 10:00")
        self.handler.return_value = dict(id=self.key, version=1, title="签收", body="仅一次 09:00 签收")
        self.rpc(meta, "ledger_read", {"id": self.key})
        edit = dict(id=self.key, expected_version=1, action="correct")
        self.check(meta, "lost", body="10:00 签收", **edit)
        self.check(meta, "ok", body="10:00 签收，不重复", **edit)

    def test_frozen_matrix(self):
        count = 0
        for case in json.loads(Path(__file__).with_name("schedule_cases.json").read_text()):
            for spec in case["checks"]:
                with self.subTest(case=case["case"], index=count):
                    meta = self.submit(spec["prompt"])
                    edit = {}
                    if previous := spec.get("previous"):
                        self.handler.return_value = dict(id=self.key, version=1, **previous)
                        self.rpc(meta, "ledger_read", {"id": self.key})
                        edit = {"action": "correct", "id": self.key, "expected_version": 1}
                    expected = "unavailable" if case["case"] == "S09" else spec["expected"]
                    self.check(meta, expected, spec["body"], spec["title"], **edit)
                count += 1
        self.assertEqual(count, 35)

    def test_session_and_parent(self):
        a = self.submit("周五训练")
        b = self.submit("每周五训练", str(uuid4()))
        for _ in range(2):
            self.check(b, "ok")
            self.check(a, "unsupported")
        with patch("os.getppid", return_value=os.getppid() + 1):
            self.check(a, "unavailable")
        with patch.dict(os.environ, MARS_PRIVATE_STARTUP="/other"):
            self.check(a, "unavailable")
        self.check(dict(a, threadId=str(uuid4())), "unavailable")
        with patch.dict(os.environ, CODEX_THREAD_ID=str(uuid4())):
            self.check(a, "unavailable")
        new = self.submit("每天 9点训练")
        self.check(a, "unavailable")
        self.check(new, "missing", body="9点训练")
        turn.hook(dict(hook_event_name="Stop", **a["x-codex-turn-metadata"]))
        self.check(new, "unsupported")
        turn.hook(dict(hook_event_name="Stop", **new["x-codex-turn-metadata"]))
        self.check(new, "unavailable")

    def test_privacy_and_expiry(self):
        meta = self.submit("NEVER_PERSIST 每天 09:00 至 10:00 训练")
        path = turn._slot(self.session)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        for text in ("NEVER_PERSIST", "09:00", "10:00", self.session, meta["x-codex-turn-metadata"]["turn_id"]):
            self.assertNotIn(text, path.read_text())
        os.utime(path, (0, 0))
        self.check(meta, "unavailable")
        self.submit("每天 09:00 训练，另记周五 16:00 接车")
        self.assertFalse(path.exists())
        self.submit("周五训练")
        turn.hook({"hook_event_name": "SessionEnd", "session_id": self.session})
        self.assertFalse(path.exists())

    def test_missing_input_and_no_model_override(self):
        meta = self.submit("周五训练")
        self.check(None, "unavailable", prompt="每周五", _meta=meta)
        self.check(meta, "unsupported", prompt="每周五", intent={"explicit": ["weekly"]})
        self.check(self.submit(None), "unavailable")
        self.check({"x-codex-turn-metadata": {}}, "unavailable")
        self.check(self.submit("周五训练"), "unsupported", body="周五", title="每周五")
        self.assertTrue(self.rpc(meta, "remember", {"body": "每周五"}).get("_meta"))

    def test_implicit_prior_exact_scope(self):
        meta = self.submit("只改时间到 14:00，周期不变")
        args = {"id": self.key, "action": "correct", "space": "alpha", "expected_version": 1}
        self.read(meta, alias="alpha")
        self.assertNotIn("private label", str(self.guard.reads))
        self.assertNotIn("09:00", str(self.guard.reads))
        for change in [
            {"space": "beta"},
            {"id": str(uuid4())},
            {"expected_version": 2},
            {"expected_version": "1"},
        ]:
            self.check(meta, "unsupported", body="每天 14:00", **{**args, **change})
        self.check(meta, "lost", body="14:00", **args)
        self.check(meta, "ok", body="每天 14:00", **args)
        self.check(meta, "unsupported", body="每天 14:00", **args)
        self.read(meta, alias="alpha")
        self.check(self.submit("只改时间到 14:00"), "unsupported", body="每天 14:00", **args)

    def test_no_history_or_partial_inheritance(self):
        meta = self.submit("只改时间到 14:00")
        for extra in [
            {"truncated": True},
            {"args": {"version": 1}},
            {"args": {"body_offset": 200}},
            {"args": {"original": True}},
        ]:
            self.read(meta, **extra)
            self.check(
                meta, "unsupported", body="每天 14:00", id=self.key, expected_version=1, action="correct"
            )

    def test_time_edit_needs_verified_read(self):
        for alias, version in [(None, 1), ("personal", 1), (None, "rev1")]:
            with self.subTest(alias=alias, version=version):
                meta = self.submit("只改时间到 14:00")
                args = dict(id=self.key, action="correct", expected_version=version)
                if alias:
                    args["space"] = alias
                self.check(meta, "unsupported", body="14:00", **args)
                self.read(meta, alias=alias, version="rev2" if isinstance(version, str) else 2)
                self.check(meta, "unsupported", body="14:00", **args)
                for extra in [
                    {"truncated": True}, {"next_body_offset": 100}, {"body_length": 100},
                    {"body_offset": 1}, {"args": {"version": version}}, {"args": {"body_offset": 1}},
                ]:
                    self.read(meta, alias=alias, version=version, **extra)
                    self.check(meta, "unsupported", body="14:00", **args)
                self.read(meta, alias=alias, version=version)
                self.check(meta, "lost", body="14:00", **args)
                self.check(meta, "ok", body="每天 14:00", **args)
                self.check(meta, "unsupported", body="14:00", **args)
                self.check(None, "unavailable", body="14:00", **args)

    def test_read_rule_is_limited_to_time_edits_that_can_inherit(self):
        args = dict(id=self.key, action="correct", expected_version=1)
        meta = self.submit("只改时间到 14:00")
        self.check(meta, "ok", body="14:00")
        self.handler.return_value = dict(id=self.key, version=1, title="训练", body="09:00")
        self.rpc(meta, "ledger_read", {"id": self.key})
        self.check(meta, "ok", body="14:00", **args)
        self.check(self.submit("调整训练地点"), "ok", body="操场", **args)
        self.check(self.submit("改为每周五 14:00"), "ok", body="每周五 14:00", **args)
        self.check(self.submit("取消每天，改为周五 14:00"), "ok", body="周五 14:00", **args)

    def test_private_revision_and_withdraw(self):
        meta = self.submit("只改时间到 14:00")
        self.read(meta, version="r1")
        self.check(meta, "lost", body="14:00", id=self.key, expected_version="r1", action="correct")
        with patch.object(turn.schedule, "check_snapshot", side_effect=AssertionError):
            result = self.rpc(
                meta, "ledger_revise", {"id": self.key, "expected_version": "r1", "action": "withdraw"}
            )
            self.assertNotIn("_meta", result)
            self.assertFalse(self.guard.reads)
        self.handler.side_effect = PermissionError("Permission denied")
        result = self.rpc(None, "ledger_remember", {"title": "x", "body": "x"})
        self.assertTrue(result["isError"])
        self.assertEqual(result["_meta"]["mars/schedule"], "unavailable")


if __name__ == "__main__":
    unittest.main()
