"""Task 108: paired deterministic traces and externally scheduled publication traffic."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import sys
from time import perf_counter, sleep
from unittest.mock import patch

from run import b, seed
import candidate as pg


@contextmanager
def fixture():
    b.ctx = b.BrowserLoginSmoke()
    def start(*args, **kw):
        b.browser = kw["browser_login"]
        return b.scoped_server(*args, **kw)
    with patch.object(b.login,"scoped_server",start):
        b.ctx.setUp()
    try:
        flow,path = b.ctx.begin()
        status,head,_ = b.ctx.fetch(path,cookie=flow)
        assert status==303
        b.session = head["Set-Cookie"].split(";",1)[0]
        sha = seed(Path(sys.argv[3]))
        assert b.N==100
        b.write("env.json",dict(seed=sha,arm=sys.argv[2],cpus=sorted(os.sched_getaffinity(0))))
        yield
    finally:
        b.ctx.doCleanups()


@contextmanager
def serve(pool):
    class Slice(pg.Handler):
        signing_key = secrets.token_bytes(32)
        sessions = set()
        events = []
        failures = []
    Slice.pool = pool
    before = b.ctx.endpoint
    try:
        with b.scoped_server(b.ctx.catalog,pg.manifest(b.ORIGIN),browser_login=b.browser,handler=Slice) as ep:
            b.ctx.endpoint = ep
            yield Slice
        assert not Slice.failures
    finally:
        b.ctx.endpoint = before


def deterministic():
    out = []
    g,h = b.groups[:2]
    a,c = b.probes[:2]
    for k,(name,initial,events,want) in enumerate([
        ("stable",False,[],200),
        ("add",False,[(g,a,"read")],409),
        ("remove",True,[(g,a,None)],409),
        ("same_count_replacement",True,[(g,a,None),(g,c,"read")],409),
        ("idempotent_grant",True,[(g,a,"read")],200),
        ("other_space",False,[(h,a,"read")],200),
        ("add_remove_restored",False,[(g,a,"read"),(g,a,None)],200),
        ("remove_add_restored",True,[(g,a,None),(g,a,"read")],200),
    ]):
        if initial:
            b.post(*b.grant(g,a,"read"))
        path,data = b.draft(0,k,name)
        pv = b.post(path,data)
        for event in events:
            b.post(*b.grant(*event))
        updated = b.post(path,data)
        assert (pv["recipients"]==updated["recipients"])==(want==200)
        status,answer = b.own(path,dict(**data,confirmation=pv["confirmation"]))
        eid,rev,old = b.records[0,k]
        assert status==want
        if status==409:
            item = b.query(b.ctx.endpoint,g,b.ctx.app_token(b.reader),"/"+eid)[1]
            assert item["body"]==old and item["provenance"]["revision"]==rev
            # Synthetic owner explicitly approves the new recipient list in this control only.
            assert updated["confirmation"]!=pv["confirmation"]
            answer = b.post(path,dict(**data,confirmation=updated["confirmation"]))
        assert answer==dict(entry=eid,revision=rev+1,published=True)
        b.records[0,k] = eid,rev+1,data["body"]
        out.append(dict(case=name,preview=len(pv["recipients"]),current=len(updated["recipients"]),
                        same_recipients=pv["recipients"]==updated["recipients"],status=status,
                        explicit_new_confirmation=status==409,revision=rev+1))
        for space,m in ((g,a),(g,c),(h,a)):
            b.post(*b.grant(space,m,None))
    b.verify(b.ctx.endpoint,False)
    b.write("deterministic.json",out)


def schedule(delay,hz):
    # 4s of 20 new proposals/s, 20 confirmations/s after the offset, 4 control slots/s.
    # A slot without ACL churn reads a stable publication. Each actor toggles independently.
    plan = []
    for k in range(80):
        plan.extend([(k*50,"preview",k),(k*50+delay,"confirm",k)])
    for k in range(16 + (delay//250 if delay >= 1000 else 0)):
        change = hz and k % (4//hz)==0
        plan.append((k*250+30,"acl" if change else "read",k))
    return sorted(plan)


def load(delay,hz):
    g = b.groups[0]
    token = b.ctx.app_token(b.reader)
    docs = [b.draft(0,k,f"load-{delay}-{hz}") for k in range(80)]
    replies = {}
    def call(at,op,k):
        # A late preview may delay its dependent confirmation. Measure the missed deadline.
        if op=="confirm":
            pv = replies[k].result()[1]
        begin = perf_counter()
        if op in ("preview","confirm"):
            path,data = docs[k]
            if op=="confirm":
                data = dict(**data,confirmation=pv["confirmation"])
            status,obj = b.own(path,data)
        elif op=="read":
            status,obj = b.query(b.ctx.endpoint,g,token,"/"+b.records[0,90][0])
            assert obj["body"]==b.records[0,90][2]
        else:
            i = k//(4//hz)
            member = b.probes[i%4]
            status,obj = b.own(*b.grant(g,member,"read" if (i//4)%2==0 else None))
        end = perf_counter()
        if status==409:
            assert op=="confirm" and "Preview again" in obj["error"]
        else:
            assert status==200,(status,op)
        return [at,op,k,round(1000*(begin-start),4),round(1000*(end-start),4),status],obj

    plan = schedule(delay,hz)
    tasks = []
    with ThreadPoolExecutor(max_workers=12) as workers:
        start = perf_counter()+.04
        for at,op,k in plan:
            sleep(max(0,start+at/1000-perf_counter()))
            task = workers.submit(call,at,op,k)
            if op=="preview":
                replies[k] = task
            tasks.append(task)
        results = [f.result() for f in tasks]
    b.dump(f"load-{delay}-{hz}.csv","planned_ms op index start_ms finish_ms status",[r for r,_ in results])
    for (_,op,k,_,_,status),obj in results:
        if op=="confirm" and status==200:
            eid,rev,_ = b.records[0,k]
            assert obj==dict(entry=eid,revision=rev+1,published=True)
            b.records[0,k] = eid,rev+1,docs[k][1]["body"]
    for m in b.probes[:4]:
        b.post(*b.grant(g,m,None))
    for k in range(80):
        eid,rev,text = b.records[0,k]
        status,row = b.query(b.ctx.endpoint,g,token,"/"+eid)
        assert status==200 and row["provenance"]==dict(space=g,entry=eid,revision=rev) and row["body"]==text
    print(delay,hz,sum(row[-1]==409 for row,_ in results),flush=True)


def compare():
    deterministic()
    for delay in ((1500,2000) if "--long" in sys.argv else (60,360)):
        for hz in (0,1,4):
            load(delay,hz)
    b.verify(b.ctx.endpoint,True)
    b.write("verified.json",dict(checked_after_each=80,verified_final=len(b.records)))


if __name__=="__main__":
    with fixture():
        if sys.argv[2]=="sqlite":
            compare()
        else:
            assert sys.argv[2]=="postgres"
            with pg.isolated() as (factory,_,__),factory("postgres") as pool:
                pool.wait()
                with pool.connection() as db:
                    b.write("import.json",pg.migrate(b.ctx.catalog,db))
                with serve(pool) as handler:
                    compare()
                    assert len(handler.sessions)>1
