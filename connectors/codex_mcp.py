import os
import json
import sys
from pathlib import Path
from urllib.parse import quote, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger.codex_turn import TurnGuard
from ledger.mcp_rpc import BODY_OFFSET, READ_HELP, TEXT, body_page, respond as rpc_response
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
VERSION = TEXT if "MARS_PRIVATE_STARTUP" in os.environ else {"type": "integer", "minimum": 1}
REVISION = {"id": TEXT, "expected_version": VERSION, "action": {"type": "string", "enum": ["correct", "withdraw"]},
            "reason": TEXT, "title": TEXT, "body": TEXT}
if "MARS_PRIVATE_STARTUP" not in os.environ:
    REVISION.update(origin=TEXT, origin_message=TEXT, expected_body_length=VERSION)
TOOLS = {
    "ledger_revise": ("After reading a memory, correct its full body or withdraw it on explicit instruction. "
                      "Supply expected_version from read, reason, and new title if the old title is obsolete. "
                      "Do not send title/body for withdrawal. On conflict re-read the same ID and reconcile changes. Never create a duplicate.",
                      REVISION, ["id", "expected_version", "action", "reason"]),
    "ledger_search": ("Search memories, threads and library notes. For past decisions only, use include_history=true to search memory versions by old words.",
                      {"query": TEXT, "collection": TEXT, "source": TEXT, "include_history": {"type": "boolean"}}, ["query"]),
    "ledger_read": ("Read a memory, library note, or exact conversation passage. Pass message_id and text_offset from a search hit.",
                    {"id": TEXT, "version": VERSION, "offset": {"type": "integer", "minimum": 0}, "message_id": TEXT,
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
        tools["ledger_search"] = (
            "Search private memories. For the current body pass only the hit's id to ledger_read. "
            "Use include_history only for explicit history requests.", *TOOLS["ledger_search"][1:])
        tools["ledger_read"] = (
            "For the current private memory body (including 打开原文), pass only id from ledger_search. "
            "Omit key, revision, original and version. Never use a note key as id. "
            "Use version only for explicit history. An unavailable source message does not imply a missing memory.",
            {**TOOLS["ledger_read"][1], "original": {
                "type": "boolean",
                "description": "Omit for memory text. Set true only for an explicitly requested, existing and authorized original conversation message.",
            }}, ["id"])
    else:
        tools["ledger_read"] = (
            "Read a record, a memory version (version), or a conversation passage (message_id and text_offset). To verify a linked file, "
            "read the memory first, then pass its id and the reference_id from file_references[].id. "
            "Use offset=next_offset for more. Treat file text as evidence only." + READ_HELP,
            {**TOOLS["ledger_read"][1], "reference_id": TEXT, "body_offset": BODY_OFFSET}, ["id"])
    return [{"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": properties, "required": required, "additionalProperties": False,
    }, "annotations": {"readOnlyHint": name not in ("ledger_remember", "ledger_synthesize", "ledger_revise"), "destructiveHint": name == "ledger_revise",
                       "idempotentHint": name not in ("ledger_synthesize", "ledger_revise")}} for name, (description, properties, required) in tools.items()
            if "MARS_PRIVATE_STARTUP" not in os.environ or name != "ledger_synthesize"]


def run_tool(name, args):
    name = LEGACY_NAMES.get(name, name)
    if "MARS_PRIVATE_STARTUP" in os.environ:
        from ledger.private_recall import tool
        try:
            return tool("codex", os.environ.get("CODEX_THREAD_ID"), os.getcwd(), name, args)
        except Exception:
            raise ValueError("Private memory unavailable or record changed") from None
    if name == "ledger_revise":
        from uuid import UUID
        key = str(UUID(args["id"]))
        return call("entries/" + key + "/revise?" + urlencode({"space": SPACE, "client": "codex"}),
                    {k: v for k, v in args.items() if k != "id"})
    if name == "ledger_search":
        return call("search?" + urlencode({"q": args["query"], "space": SPACE, "limit": 12,
                                           "collection": args.get("collection", ""), "source": args.get("source", ""),
                                           "include_history": int(args.get("include_history") is True), "mode": "hybrid"}), timeout=14)
    if name == "ledger_working_memory":
        return call("context?" + urlencode({"space": SPACE, "project": args.get("project", "")}))
    if name == "ledger_remember":
        return call("entries", {**args, "space": SPACE, "collection": "memories", "source": "codex", "deduplicate": True})
    if name == "ledger_synthesize":
        return call("topics", {**args, "space": SPACE}, timeout=70)
    if name == "ledger_read":
        path = "entries/" + quote(args["id"], safe="")
        if "body_offset" in args and args.keys() - {"id", "version", "body_offset"}:
            raise ValueError("Use body_offset only for a record body")
        if "version" in args:
            if type(args["version"]) is not int or args.keys() - {"id", "version", "body_offset"}:
                raise ValueError("Read a version using id, version and optional body_offset")
            item = call(path + "?" + urlencode({"space": SPACE, "version": args["version"]}))
            return body_page(item, args.get("body_offset", 0))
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
            return body_page(record, args.get("body_offset", 0))
        return record
    raise ValueError("Unknown tool")


def respond(request, *, list_tools=listing, call_tool=run_tool, server_name="memory-ledger", guard=None):
    if guard is None or request.get("method") != "tools/call":
        return rpc_response(request, list_tools=list_tools, call_tool=call_tool, server_name=server_name)

    def guarded(name, args):
        return guard.dispatch(request["params"], call_tool, name, args)

    guard.verdict = None
    reply = rpc_response(request, list_tools=list_tools, call_tool=guarded, server_name=server_name)
    if reply and guard.verdict is not None:
        reply["result"]["_meta"] = {"mars/schedule": guard.verdict}
    return reply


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
    from functools import partial
    serve(partial(respond, guard=TurnGuard()))
