"""Stdio MCP connector for explicitly selected MARS Spaces."""
import argparse
import json
import os
import secrets
from functools import partial
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import uuid

from codex_mcp import TEXT, respond, serve
from ledger.mcp_rpc import BODY_OFFSET, READ_HELP, body_page
from ledger.protocol import space_credential
from ledger.scoped_mcp import HELP, REVISION, REQUIRED, VERSION, valid_types
from ledger.personal_devices import pairing_code


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def canonical_uuid(value):
    if not isinstance(value, str) or str(uuid.UUID(value)) != value:
        raise ValueError("Expected a canonical UUID")
    return value


def endpoint(value):
    value = value.rstrip("/")
    url = urlsplit(value)
    permit_http = url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"}
    if ((url.scheme != "https" and not permit_http) or not url.hostname or url.username is not None
            or url.query or url.fragment or url.path or any(c.isspace() for c in value)):
        raise ValueError("Use an HTTPS endpoint or a loopback HTTP endpoint")
    return value


def pair(directory, origin, space):
    origin = endpoint(origin)
    space = canonical_uuid(space)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    token = "mars_" + secrets.token_urlsafe(32)
    config = {"endpoint": origin, "spaces": {"personal": {
        "id": space, "token_file": "device.token", "view": "personal", "write": False}}}
    for name, content in (("device.token", token), ("profile.json", json.dumps(config))):
        with os.fdopen(os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(content + "\n")
    return pairing_code(space, token)


class Profiles:
    def __init__(self, path):
        config = json.loads(path.read_text())
        self.endpoint = endpoint(config["endpoint"])
        self.spaces = {}
        self.routes = {}
        for alias, binding in config["spaces"].items():
            if not alias.strip() or len(alias) > 80:
                raise ValueError("Space aliases must contain 1–80 characters")
            scope = canonical_uuid(binding["id"])
            token_file = path.parent / binding["token_file"]
            write = binding.get("write", False)
            if type(write) is not bool:
                raise ValueError("A Space write option must be boolean")
            view = binding.get("view", "entries")
            if view not in ("entries", "published", "personal") or (view != "entries" and write):
                raise ValueError("Device profiles are read-only")
            self.routes[alias] = "spaces" if view == "entries" else view
            self.spaces[alias] = (scope, token_file, write)
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def tools(self):
        alias = {**TEXT, "enum": list(self.spaces)}
        writable = {**TEXT, "enum": [name for name, (_, _, write) in self.spaces.items() if write]}
        definitions = [("mars_spaces", "List this client's configured Spaces.", {}, [], True)]
        if self.spaces:
            definitions.extend([
                ("mars_search", "Search one selected MARS Space.", {"space": alias, "q": TEXT, "include_history": {"type": "boolean"}}, ["space", "q"], True),
                ("mars_read", "Read a result from the same selected Space." + READ_HELP,
                 {"space": alias, "id": TEXT, "version": VERSION, "body_offset": BODY_OFFSET},
                 ["space", "id"], True),
            ])
        if writable["enum"]:
            definitions.append(("mars_revise", HELP, {"space": writable, **REVISION}, ["space", *REQUIRED], False))
            definitions.append(("mars_remember", "Save one durable memory to a selected writable Space.",
                                {"space": writable, "title": TEXT, "body": TEXT, "request_id": TEXT},
                                ["space", "title", "body"], False))
        return [
            {"name": name, "description": description, "inputSchema": {
                "type": "object", "properties": fields, "required": required, "additionalProperties": False,
            }, "annotations": {"readOnlyHint": readonly, "destructiveHint": name == "mars_revise", "idempotentHint": name != "mars_revise"}}
            for name, description, fields, required, readonly in definitions
        ]

    def request(self, path, token_file, data=None):
        token = space_credential(token_file)
        request = Request(self.endpoint + path, headers={
            "Authorization": "Bearer " + token, "Content-Type": "application/json",
        }, data=None if data is None else json.dumps(data, ensure_ascii=False).encode())
        try:
            with self.opener.open(request, timeout=8) as response:
                return json.load(response)
        except HTTPError as error:
            error.close()
            if error.code == 409 and data and "request_id" in data:
                raise ValueError("Create conflict. Check for a changed request or withdrawn record. "
                                 "Use a new request_id only for an explicit new save (HTTP 409)") from None
            raise ValueError(f"MARS rejected the request (HTTP {error.code})") from None

    def call(self, tool, args):
        specs = {spec["name"]: spec["inputSchema"] for spec in self.tools()}
        if tool not in specs:
            raise ValueError("Unknown MARS tool")
        schema = specs[tool]
        if (not isinstance(args, dict) or args.keys() - schema["properties"].keys()
                or set(schema["required"]) - args.keys() or not valid_types(args, schema["properties"])):
            raise ValueError("Invalid MARS tool parameters")
        if tool == "mars_spaces":
            return {"spaces": list(self.spaces)}
        alias = args["space"]
        if alias not in self.spaces:
            raise ValueError("Choose a configured Space")
        space, token_file, writable = self.spaces[alias]
        namespace = self.routes[alias]
        path = f"/v1/{namespace}/{space}/entries"
        if not writable and (args.get("include_history") or "version" in args or tool == "mars_revise"):
            raise ValueError("Revision access requires a writable Space")
        if tool == "mars_search":
            params = {"q": args["q"], "limit": 12}
            if args.get("include_history"):
                params["include_history"] = 1
            result = self.request(path + "?" + urlencode(params), token_file)
        elif tool == "mars_revise":
            result = self.request(path + "/" + canonical_uuid(args["id"]) + "/revise", token_file,
                                  {k:v for k,v in args.items() if k not in ("space","id")})
        elif tool == "mars_read":
            suffix = "?" + urlencode({"version": args["version"]}) if "version" in args else ""
            result = self.request(path + "/" + canonical_uuid(args["id"]) + suffix, token_file)
            result = body_page(result, args.get("body_offset", 0))
        else:
            if not writable:
                raise ValueError("Choose a writable Space")
            data = {"title": args["title"], "body": args["body"]}
            key = args.get("request_id")
            if key is None:
                key = str(uuid.uuid5(uuid.UUID(space), json.dumps(data, sort_keys=True)))
            result = self.request(path, token_file, {"request_id": canonical_uuid(key), **data})
            result.pop("body", None)
        return {**result, "space_alias": alias}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--profile", type=Path)
    mode.add_argument("--pair", nargs=3, metavar=("ORIGIN", "SPACE", "NEW_DIRECTORY"),
                      help="Create an isolated read-only profile. Confirm the device code in MARS.")
    args = parser.parse_args()
    try:
        if args.pair:
            origin, space, directory = args.pair
            print(pair(Path(directory).expanduser(), origin, space))
            return
        profiles = Profiles(args.profile)
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as error:
        parser.exit(1, f"Unable to load MARS profile ({type(error).__name__})\n")
    serve(partial(respond, list_tools=profiles.tools, call_tool=profiles.call, server_name="mars-spaces"))


if __name__ == "__main__":
    main()
