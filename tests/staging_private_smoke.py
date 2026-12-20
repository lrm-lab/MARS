"""Signed Agent HTTP events against isolated hosted storage. Never use live credentials."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from types import SimpleNamespace
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from scoped_smoke import exchange, scoped_server
from coforge_identity_smoke import FixtureKeys
import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from deploy.hosted import HostedHandler
from ledger import hosted_graph
from ledger.browser_spaces import BrowserSpaces
from ledger.coforge_app import APP_PREFIX, MANIFEST_PATH, manifest
from ledger.coforge_identity import CoForgeVerifier
from ledger.scoped import SpaceCatalog
from ledger.staging_private import ISSUER, PREFIX, configure

ORIGIN = "https://mars-staging.coforge.cn"
CLIENT = "mars-staging"
ENV = dict(MARS_MODE="hosted", MARS_PRIVATE_TRIAL="enabled", COFORGE_ISSUER=ISSUER, COFORGE_CLIENT_ID=CLIENT)


def uid():
    return str(uuid4())


class Trial(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(TemporaryDirectory())
        self.key = ec.generate_private_key(ec.SECP256R1())
        verifier = CoForgeVerifier(ISSUER, CLIENT, keys=FixtureKeys(self.key.public_key()))
        self.catalog = SpaceCatalog(directory, coforge=verifier)
        self.workspace, self.owner, self.agent, self.peer = uid(), uid(), uid(), uid()
        self.profile = {"workspace_id": self.workspace, "sub": self.owner}
        login = SimpleNamespace(origin=ORIGIN, verifier=verifier, current=lambda cookie: self.profile)
        self.browser = BrowserSpaces(self.catalog, ISSUER, self.profile)
        self.space = self.browser.create({"name": "Only QA"})["space"]
        self.group = self.browser.create({"name": "Test", "kind": "shared"})["space"]
        self.row = dict(workspace=self.workspace, owner=self.owner, agent=self.agent, space=self.space,
                        group=self.group, expires_at=int(time()) + 600)
        self.path = Path(directory) / "trial.json"
        self.path.write_text(json.dumps([self.row]))
        self.app = manifest(ORIGIN)
        self.catalog.private_trial = configure(ENV, self.app, self.path)
        self.endpoint = stack.enter_context(scoped_server(self.catalog, self.app, login, handler=HostedHandler))
        self.grant(self.agent, "agent", "write")
        self.grant(self.agent, "app_agent", "read")
        self.grant(self.peer, "app_agent", "read")

    def grant(self, who, kind, role):
        self.browser.grant(self.group, dict(member=who, kind=kind, role=role))

    def token(self, **changes):
        now = int(time())
        claims = dict(iss=ISSUER, aud=CLIENT, sub=self.agent, client_id=CLIENT, type="agent",
                      workspace_id=self.workspace, iat=now - 1, exp=now + 299)
        return jwt.encode({**claims, **changes}, self.key, algorithm="ES256", headers={"typ":"at+jwt","kid":"fixture"})

    def call(self, path, data=None, *, status=200, token=None, key=None, browser=False):
        headers = {"Content-Type": "application/json"}
        if browser:
            headers.update({"Origin": ORIGIN, "X-MARS-Member": self.owner, "X-MARS-Workspace": self.workspace})
        else:
            headers["Authorization"] = "Bearer " + (self.token() if token is None else token)
        if key:
            headers["Idempotency-Key"] = key
        request = Request(self.endpoint + path, headers=headers,
                          data=None if data is None else json.dumps(data).encode())
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            result = json.load(response)
            if os.environ.get("MARS_TRIAL_EVENTS") == "1":
                print(json.dumps(dict(method=request.get_method(), path=path, input=data,
                                      status=response.code, result=result), ensure_ascii=False))
            self.assertEqual(response.code, status, result)
            return result

    def remember(self, body="我要去马尔代夫旅游", key="msg-1", **kw):
        return self.call(PREFIX+"remember", {"body": body}, key=key, **kw)

    def recall(self, text="旅游", **kw):
        return self.call(PREFIX+"recall?"+urlencode({"q":text}), **kw).get("items")

    def test_manifest_and_default(self):
        self.assertEqual(self.call(MANIFEST_PATH), self.app)
        self.assertEqual([a["name"] for a in self.app["actions"]][3:],
                         ["private.remember", "private.recall", "private.revise"])
        plain = manifest(ORIGIN)
        self.catalog.private_trial = configure({}, plain)
        self.assertEqual(len(plain["actions"]), 3)
        self.remember(status=404)
        self.recall(status=404)
        for change in ({"COFORGE_ISSUER":"https://example.test/oidc"}, {"COFORGE_CLIENT_ID":"other"},
                       {"MARS_MODE":"registration"}, {"MARS_PRIVATE_TRIAL":"typo"}):
            with self.assertRaises(ValueError):
                configure({**ENV, **change}, plain, self.path)
        with self.assertRaises(ValueError):
            configure(ENV, manifest("https://example.test"), self.path)
        for rows in ([], [self.row,self.row], [self.row,dict(self.row,agent=uid())],
                     [dict(self.row,expires_at=int(time())+90000)], [dict(self.row,agent="*")]):
            self.path.write_text(json.dumps(rows))
            with self.assertRaises(ValueError):
                configure(ENV, plain, self.path)

    def test_graph_and_private_trial_are_independent(self):
        route = f"{APP_PREFIX}/spaces/{self.group}/graph"
        self.call(route, status=404)
        entry = self.remember("PrivateAtlas -> visits -> Orion")["id"]
        env = dict(ENV, MARS_GRAPH_GROUPS=self.group)
        self.catalog.graph_groups = hosted_graph.configure(env, self.app)
        self.assertEqual(len(self.call(MANIFEST_PATH)["actions"]), 7)
        self.assertEqual(self.recall("PrivateAtlas")[0]["id"], entry)
        self.assertEqual(self.call(route)["sources"], [])
        peer = self.token(sub=self.peer)
        self.assertEqual(self.call(route, token=peer)["nodes"], [])
        self.recall("PrivateAtlas", token=peer, status=403)
        self.grant(self.agent, "agent", None)
        self.recall("PrivateAtlas", status=403)
        self.assertEqual(self.call(route)["sources"], [])

        self.app.update(manifest(ORIGIN))
        del env["MARS_PRIVATE_TRIAL"]
        self.catalog.private_trial = configure(env, self.app)
        self.catalog.graph_groups = hosted_graph.configure(env, self.app)
        self.assertEqual([a["name"] for a in self.call(MANIFEST_PATH)["actions"]][3:], ["graph.query"])
        self.recall("PrivateAtlas", status=404)
        self.remember(status=404)
        self.grant(self.agent, "app_agent", None)
        self.call(route, status=403)
        self.assertEqual(self.call(route, token=peer)["sources"], [])

    def test_wrong_principal_and_grants(self):
        for fields in ({"sub":self.peer}, {"workspace_id":uid()}, {"type":"user"}, {"iss":ORIGIN},
                       {"aud":"another"}, {"exp":1}, {"mars_context":"{}"}):
            self.remember(token=self.token(**fields), status=403)
            self.recall(token=self.token(**fields), status=403)
        self.remember(token="invalid", status=403)
        self.call(PREFIX+"remember", {"body":"test","agent":self.agent}, key="x",status=400)
        self.call(PREFIX+"recall?q=test&space="+self.space,status=400)
        self.remember(key=None,status=400)
        self.assertEqual(self.recall(), [])
        self.remember()
        for field, invalid in (("owner",uid()), ("group", self.space), ("space",self.group), ("expires_at",1)):
            self.catalog.private_trial[self.agent] = dict(self.row, **{field:invalid})
            self.recall(status=403)
            self.remember(status=403)
        self.catalog.private_trial[self.agent] = self.row
        for kind, role in (("agent","read"), ("agent",None), ("app_agent",None)):
            self.grant(self.agent, kind, role)
            self.recall(status=403)
            self.remember(status=403)
            self.grant(self.agent, kind, "read" if kind == "app_agent" else "write")

    def test_correction_withdrawal_and_replay(self):
        first = self.remember()
        self.assertEqual(self.remember(), first)
        self.remember("other", status=409)
        self.assertEqual([item["id"] for item in self.recall()], [first["id"]])
        change = dict(id=first["id"], expected_version=1, reason="计划变更", action="correct", body="我要去京都旅游")
        self.assertEqual(self.call(PREFIX+"revise",change)["version"],2)
        self.call(PREFIX+"revise",change,status=409)
        self.assertFalse(self.recall("马尔代夫"))
        self.assertEqual(self.recall()[0]["body"], change["body"])
        drop = dict(id=first["id"],expected_version=2,action="withdraw",reason="取消")
        self.assertEqual(self.call(PREFIX+"revise",drop)["state"],"withdrawn")
        self.remember(status=409)
        self.assertFalse(self.recall())
        self.call(PREFIX+"revise",change,status=404)

    def test_two_agents_and_unrelated_owner_notes(self):
        private = self.remember()["id"]
        other = self.catalog.store(self.space).save({"title":"旅游","body":"只在网页"})["id"]
        self.assertEqual([item["id"] for item in self.recall()], [private])
        change = dict(action="withdraw",expected_version=1,reason="取消")
        self.call(PREFIX+"revise", dict(change,id=other),status=404)
        second = self.browser.create({"name":"QA B"})["space"]
        self.grant(self.peer,"agent","write")
        self.catalog.private_trial[self.peer] = dict(self.row,agent=self.peer,space=second)
        token = self.token(sub=self.peer)
        self.assertFalse(self.recall(token=token))
        self.call(PREFIX+"revise", dict(change,id=private),token=token,status=404)
        self.assertNotEqual(self.remember(token=token)["id"], private)
        self.assertEqual([item["id"] for item in self.recall()], [private])

    def test_owner_publication_and_independent_revocation(self):
        note = self.remember()["id"]
        token = self.token(sub=self.peer)
        route = f"/coforge/personal-spaces/{self.space}/publications/{note}"
        search = APP_PREFIX + f"/spaces/{self.group}/entries"
        self.call(APP_PREFIX+f"/spaces/{self.space}/entries",token=token,status=403)
        self.call(search,{"body":"test"},token=token,status=404)
        self.remember(token=token,status=403)
        draft = dict(target=self.group,title="旅游",body="目的地是马尔代夫")
        preview = self.call(route,draft,browser=True)
        self.assertEqual(self.call(search,token=token)["items"],[])
        result = self.call(route,dict(draft,confirmation=preview["confirmation"]),browser=True)
        read = search+"/"+result["entry"]
        hit = self.call(search+"?"+urlencode({"q":"旅游"}),token=token)["items"][0]
        self.assertEqual(hit["id"],result["entry"])
        item = self.call(read,token=token)
        self.assertEqual(item["body"],draft["body"])
        self.assertEqual(item["provenance"]["revision"],1)
        for hidden in (note,self.space,"我要去马尔代夫旅游"):
            self.assertNotIn(hidden,json.dumps([hit,item],ensure_ascii=False))
        self.grant(self.peer,"app_agent",None)
        self.call(read,token=token,status=403)
        self.call(search,token=token,status=403)
        self.call(read)
        drop = dict(action="withdraw",expected_version=1,reason="取消")
        self.call(PREFIX+"revise",dict(drop,id=note))
        self.assertEqual(self.call(read)["body"],draft["body"])
        withdrawal = dict(drop,target=self.group,entry=result["entry"])
        preview = self.call(route,withdrawal,browser=True)
        self.call(route,dict(withdrawal,confirmation=preview["confirmation"]),browser=True)
        self.call(read,status=404)
        self.assertFalse(self.call(search)["items"])

    def extend(self):
        self.app.update(manifest(ORIGIN))
        self.catalog.private_trial = configure(dict(ENV, MARS_PRIVATE_TOOLS="enabled"), self.app, self.path)

    def test_extended_gate_and_grants(self):
        self.call(PREFIX+"working", status=404)
        for env in ({"MARS_PRIVATE_TOOLS":"enabled"}, dict(ENV, MARS_PRIVATE_TOOLS="disabled")):
            with self.assertRaises(ValueError):
                configure(env, manifest(ORIGIN), self.path)
        self.extend()
        self.assertEqual(len(self.call(MANIFEST_PATH)["actions"]), 12)
        self.call(PREFIX+"working?space="+self.space, status=400)
        self.call(PREFIX+"read?id="+uid()+"&id="+uid(), status=400)
        self.call(PREFIX+"history?q=word&offset=-1", status=400)
        for path, data in [("working",None), ("read?id="+uid(),None), ("history?q=word",None),
                           ("synthesize",{}), ("propose",{}), ("publication?id="+uid(),None)]:
            for token in (self.token(sub=self.peer), self.token(workspace_id=uid()), self.token(type="user")):
                self.call(PREFIX+path, data, token=token, status=403)
            for kind, role in (("agent","write"), ("app_agent","read")):
                self.grant(self.agent, kind, None)
                self.call(PREFIX+path, data, status=403)
                self.grant(self.agent, kind, role)
        self.catalog.private_trial[self.agent]["expires_at"] = 1
        self.call(PREFIX+"history?q=word", status=403)
        self.app.update(manifest(ORIGIN))
        self.catalog.private_trial = configure(ENV, self.app, self.path)
        self.call(PREFIX+"working", status=404)

    def test_extended_read_history_and_working(self):
        self.extend()
        key = self.remember("oldword")["id"]
        other = self.catalog.store(self.space).save({"title":"oldword", "body":"browser-only"})["id"]
        for path in ("read?id="+other, "read?id="+other+"&version=1", "publication?id="+other):
            self.call(PREFIX+path, status=404)
        read = PREFIX+"read?id="+key
        self.assertEqual(self.call(read)["body"], "oldword")
        self.call(PREFIX+"revise", dict(id=key, expected_version=1, action="correct", body="newword", reason="edit"))
        self.assertEqual(self.call(read)["version"], 2)
        self.assertFalse(self.recall("oldword"))
        self.call(read+"&version=0", status=400)
        self.call(read+"&version=3", status=404)
        self.assertEqual(self.call(read+"&version=1")["state"], "historical")
        self.assertEqual([r["id"] for r in self.call(PREFIX+"working")["items"]], [key])
        self.call(PREFIX+"revise", dict(id=key, expected_version=2, action="withdraw", reason="cancel"))
        self.call(read, status=404)
        self.assertEqual(self.call(read+"&version=1")["head_state"], "withdrawn")
        history = self.call(PREFIX+"history?q=oldword")
        self.assertEqual([(r["id"],r["version"],r["state"]) for r in history["items"]], [(key,1,"historical")])
        self.assertEqual(self.call(PREFIX+"working")["items"], [])
        for n in range(9):
            self.remember("ranked "+str(n), "new-"+str(n))
        page = self.call(PREFIX+"history?q=ranked")
        self.assertEqual(page["next_offset"], 8)
        last = self.call(PREFIX+"history?q=ranked&offset=8")
        self.assertEqual(len(last["items"]), 1)
        self.assertNotIn(last["items"][0]["id"], [r["id"] for r in page["items"]])

    def test_extended_topic_requires_current_independent_evidence(self):
        self.extend()
        refs = [dict(id=self.remember(word, word)["id"], version=1) for word in ("Alpha","Beta","Gamma","alpha")]
        route = PREFIX+"synthesize"
        draft = dict(title="topic", sources=refs[:3])
        self.call(route, draft, status=400)
        self.call(route, dict(draft,sources=refs), key="t", status=400)
        self.call(route, dict(draft,sources=refs[:2]), key="t", status=400)
        self.call(route, dict(draft,sources=refs[:2]+[dict(id=uid(),version=1)]), key="t", status=404)
        result = self.call(route, draft, key="t")
        self.assertEqual(result["sources"], refs[:3])
        read = PREFIX+"read?id="+result["id"]
        self.assertEqual(self.call(read),result)
        self.assertEqual(self.call(route,draft,key="t"),result)
        self.call(route,dict(draft,title="another"),key="t",status=409)
        self.assertFalse(self.recall("topic"))
        self.call(PREFIX+"revise", dict(id=refs[0]["id"],expected_version=1,action="correct",body="delta",reason="edit"))
        self.call(read,status=409)
        self.call(route,draft,key="t",status=409)
        refs[0]["version"] = 2
        new = self.call(route,draft,key="new")
        self.call(PREFIX+"revise", dict(id=refs[1]["id"],expected_version=1,action="withdraw",reason="cancel"))
        self.call(PREFIX+"read?id="+new["id"],status=404)

    def test_proposal_handoff_rechecks_both_versions_and_audience(self):
        self.extend()
        key = self.remember("Monday")["id"]
        route = f"/coforge/personal-spaces/{self.space}/publications/{key}"
        payload = dict(id=key, expected_version=1, revision=0, action="publish", title="Plan", body="Monday")
        def propose():
            return self.call(PREFIX+"propose",payload)["proposal"]
        def rejected(draft):
            self.call(route,draft,browser=True,status=409)
        draft = propose()
        preview = self.call(route,draft,browser=True)
        self.call(PREFIX+"revise",dict(id=key,expected_version=1,action="correct",body="Friday",reason="edit"))
        rejected(draft)
        rejected(dict(draft,confirmation=preview["confirmation"]))
        rejected(dict(draft,context=dict(draft["context"],version=2)))
        payload.update(expected_version=2,body="Friday")
        draft = propose()
        rejected(dict(draft,proposal=dict(draft["proposal"],body="altered")))
        self.grant(self.peer,"app_agent",None)
        self.grant(uid(),"app_agent","read")
        rejected(draft)
        fresh = propose()
        preview = self.call(route,fresh,browser=True)
        manual = dict(target=self.group,title="Agenda",body="Thursday")
        direct = self.call(route,manual,browser=True)
        receipt = self.call(route,dict(manual,confirmation=direct["confirmation"]),browser=True)
        rejected(fresh)
        rejected(dict(fresh,confirmation=preview["confirmation"]))
        history = self.call(route,dict(target=self.group,history=True),browser=True)
        self.assertEqual(history["version"],1)
        self.assertEqual(history["items"][0]["body"],"Thursday")
        self.assertEqual(history["entry"],receipt["entry"])

    def test_agent_proposal_schedule_uses_bound_source(self):
        self.extend()
        key = self.remember("周五 09:00 训练")["id"]
        path = f"/coforge/personal-spaces/{self.space}/publications/{key}"
        data = dict(id=key, expected_version=1, revision=0, action="publish",
                    title="训练", body="周五 09:00 训练")

        def rejected(payload):
            self.call(PREFIX+"propose", payload, status=400)
            self.assertEqual(self.call(PREFIX+"publication?id="+key)["revision"], payload["revision"])

        def commit(payload):
            handoff = self.call(PREFIX+"propose", payload)["proposal"]
            preview = self.call(path, handoff, browser=True)
            return self.call(path, dict(handoff, confirmation=preview["confirmation"]), browser=True)

        rejected(dict(data, title="每周五训练"))
        rejected(dict(data, body="每周五训练"))
        rejected(dict(data, prompt="每周五训练"))
        first = commit(data)
        self.call(PREFIX+"revise", dict(id=key, expected_version=1, action="correct",
                                       body="每天 14:00 至 15:00 训练", reason="changed"))
        update = dict(data, action="correct", revision=1, expected_version=2, reason="updated")
        rejected(dict(update, body="14:00 至 15:00 训练"))
        second = commit(dict(update, body="每天 14:00 至 15:00 训练"))
        self.assertEqual((first["entry"], 2), (second["entry"], second["revision"]))
        drop = dict(id=key, action="withdraw", expected_version=2, revision=2, reason="cancelled")
        self.assertTrue(commit(drop)["withdrawn"])

    def test_extended_proposal_is_not_confirmation(self):
        self.extend()
        key = self.remember()["id"]
        route = f"/coforge/personal-spaces/{self.space}/publications/{key}"
        status = PREFIX+"publication?id="+key
        propose = PREFIX+"propose"
        self.assertFalse(self.call(status)["published"])
        data = dict(id=key, expected_version=1, revision=0, action="publish", title="Plan", body="Visit")
        for forbidden in (dict(target=uid()), dict(confirmation="x"), dict(owner=self.owner)):
            self.call(propose, dict(data, **forbidden), status=400)
        def confirm(payload):
            result = self.call(propose, payload)
            self.assertTrue(result["requires_publisher_confirmation"])
            for hidden in (self.owner,self.peer,self.agent,'"confirmation"', "马尔代夫"):
                self.assertNotIn(hidden,json.dumps(result,ensure_ascii=False))
            self.assertEqual(self.call(status)["revision"],payload["revision"])
            draft = result["proposal"]
            preview = self.call(route,draft,browser=True)
            self.assertEqual(preview["proposal_context"],draft["context"])
            confirmed = dict(draft,confirmation=preview["confirmation"])
            receipt = self.call(route,confirmed,browser=True)
            self.assertEqual(self.call(route,confirmed,browser=True),receipt)
            self.call(route,draft,browser=True,status=409)
            return receipt
        published = confirm(data)
        self.assertEqual(self.call(status)["entry"], published["entry"])
        self.call(propose,data,status=409)
        correct = dict(data, action="correct",revision=1,reason="edit",body="New visit")
        self.assertEqual(confirm(correct)["revision"],2)
        self.call(PREFIX+"revise",dict(id=key,expected_version=1,action="withdraw",reason="cancel"))
        self.call(propose,dict(correct,revision=2,expected_version=2),status=409)
        drop = dict(id=key,expected_version=2,action="withdraw",revision=2,reason="cancel")
        self.assertTrue(confirm(drop)["withdrawn"])
        self.assertFalse(self.call(status)["published"])
        self.call(propose,drop,status=409)


if __name__ == "__main__":
    unittest.main()
