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


if __name__ == "__main__":
    main()
