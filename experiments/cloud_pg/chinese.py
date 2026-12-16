"""Offline Chinese equality probe. No hosted route or production index is changed."""
import json
from math import log
from urllib.parse import parse_qs, urlencode
from unittest.mock import patch

from followup import b, fixture, pg, serve

TOPICS = """差旅报销 财务 票据核销 蓝鲸
采购付款 供应 预付审批 青松
会议纪要 行政 会议归档 晨曦
项目验收 交付 验收清册 银杏
发票开具 税务 开票复核 溪谷
预算变更 成本 调整凭证 白鹭
合同续签 法务 合同预警 海棠
设备领用 仓储 资产领用 雪豹
人员入职 人事 岗前登记 北辰
请假申请 考勤 休假备案 星河
产品发布 研发 上线窗口 木棉
客户回访 销售 拜访计划 榕树
网络维护 运维 停机通知 远帆
数据归档 平台 留存清单 夏至
员工培训 学习 课程考核 山茶
月度盘点 库存 损益统计 橙花
售后退款 客服 退款核算 海星
质量复盘 测试 问题整改 云杉
品牌推广 市场 投放策略 飞鸟
办公搬迁 后勤 园区规划 绿洲"""


def corpus():
    docs,labels = [],[]
    for i,line in enumerate(TOPICS.splitlines()):
        topic,dept,tag,short = line.split()
        code = f"方案{i:02}"
        base = len(docs)
        docs.extend([
            ("现行流程", f"{topic} {topic} {topic} 请依照下列流程执行。{dept} {code}", []),
            ("附录", f"{topic} 原索引移至现行流程，以下仅记载旧版编号及归档日期。{code}", []),
            ("专用底稿", "仅供归档，按分类检索。", [tag,short]),
            (dept+"值班表", "本周值班安排与联系人。", []),
            ("近似事项", f"{topic[:3]}表与{topic[1:]}单，仅作示例。", []),
        ])
        # Predetermined relevance by intent, independent of search result order.
        # For a bare topic the current process is authoritative, not its old cross-reference.
        for family,query,ids in [
            ("current",topic,[0]),("two_terms",topic+" 流程",[0]),
            ("relaxed",topic+"怎么处理",[0]),("appendix",topic+" 附录",[1]),
            ("tag",tag,[2]),("short_tag",short,[2]),("short_text",dept,[0,3]),
            ("mixed",topic+" "+dept,[0]),("multi",code,[0,1]),
        ]:
            labels.append(dict(family=family,q=query,gold=[base+k for k in ids]))
    for q in ["冰川测绘","未提及","滇池","预算_更改","退款%核验","项目!终止"]:
        labels.append(dict(family="absent",q=q,gold=[]))
    return docs,labels


def rank(db,space,query,bm25=True):
    # Read the synthetic published group only, in one snapshot. Compute phrase statistics
    # over ALL documents in that group, never the already-paginated results.
    args = parse_qs(query,max_num_fields=3)
    q = args["q"][0]
    limit,offset = int(args["limit"][0]),int(args["offset"][0])
    exact = pg.keyword_terms(q)
    loose = [x for x in pg.keyword_terms(q,True) if len(x)>=3]
    def matches(terms,op,empty):
        t = "(lower(p.title) LIKE %s ESCAPE '!' OR lower(p.body) LIKE %s ESCAPE '!' OR lower(coalesce(t.labels,'')) LIKE %s ESCAPE '!')"
        return op.join([t]*len(terms)) or empty,[pg.match(w) for w in terms for _ in range(3)]
    strict,a = matches(exact," AND ","true")
    relaxed,c = matches(loose," OR ","false")
    terms = sorted({w.lower() for w in exact+loose if len(w)>=3})
    frequencies,params = [],[]
    for i,word in enumerate(terms):
        condition,values = matches([word]," AND ","false")
        frequencies.append(f", count(*) FILTER (WHERE {condition}) AS df{i}")
        params.extend(values)
    # This aggregate can still scan the entire authorized group. Only matching texts
    # leave the backend. No cached DF or row count is shared between groups.
    docs = db.execute(f"""WITH stats AS (
        SELECT count(*) AS n,
        avg(greatest(length(p.title)-2,0)+greatest(length(p.body)-2,0)
            +greatest(length(coalesce(t.labels,''))-2,0)) AS avg_length
        {''.join(frequencies)}
        FROM posts p LEFT JOIN public_labels t USING(space,id) WHERE p.space=%s)
        SELECT p.id,p.title,p.body,p.revision,p.updated,coalesce(t.labels,'') AS labels,
        ({strict}) AS exact,stats.*
        FROM posts p LEFT JOIN public_labels t USING(space,id) CROSS JOIN stats
        WHERE p.space=%s AND (({strict}) OR ({relaxed}))""",
        [*params,space,*a,space,*a,*c]).fetchall()
    if not docs:
        return [],None
    def freq(text,word):
        return sum(1 for i in range(len(text)-len(word)+1) if text.startswith(word,i))
    lengths,counts = {},{}
    for doc in docs:
        fields = [doc[k].lower() for k in ("title","body","labels")]
        key = doc["id"]
        lengths[key] = sum(max(0,len(f)-2) for f in fields)
        counts[key] = {w:sum(weight*freq(f,w) for weight,f in zip((5,1,2),fields)) for w in terms}
    n = docs[0]["n"]
    avg = float(docs[0]["avg_length"]) or 1
    df = {w:docs[0][f"df{i}"] for i,w in enumerate(terms)}
    def score(doc):
        key = doc["id"]
        total = 0
        for part in (exact if doc["exact"] else loose):
            if not bm25 or len(part)<3:
                continue
            w = part.lower()
            weight = log((n-df[w]+.5)/(df[w]+.5))
            f = counts[key][w]
            total += (weight if weight>0 else 1e-6)*2.2*f/(f+1.2*(.25+.75*lengths[key]/avg))
        return doc["exact"],q.lower() in doc["title"].lower(),total,doc["updated"]
    hits = sorted(docs,key=score,reverse=True)
    page = [dict(id=d["id"],title=d["title"],excerpt=d["body"][:350],revision=d["revision"])
            for d in hits[offset:offset+limit]]
    return page,offset+limit if len(hits)>offset+limit else None


def collect(labels):
    token = b.ctx.app_token(b.reader)
    lookup = {b.records[0,k][0]:k for k in range(b.N)}
    result = []
    for case in labels:
        ids = []
        for page in range(34):
            suffix = "?"+urlencode(dict(q=case["q"],limit=3,offset=page*3))
            status,data = b.query(b.ctx.endpoint,b.groups[0],token,suffix)
            assert status==200
            for row in data["items"]:
                assert row["provenance"]==dict(entry=row["id"],revision=1,space=b.groups[0])
                ids.append(lookup[row["id"]])
            if data["next_offset"] is None:
                break
            assert data["next_offset"]==len(ids)
        assert data["next_offset"] is None and len(ids)==len(set(ids))
        result.append(ids)
    return result


def main():
    import sys
    if "--natural" in sys.argv:
        from natural import cases
        docs,labels = cases()
    else:
        docs,labels = corpus()
    assert len(docs)==100
    store = b.ctx.catalog.store(b.groups[0])
    # Replace only synthetic fixture content while offline. No browser tag-writing API assumed.
    with store.connect(write=True) as db:
        for k,(title,body,tags) in enumerate(docs):
            eid = b.records[0,k][0]
            db.execute("UPDATE entries SET title=?,body=?,tags=?,updated_at=? WHERE id=?",
                       (title,body,json.dumps(tags),f"2080-01-01T00:{k//60:02}:{k%60:02}Z",eid))
            store.index(db,eid,title,body,tags)
    result = dict(docs=docs,labels=labels,sqlite=collect(labels))
    with pg.isolated() as (factory,_,__),factory("postgres") as pool:
        pool.wait()
        with pool.connection() as db:
            pg.migrate(b.ctx.catalog,db)
            db.execute("""CREATE TABLE public_labels(
                space text,id text,labels text NOT NULL,PRIMARY KEY(space,id),
                FOREIGN KEY(space,id) REFERENCES posts(space,id) ON DELETE CASCADE)""")
            with store.connect() as src:
                fields = [(b.groups[0],r["id"]," ".join(json.loads(r["tags"]))) for r in src.execute("SELECT * FROM entries")]
            with db.cursor() as cur:
                cur.executemany("INSERT INTO public_labels VALUES(%s,%s,%s)",fields)
            assert db.execute("SELECT count(*) AS n FROM public_labels").fetchone()["n"]==100
            assert db.execute("SELECT labels FROM public_labels WHERE labels<>''").fetchall()
            for k,doc in enumerate(docs):
                row = db.execute("""SELECT title,body,labels FROM posts JOIN public_labels USING(space,id)
                                    WHERE space=%s AND id=%s""",(b.groups[0],b.records[0,k][0])).fetchone()
                assert tuple(row.values())==(doc[0],doc[1]," ".join(doc[2]))
        with serve(pool):
            result["pg107"] = collect(labels)
            with patch.object(pg,"search",lambda *args:rank(*args,bm25=False)):
                result["tags"] = collect(labels)
            with patch.object(pg,"search",rank):
                result["bm25"] = collect(labels)
    b.write("ranking.json",result)


if __name__=="__main__":
    with fixture():
        main()
