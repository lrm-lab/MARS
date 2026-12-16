"""Untimed-arm controls on the untouched fixture, before ACL and publication churn."""
import json
from hashlib import sha256
from time import perf_counter_ns
from unittest.mock import patch


def hot_reads(b, fetch):
    calls = []
    for i in range(-100,1000):
        eid,rev,body = b.records[0,i % b.N]
        start = perf_counter_ns()
        row = fetch(eid)
        us = (perf_counter_ns()-start)/1000
        assert row["body"]==body and row["revision"]==rev
        if i>=0:
            calls.append(us)
    b.write("lookup.json",dict(microseconds=calls,summary=b.pct(calls)))


def controlled(b, language, pool=None):
    if pool is None:
        with b.ctx.catalog.store(b.groups[0]).connect() as db:
            db.execute("BEGIN")
            hot_reads(b,lambda eid:db.execute("""SELECT e.body,p.revision FROM entries e
                JOIN publications p ON p.entry=e.id WHERE e.id=?""",(eid,)).fetchone())
        clock = "ledger.store.now"
    else:
        with pool.connection() as db:
            hot_reads(b,lambda eid:db.execute("SELECT body,revision FROM posts WHERE space=%s AND id=%s",
                                             (b.groups[0],eid)).fetchone())
        clock = "candidate.now"
    # Publishing all twelve rows with the same ordered clock removes scheduler/409 skew.
    with patch(clock,side_effect=(f"2099-01-01T00:00:{k:02}.000000+00:00" for k in range(12))):
        language()
    if pool is None:
        with b.ctx.catalog.store(b.groups[0]).connect() as db:
            rows = db.execute("""SELECT e.id,e.title,e.body,e.updated_at AS updated,p.revision FROM entries e
                JOIN publications p ON p.entry=e.id ORDER BY e.id""").fetchall()
    else:
        with pool.connection() as db:
            rows = db.execute("SELECT id,title,body,updated,revision FROM posts WHERE space=%s ORDER BY id",
                              (b.groups[0],)).fetchall()
    b.checks["chinese_hash"] = sha256(json.dumps([dict(r) for r in rows],sort_keys=True).encode()).hexdigest()
