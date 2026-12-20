"""Owner-selected, one-Agent invitations. The reference alone conveys no authority."""
from contextlib import closing
import re
from uuid import UUID, uuid4

from .coforge_app import ID
from .revisions import Conflict

SCHEMA = """
CREATE TABLE IF NOT EXISTS browser_agent_invites (
    space TEXT NOT NULL REFERENCES browser_personal_spaces(space) ON DELETE CASCADE,
    member TEXT NOT NULL,
    invite TEXT NOT NULL UNIQUE,
    expires INTEGER NOT NULL,
    claimed INTEGER NOT NULL DEFAULT 0 CHECK(claimed IN (0, 1)),
    PRIMARY KEY(space, member)
);
"""
ACTION = {
    "name": "spaces.join", "effect": "create",
    "description": "Accept an explicit MARS group invitation for this Agent only. Grants read access to published conclusions only. Verify with spaces.list.",
    "endpoint": {"method": "POST", "path": "/spaces/join"},
    "idempotency": "key_required", "idempotency_header": "Idempotency-Key", "required_scopes": [],
    "input_schema": {"type": "object", "properties": {"space": ID, "invite": ID},
                     "required": ["space", "invite"], "additionalProperties": False},
}


def configure(env, app):
    if "MARS_INVITE_GROUPS" not in env:
        return frozenset()
    groups = env["MARS_INVITE_GROUPS"].split(",")
    if (env.get("MARS_MODE") != "hosted" or not 1 <= len(groups) <= 50
            or any(str(UUID(s)) != s for s in groups)):
        raise ValueError("Expected explicit hosted invitation groups")
    app["actions"].append(ACTION)
    return frozenset(groups)


def pending(viewer, space):
    with closing(viewer.catalog.connect()) as db:
        db.execute("BEGIN")
        viewer.require_shared_owner(db, space)
        return [dict(row) for row in db.execute("""SELECT space, member, invite, expires
            FROM browser_agent_invites WHERE space=? AND claimed=0 AND expires>unixepoch()
            ORDER BY expires, member""", (space,))]


def create(viewer, space, data):
    if (not isinstance(data, dict) or data.keys() != {"member"}
            or not isinstance(data["member"], str) or str(UUID(data["member"])) != data["member"]):
        raise ValueError("Expected a canonical Agent ID")
    member = data["member"]
    with closing(viewer.catalog.connect()) as db, db:
        viewer.catalog.begin_write(db, space)
        viewer.require_shared_owner(db, space)
        if db.execute("SELECT 1 FROM browser_app_readers WHERE space=? AND member=?", (space, member)).fetchone():
            raise Conflict("Already an App reader")
        db.execute("DELETE FROM browser_agent_invites WHERE space=? AND claimed=0 AND expires<=unixepoch()", (space,))
        # Retrying creation never replaces an active invitation or extends its lifetime.
        db.execute("""INSERT OR IGNORE INTO browser_agent_invites(space,member,invite,expires)
            VALUES (?,?,?,unixepoch()+86400)""", (space, member, str(uuid4())))
        row = db.execute("""SELECT space, member, invite, expires FROM browser_agent_invites
            WHERE space=? AND member=? AND claimed=0""", (space, member)).fetchone()
        if not row:
            raise Conflict("Review the current grant")
        return dict(row)


def cancel(viewer, space, invite):
    with closing(viewer.catalog.connect()) as db, db:
        viewer.catalog.begin_write(db, space)
        viewer.require_shared_owner(db, space)
        removed = db.execute("""DELETE FROM browser_agent_invites
            WHERE space=? AND invite=? AND claimed=0""", (space, invite)).rowcount
        if not removed:
            raise Conflict("Review the current invitation and App readers")
        return {"invite": invite, "cancelled": True}


def redeem(catalog, identity, data, key):
    if (not isinstance(data, dict) or data.keys() != {"space", "invite"}
            or any(not isinstance(v, str) or str(UUID(v)) != v for v in data.values())
            or not re.fullmatch(r"[!-~]{1,128}", key)):
        raise ValueError("Expected an invitation and idempotency key")
    issuer, workspace, agent = identity
    space, invite = data["space"], data["invite"]
    catalog.agent_limits(identity, space)
    if space not in catalog.invite_groups:
        raise KeyError(space)
    # The invitation is the natural operation ID, including retries with a fresh CLI key.
    # Serialize with reader removal, direct grants, cancellation and publication.
    with closing(catalog.connect()) as db, db:
        catalog.begin_write(db, space)
        row = db.execute("""SELECT i.claimed, r.member AS reader
            FROM browser_agent_invites i JOIN browser_personal_spaces p ON p.space=i.space
            JOIN spaces s ON s.id=p.space AND s.workspace=p.workspace
            LEFT JOIN browser_app_readers r ON r.space=i.space AND r.member=i.member
            WHERE i.space=? AND i.invite=? AND i.member=? AND p.issuer=? AND p.workspace=?
              AND s.kind='shared' AND i.expires>unixepoch()""", (space, invite, agent, issuer, workspace)).fetchone()
        if not row or bool(row["claimed"]) != (row["reader"] is not None):
            raise KeyError(invite)
        if not row["claimed"]:
            db.execute("UPDATE browser_agent_invites SET claimed=1 WHERE invite=?", (invite,))
            db.execute("INSERT INTO browser_app_readers(space,member) VALUES (?,?)", (space, agent))
        catalog.agent_limits(identity, space)
        return {"space": space, "member": agent, "kind": "app_agent", "role": "read", "published_only": True}
