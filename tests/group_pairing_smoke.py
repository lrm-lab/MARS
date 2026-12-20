"""Device approval and retrieval through real hosted HTTP with synthetic user identities."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

import coforge_login_smoke as login
from deploy.hosted import HostedHandler
from ledger import browser_spaces, published_pairing
from ledger.coforge_app import manifest
from ledger.protocol import space_credential
from scoped_mcp_smoke import CLIENT, call_tools
from scoped_smoke import exchange, scoped_server


class GroupPairing(TestCase):
    def setUp(self):
        ctx = login.BrowserLoginSmoke()
        self.addCleanup(ctx.doCleanups)
        ctx.setUp()
        self.catalog = ctx.catalog
        ctx.endpoint = self.host = self.enterContext(scoped_server(
            ctx.catalog, manifest(login.ORIGIN), ctx.login, handler=HostedHandler))
        self.owner, self.guest = ctx.browser("alice"), ctx.browser("bob")
        self.group, self.other = [self.owner("", dict(name=n, kind="shared"))["space"] for n in ("A", "B")]
        self.source = self.owner("", dict(name="Private"))["space"]
        self.members = f"/{self.group}/members"
        self.clients = f"/{self.group}/clients"
        self.path = f"/v1/published/{self.group}/entries"
        self.pair = f"/v1/published/{self.group}/pairing"
        self.catalog.published_clients = True
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def start(self):
        token = "mars_" + secrets.token_urlsafe(32)
        status, result = exchange(self.host, self.pair, token)
        self.assertEqual(status, 200)
        self.assertNotIn(token, json.dumps(result))
        return token, dict(name="Phone", role="published", code=result["code"])

    def test_group_approval_roles_and_expiry(self):
        token, data = self.start()
        self.catalog.published_clients = False
        self.owner(self.clients, data, expected=404)
        self.assertEqual(exchange(self.host, self.pair, token)[0], 404)
        self.assertFalse(any("published_clients" in i for i in self.owner()["items"]))
        self.catalog.published_clients = True
        self.assertEqual(exchange(self.host, self.pair+"?status=1", token)[0], 403)
        self.assertEqual(exchange(self.host, self.path, token)[0], 403)
        self.owner(self.clients, data, member=None, expected=412)
        self.owner(self.clients, data, member="bob", expected=412)
        self.guest(self.clients, data, expected=404)
        self.owner(f"/{self.other}/clients", data, expected=400)
        self.owner(f"/{self.source}/clients", data, expected=404)
        for role in ("read", "write", "personal"):
            self.owner(self.clients, dict(data, role=role), expected=(400, 404))
        changed = data["code"][:-1] + ("1" if data["code"][-1] == "0" else "0")
        self.owner(self.clients, dict(data, code=changed), expected=409)
        with patch.object(published_pairing, "time", return_value=int(data["code"].split(".")[2])):
            self.owner(self.clients, data, expected=409)
        self.assertEqual(self.owner(self.clients)["items"], [])
        self.owner(self.members, dict(member="bob", role="read"))
        grant = self.guest(self.clients, data)
        self.assertNotIn("token", grant)
        self.assertEqual(self.owner(self.clients)["items"], [])
        self.owner(self.clients, data, expected=409)
        self.assertEqual(exchange(self.host, self.path, token)[0], 200)
        self.assertEqual(exchange(self.host, self.path, data["code"])[0], 403)
        self.assertEqual(exchange(self.host, self.path, token, dict(body="invalid"))[0], 404)
        for space in (self.other, self.source):
            self.assertEqual(exchange(self.host, f"/v1/published/{space}/entries", token)[0], 403)
        self.owner(self.members, dict(member="bob", role=None))
        self.assertEqual(exchange(self.host, self.path, token)[0], 403)
        self.owner(self.members, dict(member="bob", role="write"))
        self.guest(self.clients, data, expected=409)
        _, fresh = self.start()
        self.assertEqual(self.guest(self.clients, fresh)["role"], "published")

    def test_group_retries_and_revocation(self):
        token, data = self.start()
        with ThreadPoolExecutor(4) as pool:
            grants = list(pool.map(lambda _: self.owner(self.clients, data), range(4)))
        self.assertEqual(grants, [grants[0]] * 4)
        key = grants[0]["credential"]
        self.assertEqual(len(self.owner(self.clients)["items"]), 1)
        self.owner(self.clients, dict(data, name="Different"), expected=409)
        self.assertEqual(exchange(self.host, self.pair+"?status=1", token)[1]["credential"], key)
        with ThreadPoolExecutor(2) as pool:
            retry = pool.submit(self.owner, self.clients, data, expected=(200, 409))
            self.owner(self.clients+"/"+key, method="DELETE")
            retry.result()
        self.assertEqual(exchange(self.host, self.pair+"?status=1", token)[0], 403)
        self.owner(self.clients, data, expected=409)
        self.catalog.preview_key = secrets.token_bytes(32)
        self.owner(self.clients, data, expected=409)
        fresh = exchange(self.host, self.pair, token)[1]["code"]
        self.owner(self.clients, dict(data, code=fresh), expected=409)
        with closing(self.catalog.connect()) as db:
            events = [row[0] for row in db.execute(
                "SELECT event FROM published_client_events WHERE credential=? ORDER BY id", (key,))]
        self.assertEqual(events, ["issued", "revoked"])

    def test_group_limit_preserves_retries_and_rolls_back(self):
        token, data = self.start()
        other_token, other = self.start()
        with patch.object(browser_spaces, "MAX_CLIENTS", 1):
            grant = self.owner(self.clients, data)
            self.assertEqual(self.owner(self.clients, data), grant)
            self.owner(self.clients, other, expected=400)
            self.assertEqual(exchange(self.host, self.path, other_token)[0], 403)
            self.owner(self.clients+"/"+grant["credential"], method="DELETE")
            self.assertEqual(exchange(self.host, self.path, token)[0], 403)
            self.owner(self.clients, other)
            self.assertEqual(exchange(self.host, self.path, other_token)[0], 200)

    def test_group_profile_only_after_confirmation(self):
        target = self.root/"pair"
        args = [sys.executable, str(CLIENT), "--pair-published", self.host, self.group, "--directory", str(target)]
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            try:
                code = proc.stdout.readline().strip()
                self.assertTrue(code.startswith("G1."+self.group+"."))
                self.assertFalse(target.exists())
                grant = self.owner(self.clients, dict(role="published", name="Pi", code=code))
                result, err = proc.communicate(timeout=12)
                self.assertEqual(proc.returncode, 0)
            finally:
                if proc.poll() is None:
                    proc.terminate()
        profile = target/"profile.json"
        token = space_credential(target/"device.token")
        self.assertEqual(json.loads(result)["credential"], grant["credential"])
        self.assertNotIn(token, code+result+err+profile.read_text()+json.dumps(grant))
        self.assertEqual(target.stat().st_mode & 0o777, 0o700)
        for path in (profile, target/"device.token"):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(profile.read_text())["spaces"]["project"],
                         dict(id=self.group, view="published", write=False, token_file="device.token"))
        again = subprocess.run(args, capture_output=True, timeout=8)
        self.assertNotEqual(again.returncode, 0)
        self.assertFalse(again.stdout)
        self.assertEqual(space_credential(target/"device.token"), token)
        tools, results = call_tools(profile, [("mars_search", dict(space="project", q=""))])
        self.assertEqual(results[0]["items"], [])
        self.assertFalse(tools & {"mars_remember", "mars_revise"})
        self.owner(self.clients+"/"+grant["credential"], method="DELETE")
        self.assertEqual(exchange(self.host, self.path, token)[0], 403)


if __name__ == "__main__":
    main()
