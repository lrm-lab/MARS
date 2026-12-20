"""Exercise both installed agent binaries using isolated homes and a local inference fixture."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = {"ledger_revise", "ledger_search", "ledger_read", "ledger_remember", "ledger_working_memory", "ledger_synthesize"}
sys.path.insert(0, str(ROOT))
from ledger.__main__ import configure_codex


def search_results(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return
        yield from search_results(value)
        return
    if isinstance(value, dict):
        if isinstance(value.get("items"), list):
            yield value["items"]
            return
        value = value.values()
    elif not isinstance(value, list):
        return
    for part in value:
        yield from search_results(part)


def find_hits(value):
    return [item for results in search_results(value) for item in results]


def recall_action(tool_outputs, source, query, collection="memories"):
    if not tool_outputs:
        return "ledger_search", {"query": query, "collection": collection, "source": source}
    if len(tool_outputs) == 1:
        candidate = next(item for item in find_hits(tool_outputs[0]) if item["source"] == source)
        return "ledger_read", {"id": candidate["origin"] or candidate["id"],
                               "message_id": candidate["origin_message"] or candidate.get("message_id", "")}
    return None


def file_recall(server, outputs):
    if not outputs:
        return "ledger_search", {"query": "CITATION_FIXTURE", "collection": "memories"}
    if len(outputs) == 1:
        assert find_hits(outputs[0])[0]["id"] == server.citation_entry
        return "ledger_read", {"id": server.citation_entry}
    if len(outputs) == 2:
        assert server.citation_id in json.dumps(outputs[-1]) and "CITED_PASSAGE" not in json.dumps(outputs)
        return "ledger_read", {"id": server.citation_entry, "reference_id": server.citation_id}
    assert "CITED_PASSAGE" in json.dumps(outputs[-1]) and "OUTSIDE_RANGE" not in json.dumps(outputs)
    return None


def scoped_recall(outputs, term, space):
    if not outputs:
        return "mars_search", {"space": space, "q": term}
    if space == "tool":
        results = list(search_results(outputs[0]))
        assert results and not any(results), outputs[0]
        return None
    if len(outputs) == 1:
        record = find_hits(outputs[0])[0]
        return "mars_read", {"space": space, "id": record["id"]}
    assert f"{term} approved evidence" in json.dumps(outputs[-1]), outputs[-1]
    return None


def scoped_space(prompt):
    if "PRIVATE_SPACE" in prompt:
        return "tool"
    if "PERSONAL_SPACE" in prompt:
        return "personal"
    return "project"


class InferenceFixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.endswith("/chat/completions") and not payload.get("stream"):
            self.server.distillation_release.wait(20)
            data = json.loads(payload["messages"][-1]["content"])
            candidates = []
            for part in data["evidence_passages"]:
                for marker in ("PI_LEDGER_TEST_REPLY", "CODEX_LEDGER_TEST_REPLY"):
                    if part["role"] == "assistant" and part["text"].startswith(marker):
                        candidates.append({"title": marker, "kind": "decision", "body": part["text"],
                                           "quote": part["text"], "evidence": part["number"], "tags": ["fixture"]})
            body = json.dumps({"choices": [{"message": {"content": json.dumps(candidates[:3])}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        self.server.requests.append(payload)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        model = payload.get("model", "fixture")
        if self.path.endswith("/chat/completions"):
            base = {"object": "chat.completion.chunk", "id": "chatcmpl_test", "created": 1, "model": model}
            messages = payload["messages"]
            outputs = [message for message in messages if message["role"] == "tool"]
            prompts = " ".join(json.dumps(message) for message in messages if message["role"] == "user")
            cross = "PI_RECALL_CODEX" in prompts
            explicit = "PI_EXPLICIT_SAVE" in prompts
            scoped_save = "PI_SCOPED_SAVE" in prompts
            scoped_read = "PI_SCOPED_READ" in prompts
            space = scoped_space(prompts)
            if "REVISION_HANDOFF" in prompts or getattr(self.server, "scripted_pi", False):
                steps = self.server.revision_steps
                call = steps[len(outputs)] if len(outputs) < len(steps) else None
            elif "RELEASE_LOOKUP" in prompts:
                call = None if outputs else ("ledger_search", {"query": "rehearsal", "collection": "memories"})
            elif "PRIVATE_WEEKLY_TRACE" in prompts:
                call = None if outputs else ("ledger_search", {"query": "周报"})
            elif "VERIFY_FILE_LINK" in prompts:
                call = file_recall(self.server, outputs)
            elif scoped_save:
                call = None if outputs else ("mars_remember", {"space": space, "title": "Amber note",
                                                              "body": "Amber approved evidence"})
            elif scoped_read:
                call = scoped_recall(outputs, "Cerulean", space)
            elif explicit:
                call = None if outputs else ("ledger_remember", {"title": "Copper rehearsal", "body": "Leave 19 minutes between rehearsal and opening.", "kind": "decision"})
            elif cross:
                call = recall_action(outputs, "codex", "CODEX_LEDGER_TEST_REPLY")
            else:
                call = None if outputs else ("ledger_search", {"query": "LEDGER_STARTUP_TOKEN"})
            if call:
                action = {"index": 0, "id": f"call_pi_{len(outputs)}", "type": "function",
                          "function": {"name": call[0], "arguments": json.dumps(call[1])}}
                delta = {"role": "assistant", "tool_calls": [action]}
                finish_reason = "tool_calls"
            else:
                if cross:
                    assert "Keep spool records for seventeen days" in json.dumps(outputs[-1]), outputs[-1]
                reply = "PI_EXPLICIT_SAVED" if explicit else "PI_RECALL_VERIFIED" if cross else "PI_LEDGER_TEST_REPLY. Retain calibration at 48000 Hz."
                if scoped_save or scoped_read:
                    reply = "PI_SCOPED_VERIFIED"
                delta = {"role": "assistant", "content": reply}
                finish_reason = "stop"
            events = [
                {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}],
                 "usage": {"prompt_tokens": 15, "completion_tokens": 3, "total_tokens": 18}},
                "[DONE]",
            ]
        else:
            inputs = payload.get("input", [])
            outputs = [item for item in inputs if item.get("type") == "function_call_output"]
            prompts = " ".join(json.dumps(item) for item in inputs if item.get("role") == "user")
            raw = "CODEX_RAW_PI" in prompts
            explicit = "CODEX_EXPLICIT_PI" in prompts
            scoped_save = "CODEX_SCOPED_SAVE" in prompts
            scoped_read = "CODEX_SCOPED_READ" in prompts
            space = scoped_space(prompts)
            cross = "CODEX_RECALL_PI" in prompts or raw or explicit
            query = "Copper rehearsal" if explicit else "PI_LEDGER_TEST_REPLY"
            if "REVISION_HANDOFF" in prompts:
                steps = self.server.revision_steps
                call = steps[len(outputs)] if len(outputs) < len(steps) else None
            elif "RELEASE_LOOKUP" in prompts:
                call = None if outputs else ("ledger_search", {"query": "rehearsal", "collection": "memories"})
            elif "PRIVATE_WEEKLY_TRACE" in prompts:
                call = None if outputs else ("ledger_search", {"query": "周报"})
            elif "VERIFY_FILE_LINK" in prompts:
                call = file_recall(self.server, outputs)
            elif "RELEASE_CODEX_SAVE" in prompts:
                call = None if outputs else ("ledger_remember", {"title": "Silver rehearsal",
                                                               "body": "Reserve the hall for 27 minutes."})
            elif "CODEX_PRIVATE_PROBE" in prompts:
                if not outputs:
                    call = "ledger_search", {"query": "PROJECTDAY"}
                elif len(outputs) == 1:
                    hit = next(hit for hit in find_hits(outputs[0]) if hit.get("message_id"))
                    call = "ledger_read", {"id": hit["id"], "message_id": hit["message_id"]}
                else:
                    call = None
            elif scoped_save:
                call = None if outputs else ("mars_remember", {"space": space, "title": "Cerulean note",
                                                              "body": "Cerulean approved evidence"})
            elif scoped_read:
                call = scoped_recall(outputs, "Amber", space)
            else:
                call = recall_action(outputs, "pi", query, "threads" if raw else "memories") if cross else None
            if call:
                definitions = payload["tools"]
                tool = next((tool for tool in definitions if tool.get("name", "").endswith(call[0])), None)
                namespace = None
                if tool is None:
                    for group in definitions:
                        if group.get("type") == "namespace":
                            tool = next((nested for nested in group.get("tools", []) if nested.get("name") == call[0]), None)
                            if tool:
                                namespace = group["name"]
                                break
                assert tool, [(definition.get("type"), definition.get("name")) for definition in definitions]
                suffix = str(len(outputs))
                item = {"type": "function_call", "id": "fc_ledger_" + suffix, "call_id": "call_ledger_" + suffix,
                        "name": tool["name"], "arguments": json.dumps(call[1]), "status": "completed"}
                if namespace:
                    item["namespace"] = namespace
                events = [
                    {"type": "response.created", "response": {"id": "resp_ledger_" + suffix}},
                    {"type": "response.output_item.added", "output_index": 0, "item": {**item, "arguments": "", "status": "in_progress"}},
                    {"type": "response.output_item.done", "output_index": 0, "item": item},
                    {"type": "response.completed", "response": {"id": "resp_ledger_" + suffix, "output": [item]}},
                ]
                self.write_events(events)
                return
            if cross:
                expected = "Leave 19 minutes between rehearsal and opening" if explicit else "Retain calibration at 48000 Hz"
                assert expected in json.dumps(outputs[-1]), outputs[-1]
            output = "CODEX_LEDGER_TEST_REPLY. Keep spool records for seventeen days."
            if scoped_save or scoped_read:
                output = "CODEX_SCOPED_VERIFIED"
            part = {"type": "output_text", "text": output, "annotations": []}
            message = {"type": "message", "role": "assistant", "id": "msg_ledger_test", "phase": "final_answer",
                       "status": "completed", "content": [part]}
            response = {"id": "resp_ledger_test", "object": "response", "created_at": 1, "status": "completed",
                        "model": model, "output": [message], "parallel_tool_calls": False, "tools": [],
                        "text": {"format": {"type": "text"}}, "tool_choice": "auto",
                        "usage": {"input_tokens": 20, "output_tokens": 3, "total_tokens": 23,
                                  "input_tokens_details": {"cached_tokens": 0},
                                  "output_tokens_details": {"reasoning_tokens": 0}}}
            events = [
                {"type": "response.created", "response": {**response, "status": "in_progress", "output": []}},
                {"type": "response.output_item.added", "output_index": 0, "item": {**message, "status": "in_progress", "content": []}},
                {"type": "response.content_part.added", "output_index": 0, "item_id": message["id"],
                 "content_index": 0, "part": {**part, "text": ""}},
                {"type": "response.output_text.delta", "output_index": 0, "item_id": message["id"], "content_index": 0, "delta": output},
                {"type": "response.output_text.done", "output_index": 0, "item_id": message["id"], "content_index": 0, "text": output},
                {"type": "response.content_part.done", "output_index": 0, "item_id": message["id"], "content_index": 0, "part": part},
                {"type": "response.output_item.done", "output_index": 0, "item": message},
                {"type": "response.completed", "response": response},
            ]
        self.write_events(events)

    def write_events(self, events):
        for seq, event in enumerate(events):
            if isinstance(event, dict) and "type" in event:
                event["sequence_number"] = seq
            self.wfile.write(("data: " + (event if isinstance(event, str) else json.dumps(event)) + "\n\n").encode())


def cli(args, env, cwd):
    result = subprocess.run(args, env=env, cwd=cwd, text=True, capture_output=True, timeout=35)
    if result.returncode:
        raise AssertionError(f"{args[0]} exit {result.returncode}: {result.stderr[-5500:]} {result.stdout[-2000:]}")
    return result.stdout


def endpoint(ledger, token, route, data=None, method=None):
    req = urllib.request.Request(ledger + "/api/" + route, method=method,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        data=json.dumps(data).encode() if data is not None else None)
    with urllib.request.urlopen(req, timeout=5) as response:
        return json.load(response)


def await_memory(url, token, source, marker):
    for _ in range(100):
        hits = endpoint(url, token, f"search?collection=memories&source={source}&q={marker}")["items"]
        if hits:
            assert len(hits) == 1 and hits[0]["origin_message"], hits
            return hits[0]
        time.sleep(.15)
    raise AssertionError(f"No automatic memory for {source}")


def main(which):
    with tempfile.TemporaryDirectory(prefix="ledger-native-test-") as scratch, \
            ThreadingHTTPServer(("127.0.0.1", 0), InferenceFixture) as provider:
        provider.requests = []
        provider.distillation_release = threading.Event()
        if which != "all":
            provider.distillation_release.set()
        model_url = f"http://127.0.0.1:{provider.server_port}/v1"
        threading.Thread(target=provider.serve_forever, daemon=True).start()
        root = Path(scratch)
        offline = which == "offline"
        env = {**os.environ, "LEDGER_DATA": str(root / "data"), "PI_CODING_AGENT_DIR": str(root / "pi"),
               "CODEX_HOME": str(root / "codex"), "LEDGER_FIXTURE_KEY": "local-test", "LEDGER_AUTO_DISTILL": "0" if offline else "1",
               "LEDGER_AI_URL": model_url, "LEDGER_CHAT_MODEL": "" if offline else "ledger-fixture", "LEDGER_EMBED_MODEL": ""}
        manifest = root / "sources.json"
        manifest.write_text(json.dumps({"default": ["minutes.md"]}))
        app = subprocess.Popen([sys.executable, "-m", "ledger.server", "--port", "0",
                               "--source-manifest", str(manifest)], cwd=ROOT, env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            app_url = app.stdout.readline().strip().split()[-1]
            env["LEDGER_URL"] = app_url
            token = (root / "data/access-token").read_text().strip()
            endpoint(app_url, token, "entries", {"title": "LEDGER_STARTUP_TOKEN", "body": "Verify fixture startup context.", "pinned": True})
            (root / "pi").mkdir()
            (root / "pi/models.json").write_text(json.dumps({"providers": {"ledger-fixture": {
                "baseUrl": model_url, "apiKey": "local-test", "api": "openai-completions",
                "models": [{"id": "ledger-fixture", "name": "Fixture", "contextWindow": 32768, "maxTokens": 2048}]
            }}}))
            pi_args = ["pi", "--offline", "--no-extensions", "--extension", str(ROOT / "connectors/pi.ts"),
                       "--provider", "ledger-fixture", "--model", "ledger-fixture", "-p"]
            if which in ("all", "pi", "offline"):
                output = cli([*pi_args, "PI_LEDGER_TEST_PROMPT\nImportant project decision: retain the calibration at 48000 Hz."], env, root)
                assert "PI_LEDGER_TEST_REPLY" in output, output
                assert "LEDGER_STARTUP_TOKEN" in json.dumps(provider.requests[-1])
                assert TOOLS <= {tool["function"]["name"] for tool in provider.requests[-1]["tools"]}
                tools = [message for message in provider.requests[-1]["messages"] if message["role"] == "tool"]
                assert tools and "LEDGER_STARTUP_TOKEN" in json.dumps(tools) and "Memory Ledger:" not in json.dumps(tools), tools
                hits = endpoint(app_url, token, "search?source=pi&collection=threads&q=PI_LEDGER_TEST_REPLY")["items"]
                assert len(hits) == 1, hits
                if which == "pi":
                    await_memory(app_url, token, "pi", "PI_LEDGER_TEST_REPLY")
                print("Pi native startup injection, registered tools and capture passed", flush=True)
            codex = root / "codex"
            configure_codex(codex)
            (codex / "config.toml").write_text(f'''
model = "gpt-5.4"
model_provider = "fixture"
web_search = "disabled"
approval_policy = "never"
[features]
hooks = true
memories = false
[model_providers.fixture]
name = "Fixture"
base_url = "{model_url}"
env_key = "LEDGER_FIXTURE_KEY"
request_max_retries = 0
stream_max_retries = 0
[mcp_servers.memory-ledger]
command = {json.dumps(sys.executable)}
args = [{json.dumps(str(ROOT / "connectors/codex_mcp.py"))}]
startup_timeout_sec = 5
default_tools_approval_mode = "writes"
[mcp_servers.memory-ledger.env]
LEDGER_URL = "{app_url}"
LEDGER_DATA = {json.dumps(env["LEDGER_DATA"])}
''')
            if which in ("all", "codex", "offline"):
                codex_args = ["codex", "exec", "--skip-git-repo-check", "--dangerously-bypass-hook-trust",
                              "--sandbox", "read-only", "--color", "never"]
                if which == "all":
                    first = len(provider.requests)
                    cli([*codex_args, "CODEX_RAW_PI"], {**env, "LEDGER_CAPTURE": "0"}, root)
                    assert "Retain calibration at 48000 Hz" not in json.dumps(provider.requests[first])
                    assert "Retain calibration at 48000 Hz" in json.dumps(provider.requests[-1])
                    print("Pi → Codex before distillation completes: original conversation is already searchable", flush=True)
                    provider.distillation_release.set()
                    await_memory(app_url, token, "pi", "PI_LEDGER_TEST_REPLY")
                prompt = "CODEX_RAW_PI" if offline else "CODEX_LEDGER_TEST_PROMPT" + (" CODEX_RECALL_PI" if which == "all" else "")
                first = len(provider.requests)
                output = cli([*codex_args, prompt], env, root)
                assert "CODEX_LEDGER_TEST_REPLY" in output, output
                assert "LEDGER_STARTUP_TOKEN" in json.dumps(provider.requests[-1])
                if which == "all":
                    initial = provider.requests[first]
                    assert not any(item.get("type") == "function_call_output" for item in initial["input"])
                    assert "recent_project_memories" in json.dumps(initial) and "Retain calibration at 48000 Hz" in json.dumps(initial)
                    print("Pi → fresh Codex, same project: value present before the first tool call", flush=True)
                if offline:
                    assert "Retain calibration at 48000 Hz" not in json.dumps(provider.requests[first])
                    assert "Retain calibration at 48000 Hz" in json.dumps(provider.requests[-1])
                    print("Pi → fresh Codex, Ledger model off: raw search and read recover the value absent from startup", flush=True)
                hits = endpoint(app_url, token, "search?source=codex&collection=threads&q=CODEX_LEDGER_TEST_REPLY")["items"]
                assert len(hits) == 1, hits
                calls = [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "ledger_search", "arguments": {"collection": "threads",
                         "source": "pi" if which != "codex" else "codex",
                         "query": "PI_LEDGER_TEST_REPLY" if which != "codex" else "CODEX_LEDGER_TEST_REPLY"}}},
                ]
                calls.append({**calls[-1], "id": 4, "params": {**calls[-1]["params"], "name": "search"}})
                mcp = subprocess.run([sys.executable, str(ROOT / "connectors/codex_mcp.py")], env=env,
                    capture_output=True, input="".join(json.dumps(call) + "\n" for call in calls), text=True, timeout=8, check=True)
                messages = [json.loads(line) for line in mcp.stdout.splitlines()]
                assert {tool["name"] for tool in messages[1]["result"]["tools"]} == TOOLS
                assert len(json.loads(messages[2]["result"]["content"][0]["text"])["items"]) == 1
                assert messages[2]["result"] == messages[3]["result"]
                if not offline:
                    await_memory(app_url, token, "codex", "CODEX_LEDGER_TEST_REPLY")
                print("Codex native hook startup, transcript capture and MCP retrieval passed", flush=True)
                if which == "all":
                    assert "PI_RECALL_VERIFIED" in cli([*pi_args, "PI_RECALL_CODEX"], env, root)
                    assert "Keep spool records for seventeen days" in json.dumps(provider.requests[-1])
                    print("Pi → Codex and Codex → Pi: distill, search and read exact source passed", flush=True)
                    other = root / "other-project"
                    other.mkdir()
                    first = len(provider.requests)
                    cli([*codex_args, "CODEX_RECALL_PI"], {**env, "LEDGER_CAPTURE": "0"}, other)
                    assert "Retain calibration at 48000 Hz" not in json.dumps(provider.requests[first])
                    assert "Retain calibration at 48000 Hz" in json.dumps(provider.requests[-1])
                    print("Pi → fresh Codex, another project: value recovered via common Space search", flush=True)
                if which == "all":
                    from ledger.local_sources import LocalSources
                    from ledger.store import Store
                    (root / "minutes.md").write_text("OUTSIDE_RANGE\nCITED_PASSAGE\nOUTSIDE_RANGE")
                    service = LocalSources(Store(root / "data/ledger.db"), manifest)
                    entry = endpoint(app_url, token, "entries", {"title": "CITATION_FIXTURE", "body": "Review postponed."})["id"]
                    state = service.listing(entry, "default", owner=True)
                    draft = dict(memory_hash=state["memory_hash"], file_key=state["files"][0]["file_key"], start=2, end=2)
                    draft["digest"] = service.passage(entry, "default", draft=draft)["digest"]
                    provider.citation_id = service.passage(entry, "default", draft=draft)["id"]
                    provider.citation_entry = entry
                    for client in (pi_args, codex_args):
                        first = len(provider.requests)
                        cli([*client, "VERIFY_FILE_LINK"], {**env, "LEDGER_CAPTURE": "0"}, root)
                        assert "CITED_PASSAGE" not in json.dumps(provider.requests[first])
                        assert "CITED_PASSAGE" in json.dumps(provider.requests[-1])
                        assert "OUTSIDE_RANGE" not in json.dumps(provider.requests[first:])
                        print(client[0], "search → record → linked passage passed", flush=True)
                if which == "all":
                    key = endpoint(app_url, token, "entries", {"title":"Delivery", "body":"MondayOriginal"})["id"]
                    def revision_run(client, *steps, prompt=""):
                        provider.revision_steps = steps
                        # A fixture prefix changes the first clause of a real edit request.
                        provider.scripted_pi = client[0] == "pi" and bool(prompt)
                        try:
                            text = prompt if provider.scripted_pi else "REVISION_HANDOFF " + prompt
                            cli([*client, text], {**env, "LEDGER_CAPTURE": "0"}, root)
                        finally:
                            provider.scripted_pi = False
                        last = provider.requests[-1]
                        replies = [x for x in last.get("messages",[]) if x["role"] == "tool"]
                        replies += [x for x in last.get("input",[]) if x.get("type") == "function_call_output"]
                        assert len(replies) == len(steps), replies
                        return replies
                    endpoint(app_url, token, "entries", dict(title="QuartzList", body="Delivery list", collection="library"))
                    thread = endpoint(app_url, token, "capture", dict(source="pi", native_id="meeting", messages=[
                        dict(id="turn1", role="user", text="Meet at IndigoPlace"), dict(id="turn2", role="assistant", text="OK")]))
                    for prompt, scope, term, link, marker in (
                        ("请查当前项目资料库里的交付清单，引用附件原文", "library", "QuartzList",
                         dict(id=entry, reference_id=provider.citation_id), "CITED_PASSAGE"),
                        ("现在帮我找一下会话里约定的地点，引用原消息", "threads", "IndigoPlace",
                         dict(id=thread["id"], message_id="turn1"), "Meet at IndigoPlace")):
                        first = len(provider.requests)
                        hits, passage, context = revision_run(pi_args, ("ledger_search", dict(query=term, collection=scope)),
                            ("ledger_read", link), ("ledger_working_memory", {}), prompt=prompt)
                        assert "LEDGER_STARTUP_TOKEN" in json.dumps(provider.requests[first])
                        assert find_hits(hits) and marker in json.dumps(passage) and "OUTSIDE_RANGE" not in json.dumps(passage)
                        assert "LEDGER_STARTUP_TOKEN" in json.dumps(context)
                    # A bare weekday must not acquire a recurrence on either write path.
                    def schedule_write(body, title="Studio"):
                        return "ledger_remember", dict(title=title, body=body)
                    refused, _ = revision_run(pi_args,
                        schedule_write("每周三 9 点"), schedule_write("周三 9 点"), prompt="记住排练在周三 9 点")
                    assert "Unsupported recurrence" in json.dumps(refused)
                    slots = endpoint(app_url, token, "search?q=Studio&collection=memories")["items"]
                    assert len(slots) == 1
                    slot = slots[0]["id"]

                    def reschedule(prompt, current, body, allowed, title="Studio"):
                        before = endpoint(app_url, token, "entries/" + slot)
                        assert before["body"] == current
                        _, result = revision_run(pi_args, ("ledger_read", dict(id=slot)),
                            ("ledger_revise", dict(id=slot, expected_version=before["version"], action="correct",
                                reason="requested", title=title, body=body, expected_body_length=len(current))), prompt=prompt)
                        after = endpoint(app_url, token, "entries/" + slot)
                        assert ("recurrence" in json.dumps(result)) == (not allowed)
                        assert after["version"] == before["version"] + int(allowed)
                        assert after["body"] == (body if allowed else current)
                    reschedule("改为周五 8 点", "周三 9 点", "每周五 8 点", False)
                    reschedule("改为周五 8 点", "周三 9 点", "周五 8 点", False, "每周五排练")
                    reschedule("改为每周五 8 点", "周三 9 点", "每周五 8 点", True)
                    reschedule("只改到 11 点", "每周五 8 点", "周五 11 点", False)
                    reschedule("只改到 11 点", "每周五 8 点", "每周五 11 点", True)
                    reschedule("取消每周重复，仅这一次", "每周五 11 点", "每周五 11 点", False)
                    reschedule("取消每周重复，仅这一次", "每周五 11 点", "周五 11 点", True)
                    reschedule("改为每周五 11 点", "周五 11 点", "每周五 11 点", True)
                    reschedule("取消每周提醒，改为每天 9 点", "每周五 11 点", "9 点", False)
                    reschedule("取消每周提醒，改为每天 9 点", "每周五 11 点", "每天 9 点", True)
                    dropped, saved = revision_run(pi_args, schedule_write("9 点跑步"), schedule_write("每天 9 点跑步"),
                                                 prompt="记住每天 9 点跑步")
                    assert "Missing recurrence" in json.dumps(dropped) and "recurrence" not in json.dumps(saved)
                    for prompt in ("记住每天 9 点开会，另记地址为西楼", "记住书名《每天 9 点》，作者住西楼"):
                        unrelated, = revision_run(pi_args, schedule_write("西楼", "地址"), prompt=prompt)
                        assert "recurrence" not in json.dumps(unrelated)
                    # A single range has two endpoints. A rejected write and
                    # its retry in the same turn must commit just one version.
                    dropped, saved = revision_run(pi_args,
                        schedule_write("09:00 至 10:00 训练", "RangeClass"),
                        schedule_write("每天 09:00 至 10:00 训练", "RangeClass"),
                        prompt="请记住每天 09:00 至 10:00 训练")
                    assert "Missing recurrence" in json.dumps(dropped) and "recurrence" not in json.dumps(saved)
                    classes = endpoint(app_url, token, "search?q=RangeClass&collection=memories")["items"]
                    assert len(classes) == 1
                    slot = classes[0]["id"]
                    current = "每天 09:00 至 10:00 训练"
                    assert endpoint(app_url, token, "entries/" + slot)["version"] == 1
                    for sep in ("至", "到", "–", "-"):
                        span = f"14:00{sep}15:00"
                        reschedule("训练改为每天 " + span, current, span, False, "RangeClass")
                    reschedule("训练改为每天 14:00 至 15:00", current, "每天 14:00 至 15:00", True, "RangeClass")
                    current = "每天 14:00 至 15:00"
                    reschedule("改为每周训练 9点到10点", current, "每周训练 9点到10点", True, "RangeClass")
                    current = "每周训练 9点到10点"
                    prompt = "取消每周训练，改为每天 09:00 至 10:00"
                    reschedule(prompt, current, "09:00 至 10:00", False, "RangeClass")
                    reschedule(prompt, current, "每天 09:00 至 10:00", True, "RangeClass")
                    current = "每天 09:00 至 10:00"
                    edit = "请将训练计划 TABC1 的训练时间更正为每天 14:00 至 15:00"
                    for request in (edit + "，替换原记录，不另建。", "不另建，" + edit,
                                    edit + "，替换原记录", "替换原记录\n不另建\n" + edit,
                                    edit + "\n仅更新原记录，不要另外创建一条新记录"):
                        reschedule(request, current, "14:00 至 15:00 训练", False, "RangeClass")
                    reschedule(edit + "，替换原记录，不另建。", current, "每天 14:00 至 15:00 训练", True, "RangeClass")
                    for request in (edit + "，不另建，钥匙放在西楼", edit + "，请记住钥匙放在西楼",
                                    "引述“每天 9点到10点”，替换原记录"):
                        unrelated, = revision_run(pi_args, schedule_write("西楼", "地址"), prompt=request)
                        assert "recurrence" not in json.dumps(unrelated)
                    reschedule("取消每天训练，仅这一次，不另建", "每天 14:00 至 15:00 训练", "09:00 至 10:00", True, "RangeClass")
                    for prompt in ("记住周五 9点到10点接车", "每天 8点训练，周五 9点接车",
                                   "每天 07:00-08:00 训练，周五 09:00-10:00 接车"):
                        unrelated, = revision_run(pi_args, schedule_write("周五 9点到10点接车", "Ride"), prompt=prompt)
                        assert "recurrence" not in json.dumps(unrelated)
                    print("Pi schedule checks, retries, time-only edits and cancellation passed", flush=True)
                    draft = endpoint(app_url, token, "entries", dict(title="Draft", body="Tentative"))["id"]
                    withdraw = ("ledger_revise", dict(id=draft, action="withdraw", expected_version=1, reason="cancelled"))
                    _, refusal = revision_run(pi_args, ("ledger_remember", dict(title="Decision", body="Confirmed")),
                                              withdraw, prompt="单独记录决议，草案作废")
                    assert "ledger_remember" in json.dumps(refusal)
                    assert endpoint(app_url, token, "entries/"+draft)["version"] == 1
                    assert "withdrawn" in json.dumps(revision_run(pi_args, withdraw, prompt="请撤回草案记录"))
                    # Pi and Python count Unicode code points at the same page boundary.
                    long_key = endpoint(app_url, token, "entries", {
                        "title": "Paging", "body": "字" * 11999 + "🌏tail_marker"})["id"]
                    for client in (pi_args, codex_args):
                        replies = revision_run(client, ("ledger_read", dict(id=long_key, body_offset=12000)))
                        assert "tail_marker" in json.dumps(replies[0]), replies[0]
                        assert "body_length" in json.dumps(replies[0]) and "12011" in json.dumps(replies[0])
                    separate = revision_run(pi_args,
                        ("ledger_revise", dict(id=key, expected_version=1, action="correct",
                                               reason="different person", body="Evening")),
                        ("ledger_remember", dict(title="Other person's delivery", body="Evening")),
                        prompt="请记住另一人的偏好，不要修改前一人的记录")
                    assert "ledger_remember" in json.dumps(separate[0])
                    assert endpoint(app_url, token, "entries/"+key)["version"] == 1
                    other = endpoint(app_url, token, "search?q=Evening&collection=memories")["items"]
                    assert len(other) == 1 and other[0]["id"] != key and not other[0]["origin"]
                    short_replies = revision_run(pi_args, ("ledger_read", {"id":key}),
                                 ("ledger_revise", dict(id=key, expected_version=1, action="correct",
                                                        reason="client request", body="FridayConfirmed",
                                                        expected_body_length=len("MondayOriginal"))),
                                 prompt="Please correct this delivery record")
                    assert "body_length" in json.dumps(short_replies[0])
                    assert endpoint(app_url,token,"entries/"+key)["body"] == "FridayConfirmed"
                    current = revision_run(pi_args,
                        ("ledger_search", dict(query="Delivery", include_history=True)),
                        ("ledger_read", dict(id=key, version=1)), ("ledger_read", dict(id=key, version=2)),
                        ("ledger_revise", dict(id=key, expected_version=2, action="withdraw",
                                               reason="cancelled", expected_body_length=15)),
                        prompt="只查询当前交付信息")
                    assert "MondayOriginal" not in json.dumps(current)
                    assert "FridayConfirmed" in json.dumps(current[2])
                    assert "Withdraw with exactly" in json.dumps(current[3])
                    # Allow this one synthetic write only in the fixture's temporary CODEX_HOME.
                    writer = [*codex_args, "-c", 'mcp_servers.memory-ledger.tools.ledger_revise.approval_mode="approve"']
                    replies = revision_run(writer,
                        ("ledger_search", dict(query="MondayOriginal", include_history=True)),
                        ("ledger_read", dict(id=key,version=1)), ("ledger_read", dict(id=key)),
                        ("ledger_revise", dict(id=key,expected_version=2,action="withdraw",reason="cancelled")))
                    assert all("body_length" in json.dumps(r) for r in replies[1:3])
                    assert "withdrawn" in json.dumps(replies[-1]), replies[-1]
                    assert find_hits(replies[0])[0]["state"] == "historical"
                    assert "MondayOriginal" in json.dumps(replies[1]) and "FridayConfirmed" in json.dumps(replies[2])
                    hidden = revision_run(pi_args, ("ledger_search", dict(query="Delivery", include_history=True)),
                                          ("ledger_read", dict(id=key, version=2)), prompt="Only the active deliveries")
                    assert "FridayConfirmed" not in json.dumps(hidden)
                    replies = revision_run(pi_args, ("ledger_search", dict(query="FridayConfirmed",include_history=True)),
                                           ("ledger_read", dict(id=key,version=2)), prompt="Audit delivery history")
                    assert find_hits(replies[0])[0]["head_state"] == "withdrawn"
                    assert "FridayConfirmed" in json.dumps(replies[1])
                    assert not endpoint(app_url,token,"search?q=FridayConfirmed&collection=memories")["items"]
                    print("Pi correction -> Codex history and withdrawal -> Pi audit only passed",flush=True)
                if offline:
                    assert "PI_EXPLICIT_SAVED" in cli([*pi_args, "PI_EXPLICIT_SAVE Please remember the rehearsal gap."], env, root)
                    memories = endpoint(app_url, token, "search?collection=memories&source=pi&q=Copper%20rehearsal")["items"]
                    assert len(memories) == 1 and not memories[0]["origin"]
                    first = len(provider.requests)
                    cli([*codex_args, "CODEX_EXPLICIT_PI"], {**env, "LEDGER_CAPTURE": "0"}, root)
                    assert "Leave 19 minutes" not in json.dumps(provider.requests[first])
                    endpoint(app_url, token, "entries/" + memories[0]["id"], {"pinned": True}, method="PATCH")
                    first = len(provider.requests)
                    cli([*codex_args, "CODEX_EXPLICIT_PI"], {**env, "LEDGER_CAPTURE": "0"}, root)
                    assert "Leave 19 minutes" in json.dumps(provider.requests[first])
                    print("Pi explicit remember with model off: searchable immediately, injected at startup after pinning", flush=True)
        finally:
            provider.distillation_release.set()
            app.terminate()
            _, logs = app.communicate(timeout=5)
            if sys.exc_info()[0] and logs:
                print(logs, file=sys.stderr)
            provider.shutdown()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "all")
