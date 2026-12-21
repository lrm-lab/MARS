"""Synthetic loopback only. Use the same hosted handlers for both transports."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from threading import Barrier
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch
from uuid import uuid4

import coforge_login_smoke as login
from deploy.hosted import HostedHandler
from ledger import personal_devices
from ledger.coforge_app import manifest, APP_PREFIX
from ledger.scoped import SpaceCatalog
from scoped_smoke import scoped_server, exchange


def payload():
    return dict(title="Tide", body="Same statement", request_id=str(uuid4()))


def change(version=1):
    return dict(action="correct", body="Corrected", reason="update", expected_version=version)


def setup_server(catalog):
    catalog.personal_accounts = {("fixture", "alice"), ("fixture", "bob")}
    catalog.personal_writes = True
    session = SimpleNamespace(origin=login.ORIGIN, verifier=catalog.coforge,
                              current=lambda cookie: dict(workspace_id="fixture", sub=cookie))
    return session, scoped_server(catalog, manifest(login.ORIGIN), session, handler=HostedHandler)


class Writes(TestCase):
    def setUp(self):
        ctx = login.BrowserLoginSmoke()
        self.addCleanup(ctx.doCleanups)
        ctx.setUp()
        self.cat = ctx.catalog
        self.session, server = setup_server(self.cat)
        self.host = self.enterContext(server)
        self.data = payload()
        self.space = self.web("", {"name":"private"})["space"]
        self.path = f"/{self.space}/entries"
        self.route = "/v1/personal-write" + self.path
        self.token = "mars_" + secrets.token_urlsafe(32)
        self.pair = dict(role="personal-write", name="paired",
                         code=personal_devices.writer_code(self.space, self.token))
        self.clients = f"/{self.space}/clients"
        self.grant = self.web(self.clients, self.pair)["credential"]
        self.store = self.cat.store(self.space)

    def web(self, path, data=None, status=200, member="alice"):
        code, result = exchange(self.host, "/coforge/personal-spaces"+path, "", data,
                                headers={"Origin":login.ORIGIN, "Cookie":member,
                                         "X-MARS-Workspace":"fixture", "X-MARS-Member":member})
        self.assertEqual(code, status)
        return result

    def device(self, data, suffix="", status=200):
        code, result = exchange(self.host, self.route+suffix, self.token, data)
        self.assertEqual(code,status)
        return result

    def counts(self, n, versions=0):
        with self.store.connect() as db:
            for table,expected in (("entries",n),("scoped_creates",n),("versions",versions)):
                self.assertEqual(db.execute("SELECT count(*) FROM "+table).fetchone()[0],expected)

    def test_web_device_receipt(self):
        item = self.web(self.path,self.data)
        self.assertEqual(set(item),{"id"})
        self.assertEqual(self.device(self.data),dict(item,version=1,state="current"))
        self.counts(1)

    def test_changed_payload(self):
        self.device(self.data)
        for k in ("title","body"):
            self.web(self.path,dict(self.data,**{k:"changed"}),409)
        self.counts(1)

    def test_distinct_same_text(self):
        self.assertNotEqual(self.device(self.data)["id"],self.web(self.path,payload())["id"])
        self.counts(2)

    def test_six_concurrent(self):
        gate = Barrier(6, timeout=6)
        def attempt(i):
            gate.wait()
            return (self.device(self.data) if i%2 else self.web(self.path,self.data))["id"]
        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(len(set(pool.map(attempt,range(6)))),1)
        self.counts(1)

    def test_different_subject_and_scope(self):
        a = self.device(self.data)["id"]
        self.web(self.path,self.data,404,"bob")
        for member in ("alice","bob"):
            other = self.web("",{"name":"other"},member=member)["space"]
            b = self.web(f"/{other}/entries",self.data,member=member)["id"]
            self.assertNotEqual(a,b)
            self.assertEqual(exchange(self.host,self.route.replace(self.space,other),self.token,self.data)[0],403)
        self.counts(1)

    def test_revoked_receipt(self):
        self.device(self.data)
        self.assertEqual(exchange(self.host,"/coforge/personal-spaces"+self.clients+"/"+self.grant,
                                  method="DELETE",headers={"Cookie":"alice","Origin":login.ORIGIN})[0],200)
        self.device(self.data,status=403)
        self.counts(1)

    def test_read_only_and_group(self):
        group = self.web("",dict(name="group",kind="shared"))["space"]
        self.web(f"/{group}/entries",self.data,404)
        for path in ("/v1/personal"+self.path,APP_PREFIX+self.path):
            self.assertEqual(exchange(self.host,path,self.token,self.data)[0],404)
        self.cat.personal_writes = False
        self.device(self.data,status=404)
        self.counts(0)

    def test_stale_and_action(self):
        key = self.device(self.data)["id"]
        path = self.path+"/"+key
        self.assertEqual(self.web(path,change())["version"],2)
        self.device(change(),"/"+key+"/revise",409)
        self.web(path,dict(change(2),request_id=self.data["request_id"]),400)
        self.assertEqual(self.device(self.data)["version"],2)
        self.counts(1,1)

    def test_withdraw_no_revival(self):
        key = self.web(self.path,self.data)["id"]
        result = self.device(dict(action="withdraw",expected_version=1,reason="remove"),"/"+key+"/revise")
        self.assertEqual(result["state"],"withdrawn")
        self.web(self.path,self.data,409)
        self.device(self.data,status=409)
        self.counts(1,1)

    def test_no_issuer_or_scope_spoof(self):
        for data in (dict(title="x",body="y"), dict(self.data,source="coforge-dm"),
                     dict(self.data,issuer="fake"),dict(self.data,expected_version=1)):
            self.web(self.path,data,400)
            self.device(data,status=400)
        self.counts(0)

    def test_session_changes_while_reading(self):
        original = HostedHandler.read_memory
        def switch(handler):
            data = original(handler)
            self.session.current = lambda _:dict(workspace_id="fixture",sub="bob")
            return data
        with patch.object(HostedHandler,"read_memory",switch):
            self.web(self.path,self.data,412)
        self.counts(0)

    def test_owner_revoked_while_reading(self):
        original = HostedHandler.read_memory
        def revoke(handler):
            data = original(handler)
            with closing(self.cat.connect()) as db, db:
                db.execute("DELETE FROM browser_personal_spaces WHERE space=?",(self.space,))
            return data
        with patch.object(HostedHandler,"read_memory",revoke):
            self.web(self.path,self.data,404)
        self.counts(0)

    def test_edit_denied_when_gate_closes(self):
        key = self.device(self.data)["id"]
        original = HostedHandler.read_memory
        def disable(handler):
            data = original(handler)
            self.cat.personal_accounts = set()
            return data
        with patch.object(HostedHandler,"read_memory",disable):
            self.web(self.path+"/"+key,change(),404)
        self.counts(1)

    def test_two_edits_one_version(self):
        key = self.device(self.data)["id"]
        gate = Barrier(2, timeout=5)
        def edit(i):
            gate.wait()
            url = ("/coforge/personal-spaces"+self.path+"/"+key if i
                   else self.route+"/"+key+"/revise")
            return exchange(self.host,url,"" if i else self.token,dict(change(),body=str(i)),
                            headers={"Cookie":"alice","Origin":login.ORIGIN,
                                     "X-MARS-Workspace":"fixture","X-MARS-Member":"alice"} if i else {})[0]
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(edit,range(2))),[200,409])
        self.counts(1,1)

    def test_source_scope(self):
        from ledger.scoped import save_memory
        item = save_memory(self.store,self.data,source="coforge-dm")
        key = item["id"]
        self.device(self.data,status=409)
        self.device(change(),"/"+key+"/revise",404)
        self.assertEqual(self.web(self.path+"/"+key,change())["version"],2)
        self.counts(1,1)

    def test_another_workspace_mid_request(self):
        self.device(self.data)
        original = HostedHandler.read_memory
        def switch(handler):
            data = original(handler)
            self.session.current = lambda _:dict(workspace_id="other",sub="alice")
            return data
        with patch.object(HostedHandler,"read_memory",switch):
            self.web(self.path,self.data,412)
        self.counts(1)

    def test_device_mcp_and_web(self):
        from tempfile import TemporaryDirectory
        from scoped_mcp_smoke import call_tools, CLIENT
        root = Path(self.enterContext(TemporaryDirectory())) / "isolated"
        code = subprocess.check_output([sys.executable,str(CLIENT),"--pair-write",self.host,
                                        self.space,str(root)],text=True).strip()
        self.web(self.clients,dict(name="second",role="personal-write",code=code))
        key = self.web(self.path,self.data)["id"]
        save = ("mars_remember",dict(self.data,space="personal"))
        read = ("mars_read",dict(space="personal",id=key))
        _, (ack, entry) = call_tools(root/"profile.json",[save,read])
        self.assertEqual((ack["id"],entry["body"],entry["version"]),(key,self.data["body"],1))
        self.web(self.path+"/"+key,change())
        _, (entry,) = call_tools(root/"profile.json",[read])
        self.assertEqual((entry["body"],entry["version"]),("Corrected",2))
        self.counts(1,1)

    def test_restart(self):
        pg = hasattr(self.cat,"pool")
        cfg = self.cat.pool.conninfo if pg else str(self.cat.root.parent)
        # The writer exits before another process reopens the same database.
        def child(web):
            result = subprocess.run([sys.executable,__file__,"reopen"],text=True,capture_output=True,timeout=15,
                                    input=json.dumps([pg,cfg,self.path,self.token,self.data,web]))
            self.assertEqual(result.returncode,0,result.stderr)
            status, receipt = json.loads(result.stdout)
            self.assertEqual(status,200)
            return receipt
        original = child(True)
        self.assertEqual(child(False),dict(original,version=1,state="current"))
        self.counts(1)


def reopen():
    pg,cfg,path,token,data,web=json.load(sys.stdin)
    verifier=SimpleNamespace(issuer=login.ISSUER)
    if pg:
        from ledger.postgres import PostgresCatalog
        cat=PostgresCatalog("/tmp",cfg,coforge=verifier)
    else:
        cat=SpaceCatalog(Path(cfg),coforge=verifier)
    try:
        with setup_server(cat)[1] as host:
            if web:
                result = exchange(host,"/coforge/personal-spaces"+path,"",data,
                                  headers={"Cookie":"alice","Origin":login.ORIGIN,
                                           "X-MARS-Workspace":"fixture","X-MARS-Member":"alice"})
            else:
                result = exchange(host,"/v1/personal-write"+path,token,data)
            print(json.dumps(result))
    finally:
        if pg:
            cat.close()


if __name__=="__main__":
    if sys.argv[1:]==["reopen"]:
        reopen()
    else:
        main()
