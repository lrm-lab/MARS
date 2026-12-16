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
from scoped_smoke import ROOT, exchange, scoped_server, url
from ledger.scoped import SpaceCatalog
from ledger.browser_spaces import BrowserSpaces
from ledger.publications import publish


def main():
    with TemporaryDirectory(prefix="mars-scoped-native-") as directory, \
            ThreadingHTTPServer(("127.0.0.1", 0), InferenceFixture) as provider:
        provider.requests = []
        worker = Thread(target=provider.serve_forever, daemon=True)
        worker.start()
        root = Path(directory)
        catalog = SpaceCatalog(root / "mars")
        project = catalog.create_space("work", "shared", "release")["space"]
        personal = catalog.create_space("work", "user", "alice")["space"]
        def viewer(member):
            return BrowserSpaces(catalog, "https://coforge.test/oidc", {"workspace_id": "work", "sub": member})
        alice, bob, outsider = [viewer(member) for member in ("alice", "bob", "outsider")]
        inbox = alice.create({"name": "Pi only"})["space"]
        group = alice.create({"name": "Published decisions", "kind": "shared"})["space"]
        alice.grant(group, {"member": "bob", "role": "read"})
        pi_inbox = alice.issue(inbox, {"name": "Pi", "role": "write"})
        codex_reader = bob.issue(group, {"name": "Codex", "role": "read"})
        pi_private = catalog.create_space("work", "agent", "alice/pi")["space"]
        codex_private = catalog.create_space("work", "agent", "alice/codex")["space"]
        pi_only = catalog.issue(pi_private, "alice/pi", "write")
        codex_only = catalog.issue(codex_private, "alice/codex", "write")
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
                pi_project = catalog.issue(project, "alice", "write")
                codex_project = catalog.issue(project, "bob", "write")
                pi = profile(root, endpoint, "pi", {
                    "project": (pi_project, True),
                    "tool": (pi_only, True),
                    "personal": (catalog.issue(personal, "alice", "write"), True),
                })
                codex = profile(root, endpoint, "codex", {
                    "project": (codex_project, True),
                    "tool": (codex_only, True),
                    "personal": (catalog.issue(personal, "alice", "read"), False),
                })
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
                assert "PI_SCOPED_VERIFIED" in cli(pi_args + ["PI_SCOPED_SAVE PRIVATE_SPACE"], env, root)
                assert "CODEX_SCOPED_VERIFIED" in cli(codex_args + ["CODEX_SCOPED_SAVE PRIVATE_SPACE"], env, root)
                for space, credential, title in ((pi_private, pi_only, "Amber note"),
                                                  (codex_private, codex_only, "Cerulean note")):
                    status, result = exchange(endpoint, url(space), credential["token"])
                    assert status == 200 and [item["title"] for item in result["items"]] == [title]
                assert exchange(endpoint, url(project), pi_project["token"])[1]["items"] == []
                assert "PI_SCOPED_VERIFIED" in cli(pi_args + ["PI_SCOPED_READ PRIVATE_SPACE"], env, root)
                assert "CODEX_SCOPED_VERIFIED" in cli(codex_args + ["CODEX_SCOPED_READ PRIVATE_SPACE"], env, root)
                assert "PI_SCOPED_VERIFIED" in cli(pi_args + ["PI_SCOPED_SAVE PERSONAL_SPACE"], env, root)
                assert "CODEX_SCOPED_VERIFIED" in cli(codex_args + ["CODEX_SCOPED_READ PERSONAL_SPACE"], env, root)
                assert "PI_SCOPED_VERIFIED" in cli(pi_args + ["PI_SCOPED_SAVE"], env, root)
                assert "CODEX_SCOPED_VERIFIED" in cli(codex_args + ["CODEX_SCOPED_READ"], env, root)
                assert "CODEX_SCOPED_VERIFIED" in cli(codex_args + ["CODEX_SCOPED_SAVE"], env, root)
                assert "PI_SCOPED_VERIFIED" in cli(pi_args + ["PI_SCOPED_READ"], env, root)
                # Move the two project aliases to a private Pi inbox and a separate Bob group.
                profile(root, endpoint, "pi", {"project": (pi_inbox, True)})
                profile(root, endpoint, "codex", {"project": (codex_reader, False)})
                assert "PI_SCOPED_VERIFIED" in cli(pi_args + ["PI_SCOPED_SAVE"], env, root)
                record = exchange(endpoint, url(inbox), pi_inbox["token"])[1]["items"][0]
                assert exchange(endpoint, url(inbox), codex_reader["token"])[0] == 403
                assert not exchange(endpoint, url(group), codex_reader["token"])[1]["items"]
                assert outsider.list() == []
                for version, date in enumerate(("Monday", "Friday"), start=1):
                    conclusion = {"target": group, "title": "Amber deadline", "body": "Amber approved evidence: " + date}
                    preview = publish(alice, inbox, record["id"], conclusion)
                    saved = publish(alice, inbox, record["id"],
                                    {**conclusion, "confirmation": preview["confirmation"]})
                    assert saved["revision"] == version
                    assert "CODEX_SCOPED_VERIFIED" in cli(codex_args + ["CODEX_SCOPED_READ"], env, root)
                    items = exchange(endpoint, url(group), codex_reader["token"])[1]["items"]
                    assert len(items) == 1 and items[0]["excerpt"] == conclusion["body"]
                # A different opt-in profile connects both installed clients to the published view.
                catalog.published_clients = True
                both = {"target": group, "title": "Amber Cerulean",
                        "body": "Amber approved evidence and Cerulean approved evidence"}
                preview = publish(alice, inbox, record["id"], both)
                publish(alice, inbox, record["id"], {**both, "confirmation": preview["confirmation"]})
                first = alice.issue(group, {"name": "Pi", "role": "published"})
                second = bob.issue(group, {"name": "Codex", "role": "published"})
                profile(root, endpoint, "pi", {"project": (first, False)})
                profile(root, endpoint, "codex", {"project": (second, False)})
                assert "PI_SCOPED_VERIFIED" in cli(pi_args + ["PI_SCOPED_READ"], env, root)
                assert "CODEX_SCOPED_VERIFIED" in cli(codex_args + ["CODEX_SCOPED_READ"], env, root)
                alice.revoke(group, first["credential"])
                published_path = f"/v1/published/{group}/entries"
                assert exchange(endpoint, published_path, first["token"])[0] == 403
                assert exchange(endpoint, published_path, second["token"])[0] == 200
                alice.grant(group, {"member": "bob", "role": None})
                assert exchange(endpoint, published_path, second["token"])[0] == 403
                assert exchange(endpoint, url(group), codex_reader["token"])[0] == 401
                assert bob.list() == []
        finally:
            provider.shutdown()
            worker.join()
    print("Installed Pi and Codex verified tool isolation, personal handoff and bidirectional project sharing")


if __name__ == "__main__":
    main()
