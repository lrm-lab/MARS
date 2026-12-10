import json
import sys
from pathlib import Path
from urllib.parse import quote, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger.protocol import SPACE, call

TEXT = {"type": "string"}
TEXTS = {"type": "array", "items": TEXT}
KNOWLEDGE = {"type": "object", "properties": {
    key: {"type": "array", "items": {"type": "object", "properties": properties, "required": required,
                                     "additionalProperties": False}}
    for key, properties, required in (
        ("entities", {"name": TEXT, "aliases": TEXTS}, ["name"]),
        ("relations", {name: TEXT for name in ("subject", "relation", "object", "quote")}, ["subject", "relation", "object"]),
        ("claims", {name: TEXT for name in ("entity", "property", "value", "scope", "quote")}, ["entity", "property", "value"]),
    )
}, "additionalProperties": False}
TOOLS = {
    "ledger_search": ("Search memories, threads and library notes. Hits can include message_id and text_offset. Set include_history to find superseded evidence.",
                      {"query": TEXT, "collection": TEXT, "source": TEXT, "include_history": {"type": "boolean"}}, ["query"]),
    "ledger_read": ("Read a memory, library note, or exact conversation passage. Pass message_id and text_offset from a search hit.",
                    {"id": TEXT, "offset": {"type": "integer", "minimum": 0}, "message_id": TEXT,
                     "text_offset": {"type": "integer", "minimum": 0}}, ["id"]),
    "ledger_remember": ("Save a durable decision, procedure, preference, fact or insight. Include a source record when known.",
                 {"title": TEXT, "body": TEXT, "kind": {"enum": ["decision", "procedure", "preference", "fact", "insight"]},
                  "tags": TEXTS, "origin": TEXT, "origin_message": TEXT, "knowledge": KNOWLEDGE}, ["title", "body"]),
    "ledger_working_memory": ("Read the Space briefing and pinned memories. Pass the project path for recent project decisions.",
                              {"project": TEXT}, []),
    "ledger_synthesize": ("Create a topic backed by 3–12 independent memory IDs from this Space.",
                          {"title": TEXT, "sources": {**TEXTS, "minItems": 3, "maxItems": 12}}, ["title", "sources"]),
}


# Accept callers that still use the names published in 0.1.0.
LEGACY_NAMES = {
    "search": "ledger_search",
    "read_record": "ledger_read",
    "remember": "ledger_remember",
    "working_memory": "ledger_working_memory",
}


def listing():
    return [{"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": properties, "required": required, "additionalProperties": False,
    }, "annotations": {"readOnlyHint": name not in ("ledger_remember", "ledger_synthesize"), "destructiveHint": False,
                       "idempotentHint": name != "ledger_synthesize"}} for name, (description, properties, required) in TOOLS.items()]


def run_tool(name, args):
    name = LEGACY_NAMES.get(name, name)
    if name == "ledger_search":
        return call("search?" + urlencode({"q": args["query"], "space": SPACE, "limit": 12,
                                           "collection": args.get("collection", ""), "source": args.get("source", ""),
                                           "mode": "hybrid", "include_history": "1" if args.get("include_history") else "0"}), timeout=14)
    if name == "ledger_working_memory":
        return call("context?" + urlencode({"space": SPACE, "project": args.get("project", "")}))
    if name == "ledger_remember":
        return call("entries", {**args, "space": SPACE, "collection": "memories", "source": "codex", "deduplicate": True})
    if name == "ledger_synthesize":
        return call("topics", {**args, "space": SPACE}, timeout=70)
    if name == "ledger_read":
        path = "entries/" + quote(args["id"], safe="")
        if args.get("message_id"):
            path += "?" + urlencode({"message_id": args["message_id"], "text_offset": args.get("text_offset", 0)})
        record = call(path)
        if record["space"] != SPACE:
            raise ValueError("Record is outside the current Space")
        if "messages" in record:
            offset = max(0, args.get("offset", 0))
            all_messages = record["messages"]
            record["messages"] = [{**item, "text": item["text"][:4000]} for item in all_messages[offset:offset + 8]]
            record["next_offset"] = offset + 8 if offset + 8 < len(all_messages) else None
        elif "message" not in record:
            record["body"] = record["body"][:12000]
        return record
    raise ValueError("Unknown tool")


def respond(request):
    method = request.get("method")
    if "id" not in request:
        return None
    identity = {"jsonrpc": "2.0", "id": request["id"]}
    params = request.get("params", {})
    if method == "initialize":
        supported = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
        version = params.get("protocolVersion")
        result = {"protocolVersion": version if version in supported else "2025-06-18",
                  "serverInfo": {"name": "memory-ledger", "version": "0.1.1"}, "capabilities": {"tools": {}}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": listing()}
    elif method == "tools/call":
        try:
            output = run_tool(params["name"], params.get("arguments") or {})
            result = {"content": [{"type": "text", "text": json.dumps(output, ensure_ascii=False)}]}
        except (OSError, ValueError, KeyError, TypeError) as error:
            result = {"content": [{"type": "text", "text": str(error)}], "isError": True}
    else:
        return {**identity, "error": {"code": -32601, "message": "Method not found"}}
    return {**identity, "result": result}


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            reply = respond(json.loads(line))
        except (ValueError, TypeError, AttributeError):
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid request"}}
        if reply is not None:
            print(json.dumps(reply, ensure_ascii=False), flush=True)
