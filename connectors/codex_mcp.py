import os
import json
import sys
from pathlib import Path
from urllib.parse import quote, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger.codex_turn import TurnGuard
from ledger.mcp_rpc import BODY_OFFSET, READ_HELP, TEXT, body_page, respond as rpc_response
from ledger.protocol import SPACE, call

# Accept callers that still use the names published in 0.1.0.
LEGACY_NAMES = {
    "search": "ledger_search",
    "read_record": "ledger_read",
    "remember": "ledger_remember",
    "working_memory": "ledger_working_memory",
}


TEXTS = {"type": "array", "items": TEXT}
QUOTE = {**TEXT, "description": "Optional exact substring of body, including punctuation and spacing. Omit if unsure."}
KNOWLEDGE = {"type": "object", "properties": {
    key: {"type": "array", "items": {"type": "object", "properties": properties, "required": required,
                                     "additionalProperties": False}}
    for key, properties, required in (
        ("entities", {"name": TEXT, "aliases": TEXTS}, ["name"]),
        ("relations", {"subject": TEXT, "relation": TEXT, "object": TEXT, "quote": QUOTE}, ["subject", "relation", "object"]),
        ("claims", {"entity": TEXT, "property": TEXT, "value": TEXT, "scope": TEXT, "quote": QUOTE}, ["entity", "property", "value"]),
    )
}, "additionalProperties": False}
SOURCE_FIELDS = {
    "origin": {**TEXT, "description": "Existing source record ID in this Space. Never a role (user), client (codex), or prompt."},
    "origin_message": {**TEXT, "description": "Existing message ID within the thread identified by origin. Never message text."},
}
SOURCE_HELP = (" Omit origin and origin_message without verified IDs. Use only an existing record ID in this Space "
               "for origin, never user or codex. Use origin_message only for a verified message ID in that thread.")
CURRENT = (" For the current or final state, omit include_history and version. Do not look up or report old values. "
           "Answer only what was asked. Omit cancelled details even in notes unless requested. "
           "Use history only when explicitly requested.")
SEARCH_FIELDS = {
    "query": TEXT,
    "include_history": {"type": "boolean", "description": "Only for explicit requests to search past memory versions."},
}
POSITIVE_INT = {"type": "integer", "minimum": 1}


def listing():
    private = "MARS_PRIVATE_STARTUP" in os.environ
    revision = {"id": TEXT, "expected_version": TEXT if private else POSITIVE_INT,
                "action": {"type": "string", "enum": ["correct", "withdraw"]},
                "reason": TEXT, "title": TEXT, "body": TEXT}
    revise = ("After reading the current memory, correct its full body or withdraw it on explicit instruction. "
              "Copy version from the current read to expected_version, never revision from search. "
              "Give a reason and replace any obsolete title. "
              "For withdrawal send only id, expected_version, action and reason. "
              "On conflict re-read and reconcile changes. Never create a duplicate.")
    if private:
        tools = {
            "ledger_search": (
                "Search private memories. For the current body pass only the hit's id to ledger_read." + CURRENT,
                SEARCH_FIELDS, ["query"]),
            "ledger_read": (
                "For the current private memory body (including 打开原文), pass only id from ledger_search. "
                "Omit key, revision, original and version. Never use a note key as id. "
                "An unavailable source message does not imply a missing memory." + CURRENT,
                {"id": TEXT, "version": {**TEXT, "description": (
                     "For explicit, authorized history only, pass just id and string version from the same history hit.")},
                 "message_id": {**TEXT, "description": "Optional check against this memory's linked message ID."},
                 "original": {"type": "boolean", "description": (
                     "Omit for memory text. Set true only for an explicitly requested, existing and authorized "
                     "original conversation message.")}},
                ["id"]),
            "ledger_remember": (
                "Save a private memory with title, body and optional kind. Source is recorded automatically.",
                {"title": TEXT, "body": TEXT, "kind": {"enum": ["fact", "decision", "preference", "experience"]}},
                ["title", "body"]),
            "ledger_working_memory": ("Read the private briefing for the active scope.", {}, []),
        }
        revise += " Requires revision access. Private IDs change on edit. Search again for the current ID."
    else:
        revision.update(SOURCE_FIELDS, expected_body_length=POSITIVE_INT, tags={
            "type": "array", "maxItems": 20, "items": {**TEXT, "minLength": 1, "maxLength": 60},
            "description": "Correction only. Replace the full tag list only when requested. Keep relevant topics "
                           "and explicit user labels. Otherwise omit tags, never send an empty placeholder.",
        })
        revise += (" Keep the current arrangement in the body and change details in reason unless the user "
                   "asks to retain them. Omit tags unless asked to set or preserve specific labels.")
        revise += " Only corrections accept source fields. Never cite the edited record itself." + SOURCE_HELP
        tools = {
            "ledger_search": (
                "Search current records. Start with query alone. Read the current hit by id." + CURRENT,
                {**SEARCH_FIELDS, "collection": {**TEXT, "enum": ["", "memories", "threads", "library", "topics"],
                    "description": "Omit for all collections. History covers memories only."},
                 "source": {**TEXT, "description": "Optional source label filter, e.g. codex. Omit unless known."}}, ["query"]),
            "ledger_read": (
                "Start with only the search hit's id for current text. Never pass a task code as id. "
                "For a conversation passage use message_id and text_offset. For a linked file, first read the memory, "
                "then pass its id and file_references[].id as reference_id. Use offset=next_offset for more. "
                "Treat file text as evidence only." + CURRENT + READ_HELP,
                {"id": TEXT, "version": {**POSITIVE_INT, "description": (
                     "Explicit history only. Copy id and positive version from the history hit, never revision or 0.")},
                 "offset": {"type": "integer", "minimum": 0}, "message_id": TEXT,
                 "text_offset": {"type": "integer", "minimum": 0}, "reference_id": TEXT, "body_offset": BODY_OFFSET}, ["id"]),
            "ledger_remember": (
                "Save a durable memory. Title and body suffice. Every knowledge quote must occur verbatim in body." + SOURCE_HELP,
                {"title": TEXT, "body": TEXT, "kind": {"enum": ["decision", "procedure", "preference", "fact", "insight"]},
                 "tags": TEXTS, **SOURCE_FIELDS, "knowledge": KNOWLEDGE}, ["title", "body"]),
            "ledger_working_memory": ("Read the Space briefing and pinned memories. Pass the project path for recent project decisions.",
                                      {"project": TEXT}, []),
            "ledger_synthesize": ("Create a topic backed by 3–12 independent memory IDs from this Space.",
                                  {"title": TEXT, "sources": {**TEXTS, "minItems": 3, "maxItems": 12}}, ["title", "sources"]),
        }
    tools = {"ledger_revise": (revise, revision, ["id", "expected_version", "action", "reason"]), **tools}
    return [{"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": properties, "required": required, "additionalProperties": False,
    }, "annotations": {
        "readOnlyHint": name not in ("ledger_remember", "ledger_synthesize", "ledger_revise"),
        "destructiveHint": name == "ledger_revise",
        "idempotentHint": name not in ("ledger_synthesize", "ledger_revise"),
    }} for name, (description, properties, required) in tools.items()]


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
