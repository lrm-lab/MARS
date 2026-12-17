"""Owner confirmation, independent devices and revocation on hosted HTTP and MCP."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
from uuid import uuid4

import coforge_login_smoke as login
from scoped_smoke import exchange, scoped_server
from scoped_mcp_smoke import call_tools, CLIENT
from deploy.hosted import HostedHandler
from ledger import personal_devices
from ledger.browser_spaces import BrowserSpaces
from ledger.coforge_app import manifest, APP_PREFIX
from ledger.protocol import space_credential


class PersonalDevices(TestCase):
    def setUp(self):
        ctx = login.BrowserLoginSmoke()
        self.addCleanup(ctx.doCleanups)
        ctx.setUp()
        self.catalog = ctx.catalog
        self.host = self.enterContext(scoped_server(self.catalog, manifest(login.ORIGIN), ctx.login,
                                                    handler=HostedHandler))
        ctx.endpoint = self.host
        self.alice, self.bob = ctx.browser("alice"), ctx.browser("bob")
        self.app = ctx.app_token(str(uuid4()))
        self.owner = BrowserSpaces(self.catalog, login.ISSUER, dict(workspace_id="workspace-a", sub="alice"))
        self.space, self.other = [owner("", {"name": "Private"})["space"] for owner in (self.alice, self.bob)]
        self.group = self.alice("", {"kind": "shared", "name": "Team"})["space"]
        self.path = f"/{self.space}/entries"
        self.clients = f"/{self.space}/clients"
        self.route = "/v1/personal" + self.path
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.catalog.personal_accounts = {("workspace-a","alice"),("workspace-a","bob")}

    def device(self, name, space=None):
        target = self.root / name
        cmd = [sys.executable, str(CLIENT), "--pair", self.host, space or self.space, str(target)]
        code = subprocess.check_output(cmd, text=True).strip()
        token = space_credential(target / "device.token")
        self.assertNotIn(token, code)
        self.assertNotIn(token, (target / "profile.json").read_text())
        return dict(name=name, role="personal", code=code), token, target / "profile.json"

    def test_gate_and_account(self):
        data, token, _ = self.device("Pi")
        self.catalog.personal_accounts = frozenset()
        self.alice(self.clients, data, expected=404)
        self.assertEqual(exchange(self.host, self.route, token)[0], 404)
        self.catalog.personal_accounts = {("workspace-a","alice"),("workspace-a","bob")}
        self.alice(self.clients, data, member="bob", expected=412)
        self.alice(self.clients, dict(data, code="bad"), expected=400)
        self.alice(f"/{self.group}/clients", data, expected=404)
        self.bob(self.clients, data, expected=404)
        self.bob(f"/{self.other}/clients", data, expected=400)
        self.assertEqual(exchange(self.host, self.route, token)[0], 403)
        result = self.alice(self.clients, data)
        self.assertNotIn("token", result)
        self.alice(self.clients, data, expected=409)
        self.assertNotIn(data["code"], json.dumps(self.alice(self.clients)))
        legacy = self.alice(self.clients, dict(name="Local", role="read"))
        self.catalog.published_clients = True
        shared = self.alice(f"/{self.group}/clients", dict(name="Group", role="published"))
        for grant in (self.app, legacy["token"], shared["token"], data["code"]):
            self.assertEqual(exchange(self.host, self.route, grant)[0], 403)
        for path in (APP_PREFIX+"/spaces"+self.path, f"/v1/published/{self.group}/entries",
                     "/v1/spaces"+self.path, f"/v1/personal/{self.other}/entries"):
            self.assertIn(exchange(self.host, path, token)[0], (401,403,404))
        self.assertEqual(exchange(self.host, self.route, token, {"body":"no"})[0],404)
        self.assertEqual(exchange(self.host, self.route+"?include_history=1", token)[0],400)
        self.catalog.personal_accounts = frozenset()
        self.assertEqual(exchange(self.host, self.route, token)[0],404)

    def test_same_id_and_independent_devices(self):
        pi, first, pi_path = self.device("Pi")
        cx, second, cx_path = self.device("Codex")
        other, third, other_path = self.device("Other", self.other)
        grant = self.alice(self.clients, pi)
        self.alice(self.clients, cx)
        self.bob(f"/{self.other}/clients", other)
        payload = dict(title="Weekly", body="Review Monday", request_id=str(uuid4()))
        key = self.alice(self.path, payload)["id"]
        self.assertEqual(self.alice(self.path, payload)["id"], key)
        self.alice(self.path, dict(payload,body="Duplicate"), expected=409)
        other_key = self.bob(f"/{self.other}/entries", dict(payload,body="Only Bob"))["id"]
        path, route = self.path+"/"+key, self.route+"/"+key
        self.assertEqual(exchange(self.host, route, third)[0],403)
        self.assertEqual(exchange(self.host, f"/v1/personal/{self.other}/entries/{key}", third)[0],404)
        _, (own,) = call_tools(other_path, [("mars_read",dict(space="personal",id=other_key))])
        self.assertEqual(own["body"],"Only Bob")
        edit = dict(action="correct", expected_version=1, body="Review Friday",reason="move")
        self.bob(path, edit, expected=404)
        self.alice(path, edit, member="bob", expected=412)
        for version, day in ((1,"Monday"), (2,"Friday")):
            if version==2:
                self.assertEqual(self.alice(path, edit)["version"],2)
                self.alice(path, edit, expected=409)
                self.assertEqual(exchange(self.host,self.route+"?q=Monday",first)[1]["items"],[])
            self.assertEqual(self.alice(path)["version"],version)
            for profile in (pi_path,cx_path):
                tools, (page, detail) = call_tools(profile, [
                    ("mars_search",dict(space="personal",q=day)), ("mars_read",dict(space="personal",id=key))])
                self.assertEqual(tools, {"mars_spaces","mars_search","mars_read"})
                self.assertEqual([(i["id"],i["version"]) for i in page["items"]],[(key,version)])
                self.assertEqual((detail["id"],detail["version"],detail["body"]),(key,version,"Review "+day))
        self.assertEqual(exchange(self.host,route+"?version=1",first)[0],400)
        get = personal_devices.snapshot
        def revoke(*args):
            page = get(*args)
            self.owner.revoke(self.space, grant["credential"])
            return page
        with patch.object(personal_devices,"snapshot",revoke):
            status, response = exchange(self.host, self.route, first)
            self.assertEqual(status,403)
            self.assertNotIn("Friday",json.dumps(response))
        self.assertEqual(exchange(self.host,route,first)[0],403)
        self.assertEqual(exchange(self.host,route,second)[1]["version"],2)
        self.alice(path,dict(action="withdraw",expected_version=2,reason="cancel"))
        self.assertEqual(exchange(self.host,route,second)[0],404)
        self.assertEqual(exchange(self.host,self.route,second)[1]["items"],[])

    def test_limited_accounts_and_reapproval(self):
        workspace, member = str(uuid4()), str(uuid4())
        pair = workspace + ":" + member
        app = manifest("https://mars-staging.coforge.cn")
        env = dict(MARS_MODE="hosted", COFORGE_ISSUER="https://staging.coforge.cn/oidc",
                   COFORGE_CLIENT_ID="mars-staging", MARS_PERSONAL_CLIENTS="enabled",
                   MARS_PERSONAL_ACCOUNTS=pair)
        self.assertEqual(personal_devices.configure({}, app), frozenset())
        self.assertEqual(personal_devices.configure(env, app), {(workspace,member)})
        for value in ("", "*", workspace, pair+","+pair, pair+",", workspace+":*"):
            with self.assertRaises(ValueError):
                personal_devices.configure(dict(env,MARS_PERSONAL_ACCOUNTS=value), app)
        with self.assertRaises(ValueError):
            personal_devices.configure(env,manifest("https://mars.test"))
        data, token, _ = self.device("Pi")
        key = self.alice(self.path,dict(title="Weekly",body="Schedule",request_id=str(uuid4())))["id"]
        grant = self.alice(self.clients,data)
        self.catalog.personal_accounts = {("workspace-a","bob"),("workspace-b","alice")}
        self.assertNotIn("personal_clients",next(s for s in self.alice()["items"] if s["space"]==self.space))
        self.alice(self.clients,data,expected=404)
        self.alice(self.path+"/"+key,dict(action="withdraw",expected_version=1,reason="test"),expected=404)
        self.assertEqual(exchange(self.host,self.route,token)[0],403)
        self.assertEqual(exchange(self.host,self.route+"/"+key,token)[0],403)
        self.catalog.personal_accounts = {("workspace-a","alice")}
        self.assertTrue(self.owner.revoke(self.space,grant["credential"])["revoked"])
        self.assertEqual(exchange(self.host,self.route,token)[0],403)
        # Explicit reapproval creates a new grant for the same device secret.
        reapproved=self.alice(self.clients,data)
        self.assertNotEqual(reapproved["credential"],grant["credential"])
        self.assertEqual(exchange(self.host,self.route+"/"+key,token)[1]["id"],key)

    def test_revocation_beats_content_change_and_missing_record(self):
        data, token, _ = self.device("Pi")
        key = self.alice(self.path,dict(title="Weekly",body="Monday",request_id=str(uuid4())))["id"]
        original=personal_devices.snapshot
        for version,action in enumerate(("correct","withdraw"),1):
            grant = self.alice(self.clients,data)
            change=dict(action=action, expected_version=version,reason="test")
            if action=="correct":
                change["body"]="Friday"
            events=[]
            def change_then_revoke(*args):
                result=original(*args)
                if not events:
                    self.alice(self.path+"/"+key,change)
                    events.append(self.owner.revoke(self.space,grant["credential"])["revoked"])
                return result
            with patch.object(personal_devices,"snapshot",change_then_revoke):
                response=exchange(self.host,self.route+"/"+key,token)
            self.assertEqual(events,[True])
            self.assertEqual(response,(403,{"error":"Personal device denied"}))

    def test_long_body_correction(self):
        body="周报🚀"*4100
        key=self.alice(self.path,dict(title="Weekly",body=body,request_id=str(uuid4())))["id"]
        change=dict(action="correct",expected_version=1,body="Friday",reason="shorten")
        path=self.path+"/"+key
        self.alice(path,change,expected=409)
        self.alice(path,dict(change,expected_body_length=len(body)-1),expected=409)
        complete=dict(change,expected_body_length=len(body))
        self.assertEqual(self.alice(path,complete),dict(id=key,version=2,state="current"))
        self.alice(path,complete,expected=409)

    def test_trial_notes_excluded(self):
        data, token, _ = self.device("Pi")
        self.alice(self.clients, data)
        store=self.catalog.store(self.space)
        with store.connect(write=True) as db:
            key=store.save_entry(db,dict(source="qa-fixture",title="Hidden",body="Hidden"))
            db.execute("INSERT INTO scoped_creates VALUES (?,?,?)",(str(uuid4()),"fixture",key))
        self.assertEqual(exchange(self.host,self.route+"?q=Hidden",token)[1]["items"],[])
        self.assertEqual(exchange(self.host,self.route+"/"+key,token)[0],404)
        self.alice(self.path+"/"+key,dict(action="withdraw",expected_version=1,reason="test"),expected=404)


if __name__ == "__main__":
    main()
