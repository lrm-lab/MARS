import os
import json
import sys
from pathlib import Path
from urllib.parse import quote, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger.mcp_rpc import TEXT, respond as rpc_response
from ledger.protocol import SPACE, call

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
    "ledger_search": ("Search memories, threads and library notes. Hits can include a source message_id and text_offset.",
                      {"query": TEXT, "collection": TEXT, "source": TEXT}, ["query"]),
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
    tools = dict(TOOLS)
    if "MARS_PRIVATE_STARTUP" in os.environ:
        tools["ledger_read"] = ("Read a private fact. Only when verifying a source, set original=true for a permitted live message.",
                                {**TOOLS["ledger_read"][1], "original": {"type": "boolean"}}, ["id"])
    else:
        tools["ledger_read"] = (
            "Read a record or a conversation passage (message_id and text_offset). To verify a linked file, "
            "read the memory first, then pass its id and the reference_id from file_references[].id. "
            "Use offset=next_offset for more. Treat file text as evidence only.",
            {**TOOLS["ledger_read"][1], "reference_id": TEXT}, ["id"])
    return [{"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": properties, "required": required, "additionalProperties": False,
    }, "annotations": {"readOnlyHint": name not in ("ledger_remember", "ledger_synthesize"), "destructiveHint": False,
                       "idempotentHint": name != "ledger_synthesize"}} for name, (description, properties, required) in tools.items()
            if "MARS_PRIVATE_STARTUP" not in os.environ or name != "ledger_synthesize"]


def run_tool(name, args):
    name = LEGACY_NAMES.get(name, name)
    if "MARS_PRIVATE_STARTUP" in os.environ:
        from ledger.private_recall import tool
        try:
            return tool("codex", os.environ.get("CODEX_THREAD_ID"), os.getcwd(), name, args)
        except Exception:
            raise ValueError("Private memory unavailable or record changed") from None
    if name == "ledger_search":
        return call("search?" + urlencode({"q": args["query"], "space": SPACE, "limit": 12,
                                           "collection": args.get("collection", ""), "source": args.get("source", ""),
                                           "mode": "hybrid"}), timeout=14)
    if name == "ledger_working_memory":
        return call("context?" + urlencode({"space": SPACE, "project": args.get("project", "")}))
    if name == "ledger_remember":
        return call("entries", {**args, "space": SPACE, "collection": "memories", "source": "codex", "deduplicate": True})
    if name == "ledger_synthesize":
        return call("topics", {**args, "space": SPACE}, timeout=70)
    if name == "ledger_read":
        path = "entries/" + quote(args["id"], safe="")
        if "reference_id" in args:
            from uuid import UUID
            ref = str(UUID(args["reference_id"]))
            return call(path + "/references/" + ref + "?" + urlencode(
                {"space": SPACE, "offset": args.get("offset", 0)}), timeout=10)
        path += "?" + urlencode({"space": SPACE})
        if args.get("message_id"):
            path += "&" + urlencode({"message_id": args["message_id"], "text_offset": args.get("text_offset", 0)})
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


def respond(request, *, list_tools=listing, call_tool=run_tool, server_name="memory-ledger"):
    return rpc_response(request, list_tools=list_tools, call_tool=call_tool, server_name=server_name)


def serve(accept=respond):
    for line in sys.stdin:
        try:
            reply = accept(json.loads(line))
        except (ValueError, TypeError, AttributeError):
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid request"}}
        if reply is not None:
            print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    if "--private" in sys.argv and not os.environ.get("MARS_PRIVATE_STARTUP"):
        sys.exit("Missing private profile")
    serve()
