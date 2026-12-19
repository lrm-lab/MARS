"""Verify per-Space Streamable HTTP with real MCP request and response envelopes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from scoped_mcp_smoke import call_tools, profile
from scoped_smoke import exchange, scoped_server, url
from ledger.scoped import SpaceCatalog, save_memory


class ScopedHttpMcpSmoke(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        self.root = Path(resources.enter_context(TemporaryDirectory()))
        self.catalog = SpaceCatalog(self.root)
        self.space = self.catalog.create_space("testing", "shared", "one")["space"]
        self.other = self.catalog.create_space("testing", "shared", "two")["space"]
        self.team = self.catalog.create_space("testing", "team", "approved")["space"]
        self.writer = self.catalog.issue(self.space, "writer", "write")
        self.reader = self.catalog.issue(self.space, "reader", "read")
        self.team_reader = self.catalog.issue(self.team, "reader", "read")
        self.url = resources.enter_context(scoped_server(self.catalog))

    def request(self, space, grant, method, *, params=None, notify=False, headers=None, http="POST"):
        data = None
        if http == "POST":
            payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
            if not notify:
                payload["id"] = 17
            data = json.dumps(payload).encode()
        request = Request(f"{self.url}/v1/spaces/{space}/mcp", data=data, method=http, headers={
            "Authorization": "Bearer " + grant["token"], "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25",
            **(headers or {}),
        })
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            content = response.read()
            return response.code, json.loads(content) if content else None

    def call(self, grant, tool, args):
        status, response = self.request(self.space, grant, "tools/call", params={"name": tool, "arguments": args})
        self.assertEqual(status, 200)
        return response["result"]

    @staticmethod
    def tool_content(result):
        return json.loads(result["content"][0]["text"])

    def test_short_correction_retains_identity_across_transports(self):
        self.space = self.catalog.create_space("testing", "user", "owner")["space"]
        writer = self.catalog.issue(self.space, "owner", "write")
        config = profile(self.root, self.url, "short", {"me": (writer, True)})
        text = "周四🌏e\u0301"
        args = dict(title="Decision", body=text)
        saved = self.tool_content(self.call(writer, "mars_remember", args))
        key = saved["id"]
        first = self.tool_content(self.call(writer, "mars_read", dict(id=key)))
        self.assertEqual((first["body_length"], first["version"]), (5, 1))
        edit = dict(id=key, action="correct", expected_version=1, reason="changed", body="周五")
        _, (conflict, current) = call_tools(config, [
            ("mars_revise", dict(edit, space="me", expected_body_length=6)),
            ("mars_read", dict(space="me", id=key))])
        self.assertIn("HTTP 409", conflict)
        self.assertIn("same ID", conflict)
        self.assertEqual(current["body_length"], 5)
        change = dict(edit, expected_body_length=current["body_length"])
        updated = self.tool_content(self.call(writer, "mars_revise", change))
        self.assertEqual((updated["id"], updated["version"]), (key, 2))
        stale = self.call(writer, "mars_revise", dict(change, expected_body_length=2))
        self.assertTrue(stale["isError"])
        _, (latest, old) = call_tools(config, [
            ("mars_read", dict(space="me", id=key)),
            ("mars_read", dict(space="me", id=key, version=1))])
        self.assertEqual((latest["version"], latest["body_length"], old["body_length"]), (2, 2, 5))
        self.assertEqual([i["id"] for i in self.catalog.store(self.space).search(query="")["items"]], [key])

    def test_long_memory_across_transports_and_versions(self):
        self.space = self.catalog.create_space("testing", "user", "owner")["space"]
        writer = self.catalog.issue(self.space, "owner", "write")
        config = profile(self.root, self.url, "long", {"me": (writer, True)})
        text = "原" * 11999 + "🌏" + "保留尾部"
        key = self.tool_content(self.call(writer, "mars_remember", dict(title="long", body=text)))["id"]
        first = self.tool_content(self.call(writer, "mars_read", dict(id=key)))
        self.assertTrue(first["truncated"])
        self.assertEqual((first["next_body_offset"], first["body_length"]), (12000, len(text)))
        for offset in (-1, True, len(text)):
            self.assertTrue(self.call(writer, "mars_read", dict(id=key, body_offset=offset))["isError"])
        edit = dict(id=key, expected_version=1, action="correct", reason="change first character",
                    body="新" + first["body"][1:])
        self.assertTrue(self.call(writer, "mars_revise", edit)["isError"])
        self.assertTrue(self.call(writer, "mars_revise", dict(edit, expected_body_length=12000))["isError"])
        self.assertEqual(self.catalog.store(self.space).get(key)["body"], text)
        _, (tail,) = call_tools(config, [
            ("mars_read", dict(space="me", id=key, body_offset=first["next_body_offset"]))])
        self.assertIsNone(tail["next_body_offset"])
        self.assertEqual(first["version"], tail["version"])
        self.assertEqual(first["body"] + tail["body"], text)
        short = dict(edit, body="Explicit replacement", expected_body_length=len(text))
        self.assertEqual(self.tool_content(self.call(writer, "mars_revise", short))["version"], 2)
        history = self.tool_content(self.call(writer, "mars_read", dict(id=key, version=1, body_offset=12000)))
        self.assertEqual(history["body"], "保留尾部")
        self.assertTrue(self.call(writer, "mars_revise", short)["isError"])

    def test_withdrawn_receipt_cannot_resurrect_or_mask_an_explicit_new_create(self):
        self.space = self.catalog.create_space("testing", "user", "owner")["space"]
        writer = self.catalog.issue(self.space, "owner", "write")
        args = dict(title="Delivery", body="Tuesday")
        old = self.tool_content(self.call(writer, "mars_remember", args))["id"]
        self.call(writer, "mars_revise", dict(id=old, action="withdraw", expected_version=1, reason="cancel"))
        replay = self.call(writer, "mars_remember", args)
        self.assertTrue(replay["isError"])
        self.assertIn("new request_id", replay["content"][0]["text"])
        self.assertFalse(self.catalog.store(self.space).search(query="Tuesday")["items"])
        fresh = dict(args, request_id=str(uuid4()))
        new = self.tool_content(self.call(writer, "mars_remember", fresh))["id"]
        self.assertNotEqual(old, new)
        self.assertEqual(self.tool_content(self.call(writer, "mars_remember", fresh))["id"], new)

    def test_history_parameters_follow_grants(self):
        import subprocess
        import sys
        from scoped_mcp_smoke import CLIENT
        def fields(tools):
            return {t["name"]:t["inputSchema"]["properties"] for t in tools}
        def local(bindings):
            cfg = profile(self.root, self.url, "schema", bindings)
            output = subprocess.check_output([sys.executable, str(CLIENT), "--profile", str(cfg)],
                input=json.dumps(dict(jsonrpc="2.0", id=1, method="tools/list"))+"\n", text=True)
            return cfg, json.loads(output)["result"]["tools"]
        def remote(grant):
            return self.request(grant["space"], grant, "tools/list")[1]["result"]["tools"]
        private = self.catalog.create_space("testing", "user", "personal")["space"]
        writer = self.catalog.issue(private, "personal", "write")
        only = {"group": (self.reader, False)}
        for tools in (local(only)[1], remote(self.reader), remote(self.writer)):
            self.assertNotIn("version", fields(tools)["mars_read"])
            self.assertNotIn("include_history", fields(tools)["mars_search"])
            self.assertIn("body_offset", fields(tools)["mars_read"])
        cfg, mixed = local({**only, "personal": (writer, True)})
        for tools in (mixed, remote(writer)):
            self.assertIn("version", fields(tools)["mars_read"])
            self.assertIn("include_history", fields(tools)["mars_search"])
        self.assertIn("Omit version", next(t for t in mixed if t["name"]=="mars_read")["description"])
        _, errors = call_tools(cfg, [("mars_read", dict(space="group", id=str(uuid4()), version=1)),
                                     ("mars_search", dict(space="group", q="", include_history=True))])
        self.assertTrue(all("without version" in error for error in errors))

    def test_current_search_accepts_only_legacy_boolean_false_across_transports(self):
        saved = self.tool_content(self.call(self.writer, "mars_remember", dict(title="Plan", body="Friday")))
        searches = [("mars_search", dict(q="Plan")), ("mars_search", dict(q="Plan", include_history=False))]
        denied = [("mars_search", dict(q="Plan", include_history=v)) for v in (True, 0, "false", None)]
        denied.extend([("mars_read", dict(id=saved["id"], version=1)),
                       ("mars_read", dict(id=saved["id"], include_history=False)),
                       ("mars_search", dict(q="Plan", include_history=False, extra=False))])
        for grant in (self.reader, self.writer):
            current, legacy = [self.tool_content(self.call(grant, tool, args)) for tool, args in searches]
            self.assertEqual([hit["id"] for hit in current["items"]], [saved["id"]])
            self.assertEqual(legacy, current)
            for tool, args in denied:
                self.assertTrue(self.call(grant, tool, args)["isError"])
        private = self.catalog.create_space("testing", "user", "personal")["space"]
        for mixed in (False, True):
            bindings = {"group": (self.reader, False)}
            if mixed:
                bindings["me"] = (self.catalog.issue(private, "personal", "write"), True)
            cfg = profile(self.root, self.url, "compat", bindings)
            _, (current, legacy, *errors) = call_tools(
                cfg, [(tool, dict(args, space="group")) for tool, args in searches + denied])
            self.assertEqual([hit["id"] for hit in current["items"]], [saved["id"]])
            self.assertEqual(legacy, current)
            self.assertTrue(all(isinstance(error, str) for error in errors))

    def test_revision_scopes_and_read_grant(self):
        self.space = self.catalog.create_space("testing", "user", "individual")["space"]
        write = self.catalog.issue(self.space, "individual", "write")
        read = self.catalog.issue(self.space, "individual", "read")
        saved = self.tool_content(self.call(write, "mars_remember", {"title":"weekly","body":"Monday"}))
        key = saved["id"]
        args = dict(id=key, expected_version=saved["version"], action="correct", reason="rescheduled", body="Friday")
        self.assertTrue(self.call(read, "mars_revise", args)["isError"])
        self.assertEqual(self.tool_content(self.call(write, "mars_revise", args))["version"],2)
        self.assertTrue(self.call(write, "mars_revise", args)["isError"])
        past = dict(q="Monday", include_history=True)
        self.assertTrue(self.call(read,"mars_search",past)["isError"])
        self.assertTrue(self.call(read,"mars_read",dict(id=key,version=1))["isError"])
        self.assertFalse(self.tool_content(self.call(read,"mars_search",dict(q="Monday")))["items"])
        self.assertEqual(self.tool_content(self.call(write,"mars_search",past))["items"][0]["version"],1)
        cfg = profile(self.root,self.url,"owner",{"me":(write,True)})
        tools, (old, receipt, history) = call_tools(cfg, [
            ("mars_read", dict(space="me",id=key,version=1)),
            ("mars_revise", dict(space="me",id=key,expected_version=2,action="withdraw",reason="cancelled")),
            ("mars_search", dict(space="me",q="weekly",include_history=True))])
        self.assertIn("mars_revise",tools)
        self.assertEqual(old["body"], "Monday")
        self.assertEqual(receipt["state"],"withdrawn")
        self.assertEqual(len(history["items"]),2)
        self.assertTrue(self.call(read,"mars_read",dict(id=key))["isError"])

    def test_remote_handoff_reuses_existing_receipts_and_space_permissions(self):
        status, reply = self.request(self.space, self.reader, "initialize", params={"protocolVersion": "2025-11-25"})
        self.assertEqual((status, reply["id"], reply["result"]["protocolVersion"]), (200, 17, "2025-11-25"))
        self.assertEqual(self.request(self.space, self.reader, "notifications/initialized", notify=True), (202, None))
        args = {"title": "Friday handoff", "body": "Restore limit is seventeen minutes.", "request_id": str(uuid4())}
        saved = self.tool_content(self.call(self.writer, "mars_remember", args))
        self.assertEqual(saved["space"], self.space)
        self.assertEqual(self.tool_content(self.call(self.writer, "mars_remember", args))["id"], saved["id"])
        matches = self.tool_content(self.call(self.reader, "mars_search", {"q": "restore limit"}))["items"]
        self.assertEqual([item["id"] for item in matches], [saved["id"]])
        self.assertIn("seventeen", self.tool_content(self.call(self.reader, "mars_read", {"id": saved["id"]}))["body"])
        self.assertTrue(self.call(self.reader, "mars_remember", args)["isError"])
        self.assertTrue(self.call(self.writer, "mars_read", {"id": saved["id"], "space": self.other})["isError"])
        self.assertEqual(self.request(self.other, self.reader, "tools/list")[0], 403)
        self.catalog.revoke(self.reader["credential"])
        self.assertEqual(self.request(self.space, self.reader, "tools/list")[0], 401)

    def test_write_conflict_is_a_tool_error_with_the_original_record_intact(self):
        args = {"title": "Shift deadline", "body": "File the report at 4 PM.", "request_id": str(uuid4())}
        original = self.tool_content(self.call(self.writer, "mars_remember", args))
        status, replay = exchange(self.url, url(self.space), self.writer["token"], args)
        self.assertEqual((status, replay["id"]), (200, original["id"]))

        changed = {**args, "body": "File the report at 8 PM."}
        conflict = self.call(self.writer, "mars_remember", changed)
        self.assertTrue(conflict["isError"])
        message = "Request ID was used with different content"
        self.assertEqual(conflict["content"], [{"type": "text", "text": message}])
        self.assertEqual(exchange(self.url, url(self.space), self.writer["token"], changed),
                         (409, {"error": message}))

        saved = self.tool_content(self.call(self.reader, "mars_read", {"id": original["id"]}))
        self.assertEqual(saved["body"], args["body"])

    def test_empty_request_id_is_rejected_and_an_omitted_id_still_deduplicates(self):
        args = {"title": "Saturday handoff", "body": "Call the depot before the inspection."}
        rejected = self.call(self.writer, "mars_remember", {**args, "request_id": ""})
        self.assertTrue(rejected.get("isError"))
        results = self.tool_content(self.call(self.reader, "mars_search", {"q": "depot"}))
        self.assertEqual(results["items"], [])

        first = self.tool_content(self.call(self.writer, "mars_remember", args))
        retry = self.tool_content(self.call(self.writer, "mars_remember", args))
        self.assertEqual(first["id"], retry["id"])

    def test_stdio_and_remote_mcp_concurrent_saves_share_one_record(self):
        local = self.catalog.issue(self.space, "local-client", "write")
        config = profile(self.root, self.url, "local", {"project": (local, True)})
        args = {"title": "Indigo 交接", "body": "确认新一批样品将在 09:45 检查。"}
        write_barrier = Barrier(2, timeout=4)

        def save_together(store, data):
            write_barrier.wait()
            return save_memory(store, data)

        with (patch("ledger.scoped.save_memory", side_effect=save_together),
              ThreadPoolExecutor(max_workers=2) as pool):
            local_call = pool.submit(call_tools, config, [("mars_remember", {"space": "project", **args})])
            remote_call = pool.submit(self.call, self.writer, "mars_remember", args)
            _, (local_save,) = local_call.result()
            remote_save = self.tool_content(remote_call.result())
        self.assertEqual(local_save["id"], remote_save["id"])

        self.catalog.revoke(self.writer["credential"])
        self.assertEqual(self.request(self.space, self.writer, "tools/list")[0], 401)
        matches = self.tool_content(self.call(self.reader, "mars_search", {"q": "Indigo"}))["items"]
        self.assertEqual([item["id"] for item in matches], [remote_save["id"]])
        _, (entry,) = call_tools(config, [("mars_read", {"space": "project", "id": remote_save["id"]})])
        self.assertEqual(entry["body"], args["body"])

    def test_team_tools_are_read_only_and_transport_validates_the_browser_origin(self):
        status, reply = self.request(self.team, self.team_reader, "tools/list")
        self.assertEqual(status, 200)
        self.assertEqual({tool["name"] for tool in reply["result"]["tools"]}, {"mars_search", "mars_read"})
        self.assertEqual(self.request(self.team, self.team_reader, "ping", http="GET")[0], 405)
        self.assertEqual(self.request(self.team, self.team_reader, "ping", headers={"Origin": "https://foreign.test"})[0], 403)
        self.assertEqual(self.request(self.team, self.team_reader, "ping", headers={"MCP-Protocol-Version": "bad"})[0], 400)


if __name__ == "__main__":
    unittest.main()
