"""Owner consent for a fixed pair of signed staging DMs. No Agent self-enrollment."""
from base64 import b32encode
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json
from time import time

from .revisions import Conflict

SCHEMA = """
CREATE TABLE IF NOT EXISTS browser_dm_grants (
    space TEXT NOT NULL REFERENCES browser_personal_defaults(space),
    binding TEXT NOT NULL, agent TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0,1)),
    PRIMARY KEY (space, binding, agent)
);
CREATE TABLE IF NOT EXISTS browser_dm_notes (
    space TEXT NOT NULL REFERENCES spaces(id), binding TEXT NOT NULL, entry TEXT NOT NULL,
    permission TEXT NOT NULL CHECK (permission IN ('read','correct')),
    recipient TEXT NOT NULL, agent TEXT NOT NULL, version INTEGER NOT NULL CHECK(version>=0),
    generation TEXT NOT NULL, PRIMARY KEY(space,binding,entry,permission,recipient)
);
"""
PERMISSIONS = ("search", "read", "remember", "revise")


def digest(*values):
    return sha256(json.dumps(values, sort_keys=True).encode()).digest()


@dataclass(frozen=True)
class Pair:
    owner: tuple
    agents: tuple  # sorted (purpose, agent, conversation)
    expires_at: int

    @property
    def binding(self):
        # A change in either participant, DM, window or authority requires fresh consent.
        return digest(self.owner, self.agents, self.expires_at, PERMISSIONS).hex()

    def sources(self):
        issuer, workspace, member = self.owner
        result = {}
        for purpose, agent, conversation in self.agents:
            scope = (issuer, workspace, agent, member, conversation)
            # Server-only immutable entry source, stable through renewals but not a reassignment.
            suffix = b32encode(digest(scope, purpose)).decode().lower()[:25]
            result[scope] = f"dm-{purpose}-{suffix}"
        return result

    def receiver(self, login):
        from .delegated_dm import LocalReceiver
        if login.verifier.issuer != self.owner[0]:
            raise ValueError("Unexpected delegation issuer")
        return LocalReceiver({}, login=login, expires_at=self.expires_at, pair=self)

    def default(self, db):
        row = db.execute("""SELECT d.space FROM browser_personal_defaults d
            JOIN browser_personal_spaces p ON p.space=d.space AND p.issuer=d.issuer
                AND p.workspace=d.workspace AND p.member=d.member
            JOIN spaces s ON s.id=p.space AND s.workspace=p.workspace AND s.kind='user'
            WHERE d.issuer=? AND d.workspace=? AND d.member=?""", self.owner).fetchone()
        return row and row["space"]

    def allowed(self, db, space, scope):
        return (scope in self.sources() and self.default(db) == space and db.execute(
            "SELECT 1 FROM browser_dm_grants WHERE space=? AND binding=? AND agent=? AND revoked=0",
            (space, self.binding, scope[2])).fetchone() is not None)

    def view(self, db, space):
        grants = {r["agent"]: r["revoked"] for r in db.execute(
            "SELECT agent, revoked FROM browser_dm_grants WHERE space=? AND binding=?", (space, self.binding))}
        expired = time() >= self.expires_at
        items = []
        for purpose, agent, _ in self.agents:
            state = "pending" if agent not in grants else "revoked" if grants[agent] else "connected"
            items.append(dict(agent=agent, scope=purpose, state="expired" if expired else state,
                              permissions=PERMISSIONS))
        return dict(space=space, revision=digest(space, self.binding, grants).hex(),
                    expires_at=self.expires_at, items=items)

    @staticmethod
    def lock(catalog, db, space):
        # Deliberately distinct from the record lock. Revocation can win during status I/O.
        catalog.begin_write(db, ("dm-grant", space))

    def manage(self, viewer, space, method, data):
        from .scoped import RequestError
        catalog = viewer.catalog
        if viewer.owner != self.owner or viewer.owner[1:] not in catalog.personal_accounts:
            raise KeyError(space)
        with closing(catalog.connect()) as db, db:
            if method == "POST":
                self.lock(catalog, db, space)
            else:
                db.execute("BEGIN")
            if self.default(db) != space:
                raise KeyError(space)
            view = self.view(db, space)
            if method == "GET":
                return view
            if time() >= self.expires_at:
                raise RequestError(403, "Authorization window closed")
            if not isinstance(data, dict) or data.get("action") not in ("confirm", "revoke"):
                raise ValueError("Expected confirmation or revocation")
            if data.get("revision") != view["revision"]:
                raise Conflict("Review the current Agent permissions")
            if data["action"] == "confirm" and data.keys() == {"action", "revision"}:
                if any(item["state"] != "pending" for item in view["items"]):
                    raise Conflict("Review the current Agent permissions")
                for item in view["items"]:
                    db.execute("INSERT INTO browser_dm_grants(space,binding,agent) VALUES (?,?,?)",
                               (space, self.binding, item["agent"]))
            elif data["action"] == "revoke" and data.keys() == {"action", "revision", "agent"}:
                if not any(data["agent"] == item["agent"] for item in view["items"]):
                    raise KeyError(space)
                if not db.execute("""UPDATE browser_dm_grants SET revoked=1
                        WHERE space=? AND binding=? AND agent=? AND revoked=0""",
                                  (space, self.binding, data["agent"])).rowcount:
                    raise Conflict("Review the current Agent permissions")
            else:
                raise ValueError("Unexpected grant fields")
            result = self.view(db, space)
            if time() >= self.expires_at:
                raise RequestError(403, "Authorization window closed")
            return result
