"""Verify channel mirror and roster isolation with signed CoForge Agent fixtures."""
from contextlib import ExitStack, closing
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from time import time
from unittest.mock import patch
from uuid import uuid4
import unittest

from coforge_identity_smoke import APP, ISSUER, FixtureKeys, jwt, ec
from scoped_smoke import exchange, scoped_server, url

from ledger.coforge_access_sync import refresh
from ledger.coforge_identity import CoForgeVerifier, set_modes, set_team_access
from ledger.scoped import SpaceCatalog


class AccessSyncSmoke(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        self.workspace, self.a, self.b, self.c = (str(uuid4()) for _ in range(4))
        self.signing = ec.generate_private_key(ec.SECP256R1())
        verifier = CoForgeVerifier(ISSUER, APP, keys=FixtureKeys(self.signing.public_key()))
        directory = resources.enter_context(TemporaryDirectory())
        self.catalog = SpaceCatalog(directory, coforge=verifier)
        self.endpoint = resources.enter_context(scoped_server(self.catalog))
        self.live = {}
        resources.enter_context(patch("ledger.coforge_access_sync.source_roster",
                                      side_effect=lambda target, **_: self.live[target]))
        self.first = self.scope("first")
        self.second = self.scope("second")
        with closing(self.catalog.connect()) as db, db:
            for agent in (self.a, self.b, self.c):
                set_modes(db, ISSUER, self.workspace, agent, team=True)

    def scope(self, name):
        channel = str(uuid4())
        space = self.catalog.create_space(self.workspace, "team", name,
                                          issuer=ISSUER, channel=channel)["space"]
        return {"workspace": self.workspace, "issuer": ISSUER, "space": space,
                "channel_id": channel, "channel_target": f"#{name}", "lease_seconds": 30}

    def token(self, agent):
        stamp = int(time())
        return jwt.encode({"iss": ISSUER, "aud": APP, "client_id": APP, "sub": agent, "type": "agent",
                           "workspace_id": self.workspace, "iat": stamp, "exp": stamp + 300}, self.signing,
                          algorithm="ES256", headers={"typ": "at+jwt", "kid": "fixture"})

    def roster(self, scope, *members, archived=False):
        return {"workspaceId": self.workspace, "channelId": scope["channel_id"], "archived": archived,
                "agents": [{"id": agent, "name": "a-handle-can-change"} for agent in members]}

    def grant(self, scope, *members):
        self.live[scope["channel_target"]] = self.roster(scope, *members)
        return refresh(self.catalog, scope, read_roster=lambda _: self.roster(scope, *members))[0]

    def read(self, scope, agent):
        return exchange(self.endpoint, url(scope["space"]), self.token(agent))[0]

    def test_overlapping_rosters_with_removal_expiry_and_archive(self):
        self.grant(self.first, self.a, self.b)
        self.grant(self.second, self.b, self.c)
        self.assertEqual([self.read(self.first, agent) for agent in [self.a, self.b, self.c]], [200, 200, 403])
        self.assertEqual([self.read(self.second, agent) for agent in [self.a, self.b, self.c]], [403, 200, 200])
        self.assertEqual(self.grant(self.first, self.a), {"renewed": 1, "revoked": 1})
        self.assertEqual(self.read(self.first, self.b), 403)
        self.assertEqual(self.read(self.second, self.b), 200)
        refresh(self.catalog, self.second, read_roster=lambda _: self.roster(self.second, self.c, archived=True))
        self.assertEqual(self.read(self.second, self.c), 403)
        with patch("ledger.coforge_identity.time", return_value=time() + 31):
            self.assertEqual(self.read(self.first, self.a), 403)

    def test_remote_mcp_keeps_the_other_team_available_after_one_channel_revokes(self):
        self.grant(self.first, self.a, self.b)
        self.grant(self.second, self.b, self.c)
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        token = self.token(self.b)

        def list_tools(scope):
            return exchange(self.endpoint, f"/v1/spaces/{scope['space']}/mcp", token, request)

        status, reply = list_tools(self.first)
        self.assertEqual(status, 200)
        self.assertEqual({tool["name"] for tool in reply["result"]["tools"]}, {"mars_search", "mars_read"})
        self.grant(self.first, self.a)
        self.assertEqual(list_tools(self.first)[0], 403)
        self.assertEqual(list_tools(self.second)[0], 200)

    def test_realistic_proxy_denial_removes_the_configured_channel_immediately(self):
        self.grant(self.first, self.a, self.b)
        refusal = "Error: HTTP 404\nCode: CHANNEL_MEMBERS_FAILED\nProxy upstream status: 404\n"
        with patch("ledger.coforge_access_sync.subprocess.run", return_value=CompletedProcess(
            args=[], returncode=1, stdout="", stderr=refusal,
        )):
            outcome, _ = refresh(self.catalog, self.first)
        self.assertEqual(outcome, {"renewed": 0, "revoked": 2})
        self.assertEqual(self.read(self.first, self.a), 403)

    def test_older_response_cannot_restore_revoked_membership(self):
        self.grant(self.first, self.a, self.b)

        def late_response(_):
            self.grant(self.first, self.a)
            return self.roster(self.first, self.a, self.b)

        self.assertEqual(refresh(self.catalog, self.first, read_roster=late_response)[0],
                         {"superseded": True})
        self.assertEqual(self.read(self.first, self.b), 403)
        with self.assertRaises(ValueError):
            refresh(self.catalog, self.first, read_roster=lambda _: self.roster(self.second, self.b))

    def test_live_revocation_and_unavailable_roster_close_every_read_path(self):
        from ledger.coforge_app import APP_PREFIX, manifest
        scope = self.first
        space = scope["space"]
        self.grant(scope, self.a, self.b)
        token = self.token(self.b)
        sync = self.catalog.issue(space, "mirror", "sync")["token"]
        path = f"/v1/spaces/{space}/mirrors/{uuid4()}"
        event = {"source_channel_id": scope["channel_id"], "version": 1, "state": "active",
                 "title": "Release", "body": "Monday", "source_url": "https://coforge.test/release"}
        status, mirror = exchange(self.endpoint, path, sync, event, "PUT")
        self.assertEqual(status, 200)
        direct = url(space, "/" + mirror["entry_id"])
        search = url(space, "?q=Release")
        rpc = dict(jsonrpc="2.0", id=1, method="tools/call",
                   params={"name": "mars_search", "arguments": {"q": "Release"}})
        with scoped_server(self.catalog, manifest("https://mars.test")) as origin:
            def check(expected):
                for endpoint, payload in [(direct, None), (search, None), (APP_PREFIX + direct[3:], None),
                                          (APP_PREFIX + search[3:], None), (f"/v1/spaces/{space}/mcp", rpc)]:
                    status, data = exchange(origin, endpoint, token, payload)
                    self.assertEqual(status, expected)
                    if expected != 200:
                        self.assertNotIn("Monday", str(data))
                self.assertEqual(bool(exchange(origin, APP_PREFIX + "/spaces", token)[1]["items"]), expected == 200)
            check(200)
            self.live["#first"] = self.roster(scope, self.a)
            check(403)
            self.live["#first"] = self.roster(self.second, self.b)
            check(403)
            with patch("ledger.coforge_access_sync.source_roster", side_effect=OSError("offline")):
                check(403)
            with patch("ledger.coforge_access_sync.source_roster",
                       side_effect=[self.roster(scope, self.b), self.roster(scope)]):
                self.assertEqual(exchange(origin, direct, token)[0], 403)

    def test_bound_space_rejects_independent_and_sync_readers(self):
        space = self.first["space"]
        with closing(self.catalog.connect()) as db, db:
            legacy = self.catalog.mint_credential(db, space, "former", "read")["token"]
        sync = self.catalog.issue(space, "mirror", "sync")["token"]
        for token in (legacy, sync):
            self.assertEqual(exchange(self.endpoint, url(space), token)[0], 403)
            self.assertEqual(exchange(self.endpoint, f"/v1/spaces/{space}/mcp", token,
                                      {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})[0], 403)
        with self.assertRaises(ValueError):
            self.catalog.issue(space, "member", "read")

    def test_unleased_legacy_mirror_hidden_and_new_mirror_has_finite_lifetime(self):
        scope = self.first
        space = scope["space"]
        self.grant(scope, self.a)
        auth = self.token(self.a)
        sync = self.catalog.issue(space, "mirror", "sync")["token"]
        path = f"/v1/spaces/{space}/mirrors/{uuid4()}"
        event = {"source_channel_id": scope["channel_id"], "version": 1, "state": "active",
                 "title": "Review", "body": "Monday", "source_url": "https://coforge.test/release"}
        with patch("ledger.team_mirror.time", return_value=100):
            status, result = exchange(self.endpoint, path, sync, event, "PUT")
        self.assertEqual(status, 200)
        direct = url(space, "/" + result["entry_id"])
        with patch("ledger.scoped.time", return_value=101):
            self.assertEqual(exchange(self.endpoint, direct, auth)[0], 200)
        with patch("ledger.scoped.time", return_value=401):
            self.assertEqual(exchange(self.endpoint, direct, auth)[0], 404)
            self.assertEqual(exchange(self.endpoint, url(space), auth)[1]["items"], [])
        with self.catalog.store(space).connect(write=True) as db:
            db.execute("UPDATE team_mirror_receipts SET refreshed_until=NULL")
        self.assertEqual(exchange(self.endpoint, direct, auth)[0], 404)
        self.assertEqual(exchange(self.endpoint, url(space), auth)[1]["items"], [])

    def test_bound_space_rejects_mirrors_from_a_different_channel(self):
        scope = self.first
        sync = self.catalog.issue(scope["space"], "mirror", "sync")["token"]
        path = f"/v1/spaces/{scope['space']}/mirrors/{uuid4()}"
        event = {"version": 1, "state": "active", "title": "Approval", "body": "Fictional approved record",
                 "source_url": "https://coforge.test/records/1"}
        self.assertEqual(exchange(self.endpoint, path, sync, event, "PUT")[0], 403)
        self.assertEqual(exchange(self.endpoint, path, sync,
                                  {**event, "source_channel_id": self.second["channel_id"]}, "PUT")[0], 403)
        self.assertEqual(exchange(self.endpoint, path, sync,
                                  {**event, "source_channel_id": scope["channel_id"]}, "PUT")[0], 200)
        with closing(self.catalog.connect()) as db, db, self.assertRaises(ValueError):
            set_team_access(db, ISSUER, self.workspace, self.b, scope["space"], 60)


if __name__ == "__main__":
    unittest.main()
