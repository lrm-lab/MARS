"""Stdio MCP connector for explicitly selected MARS Spaces."""
import argparse
import json
import os
import re
import secrets
import sys
import time
from functools import partial
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import uuid

from codex_mcp import TEXT, TurnGuard, respond, serve
from ledger.mcp_rpc import BODY_OFFSET, READ_HELP, body_page
from ledger.protocol import space_credential
from ledger.scoped_mcp import (CURRENT_READ, CURRENT_SEARCH, HELP, REVISION, REQUIRED, SAVE_HELP, VERSION,
                               current_search_args, valid_types)
from ledger import published_pairing
from ledger.personal_devices import pairing_code, writer_code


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


def pair(directory, origin, space, *, write=False):
    origin = endpoint(origin)
    space = canonical_uuid(space)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    token = "mars_" + secrets.token_urlsafe(32)
    config = {"endpoint": origin, "spaces": {"personal": {
        "id": space, "token_file": "device.token", "view": "personal-write" if write else "personal", "write": write}}}
    for name, content in (("device.token", token), ("profile.json", json.dumps(config))):
        with os.fdopen(os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(content + "\n")
    return writer_code(space, token) if write else pairing_code(space, token)


def save_profile(directory, token, config):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    created = []
    try:
        for name, data in (("device.token", token), ("profile.json", json.dumps(config))):
            path = directory / name
            with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
                created.append(path)
                f.write(data + "\n")
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        directory.rmdir()
        raise
    profile = directory / "profile.json"
    return profile


def pair_published(origin, space, directory, browser=None):
    """Wait for a signed-in member to approve this device. Never print its key."""
    origin = endpoint(origin)
    space = canonical_uuid(space)
    if directory is None:
        directory = Path.home() / ".config/mars" / ("group-" + str(uuid.uuid4()))
    directory = directory.expanduser().absolute()
    if directory.exists() or directory.is_symlink():
        raise FileExistsError(directory)
    token = "mars_" + secrets.token_urlsafe(32)
    url = f"{origin}/v1/published/{space}/pairing"
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def fetch(suffix=""):
        request = Request(url + suffix, headers={"Authorization": "Bearer " + token})
        with opener.open(request, timeout=8) as response:
            result = json.loads(response.read(4096))
            if response.status != 200 or not isinstance(result, dict):
                raise ValueError("Unexpected pairing response")
            return result

    challenge = fetch()
    code = challenge["code"]
    expected = published_pairing.fingerprint(space, token)
    if (not isinstance(code, str) or type(challenge["expires"]) is not int or
            not re.fullmatch(r"G1\." + re.escape(space) + r"\." + str(challenge["expires"])
                             + r"\." + expected + r"\.[a-f0-9]{64}", code)):
        raise ValueError("Unexpected pairing code")
    deadline = time.monotonic() + published_pairing.TTL
    if browser:
        from device_browser import launch
        launch(origin, browser, code)
    else:
        print("Confirm this code privately in the group's Clients page within 10 minutes.", file=sys.stderr)
        print(code, flush=True)
    while time.monotonic() < deadline:
        try:
            grant = fetch("?status=1")
        except HTTPError as error:
            error.close()
            if error.code != 403:
                raise
            time.sleep(2)
            continue
        if (grant.get("space") != space or grant.get("role") != "published" or
                canonical_uuid(grant["credential"]) != published_pairing.device_id(expected)):
            raise ValueError("Unexpected device authorization")
        config = {"endpoint": origin, "spaces": {"project": {
            "id": space, "token_file": "device.token", "view": "published", "write": False}}}
        profile = save_profile(directory, token, config)
        receipt = {"space": space, "role": "published", "credential": grant["credential"],
                   "profile": str(profile)}
        if browser:
            try:
                receipt["readback"] = verify_publication(profile, space)
            except (OSError, ValueError, KeyError, IndexError, TypeError):
                receipt["readback"] = "failed"
        print(json.dumps(receipt), flush=True)
        if receipt.get("readback") == "failed":
            sys.exit("Profile saved. Readback failed. Check access before retrying.")
        return
    raise TimeoutError("Device approval timed out")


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
            if view == "personal-write":
                if not write or len(config["spaces"]) != 1:
                    raise ValueError("Keep a writable personal device in its own profile")
            elif view not in ("entries", "published", "personal") or (view != "entries" and write):
                raise ValueError("Device profiles are read-only")
            self.routes[alias] = "spaces" if view == "entries" else view
            self.spaces[alias] = (scope, token_file, write)
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def tools(self):
        alias = {**TEXT, "enum": list(self.spaces)}
        writable = {**TEXT, "enum": [name for name, (_, _, write) in self.spaces.items() if write]}
        device = "personal-write" in self.routes.values()
        definitions = [("mars_spaces", "List this client's configured Spaces.", {}, [], True)]
        if self.spaces:
            search = {"space": alias, "q": TEXT}
            read = {"space": alias, "id": TEXT, "body_offset": BODY_OFFSET}
            search_help, read_help = CURRENT_SEARCH, CURRENT_READ
            if device:
                scope = (" Selected personal Space only. Product and development scope labels "
                         "are Agent-specific preferences, never general defaults. No local fallback.")
                search_help += scope
                read_help += scope + READ_HELP
            if writable["enum"] and not device:
                search["include_history"] = {"type": "boolean"}
                read["version"] = VERSION
                limits = (" Omit version and include_history for read-only and group Spaces. "
                          "Use them only for writable personal or agent history. "
                          "A publication revision is output only.")
                search_help = "Search one selected Space." + limits
                read_help = "Read the current result by id." + limits + READ_HELP
            definitions.extend([
                ("mars_search", search_help, search, ["space", "q"], True),
                ("mars_read", read_help, read, ["space", "id"], True),
            ])
        if writable["enum"]:
            policy = ("Only on explicit request. Selected cloud personal Space only. "
                      "No chat capture, history, team sharing or fallback to another store. "
                      "Edit direct notes only. An Agent note requires explicit owner approval for a single correction of that version. Stop on access errors. " if device else "")
            definitions.append(("mars_revise", policy + HELP, {"space": writable, **REVISION}, ["space", *REQUIRED], False))
            definitions.append(("mars_remember", policy + SAVE_HELP,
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
            if path.startswith("/v1/personal-write/") and error.code in (401, 403, 404):
                raise ValueError(f"Personal device or note unavailable (HTTP {error.code}). "
                                 "Check the selected Space and device approval. Stop. Do not save elsewhere.") from None
            if error.code == 409 and data and "request_id" in data:
                raise ValueError("Create conflict. Check for a changed request or withdrawn record. "
                                 "Use a new request_id only for an explicit new save (HTTP 409)") from None
            if error.code == 409 and path.endswith("/revise"):
                raise ValueError("Revision conflict (HTTP 409). Re-read the same ID with mars_read, "
                                 "check the current version and body_length and reconcile changes. "
                                 "Do not create a new entry.") from None
            if path.startswith("/v1/personal-write/"):
                raise ValueError(f"Personal device request failed (HTTP {error.code}). Do not save elsewhere.") from None
            raise ValueError(f"MARS rejected the request (HTTP {error.code})") from None
        except (OSError, json.JSONDecodeError):
            raise ValueError("MARS result unknown. Check the same Space before retrying. "
                             "Reuse the same create request_id. Do not save elsewhere.") from None

    def call(self, tool, args):
        specs = {spec["name"]: spec["inputSchema"] for spec in self.tools()}
        if tool not in specs:
            raise ValueError("Unknown MARS tool")
        args = current_search_args(tool, args)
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
        if not writable and ("include_history" in args or "version" in args or tool == "mars_revise"):
            raise ValueError("Read-only Space. Retry by id without version or include_history")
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


def verify_publication(profile, space):
    """Use the saved profile. Only release checked identifiers, never record text."""
    client = Profiles(profile)
    items = client.call("mars_search", {"space": "project", "q": ""})["items"]
    if items == []:
        return "empty"
    hit = items[0]
    key = canonical_uuid(hit["id"])
    detail = client.call("mars_read", {"space": "project", "id": key})
    version = detail["provenance"]["revision"]
    expected = {"space": space, "entry": key, "revision": version}
    if (type(version) is not int or version < 1 or detail["id"] != key or
            hit["provenance"] != expected or detail["provenance"] != expected):
        raise ValueError("Publication changed during verification")
    return expected


def first_connection(client, target, directory, manual):
    """Complete an explicit connection. The normal local library remains untouched."""
    from device_browser import launch
    if client not in ("Pi", "Codex"):
        raise ValueError("Choose Pi or Codex")
    parsed = urlsplit(target)
    group = workspace = None
    if parsed.fragment:
        match = re.fullmatch(r"/join/([a-f0-9-]{36})/([a-f0-9-]{36})", parsed.fragment)
        if not match or parsed.path != "/app/" or parsed.query:
            raise ValueError("Use a MARS invitation")
        workspace, group = map(canonical_uuid, match.groups())
        target = parsed._replace(path="", fragment="").geturl()
    origin = endpoint(target)
    device = None if group else secrets.token_hex(5)
    named = device and directory is None
    if directory is None:
        directory = Path.home()/".config/mars"/("cloud-"+(device or str(uuid.uuid4())))
    directory = directory.expanduser().absolute()
    if directory.exists() or directory.is_symlink():
        raise FileExistsError(directory)
    token = "mars_" + secrets.token_urlsafe(32)
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def post(**fields):
        request = Request(origin+"/v1/device-connect", data=json.dumps(fields).encode(),
                          headers={"Authorization":"Bearer "+token, "Content-Type":"application/json"})
        with opener.open(request, timeout=8) as response:
            return json.loads(response.read(4096))

    fields = dict(client=client, group=group, workspace=workspace)
    if device:
        fields["device"] = device
    request = post(**fields)
    ticket, expires = request["ticket"], request["expires"]
    if not re.fullmatch("[a-zA-Z0-9_-]{43}", ticket) or type(expires) is not int or not time.time() < expires <= time.time()+610:
        raise ValueError("Invalid connection")
    fragment = f"{client}&ticket={ticket}&until={expires}"
    if group:
        fragment += "&workspace="+workspace+"&group="+group
    if device:
        fragment += "&device="+device
    name = client + (" "+device if device else "")
    print("连接 MARS 云端 ·", name, "· 请在浏览器核对设备和权限，Ctrl+C 取消。", file=sys.stderr, flush=True)
    try:
        launch(origin, client, fragment, connect=True, manual=manual)
        while time.time() < expires:
            grant = post(ticket=ticket, action="poll")
            if grant.get("state") == "cancelled":
                print("已取消，继续使用本机库。", file=sys.stderr)
                return
            if grant.get("state") == "approved":
                break
            time.sleep(1)
        else:
            raise TimeoutError()
    except (OSError, KeyboardInterrupt):
        try:
            post(ticket=ticket, action="cancel")
        except OSError:
            pass
        raise
    alias, view = ("project","published") if group else ("personal","personal")
    space = canonical_uuid(grant["space"])
    write = bool(device and grant["role"] == "personal-write")
    if write:
        view = "personal-write"
    if (group and group != space) or grant["role"] != view or grant["name"] != name:
        raise ValueError("Unexpected scope")
    credential = canonical_uuid(grant["credential"])
    config = {"endpoint":origin, "spaces":{alias:dict(id=space, view=view, write=write, token_file="device.token")}}
    if named:
        config["connection"] = dict(client=client, device=device, credential=credential)
    profile = save_profile(directory, token, config)
    try:
        if group:
            result = verify_publication(profile, space)
        else:
            result = verify_personal(profile, space)
    except (OSError, KeyError, TypeError, ValueError, IndexError):
        result = "failed"
    receipt = dict(space=space, role=view, credential=credential, profile=str(profile), readback=result)
    if named:
        receipt["connection"] = device
    print(json.dumps(receipt))
    if result == "failed":
        sys.exit("已保存配置，回读未通过。请核对客户端权限。")
    import shlex
    option = ["--connection", device] if named else [
        "--personal-write-profile" if write else "--cloud-profile", shlex.quote(str(profile))]
    print("下次使用 / Open with: mars", client.lower(), *option, file=sys.stderr)


def verify_personal(profile, space):
    client = Profiles(profile)
    items = client.call("mars_search", {"space":"personal", "q":""})["items"]
    if not items:
        return "empty"
    hit = items[0]
    key = canonical_uuid(hit["id"])
    detail = client.call("mars_read", {"space":"personal","id":key})
    version = detail["version"]
    if (type(version) is not int or version < 1 or hit["version"] != version or detail["id"] != key
            or hit["space"] != space or detail["space"] != space):
        raise ValueError("Personal record changed")
    return dict(space=space, entry=key, revision=version)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--connect", nargs=2, metavar=("CLIENT", "ORIGIN_OR_GROUP_LINK"))
    parser.add_argument("--manual", action="store_true", help="Show a local one-use URL")
    mode.add_argument("--profile", type=Path)
    mode.add_argument("--pair", nargs=3, metavar=("ORIGIN", "SPACE", "NEW_DIRECTORY"),
                      help="Create an isolated read-only profile. Confirm the device code in MARS.")
    mode.add_argument("--pair-write", nargs=3, metavar=("ORIGIN", "SPACE", "NEW_DIRECTORY"),
                      help="Create a separate personal write profile. Requires explicit owner approval in MARS.")
    mode.add_argument("--pair-published", nargs=2, metavar=("ORIGIN", "GROUP"),
                      help="Confirm a device in the browser, then save a published-only profile.")
    parser.add_argument("--directory", type=Path, help="New private directory for --pair-published")
    parser.add_argument("--browser", choices=("Pi", "Codex"),
                        help="Open local confirmation and verify one publication without printing the code.")
    args = parser.parse_args()
    if args.connect:
        try:
            first_connection(*args.connect, args.directory, args.manual)
        except (OSError, KeyError, TypeError, ValueError, KeyboardInterrupt) as error:
            parser.exit(1, f"连接已停止 ({type(error).__name__})。请核对客户端授权，可继续使用本机库。\n")
        return
    if args.manual:
        parser.error("--manual requires --connect")
    if args.pair_published:
        try:
            pair_published(*args.pair_published, args.directory, args.browser)
        except FileExistsError:
            parser.exit(1, "Choose a new directory. Existing configuration was not replaced. Check Clients for unused grants.\n")
        except (OSError, KeyError, TypeError, ValueError, KeyboardInterrupt) as error:
            parser.exit(1, f"Pairing stopped ({type(error).__name__}). Check Clients and disconnect "
                           "any unused grant before retrying with a fresh code.\n")
        return
    if args.directory or args.browser:
        parser.error("--directory and --browser require --pair-published")
    try:
        if args.pair or args.pair_write:
            origin, space, directory = args.pair or args.pair_write
            print(pair(Path(directory).expanduser(), origin, space, write=bool(args.pair_write)))
            return
        profiles = Profiles(args.profile)
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as error:
        parser.exit(1, f"Unable to load MARS profile ({type(error).__name__})\n")
    serve(partial(respond, list_tools=profiles.tools, call_tool=profiles.call, server_name="mars-spaces", guard=TurnGuard()))


if __name__ == "__main__":
    main()
