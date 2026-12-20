"""Same-origin owner consent across first sign-in. No implicit grant on startup."""
from concurrent.futures import ThreadPoolExecutor
from secrets import token_urlsafe
from unittest import TestCase, main
from unittest.mock import patch

from coforge_login_smoke import BrowserLoginSmoke, ORIGIN
from deploy.hosted import HostedHandler
from ledger.coforge_app import manifest
from ledger import first_device
from scoped_smoke import exchange, scoped_server

START = "/v1/device-connect"


class FirstDevice(TestCase):
    def setUp(self):
        c = self.ctx = BrowserLoginSmoke()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.catalog = c.catalog
        self.host = c.endpoint = self.enterContext(scoped_server(c.catalog, manifest(ORIGIN), c.login,
                                                                 handler=HostedHandler))
        self.owner = c.browser("alice")
        self.other = c.browser("bob")
        self.token = "mars_"+token_urlsafe(32)
        self.start = dict(client="Pi",group=None,workspace=None)
        self.assertEqual(exchange(self.host,START,self.token,self.start)[0],404)
        self.catalog.personal_defaults = True
        self.catalog.personal_accounts = {("workspace-a","alice")}
        self.space = self.owner()["default_space"]
        self.assertEqual(exchange(self.host,START,"",self.start)[0],403)
        status, row = exchange(self.host,START,self.token,self.start)
        self.assertEqual(status,200)
        self.assertEqual(set(row),{"ticket","expires"})
        self.row = row
        self.approve = dict(ticket=row["ticket"], space=self.space, client="Pi", action="approve")
        self.check = dict(ticket=row["ticket"], action="poll")
        self.entries = f"/v1/personal/{self.space}/entries"
        self.assertEqual(exchange(self.host,self.entries,self.token)[0],403)

    def test_first_device_default_only(self):
        self.other("?connect",self.approve,expected=404)
        self.owner("?connect",self.approve,member="bob",expected=412)
        self.owner("?connect",dict(self.approve,role="write"),expected=400)
        other = self.owner("",dict(name="Different"))["space"]
        self.owner("?connect",dict(self.approve,space=other),expected=404)
        self.assertEqual(exchange(self.host,START,"mars_"+token_urlsafe(32),self.check)[0],409)
        self.assertEqual(exchange(self.host,START,self.token,self.check)[1],dict(state="pending"))
        grant = self.owner("?connect",self.approve)
        self.assertEqual(grant,dict(state="approved",role="personal",space=self.space))
        self.owner("?connect",self.approve,expected=409)
        self.assertEqual(exchange(self.host,self.entries,self.token)[0],200)
        self.assertEqual(exchange(self.host,self.entries,self.token,dict(title="No",body="No"))[0],404)
        receipt = exchange(self.host,START,self.token,self.check)[1]
        self.owner(f"/{self.space}/clients/"+receipt["credential"],method="DELETE")
        self.assertEqual(exchange(self.host,self.entries,self.token)[0],403)
        self.owner("?connect",self.approve,expected=409)

    def test_first_device_expired(self):
        with patch.object(first_device, "time",return_value=self.row["expires"]):
            self.owner("?connect",self.approve,expected=409)
            self.assertEqual(exchange(self.host,START,self.token,self.check)[0],409)
        self.assertEqual(exchange(self.host,self.entries,self.token)[0],403)

    def test_first_device_cancel_race(self):
        with ThreadPoolExecutor(2) as pool:
            accept = pool.submit(self.owner,"?connect",self.approve,expected=(200,409))
            cancel = pool.submit(exchange,self.host,START,self.token,dict(self.check,action="cancel"))
        approved = accept.result().get("state") == "approved"
        self.assertEqual(cancel.result()[0],409 if approved else 200)
        self.assertEqual(exchange(self.host,self.entries,self.token)[0],200 if approved else 403)
        self.owner("?connect",self.approve,expected=409)

    def choice(self, token=None):
        self.catalog.personal_writes = True
        token = token or "mars_" + token_urlsafe(32)
        start = dict(self.start, device="0123456789")
        status, request = exchange(self.host, START, token, start)
        self.assertEqual(status, 200)
        review = dict(self.approve, ticket=request["ticket"], device=start["device"], action="review")
        poll = dict(ticket=request["ticket"], action="poll")
        return token, review, poll, request["expires"]

    def test_first_device_explicit_write(self):
        token, review, poll, _ = self.choice()
        writer = f"/v1/personal-write/{self.space}/entries"
        confirm = dict(review, action="approve-write")
        self.owner("?connect", dict(self.approve, action="approve-write"), expected=400)
        self.owner("?connect", self.approve)
        self.owner("?connect", confirm, expected=409)
        self.assertTrue(self.owner("?connect", review)["writable"])
        self.owner("?connect", dict(confirm, device="9876543210"), expected=409)
        self.assertEqual(self.owner("?connect", confirm)["state"], "confirmed")
        self.owner("?connect", confirm, expected=409)
        self.assertEqual(exchange(self.host, writer, token)[0], 403)
        self.assertEqual(exchange(self.host, START, self.token, poll)[0], 409)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: exchange(self.host, START, token, poll), range(2)))
        self.assertEqual(results[0], results[1])
        status, grant = results[0]
        self.assertEqual((status, grant["name"], grant["role"]), (200, "Pi 0123456789", "personal-write"))
        self.assertEqual(exchange(self.host, writer, token)[0], 200)
        self.assertEqual(exchange(self.host, self.entries, token)[0], 403)
        self.assertEqual(exchange(self.host, writer, self.token)[0], 403)
        self.owner(f"/{self.space}/clients/"+grant["credential"], method="DELETE")
        self.assertEqual(exchange(self.host, START, token, poll), results[0])
        self.assertEqual(exchange(self.host, writer, token)[0], 403)
        self.assertEqual(exchange(self.host, self.entries, self.token)[0], 200)

    def test_first_device_existing_reader_cannot_become_writer(self):
        self.owner("?connect", self.approve)
        token, review, poll, _ = self.choice(self.token)
        self.owner("?connect", review)
        self.owner("?connect", dict(review, action="approve-write"))
        self.assertEqual(exchange(self.host, START, token, poll)[0], 409)
        self.assertEqual(exchange(self.host, self.entries, token)[0], 200)
        self.assertEqual(exchange(self.host, f"/v1/personal-write/{self.space}/entries", token)[0], 403)

    def test_first_device_expire_in_transaction(self):
        token, review, poll, expires = self.choice()
        self.owner("?connect", review)
        self.owner("?connect", dict(review, action="approve-write"))
        register = first_device.personal_devices.register
        clock = self.enterContext(patch.object(first_device, "time", return_value=expires-1))

        def delayed(*args):
            grant = register(*args)
            clock.return_value = expires
            return grant

        with patch.object(first_device.personal_devices, "register", delayed):
            self.assertEqual(exchange(self.host, START, token, poll)[0], 409)
        self.assertEqual(exchange(self.host, f"/v1/personal-write/{self.space}/entries", token)[0], 403)

    def test_first_device_review_identity(self):
        token, review, poll, _ = self.choice()
        self.owner("?connect", review)
        confirm = dict(review, action="approve-write")
        self.owner("?connect", confirm, member="bob", expected=412)
        with patch.object(self.ctx.login, "current", return_value=dict(workspace_id="other", sub="alice")):
            self.owner("?connect", confirm, expected=412)
        self.catalog.personal_accounts.add(("workspace-a", "bob"))
        other = self.other()["default_space"]
        self.other("?connect", dict(review, space=other), expected=409)
        self.other("?connect", dict(confirm, space=other), expected=409)
        self.owner("?connect", dict(confirm, space=other), expected=409)
        self.owner("?connect", dict(review, action="cancel"))
        self.assertEqual(exchange(self.host, START, token, poll)[1], dict(state="cancelled"))
        self.owner("?connect", confirm, expected=409)

    def test_first_device_opt_in_only(self):
        for enabled in (False, True):
            token, review, poll, _ = self.choice()
            self.catalog.personal_writes = enabled
            self.assertIs(self.owner("?connect", review)["writable"], enabled)
            if not enabled:
                self.owner("?connect", dict(review, action="approve-write"), expected=404)
                self.catalog.personal_writes = True
                self.owner("?connect", dict(review, action="approve-write"), expected=404)
                self.catalog.personal_writes = False
            self.owner("?connect", dict(review, action="approve"))
            self.assertEqual(exchange(self.host, START, token, poll)[1]["role"], "personal")
            self.owner("?connect", dict(review, action="approve-write"), expected=409)
            self.assertEqual(exchange(self.host, self.entries, token)[0], 200)
            self.assertEqual(exchange(self.host, f"/v1/personal-write/{self.space}/entries", token)[0],
                             403 if enabled else 404)

    def test_first_device_withdraw_before_poll(self):
        for stop in ("expire", "cancel", "disable", "remove"):
            token, review, poll, expires = self.choice()
            self.owner("?connect", review)
            self.owner("?connect", dict(review, action="approve-write"))
            if stop == "expire":
                with patch.object(first_device, "time", return_value=expires):
                    self.assertEqual(exchange(self.host, START, token, poll)[0], 409)
            elif stop == "cancel":
                exchange(self.host, START, token, dict(poll, action="cancel"))
                self.assertEqual(exchange(self.host, START, token, poll)[1]["state"], "cancelled")
            else:
                if stop == "disable":
                    self.catalog.personal_writes = False
                else:
                    self.catalog.personal_accounts = {("workspace-a", "bob")}
                self.assertEqual(exchange(self.host, START, token, poll)[0], 404)
                self.catalog.personal_writes = True
                self.catalog.personal_accounts = {("workspace-a", "alice")}
                self.assertEqual(exchange(self.host, START, token, poll)[1]["state"], "cancelled")
            self.assertEqual(exchange(self.host, f"/v1/personal-write/{self.space}/entries", token)[0], 403)


if __name__ == "__main__":
    main()
