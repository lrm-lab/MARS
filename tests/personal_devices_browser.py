"""Real browser and installed CLIs. Synthetic login, inference and temporary profiles only."""
import json
import os
from http.server import ThreadingHTTPServer
from subprocess import Popen, PIPE
import sys
from threading import Thread
from types import SimpleNamespace

from connectors_smoke import ROOT, InferenceFixture, cli, find_hits
from personal_devices_smoke import PersonalDevices
from scoped_smoke import scoped_server
from deploy.hosted import HostedHandler
from ledger.coforge_app import manifest


def exercise(case, provider, host):
    root = case.root
    case.host = host
    pi, _, pi_profile = case.device("pi-device")
    cx, _, cx_profile = case.device("codex-device")
    pi_config, codex_config = root/"pi", root/"codex"
    pi_config.mkdir()
    codex_config.mkdir()
    env = dict(PATH=os.environ["PATH"], HOME=str(root), LANG="C.UTF-8", MARS_PYTHON=sys.executable,
               PI_CODING_AGENT_DIR=str(pi_config), CODEX_HOME=str(codex_config), LEDGER_FIXTURE_KEY="local-test")
    provider_url = f"http://127.0.0.1:{provider.server_port}/v1"
    (pi_config/"models.json").write_text(json.dumps({"providers": {"fixture": {
        "baseUrl": provider_url, "apiKey": "local-test", "api": "openai-completions",
        "models": [{"id":"fixture", "name":"Fixture", "contextWindow":32768, "maxTokens":2048}]}}}))
    (codex_config/"config.toml").write_text(f'''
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
args = [{json.dumps(str(ROOT / "connectors/scoped_mcp.py"))}, "--profile", {json.dumps(str(cx_profile))}]
startup_timeout_sec = 8
''')
    apps = (["pi","--offline","--no-extensions","-e", str(ROOT/"connectors/pi-scoped.ts"),
             "--provider","fixture","--model","fixture","-p"],
            ["codex","exec","--skip-git-repo-check","--sandbox","read-only","--color","never"])
    with Popen(["node","personal-devices.test.mjs",host,case.space],cwd=ROOT/"portal",
               stdin=PIPE,stdout=PIPE,text=True) as proc:
        try:
            proc.stdin.write(pi["code"]+"\n"+cx["code"]+"\n")
            proc.stdin.flush()
            for stage in ("created","corrected","revoked"):
                assert proc.stdout.readline().strip()==stage, stage
                expected = 1 if stage=="created" else 2
                day = "Monday" if expected==1 else "Friday"
                if stage=="created":
                    key=case.alice(case.path)["items"][0]["id"]
                for app in apps:
                    provider.requests=[]
                    provider.revision_steps=[("mars_search",dict(space="personal",q="Weekly")),
                                             ("mars_read",dict(space="personal",id=key))]
                    config = dict(env,MARS_PROFILE=str(pi_profile)) if app[0]=="pi" else env
                    cli([*app,"REVISION_HANDOFF"], config, root)
                    last = provider.requests[-1]
                    outputs = [x for x in last.get("messages",[]) if x["role"]=="tool"]
                    outputs += [x for x in last.get("input",[]) if x.get("type")=="function_call_output"]
                    assert len(outputs)==2
                    body = json.dumps(outputs[-1])
                    if stage=="revoked" and app[0]=="pi":
                        assert all("403" in json.dumps(o) for o in outputs)
                        assert "Friday" not in json.dumps(outputs)
                    else:
                        assert [(item["id"],item["version"]) for item in find_hits(outputs[0])]==[(key,expected)]
                        assert key in body and "Review "+day in body
                    print(stage,app[0],"OK",flush=True)
                proc.stdin.write("next\n")
                proc.stdin.flush()
            assert proc.wait(timeout=12)==0
        finally:
            if proc.poll() is None:
                proc.terminate()


if __name__=="__main__":
    case=PersonalDevices()
    try:
        case.setUp()
        login=SimpleNamespace(verifier=case.catalog.coforge, current=lambda cookie:dict(
            workspace_id="workspace-a",sub="alice",name="Alice"))
        with scoped_server(case.catalog, manifest("https://mars.test"),login,handler=HostedHandler) as host, \
                ThreadingHTTPServer(("127.0.0.1",0),InferenceFixture) as provider:
            login.origin=host
            Thread(target=provider.serve_forever,daemon=True).start()
            try:
                exercise(case,provider,host)
            finally:
                provider.shutdown()
    finally:
        case.doCleanups()
