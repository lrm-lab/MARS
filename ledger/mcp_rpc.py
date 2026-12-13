"""JSON-RPC tool dispatch shared by the legacy stdio and scoped HTTP transports."""
import json


SUPPORTED_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
TEXT = {"type": "string"}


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
        result = {"tools": list_tools()}
    elif method == "tools/call":
        try:
            output = call_tool(params["name"], params.get("arguments") or {})
            result = {"content": [{"type": "text", "text": json.dumps(output, ensure_ascii=False)}]}
        except (OSError, ValueError, KeyError, TypeError) as error:
            result = {"content": [{"type": "text", "text": str(error)}], "isError": True}
    else:
        return {**identity, "error": {"code": -32601, "message": "Method not found"}}
    return {**identity, "result": result}
