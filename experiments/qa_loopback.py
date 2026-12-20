"""Offline integration ONLY: real Pi + HostedHandler, scripted inference and synthetic OIDC.
Run against a checkout including #181, with only loopback and the repository tests on PYTHONPATH.
"""

import json
import os
import subprocess
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from connectors_smoke import InferenceFixture
from staging_qa_smoke import StagingQA

from qa_role import turn
from ten_stage import validate_item


def run(case, inference, home):
    base = Path(home) / ".pi/agent"
    base.mkdir(parents=True)
    provider = "qa-fixture"
    (base / "models.json").write_text(
        json.dumps(
            {
                "providers": {
                    provider: {
                        "baseUrl": f"http://127.0.0.1:{inference.server_port}/v1",
                        "apiKey": "synthetic",
                        "api": "openai-completions",
                        "models": [
                            {
                                "id": provider,
                                "name": "Fixture",
                                "contextWindow": 32768,
                                "maxTokens": 2048,
                            }
                        ],
                    }
                }
            }
        )
    )
    cfg = {
        "provider": provider,
        "model": provider,
        "model_home": home,
        "app": "qa-test",
    }
    batch = case.batch
    started = case.call("start")
    space = started["space"]
    sessions = set()

    def play(role, step, fixed, steps):
        inference.requests = []
        inference.revision_steps = steps

        def invoke(cmd):
            name = cmd["name"]
            args = cmd["data"]
            if name == "qa.publish":
                result = case.call("publish", idem=cmd["idempotency_key"], **args)
            elif name == "memory.search":
                result = case.read(started, "?q=" + args["q"])
            else:
                result = case.read(started, "/" + args["id"])
            return {"status": 200, "result": result}

        tools = ["qa.publish"] if role == "writer" else ["memory.search", "memory.read"]
        result = turn(
            dict(cfg, role=role),
            {
                "prompt": "REVISION_HANDOFF",
                "fresh": True,
                "tools": tools,
                "request_id": batch + "-" + step,
                "fixed": fixed,
            },
            invoke,
        )
        assert result["session"] not in sessions
        sessions.add(result["session"])
        exposed = {t["function"]["name"] for t in inference.requests[0]["tools"]}
        assert exposed == (
            {"mars_publish"} if role == "writer" else {"mars_search", "mars_read"}
        )
        assert len(result["events"]) == len(steps)
        print(
            role,
            step,
            "tools",
            sorted(exposed),
            "completed before answer",
            result["answer"][-1][0],
            flush=True,
        )
        return [e["result"] for e in result["events"]]

    first = play(
        "writer",
        "A1",
        {"batch": batch, "key": "A1"},
        [("mars_publish", {"title": "Delivery", "body": "Tuesday"})],
    )[0]
    correction = play(
        "writer",
        "A2",
        {"batch": batch, "key": "A1", "action": "correct", "expected_version": 1},
        [
            (
                "mars_publish",
                {"title": "Delivery", "body": "Thursday", "reason": "Changed"},
            )
        ],
    )[0]
    assert first["entry"] == correction["entry"] and correction["revision"] == 2
    key = first["entry"]
    found, actual = play(
        "reader",
        "B",
        {"space": space},
        [("mars_search", {"q": "Delivery"}), ("mars_read", {"id": key})],
    )
    assert found["items"][0]["id"] == key
    item = validate_item(actual, space)
    assert item["version"] == 2 and item["body"] == "Thursday"
    assert case.call("page", role="observer")["items"][0]["id"] == key
    assert "Thursday" in case.html(observer=True)

    def page(role, synthetic, status):
        payload = {
            "origin": case.url,
            "batch": batch,
            "role": role,
            "identity": case.spec[role],
            "synthetic": synthetic,
        }
        child = subprocess.run(
            ["node", str(Path(__file__).with_suffix(".cjs"))],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=True,
            timeout=40,
        )
        r = json.loads(child.stdout)
        assert r["status"] == status and r["refreshed"] and r["readonly"]
        if status == 200:
            assert r["rows"] == [
                {
                    k: item[k]
                    for k in ("id", "space", "title", "body", "source", "version")
                }
            ]
        else:
            assert not r["rows"]
        print(role, "Chromium refreshed", status, "rows", len(r["rows"]))

    page("observer", case.token("observer"), 200)
    assert case.call("close")["grants"] == 0
    case.read(started, "/" + key, status=403)
    case.html(observer=True, code=403)
    assert "Thursday" in case.html(cookie=case.sign_in())
    page("observer", case.token("observer"), 403)
    page("reviewer", case.sign_in(), 200)
    print(
        "isolated scripted inference, synthetic test identities: same ID v2, old read/page denied, reviewer OK"
    )


if __name__ == "__main__":
    if os.getenv("MARS_TEST_LOOPBACK") != "1":
        raise SystemExit(2)
    case = StagingQA()
    try:
        case.setUp()
        with (
            tempfile.TemporaryDirectory() as home,
            ThreadingHTTPServer(("127.0.0.1", 0), InferenceFixture) as server,
        ):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                run(case, server, home)
            finally:
                server.shutdown()
    finally:
        case.doCleanups()
