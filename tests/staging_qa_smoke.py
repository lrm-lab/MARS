"""Synthetic signed HTTP clients. The production verifier and hosted handler run on loopback."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import build_opener, Request
from uuid import UUID, uuid4, uuid5

from scoped_smoke import exchange, scoped_server
import coforge_login_smoke as oidc
from coforge_identity_smoke import FixtureKeys
from cryptography.hazmat.primitives.asymmetric import ec
import jwt

from deploy.hosted import HostedHandler
from ledger import staging_qa as qa
from ledger.browser_spaces import BrowserSpaces
from ledger.coforge_app import APP_PREFIX, MANIFEST_PATH, manifest
from ledger.coforge_identity import CoForgeVerifier
from ledger.coforge_login import BrowserLogin, CALLBACK, LOGIN, NoRedirect
from ledger.scoped import SpaceCatalog


def uid():
    return str(uuid4())


CLIENT = "mars-staging"
ENV = dict(MARS_MODE="hosted", MARS_STAGING_QA="enabled", COFORGE_ISSUER=qa.ISSUER, COFORGE_CLIENT_ID=CLIENT)


class StagingQA(unittest.TestCase):
    def setUp(self):
        stack = self.stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        self.key = ec.generate_private_key(ec.SECP256R1())
        verifier = CoForgeVerifier(qa.ISSUER, CLIENT, keys=FixtureKeys(self.key.public_key()))
        self.main = SpaceCatalog(self.root, coforge=verifier)
        self.db = SpaceCatalog(self.root/"only-qa", coforge=verifier)
        self.batch = uid()
        self.spec = dict(namespace=uid(), workspace=uid(), writer=uid(), reader=uid(), observer=uid(), reviewer=uid(),
                         until=int(time())+3600, retain_until=int(time())+7200, ttl=600, batches=12, operations=8)
        self.file = self.root/"limits.json"
        self.file.write_text(json.dumps(self.spec))
        self.app = manifest(qa.ORIGIN)
        self.main.qa = qa.Service(self.db, qa.configure(ENV, self.app, self.file))
        stack.enter_context(patch.multiple(oidc, APP=CLIENT, ORIGIN=qa.ORIGIN, ISSUER=qa.ISSUER))
        self.provider = oidc.ProviderFixture(self.key)
        self.login = BrowserLogin(qa.ORIGIN, verifier, "test-only", opener=self.provider)
        self.url = stack.enter_context(scoped_server(self.main, self.app, self.login, handler=HostedHandler))

    def sign_in(self, member=None):
        user = member or self.spec["reviewer"]
        self.provider.override_profile = dict(sub=user, workspace_id=self.spec["workspace"])
        self.provider.override_claims = dict(sub=user)
        opener = build_opener(NoRedirect())
        def fetch(path, code, cookie=""):
            with self.assertRaises(HTTPError) as caught:
                opener.open(Request(self.url+path, headers={"Cookie":cookie}), timeout=5)
            with caught.exception as resp:
                self.assertEqual(resp.code, code)
                return resp.headers
        headers = fetch(LOGIN, 302)
        args = self.provider.redirect = parse_qs(urlsplit(headers["Location"]).query)
        target = CALLBACK+"?"+urlencode(dict(state=args["state"][0], code="fixture-code"))
        headers = fetch(target, 303, headers["Set-Cookie"].split(";")[0])
        return headers["Set-Cookie"].split(";")[0]

    def token(self, role="writer", **changes):
        now = int(time())
        claims = dict(iss=qa.ISSUER, aud=CLIENT, sub=self.spec[role], client_id=CLIENT, type="agent",
                      workspace_id=self.spec["workspace"], iat=now-1, exp=now+299)
        return jwt.encode({**claims, **changes}, self.key, algorithm="ES256", headers={"typ":"at+jwt","kid":"fixture"})

    def call(self, op, *, role="writer", expect=200, idem=None, token=None, **fields):
        data = {"batch": self.batch, **fields}
        path = qa.PREFIX + op
        if op in ("status", "page"):
            path += "?" + urlencode(data)
            data = None
        status, result = exchange(self.url, path, token or self.token(role), data,
                                  headers={"Idempotency-Key": idem if idem is not None else uid()})
        self.assertEqual(status, expect, (op, result))
        return result

    def save(self, **values):
        return self.call("publish", **dict({"key":"case1","title":"Decision","body":"Green"}, **values))

    def read(self, run, suffix="", status=200, role="reader"):
        path = APP_PREFIX+"/spaces/"+run["space"]+"/entries"+suffix
        code, result = exchange(self.url, path, self.token(role))
        self.assertEqual(code, status, result)
        return result

    def html(self, code=200, cookie="", observer=False):
        path = (qa.PREFIX+"page" if observer else qa.REVIEW)+"?batch="+self.batch
        req = Request(self.url+path, headers={"Accept":"text/html", "Cookie":cookie})
        if observer:
            req.add_header("Authorization", "Bearer "+self.token("observer"))
        try:
            resp = build_opener().open(req, timeout=3)
        except HTTPError as exc:
            resp = exc
        with resp:
            self.assertEqual(resp.code, code)
            self.assertEqual(resp.headers["Cache-Control"], "no-store")
            return resp.read().decode()

    def test_qa_summary_read_does_not_close(self):
        member, group = uid(), uid()
        self.spec["viewers"] = [member]
        self.main.qa = qa.Service(self.db, self.spec)
        self.batch = str(uuid5(UUID(group), "mars-ten/7"))
        cookie = self.sign_in(member)

        def visit(code, extra=""):
            url = self.url + qa.REVIEW + "?round=" + group + extra
            req = Request(url, headers={"Cookie": cookie})
            try:
                resp = build_opener().open(req, timeout=3)
            except HTTPError as exc:
                resp = exc
            with resp:
                self.assertEqual(resp.code, code)
                return resp.read().decode()

        visit(403)
        start = self.call("start")
        self.save(body="Hidden until close")
        visit(400, "&viewers=" + member)
        before = self.main.qa.load(self.batch)
        html = visit(200)
        self.assertEqual(html.count("未开批"), 9)
        self.assertIn("尚未关窗", html)
        self.assertNotIn("Hidden until close", html)
        self.assertNotIn("?batch=", html)
        with patch.object(qa, "time", return_value=start["expires_at"]):
            self.assertIn("批次过期", visit(200))
            self.html(403, cookie)
        self.assertEqual(self.main.qa.load(self.batch), before)
        self.assertEqual(self.call("close")["grants"], 0)
        self.assertIn("?batch=" + self.batch, visit(200))
        self.assertNotIn("Hidden until close", visit(200))
        self.provider.override_profile["workspace_id"] = uid()
        visit(403)

    def test_qa_reviewers_are_deployment_only(self):
        member = uid()
        for viewers in (member, None, [member, member], ["bad"], *([self.spec[k]] for k in
                        ("writer", "reader", "observer", "reviewer", "workspace", "namespace"))):
            self.file.write_text(json.dumps(dict(self.spec, viewers=viewers)))
            with self.assertRaises(ValueError):
                qa.configure(ENV, manifest(qa.ORIGIN), self.file)
        self.call("start", expect=400, viewers=[member])
        self.call("start")
        self.save()
        self.call("close")
        self.file.write_text(json.dumps(dict(self.spec, viewers=[member])))
        spec = qa.configure(ENV, manifest(qa.ORIGIN), self.file)
        self.main.qa = qa.Service(self.db, spec)
        self.html(403, self.sign_in(member))  # no retrospective access
        self.html(cookie=self.sign_in())
        self.batch = uid()
        run = self.call("start")
        self.assertEqual(run["grants"], 4)
        self.save()
        self.html(403, self.sign_in(member))
        self.call("close", expect=403, token=self.token(sub=member))
        self.call("close", expect=400, viewers=[uid()])
        self.assertEqual(self.call("close")["grants"], 0)
        for k in ("writer", "reader", "observer"):
            self.html(403, self.sign_in(self.spec[k]))
        cookie = self.sign_in(member)
        self.assertIn("Green", self.html(cookie=cookie))
        self.provider.override_profile["workspace_id"] = uid()
        self.html(403, cookie)
        self.provider.override_profile["workspace_id"] = self.spec["workspace"]
        self.main.qa = qa.Service(self.db, self.spec)
        self.html(403, cookie)
        self.html(cookie=self.sign_in())
        self.assertEqual(self.call("status")["grants"], 0)

    def test_qa_default_and_audience(self):
        app = manifest(qa.ORIGIN)
        self.assertIsNone(qa.configure({}, app))
        self.assertEqual(len(app["actions"]), 3)
        for change in (dict(MARS_MODE="registration"), dict(COFORGE_CLIENT_ID="prod"),
                       dict(COFORGE_ISSUER="https://coforge.cn/oidc"), dict(MARS_STAGING_QA="other")):
            with self.assertRaises(ValueError):
                qa.configure({**ENV, **change}, app, self.file)
        with self.assertRaises(ValueError):
            qa.configure(ENV, manifest("https://mars.coforge.cn"), self.file)
        for change in (dict(reviewer=self.spec["reader"]), dict(batches=True), dict(ttl=0), dict(operations=51)):
            self.file.write_text(json.dumps({**self.spec, **change}))
            with self.assertRaises(ValueError):
                qa.configure(ENV, app, self.file)
        self.assertEqual(exchange(self.url, MANIFEST_PATH)[1], self.app)
        self.call("start", expect=401, token="invalid")
        self.call("start", expect=401, token=self.token(mars_context={}))
        self.call("start", expect=403, token=self.token(workspace_id=uid()))
        self.call("start", expect=403, role="reader")
        self.call("start", expect=400, idem="")
        self.call("start", expect=400, space=uid())
        run = self.call("start")
        self.assertEqual(run["grants"], 4)
        self.save(expect=403, role="observer")
        self.save(expect=400, source=uid())
        self.save(expect=400, target=uid())
        self.save(expect=400, member=uid())
        self.read(run, role="writer", status=403)
        self.call("page", expect=403)
        self.assertEqual(self.call("status")["grants"], 4)
        with closing(self.main.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM spaces").fetchone()[0], 0)
        del self.main.qa
        self.call("start", expect=404)
        self.read(run, status=403)

    def test_qa_publish_read_close(self):
        run = self.call("start")
        self.assertEqual(self.call("start"), run)
        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(lambda _: self.save(idem="same"), range(2))
        self.assertEqual(a, b)
        self.assertEqual(a, self.save())
        self.assertEqual(a["revision"], 1)
        self.save(expect=409, key="different", idem="same")
        self.save(expect=409, body="changed")
        hit = self.read(run, "?q=Green")["items"][0]
        self.assertEqual(hit["id"], a["entry"])
        path = "/"+a["entry"]
        self.assertEqual(self.read(run, path+"?revision=1")["body"], "Green")
        correction = dict(action="correct", expected_version=1, reason="change", body="New <mark> & blue")
        fix = self.save(**correction)
        self.assertEqual(fix, self.save(**correction))
        self.assertEqual((fix["entry"],fix["revision"]), (a["entry"],2))
        self.save(expect=409, **dict(correction, body="stale"))
        self.read(run, path+"?revision=1", 409)
        item = self.read(run, path+"?revision=2")
        self.assertEqual(item["body"], correction["body"])
        self.assertEqual(item["provenance"], dict(space=run["space"], entry=a["entry"], revision=2))
        self.assertEqual(self.call("page", role="observer")["items"], [item])
        self.assertIn("&lt;mark&gt; &amp; blue", self.html(observer=True))
        other = self.save(key="case2",body="Ephemeral")
        withdraw = dict(action="withdraw", key="case2", expected_version=1, reason="ended")
        end = self.call("publish", **withdraw)
        self.assertEqual(end, self.call("publish", **withdraw))
        self.assertTrue(end["withdrawn"])
        self.read(run, "/"+other["entry"], 404)
        self.assertFalse(self.read(run, "?q=Ephemeral")["items"])
        self.assertNotIn("Ephemeral", self.html(observer=True))
        self.html(403, self.sign_in())
        closed = self.call("close")
        self.assertEqual(closed, self.call("close"))
        self.assertEqual((closed["state"], closed["grants"],len(closed["audit"])), ("closed",0,4))
        self.call("start", expect=403)
        self.save(expect=403)
        self.read(run, status=403)
        self.call("page", role="observer", expect=403)
        self.html(403, observer=True)
        self.html(401)
        self.html(403, self.sign_in(uid()))
        cookie = self.sign_in()
        self.main.qa = qa.Service(self.db, self.spec)
        html = self.html(cookie=cookie)
        self.assertIn(a["entry"], html)
        self.assertIn('data-revision="2"', html)
        self.assertNotIn("Ephemeral", html)
        self.assertNotIn("Green", html)
        with patch.object(qa, "time", return_value=self.spec["retain_until"]):
            self.html(403, cookie)
        self.provider.revoked = True
        self.html(401, cookie)

    def test_qa_isolation_and_expiry(self):
        first = self.call("start")
        a = self.save(idem="same")
        batch = self.batch
        self.batch = uid()
        second = self.call("start")
        b = self.save(idem="same", body="Indigo")
        self.assertNotEqual(first["space"], second["space"])
        self.assertNotEqual(a["entry"], b["entry"])
        self.read(second, "/"+a["entry"], 404)
        self.assertEqual(self.read(second, "?q=Green")["items"], [])
        self.assertNotIn("Green", self.html(observer=True))
        self.assertEqual(self.call("close", discard=True)["state"], "discarded")
        self.html(403, self.sign_in())
        self.batch = batch
        self.assertEqual(self.read(first, "/"+a["entry"])["body"], "Green")
        with patch.object(qa,"time",return_value=first["expires_at"]):
            self.read(first, status=403)
            self.assertEqual(self.call("status")["grants"],0)
        self.save(expect=403)
        self.html(403, self.sign_in())

    def test_qa_failed_start_restart_and_publish(self):
        original = qa.TestOwner.grant
        def interrupted(viewer, *args):
            original(viewer, *args)
            raise OSError("simulated failure")
        with self.assertLogs(level="ERROR"), patch.object(qa.TestOwner, "grant", interrupted):
            self.call("start", expect=503)
        self.assertEqual(self.call("status")["grants"], 0)
        self.call("start", expect=403)
        self.batch = uid()
        run = self.call("start")
        self.main.qa = qa.Service(self.db, self.spec)
        self.assertEqual(self.call("status")["grants"], 0)
        self.read(run,status=403)
        self.batch = uid()
        run = self.call("start")
        with self.assertLogs(level="ERROR"), patch.object(qa.publications, "publish", side_effect=OSError("simulated failure")):
            self.save(expect=503)
        self.assertEqual(self.call("status")["state"], "failed")
        self.assertEqual(self.call("status")["grants"], 0)
        self.read(run,status=403)
        self.save(expect=403)

    def test_qa_committed_without_receipt(self):
        run = self.call("start")
        publish = qa.publications.publish
        def lost(*args):
            result = publish(*args)
            if "confirmation" in args[-1]:
                raise OSError("lost commit response")
            return result
        with self.assertLogs(level="ERROR"), patch.object(qa.publications, "publish", lost):
            self.save(expect=503)
        self.main.qa = qa.Service(self.db, self.spec)
        status = self.call("status")
        self.assertEqual((status["state"], status["grants"]), ("failed", 0))
        self.assertEqual(status["audit"][0]["revision"], 1)
        self.assertTrue(status["audit"][0]["recovered"])
        self.assertEqual(self.call("status"),status)
        self.save(expect=403)
        self.read(run, status=403)
        self.html(403, self.sign_in())
        with self.db.store(run["space"]).connect() as db:
            rows = list(db.execute("SELECT entry, revision FROM publications"))
        self.assertEqual([(r[0], r[1]) for r in rows], [(status["audit"][0]["entry"], 1)])

    def test_qa_invalid_roster_and_quotas(self):
        self.main.qa.spec.update(operations=1, batches=1)
        run = self.call("start")
        self.save()
        self.save(key="second", expect=429)
        self.call("start", batch=uid(), expect=429)
        owner = self.main.qa.owner(run)
        owner.grant(run["space"],dict(member=uid(),kind="app_agent",role="read"))
        self.read(run,status=409)
        self.assertEqual(self.call("status")["grants"], 0)
        self.save(expect=403)

    def test_qa_window_discovery_and_cleanup(self):
        def visible():
            return {a["name"] for a in exchange(self.url, MANIFEST_PATH)[1]["actions"] if a["name"].startswith("qa.")}
        self.assertEqual(len(visible()), 5)
        self.call("start")
        self.save()
        self.call("close")
        cookie = self.sign_in()
        closed = self.batch
        self.batch = uid()
        active = self.call("start")
        with patch.object(qa, "time", return_value=self.spec["until"]):
            self.assertEqual(visible(), {"qa.status", "qa.close"})
            self.call("start", batch=uid(), expect=403)
            self.save(expect=403)
            self.read(active,status=403)
            self.call("page", role="observer", expect=403)
            self.html(403,observer=True)
            self.assertEqual(self.call("close", discard=True)["state"], "expired")
            self.assertEqual(self.call("status")["grants"], 0)
            self.batch = closed
            self.assertIn("Green", self.html(cookie=cookie))
        with patch.object(qa, "time", return_value=self.spec["retain_until"]):
            self.assertEqual(visible(), set())
            self.html(403, cookie)
            self.call("status", expect=403)
            self.call("close", expect=403)

    def test_qa_ordinary_group_unchanged(self):
        person = BrowserSpaces(self.main,qa.ISSUER,dict(workspace_id=self.spec["workspace"],sub=uid()))
        group = person.create(dict(name="Normal",kind="shared"))
        person.grant(group["space"],dict(member=self.spec["reader"],role="read",kind="app_agent"))
        source = person.create(dict(name="Own"))["space"]
        saved = qa.save_memory(self.main.store(source),dict(title="T",body="Private",request_id=uid()))
        draft = dict(target=group["space"],title="T",body="Approved")
        preview = qa.publications.publish(person,source,saved["id"],draft)
        self.assertEqual(self.read(group)["items"], [])
        qa.publications.publish(person,source,saved["id"],dict(draft,confirmation=preview["confirmation"]))
        self.assertEqual(self.read(group)["items"][0]["title"],"T")
        self.call("start")
        self.save(expect=400, target=group["space"])
        self.call("close")
        self.assertEqual(len(self.read(group)["items"]),1)


if __name__ == "__main__":
    unittest.main()
