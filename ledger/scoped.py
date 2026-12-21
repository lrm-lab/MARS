"""Opt-in, space-scoped memory API and local credential administration."""
import argparse
from contextlib import closing, contextmanager, nullcontext
from functools import lru_cache
from hashlib import sha256
from http.server import ThreadingHTTPServer
import json
import logging
from pathlib import Path
import re
import secrets
import sqlite3
from time import monotonic, time
from urllib.parse import parse_qs, urlencode, urlsplit
import uuid

from . import documents, agent_invites, app_evidence, hosted_graph, hosted_search, personal_devices, published_pairing, revisions
from .browser_spaces import ApplicationChanged, BrowserSpaces, PERSONAL_SPACES, SCHEMA as BROWSER_SPACE_SCHEMA
from .coforge_app import APP_PREFIX, MANIFEST_PATH, manifest
from .coforge_identity import (
    CoForgeVerifier,
    InvalidAgentToken,
    SCHEMA as COFORGE_SCHEMA,
    accessible_spaces,
    set_modes,
    set_team_access,
    trusted_issuer,
)
from .coforge_login import BrowserLogin, CALLBACK, LOGIN, LOGOUT, SESSION, LoginDenied
from .mcp_rpc import SUPPORTED_VERSIONS
from .protocol import ROOT
from .scoped_mcp import mcp_reply
from .publications import SCHEMA as PUBLICATION_SCHEMA, PublicationGraph, PreviewChanged, publish
from .server import JsonHandler
from .private_records import PrivateRecords, PrivateWriteFrozen, RevisionConflict, transfer_manifest
from .store import Store, string
from .task_recall import inventory, private_inventory, task_recall
from .team_mirror import MirrorConflict, SCHEMA as MIRROR_SCHEMA, apply_event, provenance, status


MAX_BODY = 1024 * 1024
TOKEN = re.compile(r"Bearer (mars_[a-zA-Z0-9_-]{43})")
TASK_RECALL_ROUTE = re.compile(r"/v1/spaces/([a-f0-9-]{36})/task-recall")
PUBLISHED_ROUTE = re.compile(r"/v1/published/([a-f0-9-]{36})/entries(?:/([a-f0-9-]{36}))?")
ENTRY_ROUTE = re.compile(r"/v1/spaces/([a-f0-9-]{36})/entries(?:/([a-f0-9-]{36}))?")
MIRROR_ROUTE = re.compile(r"/v1/spaces/([a-f0-9-]{36})/mirrors/([a-f0-9-]{36})")
PRIVATE_ROUTE = re.compile(r"/v1/spaces/([a-f0-9-]{36})/private-memory")
PRIVATE_MANIFEST_ROUTE = re.compile(r"/v1/spaces/([a-f0-9-]{36})/private-memory/manifest")
MCP_ROUTE = re.compile(r"/v1/spaces/([a-f0-9-]{36})/mcp")
GRAPH_ROUTE = re.compile(r"/spaces/([a-f0-9-]{36})/graph")
BROWSER_SPACES_ROUTE = re.compile(PERSONAL_SPACES
                                  + r"(?:/([a-f0-9-]{36})/(default|dm-agents|clients|entries|members|publications|applications|agent-invites|graph|overview|documents|personal-overview)(?:/([a-f0-9-]{36}))?)?")
ENTRY_FIELDS = {"title", "body", "kind", "tags", "pinned"}
SPACE_ROLES = {
    "user": {"read", "write"},
    "agent": {"read", "write", "private"},
    "shared": {"read", "write"},
    "team": {"read", "sync"},
}
COFORGE_ROLES = {"agent": {"write", "private"}, "team": {"read"}}
CATALOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS spaces (
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, kind TEXT NOT NULL, owner TEXT NOT NULL,
    UNIQUE (workspace, kind, owner)
);
CREATE TABLE IF NOT EXISTS credentials (
    id TEXT PRIMARY KEY, token_digest TEXT NOT NULL UNIQUE, subject TEXT NOT NULL,
    space TEXT NOT NULL REFERENCES spaces(id), role TEXT NOT NULL
);
"""
REQUEST_SCHEMA = """
CREATE TABLE IF NOT EXISTS scoped_creates (
    request_id TEXT PRIMARY KEY, payload_digest TEXT NOT NULL, entry TEXT NOT NULL REFERENCES entries(id)
);
"""
HOSTED_STATIC = {
    "/": ("hosted.html", "text/html; charset=utf-8"),
    "/coforge/portal.css": ("hosted.css", "text/css; charset=utf-8"),
    "/coforge/portal.js": ("hosted.js", "application/javascript; charset=utf-8"),
}


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class RequestIdConflict(ValueError):
    """A retry used an existing request ID with a different entry."""


def uuid_argument(value, field):
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a UUID")
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        raise ValueError(f"{field} must be a UUID") from None
    if str(parsed) != value:
        raise ValueError(f"{field} must be a lowercase canonical UUID")
    return value


def digest(value):
    return sha256(value.encode()).hexdigest()


class CatalogConnection(sqlite3.Connection):
    """Track only stores created by this catalog transaction, never scan other directories."""
    created = None

    def reserve(self, space, path):
        # Refuse to adopt or clean an old directory, even if it is empty.
        path.parent.mkdir(mode=0o700)
        if self.created is None:
            self.created = {}
        self.created[space] = path, path.parent.stat()

    def __exit__(self, kind, value, traceback):
        created, self.created = self.created, None
        try:
            result = super().__exit__(kind, value, traceback)
        except BaseException:
            # A deferred constraint or I/O error can surface at commit.
            if created and not self.in_transaction:
                self.cleanup(created)
            raise
        if kind is not None and created:
            self.cleanup(created)
        return result

    def cleanup(self, created):
        # WAL readers can check committed rows while another writer holds the lock.
        # A retry cannot reserve this ID until our exclusive directory is removed.
        # Only touch files inside that exact directory, with rmdir as our final action.
        for space, (path, directory) in created.items():
            if self.execute("SELECT 1 FROM spaces WHERE id=?", (space,)).fetchone():
                continue
            current = path.parent.lstat()
            if (current.st_dev, current.st_ino) != (directory.st_dev, directory.st_ino):
                raise OSError("Space directory changed during rollback")
            for suffix in ("-shm", "-wal", "-journal", ""):
                path.with_name(path.name + suffix).unlink(missing_ok=True)
            path.parent.rmdir()


class SpaceCatalog:
    # Existing deployments omit the adapter. An unavailable managed adapter must deny.
    LEGACY = object()
    agent_status = LEGACY
    personal_accounts = frozenset()
    personal_writes = False
    invite_groups = frozenset()
    has_invite_table = True
    has_default_table = True
    has_dm_table = True
    has_note_table = True
    note_access = False
    dm_pair = None
    personal_defaults = False

    def __init__(self, directory, *, coforge=None):
        self.root = Path(directory) / "scoped"
        self.coforge = coforge
        self.group_search = {}
        self.published_clients = False
        self.preview_key = secrets.token_bytes(32)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.root / "catalog.sqlite3"
        self.path.touch(mode=0o600, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(CATALOG_SCHEMA)
            db.executescript(COFORGE_SCHEMA)
            db.executescript(BROWSER_SPACE_SCHEMA)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5, factory=CatalogConnection)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def begin_write(db, scope, *related):
        db.execute("BEGIN IMMEDIATE")

    def catalog_view(self, space, records=None):
        # SQLite stores the catalog in a separate file from every Space.
        return closing(self.connect())

    def dm_commit_view(self, space, records, locks):
        # SQLite grants live separately. Hold the final catalog lock through the record commit.
        return nullcontext(locks.enter_context(closing(self.connect())))

    def locked_records(self, acl, space):
        """Serialize a private operation under an existing catalog write lock."""
        return self.store(space).connect(write=True)

    @contextmanager
    def publication_records(self, acl, source, target, entry):
        original, shared = self.store(source), self.store(target)
        with original.connect(write=True) as src, shared.connect(write=True) as db:
            yield original.need_entry(src, entry), shared, db, revisions.version_number(src, entry)

    def agent_binding(self, space):
        with closing(self.connect()) as db:
            row = db.execute("""SELECT s.workspace, s.owner AS agent, c.issuer FROM spaces s
                LEFT JOIN coforge_spaces c ON c.space=s.id WHERE s.id=? AND s.kind='agent'""",
                             (space,)).fetchone()
        if row is None:
            raise ValueError("Expected an Agent-private Space")
        return dict(row)

    def memory_path(self, space):
        return self.root / space / "memories.sqlite3"

    def create_space(self, workspace, kind, owner, *, issuer=None, channel=None):
        workspace = string(workspace, "workspace", 200, True)
        owner = string(owner, "owner", 200, True)
        if kind not in SPACE_ROLES:
            raise ValueError("Unknown Space kind")
        if issuer and kind not in {"agent", "team"}:
            raise ValueError("CoForge can bind Agent and team Spaces")
        if channel is not None and (not issuer or kind != "team"):
            raise ValueError("Only a CoForge team Space can bind a channel")
        if channel is not None:
            channel = uuid_argument(channel, "channel")
            workspace = uuid_argument(workspace, "workspace")
        with closing(self.connect()) as db, db:
            space = self.insert_space(db, workspace, kind, owner, trusted_issuer(issuer) if issuer else None)
            if channel is not None:
                db.execute("INSERT INTO coforge_channel_spaces VALUES (?, ?)", (space, channel))
        return {"space": space, "workspace": workspace, "kind": kind, "owner": owner}

    def insert_space(self, db, workspace, kind, owner, issuer=None):
        space = str(uuid.uuid4())
        db.execute("INSERT INTO spaces VALUES (?, ?, ?, ?)", (space, workspace, kind, owner))
        if issuer:
            db.execute("INSERT INTO coforge_spaces VALUES (?, ?)", (space, issuer))
        self.initialize_space(db, space)
        return space

    def initialize_space(self, db, space):
        path = self.memory_path(space)
        if db is not None:  # Offline restore builds its own disposable staging directory.
            db.reserve(space, path)
        store = Store(path)
        with store.connect(write=True) as records:
            records.execute(REQUEST_SCHEMA)

    def issue(self, space, subject, role):
        space = uuid_argument(space, "space")
        subject = string(subject, "subject", 200, True)
        with closing(self.connect()) as db, db:
            scope = db.execute("SELECT kind, owner FROM spaces WHERE id=?", (space,)).fetchone()
            if scope is None:
                raise ValueError("Unknown Space")
            if db.execute("SELECT 1 FROM browser_personal_spaces WHERE space=?", (space,)).fetchone():
                raise ValueError("Use the signed-in portal for hosted credentials")
            if (scope["kind"] == "team" and role == "read"
                    and db.execute("SELECT 1 FROM coforge_spaces WHERE space=?", (space,)).fetchone()):
                raise ValueError("CoForge team readers require a signed Agent identity")
            if role not in SPACE_ROLES[scope["kind"]]:
                raise ValueError("Role is unavailable for this Space kind")
            if scope["kind"] in {"user", "agent"} and scope["owner"] != subject:
                raise ValueError("A private Space only grants access to its owner")
            return self.mint_credential(db, space, subject, role)

    @staticmethod
    def mint_credential(db, space, subject, role):
        token = "mars_" + secrets.token_urlsafe(32)
        credential = str(uuid.uuid4())
        db.execute("INSERT INTO credentials VALUES (?, ?, ?, ?, ?)",
                   (credential, digest(token), subject, space, role))
        return {"credential": credential, "space": space, "subject": subject, "role": role, "token": token}

    def revoke(self, credential):
        credential = uuid_argument(credential, "credential")
        with closing(self.connect()) as db, db:
            removed = db.execute("DELETE FROM credentials WHERE id=?", (credential,)).rowcount
        return {"revoked": bool(removed)}

    def agent_limits(self, identity, space=None, *, write=False):
        """A live upper bound on existing grants. The adapter never receives a bearer."""
        if self.agent_status is self.LEGACY:
            return None
        issuer, workspace, agent = identity
        subject = dict(issuer=issuer, client_id=self.coforge.audience, workspace_id=workspace, agent_id=agent)
        try:
            state = self.agent_status(**subject)
        except Exception:
            # Adapter failures must not fall back to an older grant or disclose transport errors.
            raise RequestError(503, "Agent status unavailable") from None
        if (not isinstance(state, dict) or state.keys() != subject.keys() | {"installed", "enabled", "spaces"}
                or any(state[k] != v for k, v in subject.items())
                or type(state["installed"]) is not bool or type(state["enabled"]) is not bool
                or not isinstance(state["spaces"], dict)
                or any(not isinstance(k, str) or v not in ("read", "write") for k, v in state["spaces"].items())):
            raise RequestError(503, "Agent status unavailable")
        limits = state["spaces"]
        if (not state["installed"] or not state["enabled"]
                or (space is not None and (space not in limits or (write and limits[space] != "write")))):
            raise RequestError(403, "Agent access denied")
        return limits.copy()

    def coforge_spaces(self, authorization, space=None, *, app_only=False):
        if self.coforge is None:
            raise RequestError(401, "A Space credential is required")
        try:
            identity = self.coforge.verify(authorization)
        except InvalidAgentToken:
            raise RequestError(401, "Invalid CoForge Agent credential") from None
        limits = self.agent_limits(identity, space) if app_only else None
        with closing(self.connect()) as db:
            candidates = accessible_spaces(db, identity, space, app_only=app_only)
            if limits is not None:
                candidates = [item for item in candidates if item["id"] in limits]
            if not candidates:
                return []
            bindings = {row["space"]: row for row in db.execute("""SELECT c.space, c.channel, l.target
                FROM coforge_channel_spaces c LEFT JOIN coforge_live_rosters l ON c.space=l.space
                WHERE c.space IN (SELECT value FROM json_each(?))""",
                (json.dumps([item["id"] for item in candidates]),))}
        if not bindings:
            return candidates
        # A separate process maintains the upper bound. Never hold the catalog
        # transaction across a live CoForge request, or trust a renamed channel.
        from .coforge_access_sync import live_member
        _, workspace, agent = identity
        deadline = monotonic() + 5
        visible = []
        for item in candidates:
            bound = bindings.get(item["id"])
            if bound is None or (monotonic() < deadline and live_member(
                    bound["target"], workspace, bound["channel"], agent)):
                visible.append(item)
        if limits is not None:
            # A roster lookup may have waited on a different service.
            current = self.agent_limits(identity, space)
            visible = [item for item in visible if item["id"] in current]
        return visible

    def published_client(self, authorization, space, event=None):
        """A separate grant, never a raw Space reader or a CoForge App identity."""
        match = TOKEN.fullmatch(authorization)
        if not match or not self.published_clients:
            raise RequestError(403, "Published client access denied")
        with closing(self.connect()) as db, db:
            if event:
                self.begin_write(db, space)
            row = db.execute("""SELECT c.id, p.issuer FROM credentials c
                JOIN browser_personal_clients b ON b.credential=c.id
                JOIN browser_personal_spaces p ON p.space=c.space
                JOIN spaces s ON s.id=p.space
                WHERE c.token_digest IN (?,?) AND c.role='published' AND c.space=? AND s.kind='shared'
                AND (p.member=c.subject OR EXISTS (SELECT 1 FROM browser_space_members m
                    WHERE m.space=c.space AND m.member=c.subject))""", (digest(match[1]),
                    published_pairing.fingerprint(space, match[1]), space)).fetchone()
            if not row or (self.coforge and row["issuer"] != self.coforge.issuer):
                raise RequestError(403, "Published client access denied")
            if event:
                db.execute("INSERT INTO published_client_events(space,credential,event) VALUES(?,?,?)",
                           (space, row["id"], event))
            return row["id"]

    def authorize(self, authorization, space, roles, *, app_only=False):
        bearer = None if app_only else TOKEN.fullmatch(authorization)
        if bearer is None:
            spaces = self.coforge_spaces(authorization, space, app_only=app_only)
            if spaces:
                kind = spaces[0]["kind"]
                if app_only:
                    if kind in ("team", "shared") and "read" in roles:
                        return kind
                elif roles & COFORGE_ROLES[kind]:
                    return kind
            raise RequestError(403, "Space permission denied")
        with closing(self.connect()) as db:
            grant = db.execute("""SELECT c.space, c.role, s.kind,
                EXISTS (SELECT 1 FROM coforge_spaces WHERE space=c.space) AS bound FROM credentials c
                JOIN spaces s ON s.id=c.space WHERE c.token_digest=?
                AND (NOT EXISTS (SELECT 1 FROM browser_personal_spaces WHERE space=c.space)
                  OR EXISTS (SELECT 1 FROM browser_personal_clients WHERE credential=c.id))""",
                               (digest(bearer[1]),)).fetchone()
        if grant is None:
            raise RequestError(401, "Invalid Space credential")
        if grant["bound"] and grant["kind"] == "team" and grant["role"] != "sync":
            raise RequestError(403, "CoForge team identity required")
        if grant["space"] != space or grant["role"] not in roles:
            raise RequestError(403, "Space permission denied")
        return grant["kind"]

    @lru_cache(maxsize=128)
    def store(self, space):
        path = self.memory_path(space)
        if not path.is_file():
            raise OSError("Space database is missing")
        store = Store(path)
        with store.connect() as db:
            db.executescript(MIRROR_SCHEMA)
            db.executescript(PUBLICATION_SCHEMA)
            db.executescript(documents.SCHEMA)
        return store

    @lru_cache(maxsize=128)
    def private_records(self, space):
        return PrivateRecords(self.store(space))

    def bound_team(self, space):
        with closing(self.connect()) as db:
            return db.execute("""SELECT 1 FROM coforge_spaces c JOIN spaces s ON s.id=c.space
                WHERE c.space=? AND s.kind='team'""", (space,)).fetchone() is not None

    def coforge_channel(self, space):
        with closing(self.connect()) as db:
            row = db.execute("SELECT channel FROM coforge_channel_spaces WHERE space=?", (space,)).fetchone()
            return row["channel"] if row is not None else None

    def activate_private(self, space, path, *, freeze_id=None):
        binding = self.agent_binding(space)
        if binding["issuer"] is None:
            raise ValueError("Agent Space must be bound to a CoForge issuer")
        expected = transfer_manifest(PrivateRecords.read_transfer(path, binding), binding)
        return self.activate_snapshot(space, expected, freeze_id=freeze_id)

    def activate_snapshot(self, space, expected, *, freeze_id=None):
        binding = self.agent_binding(space)
        if binding["issuer"] is None:
            raise ValueError("Agent Space must be bound to a CoForge issuer")
        records = self.private_records(space)
        with records.store.connect(write=True) as snapshot:
            if freeze_id is None:
                records.require_writes(snapshot)
            else:
                records.require_freeze(snapshot, freeze_id)
            records.verify_manifest(snapshot, expected, binding)
            with closing(self.connect()) as db, db:
                modes = set_modes(db, binding["issuer"], binding["workspace"], binding["agent"], personal=True)
            if freeze_id is not None:
                snapshot.execute("DELETE FROM private_write_freeze WHERE id=?", (freeze_id,))
        return {"manifest": expected, **modes}


def save_memory(store, data, *, source="", connection=None):
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    if data.keys() - ENTRY_FIELDS - {"request_id"}:
        raise ValueError("Unknown memory field")
    request_id = uuid_argument(data.get("request_id"), "request_id")
    fields = {key: value for key, value in data.items() if key in ENTRY_FIELDS}
    if source:
        fields["source"] = source  # Only a trusted adapter can label the original write.
    payload_digest = digest(json.dumps(fields, sort_keys=True, allow_nan=False))
    with store.connect(write=True) if connection is None else nullcontext(connection) as db:
        previous = db.execute("SELECT payload_digest, entry FROM scoped_creates WHERE request_id=?",
                              (request_id,)).fetchone()
        if previous:
            if previous["payload_digest"] != payload_digest:
                raise RequestIdConflict("Request ID was used with different content")
            entry_id = previous["entry"]
            if store.need_entry(db, entry_id)["collection"] == "withdrawn":
                raise RequestIdConflict("Original memory withdrawn. Use a new request_id only for an explicit new save.")
        else:
            entry_id = store.save_entry(db, fields)
            db.execute("INSERT INTO scoped_creates VALUES (?, ?, ?)", (request_id, payload_digest, entry_id))
        # Resolve the receipt in the same transaction as the insert or retry.
        return store.get(entry_id, connection=db)


class ScopedHandler(JsonHandler):
    login_destination = "/"

    def read_memory(self, limit=MAX_BODY):
        size = int(self.headers.get("Content-Length", "0"))
        if size > limit:
            raise RequestError(413, "Request exceeds the size limit")
        if size <= 0 or self.headers.get_content_type() != "application/json":
            raise ValueError("Expected an application/json body")
        return json.loads(self.rfile.read(size))

    def dispatch(self):
        try:
            self.respond()
        except LoginDenied as error:
            self.result(401, {"error": str(error)})
        except (revisions.Conflict, ApplicationChanged, PreviewChanged, MirrorConflict, RevisionConflict, RequestIdConflict) as error:
            self.result(409, {"error": str(error)})
        except PrivateWriteFrozen as error:
            self.result(503, {"error": str(error)})
        except RequestError as error:
            self.result(error.status, {"error": str(error)})
        except KeyError:
            self.result(404, {"error": "Memory not found"})
        except (TypeError, ValueError):
            self.result(400, {"error": "Invalid memory request"})
        except (OSError, sqlite3.DatabaseError):
            logging.exception("Scoped memory request failed")
            self.result(503, {"error": "Space data is temporarily unavailable"})

    def respond(self):
        url = urlsplit(self.path)
        path = url.path
        catalog = self.server.catalog
        login = getattr(self.server, "browser_login", None)
        if login and self.command == "GET" and path in HOSTED_STATIC and not url.query:
            filename, mime = HOSTED_STATIC[path]
            self.result(200, (ROOT / "web" / filename).read_bytes(), mime)
            return
        if login and path in (LOGIN, CALLBACK, SESSION, LOGOUT):
            self.respond_login(login, path, url.query)
            return
        personal = BROWSER_SPACES_ROUTE.fullmatch(path) if login else None
        if personal:
            self.respond_personal(login, personal.groups(), url.query)
            return
        authorization = self.headers.get("Authorization", "")
        app = getattr(self.server, "app_manifest", None)
        if app and path == MANIFEST_PATH and self.command == "GET":
            self.result(200, app)
            return
        if path == "/v1/agent-private-space" and self.command == "GET":
            if url.query:
                raise ValueError("Unexpected inventory filter")
            try:
                self.result(200, private_inventory(catalog, authorization))
            except InvalidAgentToken:
                raise RequestError(403, "Inventory denied") from None
            return
        if path == "/v1/agent-shared-spaces" and self.command == "GET":
            query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True, max_num_fields=1)
            if query.keys() - {"after", "space"}:
                raise ValueError("Unexpected inventory filter")
            selection = {key: uuid_argument(values[0], key) for key, values in query.items()}
            try:
                self.result(200, inventory(catalog, authorization, **selection))
            except InvalidAgentToken:
                raise RequestError(403, "Inventory denied") from None
            return
        recall = TASK_RECALL_ROUTE.fullmatch(path)
        if recall and self.command == "POST" and not url.query:
            try:
                result = task_recall(catalog, authorization, recall[1], self.read_memory())
            except InvalidAgentToken:
                raise RequestError(403, "Task recall denied") from None
            self.result(200, result)
            return
        if (path == "/v1/device-connect" and login and self.command == "POST" and not url.query
                and (catalog.published_clients or (catalog.personal_defaults and catalog.personal_accounts))):
            bearer = TOKEN.fullmatch(authorization)
            if not bearer or len(self.headers.get_all("Authorization", [])) != 1:
                raise RequestError(403, "Expected device key")
            payload = self.read_memory()
            if not isinstance(payload, dict):
                raise ValueError("Expected device request")
            self.result(200, login.connections.terminal(catalog, bearer[1], payload))
            return
        pairing = published_pairing.ROUTE.fullmatch(path)
        if pairing and login and catalog.published_clients and self.command == "GET":
            space = uuid_argument(pairing[1], "space")
            bearer = TOKEN.fullmatch(authorization)
            if not bearer:
                raise RequestError(403, "Expected a device key")
            if not url.query:
                self.result(200, published_pairing.challenge(catalog.preview_key, space, bearer[1]))
            elif url.query == "status=1":
                credential = catalog.published_client(authorization, space)
                self.result(200, {"credential": credential, "role": "published", "space": space})
            else:
                raise ValueError("Unexpected pairing query")
            return
        writer = personal_devices.WRITE_ROUTE.fullmatch(path)
        if writer and catalog.personal_writes and catalog.personal_accounts:
            space, key, revision = writer.groups()
            if self.command not in ("GET", "POST") or (self.command == "GET" and revision) or (
                    self.command == "POST" and (url.query or (key and not revision))):
                raise RequestError(404, "Endpoint not found")
            auth = self.headers.get_all("Authorization", [])
            bearer = len(auth) == 1 and TOKEN.fullmatch(auth[0])
            if not bearer:
                raise RequestError(403, "Personal device denied")
            try:
                grant = personal_devices.writer(catalog, space, bearer[1])
                if self.command == "POST":
                    result = personal_devices.write(catalog, space, key, grant, self.read_memory())
                else:
                    try:
                        result = self.current_personal(catalog, space, key, url.query)
                    finally:
                        if grant != personal_devices.writer(catalog, space, bearer[1]):
                            raise PermissionError
            except PermissionError:
                raise RequestError(403, "Personal device denied") from None
            self.result(200, result)
            return
        device = personal_devices.ROUTE.fullmatch(path)
        if device and catalog.personal_accounts and self.command == "GET":
            space, key = device.groups()
            bearer = TOKEN.fullmatch(authorization)
            grant = bearer and personal_devices.authorized(catalog, space, bearer[1])
            if not grant:
                raise RequestError(403, "Personal device denied")
            try:
                result = self.current_personal(catalog, space, key, url.query)
            finally:
                # Loss of this exact grant takes precedence even over conflict or missing data.
                if grant != personal_devices.authorized(catalog, space, bearer[1]):
                    raise RequestError(403, "Personal device denied") from None
            self.result(200, result)
            return
        published = PUBLISHED_ROUTE.fullmatch(path)
        if published and catalog.published_clients and self.command == "GET":
            space, entry = published.groups()
            client = catalog.published_client(authorization, space)
            store = catalog.store(space)
            if entry:
                result = self.read_snapshot(store, space, "publication", entry, url.query)
                self.attach_evidence(store, space, "publication", result)
            else:
                result = self.search_publications(store, space, url.query, reader=("client", client))
            # Recheck membership and the specific device after any slow model call.
            catalog.published_client(authorization, space, "read" if entry else "search")
            self.result(200, result)
            return
        connector = MCP_ROUTE.fullmatch(path)
        if connector:
            self.respond_mcp(authorization, connector[1], url.query, app)
            return
        app_only = app is not None and path.startswith(APP_PREFIX + "/")
        if app_only:
            if len(self.headers.get_all("Authorization", [])) != 1:
                raise RequestError(401, "Expected one Agent credential")
            if (self.command == "POST" and path == APP_PREFIX + "/spaces/join" and not url.query
                    and catalog.invite_groups and agent_invites.ACTION in app["actions"]):
                try:
                    identity = catalog.coforge.verify(authorization)
                except InvalidAgentToken:
                    raise RequestError(401, "Invalid CoForge Agent credential") from None
                self.result(200, agent_invites.redeem(catalog, identity, self.read_memory(),
                                                       self.headers.get("Idempotency-Key", "")))
                return
            if self.command != "GET":
                raise RequestError(404, "Endpoint not found")
            path = path[len(APP_PREFIX):]
            if path == "/spaces" and not url.query:
                self.result(200, {"items": catalog.coforge_spaces(authorization, app_only=True)})
                return
            graph = GRAPH_ROUTE.fullmatch(path)
            if graph:
                def check():
                    if catalog.authorize(authorization, graph[1], {"read"}, app_only=True) != "shared":
                        raise RequestError(403, "Group access required")
                self.result(200, self.group_graph(graph[1], url.query, check))
                return
            path = "/v1" + path
        private = PRIVATE_ROUTE.fullmatch(path) if self.command == "POST" else None
        if private:
            if url.query:
                raise ValueError("Unexpected query")
            space = private[1]
            catalog.authorize(authorization, space, {"private"})
            result = catalog.private_records(space).execute(self.read_memory())
            self.result(200, result)
            return
        private_manifest = PRIVATE_MANIFEST_ROUTE.fullmatch(path) if self.command == "GET" else None
        if private_manifest:
            if url.query or app_only:
                raise RequestError(404, "Endpoint not found")
            space = private_manifest[1]
            catalog.authorize(authorization, space, {"private"})
            result = catalog.private_records(space).manifest(catalog.agent_binding(space))
            self.result(200, result)
            return
        mirror = MIRROR_ROUTE.fullmatch(path) if self.command in {"GET", "PUT"} else None
        if mirror:
            space, source = mirror.groups()
            catalog.authorize(authorization, space, {"sync"}, app_only=app_only)
            if url.query:
                raise ValueError("Unexpected query")
            source = uuid_argument(source, "source_id")
            store = catalog.store(space)
            if self.command == "PUT":
                data = self.read_memory()
                if not isinstance(data, dict):
                    raise ValueError("Invalid mirror event")
                source_channel = data.pop("source_channel_id", None)
                channel = catalog.coforge_channel(space)
                if channel is not None and source_channel != channel:
                    raise RequestError(403, "Mirror source channel does not match this Space")
                if (data.get("state") == "active" and data.get("lease_seconds") is None
                        and catalog.bound_team(space)):
                    data["lease_seconds"] = 300
                result = apply_event(store, source, data)
            else:
                result = status(store, source)
            self.result(200, result)
            return
        if not app_only and self.command == "POST" and path.endswith("/revise"):
            target = ENTRY_ROUTE.fullmatch(path.removesuffix("/revise"))
            if target and target[2] and not url.query:
                space, key = target.groups()
                kind = catalog.authorize(authorization, space, {"write"})
                self.result(200, self.revise(catalog.store(space), space, kind, key, self.read_memory()))
                return
        match = ENTRY_ROUTE.fullmatch(path)
        write = self.command == "POST"
        if match is None or (write and match[2]) or self.command not in {"GET", "POST"}:
            raise RequestError(404, "Endpoint not found")
        space, entry = match.groups()
        roles = {"write"} if write else {"read", "write"}
        kind = catalog.authorize(authorization, space, roles, app_only=app_only)
        store = catalog.store(space)
        if write:
            if url.query:
                raise ValueError("Unexpected query")
            item = save_memory(store, self.read_memory())
            item["space"] = space
            self.result(200, item)
        else:
            if not app_only and kind in ("user", "agent") and url.query:
                query = parse_qs(url.query, max_num_fields=4)
                if query.keys() & {"version", "include_history"}:
                    catalog.authorize(authorization, space, {"write"})
                    result = self.audit(store, space, entry, query)
                    catalog.authorize(authorization, space, {"write"})
                    self.result(200, result)
                    return
            result = self.read_entries(store, space, kind, entry, url.query, app_only=app_only)
            self.result(200, result)

    @staticmethod
    def audit(store, space, entry, query):
        if any(len(v) != 1 for v in query.values()):
            raise ValueError("Repeated history parameters")
        if entry and set(query) == {"version"}:
            return {**revisions.read_version(store, "default", entry, query["version"][0]), "space": space}
        if (not entry and query.get("include_history") == ["1"]
                and not query.keys() - {"q", "include_history", "limit", "offset"}):
            result = revisions.search_history(store, "default", query["q"][0],
                                               limit=query.get("limit",[12])[0], offset=query.get("offset",[0])[0])
            for hit in result["items"]:
                hit["space"] = space
            return result
        raise ValueError("Invalid history query")

    @staticmethod
    def revise(store, space, kind, key, data):
        if kind == "shared":
            expected, event, edit = revisions.revision_input(data)
            with store.connect() as db:
                current = db.execute("""SELECT e.title,p.revision FROM publications p JOIN entries e ON p.entry=e.id
                    WHERE p.entry=? AND e.collection='memories'""", (key,)).fetchone()
            if current is None:
                raise ValueError("Only a published conclusion can be proposed for revision")
            if current["revision"] != expected:
                raise revisions.Conflict("Read the latest published version")
            if edit:
                edit.setdefault("title", current["title"])
                string(edit["title"], "title", 200, True)
                string(edit["body"], "body", 4000, True)
            return {"published": False, "requires_publisher_confirmation": True,
                    "proposal": {"target": space, "entry": key, "expected_version": expected, **event, **edit}}
        if kind not in ("user", "agent"):
            raise ValueError("Revision unavailable")
        return {**revisions.revise(store, "default", key, data, client="space", scoped=True), "space": space}

    def respond_mcp(self, authorization, space, raw_query, app):
        origin = self.headers.get("Origin")
        if origin is not None and (app is None or origin != app["app_origin"]):
            raise RequestError(403, "Invalid MCP origin")
        if raw_query:
            raise RequestError(404, "Endpoint not found")
        if self.command != "POST":
            self.result(405, {"error": "MCP requires POST"}, headers={"Allow": "POST"})
            return
        protocol = self.headers.get("MCP-Protocol-Version", "2025-03-26")
        if protocol not in SUPPORTED_VERSIONS:
            raise RequestError(400, "Unsupported MCP protocol version")
        want = self.headers.get("Accept", "*/*")
        if not any(media.strip().split(";", 1)[0].strip() in {"application/json", "application/*", "*/*"}
                   for media in want.split(",")):
            raise RequestError(406, "MCP requires application/json")
        try:
            kind = self.server.catalog.authorize(authorization, space, {"write"})
            writable = True
        except RequestError as error:
            if error.status != 403:
                raise
            kind = self.server.catalog.authorize(authorization, space, {"read"})
            writable = False
        request = self.read_memory()
        if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
                or not isinstance(request.get("method"), str)
                or not isinstance(request.get("params", {}), dict)
                or ("id" in request and type(request["id"]) not in (str, int))):
            self.result(400, {"jsonrpc": "2.0", "id": None,
                              "error": {"code": -32600, "message": "Invalid MCP request"}})
            return
        store = self.server.catalog.store(space)
        def read(entry, query):
            params = parse_qs(query)
            if params.keys() & {"version", "include_history"}:
                if not writable or kind not in ("user", "agent"):
                    raise ValueError("History not available in this Space")
                page = self.audit(store, space, entry, params)
                self.server.catalog.authorize(authorization, space, {"write"})
                return page
            return self.read_entries(store, space, kind, entry, query)

        reply = mcp_reply(request, space=space, read=read, history=writable and kind in ("user", "agent"),
                          revise=lambda key, data: self.revise(store, space, kind, key, data),
                          write=(lambda data: {**save_memory(store, data), "space": space}) if writable else None)
        if reply is None:
            self.result(202, b"")
        else:
            self.result(200, reply)

    def read_entries(self, store, space, kind, entry, raw_query, *, app_only=False, publication_catalog=None):
        version = None
        if app_only and entry and raw_query:
            matched = re.fullmatch(r"revision=([1-9][0-9]{0,18})", raw_query)
            if not matched:
                raise ValueError("Unexpected reference query")
            version, raw_query = int(matched[1]), ""
        if app_only and kind == "shared":
            # Only published conclusions, never the private record or its identifiers.
            kind = "publication"
        if kind == "publication" and not entry:
            result = self.search_publications(store, space, raw_query)
        else:
            result = self.read_snapshot(store, space, kind, entry, raw_query)
        if kind == "publication":
            # Recheck the portal grant after all reads, including search pagination.
            catalog = publication_catalog or self.server.catalog
            catalog.authorize(self.headers.get("Authorization", ""), space, {"read"}, app_only=True)
        if kind == "team":
            self.server.catalog.authorize(self.headers.get("Authorization", ""), space, {"read"},
                                          app_only=app_only)
            # A withdrawal or edit may have landed while awaiting the live
            # roster. Never release a stale body, source, hit count or excerpt.
            if result != self.read_snapshot(store, space, kind, entry, raw_query):
                raise RequestError(409, "Team memory changed during read")
        if app_only:
            self.attach_evidence(store, space, kind, result)
            if kind == "publication" and not entry and result["items"]:
                # Keep the mapping visible even if the CLI caps a long result.
                hint = ("For memory.read use both values from the same hit. "
                        "Replace SPACE in --param space=SPACE with provenance.space "
                        "and ID in --param id=ID with provenance.entry. Omit revision for the current record.")
                result = {"read_hint": hint, **result}
            if version is not None and result["citation"]["revision"] != version:
                raise RequestError(409, "Evidence revision changed. Search again.")
        return result

    def attach_evidence(self, store, space, kind, result):
        app = getattr(self.server, "app_manifest", None)
        if not app:
            return
        catalog = self.server.catalog
        group = catalog.group_search.get(space) if kind == "publication" else None
        if not app_evidence.annotate(store, space, kind, result, app["app_origin"],
                                    leased=kind == "team" and catalog.bound_team(space),
                                    conflicts=getattr(group, "conflicts", None)):
            raise RequestError(409, "Evidence changed. Search again.")

    def search_publications(self, store, space, raw_query, *, reader=None):
        query = parse_qs(raw_query, max_num_fields=3)
        if query.keys() - {"q", "limit", "offset"} or any(len(v) != 1 for v in query.values()):
            raise ValueError("Unknown or repeated search parameter")
        text = string(query.get("q", [""])[0], "search", 400)
        limit = max(1, min(10, int(query.get("limit", [10])[0])))
        offset = max(0, int(query.get("offset", [0])[0]))
        group = self.server.catalog.group_search.get(space)
        info = {}
        if text and group:
            try:
                if reader is None:
                    reader = ("agent", *self.server.catalog.coforge.verify(self.headers.get("Authorization", "")))
                rows, info = group.page(text, limit, offset, reader)
            except InvalidAgentToken:
                raise RequestError(401, "Invalid CoForge Agent credential") from None
            except hosted_search.Changed:
                raise RequestError(409, "Published evidence changed. Search again.") from None
            if rows is not None:
                with store.connect() as db:
                    db.execute("BEGIN")
                    items = []
                    graph = PublicationGraph(db)
                    for row in rows:
                        item = store.get(row["id"], connection=db)
                        if any(row[key] != item[key] for key in ("title", "body", "updated_at")):
                            raise RequestError(409, "Published evidence changed. Search again.")
                        item["excerpt"] = item.pop("body")[:350]
                        view = self.entry_view(db, item, space, "publication", time(), False, graph)
                        if graph.heads[item["id"]] != row["revision"]:
                            raise RequestError(409, "Published evidence changed. Search again.")
                        items.append(view)
                    graph.annotate(items, space)
                return {"items": items, **info}
            # Keep the same page size on keyword fallback, including continuation
            # pages. The keyword stream can extend beyond the model's top ten.
            raw_query = urlencode({"q": text, "limit": limit, "offset": offset})
        page = self.read_snapshot(store, space, "publication", None, raw_query)
        return {**page, "mode": "keyword", **info} if text and group else page

    def read_snapshot(self, store, space, kind, entry, raw_query, *, browser_owner=False):
        now = time()
        leased = kind == "team" and self.server.catalog.bound_team(space)
        with store.connect() as db:
            db.execute("BEGIN")
            if entry:
                if raw_query:
                    raise ValueError("Unexpected query")
                item = store.get(entry, connection=db)
                if item["collection"] != "memories":
                    raise KeyError(entry)
                if browser_owner and kind == "user" and documents.expired_reference(db, item):
                    item["expired_document_reference"] = True
                graph = PublicationGraph(db) if kind in ("publication", "shared") else None
                view = self.entry_view(db, item, space, kind, now, leased, graph)
                if graph:
                    graph.annotate([view], space)
                return view
            query = parse_qs(raw_query, max_num_fields=3)
            if query.keys() - {"q", "limit", "offset"} or any(len(values) != 1 for values in query.values()):
                raise ValueError("Unknown or repeated search parameter")
            text = query.get("q", [""])[0]
            offset = max(0, int(query.get("offset", ["0"])[0]))
            criteria = {"collection": "memories", "query": text, "connection": db,
                        "source": "coforge-team" if kind == "team" else "",
                        "team_visible_at": now if kind == "team" else None, "require_lease": leased}
            limit = query.get("limit", [20])[0]
            if kind == "publication":
                criteria["published_only"] = True
            result = store.search(**criteria, limit=limit, offset=offset, fill=True)
            # Browser owner only. Match version_number in the same snapshot
            # without fetching bodies or starting a query per search hit.
            if browser_owner and result["items"]:
                ids = [item["id"] for item in result["items"]]
                versions = {row[0]: row[1] for row in db.execute("""
                    SELECT entry, max(revision)+1 FROM versions
                    WHERE entry IN (SELECT value FROM json_each(?)) GROUP BY entry""", (json.dumps(ids),))}
                for item in result["items"]:
                    item["version"] = versions.get(item["id"], 1)
            graph = PublicationGraph(db) if kind in ("publication", "shared") else None
            result["items"] = [self.entry_view(db, item, space, kind, now, leased, graph) for item in result["items"]]
            if graph:
                graph.annotate(result["items"], space)
            return result

    @staticmethod
    def entry_view(db, item, space, kind, now, leased, graph):
        if kind == "publication":
            if item["id"] not in graph.heads:
                raise KeyError(item["id"])
            shared = {key: item[key] for key in ("id", "title", "body", "excerpt") if key in item}
            shared["space"] = space
            return shared
        if kind == "team":
            item["provenance"] = provenance(db, item["id"], now, require_lease=leased)
            if not item["provenance"]:
                raise KeyError(item["id"])
        item["space"] = space
        return item

    def respond_login(self, login, path, raw_query):
        cookie = self.headers.get("Cookie", "")
        if self.command == "GET" and path == CALLBACK:
            params = parse_qs(raw_query, keep_blank_values=True, max_num_fields=6)
            if {"return_to", "retry_to", "error"} & params.keys() or any(len(values) != 1 for values in params.values()):
                raise LoginDenied("Invalid CoForge callback")

            def owns_documents(profile, space):
                viewer = BrowserSpaces(self.server.catalog, login.verifier.issuer, profile)
                with closing(self.server.catalog.connect()) as db:
                    row = viewer.accessible(db, space).fetchone()
                    return row is not None and row["kind"] == "user" and row["owns"]

            session, target = login.finish(cookie, params.get("state", [None])[0],
                                           params.get("code", [None])[0], owns_documents=owns_documents)
            self.result(303, {}, headers={"Location": target or self.login_destination, "Set-Cookie": session})
        elif self.command == "GET" and path == LOGIN and (not raw_query or self.login_destination == "/app/"):
            params = parse_qs(raw_query, keep_blank_values=True, strict_parsing=True, max_num_fields=1)
            if params.keys() - {"return_to", "retry_to"}:
                raise RequestError(404, "Endpoint not found")
            retry = "retry_to" in params
            target = params.get("retry_to" if retry else "return_to", [None])[0]
            location, state_cookie = login.begin(target, select_account=retry)
            self.result(302, {}, headers={"Location": location, "Set-Cookie": state_cookie})
        elif self.command == "GET" and path == SESSION and not raw_query:
            self.result(200, {"user": login.current(cookie)})
        elif self.command == "POST" and path == LOGOUT and not raw_query:
            if self.headers.get("Origin") != login.origin:
                raise RequestError(403, "Invalid CoForge session origin")
            self.result(200, {"ok": True}, headers={"Set-Cookie": login.logout(cookie)})
        else:
            raise RequestError(404, "Endpoint not found")

    def group_graph(self, space, query, check, entry=None):
        catalog = self.server.catalog
        groups = getattr(catalog, "graph_groups", ())
        if not groups:
            raise RequestError(404, "Graph unavailable")
        check()
        if space not in groups:
            raise RequestError(403, "Graph unavailable")
        store = catalog.store(space)
        result = hosted_graph.page(store, space, query, entry)
        if result != hosted_graph.page(store, space, query, entry):
            raise revisions.Conflict("Graph changed during read")
        check()
        return result

    @staticmethod
    def current_personal(catalog, space, key, query):
        store = catalog.store(space)
        result = personal_devices.snapshot(store, space, key, query)
        if result != personal_devices.snapshot(store, space, key, query):
            raise revisions.Conflict("Personal memory changed during read")
        return result

    def respond_personal(self, login, route, raw_query):
        space, resource, child = route
        if self.command != "GET" and self.headers.get("Origin") != login.origin:
            raise RequestError(403, "Invalid CoForge session origin")
        catalog = self.server.catalog
        profile = login.current(self.headers.get("Cookie", ""))
        # A tab's expected workspace is a precondition, never a source of authorization.
        expected = self.headers.get("X-MARS-Workspace")
        if expected is not None and expected != profile["workspace_id"]:
            raise RequestError(412, "The active CoForge workspace has changed")
        member = self.headers.get("X-MARS-Member")
        if member is not None and member != profile["sub"]:
            raise RequestError(412, "The active CoForge member has changed")
        if space is None and raw_query.startswith("team="):
            from .team_source import team_request
            if not expected or not member or self.command not in ("GET", "POST"):
                raise RequestError(412, "Expected the current user and workspace")
            body = self.read_memory() if self.command == "POST" else None
            if self.command == "POST" and not isinstance(body, dict):
                raise ValueError("Expected a team source choice")
            try:
                data = team_request(catalog, login, profile, raw_query, body)
            except PermissionError:
                raise RequestError(403, "Unable to verify team source access") from None
            self.result(200, data)
            return
        viewer = BrowserSpaces(catalog, login.verifier.issuer, profile)
        if space is None and raw_query == "connect" and self.command == "POST":
            if not expected or not member:
                raise RequestError(412, "Confirm user and workspace")
            payload = self.read_memory()
            if not isinstance(payload, dict):
                raise ValueError("Expected device confirmation")
            self.result(200, login.connections.browser(viewer, payload))
            return
        if resource == "documents" and self.command in ("GET", "POST"):
            if not expected or not member:
                raise RequestError(412, "Expected the current user and workspace")
            payload = None
            if self.command == "POST":
                # Larger JSON allowance only for an authenticated PDF preview.
                pdf = raw_query == "extract_pdf" and not child
                payload = self.read_memory(3 * MAX_BODY if pdf else MAX_BODY)
                if not isinstance(payload, dict) or pdf != (payload.get("action") == "extract_pdf"):
                    raise ValueError("Invalid document request")
                if pdf:
                    raw_query = ""

            def verify_owner():
                current = login.current(self.headers.get("Cookie", ""))
                if (current["workspace_id"], current["sub"]) != (expected, member):
                    raise RequestError(412, "The active account has changed")

            data = documents.handle(viewer, space, child, raw_query, payload, verify_owner)
        elif resource == "personal-overview" and self.command == "GET" and not child:
            from .personal_overview import read
            if not expected or not member:
                raise RequestError(412, "Expected the current user and workspace")

            def recheck_session():
                current = login.current(self.headers.get("Cookie", ""))
                if current["workspace_id"] != expected or current["sub"] != member:
                    raise RequestError(412, "The active account has changed")

            data = read(viewer, space, raw_query, recheck_session)
        elif resource == "overview" and self.command == "GET" and not child and not raw_query:
            if not expected or not member:
                raise RequestError(412, "Expected the current user and workspace")

            def enabled():
                with closing(catalog.connect()) as db:
                    if viewer.require_space(db, space)["kind"] != "shared":
                        raise KeyError(space)
                return space in getattr(catalog, "graph_groups", ())

            graph = enabled()
            store = catalog.store(space)
            data = hosted_graph.overview(store, space, graph)
            if enabled() != graph or data != hosted_graph.overview(store, space, graph):
                raise revisions.Conflict("Group overview changed")
            if enabled() != graph:
                raise revisions.Conflict("Graph availability changed")
        elif resource == "graph" and self.command == "GET":
            if not expected or not member:
                raise RequestError(412, "Expected the current user and workspace")
            def check():
                with closing(catalog.connect()) as db:
                    if viewer.require_space(db, space)["kind"] != "shared":
                        raise KeyError(space)
            data = self.group_graph(space, raw_query, check, child)
        elif resource == "entries" and child and raw_query == "review" and self.command == "POST":
            if not expected or not member:
                raise RequestError(412, "Confirm the current account and workspace")
            from .owner_history import review
            data = review(viewer, space, child, self.read_memory())
        elif resource == "entries" and self.command == "GET":
            with closing(catalog.connect()) as db:
                visible = viewer.require_space(db, space)
                kind = visible["kind"]
            if kind == "user" and visible["owns"] and (not child or (expected and member)):
                data = self.read_snapshot(catalog.store(space), space, kind, child, raw_query,
                                          browser_owner=True)
                current = login.current(self.headers.get("Cookie", ""))
                if (current["workspace_id"], current["sub"]) != viewer.owner[1:]:
                    raise RequestError(412, "The active account has changed")
                if child and data.get("expired_document_reference"):
                    with catalog.store(space).connect() as records:
                        documents.note(records, child, data["version"])
                with closing(catalog.connect()) as db:
                    final = viewer.require_space(db, space)
                    if final["kind"] != "user" or not final["owns"]:
                        raise KeyError(space)
            elif (kind == "shared" and not child
                  and (raw_query == "published=1" or raw_query.startswith("published=1&"))):
                data = self.search_publications(catalog.store(space), space, raw_query.partition("&")[2],
                                                reader=("user", *viewer.owner))
            else:
                data = self.read_entries(catalog.store(space), space, kind, child, raw_query)
            if kind == "shared":
                current = login.current(self.headers.get("Cookie", ""))
                if (current["workspace_id"], current["sub"]) != viewer.owner[1:]:
                    raise RequestError(412, "The active account has changed")
                with closing(catalog.connect()) as db:
                    viewer.require_space(db, space)
                if not child and raw_query.startswith("published=1") and getattr(self.server, "app_manifest", None):
                    self.attach_evidence(catalog.store(space), space, "publication", data)
                else:
                    items = data["items"] if not child else [data]
                    published = [item for item in items if "provenance" in item]
                    if published:
                        with catalog.store(space).connect() as records:
                            records.execute("BEGIN")
                            graph = PublicationGraph(records)
                            if any(graph.heads.get(item["id"]) != item["provenance"]["revision"]
                                   for item in published):
                                raise RequestError(409, "Publication changed. Read again.")
                            graph.annotate(published, space)
        elif raw_query:
            raise RequestError(404, "Endpoint not found")
        elif (space is None and self.command == "GET") or (
                resource == "default" and child is None and self.command == "POST" and catalog.personal_defaults):
            if space and (not expected or not member):
                raise RequestError(412, "Confirm the current account and workspace")
            # Only the signed-in portal bootstraps a home. Legacy inventory reads stay read-only.
            if catalog.personal_defaults and expected and member:
                data = viewer.personal_home(space, self.read_memory() if space else None)
            else:
                data = {"items": viewer.list()}
            if getattr(login, "team_sources", None) is not None:
                data["teamSources"] = True
            for item in data["items"]:
                if item["kind"] == "user" and item["owner"] and viewer.owner[1:] in catalog.personal_accounts:
                    item["personal_clients"] = True
                    if catalog.personal_writes:
                        item["personal_writes"] = True
                    if item.get("is_default") and catalog.dm_pair and viewer.owner == catalog.dm_pair.owner:
                        item["dm_agents"] = True
                        if catalog.note_access:
                            item["note_access"] = True
                if item["kind"] == "shared" and item["space"] in getattr(catalog, "graph_groups", ()):
                    item["graph"] = True
                if item["kind"] == "shared" and item["owner"] and item["space"] in catalog.invite_groups:
                    item["agent_invites"] = True
                if item["kind"] == "shared" and catalog.published_clients:
                    item["published_clients"] = True
                if item["space"] in catalog.group_search:
                    item["published_search"] = True
        elif space is None and self.command == "POST":
            data = viewer.create(self.read_memory())
        elif resource == "entries" and self.command == "POST" and (
                child is None or viewer.owner[1:] in catalog.personal_accounts):
            if child and (not expected or not member):
                raise RequestError(412, "Confirm the current account and workspace")
            with closing(catalog.connect()) as db:
                personal = viewer.require_space(db, space)
                if personal["kind"] != "user" or not personal["owns"]:
                    raise KeyError(space)
            payload = self.read_memory()
            # Read the request and refresh the remote identity outside database locks.
            current = login.current(self.headers.get("Cookie", ""))
            if (current["workspace_id"], current["sub"]) != viewer.owner[1:]:
                raise RequestError(412, "The active account has changed")
            data = personal_devices.write_browser(viewer, space, child, payload)
        elif resource == "publications" and child and self.command == "POST":
            payload = self.read_memory()
            if isinstance(payload, dict) and "event_time" in payload and (not expected or not member):
                raise RequestError(412, "Confirm the current account and workspace")
            current = login.current(self.headers.get("Cookie", ""))
            if (current["workspace_id"], current["sub"]) != viewer.owner[1:]:
                raise RequestError(412, "The active account has changed")
            data = publish(viewer, space, child, payload)
        elif (resource == "dm-agents" and child and catalog.dm_pair and catalog.note_access
              and self.command in ("GET", "POST")):
            from .note_access import manage
            if not expected or not member:
                raise RequestError(412, "Confirm the current account and workspace")
            data = manage(viewer, space, child, self.command, self.read_memory() if self.command == "POST" else None)
        elif (resource == "dm-agents" and not child and catalog.dm_pair
              and self.command in ("GET", "POST")):
            if not expected or not member:
                raise RequestError(412, "Confirm the current account and workspace")
            data = catalog.dm_pair.manage(viewer, space, self.command,
                                          self.read_memory() if self.command == "POST" else None)
        elif resource == "agent-invites" and space in catalog.invite_groups:
            if not member or not expected:
                raise RequestError(412, "Confirm the current account and workspace")
            if not child and self.command == "GET":
                data = {"items": agent_invites.pending(viewer, space)}
            elif not child and self.command == "POST":
                data = agent_invites.create(viewer, space, self.read_memory())
            elif child and self.command == "DELETE":
                data = agent_invites.cancel(viewer, space, child)
            else:
                raise RequestError(404, "Endpoint not found")
        elif resource == "applications":
            if not member or not expected:
                raise RequestError(412, "Confirm the current account and workspace")
            if not child and self.command == "GET":
                data = {"items": viewer.applications(space)}
            elif self.command == "POST":
                payload = self.read_memory()
                data = viewer.review(space, child, payload) if child else viewer.apply(space, payload)
            else:
                raise RequestError(404, "Endpoint not found")
        elif resource == "clients" and child is None and self.command == "GET":
            data = {"items": viewer.clients(space)}
        elif resource == "clients" and child is None and self.command == "POST":
            payload = self.read_memory()
            if (isinstance(payload, dict) and ("code" in payload or payload.get("role") == "personal")
                    and (not expected or not member)):
                raise RequestError(412, "Confirm the current account and workspace")
            data = viewer.issue(space, payload)
        elif resource == "clients" and child and self.command == "DELETE":
            data = viewer.revoke(space, child)
        elif resource == "members" and child is None and self.command == "GET":
            data = {"items": viewer.members(space)}
        elif resource == "members" and child is None and self.command == "POST":
            data = viewer.grant(space, self.read_memory())
        else:
            raise RequestError(404, "Endpoint not found")
        self.result(200, data)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = dispatch


def main():
    parser = argparse.ArgumentParser(description="Manage and run the Space-scoped MARS API")
    parser.add_argument("--data", type=Path, required=True, help="Directory for scoped data")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=14244)
    serve.add_argument("--coforge-issuer")
    serve.add_argument("--coforge-audience")
    serve.add_argument("--app-origin")
    serve.add_argument("--coforge-client-secret-file", type=Path)
    create = commands.add_parser("create-space")
    create.add_argument("--workspace", required=True)
    create.add_argument("--kind", choices=SPACE_ROLES, required=True)
    create.add_argument("--owner", required=True)
    create.add_argument("--issuer")
    create.add_argument("--channel-id")
    issue = commands.add_parser("issue")
    issue.add_argument("--space", required=True)
    issue.add_argument("--subject", required=True)
    issue.add_argument("--role", choices=("read", "write", "sync", "private"), required=True)
    revoke = commands.add_parser("revoke")
    revoke.add_argument("--credential", required=True)
    modes = commands.add_parser("coforge-agent")
    team_access = commands.add_parser("coforge-team-access")
    for command in (modes, team_access):
        command.add_argument("--issuer", required=True)
        command.add_argument("--workspace", required=True)
        command.add_argument("--agent", required=True)
    modes.add_argument("--personal", action=argparse.BooleanOptionalAction)
    modes.add_argument("--team", action=argparse.BooleanOptionalAction)
    team_access.add_argument("--space", required=True)
    team_access.add_argument("--seconds", type=int, required=True)
    for name in ("private-import", "private-export", "private-verify", "private-activate"):
        transfer = commands.add_parser(name)
        transfer.add_argument("--space", required=True)
        transfer.add_argument("--file", required=True, type=Path)
        if name in ("private-import", "private-activate"):
            transfer.add_argument("--freeze-id", type=lambda value: uuid_argument(value, "freeze"))
    for name in ("private-prepare", "private-stage-restore", "private-commit-restore", "private-workspace-export"):
        local = commands.add_parser(name, help="Prepare an owner-approved same-host transfer")
        if name in ("private-prepare", "private-stage-restore"):
            local.add_argument("--computer", type=Path, help="Optional legacy Computer adapter")
        if name == "private-commit-restore":
            for arg in ("--stage", "--sha256", "--space"):
                local.add_argument(arg, required=True)
        if name == "private-workspace-export":
            local.add_argument("--file", required=True, type=Path)
        local.add_argument("--workspace-root", type=Path, required=True)
        local.add_argument("--issuer", required=True)
        local.add_argument("--workspace", required=True)
        local.add_argument("--agent", required=True)
        if name != "private-workspace-export":
            local.add_argument("--freeze-id", required=name != "private-prepare")
        if name == "private-prepare":
            local.add_argument("--activate", action="store_true",
                               help="Enable MARS personal access after verifying the copy")
    freeze = commands.add_parser("private-freeze")
    thaw = commands.add_parser("private-thaw")
    for command in (freeze, thaw):
        command.add_argument("--space", required=True)
    thaw.add_argument("--freeze-id", required=True)
    args = parser.parse_args()
    try:
        verifier = None
        app = None
        login = None
        if args.command == "serve" and (args.coforge_issuer or args.coforge_audience):
            if not (args.coforge_issuer and args.coforge_audience):
                raise ValueError("Supply both --coforge-issuer and --coforge-audience")
            verifier = CoForgeVerifier(args.coforge_issuer, args.coforge_audience)
        if args.command == "serve" and args.app_origin:
            if verifier is None:
                raise ValueError("--app-origin requires CoForge token configuration")
            app = manifest(args.app_origin)
        if args.command == "serve" and args.coforge_client_secret_file:
            if app is None:
                raise ValueError("CoForge browser login requires --app-origin and token configuration")
            login = BrowserLogin(args.app_origin, verifier, args.coforge_client_secret_file.read_text().strip())
        catalog = SpaceCatalog(args.data, coforge=verifier)
        match args.command:
            case "serve":
                with ThreadingHTTPServer(("127.0.0.1", args.port), ScopedHandler) as server:
                    server.catalog = catalog
                    server.app_manifest = app
                    server.browser_login = login
                    server.verbose = False
                    print(f"MARS Space API http://127.0.0.1:{server.server_port}", flush=True)
                    server.serve_forever()
                return
            case "create-space":
                result = catalog.create_space(args.workspace, args.kind, args.owner,
                                              issuer=args.issuer, channel=args.channel_id)
            case "issue":
                result = catalog.issue(args.space, args.subject, args.role)
            case "revoke":
                result = catalog.revoke(args.credential)
            case "coforge-agent" | "coforge-team-access":
                issuer = trusted_issuer(args.issuer)
                workspace = string(args.workspace, "workspace", 200, True)
                agent = string(args.agent, "agent", 200, True)
                with closing(catalog.connect()) as db, db:
                    if args.command == "coforge-agent":
                        result = set_modes(db, issuer, workspace, agent, personal=args.personal, team=args.team)
                    else:
                        space = uuid_argument(args.space, "space")
                        result = set_team_access(db, issuer, workspace, agent, space, args.seconds)
            case "private-import" | "private-export" | "private-verify" | "private-activate":
                space = uuid_argument(args.space, "space")
                binding = catalog.agent_binding(space)
                records = catalog.private_records(space)
                if args.command == "private-import":
                    result = records.import_file(args.file, binding, freeze_id=args.freeze_id)
                elif args.command == "private-verify":
                    result = records.verify_file(args.file, binding)
                elif args.command == "private-activate":
                    result = catalog.activate_private(space, args.file, freeze_id=args.freeze_id)
                else:
                    result = records.export_file(args.file, binding)
            case "private-workspace-export" | "private-commit-restore":
                from .coforge_transfer import workspace_operation
                binding = {"issuer": args.issuer, "workspace": args.workspace, "agent": args.agent}
                if args.command == "private-workspace-export":
                    result = workspace_operation(catalog, binding, args.workspace_root, path=args.file)
                else:
                    result = workspace_operation(catalog, binding, args.workspace_root, space=args.space,
                                                 stage=args.stage, freeze_id=args.freeze_id, digest=args.sha256)
            case "private-prepare" | "private-stage-restore":
                from .coforge_transfer import prepare
                binding = {"issuer": args.issuer, "workspace": args.workspace, "agent": args.agent}
                result = prepare(catalog, binding, args.computer, args.workspace_root,
                                 restore=args.command == "private-stage-restore", freeze_id=args.freeze_id,
                                 activate=args.command == "private-prepare" and args.activate)
            case "private-freeze" | "private-thaw":
                space = uuid_argument(args.space, "space")
                catalog.agent_binding(space)
                records = catalog.private_records(space)
                result = (records.freeze() if args.command == "private-freeze"
                          else records.thaw(uuid_argument(args.freeze_id, "freeze")))
        print(json.dumps(result, ensure_ascii=False))
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError, sqlite3.DatabaseError, RevisionConflict, PrivateWriteFrozen,
            KeyError, TypeError) as error:
        parser.exit(1, f"MARS Space API: {error}\n")


if __name__ == "__main__":
    main()
