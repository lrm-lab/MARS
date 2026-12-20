"""Three real Codex processes under one disposable HOME, no daemon or live provider."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from unittest.mock import patch
from uuid import uuid4

from connectors_smoke import InferenceFixture, cli, find_hits
from ledger.private_codex import private_codex
from private_startup_smoke import B, GOLD, INSTALL, save
from ledger.private_owner import LocalOwner


def skill(home, label):
    p = home / ".agents/skills" / label
    p.mkdir(parents=True)
    (p / "SKILL.md").write_text(f"---\nname: {label}\ndescription: Example {label} fixture\n---\nExample.\n")


class Provider(InferenceFixture):
    def do_POST(self):
        if not self.path.endswith("/embeddings"):
            return super().do_POST()
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.indexed.extend(data["input"])
        vectors = [dict(index=i, embedding=[1, 0] if "PROJECTDAY" in value else [0, 1])
                   for i, value in enumerate(data["input"])]
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(dict(data=vectors)).encode())


class Client:
    def __init__(self, stack, home, tag, private):
        self.tag = tag
        self.provider = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Provider))
        self.provider.requests = []
        self.provider.indexed = []
        threading.Thread(target=self.provider.serve_forever, daemon=True).start()
        stack.callback(self.provider.shutdown)
        self.binding = dict(B, agent=str(uuid4()))
        self.project = home / B["workspace"] / "agents" / self.binding["agent"] if private else home/"personal"
        self.project.mkdir(parents=True, mode=0o700)
        self.codex = self.project / "runtime" if private else home/".codex"
        self.codex.mkdir(mode=0o700)
        self.env = dict(HOME=str(home), CODEX_HOME=str(self.codex), PATH=os.environ["PATH"], LANG="C.UTF-8",
                        LEDGER_FIXTURE_KEY="local-test", PYTHONPATH=os.environ.get("PYTHONPATH",""))
        config = f'''model = "gpt-5.4"
model_provider = "fixture"
web_search = "disabled"
approval_policy = "never"
[features]
hooks = true
memories = false
[model_providers.fixture]
name = "Fixture"
base_url = "http://127.0.0.1:{self.provider.server_port}/v1"
env_key = "LEDGER_FIXTURE_KEY"
request_max_retries = 0
stream_max_retries = 0
'''
        if private:
            skill(self.project, "local-" + tag)
            self.profile = home / (tag + "-startup.json")
            self.owner = LocalOwner(home / "data", home, self.binding)
            self.op("stop", confirmedStopped=True, reason="manual")
            self.op("switch", installation=INSTALL)
            self.op("confirm")
            state = self.op("started", confirmedStarted=True)
            self.space = state["space"]
            self.op("memory", command=dict(operation="save", revision="new", key="only", title="Preference",
                                           content="BRIEF_"+tag, applicability="", source="test", kind="preference"))
            save(self.profile, dict(version=1, legacy=GOLD["settings"][0], binding=self.binding, workspaceRoot=str(home),
                                    data=str(home/"data"), installation=INSTALL, space=self.space, revision=state["revision"],
                                    project=str(self.project), sessions={}, budget=2048, runtime=dict(
                                        model=dict(LEDGER_AI_URL=f"http://127.0.0.1:{self.provider.server_port}/v1",
                                                   LEDGER_EMBED_MODEL="fixture", LEDGER_CHAT_MODEL="fixture"),
                                        capture=True, tools=True, sessionsRoot=dict(codex=str(self.codex/"sessions")))))
            launch = private_codex(self.profile, self.codex)
            self.env.update(launch["env"])
            (self.codex / "hooks.json").write_text(json.dumps({"hooks": launch["hooks"]}))
            server = launch["mcp_servers"]["mars_private"]
            config += f'''
[mcp_servers.mars_private]
command = {json.dumps(server["command"])}
args = {json.dumps(server["args"])}
startup_timeout_sec = 10
default_tools_approval_mode = "writes"
[mcp_servers.mars_private.env]
MARS_PRIVATE_STARTUP = {json.dumps(server["env"]["MARS_PRIVATE_STARTUP"])}
'''
        (self.codex / "config.toml").write_text(config)

    def op(self, action, **fields):
        s = self.owner.run(dict(action="status"))
        args = {k:s[k] for k in ("revision","installation","space","stage","freezeId") if k in s}
        if s.get("stop"):
            args.update(stopId=s["stop"]["id"], restartEpoch=s["stop"]["epoch"])
        return self.owner.run(dict(action=action, **{**args, **fields}))

    def run(self, prompt, resume=False):
        args = ["codex","exec","--skip-git-repo-check","--dangerously-bypass-hook-trust",
                "--sandbox","read-only","--color","never"]
        if resume:
            args.extend(["resume", self.session])
        first = len(self.provider.requests)
        cli([*args, prompt], self.env, self.project)
        if not resume:
            files = sorted((self.codex/"sessions").rglob("*.jsonl"), key=lambda f:f.stat().st_mtime_ns)
            self.session = json.loads(files[-1].read_text().splitlines()[0])["payload"]["id"]
        return self.provider.requests[first:]


def main():
    with ExitStack() as stack:
        home = Path(stack.enter_context(TemporaryDirectory())).resolve()
        (home/"data").mkdir(mode=0o700)
        (home/B["workspace"]).mkdir(mode=0o700)
        (home/B["workspace"]/"agents").mkdir(mode=0o700)
        skill(home, "common-example")
        personal = Client(stack,home,"home",False)
        def baseline():
            files = [home/".codex/config.toml", home/".codex/hooks.json", *home.glob(".agents/skills/*/SKILL.md")]
            return {p:p.read_bytes() if p.exists() else None for p in files}
        before = baseline()
        a,b = (Client(stack,home,tag,True) for tag in ("amber","cobalt"))
        assert a.space != b.space
        clients = [a,b,personal]
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=3))
        def parallel(fn):
            results = list(pool.map(fn,clients))
            for client,req in zip(clients,results):
                text = json.dumps(req)
                assert "common-example" in text, client.tag
                for other in clients:
                    if client != other:
                        for prefix in ("BRIEF_", "PROJECTDAY_", "local-"):
                            assert prefix+other.tag not in text, (client.tag,other.tag,prefix)
                if client == personal:
                    assert "ledger_search" not in text
                else:
                    assert "BRIEF_"+client.tag in text and "local-"+client.tag in text, client.tag
            return results
        parallel(lambda c:c.run("Decision: PROJECTDAY_"+c.tag+" Thursday. Temporary OMIT_CODEX"))
        parallel(lambda c:c.run("Important: Followup_"+c.tag,True))
        assert len({c.session for c in clients}) == 3
        print("Cold + resume: distinct sessions, personal skill visible, local skills and briefs isolated",flush=True)
        result = parallel(lambda c:c.run("CODEX_PRIVATE_PROBE" if c!=personal else "Personal follow-up"))
        for c,req in zip([a,b],result):
            outputs = [x for x in req[-1]["input"] if x.get("type")=="function_call_output"]
            assert len(outputs)==2, (c.tag,len(outputs))
            assert "deep6" in json.dumps(outputs[0]), outputs[0]
            assert any("PROJECTDAY_"+c.tag in value for value in c.provider.indexed)
            assert not any(other.tag in value for other in clients if other != c
                           for value in c.provider.indexed if "PROJECTDAY_" in value)
            hits = find_hits(outputs[0])
            assert hits and all(i["space"]==c.space for i in hits)
            assert "PROJECTDAY_"+c.tag in json.dumps(outputs[1])
            with c.owner.session(startup=True):
                with c.owner.bound(c.space).store.connect() as db:
                    turns = " ".join(r[0] for r in db.execute("SELECT document FROM private_revisions"))
                    assert "OMIT_CODEX" not in turns
                    assert "Followup_"+c.tag in turns and "PROJECTDAY_"+c.tag in turns
            from ledger.private_recall import tool
            hit = next(i for i in hits if "PROJECTDAY_" + c.tag in str(i))
            assert "OMIT_CODEX" not in str(outputs)
            profile = json.loads(c.profile.read_text())
            profile["runtime"]["sourceSessions"] = {"codex": [hit["session"]]}
            save(c.profile, profile)
            with patch.dict(os.environ, MARS_PRIVATE_STARTUP=str(c.profile)):
                source = tool("codex", c.session, str(c.project), "ledger_read", dict(id=hit["id"], original=True))
                assert "OMIT_CODEX" in source["message"]["text"]
        print("Stop capture and fresh Codex MCP deep6 with simulated embeddings + structured read: each Agent found only its own turn",flush=True)
        a.op("stop",confirmedStopped=True,reason="manual")
        a.op("restore")
        a.op("confirm")
        a.op("started",confirmedStarted=True)
        assert "BRIEF_amber" in (a.project/"notes/knowledge/only.md").read_text()
        b.op("stop",confirmedStopped=True,reason="manual")
        b.op("reconnect",newInstallation=str(uuid4()))
        b.op("started",confirmedStarted=True)
        paused = list(pool.map(lambda c: c.run("Important: DO_NOT_CAPTURE"), [a,b]))
        for c, request in zip([a,b], paused):
            assert "BRIEF_" not in json.dumps(request)
            with c.owner.session(startup=True):
                with c.owner.bound(c.space).store.connect() as db:
                    assert not db.execute("SELECT 1 FROM private_revisions WHERE document LIKE '%DO_NOT_CAPTURE%'").fetchone()
        final = json.dumps(personal.run("Personal only"))
        assert "ledger_search" not in final and "BRIEF_" not in final and baseline()==before
        print("Native restore and revoked old profile: no new injection or capture. Personal config, hooks and skill unchanged.")


if __name__ == "__main__":
    main()
