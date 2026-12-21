"""Current browser-owner memory inventory, independent of Agent and device grants."""
from contextlib import closing
import re
from urllib.parse import parse_qs

from . import documents
from .revisions import Conflict, version_number


# Same current set as an unfiltered personal /entries request. Group in SQL so
# even many distinct DM bindings yield at most five rows and no binding IDs.
CURRENT = """SELECT id,title,updated_at,pinned,
    CASE WHEN source='' THEN 'personal'
         WHEN source='coforge-dm' THEN 'coforge-dm'
         WHEN substr(source,1,11)='dm-product-' THEN 'product'
         WHEN substr(source,1,15)='dm-development-' THEN 'development'
         ELSE 'other' END AS category
    FROM entries WHERE space='default' AND collection='memories'"""
PAGE = 8


def snapshot(store, source, offset, recent):
    order = "updated_at DESC,id" if recent else "pinned DESC,updated_at DESC,id"
    where = " WHERE category=?" if source else ""
    args = [source] if source else []
    with store.connect() as db:
        db.execute("BEGIN")
        library = documents.count(db)
        sources = [dict(row) for row in db.execute(f"""SELECT category AS source,count(*) AS count
            FROM ({CURRENT}) current_rows GROUP BY category ORDER BY category""")]
        rows = db.execute(f"""SELECT id,title,updated_at,pinned,category AS source
            FROM ({CURRENT}) current_rows{where} ORDER BY {order} LIMIT ? OFFSET ?""",
                          (*args, PAGE + 1, offset)).fetchall()
        items = [dict(row, pinned=bool(row["pinned"]), version=version_number(db, row["id"]))
                 for row in rows[:PAGE]]
    counts = dict(memories=sum(s["count"] for s in sources), topics=None, threads=None, library=library)
    return dict(counts=counts, sources=sources, items=items,
                next_offset=offset + PAGE if len(rows) > PAGE else None)


def read(viewer, space, query, recheck_session):
    def check():
        with closing(viewer.catalog.connect()) as db:
            row = viewer.require_space(db, space)
            if row["kind"] != "user" or not row["owns"]:
                raise KeyError(space)

    check()
    params = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=3)
    if params.keys() - {"source", "offset", "order"} or any(len(v) != 1 for v in params.values()):
        raise ValueError("Invalid overview options")
    source = params.get("source", [None])[0]
    order = params.get("order", ["pinned"])[0]
    offset = params.get("offset", ["0"])[0]
    if (source not in (None, "personal", "coforge-dm", "product", "development", "other")
            or order not in ("pinned", "recent") or not re.fullmatch(r"[0-9]{1,10}", offset)):
        raise ValueError("Invalid overview options")
    store = viewer.catalog.store(space)
    args = (store, source, int(offset), order == "recent")
    result = snapshot(*args)
    # Finish remote work before validating ownership and the visible page.
    recheck_session()
    check()
    if result != snapshot(*args):
        raise Conflict("Personal overview changed")
    check()
    return dict(result, space=space)
