"""Synthetic offline migration and grant churn through the shipped hosted routes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4
import json

import coforge_login_smoke as login
from postgres_hosted import database
from postgres_migration import owner, commit, wait_for_shutdown
from scoped_smoke import scoped_server, exchange
from deploy.hosted import HostedHandler
from ledger.coforge_app import APP_PREFIX, manifest
from ledger.pg_migrate import migrate
from ledger.postgres import PostgresCatalog
from ledger.scoped import SpaceCatalog, save_memory


def run():
    with ExitStack() as resources:
        path = Path(resources.enter_context(TemporaryDirectory()))
        dsn = resources.enter_context(database())
        ctx = login.BrowserLoginSmoke()
        ctx.setUp()
        resources.callback(ctx.doCleanups)
        catalog = SpaceCatalog(path)
        v = owner(catalog)
        groups, records = [], {}
        reader = str(uuid4())
        for i in range(4):
            private = v.create({"name": f"Private{i}"})["space"]
            group = v.create({"name": f"Group{i}", "kind": "shared"})["space"]
            groups.append(group)
            v.grant(group, dict(kind="app_agent", role="read", member=reader))
            for k in range(100):
                key = save_memory(catalog.store(private), dict(request_id=str(uuid4()),
                                  title="SECRET_ONLY", body=f"UNPUBLISHED {i} {k}"))["id"]
                body = f"Group{i} record{k:03} 北京项目 长城 交付时间周四。" + "合成资料，版本以组内发布为准。" * 5
                entry = commit(catalog, private, group, key, body)["entry"]
                records[group, k] = entry, body

        def timed(action, root):
            started = monotonic()
            report = migrate(dsn, action, root)
            print(action, round(monotonic()-started, 3), "s", len(report)-1, "spaces", flush=True)
            return report

        first = timed("import", path)
        assert first == timed("verify", path)
        pg = PostgresCatalog(path, dsn, coforge=ctx.login.verifier)
        members = [str(uuid4()) for _ in range(16)]
        with closing(pg), scoped_server(pg, manifest(login.ORIGIN), ctx.login, handler=HostedHandler) as host:
            ctx.endpoint = host
            cookie, callback = ctx.begin()
            _, headers, _ = ctx.fetch(callback, cookie=cookie)
            session = headers["Set-Cookie"].split(";", 1)[0]
            token = ctx.app_token(reader)

            def churn(index):
                user = members[index]
                app = ctx.app_token(user)
                timings = []
                for turn in range(4):
                    group = groups[turn]
                    route = f"{APP_PREFIX}/spaces/{group}/entries"
                    for grant, expected in (("read", 200), (None, 403)):
                        started = monotonic()
                        code, _, _ = ctx.fetch(f"/coforge/personal-spaces/{group}/members",
                            method="POST", cookie=session, origin=login.ORIGIN, workspace="workspace-a",
                            member="human-a", data=dict(kind="app_agent", role=grant, member=user,
                                                      expected_role=None if grant else "read"))
                        assert code == 200, code
                        timings.append((monotonic()-started)*1000)
                        status, data = exchange(host, route+"?q=record000", app)
                        assert status == expected, status
                        if grant:
                            assert [x["id"] for x in data["items"]] == [records[group, 0][0]]
                        else:
                            assert "record000" not in str(data)
                return timings

            with ThreadPoolExecutor(16) as workers:
                latencies = sorted(t for result in workers.map(churn, range(16)) for t in result)
            print("grant/revoke HTTP", len(latencies), "16 workers, p95_ms",
                  round(latencies[ceil(.95*len(latencies))-1], 2), "max_ms", round(max(latencies), 2))
            assert pg.pool.get_stats()["pool_size"] <= 12
            for group in groups:
                ids = set()
                for offset in range(0, 100, 10):
                    status, page = exchange(host, f"{APP_PREFIX}/spaces/{group}/entries?limit=10&offset={offset}", token)
                    assert status == 200 and len(page["items"]) == 10
                    ids.update(item["id"] for item in page["items"])
                assert ids == {records[group, i][0] for i in range(100)}
            print("400 paginated IDs, 64 authorized searches and 64 post-revoke denials passed")
        wait_for_shutdown(dsn)
        restored = path / "new"
        back = timed("export", restored)
        assert back == first == timed("verify", restored)
        snapshot = SpaceCatalog(restored, coforge=ctx.login.verifier)
        with scoped_server(snapshot, manifest(login.ORIGIN), ctx.login, handler=HostedHandler) as host:
            for (group, _), (entry, body) in records.items():
                code, item = exchange(host, f"{APP_PREFIX}/spaces/{group}/entries/{entry}?revision=1", token)
                assert code == 200 and item["body"] == body and item["citation"]["revision"] == 1
                assert item["provenance"] == dict(space=group, entry=entry, revision=1)
                assert "UNPUBLISHED" not in json.dumps(item)
            for group in groups:
                for user in members:
                    assert exchange(host, f"{APP_PREFIX}/spaces/{group}/entries", ctx.app_token(user))[0] == 403
        print("Rollback: 400 exact bodies, citations and provenance, 64 denials passed")


if __name__ == "__main__":
    run()
