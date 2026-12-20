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
            hosted.main(**getattr(self, "hosted_options", {}))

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

    def pair(self, run):
        from secrets import token_urlsafe
        from time import monotonic
        from ledger.coforge_login import SESSION_COOKIE
        self.env["MARS_DEFAULT_PERSONAL"] = "enabled"
        self.dev, self.dev_dm = str(uuid4()), str(uuid4())
        self.binding = dict(workspace=self.workspace, owner=self.owner, expires_at=self.until, agents={
            "product": dict(agent=self.agent, conversation=self.dm),
            "development": dict(agent=self.dev, conversation=self.dev_dm)})
        self.note = dict(title="Weekly", body="周报 09:00", intent="remember")
        self.grants = f"/{self.space}/dm-agents"

        def session():
            browser = self.server.browser_login
            key = token_urlsafe(32)
            browser.retain(browser.sessions, key, monotonic()+60, ("fixture", self.owner))
            self.headers = {"Cookie": SESSION_COOKIE+"="+key, "Origin": ORIGIN,
                            "X-MARS-Workspace": self.workspace, "X-MARS-Member": self.owner}
            self.profile = dict(workspace_id=self.workspace, sub=self.owner, type="user", workspace_role="member")
            with patch.object(browser, "provider", side_effect=lambda *args: self.profile):
                run()
        self.boot(session)

    def web(self, suffix="", data=None, expect=200, **changes):
        headers = {**self.headers, **changes}
        code, result = exchange(self.host, "/coforge/personal-spaces"+suffix, data=data, headers=headers)
        self.assertEqual(code, expect, result)
        return result

    def confirm(self):
        self.assertTrue(self.web()["items"][0]["dm_agents"])
        view = self.web(self.grants)
        self.assertEqual(view["space"], self.space)
        self.assertEqual({(row["scope"], row["agent"], row["state"]) for row in view["items"]},
                         {("product", self.agent, "pending"), ("development", self.dev, "pending")})
        consent = dict(action="confirm", revision=view["revision"])
        result = self.web(self.grants, consent)
        self.assertEqual(result, self.web(self.grants))
        self.assertEqual([row["state"] for row in result["items"]], ["connected", "connected"])
        self.web(self.grants, consent, 409)
        return result

    def developer(self):
        return self.token(sub=self.dev, conversation=dict(kind="dm", id=self.dev_dm))

    def test_managed_pair_limits_reused_tokens_and_preserves_device(self):
        self.env.update(MARS_NOTE_ACCESS="enabled", MARS_PERSONAL_WRITES="enabled")
        roles = {}
        def status(**subject):
            return dict(subject, installed=True, enabled=subject["agent_id"] in roles,
                        spaces=roles.get(subject["agent_id"], {}))
        self.hosted_options = dict(agent_status=status)

        def run():
            grants = self.confirm()
            (device, _), _ = self.note_devices()
            a, b = self.token(), self.developer()
            self.call(403, token=a)
            self.call(403, token=a, data=self.note)
            roles[self.agent] = {str(uuid4()): "write"}
            self.call(403, token=a, data=self.note)
            roles[self.agent] = {self.space: "read"}
            self.call(403, token=a, data=self.note)
            self.assertEqual(self.call(token=a)["items"], [])
            self.call(403, token=b)
            route = self.route
            code, owned = exchange(self.host, route, device,
                                   dict(title="Personal", body="Synthetic", request_id=str(uuid4())))
            self.assertEqual(code, 200)
            key = owned["id"]
            self.call(404, token=a, suffix="/"+key)
            self.consent(key, self.agent)
            self.assertTrue(self.call(token=a, suffix="/"+key)["read_only"])
            roles[self.agent][self.space] = "write"
            edit = dict(action="correct", expected_version=1, reason="Correction", body="Changed")
            self.call(404, token=a, suffix="/"+key, data=edit)
            self.consent(key, self.agent, "revoke")
            self.call(404, token=a, suffix="/"+key)
            mine = self.call(token=a, data=self.note)["id"]
            self.call(403, token=self.token(workspace_id=str(uuid4())), data=self.note)
            with patch.object(self.catalog, "agent_status", side_effect=TimeoutError):
                self.call(503, token=a, suffix="/"+mine)
                self.call(503, token=a, suffix="/"+mine, data=edit)
            roles[self.agent][self.space] = "read"
            self.call(403, token=a, suffix="/"+mine, data=edit)
            self.assertEqual(self.call(token=a, suffix="/"+mine)["version"], 1)
            roles[self.dev] = {self.space: "read"}
            del roles[self.agent]
            self.call(403, token=a, suffix="/"+mine)
            self.call(403, token=a, data=self.note)
            self.assertEqual(self.call(token=b)["items"], [])
            self.web(self.grants, dict(action="revoke", agent=self.agent, revision=grants["revision"]))
            roles[self.agent] = {self.space: "write"}
            self.call(403, token=a)
            self.assertEqual(self.call(token=b)["items"], [])
            self.assertEqual(exchange(self.host, route+"/"+key, device)[1]["body"], "Synthetic")
        self.pair(run)

    def test_managed_pair_withdrawal_rolls_back_receipt(self):
        decisions = iter((True, False))
        def status(**subject):
            return dict(subject, installed=True, enabled=next(decisions, True), spaces={self.space: "write"})
        self.hosted_options = dict(agent_status=status)

        def run():
            self.confirm()
            a = self.token()
            self.call(403, token=a, data=self.note)
            self.assertEqual(self.call(token=a)["items"], [])
            item = self.call(token=a, data=dict(self.note, body="Retry"))
            self.assertEqual(item["version"], 1)
        self.pair(run)

    def test_owner_facts_respect_dm_source(self):
        def run():
            self.confirm()
            path = f"/{self.space}/entries"
            def draft(hour):
                return dict(self.note, body="周报的时间是"+hour)
            product = self.call(data=draft("09:00"))["id"]
            dev = self.call(token=self.developer(),data=draft("10:00"))["id"]
            mine = self.web(path,dict(title="Weekly",body=draft("08:00")["body"],request_id=str(uuid4())))["id"]
            def review(key, payload, expect=200):
                return self.web(path+"/"+key+"?review",payload,expect)
            def check(key, head, purpose, values, until=""):
                for axis in ("recorded","event"):
                    if until and axis=="event":
                        continue
                    t = review(key,dict(action="timeline",axis=axis,head=head,offset=0,until=until))
                    self.assertEqual((t["purpose"],t["total"]), (purpose,1))
                    fact = t["items"][0]
                    self.assertEqual(set(fact["values"]),set(values))
                    self.assertEqual(fact["disputed"],len(values)>1)
                return fact
            check(product,1,"product",["09:00"])
            check(dev,1,"development",["10:00"])
            check(mine,1,"owner",["08:00"])
            stamp = self.web(path+"/"+mine)["updated_at"]
            self.call(suffix="/"+product,data=dict(action="correct",expected_version=1,
                      reason="Later",title="New",body=draft("11:00")["body"]))
            check(product,2,"product",["11:00"])
            check(product,2,"product",["09:00"],stamp)
            check(dev,1,"development",["10:00"])
            code, _ = exchange(self.host,dm.ENTRIES,self.token(),draft("12:00"),
                               headers={"Idempotency-Key":str(uuid4())})
            self.assertEqual(code,200)
            fact = check(product,2,"product",["11:00","12:00"])
            self.assertEqual(len(fact["conflicts"]),1)
            pair = fact["conflicts"][0]
            choice = dict(head=2,conflict=pair["id"],revision=pair["revision"],resolution="newer_current")
            review(dev,dict(choice,head=1,action="preview"),409)
            preview = review(product,dict(choice,action="preview"))
            review(product,dict(choice,action="resolve",confirmation=preview["confirmation"]))
            check(product,2,"product",["12:00"])
            check(dev,1,"development",["10:00"])
            check(mine,1,"owner",["08:00"])
            before = review(product,dict(action="compare",head=2,version=1))
            self.assertEqual(before["purpose"],"product")
            restore = dict(action="restore",head=2,version=1,confirmation=before["confirmation"])
            review(product,dict(restore,source="development"),400)
            self.assertEqual(review(product,restore)["version"],3)
            row = self.call(suffix="/"+product)
            self.assertEqual((row["title"],row["body"],row["scope"]),("Weekly",draft("09:00")["body"],"product"))
            self.call(404,token=self.developer(),suffix="/"+product)
            check(product,3,"product",["09:00","12:00"])
            check(dev,1,"development",["10:00"])
        self.pair(run)

    def test_note_preview_changed_and_rollback(self):
        self.env.update(MARS_NOTE_ACCESS="enabled", MARS_PERSONAL_WRITES="enabled")

        def run():
            self.confirm()
            (pi, pc), (codex, _) = self.note_devices()
            key = self.web(f"/{self.space}/entries",dict(title="Weekly",body="Keep brief",request_id=str(uuid4())))["id"]
            initial = self.web(self.grants+"/"+key)
            edit = dict(action="correct",expected_version=1,reason="requested",body="New private text")
            self.assertEqual(exchange(self.host,self.route+"/"+key+"/revise",codex,edit)[0],200)
            self.consent(key,self.agent,view=initial,expect=409)
            self.call(404,suffix="/"+key)
            self.assertEqual(self.call(suffix="?q=Weekly")["items"],[])
            self.consent(key,self.agent)
            self.assertEqual(self.call(suffix="/"+key)["body"],edit["body"])
            self.assertEqual(self.call(suffix="?q=Weekly")["items"][0]["version"],2)
            self.consent(key,self.agent,"revoke")
            self.call(404,suffix="/"+key)
            self.assertEqual(self.call(suffix="?q=Weekly")["items"],[])
            product = self.call(data=self.note)["id"]
            self.consent(product,pc)
            url = self.route + "/" + product
            with patch("ledger.note_access.time",return_value=self.until):
                self.web(self.grants+"/"+key,expect=403)
                self.assertEqual(exchange(self.host,url+"/revise",pi,edit)[0],404)
            self.user.revoke(self.space,pc)
            self.assertEqual(exchange(self.host,url+"/revise",pi,edit)[0],403)
            self.assertEqual(self.call(suffix="/"+product)["version"],1)
        self.pair(run)

    def note_devices(self):
        from secrets import token_urlsafe
        from ledger.personal_devices import writer_code
        writers = []
        for name in ("Pi", "Codex"):
            token = "mars_" + token_urlsafe(32)
            client = self.web(f"/{self.space}/clients", dict(name=name, role="personal-write",
                                                             code=writer_code(self.space, token)))
            writers.append((token, client["credential"]))
        self.route = f"/v1/personal-write/{self.space}/entries"
        return writers

    def consent(self, key, recipient, action="allow", *, view=None, expect=200):
        path = self.grants + "/" + key
        view = view or self.web(path)
        return self.web(path, dict(action=action, recipient=recipient, permission=view["permission"],
                                   version=view["version"], revision=view["revision"]), expect)

    def test_note_roundtrip(self):
        self.env.update(MARS_NOTE_ACCESS="enabled", MARS_PERSONAL_WRITES="enabled")

        def run():
            self.confirm()
            (pi, pc), (codex, cc) = self.note_devices()
            self.assertTrue(self.web()["items"][0]["note_access"])
            for agent, peer, token, grant, other, hour in (
                    (self.token, self.developer, pi, pc, codex, "09:00"),
                    (self.developer, self.token, codex, cc, pi, "10:00")):
                original = self.call(data=dict(self.note, body="周报 " + hour), token=agent())
                key = original["id"]
                edit = dict(action="correct", expected_version=1, body="更正周报 " + hour, reason="requested")
                url = self.route + "/" + key
                def revise(who, data, status):
                    code, row = exchange(self.host, url + "/revise", who, data)
                    self.assertEqual(code, status, row)
                    if status == 200:
                        self.assertEqual((row["id"],row["version"]), (key,2))
                revise(token, edit, 404)
                self.consent(key, self.agent, expect=409)
                self.consent(key, grant)
                self.consent(key, grant, "revoke")
                revise(token, edit, 404)
                self.consent(key, grant)
                revise(other, edit, 404)
                revise(token, dict(action="withdraw", expected_version=1, reason="no"), 404)
                revise(token, edit, 200)
                revise(token, dict(edit,expected_version=2), 404)
                later = self.call(token=agent(), suffix="/"+key)
                self.assertEqual((later["id"], later["version"], later["body"]), (key,2,edit["body"]))
                self.assertEqual(exchange(self.host,url,other)[1]["body"],edit["body"])
                self.call(404, token=peer(), suffix="/"+key)
                self.assertNotIn(key, str(self.call(token=peer(), suffix="?q=Weekly")))
                self.assertFalse(any(i["active"] for i in self.web(self.grants+"/"+key)["items"]))
        self.pair(run)

    def test_note_read_one_version(self):
        self.env.update(MARS_NOTE_ACCESS="enabled", MARS_PERSONAL_WRITES="enabled")

        def run():
            grants = self.confirm()
            (pi, pc), (codex, _) = self.note_devices()
            def create(body):
                code, row = exchange(self.host,self.route,pi,dict(request_id=str(uuid4()),title="Weekly",body=body))
                self.assertEqual(code,200)
                return row["id"]
            key, other = create("Brief summaries"), create("Other secret")
            path = self.grants+"/"+key
            product = self.call(data=self.note)["id"]
            development = self.call(data=dict(self.note, body="周报 10:00"), token=self.developer())["id"]
            def check(visible, version=1):
                for agent, own in ((self.token,product),(self.developer,development)):
                    allowed = visible and own == product
                    if allowed:
                        item = self.call(suffix="/"+key, token=agent())
                        self.assertEqual((item["id"],item["version"],item["read_only"]), (key,version,True))
                    else:
                        self.call(404,suffix="/"+key,token=agent())
                    self.call(404,suffix="/"+other,token=agent())
                    for suffix in ("","?q=Weekly"):
                        rows = self.call(suffix=suffix,token=agent())["items"]
                        self.assertEqual({i["id"] for i in rows}, {own,key} if allowed else {own})
            check(False)
            initial = self.web(path)
            self.web(path, expect=401, Cookie="")
            self.web(path, expect=412, **{"X-MARS-Member": str(uuid4())})
            self.web(path, {}, 403, Origin="https://other.test")
            self.consent(key,pc,expect=409)
            self.consent(other,self.agent,view=initial,expect=409)
            self.consent(key,self.agent)
            check(True)
            edit = dict(action="correct",expected_version=1,reason="requested",body="Updated preference")
            self.call(404,suffix="/"+key,data=edit)
            self.call(404,suffix="/"+key,data=dict(action="withdraw",expected_version=1,reason="no"))
            self.consent(key,self.agent,"revoke")
            check(False)
            self.consent(key,self.agent,view=initial,expect=409)
            old = self.consent(key,self.agent)
            self.assertEqual(exchange(self.host,self.route+"/"+key+"/revise",codex,edit)[0],200)
            check(False)
            self.consent(key,self.agent,view=old,expect=409)
            self.consent(key,self.agent)
            check(True,2)
            self.web(self.grants,dict(action="revoke",agent=self.agent,revision=grants["revision"]))
            self.call(403,suffix="/"+key)
            self.call(404,token=self.developer(),suffix="/"+key)
        self.pair(run)

    def test_note_revoke_during_read(self):
        self.env.update(MARS_NOTE_ACCESS="enabled", MARS_PERSONAL_WRITES="enabled")

        def run():
            self.confirm()
            key = self.web(f"/{self.space}/entries",dict(title="Weekly",body="Keep brief",request_id=str(uuid4())))["id"]
            snapshot = dm.personal_devices.snapshot
            for suffix in ("/"+key,"?q=Weekly"):
                self.consent(key,self.agent)
                calls = 0
                def revoke(*args):
                    nonlocal calls
                    result = snapshot(*args)
                    calls += 1
                    if calls == 2:
                        self.consent(key,self.agent,"revoke")
                    return result
                with patch.object(dm.personal_devices,"snapshot",revoke):
                    self.call(403,suffix=suffix)
                self.assertEqual(calls,2)
                self.call(404,suffix="/"+key)
        self.pair(run)

    def test_pair_personal_writers_and_agent_preferences(self):
        from secrets import token_urlsafe
        from ledger.personal_devices import writer_code
        self.env["MARS_PERSONAL_WRITES"] = "enabled"

        def run():
            grants = self.confirm()
            route = f"/v1/personal-write/{self.space}/entries"
            devices = []
            for name in ("Pi", "Codex"):
                token = "mars_" + token_urlsafe(32)
                grant = self.web(f"/{self.space}/clients", dict(name=name, role="personal-write",
                                                              code=writer_code(self.space, token)))
                devices.append((token, grant["credential"]))
            note = dict(title="Weekly", body="摘要简短", request_id=str(uuid4()))
            code, common = exchange(self.host, route, devices[0][0], note)
            self.assertEqual(code, 200)
            self.assertEqual(exchange(self.host, route+"/"+common["id"], devices[1][0])[1]["body"], note["body"])
            self.call(403, token=devices[0][0], data=self.note)
            self.assertEqual(exchange(self.host, route, self.token(), note)[0], 403)
            product = self.call(data=self.note)
            development = self.call(data=dict(self.note, body="周报 10:00"), token=self.developer())
            for token, ref in ((self.token(), product), (self.developer(), development)):
                self.call(404, token=token, suffix="/"+common["id"])
                self.assertEqual([x["id"] for x in self.call(token=token)["items"]], [ref["id"]])
            for token, _ in devices:
                rows = exchange(self.host, route+"?q=Weekly", token)[1]["items"]
                self.assertEqual({r.get("scope"): r["id"] for r in rows},
                                 {None: common["id"], "product": product["id"], "development": development["id"]})
            self.web(self.grants, dict(action="revoke", agent=self.agent, revision=grants["revision"]))
            self.call(403, suffix="/"+product["id"])
            self.assertEqual(self.call(token=self.developer(), suffix="/"+development["id"])["version"], 1)
            self.user.revoke(self.space, devices[0][1])
            self.assertEqual(exchange(self.host, route, devices[0][0])[0], 403)
            self.assertEqual(exchange(self.host, route, devices[1][0], note), (200, common))
        self.pair(run)

    def test_pair_owner_only_and_no_implicit_grants(self):
        def run():
            self.call(403, data=self.note)
            self.assertEqual(self.web()["default_space"], self.space)
            self.call(403, data=self.note)
            self.call(403, token=self.developer(), data=self.note)
            self.https.assert_not_called()
            self.assertEqual(self.web(f"/{self.space}/entries")["items"], [])
            view = self.web(self.grants)
            self.assertNotIn(self.dm, json.dumps(view))
            confirm = dict(action="confirm", revision=view["revision"])
            self.web(self.grants, confirm, 401, Cookie="")
            self.web(self.grants, confirm, 403, Origin="https://other.test")
            for field in ("X-MARS-Member", "X-MARS-Workspace"):
                self.web(self.grants, confirm, 412, **{field: str(uuid4())})
                self.web(self.grants, confirm, 412, **{field: ""})
            self.web(self.grants, dict(confirm, agent=self.agent), 400)
            self.web(f"/{str(uuid4())}/dm-agents", confirm, 404)
            old = self.profile["workspace_id"]
            self.profile["workspace_id"] = str(uuid4())
            self.web(self.grants, confirm, 404, **{"X-MARS-Workspace": self.profile["workspace_id"]})
            self.profile["workspace_id"] = old
            self.confirm()
            for change in (dict(workspace_id=str(uuid4())), dict(act={"sub": str(uuid4())}),
                           dict(sub=self.dev), dict(conversation={"kind": "dm", "id": self.dev_dm})):
                self.call(403, token=self.token(**change), data=self.note)
            self.call(400, data=dict(title="Weekly", body="Not requested"))
            self.call(400, data=dict(self.note, intent="automatic"))
            self.call(400, data=dict(self.note, scope="development"))
            self.call(400, data=dict(self.note, tags=["development"]))
            self.call(400, suffix="?q=Weekly&scope=development")
            with self.catalog.store(self.space).connect() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM scoped_creates").fetchone()[0], 0)
            remember = next(a for a in exchange(self.host, MANIFEST_PATH)[1]["actions"]
                            if a["name"] == "personal.remember")
            self.assertIn("intent", remember["input_schema"]["required"])
            self.assertEqual(len(self.actions()), 4)
            self.probe()
        self.pair(run)

    def test_pair_product_development_same_title_key_and_independent_revocation(self):
        from concurrent.futures import ThreadPoolExecutor
        from ledger.personal_devices import pairing_code
        from secrets import token_urlsafe

        def run():
            grants = self.confirm()
            path = f"/{self.space}/entries"
            owner = self.web(path, dict(title="Weekly", body="Owner", request_id=str(uuid4())))["id"]
            dev = dict(self.note, body="周报 10:00")
            with ThreadPoolExecutor(max_workers=4) as pool:
                retries = list(pool.map(lambda _: self.call(data=self.note), range(4)))
            product = retries[0]
            self.assertEqual(retries, [product]*4)
            self.call(409, data=dev)
            development = self.call(token=self.developer(), data=dev)
            self.assertEqual(development, self.call(token=self.developer(), data=dev))
            self.assertEqual({product["space"], development["space"]}, {self.space})
            self.assertNotEqual(product["id"], development["id"])
            self.assertEqual(len(self.web(path)["items"]), 3)
            device = "mars_" + token_urlsafe(32)
            self.web(f"/{self.space}/clients", dict(name="Owner", role="personal",
                                                  code=pairing_code(self.space, device)))
            page = exchange(self.host, f"/v1/personal/{self.space}/entries?q=Weekly", device)[1]
            self.assertEqual({x.get("scope") for x in page["items"]}, {None, "product", "development"})
            correct = dict(action="correct", expected_version=1, body="Updated", reason="Change")
            withdraw = dict(action="withdraw", expected_version=1, reason="Delete")
            for token, scope, match, denied, body in (
                    (self.token(), "product", product, development, self.note["body"]),
                    (self.developer(), "development", development, product, dev["body"])):
                for suffix in ("", "?q=Weekly&limit=1"):
                    page = self.call(token=token, suffix=suffix)
                    self.assertEqual([(x["scope"], x["id"], x["excerpt"]) for x in page["items"]],
                                     [(scope, match["id"], body)])
                    self.assertIsNone(page["next_offset"])
                self.assertEqual(self.call(token=token, suffix="/"+match["id"])["body"], body)
                for key in (denied["id"], owner):
                    for change in (None, correct, withdraw):
                        self.call(404, token=token, suffix="/"+key, data=change)
            self.assertEqual(self.call(suffix="/"+product["id"], data=correct)["version"], 2)
            self.assertEqual(self.web(path+"/"+product["id"], dict(correct, expected_version=2))["version"], 3)
            self.assertEqual(self.call(suffix="/"+product["id"])["version"], 3)
            revoke = dict(action="revoke", agent=self.agent, revision=grants["revision"])
            old = self.token()
            result = self.web(self.grants, revoke)
            self.assertEqual({x["scope"]: x["state"] for x in result["items"]},
                             {"product": "revoked", "development": "connected"})
            self.web(self.grants, revoke, 409)
            self.web(self.grants, dict(action="confirm", revision=result["revision"]), 409)
            for token in (old, self.token()):
                self.call(403, token=token)
                self.call(403, token=token, suffix="/"+product["id"])
                self.call(403, token=token, data=self.note)
                self.call(403, token=token, suffix="/"+product["id"], data=correct)
            key = "/"+development["id"]
            self.assertEqual(self.call(token=self.developer(), suffix=key)["body"], dev["body"])
            self.assertEqual(self.call(token=self.developer(), suffix=key, data=withdraw)["state"], "withdrawn")
            self.call(409, token=self.developer(), data=dev)
            self.assertEqual(self.call(token=self.developer())["items"], [])
        self.pair(run)

    def test_pair_status_withdrawn_rolls_back_and_expiry_denies(self):
        from ledger import dm_grants

        def run():
            view = self.confirm()
            self.status.read.side_effect = [b'{"active":true}', b'{"active":false,"reason":"inactive"}']
            self.call(403, data=self.note)
            self.status.read.side_effect = None
            self.assertEqual(self.call()["items"], [])
            self.assertEqual(self.call(data=dict(self.note, body="Changed"))["version"], 1)
            with patch.object(dm_grants, "time", return_value=self.until), patch.object(dm, "time", return_value=self.until):
                self.assertEqual({x["state"] for x in self.web(self.grants)["items"]}, {"expired"})
                self.web(self.grants, dict(action="revoke", agent=self.agent, revision=view["revision"]), 403)
                self.call(403)
                self.call(403, token=self.developer(), data=self.note)
        self.pair(run)

    def test_pair_local_revoke_during_write_rolls_back_receipt(self):
        def run():
            view = self.confirm()

            def revoke(size):
                if self.https.call_count == 2:
                    self.web(self.grants, dict(action="revoke", agent=self.agent, revision=view["revision"]))
                return b'{"active":true}'

            self.status.read.side_effect = revoke
            self.call(403, data=self.note)
            with self.catalog.store(self.space).connect() as db:
                for table in ("entries", "scoped_creates", "versions"):
                    self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            self.call(403, data=self.note)
            self.assertEqual(self.call(token=self.developer(), data=dict(self.note, body="10:00"))["version"], 1)
        self.pair(run)

    def test_pair_revoke_during_final_read(self):
        def run():
            view = self.confirm()
            saved = self.call(data=self.note)
            snapshot = dm.personal_devices.snapshot
            calls = 0

            def removing(*args):
                nonlocal calls
                result = snapshot(*args)
                calls += 1
                if calls == 2:
                    self.web(self.grants, dict(action="revoke", agent=self.agent, revision=view["revision"]))
                return result

            with patch.object(dm.personal_devices, "snapshot", removing):
                self.call(403, suffix="/"+saved["id"])
            self.assertEqual(calls, 2)
            self.assertEqual(self.call(token=self.developer())["items"], [])
        self.pair(run)

    def test_pair_rebinding_or_changing_window_requires_new_consent(self):
        from dataclasses import replace
        from contextlib import closing

        def run():
            self.confirm()
            saved = self.call(data=self.note)
            pair = self.catalog.dm_pair
            changed = replace(pair, expires_at=self.until+1)
            with closing(self.catalog.connect()) as db:
                self.assertEqual({i["state"] for i in changed.view(db, self.space)["items"]}, {"pending"})
            single = hosted_dm.Window((ISSUER, self.workspace, self.agent, self.owner, self.dm),
                                      self.space, self.until)
            self.server.hosted_dm_receiver = single.receiver(self.server.browser_login)
            self.assertEqual(self.call()["items"], [])
            self.call(404, suffix="/"+saved["id"])
            self.call(404, suffix="/"+saved["id"], data=dict(action="withdraw", expected_version=1, reason="No"))
            for same in ("agent", "conversation"):
                original = self.binding["agents"]["development"][same]
                self.binding["agents"]["development"][same] = self.binding["agents"]["product"][same]
                self.file.write_text(json.dumps(self.binding))
                with self.assertRaises(ValueError):
                    hosted_dm.configure(self.env, manifest(ORIGIN), self.catalog.personal_accounts)
                self.binding["agents"]["development"][same] = original
        self.pair(run)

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
