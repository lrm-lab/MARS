"""Stateless Streamable HTTP tools bound to one authorized MARS Space."""
import json
from urllib.parse import urlencode
from uuid import UUID, uuid5

from .mcp_rpc import TEXT, respond


VERSION = {"type": "integer", "minimum": 1}
REVISION = {"id": TEXT, "action": {"type": "string", "enum": ["correct", "withdraw"]},
            "expected_version": VERSION, "reason": TEXT, "title": TEXT, "body": TEXT}
REQUIRED = ["id", "action", "expected_version", "reason"]
HELP = ("Only on explicit instruction. Correct (full body) or withdraw a memory using version from read. "
        "In a group this returns a draft only. Give it to the publisher to review. Never claim it was published.")


def valid_types(args, fields):
    types = {"string": str, "boolean": bool, "integer": int}
    return all(type(value) is types[fields[k]["type"]] for k, value in args.items())


TOOLS = {
    "mars_revise": (HELP, REVISION, REQUIRED),
    "mars_search": ("Search memories. include_history is for writable personal or agent Spaces only.", {"include_history": {"type": "boolean"}, "q": {**TEXT, "maxLength": 400}}, ["q"]),
    "mars_read": ("Read one memory returned by this Space.", {"id": TEXT, "version": VERSION}, ["id"]),
    "mars_remember": ("Save durable memory to this Space.",
                      {"title": TEXT, "body": TEXT, "request_id": TEXT}, ["title", "body"]),
}


def request_id(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Expected a canonical UUID")
    return value


def mcp_reply(request, *, space, read, write, revise):
    names = TOOLS.keys() if write else ("mars_search", "mars_read")

    def list_tools():
        return [{"name": name, "description": TOOLS[name][0], "inputSchema": {
            "type": "object", "properties": TOOLS[name][1], "required": TOOLS[name][2],
            "additionalProperties": False,
        }, "annotations": {"readOnlyHint": name not in ("mars_remember", "mars_revise"), "destructiveHint": name == "mars_revise",
                           "idempotentHint": name != "mars_revise"}} for name in names]

    def call(name, args):
        if name not in names:
            raise ValueError("Unknown or unauthorized MARS tool")
        _, properties, required = TOOLS[name]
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
            result["body"] = result["body"][:12000]
            return result
        data = {key: args[key] for key in ("title", "body")}
        key = args.get("request_id")
        if key is None:
            key = str(uuid5(UUID(space), json.dumps(data, sort_keys=True)))
        result = write({**data, "request_id": request_id(key)})
        result.pop("body", None)
        return result

    return respond(request, list_tools=list_tools, call_tool=call, server_name="mars-space")
