"""Recompute task 108 statistics without PostgreSQL, MARS or any network calls."""
import csv
import json
import math
from pathlib import Path
import statistics
import sys


root = Path(sys.argv[1])
arms = ("sql1","pg1","pg2","sql2")


def read(name):
    return json.loads((root/name).read_text())


def pct(values):
    return round(sorted(values)[math.ceil(len(values)*.99)-1],3)


def analyze(path,ms,hz):
    with path.open() as f:
        rows = list(csv.DictReader(f))
    planned = []
    for i in range(80):
        planned += [(50*i,"preview",i),(50*i+ms,"confirm",i)]
    for i in range(16+(ms//250 if ms>=1000 else 0)):
        planned.append((250*i+30,"acl" if hz and i%(4//hz)==0 else "read",i))
    assert sorted(planned)==[(int(x["planned_ms"]),x["op"],int(x["index"])) for x in rows]
    roster,prior = set(),{}
    churn,mismatches,rejected = 0,[],[]
    for at,op,k in sorted(planned):
        if op=="acl":
            roster.symmetric_difference_update({churn%4})
            churn += 1
        if op=="preview":
            prior[k] = set(roster)
        if op=="confirm" and prior[k]!=roster:
            rejected.append(k)
    for x in rows:
        assert x["status"]=="200" or (x["status"]=="409" and x["op"]=="confirm")
        if x["op"]=="confirm" and ((x["status"]=="409")!=(int(x["index"]) in rejected)):
            mismatches.append(int(x["index"]))
    confirm = [x for x in rows if x["op"]=="confirm"]
    assert len(confirm)==80
    service = [float(x["finish_ms"])-float(x["start_ms"]) for x in rows]
    deadline = [float(x["finish_ms"])-int(x["planned_ms"]) for x in rows]
    lag = [float(x["start_ms"])-int(x["planned_ms"]) for x in rows]
    ok = sum(x["status"]=="200" for x in confirm)
    return [len(rows),ok,80-ok,len(rejected),len(mismatches),pct(service),pct(deadline),
            pct([float(x["finish_ms"])-int(x["planned_ms"]) for x in confirm]),pct(lag)]


def compare():
    seed = read("sql1/env.json")["seed"]
    baseline = read("sql1/deterministic.json")
    assert [x["status"] for x in baseline]==[200,409,409,409,200,200,200,200]
    print("arm delay_ms hz calls published reconfirm scheduled409 deviations serviceP99 scheduledP99 confirmP99 startLagP99")
    total = 0
    for folder,delays in [("",(60,360)),("long/",(1500,2000))]:
        for d in delays:
            for hz in (0,1,4):
                for name in arms:
                    arm = folder+name
                    assert read(arm+"/env.json")["seed"]==seed
                    assert read(arm+"/deterministic.json")==baseline
                    assert read(arm+"/verified.json")==dict(checked_after_each=80,verified_final=400)
                    metrics = analyze(root/arm/f"load-{d}-{hz}.csv",d,hz)
                    print(name,d,hz,*metrics)
                    total += metrics[0]
    print("Total timed calls",total)
    for name in ["zh","natural"]:
        assert read(name+"/env.json")["seed"]==seed
        data = read(name+"/ranking.json")
        labels = data["labels"]
        assert len(data["docs"])==100 and len(labels)==(186 if name=="zh" else 32)
        assert len({t["q"] for t in labels})==len(labels)
        print(name,"method family N hit1 recall@5 MRR same_set same_order")
        for variant in ("sqlite","pg107","tags","bm25"):
            assert len(data[variant])==len(labels)
            for family in ["all"]+sorted(set(t["family"] for t in labels)):
                group = [(set(t["gold"]),r,s) for t,r,s in zip(labels,data[variant],data["sqlite"])
                         if family=="all" or t["family"]==family]
                assert all(len(r)==len(set(r)) and set(r)<=set(range(100)) for _,r,_ in group)
                pos = [(g,r) for g,r,_ in group if g]
                if not pos:
                    print(variant,family,"empty",sum(not r for _,r,_ in group),"/",len(group))
                    continue
                print(variant,family,len(pos),sum(bool(g.intersection(r[:1])) for g,r in pos),
                      round(statistics.mean(len(g.intersection(r[:5]))/len(g) for g,r in pos),4),
                      round(statistics.mean(next((1/i for i,x in enumerate(r,1) if x in g),0) for g,r in pos),4),
                      sum(set(r)==set(s) for _,r,s in group),sum(r==s for _,r,s in group))
    h = read("history/migration.json")
    assert read("history/env.json")["seed"]==seed
    assert h["sqlite_reads"]==h["imported_reads"]==299 and h["restored_reads"]==298
    assert h["migration"]["counts"]==dict(spaces=8,readers=4,originals=404,posts=399)
    assert len(h["negative"])==7 and set(h["negative"].values())=={"rejected"}
    assert h["create_receipts"]==404 and h["post_revision"]==5 and h["restored_tombstones"]==3
    for key in ("readers","spaces","originals","create_receipts"):
        assert h["initial_hashes"][key]==h["restored_hashes"][key]
    print("Verified",seed)


if __name__=="__main__":
    assert __debug__
    compare()
