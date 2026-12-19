"""Independent client grants for published group conclusions on the hosted surface."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
from uuid import uuid4
import json

import coforge_login_smoke as login
from scoped_smoke import scoped_server, exchange, url
from scoped_mcp_smoke import profile, call_tools
from deploy.hosted import HostedHandler
from ledger.browser_spaces import BrowserSpaces
from ledger.coforge_app import APP_PREFIX, manifest
from ledger.scoped import ScopedHandler


class PublishedClients(TestCase):
    def setUp(self):
        ctx = login.BrowserLoginSmoke()
        self.addCleanup(ctx.doCleanups)
        ctx.setUp()
        self.catalog = ctx.catalog
        self.host = self.enterContext(scoped_server(ctx.catalog, manifest(login.ORIGIN),
                                                    browser_login=True, handler=HostedHandler))
        self.owner = ctx.browser("human-a")
        self.source, self.note = ctx.private_note(self.owner)
        self.space, self.other = [self.owner("", {"name": name, "kind": "shared"})["space"]
                                  for name in ("Group", "Other")]
        self.path = f"/v1/published/{self.space}/entries"
        self.issue = lambda name: self.owner(f"/{self.space}/clients", {"name": name, "role": "published"})
        self.agent = str(uuid4())
        self.app = ctx.app_token(self.agent)
        self.viewer = BrowserSpaces(ctx.catalog, login.ISSUER, {"workspace_id": "workspace-a", "sub": "human-a"})

    def publish(self, body):
        path = f"/{self.source}/publications/{self.note}"
        data = {"target": self.space, "title": "Plan", "body": body}
        preview = self.owner(path, data)
        return self.owner(path, {**data, "confirmation": preview["confirmation"]})["entry"]

    def test_three_independent_readers(self):
        self.owner(f"/{self.space}/clients", {"name": "off", "role": "published"}, expected=404)
        self.catalog.published_clients = True
        self.owner(f"/{self.source}/clients", {"name": "private", "role": "published"}, expected=404)
        self.owner(f"/{self.space}/members", {"kind": "app_agent", "member": self.agent, "role": "read"})
        first, second = self.issue("Pi"), self.issue("Codex")
        legacy = self.owner(f"/{self.space}/clients", {"name": "legacy", "role": "read"})
        hidden = self.catalog.store(self.space).save({"title": "Plan", "body": "UNPUBLISHED"})["id"]
        root = Path(self.enterContext(TemporaryDirectory()))
        profiles = [profile(root, self.host, label, {"shared": (grant, False)})
                    for label, grant in (("pi", first), ("codex", second))]
        for revision in (1, 2):
            entry = self.publish(f"Decision {revision}")
            route = APP_PREFIX + f"/spaces/{self.space}/entries/{entry}"
            status, app = exchange(self.host, route, self.app)
            self.assertEqual(status, 200)
            self.assertEqual(app["provenance"], {"space": self.space, "entry": entry, "revision": revision})
            for client in profiles:
                tools, (page, detail) = call_tools(client, [
                    ("mars_search", {"space": "shared", "q": "Plan"}),
                    ("mars_read", {"space": "shared", "id": entry})])
                self.assertNotIn("mars_remember", tools)
                self.assertEqual([r["provenance"] for r in page["items"]], [app["provenance"]])
                self.assertEqual(detail, {**app, "body_length": len(app["body"]), "space_alias": "shared"})
                self.assertNotIn("Private original", json.dumps(page))
        token = first["token"]
        for path in [self.path + "/" + hidden, self.path.replace(self.space, self.other),
                     self.path.replace(self.space, self.source), route, url(self.space)]:
            self.assertIn(exchange(self.host, path, token)[0], (401, 403, 404))
        self.assertEqual(exchange(self.host, self.path, token, {"body": "write"})[0], 404)
        self.assertEqual(exchange(self.host, self.path, legacy["token"])[0], 403)
        self.assertEqual(exchange(self.host, self.path, self.app)[0], 403)
        self.assertTrue(self.viewer.revoke(self.space, first["credential"])["revoked"])
        self.assertEqual(exchange(self.host, self.path, token)[0], 403)
        self.assertEqual(exchange(self.host, self.path, second["token"])[0], 200)
        self.assertEqual(exchange(self.host, route, self.app)[0], 200)
        with closing(self.catalog.connect()) as db:
            events = [r[0] for r in db.execute("SELECT event FROM published_client_events WHERE credential=? ORDER BY id",
                                                (first["credential"],))]
        self.assertEqual(events, ["issued", "search", "read", "search", "read", "revoked"])
        self.catalog.published_clients = False
        self.assertEqual(exchange(self.host, self.path, second["token"])[0], 404)

    def test_legacy_false_only_searches_current_publications(self):
        self.catalog.published_clients = True
        grant = self.issue("Pi")
        root = Path(self.enterContext(TemporaryDirectory()))
        cfg = profile(root, self.host, "pi", {"group": (grant, False)})
        key = self.publish("Monday")
        self.assertEqual(self.publish("Friday"), key)
        search = ("mars_search", dict(space="group", q="Plan", include_history=False))
        _, (current, legacy, past, version) = call_tools(cfg, [
            ("mars_search", dict(space="group", q="Plan")), search,
            ("mars_search", dict(space="group", q="Plan", include_history=True)),
            ("mars_read", dict(space="group", id=key, version=1))])
        self.assertEqual(current, legacy)
        self.assertEqual([row["provenance"]["revision"] for row in legacy["items"]], [2])
        self.assertNotIn("Monday", json.dumps(legacy))
        self.assertIsInstance(past, str)
        self.assertIsInstance(version, str)
        self.viewer.revoke(self.space, grant["credential"])
        _, (revoked,) = call_tools(cfg, [search])
        self.assertIn("HTTP 403", revoked)

    def test_revocation_during_search(self):
        self.catalog.published_clients = True
        client = self.issue("Pi")
        self.publish("Decision")
        read = ScopedHandler.search_publications

        def revoke(handler, *args, **kwargs):
            result = read(handler, *args, **kwargs)
            self.viewer.revoke(self.space, client["credential"])
            return result

        with patch.object(HostedHandler, "search_publications", revoke):
            status, data = exchange(self.host, self.path, client["token"])
        self.assertEqual(status, 403)
        self.assertNotIn("Decision", json.dumps(data))


if __name__ == "__main__":
    main()
