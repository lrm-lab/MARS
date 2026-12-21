"""Isolated owner browser contract. Only synthetic local HTTP and temporary databases."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from secrets import token_urlsafe
from unittest import TestCase, main
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

import coforge_login_smoke as login
from ledger import personal_devices
from scoped_smoke import exchange, url


def uid():
    return str(uuid4())


class Documents(TestCase):
    def setUp(self):
        self.ctx = login.BrowserLoginSmoke()
        self.addCleanup(self.ctx.doCleanups)
        self.ctx.setUp()
        self.catalog = self.ctx.catalog
        self.catalog.personal_accounts = {("workspace-a", "owner")}
        self.call = self.ctx.browser("owner")
        self.space, self.note = self.ctx.private_note(self.call)
        self.root = f"/{self.space}/documents"
        self.entries = f"/{self.space}/entries"
        self.refs = self.root + f"?memory={self.note}&memory_version="
        self.data = dict(request_id=uid(), title="Atlas", body="north\r\n\r\nHarbor\rHarbor\n")
        self.doc = self.call(self.root, self.data)["id"]
        self.path = self.root + "/" + self.doc
        self.cite = dict(request_id=uid(), action="cite", expected_version=1, memory=self.note,
                         memory_version=1, paragraph=4)

    def test_document_capability(self):
        from ledger import documents
        route = self.root + "?capability=1"
        expected = dict(space=self.space, counts=dict(library=1))
        with patch.object(documents, "read", side_effect=AssertionError("content read")):
            self.assertEqual(self.call(route), expected)
            with patch.object(documents, "count", return_value=None):
                self.assertEqual(self.call(route), dict(space=self.space, counts=dict(library=None)))
            with patch.object(documents, "count", side_effect=[1, 0]):
                self.call(route, expected=409)
        for suffix in ("&q=test", "&capability=1", "&memory="+self.note):
            self.call(route+suffix, expected=400)
        self.call(self.path+"?capability=1", expected=400)
        self.call(route, self.data, expected=400)
        self.call(route, member=None, expected=412)
        self.ctx.browser("other")(route, expected=404)
        group = self.call("", dict(name="Team", kind="shared"))["space"]
        self.call(f"/{group}/documents?capability=1", expected=404)
        empty = self.call("", dict(name="Empty"))["space"]
        self.assertEqual(self.call(f"/{empty}/documents?capability=1"),
                         dict(space=empty, counts=dict(library=0)))

    def test_segments(self):
        overview = f"/{self.space}/personal-overview"
        self.assertEqual(self.call(overview)["counts"]["library"], 1)
        result = self.call(self.root + "?q=harbor")
        self.assertEqual(result["total_documents"], 1)
        self.assertEqual([x["paragraph"] for x in result["items"]], [3, 4])
        self.assertEqual([p["text"] for p in self.call(self.path+"?version=1")["paragraphs"]],
                         ["north", "", "Harbor", "Harbor", ""])
        self.assertEqual(self.call(self.path+"?version=1&paragraph=4")["paragraphs"],
                         [dict(paragraph=4, text="Harbor")])
        self.call(self.path+"?version=1&paragraph=6", expected=404)
        self.call(self.root, dict(self.data, request_id=uid(), body="海港\n"*12))
        query = self.root + "?" + urlencode({"q": "海港"})
        one, two = self.call(query), self.call(query+"&offset=10")
        self.assertEqual((one["next_offset"],two["next_offset"]), (10,None))
        self.assertEqual([p["paragraph"] for p in one["items"]+two["items"]], list(range(1,13)))
        self.assertEqual(self.call(overview)["counts"]["library"], 2)
        self.assertEqual(len(self.call(self.root)["items"]), 2)

    def test_document_multilingual_excerpts(self):
        def find(q):
            result = self.call(self.root + "?" + urlencode({"q": q}))
            return [(r["paragraph"], r["excerpt"]) for r in result["items"]]

        anchor = "中文锚点"
        repeated = "ß"*220 + anchor
        long = "ß"*90000 + "🧭 Straße Café " + "海"*400
        self.call(self.root, dict(request_id=uid(), title=anchor+"航海",
                                   body="\nintro\n"+repeated+"\n"+repeated+"\n"+long))
        self.assertEqual(find(anchor), [(3, repeated[-44:]), (4, repeated[-44:])])
        self.assertEqual(find("航海"), [(2, "intro")])
        for q, expected in (("STRASSE","Straße"), ("café","Café"), ("🧭","🧭"), ("海"*400,"海"*400)):
            (paragraph, excerpt), = find(q)
            self.assertEqual(paragraph, 5)
            self.assertIn(expected, excerpt)
            self.assertIn(excerpt, long)
        self.assertEqual(find("s中")[0], (3, repeated[-45:]))

    def test_confirm_and_retry(self):
        self.call(self.path, self.cite)
        self.assertEqual(self.call(self.refs+"1")["items"],
                         [dict(available=True, id=self.doc, version=1, paragraph=4, title="Atlas")])
        base = dict(action="withdraw", request_id=uid(), expected_version=1)
        old = self.call(self.path, base)["confirmation"]
        self.call(self.path, dict(base, confirmation=old, request_id=uid()), expected=409)
        self.call(self.path, dict(action="correct", title="New", body="East", expected_version=1, request_id=uid()))
        self.call(self.path, dict(base, confirmation=old), expected=409)
        self.call(self.path+"?version=1", expected=409)
        self.assertEqual(self.call(self.refs+"1"), {"items":[{"available":False}]})
        self.assertFalse(self.call(self.root+"?q=Harbor")["items"])
        self.call(self.path, dict(self.cite, expected_version=2, paragraph=1, request_id=uid()))
        base.update(request_id=uid(), expected_version=2)
        base["confirmation"] = self.call(self.path, base)["confirmation"]
        receipt = self.call(self.path, base)
        self.assertEqual(receipt, self.call(self.path, base))
        self.assertEqual(self.call(self.root, self.data)["id"], self.doc)
        self.assertEqual(self.call(self.refs+"1"), {"items":[{"available":False}]*2})
        self.call(self.path+"?version=2", expected=404)
        self.assertEqual(self.call(self.root)["total_documents"], 0)
        self.assertEqual(self.call(f"/{self.space}/personal-overview")["counts"]["library"], 0)
        with self.catalog.store(self.space).connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM document_versions").fetchone()[0], 2)
            audit = [dict(r) for r in db.execute("SELECT * FROM document_receipts")]
            self.assertEqual(len(audit), 5)
            for value in ("Harbor", "East", "Atlas", self.note, base["confirmation"]):
                self.assertNotIn(value, str(audit))

    def test_expired_document_hint(self):
        from ledger import documents, revisions
        flag = "expired_document_reference"
        path = self.entries+"/"+self.note
        original = self.call(path)
        self.assertNotIn(flag, original)
        self.call(self.path, self.cite)
        self.assertEqual(self.call(path), original)
        self.call(self.path, dict(request_id=uid(), expected_version=1, action="correct",
                                  title="Atlas", body="south\n\nHarbor\nHarbor\n"))
        with patch.object(documents, "current", side_effect=AssertionError("document body read")):
            self.assertEqual(self.call(path), {**original, flag: True})
            self.assertEqual(self.call(path, member=None), original)
            self.assertNotIn(flag, str(self.call(self.entries)))
        with patch.object(documents, "installed", return_value=False):
            self.assertEqual(self.call(path), original)
        client = self.call(f"/{self.space}/clients", dict(name="Reader", role="read"))
        code, result = exchange(self.ctx.endpoint, url(self.space, "/"+self.note), client["token"])
        self.assertEqual(code, 200)
        self.assertNotIn(flag, result)
        current = self.ctx.login.current
        first = True
        def edit(cookie):
            nonlocal first
            if first:
                first = False
            else:
                revisions.revise(self.catalog.store(self.space), "default", self.note,
                                 dict(action="correct", expected_version=1, body="Updated", reason="Review"),
                                 client="personal-web")
            return current(cookie)
        with patch.object(self.ctx.login, "current", edit):
            self.assertEqual(set(self.call(path, expected=409)), {"error"})
        self.assertNotIn(flag, self.call(path))

    def test_note_changes(self):
        self.call(self.path, self.cite)
        route = self.entries+"/"+self.note
        self.call(route, dict(action="correct", expected_version=1, title="Update", body="Private", reason="edit"))
        self.call(self.refs+"1", expected=409)
        self.assertEqual(self.call(self.refs+"2"), {"items":[]})
        self.call(self.path, dict(self.cite, request_id=uid()), expected=409)
        self.call(self.path, dict(self.cite, request_id=uid(), memory_version=2))
        self.call(route, dict(action="withdraw", expected_version=2, reason="remove"))
        self.call(self.refs+"2", expected=404)
        self.call(self.path, dict(self.cite, request_id=uid(), memory_version=2), expected=404)

    def test_isolation(self):
        outsider = self.ctx.browser("outsider")
        self.call(self.path, self.cite)
        outsider(self.root, expected=404)
        outsider(self.path+"?version=1", expected=404)
        outsider(self.root, self.data, expected=404)
        other = self.call("", dict(name="Different"))["space"]
        self.assertNotEqual(other, self.space)
        other_note = self.call(f"/{other}/entries", dict(title="B", body="Other", request_id=uid()))["id"]
        self.call(f"/{other}/documents/{self.doc}?version=1", expected=404)
        self.call(self.path, dict(self.cite, request_id=uid(), memory=other_note), expected=404)
        self.call(self.root, member=None, expected=412)
        group = self.call("", dict(name="Shared", kind="shared"))["space"]
        self.call(f"/{group}/documents", self.data, expected=404)
        agent = uid()
        self.call(f"/{group}/members", dict(member=agent, role="read", kind="app_agent"))
        path = f"/{self.space}/publications/{self.note}"
        draft = dict(target=group, title="Public", body="Reviewed")
        self.call(path, dict(draft, confirmation=self.call(path,draft)["confirmation"]))
        token = self.ctx.app_token(agent)
        app = login.APP_PREFIX+"/spaces"
        device = self.call(f"/{self.space}/clients", dict(name="Reader", role="read"))["token"]
        paired = "mars_" + token_urlsafe(32)
        self.call(f"/{self.space}/clients", dict(name="Personal", role="personal",
                  code=personal_devices.pairing_code(self.space, paired)))
        checks = [("/v1/personal"+self.entries+"/"+self.note, paired, 200),
                  ("/v1/personal"+self.entries+"?q=Harbor", paired, 200),
                  ("/v1/personal"+self.root, paired, 404),
                  (app+f"/{group}/entries?q=Public", token, 200),
                  (url(self.space, "/"+self.note), device, 200),
                  (url(self.space, "?q=Harbor"), device, 200),
                  (app+self.root, token, 404), ("/v1/spaces"+self.root, device, 404)]
        for route, credential, expected in checks:
            status, result = exchange(self.ctx.endpoint, route, credential)
            self.assertEqual(status, expected)
            if "Public" in route:
                self.assertEqual(result["items"][0]["title"], "Public")
            if "Harbor" in route:
                self.assertFalse(result["items"])
            for value in ("Harbor","Atlas",self.doc):
                self.assertNotIn(value, str(result))

    def test_recheck(self):
        original = self.ctx.login.current
        for field in ("sub","workspace_id"):
            for payload in (None,dict(self.data, request_id=uid())):
                calls = 0
                def switch(cookie):
                    nonlocal calls
                    calls += 1
                    result = original(cookie)
                    return result if calls == 1 else dict(result, **{field:"changed"})
                with patch.object(self.ctx.login, "current", switch):
                    self.call(self.root, payload, expected=412)
                self.assertEqual(self.call(self.root)["total_documents"],1)
        calls = 0
        def remove(cookie):
            nonlocal calls
            calls += 1
            if calls == 2:
                with closing(self.catalog.connect()) as db, db:
                    db.execute("DELETE FROM browser_personal_spaces WHERE space=?", (self.space,))
            return original(cookie)
        with patch.object(self.ctx.login, "current", remove):
            self.call(self.root, dict(self.data, request_id=uid()), expected=404)

    def test_document_after_fetch(self):
        from ledger import documents
        self.call(self.path, self.cite)
        profile = self.ctx.login.current
        preview = dict(request_id=uid(), action="withdraw", expected_version=1)
        for route, data in ((self.root+"?capability=1",None), (self.root,None), (self.path+"?version=1&paragraph=3",None),
                            (self.refs+"1",None), (self.path,preview)):
            fn = "count" if route.endswith("?capability=1") else ("read" if data is None else "write")
            pull = getattr(documents, fn)
            for field in ("sub", "workspace_id", "ownership"):
                loaded = False
                def fetch(*args):
                    nonlocal loaded
                    result = pull(*args)
                    loaded = True
                    return result

                def changed(cookie):
                    row = profile(cookie)
                    if not loaded:
                        return row
                    if field != "ownership":
                        return dict(row, **{field: "switched"})
                    # Must succeed here without a lock or a second pool slot.
                    with closing(self.catalog.connect()) as db, db:
                        db.execute("UPDATE browser_personal_spaces SET member='away' WHERE space=?", (self.space,))
                    return row

                with patch.object(documents,fn,fetch), patch.object(self.ctx.login,"current",changed):
                    denied = self.call(route,data,expected=404 if field=="ownership" else 412)
                    self.assertTrue(loaded)
                    self.assertEqual(set(denied), {"error"})
                if field == "ownership":
                    with closing(self.catalog.connect()) as db, db:
                        db.execute("UPDATE browser_personal_spaces SET member='owner' WHERE space=?", (self.space,))

    def test_document_after_commit(self):
        original = self.ctx.login.current
        calls = 0
        def change(cookie):
            nonlocal calls
            calls += 1
            result = original(cookie)
            return dict(result, sub="other") if calls == 3 else result
        data = dict(self.data, request_id=uid())
        with patch.object(self.ctx.login, "current", change):
            self.assertEqual(set(self.call(self.root,data,expected=412)), {"error"})
        self.assertEqual(self.call(self.root)["total_documents"], 2)
        self.assertEqual(self.call(self.root,data), self.call(self.root,data))
        self.assertEqual(self.call(self.root)["total_documents"], 2)

    def test_concurrency(self):
        self.call(self.root, dict(self.data, body="changed"), expected=409)
        def update(i):
            return self.call(self.path, dict(action="correct", request_id=uid(), expected_version=1,
                                             title="New", body=str(i)), expected=(200,409))
        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(sum(r.get("version")==2 for r in pool.map(update,range(6))),1)
            data = dict(self.data, request_id=uid())
            self.assertEqual(len({r["id"] for r in pool.map(lambda _:self.call(self.root,data), range(6))}),1)
        self.assertEqual(self.call(self.root)["total_documents"],2)

    def test_document_failure_retry(self):
        # Fail between immutable version insertion and acknowledgement.
        from ledger import documents
        original = documents.now
        calls = 0
        def fail_receipt():
            nonlocal calls
            calls += 1
            if calls == 2:
                raise ValueError("synthetic")
            return original()
        change = dict(action="correct", expected_version=1, request_id=uid(), title="Plan", body="Cloud")
        with patch.object(documents, "now", fail_receipt):
            self.call(self.path, change, expected=400)
        self.assertFalse(self.call(self.root+"?q=Cloud")["items"])
        self.assertEqual(self.call(self.path+"?version=1")["title"],"Atlas")
        self.assertEqual(self.call(self.path, change)["version"], 2)
        self.assertEqual(self.call(self.path, change)["version"], 2)
        with self.catalog.store(self.space).connect() as db:
            for table in ("document_receipts", "document_versions"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 2)

    def test_reject(self):
        for fields in (dict(body="海"*90000),dict(title=" "),dict(body="\0"),dict(origin="x")):
            self.call(self.root, dict(self.data,request_id=uid(),**fields),expected=400)
        for q in ("", "?version=0","?version=1&version=1","?version=1&paragraph=00"):
            self.call(self.path+q, expected=400)
        for fields in (dict(paragraph=True),dict(expected_version=False),dict(memory_version="1")):
            self.call(self.path, dict(self.cite,**fields), expected=400)


if __name__ == "__main__":
    main()
