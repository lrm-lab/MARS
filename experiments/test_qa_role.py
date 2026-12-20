"""Offline checks only. No preflight substitute is installed in the product."""

import json
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

import qa_role as qa
from qa_turn import parse_turn
from ten_stage import EvidenceError


class Roles(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        self.batch = str(uuid.uuid4())
        self.ids = {k: str(uuid.uuid4()) for k in qa.ACTIONS}
        self.base = {
            "environment": "staging",
            "commit": "a" * 40,
            "origin": "https://qa.invalid",
            "app": "qa",
            "workspace": "test",
        }

    def missing(self, missing):
        roles = {}
        log = self.d / "ops"
        for role, identity in self.ids.items():
            path = self.d / role
            roles[role] = {"id": identity, "launcher": str(path), "model": "synthetic"}
            result = dict(
                self.base,
                identity=identity,
                status=200,
                isolated=True,
                normal_login=missing != "reviewer",
                model_ready=True,
                model="synthetic",
                actions=[] if role == missing else sorted(qa.ACTIONS[role]),
            )
            path.write_text(f"""#!{sys.executable}
import json,sys
req=json.load(sys.stdin)
with open({str(log)!r},'a') as f: print({role!r},req['op'],file=f)
print(json.dumps({result!r}))
""")
            path.chmod(0o700)
        config = self.d / "config"
        config.write_text(
            json.dumps(dict(self.base, roles=roles, approved_synthetic_only=True))
        )
        dest = self.d / "run"
        p = subprocess.run(
            [
                sys.executable,
                str(qa.HERE / "mars_ten.py"),
                "staging",
                "--run",
                str(dest),
                "--config",
                str(config),
            ],
            capture_output=True,
            check=False,
            timeout=15,
        )
        summary = json.loads((dest / "report/summary.json").read_text())
        self.assertEqual(
            (
                p.returncode,
                summary["status"],
                summary["error"],
                summary["calls"]["ended"],
            ),
            (2, "not_run", missing.title() + "Unavailable", 0),
        )
        self.assertEqual(summary["cases"], ["not_run"] * 10)
        self.assertEqual(
            log.read_text().splitlines(),
            [
                r + " preflight"
                for r in ["reviewer", "observer", "reader"][
                    : 1 if missing == "reviewer" else 3
                ]
            ],
        )
        self.assertFalse(list(dest.glob("??/start.*")))

    def test_no_reader(self):
        self.missing("reader")

    def test_no_reviewer(self):
        self.missing("reviewer")

    def test_unbound(self):
        live = self.d / "live"
        live.touch(mode=0o600)
        cfg = dict(
            self.base,
            role="reader",
            identity=self.ids["reader"],
            deployment=str(live),
            expires=9999999999,
            enabled=True,
            dedicated_test_role=True,
        )
        with patch.object(qa, "execute") as execute:
            for roles, override in [
                (dict(self.ids, writer=self.ids["reader"]), {}),
                (self.ids, {"expires": 0}),
                (self.ids, {"enabled": False}),
                (self.ids, {"identity": self.ids["writer"]}),
                (self.ids, {"commit": "b" * 40}),
            ]:
                live.write_text(
                    json.dumps(
                        dict(
                            self.base,
                            roles=roles,
                            synthetic_only=True,
                            expires=9999999999,
                        )
                    )
                )
                with self.assertRaises(EvidenceError):
                    qa.verified({**cfg, **override}, cfg)
            execute.assert_not_called()

    def test_reject_control_writes(self):
        invoke = Mock()
        req = {
            "name": "qa.publish",
            "data": {"batch": self.batch, "title": "other"},
            "idempotency_key": self.batch + "-closed",
        }
        for role in self.ids:
            with self.assertRaises(EvidenceError):
                qa.control(role, req, invoke)
        invoke.assert_not_called()

    def test_reader_fixed(self):
        invoke = Mock(return_value={"status": 200})

        def play(cfg, op, prompt, dispatch):
            for action, data in [
                ("qa.publish", {}),
                ("memory.search", {"space": self.batch, "q": "x"}),
                ("memory.read", {"id": self.batch, "revision": 1}),
            ]:
                with self.assertRaises(EvidenceError):
                    dispatch(action, data)
            dispatch("memory.search", {"q": "x"})
            return {}

        with patch.object(qa, "run_pi", play):
            qa.turn(
                {"role": "reader", "app": "qa"},
                {
                    "prompt": "test",
                    "fresh": True,
                    "request_id": self.batch + "-B",
                    "tools": ["memory.search", "memory.read"],
                    "fixed": {"space": self.batch},
                },
                invoke,
            )
        self.assertEqual(invoke.call_count, 1)
        self.assertEqual(
            invoke.call_args.args[0]["data"], {"q": "x", "space": self.batch}
        )

    def test_schedule_rejection_does_not_consume_the_write(self):
        for step, prompt, invalid, valid in (
            ("A1", "周五 10:00 训练", "每周五 10:00 训练", "周五 10:00 训练"),
            ("A2", "改为每天 14:00 至 15:00，取消每周重复", "14:00 至 15:00", "每天 14:00 至 15:00"),
        ):
            invoke = Mock(return_value={"status": 200})
            fixed = dict(batch=self.batch, key="A1")
            if step == "A2":
                fixed.update(action="correct", expected_version=1)

            def play(cfg, op, text, dispatch):
                args = {"title": "Training"}
                if op == "correct":
                    args["reason"] = "rescheduled"
                with self.assertRaises(EvidenceError):
                    dispatch("qa.publish", dict(args, body=invalid, prompt=invalid))
                rejected = dispatch("qa.publish", dict(args, body=invalid))
                self.assertEqual(rejected["status"], 422)
                self.assertIn("recurrence", rejected["result"]["error"])
                invoke.assert_not_called()
                self.assertEqual(dispatch("qa.publish", dict(args, body=valid))["status"], 200)
                self.assertEqual(dispatch("qa.publish", dict(args, body=valid))["status"], 409)
                return {}

            with patch.object(qa, "run_pi", play):
                qa.turn({"role": "writer", "app": "qa"},
                        dict(prompt=prompt, fresh=True, request_id=self.batch + "-" + step,
                             tools=["qa.publish"], fixed=fixed), invoke)
            invoke.assert_called_once()
            self.assertEqual(invoke.call_args.args[0]["data"]["body"], valid)

    def test_single_write(self):
        invoke = Mock(return_value={"status": 200})

        def play(cfg, op, prompt, dispatch):
            self.assertEqual(
                [
                    dispatch("qa.publish", {"title": "a", "body": "b"})["status"]
                    for i in range(2)
                ],
                [200, 409],
            )
            return {}

        with patch.object(qa, "run_pi", play):
            qa.turn(
                {"role": "writer", "app": "qa"},
                {
                    "prompt": "test",
                    "fresh": True,
                    "request_id": self.batch + "-A1",
                    "tools": ["qa.publish"],
                    "fixed": {"batch": self.batch, "key": "A1"},
                },
                invoke,
            )
        self.assertEqual(invoke.call_count, 1)

    def test_missing_receipt(self):
        with self.assertRaises(EvidenceError):
            parse_turn(
                json.dumps({"type": "session", "id": "x"})
                + "\n"
                + json.dumps(
                    {
                        "type": "message_end",
                        "message": {
                            "role": "assistant",
                            "content": [{"type": "text", "text": "OK"}],
                            "model": "test",
                        },
                    }
                ),
                {"unmatched": {}},
                "test",
            )

    def test_wrong_page(self):
        with patch.object(qa, "execute") as execute:
            with self.assertRaises(EvidenceError):
                qa.browser(
                    {"role": "observer", "origin": self.base["origin"]},
                    "https://other.invalid/",
                )
            execute.assert_not_called()

    def test_cleanup_without_model(self):
        live = self.d / "live"
        live.touch(mode=0o600)
        role = "writer"
        identity = self.ids[role]
        cfg = dict(
            self.base,
            role=role,
            identity=identity,
            deployment=str(live),
            expires=9999999999,
            enabled=True,
            dedicated_test_role=True,
        )
        live.write_text(
            json.dumps(
                dict(
                    self.base,
                    roles=self.ids,
                    synthetic_only=True,
                    expires=9999999999,
                    ready={role: False},
                )
            )
        )
        who = {
            "ok": True,
            "data": {
                "serverConfirmed": True,
                "clientMode": "daemon-managed",
                "server": {"agent": {"id": identity}},
                "agentId": identity,
                "workspaceId": "test",
            },
        }
        manifest = {
            "ok": True,
            "data": {
                "app": "qa",
                "execution": {
                    "mode": "http_api",
                    "base_url": cfg["origin"] + "/coforge/actions",
                },
                "actions": [
                    {
                        "name": "qa.close",
                        "idempotency": "key_required",
                        "endpoint": {"path": "/qa/close", "method": "POST"},
                    }
                ],
            },
        }
        with patch.object(qa, "execute", side_effect=[who, manifest]) as execute:
            with self.assertRaises(EvidenceError):
                qa.verified(cfg, dict(cfg, op="preflight"))
            execute.assert_not_called()
            qa.verified(cfg, dict(cfg, op="action", name="qa.close"))
            self.assertEqual(execute.call_count, 2)
