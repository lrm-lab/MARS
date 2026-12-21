import argparse
import base64
import hmac
import ipaddress
import json
import logging
import os
import secrets
import sqlite3
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from . import revisions
from .adapters import normalize
from .intelligence import Intelligence, ModelClient
from .protocol import DATA, ROOT
from .local_sources import LocalSources, memory_hash
from .review import list_drafts, review_draft
from .store import Store

MAX_REQUEST = 128 * 1024 * 1024
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8")}


def load_token(directory, name="access-token"):
    path = directory / name
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=directory) as temp:
            temp.write((secrets.token_urlsafe(32) + "\n").encode())
            temp.flush()
            try:
                os.link(temp.name, path)
            except FileExistsError:
                pass
    return path.read_text().strip()


class JsonHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        if self.server.verbose:
            # Keep search terms, path parameters and credentials out of logs.
            logging.info("%s %s", self.command, urlsplit(self.path).path)

    def result(self, status, data, mime="application/json; charset=utf-8", headers=None):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


class Handler(JsonHandler):
    def browser_allowed(self):
        host = self.headers.get("Host", "")
        # Also allow loopback port-forwarding in which the client-facing and server ports differ.
        hostname = urlsplit("//" + host).hostname
        origin = self.headers.get("Origin")
        return (hostname in self.server.allowed_hosts
                and (not origin or origin == "http://" + host)
                and (self.headers.get("Sec-Fetch-Site") != "cross-site" or
                     (self.command == "GET" and self.path == "/" and self.headers.get("Sec-Fetch-Mode") == "navigate")))

    def browser_login(self):
        if not self.server.web_token:
            return True
        authorization = self.headers.get("Authorization", "")
        if not authorization.startswith("Basic "):
            return False
        try:
            credentials = base64.b64decode(authorization[6:], validate=True)
        except ValueError:
            return False
        return hmac.compare_digest(credentials, b"ledger:" + self.server.web_token.encode())

    def authenticated(self):
        bearer = self.headers.get("Authorization", "").removeprefix("Bearer ")
        if bearer and hmac.compare_digest(bearer.encode(), self.server.token.encode()):
            return True
        browser = self.headers.get("X-Ledger-Session", "")
        return (self.browser_login() if self.server.web_token else False) or bool(
            browser and hmac.compare_digest(browser.encode(), self.server.browser_token.encode()))

    def login_required(self):
        return self.result(401, {"error": "Sign in with user ledger and this server's web access token"},
                           headers={"WWW-Authenticate": 'Basic realm="Memory Ledger", charset="UTF-8"'})

    def read_data(self):
        size = int(self.headers.get("Content-Length", "0"))
        if size < 0 or size > MAX_REQUEST:
            raise ValueError("Request exceeds the size limit")
        if size and self.headers.get_content_type() != "application/json":
            raise ValueError("Expected application/json")
        data = json.loads(self.rfile.read(size)) if size else {}
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
        return data

    def dispatch(self):
        url = urlsplit(self.path)
        path = url.path
        method = self.command
        try:
            if not self.browser_allowed():
                return self.result(403, {"error": "Open Memory Ledger using its local address"})
            if method == "GET" and (path == "/app/local.html" or path.startswith("/app/assets/")):
                if not self.browser_login():
                    return self.login_required()
                folder = ROOT / "portal" / "dist-local"
                if path == "/app/local.html":
                    file, mime = folder / "local.html", "text/html; charset=utf-8"
                else:
                    name = path.removeprefix("/app/assets/")
                    file = folder / "assets" / name
                    mime = {".js": "text/javascript", ".css": "text/css"}.get(file.suffix)
                    if not mime or file.name != name:
                        return self.result(404, {"error": "Unknown asset"})
                if not file.is_file():
                    return self.result(404, {"error": "Local Web build unavailable"})
                body = file.read_bytes()
                if path == "/app/local.html":
                    browser_token = "" if self.server.web_token else self.server.browser_token
                    body = body.replace(b"__LEDGER_BROWSER_SESSION__", browser_token.encode())
                return self.result(200, body, mime)
            if method == "GET" and path in STATIC:
                if not self.browser_login():
                    return self.login_required()
                filename, mime = STATIC[path]
                body = (ROOT / "web" / filename).read_bytes()
                if path == "/":
                    browser_token = "" if self.server.web_token else self.server.browser_token
                    body = body.replace(b"__LEDGER_BROWSER_SESSION__", browser_token.encode())
                return self.result(200, body, mime)
            if not path.startswith("/api/"):
                return self.result(404, {"error": "Page not found"})
            if not self.authenticated():
                if self.server.web_token:
                    return self.login_required()
                return self.result(401, {"error": "Open the Memory Ledger home page or supply the local connector credential"})
            query = {key: values[-1] for key, values in parse_qs(url.query).items()}
            resource = [unquote(part) for part in path[5:].split("/")]
            data = self.read_data() if method in ("POST", "PATCH", "DELETE") else {}
            response, headers = self.route(method, resource, query, data)
            return self.result(200, response, headers=headers)
        except revisions.Conflict as error:
            return self.result(409, {"error": str(error)})
        except KeyError as error:
            return self.result(404, {"error": str(error.args[0])})
        except (ValueError, TypeError, sqlite3.IntegrityError) as error:
            return self.result(400, {"error": str(error)})
        except (OSError, sqlite3.DatabaseError):
            logging.exception("Memory Ledger request failed")
            return self.result(503, {"error": "Local database is temporarily unavailable"})

    def route(self, method, resource, query, data):
        db = self.server.store
        intelligence = self.server.intelligence
        knowledge = intelligence.knowledge
        space = query.get("space", "default")
        headers = None
        sources = getattr(self.server, "local_sources", None)
        match method, resource:
            case "GET", ["entries", entry_id, "references", ref] if sources:
                result = sources.passage(entry_id, space, reference=ref, offset=int(query.get("offset", "0")))
            case "GET" | "POST" | "DELETE", ["entries", entry_id, "references"] if sources:
                # Connectors can follow a linked citation, never browse or expand the allowlist.
                session = self.headers.get("X-Ledger-Session", "")
                if not session or not hmac.compare_digest(session.encode(), self.server.browser_token.encode()):
                    raise KeyError("Open the local web page to manage sources")
                if method == "GET":
                    result = sources.listing(entry_id, space, owner=True)
                elif method == "DELETE":
                    result = sources.remove(entry_id, space, data["id"])
                else:
                    result = sources.passage(entry_id, space, draft=data)
            case "GET", ["health"]:
                result = {"status": "ok", "models": intelligence.model.configured(), "auto_distill": intelligence.auto_distill,
                          "auto_knowledge": intelligence.auto_knowledge, "auto_crystal": intelligence.auto_crystal,
                          "chat_model": getattr(intelligence.model, "chat_model", ""),
                          "embedding_model": getattr(intelligence.model, "embed_model", "")}
            case "GET", ["spaces"]:
                result = db.spaces()
            case "POST", ["spaces"]:
                result = db.save_space(data)
            case "PATCH", ["spaces", space_id]:
                result = db.save_space(data, space_id)
            case "GET", ["stats"]:
                result = db.stats(space)
            case "GET", ["context"]:
                result = db.context(space, query.get("project", ""), query.get("q", ""))
            case "GET", ["timeline"]:
                result = knowledge.timeline(space, entry=query.get("entry", ""), axis=query.get("axis", "event"),
                                            until=query.get("until", ""), query=query.get("q", ""),
                                            offset=query.get("offset", 0))
            case "GET", ["search"] if query.get("order") == "recent":
                if query.get("q") or query.get("include_history") in ("true", "1"):
                    raise ValueError("Recent records require an unranked current list")
                result = db.search(space, query.get("collection", ""), source=query.get("source", ""),
                                   limit=query.get("limit", 8), offset=query.get("offset", 0), recent=True)
                result["relaxed"] = False
            case "GET", ["search"] if query.get("include_history") in ("true", "1"):
                if query.get("collection") not in (None, "", "memories"):
                    raise ValueError("Version search is for memories only")
                result = revisions.search_history(db, space, query.get("q", ""), source=query.get("source", ""),
                                                  limit=query.get("limit", 12), offset=query.get("offset", 0))
            case "GET", ["entries", entry_id] if "version" in query:
                result = revisions.read_version(db, space, entry_id, query["version"])
            case "POST", ["entries", entry_id, "revise"]:
                client = query.get("client", "local")
                if client not in ("local", "pi", "codex"):
                    raise ValueError("Unknown client")
                result = revisions.revise(db, space, entry_id, data, client=client)
            case "GET", ["search"]:
                result = intelligence.search(space, query.get("collection", ""), query.get("q", ""),
                                   query.get("source", ""), query.get("limit", 50), query.get("offset", 0), query.get("mode", ""))
            case "GET", ["entries", entry_id]:
                result = db.get(entry_id, query.get("message_id", ""), query.get("text_offset", 0))
                if result["collection"] == "topics":
                    result["sources"] = knowledge.topic_sources(result)
                    result["review"] = knowledge.topic_review(result, result["sources"])
                if "messages" in result:
                    messages = {message["id"]: message["text"] for message in result["messages"]}
                    with db.connect() as connection:
                        stages = [json.loads(row["evidence"]) for row in connection.execute(
                            "SELECT evidence FROM trace_summaries WHERE thread=? ORDER BY cursor DESC LIMIT 24", (entry_id,))]
                    result["summaries"] = []
                    for stage in stages:
                        points = [point for point in stage if point["quote"] in messages.get(point["message_id"], "")]
                        if points:
                            result["summaries"].append(points)
                if result["collection"] == "memories":
                    if sources and result["space"] == space:
                        result["file_references"] = sources.listing(entry_id, space)["references"]
                        result["reference_version"] = memory_hash(result)
                    items, _, _, _, _, claims = knowledge.read(result["space"], active_only=True)
                    pairs = knowledge.conflicts(result["space"], items, claims)
                    evolution = knowledge.evolution(items, claims, pairs)
                    result["evidence_status"] = knowledge.evidence_status(items.get(entry_id, result), items, evolution)
                    result["evolution"] = [edge for edge in evolution
                                           if entry_id in (edge["from"]["id"], edge["to"]["id"])][:24]
            case "GET", ["entries", entry_id, "knowledge"]:
                entry = db.get(entry_id)
                if entry["collection"] != "memories":
                    raise ValueError("Choose a long-term memory")
                result = knowledge.profile(entry)
            case "PATCH", ["entries", entry_id, "knowledge"]:
                result = knowledge.save_profile(entry_id, data)
            case "POST", ["entries", entry_id, "analyze"]:
                result = intelligence.analyze_memory(entry_id)
            case "GET", ["entries", entry_id, "versions"]:
                result = db.versions(entry_id)
            case "POST", ["entries"]:
                result = db.save(data)
            case "PATCH", ["entries", entry_id]:
                result = db.save(data, entry_id)
            case "DELETE", ["entries", entry_id]:
                db.delete(entry_id, data)
                result = {"deleted": True}
            case "POST", ["ask"]:
                result = intelligence.ask(data.get("space", "default"), data.get("question", ""),
                                          data.get("mode", "basic"))
            case "POST", ["distill", entry_id]:
                result = self.server.intelligence.distill(entry_id, data.get("message_id", ""))
            case "POST", ["import-transcript"]:
                raw = data.get("content", "")
                if not isinstance(raw, str):
                    raise ValueError("Expected a JSONL transcript")
                snapshot = normalize(raw.splitlines(), data.get("source"), data.get("space", "default"), data.get("revision", 0))
                if data.get("apply"):
                    result = db.capture(snapshot)
                else:
                    result = {"source": snapshot["source"], "count": len(snapshot["messages"]),
                              "eligible": {item["role"] for item in snapshot["messages"]} == {"user", "assistant"}}
            case "POST", ["capture"]:
                result = db.capture(data)
            case "POST", ["connectors", source]:
                db.activity(source)
                result = {"ok": True}
            case "GET", ["graph"]:
                result = db.graph(space)
            case "GET", ["knowledge"]:
                result = knowledge.overview(space)
            case "GET", ["knowledge", "drafts"]:
                result = list_drafts(db, space)
            case "PATCH", ["knowledge", "drafts", identifier]:
                result = review_draft(db, data.get("space", "default"), identifier, data.get("state"), data)
            case "PATCH", ["conflicts", conflict_id]:
                result = knowledge.review(data.get("space", "default"), conflict_id, data.get("resolution", ""),
                                          expected=data.get("revision"), preview=data.get("preview") is True)
            case "POST", ["topics"]:
                result = intelligence.synthesize_topic(data)
            case "POST", ["topics", topic_id]:
                result = intelligence.synthesize_topic(data, topic_id)
            case "PATCH", ["topics", topic_id, "review"]:
                result = knowledge.review_topic(data.get("space", "default"), topic_id, data.get("state", ""),
                                                data.get("updated_at"))
            case "POST", ["topics", topic_id, "versions", revision]:
                result = knowledge.restore_topic_version(data.get("space", "default"), topic_id, int(revision))
            case "POST" | "DELETE", ["links"]:
                result = db.link(data, remove=method == "DELETE")
            case "GET", ["export"]:
                result = db.export()
                headers = {"Content-Disposition": "attachment; filename=memory-ledger-backup.json"}
            case "POST", ["restore"]:
                result = db.restore(data, query.get("mode", "strict"))
            case _:
                raise KeyError("API endpoint not found")
        return result, headers

    do_GET = do_POST = do_PATCH = do_DELETE = dispatch


def main(*, model_help="Run python3 -m ledger setup-models for a guided check."):
    parser = argparse.ArgumentParser(description="Run the local Memory Ledger server")
    parser.add_argument("--port", type=int, default=14243)
    parser.add_argument("--host", default="127.0.0.1", help="IPv4 address to listen on")
    parser.add_argument("--no-browser-login", action="store_true", help="Let browsers on the listening network open the web interface directly")
    parser.add_argument("--data", type=type(DATA), default=DATA)
    parser.add_argument("--source-manifest", type=type(DATA),
                        help="Opt in to local file citations from a per-Space JSON allowlist (loopback only)")
    parser.add_argument("--ollama", action="store_true", help="Use the local Ollama pair from setup-models")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    try:
        address = ipaddress.IPv4Address(args.host)
        if address.is_unspecified or address.is_multicast:
            raise ValueError
    except ValueError:
        parser.error("--host must be a specific IPv4 address")
    if args.source_manifest and (not address.is_loopback or os.name != "posix"):
        parser.error("Local file citations require a loopback listener on a POSIX host")
    logging.basicConfig(level=logging.INFO)
    model = ModelClient()
    if args.ollama:
        from .model_setup import inventory, local_settings
        if inventory() != []:
            parser.error(f"Local Ollama or models unavailable. {model_help}")
        model = ModelClient(local_settings())
    if not all(model.configured().values()):
        logging.info("Six-way search is not configured. %s", model_help)
    store = Store(args.data / "ledger.db")
    with ThreadingHTTPServer((args.host, args.port), Handler) as server:
        server.store = store
        server.local_sources = LocalSources(store, args.source_manifest) if args.source_manifest else None
        server.token = load_token(args.data)
        server.browser_token = secrets.token_urlsafe(32)
        server.web_token = load_token(args.data, "web-access-token") if not (address.is_loopback or args.no_browser_login) else ""
        server.allowed_hosts = {args.host} | ({"localhost", "127.0.0.1", "::1"} if address.is_loopback else set())
        server.intelligence = Intelligence(store, model)
        server.verbose = args.verbose
        endpoint = f"http://{args.host}:{server.server_port}"
        with tempfile.NamedTemporaryFile(mode="w", dir=args.data, delete=False) as file:
            file.write(endpoint + "\n")
        os.replace(file.name, args.data / "endpoint")
        print(f"Memory Ledger  {endpoint}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.intelligence.stop.set()


if __name__ == "__main__":
    main()
