"""Measure fixture-only search overhead on the exact same 11 published conclusions."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from pathlib import Path
from time import perf_counter as now
import json, math, sys, threading
from uuid import uuid4
from hosted_search_smoke import HostedSearch, exchange, APP_PREFIX
from coforge_login_smoke import BrowserLoginSmoke
out=Path(sys.argv[1])
out.mkdir(exist_ok=False)
h=HostedSearch()
ctx=BrowserLoginSmoke()
try:
    from unittest.mock import patch
    # HostedSearch creates the signed model fixture. Keep its client handle for token reuse.
    with patch('coforge_login_smoke.BrowserLoginSmoke',return_value=ctx):
        h.setUp()
    for i in range(10):
        note=h.owner(f'/{h.source}/entries',dict(request_id=str(uuid4()),
          title='Private',body='Private '+str(i)))['id']
        h.publish(h.a,note,f'北京项目 长城 交付 {i}' if i<2 else f'北京项目 交付 {i}')
    h.publish(h.a,h.note,'北京项目 长城 审批')
    token=ctx.app_token(h.agent)
    def one():
        start=now()
        status,result=exchange(ctx.endpoint,APP_PREFIX+'/spaces'+h.path(h.a),token)
        ms=round(1000*(now()-start),3)
        assert status==200 and result['items']
        assert all(r['provenance']['space']==h.a and r['provenance']['revision']==1 for r in result['items'])
        if result.get('mode')=='ces': assert len(result['signal_counts'])==6 and all(result['signal_counts'].values())
        return result.get('fallback') or result.get('mode','keyword'),ms
    def batch(c,n):
        gate=threading.Barrier(c)
        prior=len(h.model.calls)
        def worker():
            gate.wait()
            return [one() for _ in range(n//c)]
        with ThreadPoolExecutor(c) as pool:
            futures=[pool.submit(worker) for _ in range(c)]
            rows=[x for f in futures for x in f.result()]
        calls=h.model.calls[prior:]
        return dict(rows=rows,modes=dict(Counter(x[0] for x in rows)),
             embeddings=sum('input' in x for x in calls),chat=sum('messages' in x for x in calls),
             by_mode_ms={mode:{str(p):vals[math.ceil(p*len(vals)/100)-1] for p in (50,95,99)}
                  for mode in set(x[0] for x in rows) for vals in [sorted(t for m,t in rows if m==mode)]})
    del h.catalog.group_search[h.a]
    one()
    data={'keyword':batch(1,80)}
    h.catalog.group_search[h.a]=h.group
    start=now()
    for _ in range(11): h.group.tick()
    data['index_and_tick_ms']=round((now()-start)*1000,3)
    data['tick_fixture_calls']=len(h.model.calls)
    assert one()[0]=='ces'
    data['mock1']=batch(1,80)
    data['mock4']=batch(4,80)
    (out/'model.json').write_text(json.dumps(data,indent=2)+'\n')
    print({k:{a:b for a,b in v.items() if a!='rows'} if isinstance(v,dict) else v for k,v in data.items()})
finally:
    h.doCleanups()
