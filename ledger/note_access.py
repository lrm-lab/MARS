"""Owner-approved exceptions for one version. No team publication or copy."""
from contextlib import closing, nullcontext
from time import time
from uuid import uuid4

from . import personal_devices, revisions
from .dm_grants import digest


def readable(db, pair, space, agent):
    return tuple((r["entry"], r["version"], r["generation"]) for r in db.execute(
        """SELECT entry, version, generation FROM browser_dm_notes
           WHERE space=? AND binding=? AND permission='read' AND recipient=? AND version>0 ORDER BY entry""",
        (space, pair.binding, agent)))


def correction(catalog, db, owner, space, credential, key, version):
    """Called after require_writer, with Space plus grant locks held through commit."""
    pair = catalog.dm_pair
    if not pair or owner != pair.owner or type(version) is not int or time() >= pair.expires_at:
        return None
    row = db.execute("""SELECT agent FROM browser_dm_notes WHERE space=? AND binding=?
                        AND entry=? AND permission='correct' AND recipient=? AND version=?""",
                     (space, pair.binding, key, credential, version)).fetchone()
    if row:
        for scope, source in pair.sources().items():
            if scope[2] == row["agent"] and pair.allowed(db, space, scope):
                return source


def manage(viewer, space, entry, method, data):
    from .scoped import RequestError
    catalog = viewer.catalog
    pair = catalog.dm_pair
    if viewer.owner != pair.owner or viewer.owner[1:] not in catalog.personal_accounts:
        raise KeyError(space)
    with closing(catalog.connect()) as db:
        if pair.default(db) != space:
            raise KeyError(space)
    store = catalog.store(space)
    # Same lock order as device writes. PG switches schema in the same transaction.
    with store.connect(write=True) as notes:
        item = notes.execute("""SELECT source FROM entries e WHERE id=? AND space='default'
            AND collection='memories' AND EXISTS (SELECT 1 FROM scoped_creates WHERE entry=e.id)""",
                             (entry,)).fetchone()
        if not item:
            raise KeyError(entry)
        version = revisions.version_number(notes, entry)
        with catalog.catalog_view(space, notes) as db, (nullcontext() if db is notes else db):
            pair.lock(catalog, db, space)
            if pair.default(db) != space or time() >= pair.expires_at:
                raise RequestError(403, "No active owner window")
            agents = {scope[2]: source for scope, source in pair.sources().items()
                      if pair.allowed(db, space, scope)}
            if not item["source"]:
                mode = "read"
                options = [(a, a, purpose) for purpose, a, _ in pair.agents if a in agents]
            elif item["source"] in agents.values() and catalog.personal_writes:
                mode = "correct"
                agent = next(a for a, source in agents.items() if source == item["source"])
                options = [(r["id"], agent, r["name"]) for r in db.execute("""
                    SELECT c.id,b.name FROM credentials c JOIN browser_personal_clients b ON b.credential=c.id
                    WHERE c.space=? AND c.role='personal-write' ORDER BY c.id""", (space,))]
                for recipient, _, _ in options:
                    personal_devices.require_writer(catalog, db, viewer.owner, space, recipient)
            else:
                raise KeyError(entry)
            args = space, pair.binding, entry, mode

            def view():
                rows = {r["recipient"]: (r["version"], r["generation"]) for r in db.execute(
                    """SELECT recipient,version,generation FROM browser_dm_notes
                    WHERE space=? AND binding=? AND entry=? AND permission=?""", args)}
                return dict(space=space, entry=entry, version=version, permission=mode, expires_at=pair.expires_at,
                            revision=digest(args, version, options, rows).hex(),
                            items=[dict(recipient=r, agent=a, label=name, active=rows.get(r, (0,))[0] == version)
                                   for r, a, name in options])

            current = view()
            if method == "GET":
                return current
            if (not isinstance(data, dict) or data.keys() != {"action","revision","recipient","version","permission"}
                    or data["action"] not in ("allow","revoke") or type(data["version"]) is not int):
                raise ValueError("Review one recipient and version")
            target = next((i for i in current["items"] if i["recipient"] == data["recipient"]), None)
            allow = data["action"] == "allow"
            if (not target or target["active"] == allow or data["version"] != version
                    or data["permission"] != mode or data["revision"] != current["revision"]):
                raise revisions.Conflict("Review the current record and recipient")
            db.execute("""INSERT INTO browser_dm_notes(space,binding,entry,permission,recipient,agent,version,generation)
                VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(space,binding,entry,permission,recipient)
                DO UPDATE SET agent=excluded.agent, version=excluded.version, generation=excluded.generation""",
                       (*args, target["recipient"], target["agent"], version if allow else 0, str(uuid4())))
            result = view()
            if time() >= pair.expires_at:
                raise RequestError(403, "Access expired")
            return result
