"""Real local HTTP, synthetic signed identities, fake IdP and loopback status authority."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
from threading import Event, Thread
from time import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import coforge_login_smoke as login
from coforge_identity_smoke import APP, ISSUER, WORK, jwt
from scoped_smoke import exchange, scoped_server
from deploy.hosted import HostedHandler
from ledger import delegated_dm as dm, personal_devices, staging_private
from ledger.coforge_app import APP_PREFIX, manifest


class Status(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        valid = (self.path == "/api/oidc/agent-token/status" and not self.headers.get("Authorization")
                 and data.keys() == {"jti", "context_id"}
                 and (data["jti"], data["context_id"]) in self.server.pairs)
        self.server.calls.append(valid)
        outcome = self.server.queue.pop(0) if self.server.queue else self.server.default
        if valid and isinstance(outcome, Event):
            # Keep the socket open but send no response until the receiver times out.
            outcome.wait(4)
            return
        status, body = outcome if valid else (400, {})
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


ACTIVE = (200, {"active": True})
REVOKED = (200, {"active": False, "reason": "inactive"})


class DelegatedDM(unittest.TestCase):
    def setUp(self):
        ctx = login.BrowserLoginSmoke()
        self.addCleanup(ctx.doCleanups)
        ctx.setUp()
        self.catalog = ctx.catalog
        self.signing = ctx.provider.signing
        self.app = manifest(login.ORIGIN)
        self.host = self.enterContext(scoped_server(ctx.catalog, self.app, ctx.login, handler=HostedHandler))
        ctx.endpoint = self.host
        self.users = ("alice", "bob")
        self.agent = str(uuid4())
        self.web = {user: ctx.browser(user) for user in self.users}
        if os.environ.get("MARS_DM_EVENTS") == "1":
            fetch = ctx.fetch

            def logged(path, **kwargs):
                code, headers, result = fetch(path, **kwargs)
                # Never serialize cookies, pairing codes, grant IDs or authorization headers.
                summary = {k: result[k] for k in ("id", "version", "space", "source", "revoked") if k in result}
                print(json.dumps(dict(case=self._testMethodName, client=kwargs["member"]+"-web",
                                      path=path.partition("/clients")[0]+("/clients" if "/clients" in path else ""),
                                      method=kwargs["method"], status=code, result=summary)), flush=True)
                return code, headers, result

            ctx.fetch = logged
        self.spaces = {u: self.web[u]("", {"name": "Private"})["space"] for u in self.users}
        self.group = self.web["alice"]("", {"name": "Team", "kind": "shared"})["space"]
        self.catalog.personal_accounts = {(WORK, u) for u in self.users}
        server = self.status = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Status))
        server.calls, server.pairs, server.queue, server.default = [], set(), [], ACTIVE
        thread = Thread(target=lambda: server.serve_forever(0.01), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.scope = {u: (ISSUER, WORK, self.agent, u, "dm-" + u) for u in self.users}
        bindings = {self.scope[u]: self.spaces[u] for u in self.users}
        self.receiver = self.catalog.dm_receiver = dm.LocalReceiver(bindings, server.server_port)

    def tearDown(self):
        self.assertTrue(all(self.status.calls))

    def token(self, user="alice", plain=False, **updates):
        now = int(time())
        claims = dict(iss=ISSUER, aud=APP, client_id=APP, type="agent", sub=self.agent,
                      jti=str(uuid4()), workspace_id=WORK, iat=now-1, exp=now+290)
        if not plain:
            proof = dict(version=1, context_id=str(uuid4()), basis="human_message")
            self.status.pairs.add((claims["jti"], proof["context_id"]))
            claims.update(act={"sub": user}, conversation={"id": "dm-"+user, "kind": "dm"}, delegation=proof)
        return jwt.encode({**claims, **updates}, self.signing, algorithm="ES256",
                          headers={"typ": "at+jwt", "kid": "fixture"})

    def call(self, who, token, path, data=None, *, expect=200, idem=None):
        headers = {"Idempotency-Key": idem} if idem else {}
        before = len(self.status.calls)
        status, result = exchange(self.host, path, token, data, headers=headers)
        if os.environ.get("MARS_DM_EVENTS") == "1":
            print(json.dumps(dict(case=self._testMethodName, client=who, path=path, status=status,
                                  method="POST" if data else "GET", checks=len(self.status.calls)-before,
                                  result=result), ensure_ascii=False), flush=True)
        self.assertEqual(status, expect, result)
        if status == 200 and path.startswith(dm.PREFIX):
            self.assertEqual(len(self.status.calls)-before, 2)
        if expect != 200:
            self.assertEqual(result.keys(), {"error"})
        return result

    def personal(self, user="alice", suffix="", data=None, *, token=None, **kwargs):
        return self.call(user, token or self.token(user), dm.ENTRIES+suffix, data, **kwargs)

    def devices(self, user):
        space = self.spaces[user]
        for label in ("Pi", "Codex"):
            token = "mars_" + secrets.token_urlsafe(32)
            payload = dict(name=label, role="personal", code=personal_devices.pairing_code(space, token))
            grant = self.web[user](f"/{space}/clients", payload)
            yield user+"-"+label, token, "/v1/personal/"+space+"/entries", grant["credential"]

    def pair(self, client, key, version, marker, body, expect=200):
        name, token, path = client[:3]
        page = self.call(name, token, path+"?q="+marker, expect=expect)
        detail = self.call(name, token, path+"/"+key, expect=expect)
        if expect == 200:
            self.assertEqual([(r["id"], r["version"]) for r in page["items"]], [(key, version)])
            self.assertEqual((detail["id"], detail["version"], detail["body"]), (key, version, body))
            self.assertNotIn("source", detail)
            self.assertNotIn("links", detail)

    def test_dm_R11_two_people_one_agent(self):
        keys = {}
        for user in self.users:
            space = self.spaces[user]
            marker = user+"weekly"
            data = dict(title=marker, body=marker+" 周报用中文")
            first = self.personal(user, data=data, idem="weekly")
            key = keys[user] = first["id"]
            self.assertEqual((first["space"], first["version"]), (space, 1))
            self.assertEqual(self.personal(user, data=data, idem="weekly"), first)
            self.personal(user, data=dict(data, body="changed"), idem="weekly", expect=409)
            web = self.web[user]
            path = f"/{space}/entries/{key}"
            self.assertEqual(web(path)["source"], "coforge-dm")
            devices = list(self.devices(user))
            for client in devices:
                self.pair(client, key, 1, marker, data["body"])
            self.assertEqual(self.personal(user, "?q=unrelated")["items"], [])
            change = dict(action="correct", expected_version=1, reason="exception",
                          body=data["body"]+"，海外客户用英文")
            updated = self.personal(user, "/"+key, change)
            self.assertEqual((updated["id"], updated["version"]), (key, 2))
            self.personal(user, "/"+key, change, expect=409)
            self.assertEqual(web(path)["body"], change["body"])
            # A new explicitly approved DM, same account, new turn and token.
            new_id = "next-"+user
            self.receiver.bindings[(*self.scope[user][:-1], new_id)] = space
            fresh = self.token(user, conversation=dict(id=new_id, kind="dm"))
            self.pair((user, fresh, dm.ENTRIES), key, 2, marker, change["body"])
            for client in devices:
                self.pair(client, key, 2, marker, change["body"])
            self.assertEqual(self.personal(user, data=data, idem="weekly"), updated)
            self.assertEqual(web(path)["source"], "coforge-dm")
            web(path, dict(change, expected_version=2, body="final"))
            self.assertEqual(self.personal(user, "/"+key)["version"], 3)
        self.assertNotEqual(keys["alice"], keys["bob"])
        for user, other in (("alice", "bob"), ("bob", "alice")):
            self.assertEqual(self.personal(user, "?q="+other+"weekly")["items"], [])
            self.personal(user, "/"+keys[other], expect=404)
            self.personal(user, "/"+keys[other], change, expect=404)

    def test_dm_R20_device_and_turn_revoked_independently(self):
        clients, keys, tokens = {}, {}, {}
        for user in self.users:
            space = self.spaces[user]
            web = self.web[user]
            path = f"/{space}/entries"
            tokens[user] = self.token(user)
            clients[user] = [*self.devices(user), (user, tokens[user], dm.ENTRIES)]
            data = dict(title=user, body=user+" alpha", request_id=str(uuid4()))
            key = keys[user] = web(path, data)["id"]
            for client in clients[user]:
                self.pair(client, key, 1, user, data["body"])
            web(path+"/"+key, dict(action="correct", expected_version=1, reason="update", body=user+" beta"))
            for client in clients[user]:
                self.pair(client, key, 2, user, user+" beta")
        for user, other in (("alice", "bob"), ("bob", "alice")):
            for name, token, path, *_ in clients[user]:
                self.assertEqual(self.call(name, token, path+"?q="+other)["items"], [])
                self.call(name, token, path+"/"+keys[other], expect=404)
        pi, codex, agent = clients["alice"]
        space = self.spaces["alice"]
        self.web["alice"](f"/{space}/clients/{pi[3]}", method="DELETE")
        for user in self.users:
            for client in clients[user]:
                self.pair(client, keys[user], 2, user, user+" beta", 403 if client == pi else 200)
        self.status.default = REVOKED
        self.pair(agent, keys["alice"], 2, "alice", "", 403)
        self.pair(codex, keys["alice"], 2, "alice", "alice beta")

    def test_dm_app_status_transport(self):
        # Test only with the synthetic IdP. No outbound network or real App credentials.
        oidc = dm.BrowserLogin(login.ORIGIN, self.catalog.coforge, "fixture")
        with self.assertRaises(ValueError):
            dm.LocalReceiver(self.receiver.bindings, self.status.server_port, login=oidc)
        self.catalog.dm_receiver = dm.LocalReceiver(self.receiver.bindings, login=oidc)
        with patch.object(dm, "HTTPSConnection") as https:
            conn = https.return_value
            response = conn.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.headers.get_content_type.return_value = "application/json"
            response.read.return_value = b'{"active":true}'
            token = self.token()
            self.assertEqual(exchange(self.host, dm.ENTRIES, token)[0], 200)
            self.assertEqual(https.call_count, 2)
            self.assertEqual(conn.request.call_count, 2)
            for call in https.call_args_list:
                self.assertEqual(call.args, ("coforge.test", 443))
                self.assertEqual(call.kwargs, {"timeout": 1})
            for call in conn.request.call_args_list:
                method, path, body, headers = call.args
                self.assertEqual((method, path), ("POST", dm.STATUS))
                self.assertEqual(set(json.loads(body)), {"jti", "context_id"})
                self.assertTrue(headers.get("Authorization") == oidc.client_auth)
            for code in (302, 401):
                response.status = code
                self.assertEqual(exchange(self.host, dm.ENTRIES, token)[0], 503)
            self.assertEqual(https.call_count, 4)
            oidc.verifier = object()
            self.assertEqual(exchange(self.host, dm.ENTRIES, token)[0], 503)
            self.assertEqual(https.call_count, 4)
        self.assertFalse(self.status.calls)

    def test_dm_explicit_binding_and_scope_only(self):
        self.catalog.dm_receiver = None
        self.personal(expect=404)
        self.catalog.dm_receiver = self.receiver
        self.personal(token=self.token(plain=True), expect=403)
        now = int(time())
        for changed in (dict(iss="https://other.test/oidc"), dict(aud="other"), dict(client_id="other"),
                        dict(sub="other"), dict(workspace_id="other"), dict(act={"sub": "bob"}),
                        dict(conversation={"id": "other", "kind": "dm"}), dict(act=None),
                        dict(conversation={"id": "dm-alice", "kind": "group_dm"}),
                        dict(conversation={"id": "dm-alice", "kind": "dm", "thread_root_id": "x"}),
                        dict(mars_context={}), dict(iat=now-120, exp=now-1), dict(jti=""),
                        dict(delegation=dict(version=True, context_id="x", basis="human_message")),
                        dict(delegation=dict(version=1, context_id="x", basis="task_assignee"))):
            self.personal(token=self.token(**changed), expect=403)
        self.assertFalse(self.status.calls)
        self.personal(suffix="?space="+self.spaces["bob"], expect=400)
        self.personal(data=dict(title="x", body="x", owner="bob"), idem="a", expect=400)
        self.personal(data=dict(title="x", body="x", source=""), idem="a", expect=400)
        self.personal(data=dict(title="x", body="x"), expect=400)
        for target in (self.spaces["bob"], self.group):
            self.receiver.bindings[self.scope["alice"]] = target
            self.personal(expect=403)
            self.personal(data=dict(title="x", body="x"), idem="a", expect=403)
        self.receiver.bindings[self.scope["alice"]] = self.spaces["alice"]
        self.catalog.personal_accounts.clear()
        self.personal(expect=403)

    def test_dm_status_uncached_strict_and_write_rollback(self):
        token = self.token()
        data = dict(title="marker", body="original")
        self.status.queue = [ACTIVE, REVOKED]
        self.personal(data=data, token=token, idem="save", expect=403)
        self.assertEqual(self.personal(token=token)["items"], [])
        data["body"] = "committed"
        key = self.personal(data=data, token=token, idem="save")["id"]
        for result in (REVOKED, (200, {"active": False, "reason": "expired"})):
            self.status.default = result
            self.personal(suffix="/"+key, token=token, expect=403)
        for result in ((200, {"active": 1}), (200, {"active": True, "extra": 1}),
                       (200, b'{"active":false,"active":true}'), (200, b"bad"),
                       (200, b" "*1030), (503, {}), (302, {"active": True})):
            self.status.default = result
            self.personal(token=token, expect=503)
        self.status.default = ACTIVE
        self.status.queue = [ACTIVE, REVOKED]
        self.personal(suffix="/"+key, token=token, expect=403)
        self.status.queue = [ACTIVE, REVOKED]
        change = dict(action="correct", body="cancelled", reason="revision", expected_version=1)
        self.personal(suffix="/"+key, data=change, token=token, expect=403)
        detail = self.personal(suffix="/"+key, token=token)
        self.assertEqual((detail["body"], detail["version"]), ("committed", 1))
        self.status.queue = [ACTIVE, REVOKED]
        self.personal(suffix="/"+str(uuid4()), token=token, expect=403)
        self.status.shutdown()
        self.status.server_close()
        self.personal(token=token, expect=503)

    def test_dm_status_timeout_rolls_back(self):
        def delayed(**kwargs):
            pause = Event()
            self.status.queue = [ACTIVE, pause]
            before = len(self.status.calls)
            try:
                result = self.personal(expect=503, **kwargs)
                self.assertEqual(result["error"], "Delegation status unavailable")
                self.assertEqual(len(self.status.calls)-before, 2)
            finally:
                pause.set()

        delayed(data=dict(title="draft", body="lost"), idem="retry")
        self.assertEqual(self.personal()["items"], [])
        # Different data would conflict if the original creation receipt survived.
        first = self.personal(data=dict(title="kept", body="initial"), idem="retry")
        path = "/"+first["id"]
        change = dict(action="correct", expected_version=1, reason="edit", body="lost")
        delayed(suffix=path, data=change)
        detail = self.personal(suffix=path)
        self.assertEqual((detail["body"], detail["version"]), ("initial", 1))
        changed = self.personal(suffix=path, data=dict(change, body="final"))
        self.assertEqual((changed["id"], changed["version"]), (first["id"], 2))

    def test_dm_old_trial_and_groups_are_independent(self):
        space = self.spaces["alice"]
        store = self.catalog.store(space)
        with store.connect(write=True) as db:
            trial = staging_private.remember(store, db, "qa-"+uuid4().hex, {"body": "trialmarker"}, "trial")
        key = trial["id"]
        self.personal(suffix="/"+key, expect=404)
        self.personal(suffix="/"+key, data=dict(action="withdraw", reason="test", expected_version=1), expect=404)
        self.assertEqual(self.personal(suffix="?q=trialmarker")["items"], [])
        pi = next(self.devices("alice"))
        self.call(*pi[:2], pi[2]+"/"+key, expect=404)
        self.assertEqual(self.call(*pi[:3])["items"], [])
        group = APP_PREFIX+"/spaces/"+self.group+"/entries"
        self.call("agent", self.token(), group, expect=403)
        self.web["alice"](f"/{self.group}/members", dict(kind="app_agent", member=self.agent, role="read"))
        for plain in (True, False):
            self.assertEqual(self.call("agent", self.token(plain=plain), group)["items"], [])
        self.personal(token=self.token(plain=True), expect=403)
        self.call("agent", self.token(), APP_PREFIX+"/spaces/"+space+"/entries", expect=403)

    def test_dm_web_created_note_correct_and_withdraw(self):
        space = self.spaces["alice"]
        web = self.web["alice"]
        marker = dict(title="Approved", body="Initial", request_id=str(uuid4()))
        key = web(f"/{space}/entries", marker)["id"]
        self.personal(suffix="/"+key, data=dict(action="correct", body="Current", expected_version=1, reason="edit"))
        self.assertEqual(web(f"/{space}/entries/{key}")["body"], "Current")
        pi = next(self.devices("alice"))
        self.pair(pi, key, 2, "Approved", "Current")
        self.personal(suffix="/"+key, data=dict(action="withdraw", expected_version=2, reason="withdraw"))
        self.personal(suffix="/"+key, expect=404)
        self.call(*pi[:2], pi[2]+"/"+key, expect=404)
        self.assertEqual(self.call(*pi[:3])["items"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
