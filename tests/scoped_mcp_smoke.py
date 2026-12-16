"""Exercise the stdio client with two people, private and collaboration access."""
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
from uuid import uuid4
import json
import os
import sys

from scoped_smoke import ROOT, scoped_server
from ledger.scoped import SpaceCatalog

CLIENT = ROOT / "connectors/scoped_mcp.py"


def profile(directory, endpoint, label, bindings):
    target = directory / f"{label}.json"
    spaces = {}
    for alias, (grant, writable) in bindings.items():
        token_file = directory / f"{label}-{alias}.token"
        token_file.touch(mode=0o600)
        token_file.write_text(grant["token"])
        spaces[alias] = {"id": grant["space"], "token_file": token_file.name, "write": writable}
        if grant["role"] == "published":
            spaces[alias]["view"] = "published"
    target.write_text(json.dumps({"endpoint": endpoint, "spaces": spaces}))
    return target


def call_tools(profile_path, requests):
    messages = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                {"id": 2, "method": "tools/list"}]
    messages.extend({"id": index, "method": "tools/call", "params": {"name": tool, "arguments": args}}
                    for index, (tool, args) in enumerate(requests, start=3))
    raw = "\n".join(json.dumps({"jsonrpc": "2.0", **message}) for message in messages)
    reply = run([sys.executable, str(CLIENT), "--profile", str(profile_path)], input=raw + "\n",
                text=True, capture_output=True, timeout=10, check=True, cwd=ROOT)
    responses = [json.loads(line) for line in reply.stdout.splitlines()]
    assert [message["id"] for message in responses] == list(range(1, len(messages) + 1)), reply.stderr
    assert responses[0]["result"]["serverInfo"]["name"] == "mars-spaces"
    tools = {spec["name"] for spec in responses[1]["result"]["tools"]}
    output = []
    for response in responses[2:]:
        content = response["result"]["content"][0]["text"]
        output.append(content if response["result"].get("isError") else json.loads(content))
    return tools, output


def main():
    with TemporaryDirectory() as directory:
        path = Path(directory)
        catalog = SpaceCatalog(path)
        alice = catalog.create_space("work", "user", "alice")["space"]
        shared = catalog.create_space("work", "shared", "release")["space"]
        writer = catalog.issue(shared, "alice", "write")
        reader = catalog.issue(shared, "bob", "read")
        pi_only = catalog.create_space("work", "agent", "alice/pi")["space"]
        with scoped_server(catalog) as endpoint:
            pi = profile(path, endpoint, "one", {
                "personal": (catalog.issue(alice, "alice", "write"), True),
                "tool": (catalog.issue(pi_only, "alice/pi", "write"), True),
                "project": (writer, True),
            })
            codex = profile(path, endpoint, "two", {
                "personal": (catalog.issue(alice, "alice", "read"), False),
            })
            guest = profile(path, endpoint, "three", {"project": (reader, False)})
            write = {"space": "project", "title": "Orion rollback", "body": "Rollback window is twenty minutes",
                     "request_id": str(uuid4())}
            _, (first, retry, private, isolated) = call_tools(pi, [
                ("mars_remember", write), ("mars_remember", write),
                ("mars_remember", {"space": "personal", "title": "Nimbus", "body": "Personal shortlist"}),
                ("mars_remember", {"space": "tool", "title": "Jupiter", "body": "Pi only checklist"}),
            ])
            assert first["id"] == retry["id"]
            _, (rejected, unwritten) = call_tools(pi, [
                ("mars_remember", {"space": "project", "title": "Quartz", "body": "Depot inspection",
                                   "request_id": ""}),
                ("mars_search", {"space": "project", "q": "Quartz"}),
            ])
            assert isinstance(rejected, str), rejected
            assert unwritten["items"] == [], unwritten
            tools, (private_seen, isolated_wrong) = call_tools(codex, [
                ("mars_read", {"space": "personal", "id": private["id"]}),
                ("mars_read", {"space": "personal", "id": isolated["id"]}),
            ])
            assert "mars_remember" not in tools
            assert private_seen["body"] == "Personal shortlist"
            assert isolated_wrong.endswith("(HTTP 404)")
            tools, (team_seen, wrong_space) = call_tools(guest, [
                ("mars_search", {"space": "project", "q": "Which rollback period is Orion using?"}),
                ("mars_read", {"space": "project", "id": private["id"]}),
            ])
            assert "mars_remember" not in tools
            assert [item["id"] for item in team_seen["items"]] == [first["id"]]
            assert wrong_space.endswith("(HTTP 404)")
            assert catalog.revoke(reader["credential"]) == {"revoked": True}
            _, (revoked,) = call_tools(guest, [("mars_search", {"space": "project", "q": "Orion"})])
            assert revoked.endswith("(HTTP 401)")
            if os.name == "posix":
                (path / "one-project.token").chmod(0o644)
                _, (unsafe,) = call_tools(pi, [("mars_search", {"space": "project", "q": "Orion"})])
                assert unsafe == "The Space credential file must be readable by its owner only"
    print("Scoped stdio MCP passed private handoff, isolated tool Space, collaboration, idempotence and revocation")


if __name__ == "__main__":
    main()
