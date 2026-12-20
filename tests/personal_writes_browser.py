"""Real browser and installed CLIs. Synthetic login, inference and temporary profiles only."""
import json
import os
from uuid import uuid4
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


class PreferenceFixture(InferenceFixture):
    """Scripted formatting depends on the tool result, never on a prompt answer."""
    def write_events(self, events):
        if getattr(self.server, "apply_preference", False):
            packet = self.server.requests[-1]
            outputs = [x for x in packet.get("messages", []) if x.get("role") == "tool"]
            outputs += [x for x in packet.get("input", []) if x.get("type") == "function_call_output"]
            if outputs:
                text = "短摘要：本周已完成校对。" if "Brief summaries" in str(outputs[-1]) else "未读取偏好。"
                raw = json.dumps(events, ensure_ascii=False)
                for default in ("PI_LEDGER_TEST_REPLY. Retain calibration at 48000 Hz.",
                                "CODEX_LEDGER_TEST_REPLY. Keep spool records for seventeen days."):
                    raw = raw.replace(default, text)
                events = json.loads(raw)
        super().write_events(events)


def exercise(case, provider, host):
    root = case.root
    case.host = host
    case.catalog.personal_writes = True
    pi, pi_key, pi_profile = case.device("pi-device", write=True)
    cx, cx_key, cx_profile = case.device("codex-device", write=True)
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
# Synthetic run only, limited to this isolated MCP server and two write tools.
[mcp_servers.mars-spaces.tools.mars_remember]
approval_mode = "approve"
[mcp_servers.mars-spaces.tools.mars_revise]
approval_mode = "approve"
''')
    apps = (["pi","--offline","--no-session","--no-skills","--no-context-files","--no-extensions","-e", str(ROOT/"connectors/pi-scoped.ts"),
             "--provider","fixture","--model","fixture","-p"],
            ["codex","exec","--ephemeral","--skip-git-repo-check","--sandbox","read-only","--color","never"])
    def turn(client, prompt, steps):
        provider.requests=[]
        provider.revision_steps=steps
        app=apps[client]
        config=dict(env,MARS_PROFILE=str(pi_profile)) if client==0 else env
        provider.apply_preference = prompt == "请按我的习惯写周报。"
        reply=cli([*app,"REVISION_HANDOFF "+prompt],config,root)
        if provider.apply_preference:
            assert "Brief summaries" not in json.dumps(provider.requests[0])
            assert "短摘要" in reply
        # The first request cannot already contain the synthetic marker from a prior session.
        assert "CLOUDNOTE" not in json.dumps(provider.requests[0])
        last=provider.requests[-1]
        outputs=[x for x in last.get("messages",[]) if x["role"]=="tool"]
        outputs+=[x for x in last.get("input",[]) if x.get("type")=="function_call_output"]
        assert len(outputs)==len(steps)
        print(app[0],prompt,len(steps),flush=True)
        assert all(secret not in json.dumps(provider.requests) for secret in (pi['code'],cx['code'],pi_key,cx_key))
        return outputs

    with Popen(["node","personal-writes.test.mjs",host,case.space],cwd=ROOT/"portal",
               stdin=PIPE,stdout=PIPE,text=True) as proc:
        try:
            proc.stdin.write(pi["code"]+"\n"+cx["code"]+"\n")
            proc.stdin.flush()
            assert proc.stdout.readline().strip()=="before-Pi"
            print("390/1440 owner confirmation, cancel without grant, 2 separate grants OK",flush=True)
            store=case.catalog.store(case.space)
            def count():
                with store.connect() as db:
                    return db.execute("SELECT count(*) FROM scoped_creates").fetchone()[0]
            assert count()==0
            for idx in (0,1):
                turn(idx,"今天聊聊旅行吧。",[])
                turn(idx,"仅这一次用英文回答。",[])
                assert count()==idx
                title="Weekly"+str(idx)
                marker="CLOUDNOTE"+uuid4().hex
                key=str(uuid4())
                new=("mars_remember",dict(space="personal",request_id=key,title=title,body=marker+" Monday"))
                out=turn(idx,"请记住我每周一要周报。",[new,new])
                assert count()==idx+1
                row=case.alice(case.path+"?q="+title)["items"][0]
                ref=dict(space="personal",id=row["id"])
                assert all(ref["id"] in str(x) for x in out)
                read=("mars_read",ref)
                search=("mars_search",dict(space="personal",q=title))
                found=turn(1-idx,"周报安排是什么？",[search,read])
                assert [(r["id"],r["version"]) for r in find_hits(found[0])]==[(ref["id"],1)]
                assert marker+" Monday" in str(found[1])
                change=("mars_revise",dict(ref,action="correct",body=marker+" Friday",expected_version=1,reason="Change"))
                out=turn(1-idx,"请把周报改为周五。",[read,change,change])
                assert ref["id"] in str(out[1]) and '409' in str(out[2])
                updated=turn(idx,"再看周报安排。",[search,read])
                assert [(r["id"],r["version"]) for r in find_hits(updated[0])]==[(ref["id"],2)]
                assert marker+" Friday" in str(updated[1])
                delete=("mars_revise",dict(ref,action="withdraw",expected_version=2,reason="Cancel"))
                out=turn(idx,"请撤回这条周报安排。",[read,delete])
                assert "withdrawn" in str(out[1])
                missing=turn(1-idx,"核实撤回。",[read,search])
                assert "404" in str(missing[0]) and not find_hits(missing[1])
                assert count()==idx+1
                print(apps[idx][0],"created, retry 1 ID ->",apps[1-idx][0],
                      "read v1, correct v2, stale 409 -> creator read v2, withdraw v3 -> peer 404, empty search",flush=True)
                scan(root,marker)
            retain=("mars_remember",dict(space="personal",title="Preference",body="Brief summaries"))
            out=turn(1,"请记住我喜欢简短摘要。",[retain])
            current=case.alice(case.path+"?q=Preference")["items"][0]["id"]
            assert current in str(out)
            read=("mars_read",dict(space="personal",id=current))
            for idx in (0,1):
                applied=turn(idx,"请按我的习惯写周报。",[("mars_search",dict(space="personal",q="Preference")),read])
                assert "Brief summaries" in str(applied[-1])
                print(apps[idx][0],"fresh session: scripted short summary from stored preference",flush=True)
            for idx,stage in enumerate(("before-Codex","done")):
                proc.stdin.write("revoke\n")
                proc.stdin.flush()
                assert proc.stdout.readline().strip()==stage
                failed_marker="DENIEDNOTE"+uuid4().hex
                fail=("mars_remember",dict(space="personal",title="Denied",body=failed_marker))
                denied=turn(idx,"请读偏好并保存。",[read,fail])
                scan(root,failed_marker)
                assert all("403" in str(x) and "Do not save elsewhere" in str(x) for x in denied)
                assert "Brief summaries" not in str(denied) and count()==3
                if idx==0:
                    kept=turn(1,"周报怎么写？",[read,retain])
                    assert "Brief summaries" in str(kept[0]) and current in str(kept[1])
                print(apps[idx][0],"revoke: new session read and write 403; receipts unchanged",flush=True)
            assert proc.wait(timeout=12)==0
        finally:
            if proc.poll() is None:
                proc.terminate()


def scan(root, marker):
    matches=set()
    for path in root.rglob("*"):
        if path.is_file() and not path.is_symlink() and marker.encode() in path.read_bytes():
            matches.add(path.suffix or "other")
    print("Temporary client HOME marker file extensions",sorted(matches),flush=True)
    assert not matches
    assert not any((root/".local/share"/d).exists() for d in ("memory-ledger","mars"))


if __name__=="__main__":
    case=PersonalDevices()
    try:
        case.setUp()
        login=SimpleNamespace(verifier=case.catalog.coforge, current=lambda cookie:dict(
            workspace_id="workspace-a",sub="alice",name="Alice"))
        with scoped_server(case.catalog, manifest("https://mars.test"),login,handler=HostedHandler) as host, \
                ThreadingHTTPServer(("127.0.0.1",0),PreferenceFixture) as provider:
            login.origin=host
            Thread(target=provider.serve_forever,daemon=True).start()
            try:
                exercise(case,provider,host)
            finally:
                provider.shutdown()
    finally:
        case.doCleanups()
