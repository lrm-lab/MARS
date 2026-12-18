"""Run both real CLIs with a local scripted model, a loopback service and browser approval."""
from contextlib import closing
from http.server import ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time

from connectors_smoke import InferenceFixture
from portal_accounts import LocalProfile, HostedHandler
from scoped_smoke import scoped_server, exchange, url
from ledger.scoped import SpaceCatalog
from ledger.browser_spaces import BrowserSpaces
from ledger.publications import publish
from ledger.protocol import space_credential


class Model(InferenceFixture):
    """Issue only fixed commands from the synthetic installer and rendered instruction."""
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        s = self.server
        pi = s.client == "Pi"
        messages = data["messages"] if pi else data["input"]
        prompt = json.dumps(messages, ensure_ascii=False)
        assert s.prompt in prompt
        assert "G1." not in prompt and "mars_" not in prompt and "SYNTHETIC_BODY" not in prompt
        outputs = [m for m in messages if m.get("role") == "tool" or m.get("type") == "function_call_output"]
        step = len(outputs)
        s.results.append(prompt)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if step < 3:
            if step == 0:
                command = 'if test -x ~/.local/bin/mars; then ~/.local/bin/mars --help; else echo INSTALL_REQUIRED; fi'
            elif step == 1:
                assert 'INSTALL_REQUIRED' in str(outputs[-1])
                command = 'cd package && sha256sum -c *.sha256 && python3 -I *.pyz && ~/.local/bin/mars --help'
            else:
                assert '--browser' in str(outputs[-1]) and 'installed' in str(outputs[-1])
                command = s.prompt.split('由你执行 ')[1].split('（')[0].replace('CLIENT', s.client)
                assert command == f'~/.local/bin/mars pair-published {s.host} {s.group} --browser {s.client}'
            tool = 'bash' if pi else 'exec_command'
            fields = dict(command=command, timeout=50) if pi else dict(cmd=command, login=False, yield_time_ms=30000)
            s.actions.append(tool)
        else:
            assert step == 3 and s.entry in str(outputs[-1]) and 'readback' in str(outputs[-1])
        reply = f'{s.group} {s.entry} v1'
        if pi:
            if step < 3:
                action = dict(index=0, id=f"call_{step}", type="function",
                              function=dict(name=tool, arguments=json.dumps(fields)))
                delta = dict(role="assistant", tool_calls=[action])
            else:
                delta = dict(role="assistant", content=reply)
            base = dict(object="chat.completion.chunk", id="chatcmpl_local", created=1, model=data["model"])
            reason = "tool_calls" if step < 3 else "stop"
            self.write_events([{**base, "choices":[dict(index=0, delta=delta, finish_reason=None)]},
                               {**base, "choices":[dict(index=0, delta={}, finish_reason=reason)]}, "[DONE]"])
            return
        if step < 3:
            assert any(t.get('name')==tool for t in data['tools']), [t.get('name') for t in data['tools']]
            item = dict(type="function_call", id=f"fc_test_{step}", call_id=f"call_{step}", name=tool,
                        arguments=json.dumps(fields), status="completed")
        else:
            item = dict(type="message", id="msg_test", role="assistant", status="completed", phase="final_answer",
                        content=[dict(type="output_text", text=reply, annotations=[])])
        response = dict(id=f"resp_test_{step}", object="response", created_at=1, model=data["model"],
                        status="completed", output=[item], usage=dict(input_tokens=20, output_tokens=4,total_tokens=24))
        self.write_events([dict(type="response.created", response={**response,"status":"in_progress","output":[]}),
                           dict(type="response.output_item.added", output_index=0,
                                item={**item, "status":"in_progress", **({"arguments":""} if step<3 else {"content":[]})}),
                           dict(type="response.output_item.done",output_index=0,item=item),
                           dict(type="response.completed",response=response)])


def client_args(name, root, provider):
    scratch = root/"config"
    scratch.mkdir()
    if name=="Pi":
        (scratch/"models.json").write_text(json.dumps({"providers":{"fixture":dict(
            api="openai-completions",baseUrl=provider,apiKey="local-test",
            models=[dict(id="echo",name="Echo",contextWindow=32768,maxTokens=2048)])}}))
        return ["pi","--offline","--no-session","--no-extensions","--no-skills","--no-context-files",
                "--provider","fixture","--model","echo","--tools","bash","-p"]
    (scratch/"config.toml").write_text(f'''model="gpt-5.4"
model_provider="fixture"
web_search="disabled"
approval_policy="never"
[features]
hooks=false
memories=false
[sandbox_workspace_write]
network_access=true
[shell_environment_policy]
inherit="all"
[model_providers.fixture]
name="fixture"
base_url="{provider}"
env_key="LEDGER_FIXTURE_KEY"
request_max_retries=0
stream_max_retries=0
''')
    return ["codex","exec","--skip-git-repo-check","--sandbox","workspace-write","--color","never"]


def run(root,bundle,client,host,group,entry,viewer):
    root.mkdir()
    package=root/"package"
    package.mkdir()
    for path in (bundle,bundle.with_suffix('.pyz.sha256')):
        shutil.copy(path,package)
    launcher=root/'open-browser'
    launcher.write_text('#!/bin/sh\nprintf "%s" "$1" > "'+str(root/'browser-url')+'"\n')
    launcher.chmod(0o700)
    env=dict(HOME=str(root),PATH=os.environ["PATH"],LANG="C.UTF-8",PI_CODING_AGENT_DIR=str(root/'config'),
             CODEX_HOME=str(root/'config'),LEDGER_FIXTURE_KEY="local-test",BROWSER=str(launcher))
    web=Path(__file__).with_suffix('.mjs')
    with ThreadingHTTPServer(("127.0.0.1",0),Model) as s, subprocess.Popen(
            ["node",str(web)],text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE) as browser:
        def send(**data):
            browser.stdin.write(json.dumps(data)+"\n")
            browser.stdin.flush()
        def recv():
            return json.loads(browser.stdout.readline())
        send(host=host,group=group,width=390 if client=='Pi' else 1440,client=client)
        s.prompt=recv()['prompt']
        s.client,s.group,s.entry,s.host=client,group,entry,host
        s.actions,s.results=[],[]
        Thread(target=s.serve_forever,daemon=True).start()
        args=client_args(client,root,f'http://127.0.0.1:{s.server_port}/v1')
        before=viewer.clients(group)
        with subprocess.Popen(args+[s.prompt],cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              text=True) as proc:
            try:
                limit=time.monotonic()+40
                while not (root/'browser-url').exists() and proc.poll() is None and time.monotonic()<limit:
                    time.sleep(.05)
                if not (root/'browser-url').exists():
                    print(client,'before launch',s.actions,file=sys.stderr)
                    raise RuntimeError("browser was not launched")
                send(url=(root/'browser-url').read_text())
                assert recv()=={'pending':True}
                assert viewer.clients(group)==before and not (root/'.config/mars').exists()
                send(approve=True)
                assert recv()=={'posts':1}
                out,err=proc.communicate(timeout=40)
                assert proc.returncode==0 and entry in out and len(s.results)==4
            finally:
                if proc.poll() is None:
                    proc.kill()
                browser.stdin.close()
        s.shutdown()
        assert browser.wait(timeout=10)==0
        profiles=list((root/'.config/mars').glob('*/profile.json'))
        assert len(profiles)==1 and json.loads(profiles[0].read_text())["spaces"]["project"]["id"]==group
        token=space_credential(profiles[0].parent/'device.token')
        for value in (token,'G1.','SYNTHETIC_BODY'):
            assert value not in out+err+''.join(s.results)
        print(json.dumps(dict(client=client,actions=s.actions,empty_home=True,model='local scripted fixture',
                              browser_confirmations=1,auto_saved=True,group=group,entry=entry,revision=1,
                              secrets_in_model=False)),flush=True)
        return token


def controls(root, host, group, guest):
    """The installed connector cannot silently fall back to exposing the code."""
    mars = root/'.local/bin/mars'
    target = root/'check'
    env = dict(HOME=str(root), PATH=os.environ['PATH'], LANG='C.UTF-8', BROWSER='/bin/false')
    args = [mars, 'pair-published', host, group, '--directory', target, '--browser', 'Pi']
    failure = subprocess.run(args, env=env, cwd=root, capture_output=True, timeout=35)
    assert failure.returncode and not failure.stdout and b'G1.' not in failure.stderr
    assert not target.exists() and not guest.clients(group)
    env['BROWSER'] = str(root/'open-browser')
    for approve in (False, True):
        (root/'browser-url').unlink(missing_ok=True)
        with subprocess.Popen(['node',str(Path(__file__).with_suffix('.mjs'))], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as browser:
            def send(**data):
                browser.stdin.write(json.dumps(data)+"\n")
                browser.stdin.flush()
            send(host=host, group=group, width=390, client='Pi', control=True)
            assert 'prompt' in json.loads(browser.stdout.readline())
            with subprocess.Popen(args,cwd=root,env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
                try:
                    limit = time.monotonic()+10
                    while not (root/'browser-url').exists() and time.monotonic()<limit:
                        time.sleep(.05)
                    send(url=(root/'browser-url').read_text())
                    assert json.loads(browser.stdout.readline())['pending']
                    send(approve=approve)
                    assert json.loads(browser.stdout.readline())['posts']==int(approve)
                    if not approve:
                        proc.terminate()
                    out,err=proc.communicate(timeout=12)
                    assert 'G1.' not in out+err
                    if not approve:
                        assert not out and not target.exists() and not guest.clients(group)
                    else:
                        assert proc.returncode==0 and json.loads(out)['readback']=='empty'
                        guest.revoke(group,json.loads(out)['credential'])
                        assert not guest.clients(group)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    browser.stdin.close()
            assert browser.wait(timeout=10)==0
    print(json.dumps(dict(no_browser='closed',cancelled='no grant or profile',empty='no read claimed')))


def main(bundle):
    os.umask(0o077)
    assert hashlib.sha256(bundle.read_bytes()).hexdigest()==bundle.with_suffix('.pyz.sha256').read_text().split()[0]
    with TemporaryDirectory() as directory:
        root=Path(directory)
        catalog=SpaceCatalog(root/'data')
        catalog.published_clients=True
        login=LocalProfile('guest')
        owner,guest=[BrowserSpaces(catalog,login.verifier.issuer,dict(workspace_id='workspace-test',sub=x)) for x in ['owner','guest']]
        source=owner.create(dict(name='Private'))['space']
        group=owner.create(dict(name='Atlas',kind='shared'))['space']
        owner.grant(group,dict(member='guest',role='read'))
        writer=owner.issue(source,dict(name='writer',role='write'))
        with scoped_server(catalog) as local, scoped_server(catalog,browser_login=login,handler=HostedHandler) as host:
            login.origin=host
            key=exchange(local,url(source),writer['token'],dict(request_id=group,title='Draft',body='Private'))[1]['id']
            draft=dict(target=group,title='Proof',body='SYNTHETIC_BODY')
            confirm=publish(owner,source,key,draft)['confirmation']
            entry=publish(owner,source,key,dict(draft,confirmation=confirm))['entry']
            owner.revoke(source,writer['credential'])
            tokens={c:run(root/c,bundle,c,host,group,entry,guest) for c in ['Pi','Codex']}
            grants={g['name']:g['credential'] for g in guest.clients(group)}
            assert set(grants)==set(tokens)
            for name,credential in grants.items():
                with closing(catalog.connect()) as db:
                    events=[r[0] for r in db.execute('SELECT event FROM published_client_events WHERE credential=? ORDER BY id',(credential,))]
                assert events==['issued','search','read'],events
                print(json.dumps(dict(client=name,events=events)),flush=True)
            for name in ['Pi','Codex']:
                guest.revoke(group,grants.pop(name))
                for side,token in tokens.items():
                    assert exchange(host,f'/v1/published/{group}/entries/{entry}',token)[0]==(200 if side in grants else 403)
            assert not guest.clients(group) and not owner.clients(source)
            print(json.dumps(dict(grants=0,independent_revoke=True)))
            empty = owner.create(dict(name='Atlas empty',kind='shared'))['space']
            owner.grant(empty,dict(member='guest',role='read'))
            controls(root/'Pi',host,empty,guest)

if __name__=='__main__':
    main(Path(sys.argv[1]).resolve())
