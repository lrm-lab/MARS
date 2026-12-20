"""Opt-in HTTP candidate for single-human DM delegation. Disabled by default."""
from contextlib import closing, ExitStack
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import json
import re
from time import time
from urllib.parse import urlsplit
from uuid import UUID, uuid5

from . import personal_devices, revisions
from .coforge_app import APP_PREFIX
from .coforge_identity import InvalidAgentToken, trusted_issuer
from .coforge_login import BrowserLogin
from .scoped import RequestError, save_memory, uuid_argument

PREFIX = APP_PREFIX + "/personal/"
ENTRIES = PREFIX + "entries"
ROUTE = re.compile(ENTRIES + r"(?:/([a-f0-9-]{36}))?")
STATUS = "/api/oidc/agent-token/status"


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate status field")
    return result


class LocalReceiver:
    """Explicit (issuer, workspace, agent, user, DM) -> existing personal space.

    The runtime does not install this receiver or advertise actions by default.
    Supply bindings and either a stub port or the matching OIDC login for HTTPS.
    """
    def __init__(self, bindings, port=None, *, login=None, expires_at=None, pair=None):
        if login is not None:
            if port is not None or not isinstance(login, BrowserLogin):
                raise ValueError("Choose one status transport")
        elif type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Expected a loopback port")
        self.pair = pair
        self.expires_at = expires_at
        self.login = login
        self.port = port
        self.bindings = dict(bindings)
        for space in self.bindings.values():
            uuid_argument(space, "space")

    def bound(self, scope, space):
        return scope in self.pair.sources() if self.pair else self.bindings.get(scope) == space

    def check(self, catalog, scope, space, jti, context_id, expires, *, records=None, locks=None):
        issuer, workspace, _, owner, _ = scope
        if (not space or not self.bound(scope, space) or time() >= expires
                or (workspace, owner) not in catalog.personal_accounts):
            raise RequestError(403, "Personal access denied")
        try:
            # Never forward an Agent bearer, accept redirects or use a caller-supplied URL.
            headers = {"Content-Type": "application/json"}
            if self.login is None:
                connection = HTTPConnection("127.0.0.1", self.port, timeout=1)
            else:
                if self.login.verifier is not catalog.coforge or issuer != catalog.coforge.issuer:
                    raise ValueError("Mismatched status authority")
                origin = urlsplit(trusted_issuer(catalog.coforge.issuer))
                connection = HTTPSConnection(origin.hostname, origin.port or 443, timeout=1)
                headers["Authorization"] = self.login.client_auth
            with closing(connection) as conn:
                body = json.dumps({"jti": jti, "context_id": context_id})
                conn.request("POST", STATUS, body, headers)
                with conn.getresponse() as response:
                    if response.status != 200 or response.headers.get_content_type() != "application/json":
                        raise ValueError("Unexpected status response")
                    raw = response.read(1025)
                    if len(raw) > 1024:
                        raise ValueError("Oversized status response")
                    status = json.loads(raw.decode(), object_pairs_hook=unique_fields)
        except (OSError, HTTPException, ValueError, RecursionError):
            raise RequestError(503, "Delegation status unavailable") from None
        if (isinstance(status, dict) and status.keys() == {"active", "reason"}
                and status["active"] is False and status["reason"] in ("inactive", "expired")):
            raise RequestError(403, "Personal access denied")
        if not isinstance(status, dict) or status.keys() != {"active"} or status["active"] is not True:
            raise RequestError(503, "Delegation status unavailable")
        if records is not None:
            # Re-read after delegation status I/O, before the final local grant locks.
            catalog.agent_limits(scope[:3], space, write=True)
        final = self.pair and records is not None
        with (catalog.dm_commit_view(space, records, locks) if final else catalog.catalog_view(space, records)) as db:
            if final:
                self.pair.lock(catalog, db, space)
            owned = db.execute("""SELECT 1 FROM browser_personal_spaces p
                JOIN spaces s ON s.id=p.space AND s.workspace=p.workspace
                WHERE p.space=? AND p.issuer=? AND p.workspace=? AND p.member=? AND s.kind='user'""",
                               (space, issuer, workspace, owner)).fetchone()
            if self.pair and not self.pair.allowed(db, space, scope):
                raise RequestError(403, "Personal access denied")
        if (not owned or time() >= expires or not self.bound(scope, space)
                or (workspace, owner) not in catalog.personal_accounts):
            raise RequestError(403, "Personal access denied")

    def invoke(self, handler, path, query):
        catalog = handler.server.catalog
        route = ROUTE.fullmatch(path)
        if not route or handler.command not in ("GET", "POST"):
            raise RequestError(404, "Unknown personal action")
        key = route[1] and uuid_argument(route[1], "id")
        authorizations = handler.headers.get_all("Authorization", [])
        if len(authorizations) != 1:
            raise RequestError(401, "Expected one Agent credential")
        try:
            scope, jti, context, expires = catalog.coforge.verify_dm(authorizations[0])
        except InvalidAgentToken:
            raise RequestError(403, "Personal access denied") from None
        if self.expires_at is not None:
            expires = min(expires, self.expires_at)
        source = "coforge-dm"
        if self.pair:
            source = self.pair.sources().get(scope)
            if not source or time() >= expires:
                raise RequestError(403, "Personal access denied")
            with closing(catalog.connect()) as db:
                space = self.pair.default(db)
                if not space or not self.pair.allowed(db, space, scope):
                    raise RequestError(403, "Personal access denied")
        else:
            space = self.bindings.get(scope)

        def check(*, records=None, locks=None):
            self.check(catalog, scope, space, jti, context, expires, records=records, locks=locks)

        catalog.agent_limits(scope[:3], space, write=handler.command == "POST")
        if handler.command == "GET":
            check()
            store = catalog.store(space)
            from .note_access import readable
            shared = ()
            if self.pair and catalog.note_access:
                with closing(catalog.connect()) as db:
                    shared = readable(db, self.pair, space, scope[2])
            # No historical, trial, publication or raw conversation data in this view.
            try:
                result = personal_devices.snapshot(store, space, key, query, source, shared)
            finally:
                # An expired turn must not disclose even the existence of a missing row.
                check()
            catalog.agent_limits(scope[:3], space)
            current = personal_devices.snapshot(store, space, key, query, source, shared)
            if self.pair:
                with closing(catalog.connect()) as db:
                    if (not self.pair.allowed(db, space, scope)
                            or (shared and (not catalog.note_access or
                                shared != readable(db, self.pair, space, scope[2])))):
                        raise RequestError(403, "Personal access denied")
            if time() >= expires:
                raise RequestError(403, "Personal access denied")
            if result != current:
                raise revisions.Conflict("Personal record changed, read again")
            return result

        if query:
            raise ValueError("Unexpected query")
        data = handler.read_memory()
        if not isinstance(data, dict):
            raise ValueError("Expected a personal note")
        if not key:
            if self.pair and data.pop("intent", None) != "remember":
                raise ValueError("Only explicitly requested memories may be saved")
            keys = handler.headers.get_all("Idempotency-Key", [])
            if (data.keys() != {"title", "body"} or len(keys) != 1
                    or not re.fullmatch(r"[!-~]{1,128}", keys[0])):
                raise ValueError("Expected a note and idempotency key")
        check()
        store = catalog.store(space)
        with ExitStack() as locks, store.connect(write=True) as db:
            if key:
                result = revisions.revise(store, "default", key, data, client="coforge-dm",
                                          scoped=True, connection=db, dm_source=source)
            else:
                # Stable across turns and token renewal; separate from browser and trial receipts.
                request_id = str(uuid5(UUID(space), json.dumps([source, *scope, keys[0]])))
                item = save_memory(store, dict(data, request_id=request_id), source=source, connection=db)
                result = {"id": item["id"], "version": item["version"], "state": "current"}
            # A negative second check rolls back the note, version and idempotency receipt.
            check(records=db, locks=locks)
        return {**result, "space": space}
