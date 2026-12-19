"""Stateless Streamable HTTP tools bound to one authorized MARS Space."""
import json
from urllib.parse import urlencode
from uuid import UUID, uuid5

from .mcp_rpc import BODY_OFFSET, READ_HELP, TEXT, body_page, respond


VERSION = {"type": "integer", "minimum": 1}
REVISION = {"id": TEXT, "action": {"type": "string", "enum": ["correct", "withdraw"]},
            "expected_version": VERSION, "expected_body_length": VERSION, "reason": TEXT, "title": TEXT, "body": TEXT}
REQUIRED = ["id", "action", "expected_version", "reason"]
HELP = ("Only on explicit instruction. Correct (full body) or withdraw a memory using version from read. "
        "Only for personal or agent corrections copy body_length into expected_body_length. "
        "Omit it for withdrawals and group proposals. On conflict re-read the same ID "
        "and reconcile changes. Never use mars_remember to retry an edit. "
        "In a group this returns a draft only. Give it to the publisher to review. Never claim it was published.")


SAVE_HELP = ("Save a new memory only. Use mars_revise for corrections. Omit request_id for automatic "
             "deduplication or supply a lowercase hyphenated UUID and reuse it on retry. "
             "After withdrawal, use a fresh UUID only for an explicit new save.")


def current_search_args(tool, args):
    """Older clients send an explicit false even when history is not advertised."""
    if tool == "mars_search" and isinstance(args, dict) and args.get("include_history") is False:
        return {key: value for key, value in args.items() if key != "include_history"}
    return args


def valid_types(args, fields):
    types = {"string": str, "boolean": bool, "integer": int}
    return all(type(value) is types[fields[k]["type"]] for k, value in args.items())


TOOLS = {
    "mars_revise": (HELP, REVISION, REQUIRED),
    "mars_search": ("Search memories. include_history is for writable personal or agent Spaces only.", {"include_history": {"type": "boolean"}, "q": {**TEXT, "maxLength": 400}}, ["q"]),
    "mars_read": ("Read one memory returned by this Space." + READ_HELP,
                  {"id": TEXT, "version": VERSION, "body_offset": BODY_OFFSET}, ["id"]),
    "mars_remember": (SAVE_HELP,
                      {"title": TEXT, "body": TEXT, "request_id": TEXT}, ["title", "body"]),
}


def request_id(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Expected a canonical UUID")
    return value


CURRENT_READ = ("Read the current record by id. Omit version and include_history. "
                "A publication revision is output only. For more text pass next_body_offset as body_offset.")
CURRENT_SEARCH = "Search current records only. Omit include_history."


def mcp_reply(request, *, space, read, write, revise, history):
    tools = dict(TOOLS) if write else {name: TOOLS[name] for name in ("mars_search", "mars_read")}
    if not history:
        for name, help_text, omit in (("mars_read", CURRENT_READ, "version"),
                                      ("mars_search", CURRENT_SEARCH, "include_history")):
            _, fields, required = tools[name]
            tools[name] = help_text, {k:v for k,v in fields.items() if k != omit}, required

    def list_tools():
        return [{"name": name, "description": tools[name][0], "inputSchema": {
            "type": "object", "properties": tools[name][1], "required": tools[name][2],
            "additionalProperties": False,
        }, "annotations": {"readOnlyHint": name not in ("mars_remember", "mars_revise"), "destructiveHint": name == "mars_revise",
                           "idempotentHint": name != "mars_revise"}} for name in tools]

    def call(name, args):
        if name not in tools:
            raise ValueError("Unknown or unauthorized MARS tool")
        args = current_search_args(name, args)
        _, properties, required = tools[name]
        if (not isinstance(args, dict) or args.keys() - properties.keys() or set(required) - args.keys()
                or not valid_types(args, properties)):
            raise ValueError("Invalid MARS tool arguments")
        if name == "mars_search":
            if len(args["q"]) > 400:
                raise ValueError("Search query is too long")
            query = {"q": args["q"], "limit": 12}
            if args.get("include_history"):
                query["include_history"] = 1
            return read(None, urlencode(query))
        if name == "mars_revise":
            return revise(request_id(args["id"]), {k:v for k,v in args.items() if k != "id"})
        if name == "mars_read":
            try:
                result = read(request_id(args["id"]), urlencode({"version": args["version"]}) if "version" in args else "")
            except KeyError:
                raise ValueError("Memory not found") from None
            return body_page(result, args.get("body_offset", 0))
        data = {key: args[key] for key in ("title", "body")}
        key = args.get("request_id")
        if key is None:
            key = str(uuid5(UUID(space), json.dumps(data, sort_keys=True)))
        result = write({**data, "request_id": request_id(key)})
        result.pop("body", None)
        return result

    return respond(request, list_tools=list_tools, call_tool=call, server_name="mars-space")
