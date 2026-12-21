"""Local overview, independent of the browser-owner scoped service."""
from http.server import ThreadingHTTPServer
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger.server import Handler
from ledger.store import Store


class Recent(unittest.TestCase):
    def test_local_recent_and_counts(self):
        with TemporaryDirectory() as root, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
            db = http.store = Store(Path(root)/"sample.db")
            http.intelligence = SimpleNamespace(knowledge=None)
            http.allowed_hosts = {"127.0.0.1"}
            http.verbose = False
            http.token, http.browser_token, http.web_token = str(uuid4()), str(uuid4()), ""
            thread = Thread(target=http.serve_forever, daemon=True)
            thread.start()

            def get(path, expected=200, allowed=True):
                request = Request(f"http://127.0.0.1:{http.server_port}/api/{path}")
                if allowed:
                    request.add_header("X-Ledger-Session", http.browser_token)
                try:
                    response = urlopen(request, timeout=5)
                except HTTPError as error:
                    response = error
                with response:
                    self.assertEqual(response.status, expected)
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    return json.load(response)

            try:
                db.save_space(dict(id="second", name="Separate"))
                db.save(dict(space="second", title="Other", body="Hidden"))
                for i in range(8):
                    db.save(dict(title=f"Pin {i}", body="old", pinned=True))
                for kind in ("topics", "library"):
                    db.save(dict(title=kind, body="test", collection=kind))
                for n, source in enumerate(("pi", "pi", "codex")):
                    db.capture(dict(source=source, native_id=str(n), messages=[
                        dict(id=x, role=x, text="Test") for x in ("user", "assistant")]))
                db.activity("codex")
                latest = db.save(dict(title="Newest", body="visible", source="pi"))
                stats = get("stats")
                self.assertEqual(stats["counts"], dict(memories=9, topics=1, library=1, threads=3))
                self.assertEqual({r["source"]:r["count"] for r in stats["sources"]}, {"pi":2,"codex":1})
                other = get("stats?space=second")
                self.assertEqual(other["sources"], [])
                self.assertEqual(other["connectors"], stats["connectors"])
                self.assertTrue(all(r["pinned"] for r in db.search(limit=8)["items"]))
                first = get("search?order=recent")
                self.assertEqual(first["items"][0]["id"], latest["id"])
                self.assertEqual(first["next_offset"], 8)
                second = get("search?order=recent&offset=8")
                self.assertEqual(len({r["id"] for r in first["items"]+second["items"]}), 14)
                self.assertNotIn("Other", json.dumps([first, second]))
                self.assertEqual(len(get("search?order=recent&source=pi&collection=threads")["items"]), 2)
                get("search?order=recent", 401, False)
                get("search?order=recent&q=x", 400)
                get("search?order=recent&include_history=1", 400)
            finally:
                http.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
