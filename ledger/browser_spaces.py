"""Personal Space provisioning for humans signed in with CoForge."""
from contextlib import closing
from hashlib import sha256
import json

from .store import string

PERSONAL_SPACES = "/coforge/personal-spaces"
SCHEMA = """
CREATE TABLE IF NOT EXISTS browser_personal_spaces (
    space TEXT PRIMARY KEY REFERENCES spaces(id),
    issuer TEXT NOT NULL,
    workspace TEXT NOT NULL,
    member TEXT NOT NULL,
    name TEXT NOT NULL,
    UNIQUE (issuer, workspace, member, name)
);
CREATE TABLE IF NOT EXISTS browser_personal_clients (
    credential TEXT PRIMARY KEY REFERENCES credentials(id) ON DELETE CASCADE,
    name TEXT NOT NULL
);
"""
MAX_SPACES = 50
MAX_CLIENTS = 30


class BrowserSpaces:
    def __init__(self, catalog, issuer, profile):
        self.catalog = catalog
        workspace, member = profile["workspace_id"], profile["sub"]
        self.owner = (issuer, workspace, member)
        if (workspace != string(workspace, "workspace_id", 200, True)
                or member != string(member, "user", 200, True)):
            raise ValueError("Invalid CoForge identity")

    def list(self):
        with closing(self.catalog.connect()) as db:
            return [dict(row) for row in db.execute("""SELECT space, name FROM browser_personal_spaces
                WHERE issuer=? AND workspace=? AND member=? ORDER BY name, space""", self.owner)]

    def create(self, data):
        if not isinstance(data, dict) or data.keys() != {"name"}:
            raise ValueError("Expected a Space name")
        name = string(data["name"], "name", 80, True)
        with closing(self.catalog.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            profiles = db.execute("""SELECT space, name FROM browser_personal_spaces
                WHERE issuer=? AND workspace=? AND member=?""", self.owner).fetchall()
            for row in profiles:
                if row["name"] == name:
                    return dict(row)
            if len(profiles) >= MAX_SPACES:
                raise ValueError("Personal Space limit reached")
            # The existing bearer authorizer uses an opaque, Space-specific owner label.
            owner = "coforge-user:" + sha256(json.dumps((*self.owner, name)).encode()).hexdigest()
            space = self.catalog.insert_space(db, self.owner[1], "user", owner)
            db.execute("INSERT INTO browser_personal_spaces VALUES (?, ?, ?, ?, ?)", (space, *self.owner, name))
            return {"space": space, "name": name}

    def require_space(self, db, space):
        row = db.execute("""SELECT s.owner FROM browser_personal_spaces p JOIN spaces s ON s.id=p.space
            WHERE p.issuer=? AND p.workspace=? AND p.member=? AND p.space=? AND s.kind='user'""",
                         (*self.owner, space)).fetchone()
        if row is None:
            raise KeyError(space)
        return row["owner"]

    def clients(self, space):
        with closing(self.catalog.connect()) as db:
            self.require_space(db, space)
            return [dict(row) for row in db.execute("""SELECT c.id AS credential, m.name, c.role
                FROM browser_personal_clients m JOIN credentials c ON c.id=m.credential
                WHERE c.space=? ORDER BY m.name, m.credential""", (space,))]

    def issue(self, space, data):
        if not isinstance(data, dict) or data.keys() != {"name", "role"} or data["role"] not in ("read", "write"):
            raise ValueError("Expected a client name and role")
        name = string(data["name"], "name", 80, True)
        with closing(self.catalog.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            owner = self.require_space(db, space)
            count = db.execute("""SELECT count(*) FROM browser_personal_clients m
                JOIN credentials c ON c.id=m.credential WHERE c.space=?""", (space,)).fetchone()[0]
            if count >= MAX_CLIENTS:
                raise ValueError("Connector limit reached")
            credential = self.catalog.mint_credential(db, space, owner, data["role"])
            db.execute("INSERT INTO browser_personal_clients VALUES (?, ?)", (credential["credential"], name))
            return {key: credential[key] for key in ("credential", "space", "role", "token")} | {"name": name}

    def revoke(self, space, credential):
        with closing(self.catalog.connect()) as db, db:
            self.require_space(db, space)
            changed = db.execute("""DELETE FROM credentials WHERE id=? AND space=?
                AND EXISTS (SELECT 1 FROM browser_personal_clients WHERE credential=?)""",
                                 (credential, space, credential)).rowcount
            return {"revoked": bool(changed)}
