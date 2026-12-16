"""Recompute the paired report from CSV, using only Python's standard library."""
from collections import Counter
import csv
import json
import math
from pathlib import Path
import sys

root = Path(sys.argv[1])
arms = ("sql1","pg1","pg2","sql2")
tags = [f"{m}-{c}" for c in (1,4,8,16) for m in ("one","four","acl")]


def load(arm, name):
    return json.loads((root/arm/(name+".json")).read_text())


def pct(times):
    a = sorted(times)
    return {str(p):round(a[math.ceil(len(a)*p/100)-1],3) for p in (50,95,99,100)} if a else {}


def rows(arm, tag):
    with (root/arm/(tag+".csv")).open() as f:
        return list(csv.DictReader(f))


def results():
    assert __debug__
    seed = load(arms[0],"env")["seed_sha256"]
    base = load("pg1","checks")["migration"]["hashes"]
    for arm in arms:
        env = load(arm,"env")
        assert env["seed_sha256"]==seed and not env["models"]
        assert env["affinity"]==load("sql1","env")["affinity"]
        checks = load(arm,"checks")
        assert checks["audience_change"]==checks["stale_reference"]==409
        assert all(checks[k] for k in ("other_workspace_denied","other_group_denied",
                                      "independent_revoke","replay_same_revision"))
        recovered = checks["recovery"]
        assert recovered["body_revision_provenance"]==400 and recovered["denied_reader_pairs"]==64
        if arm.startswith("pg"):
            assert checks["migration"]["hashes"]==base and checks["backends_used"]>1
            assert not checks["database_errors"] and checks["confirm_race"]==[200,409]
            assert checks["revoke_one_keep_other"] and checks["first_publish"]
        else:
            assert recovered["foreign_keys"]==recovered["integrity"]=="ok"
        stats = load(arm,"results")
        assert [s["case"] for s in stats]==tags
        counts = Counter()
        commits = 0
        for s in stats:
            key = s["case"]
            req,locks = rows(arm,key),rows(arm,key+"-locks")
            assert len(req)==s["n"] and Counter(x["http"] for x in req)==s["status"]
            assert not s["sqlite"]
            counts.update(s["status"])
            skipped = sum(x["operation"]=="preview" and x["http"]!="200" for x in req)
            plan = ([160,160,640,640,0,0] if key.startswith("acl") else [640,640,80,80,80,80-skipped])
            for r in req:
                assert r["http"] in ("200","0","503") or (r["operation"]=="confirm" and
                            r["http"]=="409" and "Preview again" in r["error"])
            for op,n in zip(("search","read","grant","revoke","preview","confirm"),plan):
                assert sum(x["operation"]==op for x in req)==n
            for op in ("all","search","read","preview","confirm","grant","revoke","catalog","space"):
                sample = ([float(x["wall_ms"]) for x in locks if x["db"]==op] if op in ("catalog","space")
                          else [float(x["ms"]) for x in req if op in ("all",x["operation"])])
                assert len(sample)==s.get(op,{}).get("n",0)
                assert all(s[op][k]==v for k,v in pct(sample).items())
            ok = sum(r["operation"]=="confirm" and r["http"]=="200" for r in req)
            commits += ok
            assert abs(s["ok_s"]-s["status"]["200"]/s["seconds"])<0.05
            print(arm,key,s["ok_s"],s["all"]["95"],s["all"]["99"],ok,s["status"])
        if arm.startswith("pg"):
            assert recovered["revisions"]==commits+14
        print(arm,"total",dict(counts),"confirmed",commits)

    sets = []
    for arm in ("p-sqlite","p-postgres"):
        assert load(arm,"checks")["seed_sha256"]==seed
        data = load(arm,"lookup")
        assert pct(data["microseconds"])==data["summary"] and len(data["microseconds"])==1000
        sets.append(load(arm,"chinese")["queries"])
    assert load("p-sqlite","checks")["chinese_hash"]==load("p-postgres","checks")["chinese_hash"]
    a,b = sets
    assert a.keys()==b.keys() and len(a)==14
    for q,x in a.items():
        print(q,"same set",set(x)==set(b[q]),"same rank",x==b[q],"first",x[:1],b[q][:1])
    assert load("re1","checks")["seed_sha256"]==seed
    rollback = load("re1","checks")["rollback"]
    assert rollback["history_verified"]==14 and rollback["new"]==1 and rollback["grants"]==5
    assert all(rollback[k] for k in ("fts","private_hashes","whole_group_hashes","acl_delta"))
    for tag in ("keyword","mock1","mock4"):
        case = load("model","model")[tag]
        assert len(case["rows"])==80 and Counter(x for x,_ in case["rows"])==case["modes"]
        for mode,summary in case["by_mode_ms"].items():
            actual = pct([ms for label,ms in case["rows"] if label==mode])
            assert all(actual[k]==v for k,v in summary.items())
    print("Verified",seed)


if __name__ == "__main__":
    results()
