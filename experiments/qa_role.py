"""Trusted #184 worker entrypoint. Binding and live deployment metadata are host inputs."""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

from qa_evidence import evidence, metadata
from qa_turn import FIELDS, HERE, run_pi
from ten_stage import app_invoke, require

sys.path.insert(0, str(HERE.parent))
from ledger.schedule import ERRORS, check_schedule

ACTIONS = {
    "writer": {"qa.start", "qa.status", "qa.close", "qa.publish"},
    "reader": {"memory.search", "memory.read"},
    "observer": {"qa.page"},
    "reviewer": set(),
}
PAGES = {"observer": "/coforge/actions/qa/page", "reviewer": "/coforge/qa/results"}


def check_id(value):
    require(isinstance(value, str) and str(uuid.UUID(value)) == value)
    return value


def execute(args, payload=None, timeout=15):
    p = subprocess.run(
        args,
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=True,
        timeout=timeout,
    )
    return json.loads(p.stdout)


def verified(config, req):
    role = config["role"]
    require(
        role in ACTIONS
        and config["enabled"] is True
        and config["dedicated_test_role"] is True
    )
    require(config["environment"] == "staging" and config["expires"] > time.time())
    require(re.fullmatch(r"https://[A-Za-z0-9.-]+(:[0-9]+)?", config["origin"]))
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", config["app"]))
    live = metadata(config["deployment"])
    require(live["synthetic_only"] is True and live["expires"] > time.time())
    for field in ("environment", "workspace", "app", "origin", "commit"):
        require(live[field] == config[field])
    for key in ("origin", "app", "commit", "identity"):
        require(req[key] == config[key])
    require(re.fullmatch("[0-9a-f]{40}", live["commit"]))
    require(
        set(live["roles"]) == set(ACTIONS) and len(set(live["roles"].values())) == 4
    )
    for identity in live["roles"].values():
        check_id(identity)
    require(live["roles"][role] == config["identity"])
    recovery = (
        role == "writer"
        and req.get("op") == "action"
        and req.get("name") in ("qa.close", "qa.status")
    )
    if not recovery:
        require(live["ready"][role] is True)
        authorized = live.get("authorized")
        require(isinstance(authorized, dict) and authorized.get(role) is True)
    proof = None
    if req["op"] == "preflight" or req.get("name") == "qa.start":
        proof = evidence(live, config)
    if role == "reviewer":
        return proof
    who = execute(["coforge", "whoami", "--json"])
    d = who["data"]
    require(
        who["ok"]
        and d["serverConfirmed"] is True
        and d["clientMode"] == "daemon-managed"
    )
    require(
        d["server"]["agent"]["id"] == d["agentId"] == config["identity"]
        and d["workspaceId"] == config["workspace"]
    )
    listed = execute(
        ["coforge", "app", "invoke", config["app"], "--list-actions", "--json"]
    )
    m = listed["data"]
    require(
        listed["ok"]
        and m["app"] == config["app"]
        and m["execution"]["mode"] == "http_api"
    )
    require(
        m["execution"]["base_url"].rstrip("/") == config["origin"] + "/coforge/actions"
    )
    available = {a["name"]: a for a in m["actions"]}
    for name in {req["name"]} if recovery else ACTIONS[role]:
        action = available[name]
        write = name in ("qa.start", "qa.publish", "qa.close")
        require(action["endpoint"]["method"] == ("POST" if write else "GET"))
        expected = (
            "/qa/" + name[3:]
            if name.startswith("qa.")
            else "/spaces/{space}/entries" + ("/{id}" if name == "memory.read" else "")
        )
        require(action["endpoint"]["path"] == expected)
        if write:
            require(action["idempotency"] == "key_required")
    if not recovery and role in ("writer", "reader"):
        home = Path(config["model_home"])
        require(
            home.is_absolute()
            and home.is_dir()
            and home.resolve() != Path.home().resolve()
        )
        require(
            config["model"] == live["models"][role]
            and config["provider"] == live["provider"]
        )
    return proof


def control(role, req, invoke):
    name = req["name"]
    data = req["data"]
    key = req.get("idempotency_key")
    require(name in ACTIONS[role])
    if name.startswith("qa."):
        batch = check_id(data["batch"])
        if name == "qa.publish":
            # Only the fixed, post-close denial check. Actual writes require a Pi turn.
            require(
                data
                == {
                    "batch": batch,
                    "key": "closed_check",
                    "title": "QA",
                    "body": "synthetic closed batch check",
                }
                and key == batch + "-closed"
            )
        elif name == "qa.close":
            require(
                data in ({"batch": batch}, {"batch": batch, "discard": True})
                and key == batch + "-close"
            )
        else:
            require(
                set(data) == {"batch"}
                and key == (batch + "-start" if name == "qa.start" else None)
            )
    else:
        check_id(data["space"])
        require(not key)
        if name == "memory.read":
            check_id(data["id"])
            require(
                set(data) <= {"id", "space", "revision"}
                and data.get("revision", 1) == 1
            )
        else:
            require(data == {"space": data["space"], "q": ""})
    return invoke(req)


def turn(cfg, req, invoke):
    reader = cfg["role"] == "reader"
    require(req["fresh"] is True and cfg["role"] in ("writer", "reader"))
    require(
        req["tools"] == (["memory.search", "memory.read"] if reader else ["qa.publish"])
    )
    fixed = req["fixed"]
    batch, step = req["request_id"].rsplit("-", 1)
    check_id(batch)
    if reader:
        require(step == "B" and set(fixed) == {"space"})
        check_id(fixed["space"])
        operation = "read"
    else:
        require(fixed["batch"] == batch and step in ("A1", "A2", "A3"))
        operation = fixed.get("action", "create")
        if operation == "create":
            require(fixed == {"batch": batch, "key": step} and step != "A3")
        else:
            require((operation, step) in (("correct", "A2"), ("withdraw", "A3")))
            require(
                fixed
                == {
                    "batch": batch,
                    "key": "A1",
                    "action": operation,
                    "expected_version": 1,
                }
            )
    published = False

    def dispatch(name, args):
        nonlocal published
        require(name in req["tools"])
        fields = (
            ({"q"} if name == "memory.search" else {"id"})
            if reader
            else FIELDS[operation]
        )
        require(
            set(args) == fields
            and all(isinstance(v, str) and v.strip() for v in args.values())
        )
        if name == "memory.read":
            check_id(args["id"])
        if reader and name == "memory.search":
            require(len(args["q"]) <= 400)
        key = None if reader else req["request_id"]
        data = {**args, **fixed}
        action = {"name": name, "data": data, "app": cfg["app"], "idempotency_key": key}
        # An extra write is a failed attempt, not permission for another mutation.
        if published:
            r = {"status": 409}
        elif operation in ("create", "correct"):
            # Only the operator-controlled turn supplies the synthetic request.
            # A rejection stays local and leaves the idempotency key unused.
            verdict = check_schedule(req["prompt"], title=args["title"], body=args["body"])
            if verdict in ERRORS:
                r = {"status": 422, "result": {"error": ERRORS[verdict]}}
            else:
                r = invoke(action)
        else:
            r = invoke(action)
        if not reader and r["status"] == 200:
            published = True
        return dict(action=name, input=data, idempotency_key=key, **r)

    result = run_pi(cfg, operation, req["prompt"], dispatch)
    result["request_id"] = req["request_id"]
    return result


def browser(cfg, url=None):
    role = cfg["role"]
    path = PAGES[role]
    if url:
        prefix = cfg["origin"] + path + "?batch="
        require(url.startswith(prefix))
        check_id(url[len(prefix) :])
    spec = {
        "role": role,
        "identity": cfg["identity"],
        "origin": cfg["origin"],
        "url": url,
    }
    node = ["node", str(HERE / "qa_page.cjs")]
    if role in PAGES:
        require(
            Path(cfg["playwright"]).is_absolute()
            and Path(cfg["chromium"]).is_absolute()
        )
        spec.update(playwright=cfg["playwright"], chromium=cfg["chromium"])
    if role == "observer" and url:
        node = [
            "coforge",
            "app",
            "token",
            "--app",
            cfg["app"],
            "--timeout",
            "30",
            "--exec",
            "node",
            "--",
            str(HERE / "qa_page.cjs"),
        ]
    if role == "reviewer":
        require(Path(cfg["test_browser"]).is_absolute())
        spec.update(test_browser=cfg["test_browser"], workspace=cfg["workspace"])
    return execute(node, spec, timeout=38)


def handle(cfg, req):
    proof = verified(cfg, req)
    role = cfg["role"]

    def invoke(command):
        return app_invoke(command, installed_app=cfg["app"], role=role)

    if req["op"] == "preflight":
        result = dict(status=200, isolated=True, actions=sorted(ACTIONS[role]),
                      role=role, deployment=proof, workspace=cfg["workspace"],
                      app=cfg["app"], authorized=True)
        if role != "reviewer":
            result.update(client_mode="daemon-managed", server_confirmed=True)
        if role in PAGES:
            result.update(browser(cfg))
        else:
            probe = run_pi(cfg, "probe", "Respond with OK only.")
            require(not probe["events"] and probe["answer"][-1][1].strip() == "OK")
            result.update(model_ready=True, model=probe["model"])
    elif req["op"] == "action":
        result = control(role, req, invoke)
    elif req["op"] == "browser":
        require(req["url"])
        result = browser(cfg, req["url"])
    elif req["op"] == "turn":
        result = turn(cfg, req, invoke)
    else:
        raise ValueError("unknown op")
    return dict(
        result, **{k: cfg[k] for k in ("identity", "environment", "origin", "commit")}
    )


def main():
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--binding", type=Path, required=True)
    args = ap.parse_args()
    os.umask(0o077)
    try:
        print(json.dumps(handle(metadata(args.binding), json.load(sys.stdin))))
    except Exception:  # noqa: BLE001 - never expose a subprocess or its input
        print('{"status":"not_run","reason":"role_unavailable"}')
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
