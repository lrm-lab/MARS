"""Local HTTP benchmark for dbe70b913c9e4d2bf0e4fddfa0cf4b491ad5c4c6 only."""
import collections, contextlib, csv, json, math, os, platform, random, resource
import shutil, sqlite3, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch
import coforge_login_smoke as login
from coforge_login_smoke import BrowserLoginSmoke, APP_PREFIX, exchange, ORIGIN, scoped_server, SpaceCatalog

clock = time.perf_counter
raw = sqlite3.connect
events, errors = [], []
out = Path(sys.argv[1])
out.mkdir(exist_ok=False)
small = '--quick' in sys.argv
N = 24 if small else 100
CYCLES = 8 if small else 80
levels = [1,4] if small else [1,4,8,16]
groups = []
reader = str(uuid4())
probes = [str(uuid4()) for _ in range(max(levels))]
checks = {}
class Meter(sqlite3.Connection):
    def __init__(self,path,*a,**kw):
        self.scope = 'catalog' if Path(path).name=='catalog.sqlite3' else 'space'
        super().__init__(path,*a,**kw)
    def execute(self,sql,*a,**kw):
        watch = sql.upper().strip()=='BEGIN IMMEDIATE'
        if watch:
            t = clock()
            cpu = time.thread_time()
        try:
            return super().execute(sql,*a,**kw)
        except sqlite3.Error as e:
            errors.append(getattr(e,'sqlite_errorname','unknown'))
            raise
        finally:
            if watch:
                events.append((self.scope, (clock()-t)*1000, (time.thread_time()-cpu)*1000))
def connect(*a,**kw):
    return raw(*a,**dict(kw,factory=Meter))
def pct(times):
    vals=sorted(times)
    return {str(p):round(vals[math.ceil(len(vals)*p/100)-1],3) for p in [50,95,99,100]} if vals else {}
def write(name,obj):
    (out/name).write_text(json.dumps(obj,indent=2,ensure_ascii=False)+'\n')
def dump(name,fields,items):
    with (out/name).open('w') as f:
        w=csv.writer(f)
        w.writerow(fields.split())
        w.writerows(items)
def own(path,body):
    status,_,obj=ctx.fetch('/coforge/personal-spaces'+path, cookie=session,method='POST',
                           data=body,origin=ORIGIN,workspace='workspace-a',member='human-a')
    return status,obj
def post(path,body):
    s,r=own(path,body)
    assert s==200,(s,r)
    return r
def grant(g,member,role):
    return f'/{g}/members',dict(kind='app_agent',member=member,role=role)
def query(endpoint,g,token,suffix):
    return exchange(endpoint,APP_PREFIX+f'/spaces/{g}/entries'+suffix,token)
def draft(i,k,tag):
    g=groups[i]
    path=f'/{priv[i]}/publications/{notes[i][k]}'
    return path,dict(target=g,title=f'ORBIT batch{k:03} team{i}',body=f'Group{i} record{k:03} {tag} 北京项目 长城 交付时间周四。'+'合成资料，版本以组内发布为准。'*5)
def publish(i,k,tag):
    path,body=draft(i,k,tag)
    preview=post(path,body)
    obj=post(path,{**body,'confirmation':preview['confirmation']})
    assert obj['revision']==preview['revision']+1
    return obj['entry'],obj['revision'],body['body']
def seed():
    for i in range(4):
        priv.append(post('',dict(name=f'Private{i}'))['space'])
        g=post('',dict(name=f'Group{i}',kind='shared'))['space']
        groups.append(g)
        post(*grant(g,reader,'read'))
        notes.append([post(f'/{priv[i]}/entries',dict(request_id=str(uuid4()),title='SECRET_ONLY',
                     body=f'UNPUBLISHED {i} {k}'))['id'] for k in range(N+1)])
        for k in range(N):
            records[i,k]=publish(i,k,'initial')
        print('seeded',i,N,flush=True)
def valid(item,i):
    assert item['space']==groups[i] and item['provenance']==dict(space=groups[i],
        entry=item['id'],revision=1)
    assert item['id'] in stable[i] and 'UNPUBLISHED' not in str(item)
def control():
    # Positive control: another connection holds the catalog write reservation.
    events.clear()
    with contextlib.closing(raw(ctx.catalog.path)) as lock:
        lock.execute('BEGIN IMMEDIATE')
        with ThreadPoolExecutor(1) as ex:
            task=ex.submit(post,*grant(groups[0],probes[0],'read'))
            time.sleep(.100)
            lock.rollback()
            task.result()
    checks['hold_100ms']=events.copy()
    post(*grant(groups[0],probes[0],None))
    # Old confirmation must fail if the audience changes.
    path,body=draft(0,0,'never-visible')
    pv=post(path,body)
    post(*grant(groups[0],probes[0],'read'))
    status,res=own(path,{**body,'confirmation':pv['confirmation']})
    assert status==409 and 'Preview again' in res['error']
    checks['audience_change']=status
    post(*grant(groups[0],probes[0],None))
    assert query(ctx.endpoint,groups[0],ctx.app_token(reader),'/'+records[0,0][0])[1]['body']==records[0,0][2]
def size():
    return sum(x.stat().st_size for x in ctx.catalog.root.rglob('*') if x.is_file())
def run(mode,c):
    rows=[]
    token=ctx.app_token(reader)
    start_gate=threading.Barrier(c+1)
    def job(w):
        gen=random.Random(991+w)
        start_gate.wait()
        for b in range(w,CYCLES,c):
            i=0 if mode=='one' else b%4
            g=groups[i]
            # Each writer owns a separate published item. Stable search entries are never edited.
            actions=['search','read']*(2 if mode=='acl' else 8)
            actions += ['acl']*(8 if mode=='acl' else 1)
            if mode!='acl': actions+=['pub']
            gen.shuffle(actions)
            def req(op,fn,*args):
                t=clock()
                try:
                    status,obj=fn(*args)
                except (TimeoutError,OSError,ValueError) as e:
                    status,obj=0,{'error':type(e).__name__}
                rows.append((w,b,i,op,status,round(1000*(clock()-t),4),obj.get('error','')))
                return status,obj
            for op in actions:
                if op=='search':
                    s,r=req(op,query,ctx.endpoint,g,token,'?q=batch%03d'%gen.randrange(max(levels),N))
                    if s==200:
                        assert r['items']
                        for item in r['items']: valid(item,i)
                elif op=='read':
                    k=gen.randrange(max(levels),N)
                    eid,rev,text=records[i,k]
                    s,r=req(op,query,ctx.endpoint,g,token,'/'+eid)
                    if s==200:
                        valid(r,i)
                        assert r['body']==text and r['id']==eid
                elif op=='acl':
                    for name,role in [('grant','read'),('revoke',None)]:
                        path,data=grant(g,probes[w],role)
                        s,r=req(name,own,path,data)
                        if s==200: assert r==data
                else:
                    path,data=draft(i,w,f'{mode}-{c}-{b}')
                    s,p=req('preview',own,path,data)
                    if s!=200: continue
                    eid,rev,_=records[i,w]
                    assert p['revision']==rev
                    s,r=req('confirm',own,path,{**data,'confirmation':p['confirmation']})
                    if s==200:
                        assert (r['entry'],r['revision'])==(eid,rev+1)
                        records[i,w]=(eid,rev+1,data['body'])
                    if s==409: assert 'Preview again' in r['error']
    key=mode+'-'+str(c)
    events.clear()
    errors.clear()
    with ThreadPoolExecutor(c) as ex:
        tasks=[ex.submit(job,w) for w in range(c)]
        t=clock()
        cpu=time.process_time()
        start_gate.wait()
        for f in tasks: f.result()
        dt=clock()-t
        used=time.process_time()-cpu
    summary=dict(case=key,n=len(rows),seconds=round(dt,4),req_s=round(len(rows)/dt,2),
        ok_s=round(sum(row[4]==200 for row in rows)/dt,2),cpu_cores=round(used/dt,3),
        peak_KiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,bytes=size(),
        status=dict(collections.Counter(x[4] for x in rows)),sqlite=dict(collections.Counter(errors)))
    for op in ['all','search','read','preview','confirm','grant','revoke']:
        sample=[r[5] for r in rows if op in ('all',r[3])]
        if sample: summary[op]={'n':len(sample),**pct(sample)}
    for db in ['catalog','space']:
        sample=[e[1] for e in events if e[0]==db]
        summary[db]={'n':len(sample),'over1ms':sum(v>=1 for v in sample),**pct(sample)}
    dump(key+'.csv','worker cycle group operation http ms error',rows)
    dump(key+'-locks.csv','db wall_ms thread_cpu_ms',events)
    write(key+'.json',summary)
    print(key,summary['status'],summary['req_s'],summary['all'],summary['catalog'],flush=True)
    # Recheck the last committed versions and grants after each concurrent wave.
    verify(ctx.endpoint,False)
    return summary
def verify(endpoint,full):
    token=ctx.app_token(reader)
    status,listing=exchange(endpoint,APP_PREFIX+'/spaces',token)
    assert status==200 and {x['id'] for x in listing['items']}==set(groups),status
    for i,g in enumerate(groups):
        for k in range(N if full else max(levels)):
            eid,rev,text=records[i,k]
            status,item=query(endpoint,g,token,'/'+eid)
            assert status==200 and item['provenance']==dict(space=g,entry=eid,revision=rev)
            assert item['body']==text
        assert query(endpoint,g,token,'?q=UNPUBLISHED')[1]['items']==[]
        assert query(endpoint,g,token,'/'+records[(i+1)%4,0][0])[0]==404
        assert query(endpoint,priv[i],token,'/'+notes[i][-1])[0] in (403,404)
        for m in probes:
            assert query(endpoint,g,ctx.app_token(m),'/'+records[i,0][0])[0] in (403,404)
    assert exchange(endpoint,APP_PREFIX+'/spaces',ctx.app_token(probes[0]))[1]['items']==[]
def main():
    global ctx,session,priv,notes,records,stable
    assert __debug__
    write('env.json',dict(python=platform.python_version(),sqlite=sqlite3.sqlite_version,
          affinity=sorted(os.sched_getaffinity(0)),groups=4,entries=N,cycles=CYCLES,levels=levels))
    ctx=BrowserLoginSmoke()
    ctx.setUp()
    priv,notes,records=[],[],{}
    try:
        flow,path=ctx.begin()
        status,head,_=ctx.fetch(path,cookie=flow)
        assert status==303
        session=head['Set-Cookie'].split(';',1)[0]
        seed()
        stable=[{records[i,k][0] for k in range(max(levels),N)} for i in range(4)]
        control()
        verify(ctx.endpoint,False)
        stats=[run(m,c) for c in levels for m in ['one','four','acl']]
        write('results.json',stats)
        recover()
        write('checks.json',checks)
    finally:
        ctx.doCleanups()
def recover():
    from hashlib import sha256
    def digest(path):
        return sha256(path.read_bytes()).hexdigest()
    root=ctx.catalog.root
    dbs=sorted(p.relative_to(root) for p in root.rglob('*.sqlite3'))
    assert len(dbs)==9
    # No other writers in this synthetic process. Open connections keep live WAL files.
    with tempfile.TemporaryDirectory() as d, contextlib.ExitStack() as stack:
        dest=Path(d)/'snapshot'
        restored=Path(d)/'new'/'scoped'
        conns={p:stack.enter_context(contextlib.closing(raw(root/p))) for p in dbs}
        for db in conns.values():
            assert db.execute('pragma journal_mode').fetchone()[0]=='wal'
        for i,g in enumerate(groups):
            records[i,0]=publish(i,0,'last-wal-commit')
            post(*grant(g,probes[0],'read'))
            post(*grant(g,probes[0],None))
        checkpoint=sum(p.stat().st_size for p in root.rglob('*-wal'))
        assert checkpoint>0
        start=clock()
        for p,db in conns.items():
            (dest/p).parent.mkdir(parents=True,exist_ok=True)
            with contextlib.closing(raw(dest/p)) as target:
                db.backup(target)
        sums={p:digest(dest/p) for p in dbs}
        copy=clock()
        shutil.copytree(dest,restored)
        for p in dbs:
            assert sums[p]==digest(restored/p)
            with contextlib.closing(raw(restored/p)) as db:
                assert db.execute('pragma integrity_check').fetchall()==[('ok',)]
                assert not db.execute('pragma foreign_key_check').fetchall()
                for tbl in ('publications','entries','browser_app_readers'):
                    if db.execute('select 1 from sqlite_master where name=?',(tbl,)).fetchone():
                        sql='select * from '+tbl+' order by rowid'
                        assert db.execute(sql).fetchall()==conns[p].execute(sql).fetchall()
        catalog=SpaceCatalog(restored.parent,coforge=ctx.catalog.coforge)
        with scoped_server(catalog,login.manifest(ORIGIN)) as ep:
            ready=clock()
            verify(ep,True)
            end=clock()
        checks['recovery']=dict(database_files=len(dbs),wal_bytes=checkpoint,backup_bytes=sum((dest/p).stat().st_size for p in dbs),
            backup_s=copy-start,restore_check_start_s=ready-copy,verify_http_s=end-ready,
            body_revision_provenance=4*N,private_rows=4*(N+1),denied_reader_pairs=4*len(probes),
            latest_group_versions=[records[i,0][1] for i in range(4)],integrity='ok',foreign_keys='ok')
        print(checks,flush=True)
if __name__=='__main__':
    with patch.object(sqlite3,'connect',connect):
        main()
