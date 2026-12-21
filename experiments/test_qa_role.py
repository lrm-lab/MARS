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
from qa_evidence import role_digest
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

    def deployment(self):
        live = self.d / "deployment"
        proof = dict(web_build="1" * 9, image_digest="sha256:" + "b" * 64,
                     revision=self.base["commit"], health_status=200, expires=9999999999)
        self.base.update(web_build=proof["web_build"], image_digest=proof["image_digest"])
        live.write_text(json.dumps({**self.base, **proof, "roles": self.ids,
                                   "ready":dict.fromkeys(self.ids, True),
                                   "authorized":dict.fromkeys(self.ids, True),
                                   "synthetic_only":True}))
        live.chmod(0o600)
        self.base["deployment"] = str(live)
        return dict(proof, roles_sha256=role_digest(self.ids))

    def missing(self, missing, change=None):
        proof = self.deployment()
        if change:
            path = Path(self.base["deployment"])
            doc = json.loads(path.read_text())
            change(doc)
            path.write_text(json.dumps(doc))
        roles = {}
        log = self.d / "ops"
        log.write_text("")
        for role, identity in self.ids.items():
            path = self.d / role
            roles[role] = {"id": identity, "launcher": str(path), "model": "synthetic"}
            result = dict(
                self.base,
                identity=identity,
                status=200,
                isolated=True,
                deployment=proof, role=role, authorized=True, browser_closed=True,
                server_confirmed=missing != "unconfirmed",
                client_mode="external" if missing == "unmanaged" else "daemon-managed",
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
        error = "DeploymentUnavailable" if change else (
            "ObserverUnavailable" if missing in ("unmanaged", "unconfirmed")
            else missing.title() + "Unavailable"
        )
        self.assertEqual(
            (
                p.returncode,
                summary["status"],
                summary["error"],
                summary["calls"]["ended"],
            ),
            (2, "not_run", error, 0),
        )
        self.assertEqual(summary["cases"], ["not_run"] * 10)
        print("synthetic", missing, summary["error"], "rc", p.returncode,
              "not_run", summary["cases"].count("not_run"), "calls", summary["calls"]["ended"])
        self.assertEqual(
            log.read_text().splitlines(),
            [] if change else [
                r + " preflight"
                for r in ["reviewer", "observer", "reader"][
                    : 1 if missing == "reviewer" else 3 if missing == "reader" else 2
                ]
            ],
        )
        self.assertFalse(list(dest.glob("??/start.*")))

    def test_no_managed_runtime(self):
        self.missing("unmanaged")

    def test_unconfirmed_server_identity(self):
        self.missing("unconfirmed")

    def test_deployment_blocks_before_launch(self):
        for name, change in [
            ("missing image", lambda x: x.pop("image_digest")),
            ("wrong digest", lambda x: x.update(image_digest="sha256:" + "c"*64)),
            ("missing revision", lambda x: x.pop("revision")),
            ("wrong revision", lambda x: x.update(revision="c"*40)),
            ("web build", lambda x: x.update(web_build="f"*9)),
            ("health", lambda x: x.update(health_status=503)),
            ("expired", lambda x: x.update(expires=1)),
            ("no permissions", lambda x: x.pop("authorized")),
            ("writer denied", lambda x: x["authorized"].update(writer=False)),
            ("observer unready", lambda x: x["ready"].update(observer=False)),
            ("mixed roles", lambda x: x["roles"].update(reader=str(uuid.uuid4()))),
        ]:
            with self.subTest(reason=name), tempfile.TemporaryDirectory() as tmp:
                self.d = Path(tmp)
                self.missing(name, change)

    def test_worker_rejects_unmanaged_or_unconfirmed(self):
        self.deployment()
        for role in ("reader", "writer", "observer"):
            cfg = dict(self.base, role=role, identity=self.ids[role],
                       enabled=True, expires=9999999999, dedicated_test_role=True)
            for mode, confirmed in (("external", True), ("daemon-managed", False)):
                who = dict(ok=True, data=dict(clientMode=mode, serverConfirmed=confirmed))
                with self.subTest(role=role, mode=mode), patch.object(
                    qa, "execute", return_value=who
                ) as execute:
                    with self.assertRaises(EvidenceError):
                        qa.handle(cfg, dict(cfg, op="preflight"))
                    execute.assert_called_once_with(["coforge", "whoami", "--json"])

    def test_worker_reviewer_evidence(self):
        proof = self.deployment()
        cfg = dict(self.base, role="reviewer", identity=self.ids["reviewer"],
                   enabled=True, expires=9999999999, dedicated_test_role=True,
                   playwright="/pw", chromium="/browser", test_browser="/login.cjs")
        with patch.object(qa, "execute", return_value=dict(
            normal_login=True, browser_closed=True
        )) as execute:
            receipt = qa.handle(cfg, dict(cfg, op="preflight"))
            self.assertEqual(receipt["deployment"], proof)
            self.assertEqual(execute.call_args.args[1]["workspace"], cfg["workspace"])
            self.assertTrue(receipt["normal_login"] and receipt["browser_closed"])

    def test_recheck_before_next_batch(self):
        from ten_stage import Stage, DeploymentUnavailable
        proof = self.deployment()
        roles = {k: dict(id=v, model="synthetic") for k,v in self.ids.items()}
        config = self.d / "roles"
        config.write_text(json.dumps(dict(self.base, roles=roles, approved_synthetic_only=True)))
        client = Stage(self.d, config)
        def probe(role, op):
            self.assertEqual(op, "preflight")
            return dict(role=role, workspace="test", app="qa", deployment=proof,
                        authorized=True, server_confirmed=True, client_mode="daemon-managed",
                        isolated=True, status=200, model="synthetic", model_ready=True,
                        actions=sorted(qa.ACTIONS[role]), normal_login=True, browser_closed=True)
        client.invoke = lambda role, op: dict(probe(role, op), deployment=dict(proof, roles_sha256="x"))
        from ten_stage import ReviewerUnavailable
        with self.assertRaises(ReviewerUnavailable):
            client.preflight()
        client.invoke = Mock(side_effect=probe)
        self.assertEqual(client.preflight()["deployment"], proof)
        self.assertEqual(client.invoke.call_count, 4)
        client.action = Mock()
        path = Path(self.base["deployment"])
        doc = json.loads(path.read_text())
        doc["authorized"]["reader"] = False
        path.write_text(json.dumps(doc))
        with self.assertRaises(DeploymentUnavailable):
            client.begin({"batch": self.batch})
        client.action.assert_not_called()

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

    def test_authorization_after_preflight(self):
        self.deployment()
        path = Path(self.base["deployment"])
        live = json.loads(path.read_text())
        cfg = dict(self.base, role="reviewer", identity=self.ids["reviewer"],
                   enabled=True, expires=9999999999, dedicated_test_role=True)
        url = cfg["origin"] + "/coforge/qa/results?batch=" + self.batch
        with patch.object(qa, "browser", return_value=dict(
            normal_login=True, browser_closed=True
        )) as browser:
            qa.handle(cfg, dict(cfg, op="preflight"))
            for state in ("allow", "deny", "missing"):
                with self.subTest(state=state):
                    browser.reset_mock()
                    if state == "missing":
                        del live["authorized"]
                    else:
                        live["authorized"]["reviewer"] = state == "allow"
                    path.write_text(json.dumps(live))
                    req = dict(cfg, op="browser", url=url)
                    if state == "allow":
                        qa.handle(cfg, req)
                    else:
                        with self.assertRaises(EvidenceError):
                            qa.handle(cfg, req)
                    self.assertEqual(browser.call_count, int(state == "allow"))

    def test_normal_operations_require_explicit_authorization(self):
        self.deployment()
        path = Path(self.base["deployment"])
        live = json.loads(path.read_text())
        for role, op, name in (
            ("reader", "turn", None), ("writer", "turn", None),
            ("reader", "action", "memory.search"), ("writer", "action", "qa.start"),
            ("writer", "action", "qa.publish"), ("observer", "action", "qa.page"),
            ("observer", "browser", None), ("reviewer", "browser", None),
        ):
            cfg = dict(self.base, role=role, identity=self.ids[role],
                       enabled=True, expires=9999999999, dedicated_test_role=True)
            for state in (None, {}, {role: False}, {role: 1}, {role: "true"}):
                with self.subTest(role=role, op=op, name=name, state=state):
                    doc = dict(live, authorized=state)
                    if state is None:
                        del doc["authorized"]
                    path.write_text(json.dumps(doc))
                    with patch.object(qa, "execute") as execute, patch.object(qa, "browser") as browser:
                        with self.assertRaises(EvidenceError):
                            qa.handle(cfg, dict(cfg, op=op, name=name, url="unused"))
                        execute.assert_not_called()
                        browser.assert_not_called()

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
        manifest["data"]["actions"].append(
            {"name": "qa.status", "endpoint": {"path": "/qa/status", "method": "GET"}}
        )
        for state in (None, {"writer": False}):
            if state is not None:
                live.write_text(json.dumps(dict(json.loads(live.read_text()), authorized=state)))
            for name in ("qa.close", "qa.status"):
                req = dict(cfg, op="action", name=name, data={"batch": self.batch})
                if name == "qa.close":
                    req["idempotency_key"] = self.batch + "-close"
                with patch.object(qa, "execute", side_effect=[who, manifest]) as execute, patch.object(
                    qa, "app_invoke", return_value={"status": 200}
                ) as invoke:
                    self.assertEqual(qa.handle(cfg, req)["status"], 200)
                    self.assertEqual(execute.call_count, 2)
                    invoke.assert_called_once()
                with self.assertRaises(EvidenceError):
                    qa.handle(dict(cfg, enabled=False), req)
                with self.assertRaises(EvidenceError):
                    qa.handle(cfg, dict(req, identity=self.ids["reader"]))
