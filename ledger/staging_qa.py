"""Staging-only synthetic publications in a separate catalog. No user delegation."""
from contextlib import closing, contextmanager
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
import sqlite3
from threading import Lock
from time import time
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid5

from . import publications, revisions
from .browser_spaces import BrowserSpaces
from .coforge_app import APP_PREFIX, ID
from .coforge_identity import InvalidAgentToken
from .delegated_dm import unique_fields
from .scoped import ENTRY_ROUTE, RequestError, SpaceCatalog, save_memory, uuid_argument
from .staging_private import ISSUER
from .store import string

PREFIX = APP_PREFIX + "/qa/"
REVIEW = "/coforge/qa/results"
ORIGIN = "https://mars-staging.coforge.cn"
KEY = r"[A-Za-z0-9_-]{1,48}"


def actions():
    for name, description in (
        ("start", "Start an isolated synthetic test batch. Use a new lowercase UUID."),
        ("publish", "Publish one synthetic conclusion with a stable key. For correct or withdraw provide "
                    "expected_version and reason. Omit title and body only for withdrawal."),
        ("close", "End a test batch and remove temporary access. Set discard on a rejected run."),
        ("status", "Check batch state and temporary grants."),
        ("page", "Read current synthetic publications as the temporary observer."),
    ):
        read = name in ("status", "page")
        fields = {"batch": ID}
        if name == "publish":
            fields.update(key={"type": "string", "maxLength": 48}, title={"type": "string", "maxLength": 200},
                          body={"type": "string", "maxLength": 4000}, action={"type": "string", "enum": ["correct", "withdraw"]},
                          expected_version={"type": "integer", "minimum": 1}, reason={"type": "string", "maxLength": 500})
        if name == "close":
            fields["discard"] = {"type": "boolean"}
        yield {"name": "qa." + name, "description": description, "effect": "read" if read else "create",
               "endpoint": {"method": "GET" if read else "POST", "path": "/qa/" + name},
               "idempotency": "safe" if read else "key_required", "required_scopes": [],
               **({} if read else {"idempotency_header": "Idempotency-Key"}),
               "input_schema": {"type": "object", "properties": fields, "additionalProperties": False,
                                "required": ["batch", "key"] if name == "publish" else ["batch"]}}


def configure(env, app, path=Path("/run/secrets/mars_qa")):
    if "MARS_STAGING_QA" not in env:
        return None
    if (env["MARS_STAGING_QA"] != "enabled" or env.get("MARS_MODE") != "hosted"
            or env.get("COFORGE_ISSUER") != ISSUER or env.get("COFORGE_CLIENT_ID") != "mars-staging"
            or app["app_origin"] != ORIGIN or "MARS_PRIVATE_TRIAL" in env):
        raise ValueError("Only the dedicated staging deployment supports QA")
    spec = json.loads(path.read_text(), object_pairs_hook=unique_fields)
    ids = {"namespace", "workspace", "writer", "reader", "observer", "reviewer"}
    if not isinstance(spec, dict) or spec.keys() - {"viewers"} != ids | {"until", "retain_until", "ttl", "batches", "operations"}:
        raise ValueError("Expected complete staging QA settings")
    if len({uuid_argument(spec[k], k) for k in ids}) != len(ids):
        raise ValueError("Require distinct QA roles")
    viewers = spec.get("viewers", [])
    if not isinstance(viewers, list):
        raise ValueError("Expected a list of QA viewers")
    members = {uuid_argument(member, "viewer") for member in viewers}
    if len(members) != len(viewers) or members.intersection(spec[k] for k in ids):
        raise ValueError("QA viewers must be distinct from each other and the test roles")
    for key, cap in dict(ttl=3600, batches=100, operations=50, until=time()+86400, retain_until=time()+604800).items():
        if type(spec[key]) is not int or not 0 < spec[key] <= cap:
            raise ValueError("Invalid QA limits")
    if spec["retain_until"] <= spec["until"]:
        raise ValueError("Invalid review deadline")
    app["actions"].extend(actions())
    return spec


def discovery(app, spec):
    if not spec or time() < spec["until"]:
        return app
    cleanup = {"qa.close", "qa.status"} if time() < spec["retain_until"] else set()
    return dict(app, actions=[a for a in app["actions"]
                              if not a["name"].startswith("qa.") or a["name"] in cleanup])


def open_service(spec, primary, directory=Path("/data/qa")):
    root = directory / spec["namespace"]
    if hasattr(primary, "pool"):
        from .postgres import PostgresCatalog, read_config
        import psycopg
        dsn = read_config(Path("/run/secrets/mars_qa_postgres"))
        name = "mars_qa_" + UUID(spec["namespace"]).hex
        with closing(primary.connect()) as db:
            if (db.execute("SELECT current_database()").fetchone()[0] == name
                    or psycopg.conninfo.conninfo_to_dict(dsn)["dbname"] != name):
                raise ValueError("Use a separate QA database")
        catalog = PostgresCatalog(root, dsn, coforge=primary.coforge)
        with closing(catalog.connect()) as db:
            if db.execute("SELECT current_database()").fetchone()[0] != name:
                raise ValueError("Unexpected QA database")
    else:
        catalog = SpaceCatalog(root, coforge=primary.coforge)
    catalog.agent_status = primary.agent_status
    return Service(catalog, spec)


def fingerprint(value):
    return sha256(publications.canonical(value)).hexdigest()


class TestOwner(BrowserSpaces):
    """Non-login service principal scoped to one batch in the QA catalog."""
    def __init__(self, catalog, spec, batch):
        self.catalog = catalog
        self.owner = (ISSUER, spec["workspace"], "mars-qa:" + spec["namespace"] + ":" + batch)
        self.name = "MARS QA"


class Service:
    def __init__(self, catalog, spec):
        self.catalog, self.spec = catalog, spec
        self.mutex = Lock()
        with self.serial():
            with closing(catalog.connect()) as db, db:
                table = "mars_catalog.qa_batches" if hasattr(catalog, "pool") else "qa_batches"
                db.execute(f"""CREATE TABLE IF NOT EXISTS {table} (
                    batch TEXT PRIMARY KEY, target TEXT UNIQUE, state TEXT NOT NULL, payload TEXT NOT NULL)""")
            # A restart never resumes a window, even with the same settings.
            self.reap(restart=True)

    @contextmanager
    def serial(self):
        # The product operations commit independently. Serialize the bounded QA
        # coordinator across workers without holding any Space or SQLite write lock.
        with self.mutex:
            if hasattr(self.catalog, "pool"):
                with closing(self.catalog.connect()) as guard:
                    self.catalog.begin_write(guard, "staging-qa")
                    yield
            else:
                import fcntl
                with self.catalog.path.open("rb") as guard:
                    fcntl.flock(guard, fcntl.LOCK_EX)
                    yield

    def load(self, batch=None, target=None):
        with closing(self.catalog.connect()) as db:
            row = db.execute("SELECT payload FROM qa_batches WHERE batch=? OR target=?", (batch, target)).fetchone()
        return json.loads(row[0]) if row else None

    def store(self, run, state):
        run["state"] = state
        with closing(self.catalog.connect()) as db, db:
            self.catalog.begin_write(db, run["space"] or run["batch"])
            if state in ("closed", "expired", "failed", "discarded") and run["space"]:
                db.execute("DELETE FROM browser_space_members WHERE space=?", (run["space"],))
                db.execute("DELETE FROM browser_space_agents WHERE space=?", (run["space"],))
                db.execute("DELETE FROM browser_app_readers WHERE space=?", (run["space"],))
            db.execute("""INSERT INTO qa_batches VALUES (?,?,?,?) ON CONFLICT(batch) DO UPDATE SET
                target=excluded.target, state=excluded.state, payload=excluded.payload""",
                       (run["batch"], run["space"], state, json.dumps(run)))

    def reap(self, restart=False):
        with closing(self.catalog.connect()) as db:
            rows = list(db.execute("SELECT payload FROM qa_batches WHERE state IN ('active','pending')"))
        for row in rows:
            run = json.loads(row[0])
            if run["expires_at"] <= time():
                self.store(run, "expired")
            elif restart or run["state"] == "pending":
                self.store(run, "failed")

    def sweep(self, stop):
        while not stop.wait(5):
            try:
                with self.serial():
                    self.reap()
            except (OSError, sqlite3.DatabaseError):
                # All serving paths also recheck expiry, including after slow calls.
                continue

    def owner(self, run):
        return TestOwner(self.catalog, self.spec, run["batch"])

    def audience(self, run):
        return [{"member": self.owner(run).owner[2], "kind": "user", "role": "write"},
                {"member": self.spec["reviewer"], "kind": "user", "role": "read"},
                {"member": self.spec["writer"], "kind": "agent", "role": "write"},
                {"member": self.spec["reader"], "kind": "app_agent", "role": "read"},
                {"member": self.spec["observer"], "kind": "agent", "role": "read"}]

    def settings(self):
        # Independent of read-only viewers. Their removal must not block cleanup.
        return fingerprint({k:v for k,v in self.spec.items() if k != "viewers"})

    def start(self, batch):
        spec = self.spec
        if time() >= spec["until"]:
            raise RequestError(403, "QA window ended")
        with closing(self.catalog.connect()) as db:
            if db.execute("SELECT count(*) FROM qa_batches").fetchone()[0] >= spec["batches"]:
                raise RequestError(429, "QA batch limit")
        run = dict(batch=batch, space=None, settings=self.settings(), expires_at=min(spec["until"], int(time())+spec["ttl"]),
                   viewers=list(spec.get("viewers", [])), records={}, audit=[], attempts={})
        self.store(run, "pending")
        viewer = self.owner(run)
        try:
            run["source"] = viewer.create({"name": "Synthetic input"})["space"]
            run["space"] = viewer.create({"name": "QA " + batch, "kind": "shared"})["space"]
            self.store(run, "pending")
            for grant in self.audience(run)[1:]:
                viewer.grant(run["space"], {**grant, "expected_role": None})
            self.check(run)
            self.store(run, "active")
        except Exception:
            self.store(run, "failed")
            raise
        return run

    def check(self, run):
        if time() >= run["expires_at"]:
            raise RequestError(403, "QA window ended")
        with closing(self.catalog.connect()) as db:
            self.check_audience(run, publications.recipients(db, run["space"]))

    def check_audience(self, run, actual):
        if sorted(actual, key=publications.canonical) != sorted(self.audience(run), key=publications.canonical):
            raise RequestError(409, "QA audience changed")

    def publish(self, run, data, idem, handler):
        key = data.get("key")
        if not isinstance(key, str) or not re.fullmatch(KEY, key):
            raise ValueError("Invalid record key")
        draft = {k:v for k,v in data.items() if k not in ("batch", "key")}
        if "action" in draft:
            revisions.revision_input(draft)
            if draft["action"] == "correct" and "title" not in draft:
                raise ValueError("Expected a full correction")
        elif draft.keys() != {"title", "body"}:
            raise ValueError("Expected a new conclusion")
        if draft.get("action") != "withdraw":
            for field, size in (("title", 200), ("body", 4000)):
                draft[field] = string(draft.get(field), field, size, True)
        previous = run["records"].get(key)
        expected = draft.get("expected_version", 0)
        digest = fingerprint(data)
        attempt = fingerprint(idem)
        if run["attempts"].get(attempt, digest) != digest:
            raise RequestError(409, "Idempotency key already used")
        if previous and previous["digest"] == digest:
            return previous["receipt"]
        if expected != (previous["receipt"]["revision"] if previous else 0) or (previous and not previous["receipt"]["published"]):
            raise RequestError(409, "Choose an active record at its current revision")
        if len(run["audit"]) >= self.spec["operations"]:
            raise RequestError(429, "QA operation limit")
        viewer = self.owner(run)
        source, group = run["source"], run["space"]
        self.store(run, "pending")
        try:
            self.check(run)
            if previous:
                entry = previous["source"]
                draft["entry"] = previous["receipt"]["entry"]
            else:
                request = str(uuid5(UUID(run["batch"]), key))
                entry = save_memory(self.catalog.store(source), dict(draft, request_id=request), source="qa")["id"]
            draft["target"] = group
            preview = publications.publish(viewer, source, entry, draft)
            self.check_audience(run, preview["recipients"])
            self.check(run)
            # Preserve a content-free intent before the independent publication
            # transaction. On an interrupted commit, reconcile by binding and
            # version without publishing again or reopening the batch.
            run["pending"] = dict(key=key, digest=digest, source=entry, revision=expected+1,
                                  action=draft.get("action", "create"), at=int(time()))
            self.store(run, "pending")
            self.verify(handler, "writer", group)
            self.check(run)
            result = publications.publish(viewer, source, entry, dict(draft, confirmation=preview["confirmation"]))
            receipt = dict(result, batch=run["batch"], key=key, space=group)
            run["records"][key] = dict(source=entry, digest=digest, receipt=receipt)
            run["attempts"][attempt] = digest
            pending = run.pop("pending")
            pending.pop("source")
            run["audit"].append(dict(pending, entry=result["entry"]))
            self.check(run)
            self.store(run, "active")
            return receipt
        except Exception:
            self.store(run, "failed")
            raise

    def reconcile(self, run):
        pending = run.get("pending")
        if not pending or run["state"] == "active":
            return
        history = publications.publish(self.owner(run), run["source"], pending["source"],
                                       {"target": run["space"], "history": True})
        event = dict(pending)
        event.pop("source")
        if history.get("version") == event["revision"]:
            event.update(entry=history["entry"], recovered=True)
        else:
            event.update(committed=False)
        run.pop("pending")
        run["audit"].append(event)
        self.store(run, run["state"])

    def status(self, run):
        self.reconcile(run)
        with closing(self.catalog.connect()) as db:
            grants = [r for r in publications.recipients(db, run["space"])
                      if r["member"] != self.owner(run).owner[2]]
        return {k:run[k] for k in ("batch", "space", "state", "expires_at", "audit")} | {"grants": len(grants)}

    def verify(self, handler, role, space=None):
        headers = handler.headers.get_all("Authorization", [])
        if len(headers) != 1:
            raise RequestError(401, "Expected one QA credential")
        try:
            identity = self.catalog.coforge.verify(headers[0])
        except InvalidAgentToken:
            raise RequestError(401, "Invalid QA credential") from None
        if identity != (ISSUER, self.spec["workspace"], self.spec[role]):
            raise RequestError(403, "QA access denied")
        self.catalog.agent_limits(identity, space, write=role == "writer")

    def page(self, handler, run):
        space = run["space"]
        store = self.catalog.store(space)
        items = []
        for value in run["records"].values():
            receipt = value["receipt"]
            if not receipt["published"]:
                continue
            item = handler.read_snapshot(store, space, "publication", receipt["entry"], "")
            if item["provenance"]["revision"] != receipt["revision"]:
                raise RequestError(409, "Publication changed")
            items.append(item)
        page = dict(batch=run["batch"], space=space, state=run["state"], items=items)
        handler.attach_evidence(store, space, "publication", page)
        return page

    def read(self, handler, space, entry, query):
        auth = handler.headers["Authorization"]
        self.catalog.authorize(auth, space, {"read"}, app_only=True)
        return handler.read_entries(self.catalog.store(space), space, "shared", entry, query,
                                    app_only=True, publication_catalog=self.catalog)

    def can_review(self, run, member):
        return (run["settings"] == self.settings()
                and (member == self.spec["reviewer"] or
                     (member in self.spec.get("viewers", []) and member in run.get("viewers", []))))

    def summary(self, round_id, member):
        # Match the runner's ordered ten IDs. Never read publications or echo a diagnostic.
        rows = []
        for number in range(1, 11):
            batch = str(uuid5(UUID(round_id), f"mars-ten/{number}"))
            run = self.load(batch)
            if run and not self.can_review(run, member):
                raise RequestError(403, "Review unavailable")
            state = run["state"] if run else None
            if state in ("active", "pending") and time() >= run["expires_at"]:
                state = "expired"
            rows.append((state, batch))
        if not any(state for state, _ in rows) or time() >= self.spec["retain_until"]:
            raise RequestError(403, "Review unavailable")
        return {"round": round_id, "rows": rows}

    def invoke(self, handler, op, params, idem, route, query):
        role = {"page": "observer", "read": "reader"}.get(op, "writer")
        if op == "review":
            user = handler.server.browser_login.current(handler.headers.get("Cookie", ""))
            member = user["sub"]
            if (user["workspace_id"] != self.spec["workspace"] or time() >= self.spec["retain_until"]
                    or (member != self.spec["reviewer"] and member not in self.spec.get("viewers", []))):
                raise RequestError(403, "QA review denied")
        else:
            self.verify(handler, role)
        if op == "review" and params.keys() == {"round"}:
            return self.summary(uuid_argument(params["round"], "round"), member)
        batch = None if route else uuid_argument(params.get("batch"), "batch")
        if op not in ("read", "publish"):
            allowed = {"batch", "discard"} if op == "close" else {"batch"}
            if params.keys() - allowed or type(params.get("discard", False)) is not bool:
                raise ValueError("Unexpected QA parameters")
        if op != "review":
            self.reap()
        run = self.load(batch, route[1] if route else None)
        if run is None:
            if op != "start":
                raise RequestError(403, "Batch unavailable")
            run = self.start(batch)
        if run["settings"] != self.settings():
            raise RequestError(403, "QA configuration changed")
        if op == "review":
            if not self.can_review(run, member) or run["state"] != "closed" or time() >= self.spec["retain_until"]:
                raise RequestError(403, "Review unavailable")
            result = self.page(handler, run)
            if time() >= self.spec["retain_until"]:
                raise RequestError(403, "Review ended")
            return result
        if time() >= self.spec["retain_until"]:
            raise RequestError(403, "QA review period ended")
        if op == "status":
            return self.status(run)
        if op == "close":
            state = "discarded" if params.get("discard") else "closed"
            if run["state"] == "active":
                self.store(run, state)
            elif run["state"] not in (state, "failed", "expired"):
                raise RequestError(409, "Batch already ended")
            return self.status(run)
        if run["state"] != "active":
            raise RequestError(403, "QA batch inactive")
        try:
            self.verify(handler, role, run["space"])
            self.check(run)
            if op == "start":
                result = self.status(run)
            elif op == "publish":
                result = self.publish(run, params, idem, handler)
            elif op == "read":
                result = self.read(handler, *route.groups(), query)
            else:
                result = self.page(handler, run)
            self.verify(handler, role, run["space"])
            self.check(run)
            return result
        except (ValueError, KeyError):
            raise
        except RequestError as exc:
            if exc.status in (403, 503) or (exc.status == 409 and str(exc) == "QA audience changed"):
                self.store(run, "failed")
            raise
        except Exception:
            self.store(run, "failed")
            raise

    def respond(self, handler):
        url = urlsplit(handler.path)
        path, query = url.path, url.query
        route = ENTRY_ROUTE.fullmatch("/v1" + path[len(APP_PREFIX):]) if path.startswith(APP_PREFIX + "/spaces/") else None
        if route:
            # Ordinary groups are served even when the separate QA store is unavailable.
            with closing(handler.server.catalog.connect()) as db:
                if db.execute("SELECT 1 FROM spaces WHERE id=?", (route[1],)).fetchone():
                    return False
        if not route and path != REVIEW and not path.startswith(PREFIX):
            return False
        op = "read" if route else "review" if path == REVIEW else path[len(PREFIX):]
        if not route and path != REVIEW and op not in ("start", "publish", "close", "status", "page"):
            raise RequestError(404, "Unknown QA action")
        write = op in ("start", "publish", "close")
        if handler.command != ("POST" if write else "GET"):
            raise RequestError(404, "Unknown QA method")
        params, key = {}, ""
        if write:
            keys = handler.headers.get_all("Idempotency-Key", [])
            if query or len(keys) != 1 or not re.fullmatch(r"[!-~]{1,128}", keys[0]):
                raise ValueError("Expected one idempotency key")
            key, params = keys[0], handler.read_memory()
            if not isinstance(params, dict):
                raise ValueError("Expected a JSON object")
        elif not route:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=1)
            params = {k:v[0] for k,v in fields.items()}
        with self.serial():
            if route and not self.load(target=route[1]):
                return False
            result = self.invoke(handler, op, params, key, route, query)
        if op == "review" or (op == "page" and "text/html" in handler.headers.get("Accept", "")):
            handler.result(200, render(result), "text/html; charset=utf-8")
        else:
            handler.result(200, result)
        return True


def render_summary(round_id, rows):
    labels = {
        "closed": ("已关窗", ""), "discarded": ("未通过", "验收退回"),
        "failed": ("未通过", "执行中断"), "expired": ("未通过", "批次过期"),
        "active": ("进行中", "尚未关窗"), "pending": ("进行中", "准备中"),
        None: ("未验", "未开批"),
    }
    cards = []
    for number, (state, batch) in enumerate(rows, 1):
        label, note = labels[state]
        if state == "closed":
            note = f'<a href="{REVIEW}?batch={batch}" aria-label="查看第 {number} 题有效记录">查看有效记录</a>'
        cards.append(f'<li><span>第 {number:02d} 题</span><strong>{label}</strong><span>{note}</span></li>')
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1"><title>MARS · 十题结果</title>
        <link rel="stylesheet" href="/coforge/qa/results.css"><main>
        <header>MARS / 合成测试 · 只读</header><h1>十题结果</h1>
        <small>轮次 {escape(round_id)}</small>
        <p>已关窗仅表示批次结束，不代表答案正确。</p>
        <ol>{''.join(cards)}</ol></main></html>""".encode()


def render(page):
    if "rows" in page:
        return render_summary(page["round"], page["rows"])
    heading = "保留结果" if page["state"] == "closed" else "临时观察"
    rows = []
    for item in page["items"]:
        source = item["provenance"]
        rows.append(f"""<article data-entry="{source['entry']}" data-space="{source['space']}"
            data-revision="{source['revision']}"><h2>{escape(item['title'])}</h2>
            <pre>{escape(item['body'])}</pre><small>来源 mars-publication · v{source['revision']}
            <br>记录 {source['entry']}<br>组 {source['space']}</small></article>""")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1"><title>MARS · {heading}</title>
        <link rel="stylesheet" href="/coforge/qa/results.css"><main>
        <header>MARS / 合成测试 · 只读</header><h1>{heading}</h1><small>批次 {page['batch']}</small>
        {''.join(rows) or '<p>暂无有效发布记录。</p>'}</main></html>""".encode()


CSS = b"""
body {margin:0; background:#f3f6f6; font:16px/1.6 system-ui,sans-serif; color:#173137}
main {max-width:46rem; margin:auto; padding:2rem 1.25rem; overflow-wrap:anywhere}
ol {padding:0; list-style:none; border-radius:1rem; overflow:hidden; background:white}
li {display:grid; grid-template-columns:1fr 1fr 2fr; gap:.4rem; padding:.85rem; border-bottom:1px solid #dae4e4}
li span:last-child {text-align:right; color:#47666c}
a {color:#075951; text-underline-offset:.2em}
header {font-weight:650; color:#14655c}
h1 {margin:.5rem 0 0} h2 {font-size:1.15rem; margin:0}
small {color:#47666c; font: .84rem/1.7 ui-monospace,monospace}
article {margin-top:1.25rem; border:1px solid #d7e1e0; border-radius:12px; padding:1.25rem; background:white}
pre {white-space:pre-wrap; font:inherit; padding-bottom:1rem; border-bottom:1px solid #e6eded}
"""
