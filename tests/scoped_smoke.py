"""Exercise scoped credentials and record isolation over real HTTP."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger.scoped import ScopedHandler, SpaceCatalog
from ledger.server import load_token
from ledger.store import Store

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def scoped_server(catalog, app_manifest=None, browser_login=None, *, handler=ScopedHandler):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        server.catalog = catalog
        server.app_manifest = app_manifest
        server.browser_login = browser_login
        server.verbose = False
        worker = Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()


def url(space, suffix=""):
    return f"/v1/spaces/{space}/entries{suffix}"


def exchange(endpoint, path, token="", data=None, method=None, *, headers=None):
    request = Request(endpoint + path, method=method, data=json.dumps(data).encode() if data is not None else None,
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json", **(headers or {})})
    try:
        response = urlopen(request, timeout=5)
    except HTTPError as error:
        response = error
    with response:
        return response.code, json.load(response)


class ScopedSmoke(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        directory = resources.enter_context(tempfile.TemporaryDirectory())
        self.directory = Path(directory)
        self.catalog = SpaceCatalog(directory)
        self.a = self.catalog.create_space("work", "agent", "agent-a")["space"]
        self.b = self.catalog.create_space("work", "agent", "agent-b")["space"]
        self.team = self.catalog.create_space("work", "team", "project-123")["space"]
        self.a_token = self.catalog.issue(self.a, "agent-a", "write")["token"]
        self.b_token = self.catalog.issue(self.b, "agent-b", "write")["token"]
        self.sync = self.catalog.issue(self.team, "mirror-job", "sync")["token"]
        self.endpoint = resources.enter_context(scoped_server(self.catalog))

    def create(self, space, token, body):
        status, item = exchange(self.endpoint, url(space), token,
                                {"request_id": str(uuid4()), "title": "Test decision", "body": body})
        self.assertEqual(status, 200)
        self.assertEqual(item["space"], space)
        return item["id"]

    def test_private_lookup_and_search_are_isolated(self):
        private_a = self.create(self.a, self.a_token, "quartz private decision from A")
        private_b = self.create(self.b, self.b_token, "osmium private decision from B")
        status, own = exchange(self.endpoint, url(self.a, "/" + private_a), self.a_token)
        self.assertEqual(status, 200)
        self.assertIn("quartz", own["body"])
        status, result = exchange(self.endpoint, url(self.a, "?q=quartz"), self.a_token)
        self.assertEqual(status, 200)
        self.assertEqual([entry["id"] for entry in result["items"]], [private_a])
        status, result = exchange(self.endpoint, url(self.b, "?q=quartz"), self.b_token)
        self.assertEqual((status, result["items"]), (200, []))
        self.assertEqual(exchange(self.endpoint, url(self.a, "/" + private_a), self.b_token)[0], 403)
        self.assertEqual(exchange(self.endpoint, url(self.b, "/" + private_a), self.b_token)[0], 404)
        self.assertEqual(exchange(self.endpoint, url(self.a, "/" + private_b), self.a_token)[0], 404)
        self.assertEqual(exchange(self.endpoint, url(self.b, "?space=" + self.a), self.b_token)[0], 400)
        with self.assertRaises(ValueError):
            self.catalog.issue(self.a, "agent-b", "read")
        with self.assertRaises(ValueError):
            self.catalog.issue(self.a, "agent-a", "sync")

    def test_team_sharing_is_read_only_and_revoke_takes_effect(self):
        reader_a = self.catalog.issue(self.team, "agent-a", "read")
        reader_b = self.catalog.issue(self.team, "agent-b", "read")
        route = f"/v1/spaces/{self.team}/mirrors/{uuid4()}"
        event = {"version": 1, "state": "active", "title": "Deployment", "body": "Shared approved deployment",
                 "source_url": "https://example.test/decision"}
        self.assertEqual(exchange(self.endpoint, route, reader_a["token"], event, "PUT")[0], 403)
        status, record = exchange(self.endpoint, route, self.sync, event, "PUT")
        self.assertEqual(status, 200)
        team_item = record["entry_id"]
        payload = {"request_id": str(uuid4()), "title": "Unapproved", "body": "Team write blocked"}
        with self.assertRaises(ValueError):
            self.catalog.issue(self.team, "agent-b", "write")
        self.assertEqual(exchange(self.endpoint, url(self.team), self.a_token)[0], 403)
        self.assertEqual(exchange(self.endpoint, url(self.team), reader_a["token"], payload)[0], 403)
        self.assertEqual(exchange(self.endpoint, url(self.team), self.sync, payload)[0], 403)
        self.assertEqual(exchange(self.endpoint, url(self.team), reader_a["token"])[1]["items"][0]["id"], team_item)
        self.assertEqual(exchange(self.endpoint, url(self.team, "/" + team_item), reader_b["token"])[0], 200)
        updated = subprocess.check_output([
            sys.executable, "-m", "ledger.scoped", "--data", str(self.directory),
            "revoke", "--credential", reader_a["credential"],
        ], cwd=ROOT, text=True)
        self.assertEqual(json.loads(updated), {"revoked": True})
        self.assertEqual(exchange(self.endpoint, url(self.team), reader_a["token"])[0], 401)
        self.assertEqual(exchange(self.endpoint, url(self.team, "/" + team_item), reader_a["token"])[0], 401)
        self.assertEqual(exchange(self.endpoint, url(self.team, "/" + team_item), reader_b["token"])[0], 200)

    def test_people_choose_private_or_collaborative_memory(self):
        alice = self.catalog.create_space("work", "user", "alice")["space"]
        bob = self.catalog.create_space("work", "user", "bob")["space"]
        shared = self.catalog.create_space("work", "shared", "onboarding")["space"]
        alice_pi = self.catalog.issue(alice, "alice", "write")["token"]
        alice_codex = self.catalog.issue(alice, "alice", "read")["token"]
        bob_pi = self.catalog.issue(bob, "bob", "write")["token"]
        alice_shared = self.catalog.issue(shared, "alice", "write")["token"]
        bob_shared = self.catalog.issue(shared, "bob", "read")["token"]

        private_note = self.create(alice, alice_pi, "Alice private preferred notebook")
        self.assertEqual(exchange(self.endpoint, url(alice, "/" + private_note), alice_codex)[0], 200)
        self.assertEqual(exchange(self.endpoint, url(alice, "/" + private_note), bob_pi)[0], 403)
        self.assertEqual(exchange(self.endpoint, url(shared, "/" + private_note), bob_shared)[0], 404)
        with self.assertRaises(ValueError):
            self.catalog.issue(alice, "bob", "read")
        shared_note = self.create(shared, alice_shared, "Onboarding approved workflow")
        self.assertEqual(exchange(self.endpoint, url(shared, "/" + shared_note), bob_pi)[0], 403)
        self.assertEqual(exchange(self.endpoint, url(shared, "/" + shared_note), bob_shared)[0], 200)

    def test_private_host_credential_is_distinct_and_bound_to_one_agent(self):
        agent = self.catalog.issue(self.a, "agent-a", "private")["token"]
        path = f"/v1/spaces/{self.a}/private-memory"
        other = f"/v1/spaces/{self.b}/private-memory"
        conversation = str(uuid4())
        command = {"operation": "save", "key": "launch", "revision": "new", "kind": "decision",
                   "title": "Morning release", "source": "Authorized review",
                   "content": "Hold until calibration is complete.", "applicability": "release",
                   "conversationId": conversation}
        self.assertEqual(exchange(self.endpoint, path, self.a_token, command)[0], 403)
        self.assertEqual(exchange(self.endpoint, other, agent, command)[0], 403)
        self.assertEqual(exchange(self.endpoint, url(self.a), agent)[0], 403)
        status, saved = exchange(self.endpoint, path, agent, command)
        self.assertEqual(status, 200)
        entry = saved["entries"][0]
        self.assertEqual(exchange(self.endpoint, path, agent, command)[0], 409)
        search = {"operation": "search", "query": "calibration"}
        self.assertEqual(exchange(self.endpoint, path, agent, search)[1], {"entries": []})
        self.assertEqual(exchange(self.endpoint, path, agent, {**search, "conversationId": conversation})[1],
                         {"entries": [entry]})
        list_command = {"operation": "list", "allConversations": True, "kind": "decision"}
        self.assertEqual(exchange(self.endpoint, path, agent, list_command)[1], {"entries": [entry]})
        self.assertEqual(exchange(self.endpoint, path, agent, {"operation": "archive",
                         "key": "launch", "revision": entry["revision"]})[0], 200)
        self.assertEqual(exchange(self.endpoint, path, agent, list_command)[1], {"entries": []})


    def test_source_versions_and_retraction_survive_retry_and_restart(self):
        source_id = str(uuid4())
        route = f"/v1/spaces/{self.team}/mirrors/{source_id}"
        read = self.catalog.issue(self.team, "release-agent", "read")["token"]
        v1 = {"version": 1, "state": "active", "title": "Orion cache",
              "body": "Orion cache expiration is originally 10 minutes",
              "source_url": "https://example.test/orion/version-1", "pinned": True}
        v2 = {**v1, "version": 2, "body": "Orion cache expiration is currently 20 minutes",
              "source_url": "https://example.test/orion/version-2"}
        status, created = exchange(self.endpoint, route, self.sync, v1, "PUT")
        self.assertEqual(status, 200)
        record_url = url(self.team, "/" + created["entry_id"])
        self.assertEqual(exchange(self.endpoint, route, self.sync, v1, "PUT"), (200, created))
        self.assertEqual(exchange(self.endpoint, route, self.sync, {**v1, "body": "Conflict"}, "PUT")[0], 409)
        _, corrected = exchange(self.endpoint, route, self.sync, v2, "PUT")
        self.assertEqual(corrected["entry_id"], created["entry_id"])
        status, evidence = exchange(self.endpoint, record_url, read)
        self.assertEqual(status, 200)
        self.assertIn("20 minutes", evidence["body"])
        self.assertEqual(evidence["provenance"],
                         {"source_id": source_id, "source_version": 2, "source_url": v2["source_url"]})
        self.assertEqual(exchange(self.endpoint, route, self.sync, v1, "PUT"), (200, corrected))
        tombstone = {"version": 3, "state": "archived"}
        status, archived = exchange(self.endpoint, route, self.sync, tombstone, "PUT")
        self.assertEqual((status, archived["entry_id"]), (200, None))
        with scoped_server(SpaceCatalog(self.directory)) as restarted:
            self.assertEqual(exchange(restarted, route, self.sync, v2, "PUT"), (200, archived))
            self.assertEqual(exchange(restarted, record_url, read)[0], 404)
            self.assertEqual(exchange(restarted, url(self.team, "?q=orion"), read)[1]["items"], [])

    def test_duplicate_writes_and_restart(self):
        data = {"request_id": str(uuid4()), "title": "Retry", "body": "Only one entry"}
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: exchange(self.endpoint, url(self.a), self.a_token, data), range(5)))
        self.assertTrue(all(status == 200 for status, _ in results))
        record_ids = {item["id"] for _, item in results}
        self.assertEqual(len(record_ids), 1)
        result = exchange(self.endpoint, url(self.a), self.a_token, {**data, "body": "Different entry"})
        self.assertEqual(result[0], 409)

        with scoped_server(SpaceCatalog(self.directory)) as restarted:
            self.assertEqual(exchange(restarted, url(self.a), self.a_token, data)[1]["id"], next(iter(record_ids)))
            _, items = exchange(restarted, url(self.a), self.a_token)
            self.assertEqual(len(items["items"]), 1)
            self.assertEqual(exchange(restarted, url(self.a), self.a_token, {**data, "space": self.b})[0], 400)

    def test_legacy_data_and_routes_are_unavailable(self):
        local = Store(self.directory / "ledger.db")
        legacy = local.save({"title": "Local memory", "body": "Kept on old endpoint"})
        legacy_token = load_token(self.directory)
        self.assertEqual(exchange(self.endpoint, url(self.a), legacy_token)[0], 401)
        self.assertEqual(exchange(self.endpoint, url(self.a), self.a_token)[1]["items"], [])
        self.assertEqual(exchange(self.endpoint, url(self.a, "/" + legacy["id"]), self.a_token)[0], 404)
        for path in ("/", "/api/export", "/api/spaces", "/api/search", "/v1/spaces"):
            self.assertEqual(exchange(self.endpoint, path, self.a_token)[0], 404)
        self.assertEqual(exchange(self.endpoint, "/api/restore", self.a_token, {})[0], 404)
        self.assertEqual(exchange(self.endpoint, url(self.a), self.a_token, method="DELETE")[0], 404)
        self.assertEqual(local.get(legacy["id"])["body"], "Kept on old endpoint")


if __name__ == "__main__":
    unittest.main()
