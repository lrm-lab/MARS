"""Owner confirmation, independent devices and revocation on hosted HTTP and MCP."""
from contextlib import closing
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

    def device(self, name, space=None, *, write=False):
        target = self.root / name
        cmd = [sys.executable, str(CLIENT), "--pair-write" if write else "--pair", self.host, space or self.space, str(target)]
        code = subprocess.check_output(cmd, text=True).strip()
        token = space_credential(target / "device.token")
        self.assertNotIn(token, code)
        self.assertNotIn(token, (target / "profile.json").read_text())
        return dict(name=name, role="personal-write" if write else "personal", code=code), token, target / "profile.json"

    def test_writer_gate_role_and_binding(self):
        p, token, _ = self.device("Writer", write=True)
        read, original, profile = self.device("Reader")
        route = "/v1/personal-write" + self.path
        body = dict(request_id=str(uuid4()), title="Note", body="Personal")
        self.alice(self.clients,p,expected=404)
        self.assertEqual(exchange(self.host,route,token,body)[0],404)
        self.catalog.personal_writes=True
        self.alice(self.clients,read)
        self.alice(self.clients,dict(read,role="personal-write"),expected=400)
        self.alice(self.clients,dict(p,role="personal"),expected=400)
        self.alice(self.clients,p,member="bob",expected=412)
        self.bob(self.clients,p,expected=404)
        self.bob(f"/{self.other}/clients",p,expected=400)
        self.alice(f"/{self.group}/clients",p,expected=404)
        self.assertEqual(exchange(self.host,route,token,body)[0],403)
        grant = self.alice(self.clients,p)
        self.assertEqual(grant["role"],"personal-write")
        self.alice(self.clients,p,expected=409)
        self.assertNotIn(p["code"],json.dumps(self.alice(self.clients)))
        for wrong in (original,self.app,p["code"],grant["credential"],self.alice(self.clients,dict(name="Old",role="write"))["token"]):
            self.assertEqual(exchange(self.host,route,wrong,body)[0],403)
        for other in (self.other,self.group):
            self.assertEqual(exchange(self.host,f"/v1/personal-write/{other}/entries",token,body)[0],403)
        self.assertEqual(exchange(self.host,self.route,token)[0],403)
        self.assertEqual(exchange(self.host,self.route,original)[0],200)
        self.assertNotIn("mars_remember",call_tools(profile,[])[0])
        for field in ("source","space","kind","tags","scope","target","owner"):
            self.assertEqual(exchange(self.host,route,token,dict(body,**{field:"x"}))[0],400)
        self.assertEqual(exchange(self.host,route+"?version=1",token,body)[0],404)
        with closing(self.catalog.connect()) as db,db:
            self.catalog.begin_write(db,self.space)
            check = personal_devices.require_writer
            who = self.owner.owner
            self.assertEqual(check(self.catalog,db,who,self.space,grant["credential"]),grant["credential"])
            for bad in (("other",*who[1:]),(who[0],"x",who[2]),(*who[:2],"bob")):
                with self.assertRaises(PermissionError):
                    check(self.catalog,db,bad,self.space,grant["credential"])
        # Simulate reassignment to another allowlisted account. The old device
        # must not follow the new owner even if the original Space ID remains.
        for account in ("carol", "alice"):
            self.catalog.personal_accounts.add(("workspace-a","carol"))
            with closing(self.catalog.connect()) as db,db:
                self.catalog.begin_write(db,self.space)
                db.execute("UPDATE browser_personal_spaces SET member=? WHERE space=?", (account,self.space))
            if account=="carol":
                self.assertEqual(exchange(self.host,route,token,body)[0],403)
                self.assertEqual(exchange(self.host,route,token)[0],403)
        self.catalog.personal_accounts={("workspace-b","alice")}
        self.assertEqual(exchange(self.host,route,token,body)[0],403)
        self.catalog.personal_accounts={("workspace-a","alice")}
        self.catalog.personal_writes=False
        self.assertEqual(exchange(self.host,route,token,body)[0],404)
        self.assertEqual(exchange(self.host,self.route,original)[1]["items"],[])
        self.assertTrue(self.owner.revoke(self.space,grant["credential"])["revoked"])
        self.catalog.personal_writes=True
        self.assertEqual(exchange(self.host,route,token,body)[0],403)

    def test_writer_both_directions(self):
        self.catalog.personal_writes=True
        devices = [self.device(name,write=True) for name in ("Pi","Codex")]
        grants = [self.alice(self.clients,d[0]) for d in devices]
        for sender, reader in (devices,devices[::-1]):
            new = dict(space="personal",request_id=str(uuid4()),title="Preference",body="Short")
            save = ("mars_remember",new)
            tools, (created,retry,changed) = call_tools(sender[2],[save,save,("mars_remember",dict(new,body="Changed"))])
            self.assertEqual(tools,{"mars_remember","mars_revise","mars_read","mars_search","mars_spaces"})
            self.assertEqual(created,retry)
            self.assertIn("409",changed)
            self.assertEqual(created["version"],1)
            ref = dict(space="personal",id=created["id"])
            edit = ("mars_revise",dict(ref,action="correct",expected_version=1,body="Brief",reason="Update"))
            read = ("mars_read",ref)
            _, (one,two,stale,detail) = call_tools(reader[2],[read,edit,edit,read])
            self.assertEqual((one["body"],one["version"]),("Short",1))
            self.assertEqual((two["id"],two["version"]),(ref["id"],2))
            self.assertIn("409",stale)
            self.assertEqual(detail["body"],"Brief")
            withdraw = ("mars_revise",dict(ref,action="withdraw",expected_version=2,reason="Forget"))
            _, (updated,gone,reused) = call_tools(sender[2],[read,withdraw,save])
            self.assertEqual(updated,detail)
            self.assertEqual((gone["state"],gone["version"]),("withdrawn",3))
            self.assertIn("409",reused)
            _, (missing,empty) = call_tools(reader[2],[read,("mars_search",dict(space="personal",q="Brief"))])
            self.assertIn("404",missing)
            self.assertFalse(empty["items"])
        for pos, (data,token,profile) in enumerate(devices):
            self.owner.revoke(self.space,grants[pos]["credential"])
            _, errors = call_tools(profile,[save,read,edit,withdraw])
            self.assertTrue(all("403" in m and "Do not save elsewhere" in m for m in errors))
            if not pos:
                _, (result,) = call_tools(devices[1][2],[("mars_remember",dict(new,request_id=str(uuid4())))])
                self.assertEqual(result["version"],1)

    def test_writer_revoke_in_flight_and_rollback(self):
        self.catalog.personal_writes=True
        data,token,_ = self.device("Pi",write=True)
        grant = self.alice(self.clients,data)
        route = "/v1/personal-write"+self.path
        body = dict(request_id=str(uuid4()),title="New",body="Never returned")
        original = personal_devices.write
        def replace(*args):
            self.owner.revoke(self.space,grant["credential"])
            self.alice(self.clients,data)
            return original(*args)
        with patch.object(personal_devices,"write",replace):
            self.assertEqual(exchange(self.host,route,token,body)[0],403)
        store=self.catalog.store(self.space)
        with patch.object(personal_devices.revisions,"version_number",side_effect=ValueError):
            self.assertEqual(exchange(self.host,route,token,body)[0],400)
        with store.connect() as db:
            for table in ("entries","scoped_creates"):
                self.assertEqual(db.execute("SELECT count(*) FROM "+table).fetchone()[0],0)
        key=exchange(self.host,route,token,body)[1]["id"]
        active=self.alice(self.clients)["items"][0]
        lookup=personal_devices.snapshot
        def revoke(*args):
            row=lookup(*args)
            self.owner.revoke(self.space,active["credential"])
            return row
        with patch.object(personal_devices,"snapshot",revoke):
            self.assertEqual(exchange(self.host,route+"/"+key,token),(403,{"error":"Personal device denied"}))

    def test_writer_config_and_delegated_notes(self):
        self.assertRaises(ValueError,personal_devices.configure,dict(MARS_PERSONAL_WRITES="enabled"),{})
        self.assertRaises(ValueError,personal_devices.configure,dict(MARS_PERSONAL_WRITES="true"),{})
        self.catalog.personal_writes=True
        data,token,_ = self.device("Pi",write=True)
        self.alice(self.clients,data)
        from ledger.scoped import save_memory
        for source in ("coforge-dm","dm-product-"+"a"*25,"qa-fixture"):
            payload=dict(request_id=str(uuid4()),title="Private",body="Protected")
            memory=save_memory(self.catalog.store(self.space),payload,source=source)
            url="/v1/personal-write"+self.path+"/"+memory["id"]
            for action in ("correct","withdraw"):
                edit=dict(action=action,expected_version=1,reason="test")
                if action=="correct":
                    edit["body"]="Changed"
                self.assertEqual(exchange(self.host,url+"/revise",token,edit)[0],404)
            self.assertEqual(exchange(self.host,url,token)[0],404 if source=="qa-fixture" else 200)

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
