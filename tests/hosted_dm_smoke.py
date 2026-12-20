"""Exercise hosted.main on loopback with a synthetic pinned issuer and test-only storage."""
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import coforge_login_smoke as login
from coforge_identity_smoke import FixtureKeys, ec, jwt
from scoped_smoke import exchange
from deploy import hosted
from ledger import delegated_dm as dm, hosted_dm
from ledger.browser_spaces import BrowserSpaces
from ledger.coforge_app import MANIFEST_PATH, manifest
from ledger.coforge_identity import CoForgeVerifier

ORIGIN = "https://mars-staging.coforge.cn"
ISSUER = "https://staging.coforge.cn/oidc"
APP = "mars-staging"


class HostedDM(unittest.TestCase):
    def setUp(self):
        self.stack = stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.verifier = CoForgeVerifier(ISSUER, APP, keys=FixtureKeys(self.key.public_key()))
        self.catalog = login.SpaceCatalog(self.root, coforge=self.verifier)
        self.workspace, self.agent, self.owner, self.dm = [str(uuid4()) for _ in range(4)]
        self.user = BrowserSpaces(self.catalog, ISSUER, {"workspace_id": self.workspace, "sub": self.owner})
        self.space = self.user.create({"name": "Synthetic"})["space"]
        self.until = int(time()) + 120
        self.binding = dict(workspace=self.workspace, agent=self.agent, owner=self.owner, conversation=self.dm,
                            space=self.space, expires_at=self.until)
        self.env = dict(MARS_MODE="hosted", COFORGE_ISSUER=ISSUER, COFORGE_CLIENT_ID=APP, APP_ORIGIN=ORIGIN,
                        MARS_PERSONAL_CLIENTS="enabled", MARS_PERSONAL_ACCOUNTS=self.workspace+":"+self.owner,
                        MARS_DELEGATED_DM="enabled")
        self.file = self.root / "binding"
        self.secret = self.root / "fixture"
        self.secret.write_text("fixture")
        stack.enter_context(patch.object(hosted_dm, "BINDING", self.file))
        stack.enter_context(patch.object(hosted, "SECRET", self.secret))
        self.https = stack.enter_context(patch.object(dm, "HTTPSConnection"))
        self.status = self.https.return_value.getresponse.return_value.__enter__.return_value
        self.status.status = 200
        self.status.headers.get_content_type.return_value = "application/json"
        self.status.read.return_value = b'{"active":true}'

    def token(self, **changes):
        now = int(time())
        data = dict(iss=ISSUER, aud=APP, client_id=APP, type="agent", sub=self.agent, jti=str(uuid4()),
                    workspace_id=self.workspace, iat=now-1, exp=now+290, act={"sub": self.owner},
                    conversation={"kind": "dm", "id": self.dm},
                    delegation={"version": 1, "basis": "human_message", "context_id": str(uuid4())})
        return jwt.encode(dict(data, **changes), self.key, algorithm="ES256",
                          headers={"typ": "at+jwt", "kid": "fixture"})

    def boot(self, run):
        self.file.write_text(json.dumps(self.binding))
        case = self

        class LocalServer(ThreadingHTTPServer):
            def __init__(self, address, handler):
                case.assertEqual(address, ("0.0.0.0", hosted.PORT))
                super().__init__(("127.0.0.1", 0), handler)
                self.server_address = address  # same dispatch as hosted, socket stays on loopback

            def serve_forever(self):
                worker = Thread(target=super().serve_forever, args=(0.01,), daemon=True)
                worker.start()
                try:
                    case.host = "http://127.0.0.1:" + str(self.server_port)
                    case.server = self
                    run()
                finally:
                    self.shutdown()
                    worker.join()

        with patch.dict(os.environ, self.env, clear=True), patch.object(sys, "argv", ["hosted.py"]), \
                patch.object(hosted, "ThreadingHTTPServer", LocalServer), patch.object(os, "umask"), \
                patch.object(hosted, "CoForgeVerifier", return_value=self.verifier), \
                patch.object(hosted, "open_catalog", return_value=self.catalog):
            hosted.main()

    def actions(self):
        code, app = exchange(self.host, MANIFEST_PATH)
        self.assertEqual(code, 200)
        for value in self.binding.values():
            self.assertNotIn(str(value), json.dumps(app))
        return [a["name"] for a in app["actions"] if a["name"].startswith("personal.")]

    def call(self, expect=200, *, token=None, suffix="", data=None):
        code, result = exchange(self.host, dm.ENTRIES+suffix, token or self.token(), data,
                                headers={"Idempotency-Key": "retry"} if data and not suffix else {})
        self.assertEqual(code, expect, result)
        if code != 200:
            self.assertEqual(set(result), {"error"})
        return result

    def test_hosted_off(self):
        del self.env["MARS_DELEGATED_DM"]
        self.catalog.dm_receiver = object()  # never dispatch a loopback fixture on the managed address

        def run():
            self.assertEqual(exchange(self.host, MANIFEST_PATH), (200, manifest(ORIGIN)))
            self.call(404)
            self.https.assert_not_called()
        self.boot(run)

    def test_hosted_actions_and_binding(self):
        def run():
            self.assertEqual(self.actions(), ["personal.search", "personal.read", "personal.remember", "personal.revise"])
            for change in (dict(act=None), dict(sub=str(uuid4())), dict(act={"sub": str(uuid4())}),
                           dict(conversation={"kind": "dm", "id": str(uuid4())})):
                self.call(403, token=self.token(**change))
            self.https.assert_not_called()
            data = {"title": "fixture", "body": "test-one"}
            saved = self.call(data=data)
            self.assertEqual(saved["space"], self.space)
            self.assertEqual(self.call(data=data), saved)
            path = "/" + saved["id"]
            self.assertEqual(self.call(suffix="?q=fixture")["items"][0]["id"], saved["id"])
            self.call(suffix=path, data=dict(action="correct", expected_version=1, body="test-two", reason="change"))
            self.assertEqual(self.call(suffix=path)["version"], 2)
            self.assertEqual(self.https.call_count, 10)
            for call in self.https.call_args_list:
                self.assertEqual(call.args, ("staging.coforge.cn", 443))
            for call in self.https.return_value.request.call_args_list:
                self.assertEqual(call.args[:2], ("POST", dm.STATUS))
                self.assertTrue(call.args[3]["Authorization"] == self.server.browser_login.client_auth)
            self.status.read.return_value = b'{"active":false,"reason":"inactive"}'
            self.call(403, suffix=path)
            self.status.status = 503
            self.call(503, suffix=path)
        self.boot(run)

    def test_hosted_wrong_space(self):
        other = BrowserSpaces(self.catalog, ISSUER, {"workspace_id": self.workspace, "sub": str(uuid4())})
        self.binding["space"] = other.create({"name": "Other"})["space"]
        self.boot(lambda: self.call(403, data=dict(title="bad", body="bad")))

    def test_hosted_expiry_during_write(self):
        def run():
            self.assertEqual(len(self.actions()), 4)
            clock = self.until - 1

            def reply(size):
                nonlocal clock
                if self.https.call_count == 2:
                    clock = self.until
                return b'{"active":true}'

            self.status.read.side_effect = reply
            with patch.object(dm, "time", lambda: clock), patch.object(hosted_dm, "time", lambda: clock):
                self.call(403, data=dict(title="fixture", body="rollback"))
                self.assertEqual(self.actions(), [])
                self.call(403)
                self.assertEqual(self.https.call_count, 2)
            self.assertEqual(self.call()["items"], [])
            self.assertEqual(self.call(data=dict(title="fixture", body="retry"))["version"], 1)
        self.boot(run)

    def test_hosted_close_during_final_snapshot(self):
        def run():
            clock = self.until - 1
            original = dm.personal_devices.snapshot

            def snapshot(*args):
                nonlocal clock
                result = original(*args)
                if self.https.call_count == 2:
                    clock = self.until
                return result

            with patch.object(dm, "time", lambda: clock), patch.object(dm.personal_devices, "snapshot", snapshot):
                self.call(403)
                self.assertEqual(self.https.call_count, 2)
        self.boot(run)

    def probe(self):
        portal = self.root / "portal"
        portal.mkdir(exist_ok=True)
        (portal / "index.html").write_text("fixture")
        with patch.object(hosted, "PORTAL", portal), patch.object(hosted, "PORT", self.server.server_port), \
                patch.object(sys, "argv", ["hosted.py", "check"]):
            hosted.main()

    def test_hosted_health_before_and_after_expiry(self):
        def run():
            self.probe()
            with patch.object(hosted_dm, "time", return_value=self.until):
                self.probe()
        self.boot(run)

    def test_hosted_health_expiry_after_response(self):
        def run():
            clock = self.until - 1
            decode = json.load
            received = []

            def cross(response):
                nonlocal clock
                value = decode(response)
                received.append(value)
                clock = self.until
                return received[0]  # Replay the original response on the next probe.

            with patch.object(hosted_dm, "time", lambda: clock), patch.object(json, "load", cross):
                self.probe()
                self.assertEqual(len(received), 1)
                self.assertEqual(len(received[0]["actions"]), 7)
                # Replaying the same seven actions in a new, expired probe must fail.
                with self.assertRaisesRegex(SystemExit, "Unexpected MARS application manifest"):
                    self.probe()
                self.assertEqual(received[1], manifest(ORIGIN))
        self.boot(run)

    def test_hosted_health_expiry_before_handler(self):
        def run():
            clock = self.until - 1
            respond = hosted.HostedHandler.respond

            def cross(handler):
                nonlocal clock
                if handler.path == MANIFEST_PATH:
                    clock = self.until
                return respond(handler)

            with patch.object(hosted_dm, "time", lambda: clock), patch.object(hosted.HostedHandler, "respond", cross):
                self.probe()
                self.assertEqual(clock, self.until)
        self.boot(run)

    def test_hosted_health_rejects_wrong_manifest(self):
        def run():
            decode = json.load
            clock = self.until - 1

            def altered(response):
                nonlocal clock
                value = decode(response)
                clock = self.until
                value["actions"].pop()
                return value

            with patch.object(hosted_dm, "time", lambda: clock), patch.object(json, "load", altered), \
                    self.assertRaisesRegex(SystemExit, "Unexpected MARS application manifest"):
                self.probe()
            with patch.object(hosted_dm, "time", return_value=self.until - 1), \
                    patch.object(json, "load", return_value=manifest(ORIGIN)), \
                    self.assertRaisesRegex(SystemExit, "Unexpected MARS application manifest"):
                self.probe()
        self.boot(run)

    def test_hosted_config(self):
        app = manifest(ORIGIN)
        accounts = {(self.workspace, self.owner)}
        for change in (dict(MARS_MODE="registration"), dict(MARS_DELEGATED_DM="true"),
                       dict(COFORGE_ISSUER="https://other.test/oidc"), dict(COFORGE_CLIENT_ID="other"),
                       dict(MARS_PRIVATE_TRIAL="enabled")):
            with self.assertRaises(ValueError):
                hosted_dm.configure(dict(self.env, **change), app, accounts)
        for change in (dict(owner=str(uuid4())), dict(conversation="*"), dict(expires_at=True),
                       dict(expires_at=int(time())+90000), dict(url="https://other.test")):
            self.file.write_text(json.dumps(dict(self.binding, **change)))
            with self.assertRaises(ValueError):
                hosted_dm.configure(self.env, app, accounts)
        self.file.write_text('{"owner":"a","owner":"b"}')
        with self.assertRaises(ValueError):
            hosted_dm.configure(self.env, app, accounts)
        with self.assertRaises(ValueError):
            hosted_dm.configure(self.env, app, set())


if __name__ == "__main__":
    unittest.main()
