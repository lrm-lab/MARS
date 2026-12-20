"""Run the scoped service on a private container network behind an HTTPS gateway."""
import json
import os
import re
import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from ledger import (agent_invites, agent_status as managed, delegated_dm, hosted_dm, hosted_graph, hosted_search,
                    personal_devices, published_pairing, staging_private, staging_qa)
from ledger.protocol import ROOT
from ledger.coforge_app import APP_PREFIX, MANIFEST_PATH, manifest
from ledger.coforge_identity import CoForgeVerifier
from ledger.coforge_login import BrowserLogin, CALLBACK, LOGIN, LOGOUT, SESSION
from ledger.scoped import (BROWSER_SPACES_ROUTE, HOSTED_STATIC, PUBLISHED_ROUTE, TASK_RECALL_ROUTE,
                           RequestError, SpaceCatalog, ScopedHandler)

PORTAL = ROOT / "portal" / "dist"
ASSET = re.compile(r"/app/assets/([a-zA-Z0-9_-]+\.(js|css))")
PORT = 14244
SECRET = Path("/run/secrets/mars_client_secret")


class HostedHandler(ScopedHandler):
    """Registration exposes only public information and the application manifest."""
    login_destination = "/app/"

    def respond(self):
        path = urlsplit(self.path).path
        if path == MANIFEST_PATH:
            window = getattr(self.server, "dm_window", None)
            if self.command != "GET":
                return super().respond()
            headers = {}
            if self.client_address[0] == "127.0.0.1":
                catalog = self.server.catalog
                headers["X-MARS-Agent-Access"] = "legacy" if catalog.agent_status is catalog.LEGACY else "managed"
            qa = getattr(self.server.catalog, "qa", None)
            app = hosted_dm.discovery(self.server.app_manifest, window)
            self.result(200, staging_qa.discovery(app, qa.spec if qa else None), headers=headers)
            return
        if not self.server.browser_login:
            if self.command == "GET" and self.path in ("/", "/coforge/portal.css"):
                filename, mime = HOSTED_STATIC[path]
                if path == "/":
                    filename = "hosted.welcome.html"
                self.result(200, (ROOT / "web" / filename).read_bytes(), mime)
                return
            self.result(503, {"error": "Awaiting CoForge application registration"})
            return
        if self.command == "GET" and path == "/":
            # A temporary redirect permits image rollback. No fragment in
            # Location, so browsers retain legacy #workspace=... invitations.
            self.result(302, {}, headers={"Location": "/app/"})
            return
        if self.command == "GET" and path == "/app":
            self.result(308, {}, headers={"Location": "/app/"})
            return
        if self.command == "GET" and path.startswith("/app/"):
            asset = ASSET.fullmatch(path)
            if path == "/app/":
                filename, mime = PORTAL / "index.html", "text/html; charset=utf-8"
            elif asset:
                filename = PORTAL / "assets" / asset[1]
                mime = "text/javascript" if asset[2] == "js" else "text/css"
            else:
                self.result(404, {"error": "Unknown Web asset"})
                return
            if not filename.is_file():
                self.result(404, {"error": "Web asset unavailable"})
                return
            self.result(200, filename.read_bytes(), mime)
            return
        qa = getattr(self.server.catalog, "qa", None)
        if qa is not None:
            if self.command == "GET" and self.path == staging_qa.REVIEW + ".css":
                self.result(200, staging_qa.CSS, "text/css; charset=utf-8")
                return
            if qa.respond(self):
                return
        # The older inventory and private trial do not implement managed Agent consent.
        catalog = self.server.catalog
        if catalog.agent_status is not catalog.LEGACY and (
                path == "/v1/agent-shared-spaces" or path.startswith(staging_private.PREFIX)):
            raise RequestError(403, "Unavailable for managed Agents")
        if path.startswith(delegated_dm.PREFIX):
            receiver = getattr(self.server, "hosted_dm_receiver", None)
            if receiver is None and self.server.server_address[0] == "127.0.0.1":
                # Only loopback fixtures can inject a catalog receiver with a stub port.
                receiver = getattr(self.server.catalog, "dm_receiver", None)
            if receiver is None:
                self.result(404, {"error": "Endpoint not found"})
                return
            self.result(200, receiver.invoke(self, path, urlsplit(self.path).query))
            return
        if path.startswith(staging_private.PREFIX) and getattr(self.server.catalog, "private_trial", None):
            result = staging_private.invoke(self, path[len(staging_private.PREFIX):], urlsplit(self.path).query)
            self.result(200, result)
            return
        # Standard App identities cannot attest the complete task audience.
        if TASK_RECALL_ROUTE.fullmatch(path):
            self.result(404, {"error": "Automatic task recall unavailable"})
            return
        if (path in (LOGIN, LOGOUT, SESSION, CALLBACK)
                or path == "/v1/device-connect"
                or BROWSER_SPACES_ROUTE.fullmatch(path)
                or (self.command == "GET" and personal_devices.ROUTE.fullmatch(path))
                or (self.command in ("GET", "POST") and personal_devices.WRITE_ROUTE.fullmatch(path))
                or (self.command == "GET" and PUBLISHED_ROUTE.fullmatch(path))
                or (self.command == "GET" and published_pairing.ROUTE.fullmatch(path))
                or path.startswith(APP_PREFIX + "/")
                or path == "/v1/agent-shared-spaces"):
            return super().respond()
        self.result(404, {"error": "Endpoint not found"})


def open_catalog(directory, verifier):
    storage = os.environ.get("MARS_STORAGE", "sqlite")
    if storage == "sqlite":
        return SpaceCatalog(directory, coforge=verifier)
    if storage != "postgres" or os.environ.get("MARS_MODE") != "hosted":
        raise SystemExit("Unsupported hosted storage configuration")
    from ledger.postgres import PostgresCatalog, read_config
    try:
        return PostgresCatalog(directory, read_config(), coforge=verifier)
    except Exception:
        raise SystemExit("Hosted PostgreSQL unavailable or not initialized") from None


def main(*, agent_status=SpaceCatalog.LEGACY):
    checking = sys.argv[1:] == ["check"]
    if agent_status is SpaceCatalog.LEGACY and managed.selected(os.environ, check=checking):
        agent_status = managed.query
    access = "legacy" if agent_status is SpaceCatalog.LEGACY else "managed"
    app = manifest(os.environ["APP_ORIGIN"])
    trial = staging_private.configure(os.environ, app)
    qa = staging_qa.configure(os.environ, app)
    personal_accounts = personal_devices.configure(os.environ, app)
    window = hosted_dm.configure(os.environ, app, personal_accounts)
    graph_groups = hosted_graph.configure(os.environ, app)
    invite_groups = agent_invites.configure(os.environ, app)
    if checking:
        connection = HTTPConnection("127.0.0.1", PORT, timeout=3)
        try:
            # This single GET can straddle expiry. Accept only a complete manifest
            # valid at one end of the request, without extending the receiver window.
            before = staging_qa.discovery(hosted_dm.discovery(app, window), qa)
            connection.request("GET", MANIFEST_PATH)
            with connection.getresponse() as response:
                if response.getheader("X-MARS-Agent-Access") != access:
                    raise SystemExit("Unexpected MARS Agent access mode")
                observed = json.load(response) if response.status == 200 else None
            if observed != before and observed != staging_qa.discovery(hosted_dm.discovery(app, window), qa):
                raise SystemExit("Unexpected MARS application manifest")
            if os.environ.get("MARS_MODE") == "hosted":
                connection.request("GET", "/")
                redirect = connection.getresponse()
                redirect.read()
                if redirect.status != 302 or redirect.getheader("Location") != "/app/":
                    raise SystemExit("Unexpected portal redirect")
                connection.request("GET", "/app/")
                page = connection.getresponse()
                if page.status != 200 or not page.read():
                    raise SystemExit("MARS portal is unavailable")
                if os.environ.get("MARS_STORAGE") == "postgres":
                    from ledger.postgres import health_check
                    health_check()
        finally:
            connection.close()
        print("MARS_AGENT_ACCESS=" + access)
        return
    mode = os.environ["MARS_MODE"]
    verifier = CoForgeVerifier(os.environ["COFORGE_ISSUER"], os.environ["COFORGE_CLIENT_ID"])
    if mode == "hosted":
        login = BrowserLogin(app["app_origin"], verifier, SECRET.read_text().strip())
    elif mode == "registration":
        login = None
    else:
        raise SystemExit("Expected hosted or registration mode")
    os.umask(0o077)
    catalog = open_catalog("/data", verifier)
    catalog.agent_status = agent_status
    if "MARS_DEFAULT_PERSONAL" in os.environ:
        if not login or os.environ["MARS_DEFAULT_PERSONAL"] != "enabled" or not catalog.has_default_table:
            raise SystemExit("Personal defaults require hosted mode and offline add-personal")
        catalog.personal_defaults = True
    catalog.dm_pair = window if isinstance(window, hosted_dm.Pair) else None
    if catalog.dm_pair and not catalog.has_dm_table:
        raise SystemExit("Upgrade personal grants offline first with add-personal")
    catalog.note_access = "MARS_NOTE_ACCESS" in os.environ
    if catalog.note_access and (os.environ["MARS_NOTE_ACCESS"] != "enabled" or not catalog.dm_pair
                                or not catalog.has_note_table):
        raise SystemExit("Note access requires a DM pair and offline add-personal")
    catalog.private_trial = trial
    catalog.personal_accounts = personal_accounts
    catalog.personal_writes = os.environ.get("MARS_PERSONAL_WRITES") == "enabled"
    catalog.published_clients = bool(login) and os.environ.get("MARS_PUBLISHED_CLIENTS") == "enabled"
    catalog.graph_groups = graph_groups
    if invite_groups and not catalog.has_invite_table:
        raise SystemExit("Upgrade the hosted invitation table offline first")
    catalog.invite_groups = invite_groups
    stop = threading.Event()
    if qa:
        catalog.qa = staging_qa.open_service(qa, catalog)
        threading.Thread(target=catalog.qa.sweep, args=(stop,), daemon=True).start()
    if os.environ.get("MARS_SEARCH") == "enabled":
        if not login:
            raise SystemExit("Group search requires hosted mode")
        catalog.group_search = hosted_search.configure(catalog, Path("/run/secrets/mars_search"))
        threading.Thread(target=hosted_search.serve, args=(catalog.group_search, stop), daemon=True).start()
    with ThreadingHTTPServer(("0.0.0.0", PORT), HostedHandler) as server:
        server.catalog = catalog
        server.dm_window = window
        server.hosted_dm_receiver = window.receiver(login) if window else None
        server.app_manifest = app
        server.browser_login = login
        server.verbose = False
        try:
            server.serve_forever()
        finally:
            stop.set()
            if qa and hasattr(catalog.qa.catalog, "close"):
                catalog.qa.catalog.close()
            if hasattr(catalog, "close"):
                catalog.close()


if __name__ == "__main__":
    main()
