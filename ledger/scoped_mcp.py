"""Stateless Streamable HTTP tools bound to one authorized MARS Space."""
import json
from urllib.parse import urlencode
from uuid import UUID, uuid5

from .mcp_rpc import TEXT, respond


TOOLS = {
    "mars_search": ("Search memories in this Space.", {"q": {**TEXT, "maxLength": 400}}, ["q"]),
    "mars_read": ("Read one memory returned by this Space.", {"id": TEXT}, ["id"]),
    "mars_remember": ("Save durable memory to this Space.",
                      {"title": TEXT, "body": TEXT, "request_id": TEXT}, ["title", "body"]),
}


def request_id(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Expected a canonical UUID")
    return value


def mcp_reply(request, *, space, read, write):
    names = TOOLS.keys() if write else ("mars_search", "mars_read")

    def list_tools():
        return [{"name": name, "description": TOOLS[name][0], "inputSchema": {
            "type": "object", "properties": TOOLS[name][1], "required": TOOLS[name][2],
            "additionalProperties": False,
        }, "annotations": {"readOnlyHint": name != "mars_remember", "destructiveHint": False,
                           "idempotentHint": True}} for name in names]

    def call(name, args):
        if name not in names:
            raise ValueError("Unknown or unauthorized MARS tool")
        _, properties, required = TOOLS[name]
        if (not isinstance(args, dict) or args.keys() - properties.keys() or set(required) - args.keys()
                or any(not isinstance(value, str) for value in args.values())):
            raise ValueError("Invalid MARS tool arguments")
        if name == "mars_search":
            if len(args["q"]) > 400:
                raise ValueError("Search query is too long")
            return read(None, urlencode({"q": args["q"], "limit": 12}))
        if name == "mars_read":
            try:
                result = read(request_id(args["id"]), "")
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
