"""Exercise the built portal against a local hosted handler and synthetic accounts."""
from pathlib import Path
from subprocess import run
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from coforge_login_smoke import BrowserLoginSmoke, ORIGIN
from scoped_smoke import scoped_server
from deploy.hosted import HostedHandler
from ledger.coforge_app import manifest

root = Path(__file__).resolve().parents[1]
case = BrowserLoginSmoke()
try:
    case.setUp()
    owner = case.browser("owner")
    case.catalog.personal_accounts = {("workspace-a","owner")}
    group = owner("", dict(name="Review team",kind="shared"))["space"]
    owner(f"/{group}/members", dict(member="reader",role="read"))
    for width in (390,1440):
        space = owner("", dict(name=f"Atlas {width}"))["space"]
        path = f"/{space}/entries"
        with patch("ledger.store.now",return_value="2022-01-03T15:59:59.999999+00:00"):
            key = owner(path, dict(title="北辰评审",body="北辰的评审时间是周二。",request_id=str(uuid4())))["id"]
        with patch("ledger.store.now",return_value="2022-01-04T00:00:00.000000+00:00"):
            owner(path,dict(title="补充通知",body="北辰的评审时间是周四。",request_id=str(uuid4())))
        with patch("ledger.store.now",return_value="2022-01-05T00:00:00.000000+00:00"):
            owner(path+"/"+key, dict(action="correct",reason="Owner",expected_version=1,body="北辰的评审时间是周五。"))
        route = f"/{space}/publications/{key}"
        draft = dict(target=group,title=f"Published {width}",body="Team summary")
        preview = owner(route,draft)
        owner(route,dict(draft,confirmation=preview["confirmation"]))
        def profile(name):
            return SimpleNamespace(verifier=case.login.verifier,current=lambda cookie:dict(
                workspace_id="workspace-a",sub=name,name=name))
        writer, reader = profile("owner"), profile("reader")
        app = manifest(ORIGIN)
        with (scoped_server(case.catalog,app,writer,handler=HostedHandler) as base,
              scoped_server(case.catalog,app,reader,handler=HostedHandler) as peer):
            writer.origin, reader.origin = base, peer
            run(["node","owner-history.test.mjs",base,space,peer,group,str(width)],cwd=root/"portal",check=True)
            current = owner(path+"/"+key)
            assert current["version"] == 3 and current["body"] == "北辰的评审时间是周二。"
finally:
    case.doCleanups()
