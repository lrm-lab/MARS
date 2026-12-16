"""Disposable #91 HTTP slice only. Never receives a database URL or a live catalog."""
from contextlib import closing, contextmanager
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter, thread_time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from ledger.app_evidence import reference
from ledger.coforge_app import APP_PREFIX, manifest
from ledger.coforge_identity import InvalidAgentToken
from ledger.publications import canonical, PreviewChanged
from ledger.scoped import BROWSER_SPACES_ROUTE, ENTRY_ROUTE, RequestError, ScopedHandler
from ledger.store import keyword_terms, now, string

DDL = """
CREATE EXTENSION pg_trgm;
CREATE TABLE spaces (
    id text PRIMARY KEY, issuer text NOT NULL, workspace text NOT NULL,
    member text NOT NULL, name text NOT NULL, kind text NOT NULL CHECK(kind IN ('user','shared')),
    UNIQUE(issuer,workspace,member,name)
);
CREATE TABLE readers (
    space text REFERENCES spaces(id), member text NOT NULL, PRIMARY KEY(space,member)
);
CREATE INDEX readers_by_member ON readers(member,space);
CREATE TABLE originals (
    space text REFERENCES spaces(id), id text NOT NULL, stamp text NOT NULL,
    record jsonb NOT NULL, PRIMARY KEY(space,id)
);
CREATE TABLE posts (
    space text REFERENCES spaces(id), id text NOT NULL, binding text NOT NULL,
    revision bigint NOT NULL CHECK(revision>0), confirmation text NOT NULL,
    title text NOT NULL, body text NOT NULL, updated text NOT NULL,
    PRIMARY KEY(space,id), UNIQUE(space,binding)
);
CREATE INDEX post_title ON posts USING gin(lower(title) gin_trgm_ops);
CREATE INDEX post_body ON posts USING gin(lower(body) gin_trgm_ops);
CREATE TABLE previous (LIKE posts INCLUDING DEFAULTS, PRIMARY KEY(space,id,revision));
CREATE FUNCTION keep_post() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN INSERT INTO previous SELECT OLD.*; RETURN NEW; END $$;
CREATE TRIGGER archive BEFORE UPDATE ON posts FOR EACH ROW EXECUTE FUNCTION keep_post();
"""


@contextmanager
def isolated():
    # No TCP, no shared socket directory and no external service settings.
    if any(k in os.environ for k in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGUSER")):
        raise RuntimeError("Run in a clean PostgreSQL client environment")
    with TemporaryDirectory(prefix="mars107-", dir="/tmp") as tmp:
        root = Path(tmp)
        data = root / "data"
        env = {k:v for k,v in os.environ.items() if not k.startswith("PG")}
        env.update(PGHOST=tmp, PGPORT="5432", PGDATABASE="postgres")
        def run(*cmd):
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, env=env)
        run("initdb","-D",str(data),"--auth-local=peer","--auth-host=reject",
            "--locale=C.UTF-8","--encoding=UTF8")
        with (data / "postgresql.conf").open("a") as config:
            config.write(f"\nlisten_addresses=''\nunix_socket_directories='{tmp}'\n")
        ctl = ("pg_ctl","-D",str(data),"-w")
        run(*ctl,"-l",str(root / "postgres.log"),"start")
        try:
            def pool(name):
                return ConnectionPool(f"host={tmp} port=5432 dbname={name}", min_size=16, max_size=16,
                                      kwargs={"row_factory":dict_row}, open=False, timeout=5)
            yield pool,run,root
        finally:
            run(*ctl,"stop","-m","fast")


def digest_rows(rows):
    return sha256(canonical(sorted(rows,key=canonical))).hexdigest()


def hashes(db):
    return {table:digest_rows(db.execute("SELECT * FROM "+table).fetchall())
            for table in ("spaces","readers","originals","posts")}


def migrate(catalog, db):
    # Only the closed-world benchmark fixture is supported. Do not widen grants.
    db.execute(DDL)
    with closing(catalog.connect()) as src:
        for table in ("credentials","browser_space_members","browser_space_agents","coforge_spaces"):
            assert not src.execute("SELECT 1 FROM "+table).fetchone()
        spaces = [dict(r) for r in src.execute("""SELECT s.id,p.issuer,p.workspace,p.member,p.name,s.kind
            FROM browser_personal_spaces p JOIN spaces s ON s.id=p.space AND s.workspace=p.workspace""")]
        readers = [dict(r) for r in src.execute("SELECT * FROM browser_app_readers")]
        assert len(spaces) == src.execute("SELECT count(*) FROM spaces").fetchone()[0] == 8
    originals,posts = [],[]
    for space in spaces:
        sid = space["id"]
        with catalog.store(sid).connect() as src:
            src.execute("BEGIN")
            assert not src.execute("SELECT 1 FROM links").fetchone()
            for row in src.execute("SELECT * FROM entries"):
                assert row["collection"] == "memories" and row["space"] == "default"
                if space["kind"] == "user":
                    originals.append(dict(space=sid,id=row["id"],record=dict(row),
                                          stamp=sha256(canonical(dict(row))).hexdigest()))
                else:
                    pub = src.execute("SELECT * FROM publications WHERE entry=?", (row["id"],)).fetchone()
                    assert pub is not None
                    posts.append(dict(space=sid,id=row["id"],binding=pub["binding"],revision=pub["revision"],
                                      confirmation=pub["confirmation"],title=row["title"],body=row["body"],
                                      updated=row["updated_at"]))
    rows = dict(spaces=spaces, readers=readers, originals=originals, posts=posts)
    with db.cursor() as cur:
        for table, data in rows.items():
            fields = list(data[0])
            stmt = "INSERT INTO "+table+" ("+",".join(fields)+") VALUES ("+",".join(["%s"]*len(fields))+")"
            cur.executemany(stmt, [[json.dumps(r[k]) if k=="record" else r[k] for k in fields] for r in data])
    expected = {k:digest_rows(v) for k,v in rows.items()}
    assert hashes(db)==expected
    db.execute("ANALYZE")
    return dict(counts={k:len(v) for k,v in rows.items()}, hashes=expected)


def match(term):
    # Literal LIKE, including for short Chinese terms. pg_trgm supports the longer patterns.
    t = term.lower().replace("!", "!!").replace("%","!%").replace("_","!_")
    return "%"+t+"%"


def search(db, space, query):
    args = parse_qs(query, max_num_fields=3)
    if args.keys()-{"q","limit","offset"} or any(len(v)!=1 for v in args.values()):
        raise ValueError()
    text = string(args.get("q",[""])[0],"search",400)
    limit = max(1,min(200,int(args.get("limit",[20])[0])))
    offset = max(0,int(args.get("offset",[0])[0]))
    strict, relaxed = keyword_terms(text),[t for t in keyword_terms(text,True) if len(t)>=3]
    def condition(words, join, blank):
        test = "(lower(title) LIKE %s ESCAPE '!' OR lower(body) LIKE %s ESCAPE '!')"
        return join.join([test]*len(words)) or blank, [match(w) for w in words for _ in range(2)]
    exact,a = condition(strict," AND ","true")
    loose,b = condition(relaxed," OR ","false")
    rows = db.execute(f"""SELECT id,title,left(body,350) AS excerpt,revision
        FROM posts WHERE space=%s AND (({exact}) OR ({loose}))
        ORDER BY ({exact}) DESC, (strpos(lower(title),lower(%s))>0) DESC, updated DESC,id
        LIMIT %s OFFSET %s""", [space,*a,*b,*a,text,limit+1,offset]).fetchall()
    return rows[:limit],offset+limit if len(rows)>limit else None


class Handler(ScopedHandler):
    """Only implement the fixture's routes. No fallback to a SQLite data path."""
    def respond(self):
        url = urlsplit(self.path)
        try:
            with self.pool.connection() as db:
                self.sessions.add(db.info.backend_pid)
                if self.command == "POST" and (route:=BROWSER_SPACES_ROUTE.fullmatch(url.path)) and not url.query:
                    result = self.write(db,*route.groups())
                elif self.command == "GET" and url.path.startswith(APP_PREFIX+"/"):
                    result = self.read(db,url.path[len(APP_PREFIX):],url.query)
                else:
                    raise KeyError()
        except InvalidAgentToken:
            raise RequestError(401,"Invalid Agent") from None
        except (psycopg.Error,TimeoutError) as exc:
            self.failures.append(type(exc).__name__)
            raise RequestError(503,"Database unavailable") from None
        self.result(200,result)

    def owner(self, db, space, identity, kind, lock=False):
        start,cpu = perf_counter(), thread_time()
        row = db.execute("""SELECT name FROM spaces WHERE id=%s AND issuer=%s AND workspace=%s
            AND member=%s AND kind=%s""" + (" FOR UPDATE" if lock else ""),
                         (space,*identity,kind)).fetchone()
        if lock:
            self.events.append(("space",(perf_counter()-start)*1000,(thread_time()-cpu)*1000))
        if not row:
            raise KeyError(space)
        return row["name"]

    def write(self, db, space, resource, child):
        login = self.server.browser_login
        if self.headers.get("Origin") != login.origin:
            raise RequestError(403,"Wrong origin")
        profile = login.current(self.headers.get("Cookie",""))
        owner = (login.verifier.issuer,profile["workspace_id"],profile["sub"])
        if (self.headers.get("X-MARS-Workspace"),self.headers.get("X-MARS-Member")) != owner[1:]:
            raise RequestError(412,"Account changed")
        data = self.read_memory()
        if resource=="members" and child is None:
            self.owner(db,space,owner,"shared",True)
            if set(data)!={"kind","member","role"} or data["kind"]!="app_agent" or data["role"] not in ("read",None):
                raise ValueError()
            member = string(data["member"],"member",200,True)
            if data["role"]:
                db.execute("INSERT INTO readers VALUES(%s,%s) ON CONFLICT DO NOTHING",(space,member))
            else:
                db.execute("DELETE FROM readers WHERE space=%s AND member=%s",(space,member))
            return dict(member=member,kind="app_agent",role=data["role"])
        if resource!="publications" or not child:
            raise KeyError()
        if set(data)-{"target","title","body","confirmation"}:
            raise ValueError()
        target = string(data["target"],"target",36,True)
        title = string(data["title"],"title",200,True)
        body = string(data["body"],"body",4000,True)
        self.owner(db,space,owner,"user")
        name = self.owner(db,target,owner,"shared",True)
        original = db.execute("SELECT stamp FROM originals WHERE space=%s AND id=%s FOR SHARE",
                              (space,child)).fetchone()
        if not original:
            raise KeyError()
        audience = db.execute("""SELECT member,'app_agent' AS kind,'read' AS role
            FROM readers WHERE space=%s ORDER BY member""",(target,)).fetchall()
        audience.append(dict(member=owner[2],kind="user",role="write"))
        binding = sha256(canonical([*owner,space,child,target])).hexdigest()
        row = db.execute("SELECT id,revision,confirmation FROM posts WHERE space=%s AND binding=%s",
                         (target,binding)).fetchone()
        rev = row["revision"] if row else 0
        preview = dict(title=title,body=body,group=name,recipients=audience,revision=rev)
        def sign(n):
            payload = canonical([binding,original["stamp"],{**preview,"revision":n}])
            return hmac.new(self.signing_key,payload,sha256).hexdigest()
        expected = sign(rev)
        if "confirmation" not in data:
            return dict(**preview,confirmation=expected)
        sent = data["confirmation"]
        if not isinstance(sent,str) or not sent.isascii():
            raise ValueError()
        if row and hmac.compare_digest(sent,row["confirmation"]) and hmac.compare_digest(sent,sign(rev-1)):
            return dict(published=True,revision=rev,entry=row["id"])
        if not hmac.compare_digest(sent,expected):
            raise PreviewChanged("Publication changed. Preview again.")
        entry = row["id"] if row else str(uuid4())
        db.execute("""INSERT INTO posts VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(space,binding) DO UPDATE SET title=excluded.title,body=excluded.body,
            updated=excluded.updated,revision=excluded.revision,confirmation=excluded.confirmation""",
                   (target,entry,binding,rev+1,expected,title,body,now()))
        return dict(published=True,revision=rev+1,entry=entry)

    def read(self, db, path, query):
        auth = self.headers.get("Authorization","")
        identity = self.server.catalog.coforge.verify(auth)
        allowed = """SELECT s.id,s.kind,s.name FROM spaces s JOIN readers a ON a.space=s.id
            WHERE s.issuer=%s AND s.workspace=%s AND a.member=%s AND s.kind='shared'"""
        if path=="/spaces" and not query:
            return {"items":db.execute(allowed+" ORDER BY s.name,s.id LIMIT 200", identity).fetchall()}
        route = ENTRY_ROUTE.fullmatch("/v1"+path)
        if not route:
            raise KeyError()
        space,entry = route.groups()
        def check():
            if not db.execute(allowed+" AND s.id=%s",(*identity,space)).fetchone():
                raise RequestError(403,"Space permission denied")
        check()
        if entry:
            version = re.fullmatch(r"revision=([1-9][0-9]{0,18})",query)
            if query and not version:
                raise ValueError()
            rows = db.execute("SELECT id,title,body,revision FROM posts WHERE space=%s AND id=%s",
                              (space,entry)).fetchall()
            if not rows:
                raise KeyError()
            if version and rows[0]["revision"]!=int(version[1]):
                raise RequestError(409,"Evidence revision changed. Search again.")
        else:
            rows,offset = search(db,space,query)
        if self.server.catalog.coforge.verify(auth)!=identity:
            raise RequestError(403,"Identity changed")
        check()
        versions = db.execute("SELECT id,revision FROM posts WHERE space=%s AND id=ANY(%s)",
                              (space,[r["id"] for r in rows])).fetchall()
        if {r["id"]:r["revision"] for r in rows}!={r["id"]:r["revision"] for r in versions}:
            raise RequestError(409,"Evidence changed. Search again.")
        for row in rows:
            rev = row.pop("revision")
            row.update(space=space,provenance=dict(space=space,entry=row["id"],revision=rev),
                       citation=dict(**reference(self.server.app_manifest["app_origin"],space,row["id"],rev),
                                     space=space,source="mars-publication",historical=True))
        return rows[0] if entry else dict(items=rows,next_offset=offset)


def extra(b):
    from concurrent.futures import ThreadPoolExecutor
    # Race two confirmations based on the same publication revision.
    args = []
    for label in ("left","right"):
        path,data = b.draft(1,0,label)
        args.append((path,{**data,"confirmation":b.post(path,data)["confirmation"]}))
    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(lambda pair:b.own(*pair), args))
    assert sorted(status for status,_ in results)==[200,409]
    i = next(i for i,r in enumerate(results) if r[0]==200)
    eid,rev,_ = b.records[1,0]
    assert results[i][1]==dict(published=True,entry=eid,revision=rev+1)
    b.records[1,0] = eid,rev+1,args[i][1]["body"]
    token = b.ctx.app_token(b.probes[0])
    for group in b.groups[:2]:
        b.post(*b.grant(group,b.probes[0],"read"))
    b.post(*b.grant(b.groups[0],b.probes[0],None))
    assert b.query(b.ctx.endpoint,b.groups[0],token,"?q=batch")[0] == 403
    assert b.query(b.ctx.endpoint,b.groups[1],token,"/"+eid)[1]["body"] == b.records[1,0][2]
    b.post(*b.grant(b.groups[1],b.probes[0],None))
    entry,rev,text = b.publish(2,b.N,"fresh")
    assert rev == 1
    item = b.query(b.ctx.endpoint,b.groups[2],b.ctx.app_token(b.reader),"/"+entry)[1]
    assert item["body"]==text and item["provenance"]["revision"]==1
    b.checks.update(confirm_race=[200,409], revoke_one_keep_other=True, first_publish=True)


def state(db):
    return dict(**hashes(db),previous=digest_rows(db.execute("SELECT * FROM previous").fetchall()))


@contextmanager
def trial(b):
    class Slice(Handler):
        events = b.events
        failures = []
        sessions = set()
        signing_key = secrets.token_bytes(32)

    def serve():
        return b.scoped_server(b.ctx.catalog,manifest(b.ORIGIN),browser_login=b.browser,handler=Slice)

    with isolated() as (pool,run,root):
        with pool("postgres") as active:
            Slice.pool = active
            b.probe_pool = active
            active.wait()
            with active.connection() as db:
                b.checks["server"] = {k:db.execute("SHOW "+k).fetchone()[k] for k in
                                      ("server_version","fsync","synchronous_commit","listen_addresses")}
                assert b.checks["server"]["fsync"]==b.checks["server"]["synchronous_commit"]=="on"
                assert not b.checks["server"]["listen_addresses"]
                start = perf_counter()
                b.checks["migration"] = migrate(b.ctx.catalog,db)
            b.checks["migration"]["seconds"] = perf_counter()-start

            def size():
                with active.connection() as db:
                    return db.execute("SELECT pg_database_size(current_database()) AS n").fetchone()["n"]
            b.size = size
            with serve() as ep:
                b.verify(ep,True)
                Slice.sessions.clear()
                yield ep
                b.checks["backends_used"] = len(Slice.sessions)
                assert len(Slice.sessions)>1
                extra(b)
                b.verify(ep,True)
            with active.connection() as db:
                final = state(db)
                counts = db.execute("SELECT count(*) AS revisions FROM previous").fetchone()
        dump = root / "backup"
        start = perf_counter()
        run("pg_dump","-Fc","-f",str(dump),"postgres")
        written = perf_counter()
        run("createdb","restored")
        run("pg_restore","--exit-on-error","-d","restored",str(dump))
        with pool("restored") as restored:
            restored.wait()
            Slice.pool = restored
            Slice.signing_key = secrets.token_bytes(32)
            with restored.connection() as db:
                assert state(db)==final
            ready = perf_counter()
            with serve() as ep:
                b.verify(ep,True)
            b.checks["recovery"] = dict(hashes=final,**counts,backup_bytes=dump.stat().st_size,
                backup_s=written-start,restore_check_start_s=ready-written,verify_http_s=perf_counter()-ready,
                body_revision_provenance=4*b.N,denied_reader_pairs=len(b.probes)*4)
            b.checks["database_errors"] = Slice.failures
            assert not Slice.failures
            if hasattr(b,"rollback_reader"):
                from rollback import rehearse
                with restored.connection() as db:
                    rehearse(b,db,root/"reverse",b.snapshot)
