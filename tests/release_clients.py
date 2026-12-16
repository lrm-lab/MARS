"""Test only installed commands in a disposable HOME, outside the checkout."""
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading

from connectors_smoke import InferenceFixture, cli, endpoint, find_hits


@contextmanager
def serve(mars, env, home):
    app = subprocess.Popen([mars, "serve", "--port", "0"], env=env, cwd=home, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        url = app.stdout.readline().strip().split()[-1]
        assert url.startswith("http://127.0.0.1:")
        hint = app.stderr.readline()
        assert "Keyword search is available" in hint and "python3 -m ledger" not in hint, hint
        data = Path(env.get("LEDGER_DATA", home / ".local/share/memory-ledger"))
        token = (data / "access-token").read_text().strip()
        yield lambda route: endpoint(url, token, route)
    finally:
        app.terminate()
        app.wait(timeout=10)


def clients(home, provider, old, new):
    mars = home / ".local/bin/mars"
    agent = home / "pi"
    codex = home / "codex"
    agent.mkdir()
    codex.mkdir()
    env = dict(PATH=os.environ["PATH"], HOME=str(home), LANG="C.UTF-8", CODEX_HOME=str(codex),
               PI_CODING_AGENT_DIR=str(agent), LEDGER_FIXTURE_KEY="local-test")
    model = f"http://127.0.0.1:{provider.server_port}/v1"
    (agent / "models.json").write_text(json.dumps({"providers": {"fixture": {
        "baseUrl": model, "apiKey": "local-test", "api": "openai-completions",
        "models": [{"id": "fixture", "name": "Fixture", "contextWindow": 32768, "maxTokens": 2048}]
    }}}))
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
base_url = "{model}"
env_key = "LEDGER_FIXTURE_KEY"
request_max_retries = 0
stream_max_retries = 0
''')
    hooks = codex / "hooks.json"
    hooks.write_text('{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"true"}]}]}}')
    (agent / "settings.json").write_text('{"quietStartup":true}')
    configs = [agent / "settings.json", agent / "models.json", codex / "config.toml", hooks]
    original = {file: file.read_bytes() for file in configs}

    def install(path):
        cli(["python3", "-I", str(path)], env, home)
        version = cli([mars, "--version"], env, home).strip()
        assert path.name == f"mars-{version}-linux.pyz"
        assert all(file.read_bytes() == content for file, content in original.items())
        print("Installed", version, "with existing settings intact", flush=True)

    install(old)
    pi = [mars, "pi", "--offline", "--no-extensions", "--provider", "fixture", "--model", "fixture", "-p"]
    # Only the synthetic, noninteractive fixture grants its own simulated writes.
    cx = [mars, "codex", "-c", 'mcp_servers.mars_local.default_tools_approval_mode="approve"',
          "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never"]

    def run(client, prompt, config):
        provider.requests.clear()
        cli([*client, prompt], config, home)
        last = provider.requests[-1]
        outputs = [m for m in last.get("messages", []) if m["role"] == "tool"]
        outputs += [m for m in last.get("input", []) if m.get("type") == "function_call_output"]
        assert len(outputs) == 1, (client[1], prompt, len(outputs))
        return {hit["title"] for hit in find_hits(outputs)}

    private = dict(env, LEDGER_DATA=str(home / "codex store"))
    with serve(mars, env, home) as local, serve(mars, private, home) as other:
        run(pi, "PI_EXPLICIT_SAVE", env)
        run(cx, "RELEASE_CODEX_SAVE", private)
        assert run(pi, "RELEASE_LOOKUP", env) == {"Copper rehearsal"}
        assert run(cx, "RELEASE_LOOKUP", private) == {"Silver rehearsal"}
        assert local("search?collection=threads&q=PI_EXPLICIT_SAVED")["items"] == []
        assert other("search?collection=threads&q=CODEX_LEDGER_TEST_REPLY")["items"] == []
        before = local("search?q=Copper")["items"][0]
        print("Independent Pi and Codex writes and new-session searches isolated", flush=True)
    db = home / ".local/share/memory-ledger/ledger.db"
    snapshot = db.read_bytes()
    install(new)
    install(new)
    assert db.read_bytes() == snapshot
    with serve(mars, env, home) as local, serve(mars, private, home):
        assert local("search?q=Copper")["items"][0]["id"] == before["id"]
        assert run(cx, "RELEASE_LOOKUP", env) == {"Copper rehearsal"}
        assert run(pi, "RELEASE_LOOKUP", private) == {"Silver rehearsal"}
        cli([*cx, "CODEX_EXPLICIT_PI"], env, home)
        assert "Leave 19 minutes" in json.dumps(provider.requests[-1])
        run(cx, "RELEASE_CODEX_SAVE", env)
        run(pi, "PI_EXPLICIT_SAVE", private)
        for config, client in ((env, pi), (private, cx)):
            assert run(client, "RELEASE_LOOKUP", config) == {"Copper rehearsal", "Silver rehearsal"}
        assert all(file.read_bytes() == content for file, content in original.items())
        print("Upgrade and reinstall kept both libraries, cross-client read and settings", flush=True)
        for _ in range(2):
            cli([mars, "codex-hooks", "install"], env, home)
        assert hooks.read_text().count(" _hook ") == 4
        # Only this synthetic CODEX_HOME contains hooks for the CLI fixture.
        cli([*cx, "--dangerously-bypass-hook-trust", "Check synthetic hook"], env, home)
        assert local("search?source=codex&collection=threads&q=CODEX_LEDGER_TEST_REPLY")["items"]
        cli([mars, "codex-hooks", "remove"], env, home)
        assert json.loads(hooks.read_text()) == json.loads(original[hooks])
        print("Optional hooks capture, idempotence and removal passed", flush=True)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="mars release ") as scratch, \
            ThreadingHTTPServer(("127.0.0.1", 0), InferenceFixture) as provider:
        provider.requests = []
        threading.Thread(target=provider.serve_forever, daemon=True).start()
        try:
            clients(Path(scratch), provider, *[Path(arg).resolve() for arg in sys.argv[1:]])
        finally:
            provider.shutdown()
