"""Real hosted portal and publication DB with a synthetic browser identity."""
from pathlib import Path
from subprocess import Popen, PIPE
from types import SimpleNamespace
from uuid import uuid4

from coforge_login_smoke import BrowserLoginSmoke, ISSUER, ORIGIN
from scoped_smoke import scoped_server
from deploy.hosted import HostedHandler
from ledger.coforge_app import manifest
from ledger.hosted_graph import ACTION

root = Path(__file__).resolve().parents[1]
case = BrowserLoginSmoke()
try:
    case.setUp()
    owner = case.browser("owner")
    group = owner("", {"name": "Atlas", "kind": "shared"})["space"]
    viewer = str(uuid4())
    member = dict(member=viewer, kind="user", role="read")
    owner(f"/{group}/members",member)
    space = owner("", {"name":"Private"})["space"]
    for title, body in (("补录的决定","客户评审会的时间是周三。"), ("新安排","客户评审会的时间是周四。"),
                        ("同名记录","客户评审会的时间是周四。"), ("同名记录","客户评审会的时间是周一。"),
                        ("团队协作","Atlas -> reviews -> Orion")):
        key = owner(f"/{space}/entries",dict(title="Private title",body="Private original",request_id=str(uuid4())))["id"]
        route = f"/{space}/publications/{key}"
        draft = dict(target=group,title=title,body=body)
        preview = owner(route,draft)
        owner(route,dict(draft,confirmation=preview["confirmation"]))
    owner(f"/{space}/entries",dict(title="Late private note",body="Private original",request_id=str(uuid4())))
    case.catalog.graph_groups = {group}
    app = manifest(ORIGIN)
    app["actions"].append(ACTION)
    login = SimpleNamespace(origin=ORIGIN, verifier=case.login.verifier,
                            current=lambda cookie: {"workspace_id":"workspace-a","sub":viewer,"name":"River"})
    writer = SimpleNamespace(verifier=case.login.verifier,
                             current=lambda cookie: {"workspace_id":"workspace-a","sub":"owner","name":"Owner"})
    with (scoped_server(case.catalog, app, login, handler=HostedHandler) as base,
          scoped_server(case.catalog, app, writer, handler=HostedHandler) as publisher):
        writer.origin = publisher
        with Popen(["node","hosted-graph.test.mjs",base,group,publisher,space],cwd=root/"portal",text=True,
                   stdin=PIPE,stdout=PIPE) as proc:
            for line in proc.stdout:
                if line.strip()=="revoke":
                    owner(f"/{group}/members",dict(member,role=None))
                    proc.stdin.write("revoked\n")
                    proc.stdin.flush()
                else:
                    print(line,end="")
            if proc.wait():
                raise RuntimeError("Hosted graph browser failed")
finally:
    case.doCleanups()
