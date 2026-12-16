"""Read-only CoForge Space discovery and task recall. Never accept the audience from request JSON."""
from contextlib import closing
from hashlib import sha256
import json

from .coforge_identity import InvalidAgentToken
from .publications import recipients
from .store import string


def allowed(context, space, agent, query, audience):
    if (context.get("space") != space
            or context.get("queryHash") != sha256(query.encode()).hexdigest()):
        return False
    users, agents = context.get("users"), context.get("agents")
    if (not isinstance(users, list) or not isinstance(agents, list) or len(users) + len(agents) > 50
            or not all(isinstance(value, str) and value for value in users + agents)
            or agent not in agents or context.get("requester") not in users):
        return False
    granted = {(row["kind"], row["member"]) for row in audience}
    return (all(("user", member) in granted for member in users)
            and all(("agent", member) in granted for member in agents))


def verified_context(catalog, authorization):
    if catalog.coforge is None:
        raise InvalidAgentToken("No issuer")
    issuer, workspace, agent, raw = catalog.coforge.verify(authorization, task=True)
    try:
        context = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        raise InvalidAgentToken("Invalid context") from None
    if not isinstance(context, dict) or type(context.get("version")) is not int or context["version"] != 1:
        raise InvalidAgentToken("Invalid context")
    return issuer, workspace, agent, context


def private_inventory(catalog, authorization):
    """The host signs a dedicated lookup for the Agent selected by its owner."""
    issuer, workspace, agent, context = verified_context(catalog, authorization)
    if context != {"version": 1, "purpose": "private-inventory"}:
        raise InvalidAgentToken("Invalid private inventory request")
    with closing(catalog.connect()) as db:
        row = db.execute("""SELECT s.id FROM spaces s JOIN coforge_spaces c ON c.space=s.id
            JOIN coforge_agent_settings a ON a.issuer=c.issuer AND a.workspace=s.workspace
                AND a.agent=s.owner
            WHERE c.issuer=? AND s.workspace=? AND s.kind='agent' AND s.owner=? AND a.personal=1""",
                         (issuer, workspace, agent)).fetchone()
    return {"space": row["id"] if row else None}


def inventory(catalog, authorization, *, after=None, space=None):
    issuer, workspace, agent, context = verified_context(catalog, authorization)
    requester = context.get("requester")
    if context.get("purpose") != "inventory" or not isinstance(requester, str) or not requester:
        raise InvalidAgentToken("Invalid inventory request")
    with closing(catalog.connect()) as db:
        db.execute("BEGIN")
        return shared_grants(db, issuer, workspace, agent, requester, after=after, space=space)


def shared_grants(db, issuer, workspace, agent, requester, *, after=None, space=None):
    """Ordinary Agent grants intersected with the human's own group access."""
    grants = """SELECT p.space, p.name, a.role
        FROM browser_personal_spaces p JOIN spaces s ON s.id=p.space
        JOIN browser_space_agents a ON a.space=p.space AND a.member=?
        LEFT JOIN browser_space_members m ON m.space=p.space AND m.member=?
        WHERE s.kind='shared' AND s.workspace=p.workspace AND p.issuer=? AND p.workspace=?
        AND (p.member=? OR m.member IS NOT NULL)"""
    args = (agent, requester, issuer, workspace, requester)
    if space:
        row = db.execute(grants + " AND p.space=?", (*args, space)).fetchone()
        return {"items": [dict(row)] if row else []}
    if after:
        cursor = db.execute(grants + " AND p.space=?", (*args, after)).fetchone()
        if not cursor:
            raise KeyError(after)
        grants += " AND (p.name, p.space) > (?, ?)"
        args += (cursor["name"], after)
    rows = db.execute(grants + " ORDER BY p.name, p.space LIMIT 201", args).fetchall()
    result = {"items": [dict(row) for row in rows[:200]]}
    if len(rows) > 200:
        result["nextAfter"] = rows[199]["space"]
    return result


def task_recall(catalog, authorization, space, data):
    if not isinstance(data, dict) or data.keys() != {"query"}:
        raise ValueError("Expected only a query")
    query = string(data["query"], "query", 400, True)
    issuer, workspace, agent, context = verified_context(catalog, authorization)
    if "purpose" in context:
        raise InvalidAgentToken("Wrong credential purpose")
    with closing(catalog.connect()) as acl:
        acl.execute("BEGIN")
        target = acl.execute("""SELECT 1 FROM browser_personal_spaces p JOIN spaces s ON s.id=p.space
            WHERE p.space=? AND p.issuer=? AND p.workspace=? AND s.kind='shared'""",
                             (space, issuer, workspace)).fetchone()
        if not target or not allowed(context, space, agent, query, recipients(acl, space)):
            raise InvalidAgentToken("Audience denied")
        store = catalog.store(space)
        with store.connect() as db:
            db.execute("BEGIN")
            matches = store.search(collection="memories", query=query, connection=db, limit=5, fill=True)
            items = []
            for item in matches["items"]:
                version = db.execute("SELECT revision FROM publications WHERE entry=?", (item["id"],)).fetchone()
                items.append({"id": item["id"], "title": item["title"], "content": item["excerpt"][:350],
                              "revision": version[0] if version else 1})
        # Search runs on a separate database. Discard the old ACL snapshot
        # before returning any text, including on a concurrent group removal.
        acl.commit()
        if not allowed(context, space, agent, query, recipients(acl, space)):
            raise InvalidAgentToken("Audience changed during recall")
        return {"items": items}
