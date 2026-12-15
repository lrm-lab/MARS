"""One Agent, one verified selection. No browser, global model config or shared index."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

from .adapters import snapshot
from .fusion import WEIGHTS
from .intelligence import Intelligence, ModelClient
from .private_owner import briefing
from .private_records import decode_document
from .private_startup import selected, selection
from .store import Store, string

# Keep raw turns separate from structured records and from native migration.
# A workflow using only startup (old profiles) never captures anything.
TURNS = """CREATE TABLE IF NOT EXISTS private_turns(
    client TEXT, session TEXT, message TEXT, scope TEXT, role TEXT, sent TEXT, body TEXT,
    PRIMARY KEY(client,session,message))"""


def scope_of(conversations):
    ids = set(conversations)
    if len(ids) > 1:
        raise PermissionError("Ambiguous conversation")
    return next(iter(ids), None)


def capture(client, session, cwd, transcript, reply=""):
    if os.getenv("LEDGER_CAPTURE") == "0" or not transcript:
        return False
    profile = Path(os.environ["MARS_PRIVATE_STARTUP"])
    with selected(profile, client, session, cwd) as (cfg, records, conversations):
        runtime = cfg.get("runtime", {})
        if runtime.get("capture") is not True:
            return False
        root = Path(runtime["sessionsRoot"][client])
        file = Path(transcript)
        if (not root.is_absolute() or root.resolve(strict=True) != root or not file.is_relative_to(root)
                or file.resolve(strict=True) != file or file.suffix != ".jsonl"):
            raise PermissionError("Unexpected transcript")
        data = snapshot(file, client, "default", reply)
        if data["native_id"] != session or data["project"] != cfg["project"]:
            raise PermissionError("Session changed")
        # Never bulk-import prior turns when enabling on an existing session.
        messages = data["messages"]
        start = next((i for i in reversed(range(len(messages))) if messages[i]["role"] == "user"), None)
        if start is None or messages[-1]["role"] != "assistant":
            return False
        scope = scope_of(conversations)
        with records.store.connect(write=True) as db:
            records.require_writes(db)
            if selection(profile) != cfg:
                raise PermissionError("Selection changed")
            db.execute(TURNS)
            for m in messages[start:]:
                db.execute("INSERT OR IGNORE INTO private_turns VALUES(?,?,?,?,?,?,?)",
                           (client, session, m["id"], scope, m["role"], m["time"], m["text"]))
    return True


def samples(records, space, scope):
    """Read only active heads and authorized turns before tokenizing or embedding."""
    result = {}
    def add(origin, **row):
        key = sha256(json.dumps([space, origin, row], sort_keys=True).encode()).hexdigest()
        result[key] = dict(id=key, space=space, **row)

    with records.store.connect() as db:
        db.execute("BEGIN")
        records.require_writes(db)
        for r in db.execute("""SELECT r.document FROM private_revisions r
                JOIN private_heads h ON (r.key,r.revision)=(h.key,h.revision)
                WHERE r.state='active' AND (r.conversation IS NULL OR r.conversation=?)
                ORDER BY r.updated_at, r.key""", (scope,)):
            entry, _ = decode_document(r["document"])
            if entry.get("conversationId") not in (None, scope) or entry["status"] != "active":
                raise PermissionError("Private head changed")
            add(entry["key"], source="private", title=entry["title"], body=entry["content"],
                key=entry["key"], revision=entry["revision"], provenance=entry["source"])
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='private_turns'").fetchone():
            for r in db.execute("""SELECT * FROM private_turns WHERE scope IS NULL OR scope=?
                                   ORDER BY rowid""", (scope,)):
                add(r["session"], source=r["client"], title=r["role"], body=r["body"],
                    session=r["session"], message_id=r["message"], time=r["sent"])
    return result


def labels(row):
    if "session" not in row:
        return []
    try:
        sent = datetime.fromisoformat(row["time"])
        if sent.tzinfo is not None:
            return ["actor:" + row["title"], "channel:" + sha256(row["session"].encode()).hexdigest()[:40],
                    "sent:" + sent.astimezone(timezone.utc).isoformat()]
    except (ValueError, TypeError, OverflowError):
        pass
    return []


def rank(rows, query, model, root):
    """Request-local projection and cache. Return IDs resolved only from this snapshot."""
    with TemporaryDirectory(dir=root, prefix=".recall-") as tmp:
        index = Store(Path(tmp) / "search.sqlite3")
        refs = {}
        with index.connect(write=True) as db:
            for row in rows.values():
                key = index.save_entry(db, dict(source=row["source"], title=row["title"],
                                               body=row["body"][:400000], tags=labels(row)))
                refs[key] = row
        engine = Intelligence(index, model, start_workers=False, auto_distill=False)
        fallback = "no_model"
        counts = dict.fromkeys(WEIGHTS, 0)
        selection = "not_run"
        mode = "basic"
        result = None
        if all(model.configured()[k] for k in ("chat", "semantic")):
            try:
                while engine.index_pending():
                    pass
                # Strict dimensions, no retry against a different corpus. Conversation
                # metadata is trusted for turns, never inferred for migrated notes.
                ranked, _ = engine.deep_search("default", "memories", query, "", mode="ces",
                                                strict_index=True)
                counts = ranked.get("signal_counts", counts)
                fallback = ranked.get("fallback", "six_unavailable" if ranked.get("six_unavailable") else "no_vector_hits")
                if ranked["mode"] == "ces" and counts["vector"]:
                    selection = ranked["selection"]
                    mode = "ces" if selection in ("retained", "replaced") else "deep6"
                    fallback = None
                    result = ranked
            except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
                fallback = "model_unavailable"
        if result is None:
            result = engine.keyword_search("default", "memories", query, "", 10, 0)
        items = []
        for hit in result["items"]:
            row = refs[hit["id"]]
            items.append({**{k: v for k,v in row.items() if k != "body"}, "excerpt": hit["excerpt"][:850]})
        return dict(mode=mode, signal_counts=counts, selection=selection, fallback=fallback, items=items)


def tool(client, session, cwd, name, args):
    """Do not accept a binding, conversation, model or path from tool arguments."""
    path = Path(os.environ["MARS_PRIVATE_STARTUP"])
    # Some Codex versions do not expose a thread ID to MCP. Restrict those
    # servers to global records and never let an argument supply a session.
    with selected(path, client, session or "mcp-global", cwd) as (cfg, records, conversations):
        if cfg.get("runtime", {}).get("tools") is not True or (not session and conversations):
            raise PermissionError("Private tools not enabled")
        scope = scope_of(conversations)
        if name == "ledger_working_memory":
            return briefing(records, conversations, cfg["budget"])
        if name == "ledger_remember":
            if not session and cfg["sessions"].get(client):
                raise PermissionError("Session is required for scoped writes")
            return records.execute(dict(operation="save", key="note-" + uuid4().hex,
                                        revision="new", conversationId=scope, title=args["title"],
                                        content=args["body"], kind=args.get("kind", "fact"), source=client, applicability=""))
        rows = samples(records, cfg["space"], scope)
        if name == "ledger_read":
            row = rows[args["id"]]
            if args.get("message_id") and args["message_id"] != row.get("message_id"):
                raise KeyError("Unknown reference")
            return row
        if name != "ledger_search":
            raise ValueError("Unavailable in private memory")
        query = string(args["query"], "query", 400, True)
        model = ModelClient(cfg.get("runtime", {}).get("model", {}))
        root = records.store.path.parent
    # Let the owner pause or revoke during inference, then recheck the whole view.
    result = rank(rows, query, model, root)
    with selected(path, client, session or "mcp-global", cwd) as (live, records, conversations):
        if cfg != live or rows != samples(records, live["space"], scope_of(conversations)):
            raise PermissionError("Private selection or evidence changed")
        return result
