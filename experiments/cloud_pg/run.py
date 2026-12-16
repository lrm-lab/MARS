"""Paired cloud experiment. Run in a fresh process for each arm, from the repo root."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import sys
from urllib.parse import urlencode
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
import bench as b  # original #91 workload reads argv[1] (new output directory), --quick

assert __debug__
assert hashlib.sha256(Path(b.__file__).read_bytes()).hexdigest() == "830ca8177cdda2e606e85656dac99bb60f7b75d6df71766743436b461ec533b2"


def snapshot(root, dest):
    # Only called with the synthetic requester stopped. Back up WAL-aware, not file copies.
    for path in sorted(root.rglob("*.sqlite3")):
        target = dest / path.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(b.raw(path)) as db, contextlib.closing(b.raw(target)) as copy:
            db.backup(copy)
            assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert not copy.execute("PRAGMA foreign_key_check").fetchall()


def seed(fixture):
    b.notes, b.priv, b.records = [], [], {}
    data = fixture / "seed.json"
    if not data.exists():
        b.seed()
        snapshot(b.ctx.catalog.root, fixture / "db")
        data.write_text(json.dumps(dict(reader=b.reader, probes=b.probes, groups=b.groups, priv=b.priv,
                                        notes=b.notes, count=b.N,
                                        records=[[i,k,*r] for (i,k),r in b.records.items()])))
    else:
        state = json.loads(data.read_text())
        assert state["count"] == b.N
        for field in ("reader","probes","groups","priv","notes"):
            setattr(b, field, state[field])
        b.records = {(i,k): (entry, rev, text) for i,k,entry,rev,text in state["records"]}
        shutil.copytree(fixture / "db", b.ctx.catalog.root, dirs_exist_ok=True)
    b.stable = [{b.records[i,k][0] for k in range(max(b.levels), b.N)} for i in range(4)]
    return hashlib.sha256(data.read_bytes()).hexdigest()


def controls():
    g = b.groups[0]
    reader = b.ctx.app_token(b.reader)
    member = b.probes[0]
    token = b.ctx.app_token(member)
    path,body = b.draft(0,0,"not-committed")
    old = b.post(path,body)
    b.post(*b.grant(g,member,"read"))
    assert b.own(path,{**body,"confirmation":old["confirmation"]})[0] == 409
    url = "/" + b.records[0,0][0]
    assert b.query(b.ctx.endpoint,g,token,url)[0] == 200
    assert b.query(b.ctx.endpoint,b.groups[1],token,"?q=batch000")[0] in (403,404)
    b.post(*b.grant(g,member,None))
    assert b.query(b.ctx.endpoint,g,token,url)[0] in (403,404)
    assert b.query(b.ctx.endpoint,g,b.ctx.app_token(b.reader,"other"),url)[0] in (403,404)
    first = b.query(b.ctx.endpoint,g,reader,url)[1]
    assert first["body"] == b.records[0,0][2]
    path,body = b.draft(0,0,"signed-retry")
    submit = {**body,"confirmation":b.post(path,body)["confirmation"]}
    result = b.post(path,submit)
    assert result == b.post(path,submit)
    assert result["entry"] == first["id"] and result["revision"] == first["provenance"]["revision"] + 1
    b.records[0,0] = (result["entry"],result["revision"],body["body"])
    assert b.query(b.ctx.endpoint,g,reader,url+"?revision=1")[0] == 409
    current = b.query(b.ctx.endpoint,g,reader,url+"?revision=2")[1]
    assert current["citation"]["url"].endswith(url+"?revision=2")
    return dict(audience_change=409, stale_reference=409, replay_same_revision=True,
                other_workspace_denied=True, other_group_denied=True, independent_revoke=True)


def language():
    # Replace only synthetic test rows, after timing. Vary phrase frequency to probe ranking.
    texts = [
        "北京项目 长城交付时间周四", "北京项目 北京项目 长城 长城 交付时间周五",
        "上海项目 长城交付周五", "北京项目 长城周四", "上海项目 发布复盘",
        "华东交付 网络验收 复盘", "项目复盘 网络验收 网络验收", "预算变更 周报",
        "会议纪要 预算变更", "预算变更 预算变更 发票", "内部 验收通过", "长城项目周报",
    ]
    g = b.groups[0]
    token = b.ctx.app_token(b.reader)
    for k,text in enumerate(texts):
        path,body = b.draft(0,k,"")
        body.update(title=f"对照{k}",body=text)
        result = b.post(path,{**body,"confirmation":b.post(path,body)["confirmation"]})
        assert result["entry"] == b.records[0,k][0]
        b.records[0,k] = result["entry"],result["revision"],text
    cases = {}
    index = {b.records[0,k][0]:k for k in range(b.N)}
    for q in ("周报","网络验收","预算变更","上海项目","北京项目 长城","长城 交付","长城交付时间",
              "部署窗口","北京项目何时交付","复盘 网络验收","长城项目周报","会议纪要","验收通过","预算变更 发票"):
        offsets = [0]
        ids = []
        for _ in range(20):
            status,page = b.query(b.ctx.endpoint,g,token,"?"+urlencode(dict(q=q,limit=10,offset=offsets[-1])))
            assert status == 200
            ids.extend(index[r["id"]] for r in page["items"])
            if page["next_offset"] is None:
                break
            offsets.append(page["next_offset"])
        assert page["next_offset"] is None and len(ids)==len(set(ids))
        cases[q] = ids
    b.write("chinese.json",dict(texts=texts,queries=cases))


def measure(backend, seed_sha):
    b.write("env.json",dict(python=platform.python_version(),sqlite=sqlite3.sqlite_version,
            affinity=sorted(os.sched_getaffinity(0)),groups=4,entries=b.N,cycles=b.CYCLES,levels=b.levels,
            backend=backend,seed_sha256=seed_sha, models=False))
    b.checks.update(controls())
    b.verify(b.ctx.endpoint,False)
    stats = [b.run(mode,c) for c in b.levels for mode in ("one","four","acl")]
    b.write("results.json",stats)
    b.verify(b.ctx.endpoint,True)
    language()
    b.verify(b.ctx.endpoint,True)


def main():
    backend,fixture = sys.argv[2],Path(sys.argv[3])
    assert backend in ("sqlite","postgres")
    b.ctx = b.BrowserLoginSmoke()
    def start(*args, **kwargs):
        b.browser = kwargs["browser_login"]
        return b.scoped_server(*args, **kwargs)
    with patch.object(b.login, "scoped_server", start):
        b.ctx.setUp()
    try:
        flow,path = b.ctx.begin()
        status,head,_ = b.ctx.fetch(path,cookie=flow)
        assert status == 303
        b.session = head["Set-Cookie"].split(";",1)[0]
        sha = seed(fixture)
        if "--probes" in sys.argv:
            from probes import controlled
            b.checks.update(seed_sha256=sha)
            if backend == "sqlite":
                controlled(b,language)
                b.verify(b.ctx.endpoint,True)
            else:
                from candidate import trial
                with trial(b) as endpoint:
                    b.ctx.endpoint = endpoint
                    controlled(b,language,b.probe_pool)
        elif backend == "sqlite":
            with patch.object(sqlite3,"connect",b.connect):
                b.control()
                measure(backend,sha)
                b.recover()
        else:
            from candidate import trial
            with trial(b) as endpoint:
                b.ctx.endpoint = endpoint
                if "--rehearse" in sys.argv:
                    from uuid import uuid4
                    b.snapshot = snapshot
                    b.rollback_reader = str(uuid4())
                    b.checks.update(controls(),seed_sha256=sha)
                    b.post(*b.grant(b.groups[2],b.rollback_reader,"read"))
                    language()
                else:
                    measure(backend,sha)
        b.write("checks.json",b.checks)
    finally:
        b.ctx.doCleanups()


if __name__ == "__main__":
    main()
