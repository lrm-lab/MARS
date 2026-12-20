"""JSON-RPC tool dispatch shared by the legacy stdio and scoped HTTP transports."""
import json

from .read_guidance import cited, describe


SUPPORTED_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
TEXT = {"type": "string"}


BODY_PAGE_SIZE = 12000
BODY_OFFSET = {"type": "integer", "minimum": 0}
READ_HELP = (" For long bodies pass next_body_offset as body_offset and check the version on every page."
             " Read all pages before editing. Use the current version as expected_version. When supported for corrections, copy body_length into expected_body_length. Never estimate the length.")


def body_page(item, offset=0):
    """Page by Unicode code point, independent of message and file offsets."""
    body = item["body"]
    if type(offset) is not int or offset < 0 or (offset and offset >= len(body)):
        raise ValueError("Invalid body_offset")
    if len(body) <= BODY_PAGE_SIZE and offset == 0:
        return {**item, "body_length": len(body)}
    end = offset + BODY_PAGE_SIZE
    return {**item, "body": body[offset:end], "body_length": len(body), "body_offset": offset,
            "truncated": True, "next_body_offset": end if end < len(body) else None}


def respond(request, *, list_tools, call_tool, server_name):
    method = request.get("method")
    if "id" not in request:
        return None
    identity = {"jsonrpc": "2.0", "id": request["id"]}
    params = request.get("params", {})
    if method == "initialize":
        version = params.get("protocolVersion")
        result = {"protocolVersion": version if version in SUPPORTED_VERSIONS else "2025-06-18",
                  "serverInfo": {"name": server_name, "version": "0.1.1"}, "capabilities": {"tools": {}}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [describe(tool) for tool in list_tools()]}
    elif method == "tools/call":
        try:
            name, args = params["name"], params.get("arguments") or {}
            output = cited(name, args, call_tool(name, args))
            result = {"content": [{"type": "text", "text": json.dumps(output, ensure_ascii=False)}]}
        except (OSError, ValueError, KeyError, TypeError) as error:
            result = {"content": [{"type": "text", "text": str(error)}], "isError": True}
    else:
        return {**identity, "error": {"code": -32601, "message": "Method not found"}}
    return {**identity, "result": result}
