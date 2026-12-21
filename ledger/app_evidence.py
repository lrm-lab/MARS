"""Version-bound references for explicit reads. Never authorize through a link."""
from time import time

from .coforge_app import APP_PREFIX
from .publications import PublicationGraph
from .team_mirror import provenance


def reference(origin, space, entry, revision):
    return {"id": entry, "revision": revision,
            "url": f"{origin}{APP_PREFIX}/spaces/{space}/entries/{entry}?revision={revision}"}


def annotate(store, space, kind, result, origin, *, leased=False, conflicts=None):
    """Re-read the visible revisions after the grant check, including keyword fallback."""
    items = result["items"] if "items" in result else [result]
    shown = set()
    now = time()
    with store.connect() as db:
        db.execute("BEGIN")

        # Rebuild reference status in the same final transaction as the
        # publication check. Do not acquire another pooled connection.
        graph = PublicationGraph(db) if kind == "publication" else None

        def visible(entry):
            if kind == "team":
                return provenance(db, entry, now, require_lease=leased)
            revision = graph.heads.get(entry)
            return {"space": space, "entry": entry, "revision": revision} if revision else None

        def version(source):
            return source["source_version" if kind == "team" else "revision"]

        for item in items:
            source = visible(item["id"])
            if not source or source != item["provenance"]:
                return False
            rev = version(source)
            shown.add((item["id"], rev))
            item["citation"] = {
                **reference(origin, space, item["id"], rev), "space": space,
                "source": "coforge-team" if kind == "team" else "mars-publication",
                "historical": True,
            }

        if graph:
            graph.annotate(items, space)

        for item in items:
            item.pop("conflictsWith", None)
            item.pop("conflictWarning", None)
            entry = item["id"]
            peers = {row[0]: None for row in db.execute("""SELECT CASE WHEN a=? THEN b ELSE a END
                FROM links WHERE (a=? OR b=?) AND relation IN ('conflict','contradicts','分歧')""",
                (entry, entry, entry))}
            # A projection can lag an edit. Only attach peers from matching versions.
            for peer, rev in (conflicts or {}).get((entry, item["citation"]["revision"]), ()):
                peers.setdefault(peer, rev)
            related = []
            for peer, expected in sorted(peers.items()):
                current = visible(peer)
                if current and (expected is None or version(current) == expected):
                    related.append(reference(origin, space, peer, version(current)))
                    if len(related) > 5:
                        break
            if related:
                item["conflictsWith"] = related[:5]
                item["conflictWarning"] = (
                    "Some conflicting versions are missing. Recheck the authorized sources before acting."
                    if len(related) > 5 or any((r["id"], r["revision"]) not in shown for r in related)
                    else "Conflicting versions. Check the authorized sources before acting.")
    return True
