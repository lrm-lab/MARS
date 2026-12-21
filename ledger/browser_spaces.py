"""Owner-managed Spaces for humans signed in with CoForge."""
from contextlib import closing
from hashlib import sha256
import json
from uuid import uuid4

from . import agent_invites, dm_grants, personal_devices, published_pairing
from .store import string

PERSONAL_SPACES = "/coforge/personal-spaces"
WRITER_SCHEMA = """
CREATE TABLE IF NOT EXISTS publication_writer_epochs (
    space TEXT PRIMARY KEY REFERENCES browser_personal_spaces(space) ON DELETE CASCADE,
    epoch INTEGER NOT NULL
);
"""
DEFAULT_SCHEMA = """
CREATE TABLE IF NOT EXISTS browser_personal_defaults (
    issuer TEXT NOT NULL, workspace TEXT NOT NULL, member TEXT NOT NULL,
    space TEXT NOT NULL UNIQUE REFERENCES browser_personal_spaces(space),
    PRIMARY KEY (issuer, workspace, member)
);
"""
SCHEMA = """
CREATE TABLE IF NOT EXISTS browser_personal_spaces (
    space TEXT PRIMARY KEY REFERENCES spaces(id),
    issuer TEXT NOT NULL,
    workspace TEXT NOT NULL,
    member TEXT NOT NULL,
    name TEXT NOT NULL,
    UNIQUE (issuer, workspace, member, name)
);
CREATE TABLE IF NOT EXISTS browser_team_sources (
    issuer TEXT NOT NULL, workspace TEXT NOT NULL, agent TEXT NOT NULL,
    owner TEXT NOT NULL, revision INTEGER NOT NULL,
    space TEXT REFERENCES browser_personal_spaces(space),
    PRIMARY KEY (issuer, workspace, agent)
);
CREATE TABLE IF NOT EXISTS browser_personal_clients (
    credential TEXT PRIMARY KEY REFERENCES credentials(id) ON DELETE CASCADE,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS published_client_events (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    space TEXT NOT NULL,
    credential TEXT NOT NULL,
    event TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS published_client_revoked BEFORE DELETE ON credentials
WHEN OLD.role='published'
BEGIN
    INSERT INTO published_client_events(space,credential,event) VALUES(OLD.space,OLD.id,'revoked');
END;
CREATE TABLE IF NOT EXISTS browser_space_members (
    space TEXT NOT NULL REFERENCES browser_personal_spaces(space),
    member TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('read', 'write')),
    PRIMARY KEY (space, member)
);
CREATE TABLE IF NOT EXISTS browser_join_requests (
    space TEXT NOT NULL REFERENCES browser_personal_spaces(space) ON DELETE CASCADE,
    member TEXT NOT NULL,
    request TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('read', 'write')),
    expires INTEGER NOT NULL,
    PRIMARY KEY(space, member)
);
CREATE TABLE IF NOT EXISTS browser_app_readers (
    space TEXT NOT NULL REFERENCES browser_personal_spaces(space),
    member TEXT NOT NULL,
    PRIMARY KEY (space, member)
);
CREATE TABLE IF NOT EXISTS browser_space_agents (
    space TEXT NOT NULL REFERENCES browser_personal_spaces(space),
    member TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('read', 'write')),
    PRIMARY KEY (space, member)
);
""" + agent_invites.SCHEMA + DEFAULT_SCHEMA + dm_grants.SCHEMA + WRITER_SCHEMA
MAX_SPACES = 50
MAX_CLIENTS = 30


class ApplicationChanged(Exception):
    """The owner must review the current request again."""


class BrowserSpaces:
    def __init__(self, catalog, issuer, profile):
        self.catalog = catalog
        workspace, member = profile["workspace_id"], profile["sub"]
        self.owner = (issuer, workspace, member)
        self.name = profile.get("name", "")
        if (workspace != string(workspace, "workspace_id", 200, True)
                or member != string(member, "user", 200, True)):
            raise ValueError("Invalid CoForge identity")

    def list(self):
        with closing(self.catalog.connect()) as db:
            return [self.space_view(row) for row in self.accessible(db)]

    def accessible(self, db, space=None):
        issuer, workspace, member = self.owner
        return db.execute("""SELECT p.space, p.name, s.kind, s.owner AS label,
                p.member=? AS owns, CASE WHEN p.member=? THEN 'write' ELSE m.role END AS role
            FROM browser_personal_spaces p JOIN spaces s ON s.id=p.space
            LEFT JOIN browser_space_members m ON m.space=p.space AND m.member=?
            WHERE p.issuer=? AND p.workspace=? AND s.workspace=p.workspace AND (? IS NULL OR p.space=?)
              AND (p.member=? OR (s.kind='shared' AND m.role IS NOT NULL))
            ORDER BY p.name, p.space""", (member, member, member, issuer, workspace, space, space, member))

    @staticmethod
    def space_view(row):
        return {"space": row["space"], "name": row["name"], "kind": row["kind"],
                "owner": bool(row["owns"]), "role": row["role"]}

    def create(self, data):
        if not isinstance(data, dict) or set(data) - {"name", "kind"} or "name" not in data:
            raise ValueError("Expected a Space name")
        name = string(data["name"], "name", 80, True)
        kind = data.get("kind", "user")
        if kind not in ("user", "shared"):
            raise ValueError("Expected a personal or shared Space")
        with closing(self.catalog.connect()) as db, db:
            self.catalog.begin_write(db, self.owner)
            profiles = db.execute("""SELECT p.space, p.name, s.kind FROM browser_personal_spaces p
                JOIN spaces s ON s.id=p.space WHERE p.issuer=? AND p.workspace=? AND p.member=?""",
                                  self.owner).fetchall()
            for row in profiles:
                if row["name"] == name:
                    if row["kind"] != kind:
                        raise ValueError("A Space already uses this name")
                    return dict(row)
            if len(profiles) >= MAX_SPACES:
                raise ValueError("Personal Space limit reached")
            return self._insert(db, name, kind)

    def _insert(self, db, name, kind):
        # The existing bearer authorizer uses an opaque, Space-specific owner label.
        owner = personal_devices.owner_label(self.owner, name)
        space = self.catalog.insert_space(db, self.owner[1], kind, owner)
        db.execute("INSERT INTO browser_personal_spaces VALUES (?, ?, ?, ?, ?)", (space, *self.owner, name))
        return {"space": space, "name": name, "kind": kind}

    def personal_home(self, choice=None, payload=None):
        """Serialize with manual creation on the verified browser principal."""
        if choice and (not isinstance(payload, dict) or payload.keys() != {"revision"}):
            raise ValueError("Expected the reviewed inventory revision")
        with closing(self.catalog.connect()) as db, db:
            self.catalog.begin_write(db, self.owner)
            items = [self.space_view(row) for row in self.accessible(db)]
            mine = sorted(item["space"] for item in items if item["owner"] and item["kind"] == "user")
            row = db.execute("""SELECT space FROM browser_personal_defaults
                WHERE issuer=? AND workspace=? AND member=?""", self.owner).fetchone()
            default = row["space"] if row else None
            if default and default not in mine:
                raise ApplicationChanged("Default Space ownership changed")

            def revision():
                return sha256(json.dumps([self.owner, mine, default]).encode()).hexdigest()

            if choice:
                if choice not in mine:
                    raise KeyError(choice)
                if default or payload["revision"] != revision():
                    raise ApplicationChanged("Review the current personal Spaces")
                default = choice
            elif not mine:
                names = {item["name"] for item in items if item["owner"]}
                if len(names) >= MAX_SPACES:
                    raise ApplicationChanged("Space limit reached")
                name = "个人空间"
                index = 1
                while name in names:
                    index += 1
                    name = f"个人空间 {index}"
                created = self._insert(db, name, "user")
                default = created["space"]
                mine.append(default)
                items.append(dict(created, owner=True, role="write"))
            elif len(mine) == 1:
                default = mine[0]
            if default and not row:
                db.execute("INSERT INTO browser_personal_defaults VALUES (?, ?, ?, ?)", (*self.owner, default))
            for item in items:
                if item["space"] == default:
                    item["is_default"] = True
            items.sort(key=lambda item: item["space"] != default)
            return dict(items=items, default_space=default, default_revision=revision(), needs_default=not default)

    def require_space(self, db, space):
        row = self.accessible(db, space).fetchone()
        if row is None:
            raise KeyError(space)
        return row

    def subject(self, row):
        return self.owner[2] if row["kind"] == "shared" else row["label"]

    def clients(self, space):
        with closing(self.catalog.connect()) as db:
            subject = self.subject(self.require_space(db, space))
            return [dict(row) for row in db.execute("""SELECT c.id AS credential, m.name, c.role
                FROM browser_personal_clients m JOIN credentials c ON c.id=m.credential
                WHERE c.space=? AND c.subject=? ORDER BY m.name, m.credential""", (space, subject))]

    def issue(self, space, data, *, check_device=None):
        device = isinstance(data, dict) and data.get("role") in ("personal", "personal-write")
        pairing = isinstance(data, dict) and data.get("role") == "published" and "code" in data
        keys = {"name", "role", "code"} if device or pairing else {"name", "role"}
        if not isinstance(data, dict) or data.keys() != keys or data["role"] not in ("read", "write", "published", "personal", "personal-write"):
            raise ValueError("Expected a client name and role")
        name = string(data["name"], "name", 80, True)
        with closing(self.catalog.connect()) as db, db:
            self.catalog.begin_write(db, space)
            access = self.require_space(db, space)
            if data["role"] == "published" and (access["kind"] != "shared"
                    or not self.catalog.published_clients):
                raise KeyError(space)
            if access["role"] == "read" and data["role"] == "write":
                raise KeyError(space)
            subject = self.subject(access)
            if pairing:
                credential, created = published_pairing.approve(
                    db, self.catalog.preview_key, space, subject, name, data["code"])
                if not created:
                    return credential
            count = db.execute("""SELECT count(*) FROM browser_personal_clients m
                JOIN credentials c ON c.id=m.credential WHERE c.space=? AND c.subject=?""",
                               (space, subject)).fetchone()[0]
            if count >= MAX_CLIENTS:
                raise ValueError("Connector limit reached")
            if device:
                if self.owner[1:] not in self.catalog.personal_accounts or access["kind"] != "user" or not access["owns"]:
                    raise KeyError(space)
                if data["role"] == "personal-write" and not self.catalog.personal_writes:
                    raise KeyError(space)
                credential = personal_devices.register(db, subject, space, data["code"], data["role"])
            elif not pairing:
                credential = self.catalog.mint_credential(db, space, subject, data["role"])
            db.execute("INSERT INTO browser_personal_clients VALUES (?, ?)", (credential["credential"], name))
            if data["role"] == "published":
                db.execute("INSERT INTO published_client_events(space,credential,event) VALUES(?,?,'issued')",
                           (space, credential["credential"]))
            if device and check_device is not None:
                check_device(db)
            if device or pairing:
                return {**credential, "name": name}
            return {key: credential[key] for key in ("credential", "space", "role", "token")} | {"name": name}

    def revoke(self, space, credential):
        with closing(self.catalog.connect()) as db, db:
            self.catalog.begin_write(db, space)
            subject = self.subject(self.require_space(db, space))
            changed = db.execute("""DELETE FROM credentials WHERE id=? AND space=? AND subject=?
                AND EXISTS (SELECT 1 FROM browser_personal_clients WHERE credential=?)""",
                                 (credential, space, subject, credential)).rowcount
            return {"revoked": bool(changed)}

    def require_shared_owner(self, db, space):
        access = self.require_space(db, space)
        if not access["owns"] or access["kind"] != "shared":
            raise KeyError(space)

    def members(self, space):
        with closing(self.catalog.connect()) as db:
            self.require_shared_owner(db, space)
            users = [dict(row) for row in db.execute("""SELECT member, role FROM browser_space_members
                WHERE space=? ORDER BY member""", (space,))]

            users.extend(dict(row) for row in db.execute("""SELECT member, 'read' AS role, 'app_agent' AS kind
                FROM browser_app_readers WHERE space=? ORDER BY member""", (space,)))
            return users + [dict(row) for row in db.execute("""SELECT member, role, 'agent' AS kind
                FROM browser_space_agents WHERE space=? ORDER BY member""", (space,))]

    def apply(self, space, data):
        """A signed-in human may request access for themselves, never for another subject."""
        if not isinstance(data, dict) or data.keys() != {"role"} or data["role"] not in ("read", "write"):
            raise ValueError("Expected a requested role")
        issuer, workspace, member = self.owner
        with closing(self.catalog.connect()) as db, db:
            self.catalog.begin_write(db, space)
            target = db.execute("""SELECT 1 FROM browser_personal_spaces p JOIN spaces s ON s.id=p.space
                WHERE p.space=? AND p.issuer=? AND p.workspace=? AND s.kind='shared' AND p.member<>?""",
                                (space, issuer, workspace, member)).fetchone()
            if not target:
                raise KeyError(space)
            if self.accessible(db, space).fetchone():
                raise ApplicationChanged("Already a member")
            # Replacing a request invalidates even a previously reviewed identical role.
            request = str(uuid4())
            db.execute("DELETE FROM browser_join_requests WHERE expires<=unixepoch()")
            db.execute("""INSERT INTO browser_join_requests(space,member,request,name,role,expires)
                VALUES (?,?,?,?,?,unixepoch('now', '+7 days'))
                ON CONFLICT(space,member) DO UPDATE SET request=excluded.request, name=excluded.name,
                    role=excluded.role, expires=excluded.expires""",
                       (space, member, request, self.name[:200], data["role"]))
            return {"request": request, "role": data["role"], "space": space}

    def applications(self, space):
        with closing(self.catalog.connect()) as db:
            db.execute("BEGIN")
            self.require_shared_owner(db, space)
            return [dict(row) | {"workspace": self.owner[1], "kind": "user"} for row in db.execute("""
                SELECT space, request, member, role, name, expires FROM browser_join_requests
                WHERE space=? AND expires>unixepoch() ORDER BY name, member""", (space,))]

    def review(self, space, request, data):
        if (not isinstance(data, dict) or data.keys() != {"action", "member", "role"}
                or data["action"] not in ("approve", "reject")):
            raise ValueError("Expected a decision, member and role")
        with closing(self.catalog.connect()) as db, db:
            self.catalog.begin_write(db, space)
            self.require_shared_owner(db, space)
            row = db.execute("""SELECT member, role FROM browser_join_requests
                WHERE space=? AND request=? AND expires>unixepoch()""", (space, request)).fetchone()
            if not row or row["member"] != data["member"] or row["role"] != data["role"]:
                raise ApplicationChanged("Review the current application again")
            if data["action"] == "approve":
                inserted = db.execute("""INSERT OR IGNORE INTO browser_space_members(space,member,role)
                    VALUES (?,?,?)""", (space, row["member"], row["role"])).rowcount
                if not inserted:
                    raise ApplicationChanged("Membership changed")
            db.execute("DELETE FROM browser_join_requests WHERE request=?", (request,))
            return {"request": request, "action": data["action"]}

    def grant(self, space, data):
        if (not isinstance(data, dict) or not {"member", "role"} <= data.keys()
                or data.keys() - {"member", "role", "kind", "expected_role"}):
            raise ValueError("Expected a CoForge user ID and role")
        member = string(data["member"], "user ID", 200, True)
        role = data["role"]
        kind = data.get("kind", "user")
        expected = data.get("expected_role")
        if (kind not in ("user", "agent", "app_agent") or (kind == "user" and member == self.owner[2])
                or (kind == "app_agent" and "write" in (role, expected))
                or expected not in ("read", "write", None)
                or role not in ("read", "write", None)):
            raise ValueError("Invalid member or role")
        with closing(self.catalog.connect()) as db, db:
            self.catalog.begin_write(db, space)
            self.require_shared_owner(db, space)
            # Omitted by legacy clients. Explicit null means the owner saw no grant.
            if "expected_role" in data:
                lookup = {
                    "user": "SELECT role FROM browser_space_members WHERE space=? AND member=?",
                    "agent": "SELECT role FROM browser_space_agents WHERE space=? AND member=?",
                    "app_agent": "SELECT 'read' FROM browser_app_readers WHERE space=? AND member=?",
                }
                current = db.execute(lookup[kind], (space, member)).fetchone()
                if (current[0] if current else None) != expected:
                    raise ApplicationChanged("Membership changed")
            # Existing task grants must never become direct App access on upgrade.
            if kind == "app_agent":
                # A direct decision supersedes both outstanding invitations and retry receipts.
                if self.catalog.has_invite_table:
                    db.execute("DELETE FROM browser_agent_invites WHERE space=? AND member=?", (space, member))
                if role:
                    db.execute("INSERT OR IGNORE INTO browser_app_readers VALUES (?, ?)", (space, member))
                else:
                    db.execute("DELETE FROM browser_app_readers WHERE space=? AND member=?", (space, member))
                return {"member": member, "role": role, "kind": kind}
            if kind == "agent":
                if role:
                    db.execute("""INSERT INTO browser_space_agents VALUES (?, ?, ?)
                        ON CONFLICT(space, member) DO UPDATE SET role=excluded.role""", (space, member, role))
                else:
                    db.execute("DELETE FROM browser_space_agents WHERE space=? AND member=?", (space, member))
                return {"member": member, "role": role, "kind": kind}
            # Only an actual loss of human write access invalidates pending
            # publication previews, even if the same membership is restored.
            if role != "write" and db.execute("""
                    SELECT 1 FROM browser_space_members WHERE space=? AND member=? AND role='write'""",
                    (space, member)).fetchone():
                db.execute("""INSERT INTO publication_writer_epochs VALUES (?,1)
                    ON CONFLICT(space) DO UPDATE SET epoch=publication_writer_epochs.epoch+1""", (space,))
            # Direct grants and removals invalidate any pending approval for that user.
            db.execute("DELETE FROM browser_join_requests WHERE space=? AND member=?", (space, member))
            if role:
                db.execute("""INSERT INTO browser_space_members VALUES (?, ?, ?)
                    ON CONFLICT(space, member) DO UPDATE SET role=excluded.role""", (space, member, role))
            else:
                db.execute("DELETE FROM browser_space_members WHERE space=? AND member=?", (space, member))
            if role != "write":
                db.execute("""DELETE FROM credentials WHERE space=? AND subject=? AND (? IS NULL OR role='write')
                    AND id IN (SELECT credential FROM browser_personal_clients)""", (space, member, role))
        return {"member": member, "role": role}
