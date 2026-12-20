"""Real hosted HTTP, synthetic signed Agent identities and an OIDC owner."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import unittest
from uuid import uuid4

import coforge_login_smoke as login
from scoped_smoke import exchange, scoped_server
from deploy.hosted import HostedHandler
from ledger import agent_invites
from ledger.coforge_app import APP_PREFIX, manifest


class Invitations(unittest.TestCase):
    def setUp(self):
        self.ctx = ctx = login.BrowserLoginSmoke()
        self.addCleanup(ctx.doCleanups)
        ctx.setUp()
        self.owner = ctx.browser("human-a")
        self.source = self.owner("", {"name": "Private"})["space"]
        self.note = self.owner(f"/{self.source}/entries", dict(title="Draft", body="Private original",
                                                             request_id=str(uuid4())))["id"]
        self.group, self.other = [self.owner("", dict(name=n, kind="shared"))["space"] for n in ("G", "H")]
        app = manifest(login.ORIGIN)
        self.assertFalse(agent_invites.configure({}, app))
        self.assertEqual(len(app["actions"]), 3)
        self.base = f"/{self.group}/agent-invites"
        self.agent, self.peer = str(uuid4()), str(uuid4())
        self.a, self.b = ctx.app_token(self.agent), ctx.app_token(self.peer)
        self.body = {"member": self.agent}
        self.owner(self.base, self.body, expected=404)
        ctx.catalog.invite_groups = agent_invites.configure(
            dict(MARS_MODE="hosted", MARS_INVITE_GROUPS=self.group + "," + self.other), app)
        self.assertEqual(app["actions"][-1]["name"], "spaces.join")
        ctx.endpoint = self.host = self.enterContext(scoped_server(ctx.catalog, app, ctx.login, handler=HostedHandler))
        self.members = f"/{self.group}/members"
        self.listing = APP_PREFIX + "/spaces"
        self.search = f"{self.listing}/{self.group}/entries"
        self.path = f"/{self.source}/publications/{self.note}"
        self.draft = dict(target=self.group, title="Plan", body="Synthetic meeting")
        preview = self.owner(self.path, self.draft)
        self.entry = self.owner(self.path, dict(self.draft, confirmation=preview["confirmation"]))["entry"]
        self.read = self.search + "/" + self.entry
        self.grant = dict(kind="app_agent", member=self.agent, role="read")

    def create(self, member=None):
        row = self.owner(self.base, dict(member=member or self.agent))
        self.assertEqual(row["space"], self.group)
        return dict(space=self.group, invite=row["invite"])

    def join(self, data, token=None, key="retry-1"):
        return exchange(self.host, self.listing + "/join", token or self.a, data,
                        headers={"Idempotency-Key": key})

    def denied(self, token):
        self.assertEqual(exchange(self.host, self.listing, token), (200, {"items": []}))
        for p in (self.search, self.read):
            self.assertEqual(exchange(self.host, p, token)[0], 403)

    def test_managed_app_requires_install_enable_selection_and_grant(self):
        catalog = self.ctx.catalog
        catalog.graph_groups = {self.group}
        graph = self.listing + "/" + self.group + "/graph"
        state = dict(issuer=login.ISSUER, client_id=login.APP, workspace_id="workspace-a",
                     agent_id=self.agent, installed=True, enabled=False, spaces={self.group: "read"})
        catalog.agent_status = lambda **subject: state
        invite = self.create()
        self.assertEqual(self.join(invite)[0], 403)
        self.owner(self.members, dict(self.grant, member=self.peer))
        headers = {"X-MARS-Member": self.agent, "X-MARS-Workspace": "workspace-a"}
        def denied(token):
            for path in (self.listing, self.search, self.read, graph):
                code, result = exchange(self.host, path, token, headers=headers)
                self.assertIn(code, (403, 503))
                self.assertEqual(set(result), {"error"})
        denied(self.a)
        state.update(installed=False, enabled=True)
        denied(self.a)
        state.update(installed=True)
        self.denied(self.a)  # Even an enabled Agent needs an explicit grant.
        self.assertEqual(self.join(invite)[0], 200)
        self.owner(f"/{self.other}/members", self.grant)
        self.assertEqual([x["id"] for x in exchange(self.host, self.listing, self.a)[1]["items"]], [self.group])
        self.assertEqual(exchange(self.host, self.listing+"/"+self.other+"/entries", self.a)[0], 403)
        self.assertEqual(exchange(self.host, self.read, self.a)[1]["body"], self.draft["body"])
        self.assertEqual(exchange(self.host, graph, self.a)[0], 200)
        denied(self.b)  # A response for a different principal must not apply.
        denied(self.ctx.app_token(self.agent, "elsewhere"))
        state.update(agent_id=self.peer, enabled=False)
        denied(self.b)
        state.update(agent_id=self.agent, enabled=True, spaces={self.group: "write"})
        self.assertEqual(exchange(self.host, self.search, self.a, self.draft)[0], 404)
        state.update(enabled=False)
        denied(self.a)
        state.update(enabled=True)
        self.owner(self.members, dict(self.grant, role=None, expected_role="read"))
        self.denied(self.a)
        self.assertEqual(self.join(invite)[0], 404)

    def test_managed_status_fails_closed_and_rechecks_reads(self):
        catalog = self.ctx.catalog
        self.owner(self.members, self.grant)
        def read(code):
            actual, reply = exchange(self.host, self.read, self.a)
            self.assertEqual(actual, code)
            if code != 200:
                self.assertEqual(set(reply), {"error"})
        for update in ({"issuer": "other"}, {"client_id": "other"}, {"agent_id": self.peer},
                       {"enabled": 1}, {"installed": "true"}, {"spaces": {self.group: "admin"}}):
            catalog.agent_status = lambda **subject: dict(
                {**subject, "enabled": True, "installed": True, "spaces": {self.group: "read"}}, **update)
            read(503)
        catalog.agent_status = None
        read(503)
        def unavailable(**subject):
            raise TimeoutError
        catalog.agent_status = unavailable
        read(503)
        catalog.graph_groups = {self.group}
        for path in (self.listing, self.search, self.listing+"/"+self.group+"/graph"):
            self.assertEqual(exchange(self.host, path, self.a)[0], 503)
        for path in ("/v1/agent-shared-spaces", APP_PREFIX+"/private/recall"):
            self.assertEqual(exchange(self.host, path, self.a)[0], 403)
        decisions = iter((True, False))
        def during_read(**subject):
            return dict(subject, installed=True, enabled=next(decisions), spaces={self.group: "read"})
        catalog.agent_status = during_read
        read(403)
        catalog.agent_status = catalog.LEGACY
        read(200)

    def test_managed_invitation_status_timeout_rolls_back(self):
        state = iter((True, False))
        def lookup(**subject):
            if not next(state, True):
                raise TimeoutError
            return dict(subject, installed=True, enabled=True, spaces={self.group: "read"})
        self.ctx.catalog.agent_status = lookup
        invite = self.create()
        self.assertEqual(self.join(invite)[0], 503)
        self.assertEqual(self.owner(self.members)["items"], [])
        self.assertEqual(self.create(), invite)
        self.denied(self.a)
        received = self.join(invite)
        self.assertEqual(received[0], 200)
        self.assertEqual(self.join(invite), received)
        self.assertEqual(self.owner(self.members)["items"], [self.grant])
        self.assertFalse(self.owner(self.base)["items"])

    def test_selected_agent_only_and_independent_revoke(self):
        invite = self.create()
        self.assertEqual(self.create(), invite)
        self.assertEqual(self.owner(self.members)["items"], [])
        self.assertEqual(self.owner(self.base)["items"][0]["member"], self.agent)
        self.denied(self.a)
        self.denied(self.b)
        self.assertEqual(self.join(invite, self.b)[0], 404)
        self.assertEqual(self.join(invite, self.ctx.app_token(self.agent, "elsewhere"))[0], 404)
        self.assertEqual(self.join(dict(invite, space=self.other))[0], 404)
        self.assertEqual(self.join(invite, "invalid")[0], 401)
        self.assertEqual(self.join(invite, key="")[0], 400)
        for field in (self.body, dict(role="write"), dict(workspace="workspace-a"), dict(channel="shared")):
            self.assertEqual(self.join({**invite, **field})[0], 400)
        preview = self.owner(self.path, self.draft)
        with ThreadPoolExecutor(4) as pool:
            replies = list(pool.map(self.join, [invite]*4))
        self.assertEqual(replies, [(200, dict(self.grant, space=self.group, published_only=True))]*4)
        self.assertEqual(self.owner(self.members)["items"], [self.grant])
        self.assertFalse(self.owner(self.base)["items"])
        self.owner(self.base + "/" + invite["invite"], method="DELETE", expected=409)
        self.owner(self.path, dict(self.draft, confirmation=preview["confirmation"]), expected=409)
        self.denied(self.b)
        self.assertEqual(exchange(self.host, self.listing, self.a)[1]["items"][0]["id"], self.group)
        draft = self.ctx.catalog.store(self.group).save(dict(title="Plan", body="Unpublished"))
        hits = exchange(self.host, self.search + "?q=Plan", self.a)[1]["items"]
        self.assertEqual([x["id"] for x in hits], [self.entry])
        status, record = exchange(self.host, self.read, self.a)
        self.assertEqual((status, record["body"]), (200, self.draft["body"]))
        self.assertEqual(record["provenance"], dict(space=self.group, entry=self.entry, revision=1))
        self.assertNotIn(self.note, json.dumps([hits, record]))
        self.assertEqual(exchange(self.host, self.search + "/" + draft["id"], self.a)[0], 404)
        for other in (self.source, self.other):
            self.assertEqual(exchange(self.host, f"{self.listing}/{other}/entries", self.a)[0], 403)
        self.assertEqual(exchange(self.host, self.search, self.a, self.draft)[0], 404)
        self.assertEqual(self.join(self.create(self.peer), self.b)[0], 200)
        self.owner(self.members, dict(self.grant, role=None, expected_role="read"))
        self.denied(self.a)
        self.assertEqual(self.join(invite)[0], 404)
        self.assertEqual(exchange(self.host, self.read, self.b)[0], 200)
        self.owner(self.members, dict(self.grant, member=self.peer, role=None))
        self.denied(self.b)

    def test_cancel_expire_scope_and_direct_grant(self):
        guest = self.ctx.browser("human-b")
        guest(self.base, self.body, expected=404)
        self.owner(self.base, self.body, member=None, expected=412)
        self.owner(self.base, dict(self.body, role="read"), expected=400)
        self.owner(f"/{self.source}/agent-invites", self.body, expected=404)
        invite = self.create()
        path = self.base + "/" + invite["invite"]
        guest(path, method="DELETE", expected=404)
        self.owner(path, method="DELETE")
        again = self.create()
        self.assertNotEqual(invite, again)
        self.owner(path, method="DELETE", expected=409)
        self.assertEqual(self.join(invite)[0], 404)
        with closing(self.ctx.catalog.connect()) as db, db:
            db.execute("UPDATE browser_agent_invites SET expires=0")
        self.assertEqual(self.join(again)[0], 404)
        self.assertFalse(self.owner(self.base)["items"])
        third = self.create()
        self.owner(self.members, self.grant)
        self.owner(self.base, self.body, expected=409)
        self.owner(self.members, dict(self.grant, role=None))
        self.assertEqual(self.join(third)[0], 404)
        self.denied(self.a)

    def test_replay_racing_revoke_and_first_claim_racing_cancel(self):
        first = self.create()
        with ThreadPoolExecutor(2) as pool:
            claim = pool.submit(self.join, first)
            cancel = pool.submit(self.owner, self.base + "/" + first["invite"], method="DELETE",
                                 expected=(200, 409))
            code = claim.result()[0]
            self.assertIn(code, (200, 404))
            self.assertEqual(cancel.result().get("cancelled", False), code == 404)
            if code == 404:
                first = self.create()
                self.assertEqual(self.join(first)[0], 200)
            retry = pool.submit(self.join, first)
            self.owner(self.members, dict(self.grant, role=None, expected_role="read"))
            self.assertIn(retry.result()[0], (200, 404))
        self.assertEqual(self.join(first, key="new")[0], 404)
        self.denied(self.a)


if __name__ == "__main__":
    unittest.main()
