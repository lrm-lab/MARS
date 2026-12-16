"""Launch and resume the real clients in disposable homes with a local model."""
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import shutil
import threading
from unittest.mock import patch
from uuid import uuid4

from connectors_smoke import ROOT, InferenceFixture, configure_codex, cli, search_results
from private_startup_smoke import OwnerFixture, FIELDS, setup_profile, save


def clients(owner, provider):
    cfg = setup_profile(owner)
    root = owner.root
    profile = root / "startup.json"
    model_url = f"http://127.0.0.1:{provider.server_port}/v1"
    bins = root / "bin"
    bins.mkdir()
    for name in ("node", "pi", "codex", "python3"):
        (bins / name).symlink_to(shutil.which(name))
    path = str(bins) + ":/usr/bin:/bin"
    assert not shutil.which("coforge-computer", path=path)
    env = {"PATH": path, "HOME": str(root), "LANG": "C.UTF-8",
           "MARS_PRIVATE_STARTUP": str(profile), "MARS_PYTHON": sys.executable,
           "LEDGER_DATA": str(root / "ledger"), "PI_CODING_AGENT_DIR": str(root / "pi"),
           "CODEX_HOME": str(root / "codex"), "LEDGER_FIXTURE_KEY": "local-test",
           "PYTHONPATH": os.environ.get("PYTHONPATH", "")}
    (root / "pi").mkdir()
    (root / "pi/models.json").write_text(json.dumps({"providers": {"ledger-fixture": {
        "baseUrl": model_url, "apiKey": "local-test", "api": "openai-completions",
        "models": [{"id": "ledger-fixture", "name": "Fixture", "contextWindow": 32768, "maxTokens": 2048}]
    }}}))
    configure_codex(root / "codex")
    (root / "codex/config.toml").write_text(f"""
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
""")
    pi = ["pi", "--offline", "--no-extensions", "--extension", str(ROOT / "connectors/pi.ts"),
          "--provider", "ledger-fixture", "--model", "ledger-fixture", "-p"]
    codex = ["codex", "exec", "--skip-git-repo-check", "--dangerously-bypass-hook-trust",
             "--sandbox", "read-only", "--color", "never"]
    return cfg, profile, env, pi, codex


def exercise(owner, provider):
    root = owner.root
    cfg, profile, env, pi, codex = clients(owner, provider)

    def run(command):
        first = len(provider.requests)
        cli([*command, "Check fixture"], env, root)
        return json.dumps(provider.requests[first], ensure_ascii=False)

    def add(key, scope=None):
        owner.memory("save", revision="new", key=key, conversationId=scope,
                     **{**FIELDS, "content": "STARTUP_" + key.upper()})

    add("global")
    add("hidden", str(uuid4()))
    for name, command in [("pi", pi), ("codex", codex)]:
        save(profile, cfg)
        first = run(command)
        assert "STARTUP_GLOBAL" in first and "STARTUP_HIDDEN" not in first, name + " first"
        if name == "pi":
            session = next((root / "pi/sessions").rglob("*.jsonl"))
            session_id = json.loads(session.read_text().splitlines()[0])["id"]
            resume = [*pi, "--session", str(session)]
        else:
            session = next((root / "codex/sessions").rglob("*.jsonl"))
            session_id = json.loads(session.read_text().splitlines()[0])["payload"]["id"]
            resume = [*codex, "resume", session_id]
        scope = str(uuid4())
        add(name, scope)
        cfg["sessions"][name] = {session_id: [scope]}
        save(profile, cfg)
        second = run(resume)
        assert "STARTUP_" + name.upper() in second and "STARTUP_HIDDEN" not in second, name + " resume"
        print(name, "cold and scoped resume passed", flush=True)
    # The prior runs were startup only. Opt in to capture and private tools
    # for this Agent, then check Pi resume and direct evidence on a fresh turn.
    cfg["runtime"] = dict(tools=True, capture=True, sessionsRoot=dict(pi=str(root/"pi/sessions")))
    save(profile, cfg)
    cli([*pi, "Decision: LEDGER_STARTUP_TOKEN Thursday. Temporary marker OMIT_PI"], env, root)
    file = max((root/"pi/sessions").rglob("*.jsonl"), key=lambda p:p.stat().st_mtime_ns)
    cli([*pi, "--session", str(file), "Important: Second appointment Friday"], env, root)
    first = len(provider.requests)
    cli([*pi, "Find prior decision"], env, root)
    outputs = [m for request in provider.requests[first:] for m in request.get("messages",[]) if m["role"]=="tool"]
    assert "LEDGER_STARTUP_TOKEN Thursday" in json.dumps(outputs), outputs
    from ledger.private_owner import LocalOwner
    owner_store = LocalOwner(owner.data, root, cfg["binding"])
    with owner_store.session(startup=True):
        with owner_store.bound(cfg["space"]).store.connect() as db:
            from ledger.private_records import decode_document
            texts = [decode_document(r[0])[0]["content"] for r in db.execute("SELECT document FROM private_revisions")]
            assert "OMIT_PI" not in str(texts)
            assert texts.count("LEDGER_STARTUP_TOKEN Thursday.") == texts.count("Second appointment Friday") == 1
            assert "Check fixture" not in texts
    from ledger.private_recall import tool
    with patch.dict(os.environ, MARS_PRIVATE_STARTUP=str(profile)):
        session_id = json.loads(file.read_text().splitlines()[0])["id"]
        def lookup(name, **kwargs):
            return tool("pi", session_id, str(root), "ledger_"+name, kwargs)
        hit = lookup("search", query="LEDGER_STARTUP_TOKEN")["items"][0]
        assert "OMIT_PI" not in str(hit)
        assert lookup("read", id=hit["id"], original=True)["status"] == "denied"
        cfg["runtime"]["sourceSessions"] = {"pi": [session_id]}
        save(profile, cfg)
        original = lookup("read", id=hit["id"], original=True)
        assert "OMIT_PI" in original["message"]["text"]
    print("Pi opt-in capture, resume, deduplication, private search and live source passed", flush=True)
    # A resumed transcript may contain earlier context. A new marker must
    # never be attached by the startup hook while the selection is paused.
    add("paused")
    stopped = owner.op("stop", confirmedStopped=True, reason="manual")
    save(profile, {**cfg, "revision": stopped["revision"]})
    for command in (pi, codex):
        assert "STARTUP_" not in run(command), command[0] + " stopped"
    assert "STARTUP_PAUSED" not in run(resume)
    assert not (root / "ledger").exists()
    print("Stopped clients omit private history. No native capture.")


def exercise_changes(owner, provider, client):
    """Only CLI prompts write memory. Inspect cold requests and actual tool responses."""
    root = owner.root
    cfg, profile, env, pi, codex = clients(owner, provider)
    command = pi if client == "pi" else codex
    sessions = root / client / "sessions"
    cfg["runtime"] = dict(tools=True, capture=True, sessionsRoot={client: str(sessions)})
    save(profile, cfg)
    if client == "codex":
        with (root / "codex/config.toml").open("a") as config:
            config.write(f"""
[mcp_servers.memory-ledger]
command = {json.dumps(sys.executable)}
args = [{json.dumps(str(ROOT / "connectors/codex_mcp.py"))}, "--private"]
startup_timeout_sec = 10
default_tools_approval_mode = "writes"
[mcp_servers.memory-ledger.env]
MARS_PRIVATE_STARTUP = {json.dumps(str(profile))}
PYTHONPATH = {json.dumps(env["PYTHONPATH"])}
""")

    old, new, other = "以后周报用中文", "以后周报改为法文", "以后邮件用日语"

    def check(stage, expected, keep_other):
        first = len(provider.requests)
        cli([*command, "PRIVATE_WEEKLY_TRACE"], env, root)
        requests = provider.requests[first:]
        brief = json.dumps(requests[0], ensure_ascii=False)
        outputs = [m for m in requests[-1].get("messages", []) if m["role"] == "tool"]
        outputs += [m for m in requests[-1].get("input", []) if m.get("type") == "function_call_output"]
        results = list(search_results(outputs))
        assert len(results) == 1, (client, stage, outputs)
        hits = [hit["title"] for hit in results[0]]
        visible = [rule for rule in (old, new) if rule in brief]
        print(json.dumps(dict(client=client, cold_start=stage, brief=visible, email=other in brief,
                              ledger_search=hits), ensure_ascii=False), flush=True)
        assert visible == hits == expected and (other in brief) == keep_other
        for rule in (old, new):
            if rule not in expected:
                assert rule not in json.dumps(results, ensure_ascii=False)

    cli([*command, old], env, root)
    transcript = next(sessions.rglob("*.jsonl"))
    if client == "pi":
        resume = [*pi, "--session", str(transcript)]
    else:
        session = json.loads(transcript.read_text().splitlines()[0])["payload"]["id"]
        resume = [*codex, "resume", session]
    check("original", [old], False)
    for prompt in (other, "今天午饭吃面", "更正：" + new):
        cli([*resume, prompt], env, root)
    check("corrected", [new], True)
    withdrawal = "撤回周报用法文的要求" if client == "codex" else "撤回上一条周报语言偏好"
    for prompt in ("你好", "多谢", withdrawal):
        cli([*resume, prompt], env, root)
    check("withdrawn", [], True)
    assert len(owner.memory("list", archived=True)["entries"]) == 2
    assert not (root / "ledger").exists()


def run_fixture(test, *args):
    owner = OwnerFixture()
    owner.setUp()
    try:
        with ThreadingHTTPServer(("127.0.0.1", 0), InferenceFixture) as provider:
            provider.requests = []
            threading.Thread(target=provider.serve_forever, daemon=True).start()
            try:
                test(owner, provider, *args)
            finally:
                provider.shutdown()
    finally:
        owner.doCleanups()


if __name__ == "__main__":
    run_fixture(exercise)
    for name in ("pi", "codex"):
        run_fixture(exercise_changes, name)
