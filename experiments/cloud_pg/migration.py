"""Task 108. Import a stopped, synthetic catalog including old snapshots and deletion deltas."""
from contextlib import closing
from hashlib import sha256
import json
import sqlite3

from followup import b, fixture, pg, serve

EXTRA = """
CREATE TABLE imported_history(space text REFERENCES spaces(id), id text, revision bigint,
    changed text NOT NULL, snapshot jsonb NOT NULL, PRIMARY KEY(space,id,revision));
CREATE TABLE binding_map(space text,id text,source_space text,source_id text,
    PRIMARY KEY(space,id), FOREIGN KEY(space,id) REFERENCES posts(space,id) ON DELETE CASCADE,
    FOREIGN KEY(source_space,source_id) REFERENCES originals(space,id));
CREATE TABLE create_receipts(space text,request_id text,payload_digest text,entry text,
    PRIMARY KEY(space,request_id), FOREIGN KEY(space,entry) REFERENCES originals(space,id));
CREATE TABLE removed(space text REFERENCES spaces(id),id text,PRIMARY KEY(space,id));
"""


def prepare(unbound):
    g,h = b.groups[:2]
    guest = b.probes[0]
    initial = {(g,b.records[0,2][0]),(b.priv[0],unbound)}
    for idx in (0,1,2):
        for version in (2,3,4):
            b.records[0,idx] = b.publish(0,idx,"old-series-"+str(version))
    original = b.ctx.catalog.store(b.priv[0])
    with original.connect(write=True) as db:
        for k in (1,2):
            original.save_entry(db,dict(body=f"UNPUBLISHED edited {k}"),b.notes[0][0])
    b.ctx.catalog.store(g).delete(b.records[0,2][0])
    try:
        original.delete(b.notes[0][-1])
    except sqlite3.IntegrityError as err:
        assert err.sqlite_errorname=="SQLITE_CONSTRAINT_FOREIGNKEY"
        with original.connect() as check:
            assert check.execute("SELECT 1 FROM scoped_creates WHERE entry=?",(b.notes[0][-1],)).fetchone()
            assert original.need_entry(check,b.notes[0][-1])
    else:
        raise AssertionError("expected creation receipt to retain the referenced original")
    original.delete(unbound)
    for group in (g,h):
        b.post(*b.grant(group,guest,"read"))
    b.post(*b.grant(g,guest,None))
    b.post(*b.grant(b.groups[3],b.reader,None))
    return initial


def capture_ids():
    ids = set()
    for space in b.groups+b.priv:
        with b.ctx.catalog.store(space).connect() as src:
            ids.update((space,r[0]) for r in src.execute("SELECT id FROM entries"))
    return ids


def extend(db,removed):
    # Authoritative import is a new DB. Tombstones come from a known earlier inventory.
    db.execute(EXTRA)
    history,bindings,receipts = [],[],[]
    with closing(b.ctx.catalog.connect()) as src:
        owner = tuple(src.execute("SELECT issuer,workspace,member FROM browser_personal_spaces LIMIT 1").fetchone())
        assert src.execute("SELECT count(*) FROM (SELECT DISTINCT issuer,workspace,member FROM browser_personal_spaces)").fetchone()[0]==1
        for name in ("browser_team_sources","browser_join_requests","coforge_channel_spaces"):
            assert not src.execute("SELECT 1 FROM "+name).fetchone()
    private = [(r["space"],r["id"]) for r in db.execute("SELECT space,id FROM originals")]
    for group in b.groups:
        by_hash = {sha256(pg.canonical([*owner,s,e,group])).hexdigest():(s,e) for s,e in private}
        for post in db.execute("SELECT id,binding FROM posts WHERE space=%s",(group,)):
            s,e = by_hash[post["binding"]]
            bindings.append(dict(space=group,id=post["id"],source_space=s,source_id=e))
    for space in b.groups+b.priv:
        with b.ctx.catalog.store(space).connect() as src:
            assert src.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            assert not src.execute("PRAGMA foreign_key_check").fetchall()
            if space in b.priv:
                receipts.extend(dict(space=space,**dict(r)) for r in src.execute("SELECT * FROM scoped_creates"))
            for r in src.execute("SELECT * FROM versions"):
                snap = json.loads(r["snapshot"])
                assert snap["id"]==r["entry"]
                history.append(dict(space=space,id=r["entry"],revision=r["revision"],
                                    changed=r["change_time"],snapshot=snap))
            for r in src.execute("SELECT entry,revision FROM publications"):
                nums = sorted(v["revision"] for v in history if v["space"]==space and v["id"]==r["entry"])
                assert nums==list(range(1,r["revision"]))
    gone = [dict(space=s,id=e) for s,e in removed]
    with db.cursor() as cur:
        cur.executemany("INSERT INTO imported_history VALUES(%(space)s,%(id)s,%(revision)s,%(changed)s,%(snapshot)s)",
                        [dict(r,snapshot=json.dumps(r["snapshot"])) for r in history])
        cur.executemany("INSERT INTO binding_map VALUES(%(space)s,%(id)s,%(source_space)s,%(source_id)s)",bindings)
        cur.executemany("INSERT INTO create_receipts VALUES(%(space)s,%(request_id)s,%(payload_digest)s,%(entry)s)",receipts)
        cur.executemany("INSERT INTO removed VALUES(%(space)s,%(id)s)",gone)
    return {k:pg.digest_rows(v) for k,v in dict(imported_history=history,binding_map=bindings,create_receipts=receipts,removed=gone).items()}


def hashes(db):
    extra = {k:pg.digest_rows(db.execute("SELECT * FROM "+k).fetchall())
             for k in ("imported_history","binding_map","create_receipts","removed")}
    return dict(**pg.state(db),**extra)


def validate(db,expected):
    assert hashes(db)==expected
    assert not db.execute("""SELECT 1 FROM removed r JOIN (
        SELECT space,id FROM posts UNION ALL SELECT space,id FROM originals
        UNION ALL SELECT space,id FROM previous UNION ALL SELECT space,id FROM imported_history
        ) t USING(space,id)""").fetchone()
    assert not db.execute("SELECT 1 FROM posts p LEFT JOIN binding_map m USING(space,id) WHERE m.id IS NULL").fetchone()


def negative(db,expected):
    checks = {}
    for name,sql,params in [
        ("grant_added","INSERT INTO readers VALUES(%s,%s)",(b.groups[0],b.probes[0])),
        ("grant_lost","DELETE FROM readers WHERE space=%s AND member=%s",(b.groups[1],b.probes[0])),
        ("receipt_lost","DELETE FROM create_receipts WHERE entry=%s",(b.notes[0][-1],)),
        ("history_gap","DELETE FROM imported_history WHERE id=%s AND revision=2",(b.records[0,0][0],)),
        ("wrong_source","UPDATE binding_map SET source_id=%s WHERE id=%s",(b.notes[0][1],b.records[0,0][0])),
        ("revision_drift","UPDATE posts SET revision=revision+1 WHERE id=%s",(b.records[0,0][0],)),
        ("tombstone_lost","DELETE FROM removed WHERE space=%s",(b.groups[0],)),
    ]:
        with db.transaction(force_rollback=True):
            assert db.execute(sql,params).rowcount==1
            try:
                validate(db,expected)
            except AssertionError:
                checks[name]="rejected"
            else:
                raise AssertionError(name)
        validate(db,expected)
    return checks


def readback(deleted=False):
    reader,guest = (b.ctx.app_token(x) for x in (b.reader,b.probes[0]))
    g,h = b.groups[:2]
    def query(group,who,tail):
        return b.query(b.ctx.endpoint,group,who,tail)
    assert query(g,guest,"?q=batch")[0] in (403,404)
    assert query(h,guest,"?q=batch")[0]==200
    assert query(b.groups[3],reader,"?q=batch")[0] in (403,404)
    assert query(g,reader,"/"+b.records[0,2][0])[0]==404
    assert query(g,reader,"?q=batch002")[1]["items"]==[]
    assert query(g,reader,"?q=UNPUBLISHED")[1]["items"]==[]
    count = 0
    for (i,k),(eid,rev,text) in b.records.items():
        if i==3 or (i==0 and k==2):
            continue
        path = "/"+eid
        if deleted and (i,k)==(0,1):
            assert query(g,reader,path)[0]==404
            assert query(g,reader,"?q=batch001")[1]["items"]==[]
            continue
        st,r = query(b.groups[i],reader,path+f"?revision={rev}")
        assert st==200 and r["body"]==text and r["provenance"]==dict(space=b.groups[i],entry=eid,revision=rev)
        assert r["citation"]["url"].endswith(path+f"?revision={rev}") and b.notes[i][k] not in str(r)
        if rev>1:
            assert query(g,reader,path+"?revision=1")[0]==409
        count += 1
    return count


def main():
    original = b.ctx.catalog.store(b.priv[0])
    with original.connect(write=True) as db:
        unbound = original.save_entry(db,dict(title="temporary",body="UNPUBLISHED transient"))
    before = capture_ids()
    removed = prepare(unbound)
    assert before-capture_ids()==removed
    results = dict(sqlite_reads=readback())
    with pg.isolated() as (factory,run,root):
        with factory("postgres") as pool:
            pool.wait()
            with pool.connection() as db:
                results["migration"] = pg.migrate(b.ctx.catalog,db)
                expected = dict(**results["migration"]["hashes"],previous=pg.digest_rows([]),**extend(db,removed))
                validate(db,expected)
                assert db.execute("SELECT count(*) AS n FROM create_receipts").fetchone()["n"]==404
                results.update(referenced_private_delete="foreign_key_blocked",create_receipts=404)
                results["initial_hashes"] = expected
                results["negative"] = negative(db,expected)
            with serve(pool):
                results["imported_reads"] = readback()
                for k in (0,1):
                    b.records[0,k] = b.publish(0,k,"after-import")
                    assert b.records[0,k][1]==5
                b.post(*b.grant(b.groups[1],b.probes[1],"read"))
                b.post(*b.grant(b.groups[1],b.probes[1],None))
            # Maintenance-only, no delete endpoint claimed. Remove both kinds of old versions.
            with pool.connection() as db:
                key = (b.groups[0],b.records[0,1][0])
                for table,n in (("imported_history",3),("previous",1),("posts",1)):
                    assert db.execute("DELETE FROM "+table+" WHERE space=%s AND id=%s",key).rowcount==n
                db.execute("INSERT INTO removed VALUES(%s,%s)",key)
                final = hashes(db)
                validate(db,final)
                assert final["readers"]==expected["readers"]
                assert db.execute("SELECT revision FROM previous").fetchall()==[dict(revision=4)]
                assert db.execute("SELECT count(*) AS n FROM imported_history").fetchone()["n"]==5
        dump = str(root/"archive")
        run("pg_dump","-Fc","-f",dump,"postgres")
        run("createdb","restored")
        run("pg_restore","--exit-on-error","-d","restored",dump)
        with factory("restored") as copy:
            copy.wait()
            with copy.connection() as db:
                validate(db,final)
            with serve(copy):
                results["restored_reads"] = readback(True)
                assert b.query(b.ctx.endpoint,b.groups[1],b.ctx.app_token(b.probes[1]),"?q=batch")[0]==403
        results.update(restored_hashes=final,initial_old_published=6,initial_old_private=2,
                       initial_tombstones=2,restored_tombstones=3,retained_history=6,post_revision=5)
        b.write("migration.json",results)


if __name__=="__main__":
    with fixture():
        main()
