"""Exercise cross-client scoped memory through installed Pi and Codex binaries."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from http.server import ThreadingHTTPServer

from connectors_smoke import InferenceFixture, cli
from scoped_mcp_smoke import profile
from scoped_smoke import ROOT, scoped_server
from ledger.scoped import SpaceCatalog


def main():
    with TemporaryDirectory(prefix="mars-scoped-native-") as directory, \
            ThreadingHTTPServer(("127.0.0.1", 0), InferenceFixture) as provider:
        provider.requests = []
        worker = Thread(target=provider.serve_forever, daemon=True)
        worker.start()
        root = Path(directory)
        catalog = SpaceCatalog(root / "mars")
        project = catalog.create_space("work", "shared", "release")["space"]
        pi_config, codex_config = root / "pi", root / "codex"
        pi_config.mkdir()
        codex_config.mkdir()
        provider_url = f"http://127.0.0.1:{provider.server_port}/v1"
        env = {**os.environ, "PI_CODING_AGENT_DIR": str(pi_config), "CODEX_HOME": str(codex_config),
               "LEDGER_FIXTURE_KEY": "local-test", "MARS_PYTHON": sys.executable}
        (pi_config / "models.json").write_text(json.dumps({"providers": {"ledger-fixture": {
            "baseUrl": provider_url, "apiKey": "local-test", "api": "openai-completions",
            "models": [{"id": "ledger-fixture", "name": "Fixture", "contextWindow": 32768, "maxTokens": 2048}],
        }}}))
        try:
            with scoped_server(catalog) as endpoint:
                pi = profile(root, endpoint, "pi", {"project": (catalog.issue(project, "alice", "write"), True)})
                codex = profile(root, endpoint, "codex", {"project": (catalog.issue(project, "bob", "write"), True)})
                (codex_config / "config.toml").write_text(f'''
model = "gpt-5.4"
model_provider = "fixture"
web_search = "disabled"
approval_policy = "never"
[features]
hooks = false
memories = false
[model_providers.fixture]
name = "Fixture"
base_url = "{provider_url}"
env_key = "LEDGER_FIXTURE_KEY"
request_max_retries = 0
stream_max_retries = 0
[mcp_servers.mars-spaces]
command = {json.dumps(sys.executable)}
args = [{json.dumps(str(ROOT / "connectors/scoped_mcp.py"))}, "--profile", {json.dumps(str(codex))}]
startup_timeout_sec = 5
default_tools_approval_mode = "approve"
''')
                pi_args = ["pi", "--offline", "--no-extensions", "-e", str(ROOT / "connectors/pi-scoped.ts"),
                           "--provider", "ledger-fixture", "--model", "ledger-fixture", "-p"]
                codex_args = ["codex", "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never"]
                env["MARS_PROFILE"] = str(pi)
                assert "PI_SCOPED_VERIFIED" in cli(pi_args + ["PI_SCOPED_SAVE"], env, root)
                assert "CODEX_SCOPED_VERIFIED" in cli(codex_args + ["CODEX_SCOPED_READ"], env, root)
                assert "CODEX_SCOPED_VERIFIED" in cli(codex_args + ["CODEX_SCOPED_SAVE"], env, root)
                assert "PI_SCOPED_VERIFIED" in cli(pi_args + ["PI_SCOPED_READ"], env, root)
        finally:
            provider.shutdown()
            worker.join()
    print("Installed Pi and Codex both saved, searched and read evidence through a shared Space")


if __name__ == "__main__":
    main()
