"""Offline replay into a fresh copy of the *synthetic* pre-cutover SQLite files."""
from contextlib import closing
import json
from time import perf_counter
from unittest.mock import patch
from uuid import UUID

from candidate import digest_rows, manifest


def rehearse(b, db, destination, snapshot):
    started = perf_counter()
    snapshot(b.ctx.catalog.root, destination / "scoped")
    catalog = b.SpaceCatalog(destination, coforge=b.ctx.catalog.coforge)
    grants = db.execute("SELECT * FROM readers").fetchall()
    with closing(catalog.connect()) as target, target:
        target.execute("BEGIN IMMEDIATE")
        target.execute("DELETE FROM browser_app_readers")
        target.executemany("INSERT INTO browser_app_readers(space,member) VALUES(:space,:member)", grants)
        assert digest_rows([dict(r) for r in target.execute("SELECT * FROM browser_app_readers")]) == digest_rows(grants)
    replayed = new = histories = 0
    for i,group in enumerate(b.groups):
        store = catalog.store(group)
        history = db.execute("""SELECT * FROM previous WHERE space=%s UNION ALL
                              SELECT * FROM posts WHERE space=%s ORDER BY id,revision""",(group,group)).fetchall()
        with store.connect(write=True) as target:
            for row in history:
                eid,rev = row["id"],row["revision"]
                data = {key:row[key] for key in ("title","body")}
                old = target.execute("SELECT * FROM publications WHERE binding=?", (row["binding"],)).fetchone()
                if old:
                    assert old["entry"]==eid
                    if rev==1:
                        assert old["revision"]==1 and old["confirmation"]==row["confirmation"]
                        entry = store.need_entry(target,eid)
                        assert entry["title"]==row["title"] and entry["body"]==row["body"]
                        continue
                    assert rev==old["revision"]+1
                    assert store.save_entry(target,data,eid)==eid
                    target.execute("UPDATE publications SET revision=?,confirmation=? WHERE entry=?",
                                   (rev,row["confirmation"],eid))
                else:
                    assert rev==1
                    # Preserve synthetic App IDs. This is an offline single-writer rehearsal.
                    with patch("ledger.store.uuid.uuid4",return_value=UUID(eid)):
                        assert store.save_entry(target,data)==eid
                    target.execute("INSERT INTO publications VALUES (?,?,?,?)",
                                   (row["binding"],eid,rev,row["confirmation"]))
                    new += 1
                target.execute("UPDATE entries SET updated_at=? WHERE id=?", (row["updated"],eid))
                replayed += 1
            snapshots = {(r["entry"],r["revision"]):json.loads(r["snapshot"])
                         for r in target.execute("SELECT * FROM versions")}
            prior = db.execute("SELECT * FROM previous WHERE space=%s",(group,)).fetchall()
            assert len(snapshots)==len(prior)
            for r in prior:
                old = snapshots[r["id"],r["revision"]]
                assert (old["title"],old["body"],old["updated_at"])==(r["title"],r["body"],r["updated"])
            histories += len(prior)
            final = [dict(r) for r in target.execute("""SELECT e.id,e.title,e.body,e.updated_at AS updated,
                p.binding,p.revision,p.confirmation,? AS space FROM entries e JOIN publications p ON p.entry=e.id""",(group,))]
            assert digest_rows(final)==digest_rows(db.execute("SELECT * FROM posts WHERE space=%s",(group,)).fetchall())
        with catalog.store(b.priv[i]).connect() as source:
            rows = [dict(r) for r in source.execute("SELECT * FROM entries")]
            assert digest_rows(rows)==digest_rows([r["record"] for r in db.execute(
                "SELECT record FROM originals WHERE space=%s",(b.priv[i],))])
    for path in catalog.root.rglob("*.sqlite3"):
        with closing(b.raw(path)) as check:
            assert check.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            assert not check.execute("PRAGMA foreign_key_check").fetchall()
    ready = perf_counter()
    with b.scoped_server(catalog,manifest(b.ORIGIN)) as ep:
        b.verify(ep,True)
        agent = b.ctx.app_token(b.rollback_reader)
        assert b.query(ep,b.groups[0],agent,"?q=batch")[0] in (403,404)
        found = b.query(ep,b.groups[2],agent,"?q=fresh")[1]["items"]
        assert len(found)==1 and found[0]["provenance"]["revision"]==1
        assert b.query(ep,b.groups[2],agent,"/"+found[0]["id"])[1]["body"]==b.draft(2,b.N,"fresh")[1]["body"]
    assert new==1 and histories==replayed-new
    b.checks["rollback"] = dict(replayed=replayed,new=new,history_verified=histories,grants=len(grants),
                                 snapshot_replay_check_s=ready-started,verify_s=perf_counter()-ready,
                                 whole_group_hashes=True,private_hashes=True,fts=True,acl_delta=True)
