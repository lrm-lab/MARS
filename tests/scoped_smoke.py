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
def scoped_server(catalog):
    with ThreadingHTTPServer(("127.0.0.1", 0), ScopedHandler) as server:
        server.catalog = catalog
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


def exchange(endpoint, path, token="", data=None, method=None):
    request = Request(endpoint + path, method=method, data=json.dumps(data).encode() if data is not None else None,
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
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
        team_item = self.create(self.team, self.sync, "shared approved deployment")
        payload = {"request_id": str(uuid4()), "title": "Unapproved", "body": "Team write blocked"}
        with self.assertRaises(ValueError):
            self.catalog.issue(self.team, "agent-b", "write")
        self.assertEqual(exchange(self.endpoint, url(self.team), self.a_token)[0], 403)
        self.assertEqual(exchange(self.endpoint, url(self.team), reader_a["token"], payload)[0], 403)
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
