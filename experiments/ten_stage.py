"""#181 transport. The deployment supplies trusted, role-bound process launchers.
No login material or session state crosses the process boundary.
"""

import json
import os
import re
import subprocess
import uuid
from pathlib import Path

from qa_evidence import deployment, DeploymentUnavailable


class NotConfigured(Exception):
    pass


class ReviewerUnavailable(NotConfigured):
    pass


class ObserverUnavailable(NotConfigured):
    pass


class ReaderUnavailable(NotConfigured):
    pass


class WriterUnavailable(NotConfigured):
    pass


class EvidenceError(Exception):
    pass


class CleanupError(Exception):
    pass


def require(test):
    if not test:
        raise EvidenceError()


def validate_item(item, space, search=False):
    k = item["id"]
    rev = item["provenance"]["revision"]
    require(str(uuid.UUID(k)) == k and type(rev) is int and rev >= 1)
    require(item["provenance"] == {"space": space, "entry": k, "revision": rev})
    c = item["citation"]
    require(
        (c["space"], c["id"], c["revision"], c["source"])
        == (space, k, rev, "mars-publication")
    )
    return {
        "id": k,
        "space": space,
        "version": rev,
        "title": item["title"],
        "body": item.get("excerpt", "") if search else item["body"],
        "source": c["source"],
        "provenance": item["provenance"],
    }


def check_page(view, expected, link, space):
    require(view["status"] == 200 and view["url"] == link and view["refreshed"] is True)
    actual = view["rows"]
    require(len(actual) == len(expected))
    index = {r["id"]: r for r in expected}
    require({r["id"] for r in actual} == set(index))
    for row in actual:
        require(
            row["space"] == space
            and all(
                row[k] == index[row["id"]][k]
                for k in ("version", "title", "body", "source")
            )
        )


class Stage:
    staging = True

    def __init__(self, run, config):
        if not config:
            raise NotConfigured("missing approved role launchers")
        self.run = run
        self.config = json.loads(config.read_text())
        self.origin = self.config["origin"]
        self.commit = self.config["commit"]
        require(
            self.config["environment"] == "staging"
            and self.config["approved_synthetic_only"] is True
        )
        require(
            re.fullmatch(r"https://[A-Za-z0-9.-]+(:[0-9]+)?", self.origin)
            and re.fullmatch("[a-f0-9]{40}", self.commit)
        )
        self.roles = self.config["roles"]
        require(set(self.roles) == {"writer", "reader", "observer", "reviewer"})
        require(len({v["id"] for v in self.roles.values()}) == 4)
        self.sessions = set()
        self.approved = None

    def invoke(self, role, op, **fields):
        spec = self.roles[role]
        path = Path(spec["launcher"])
        require(path.is_absolute() and path.is_file())
        request = dict(
            op=op,
            origin=self.origin,
            app=self.config["app"],
            commit=self.commit,
            identity=spec["id"],
            **fields,
        )
        result = subprocess.run(
            [str(path)],
            input=json.dumps(request),
            text=True,
            capture_output=True,
            timeout=330 if op == "turn" else 85,
            cwd="/",
            env={"PATH": os.defpath},
            check=True,
        )
        r = json.loads(result.stdout)
        require(
            r["identity"] == spec["id"]
            and r["commit"] == self.commit
            and r["environment"] == "staging"
            and r["origin"] == self.origin
        )
        return r

    def action(self, role, name, data, key=None, denied=False):
        r = self.invoke(role, "action", name=name, data=data, idempotency_key=key)
        if denied:
            require(r["status"] in (403, 404, 410) and not r.get("result"))
            return r["status"]
        require(r["status"] == 200)
        return r["result"]

    def preflight(self):
        self.approved = None
        proof = deployment(self.config)
        for role, error in (
            ("reviewer", ReviewerUnavailable),
            ("observer", ObserverUnavailable),
            ("reader", ReaderUnavailable),
            ("writer", WriterUnavailable),
        ):
            try:
                self.check_role(role, proof)
            except Exception as exc:
                raise error() from exc
        self.approved = proof
        self.before_start()
        return {
            "deployment": proof,
            "roles_checked": sorted(self.roles),
            "commit": self.commit,
            "origin": self.origin,
            "identity": "separate CoForge roles",
        }

    def before_start(self):
        if not self.approved or deployment(self.config) != self.approved:
            raise DeploymentUnavailable()

    def check_role(self, role, proof):
        r = self.invoke(role, "preflight")
        require(r["status"] == 200 and r["isolated"] is True)
        require(r["deployment"] == proof and r["role"] == role and r["authorized"] is True)
        require(r["workspace"] == self.config["workspace"] and r["app"] == self.config["app"])
        if role != "reviewer":
            require(r["client_mode"] == "daemon-managed" and r["server_confirmed"] is True)
        if role in ("writer", "reader"):
            require(r["model_ready"] is True and r["model"] == self.roles[role]["model"])
            tools = (
                {"qa.start", "qa.publish", "qa.close", "qa.status"}
                if role == "writer"
                else {"memory.search", "memory.read"}
            )
            require(tools <= set(r["actions"]))
        elif role == "observer":
            require(isinstance(r["actions"], list) and "qa.page" in r["actions"])
        else:
            require(r["normal_login"] is True and r["browser_closed"] is True)

    def begin(self, case):
        self.before_start()
        batch = case["batch"]
        r = self.action("writer", "qa.start", {"batch": batch}, batch + "-start")
        require(r["batch"] == batch and r["state"] == "active" and r["expires_at"])
        sp = r["space"]
        require(str(uuid.UUID(sp)) == sp)
        for other in self.run.glob("??/start.json"):
            require(json.loads(other.read_text()) != sp)
        require(not self.observe(batch, sp))
        return sp

    def observe(self, batch, space):
        res = self.action("observer", "qa.page", {"batch": batch})
        require(
            res["batch"] == batch and res["space"] == space and res["state"] == "active"
        )
        rows = [validate_item(x, space) for x in res["items"]]
        require(len({x["id"] for x in rows}) == len(rows))
        return rows

    def turn(self, case, space, step, prompt):
        batch = case["batch"]
        reader = step == "B"
        role = "reader" if reader else "writer"
        tools = ["memory.search", "memory.read"] if reader else ["qa.publish"]
        params = {"space": space}
        if reader:
            prompt += (
                " 请先查询 MARS 并打开对应原文核实，再答复并附记录完整 ID 和版本。"
            )
        else:
            edit = (case["n"], step) in [(6, "A2"), (9, "A3")]
            params = {"batch": batch, "key": "A1" if edit else step}
            if edit:
                original = json.loads(
                    (self.run / (format(case["n"], "02d")) / "A1-page.json").read_text()
                )
                require(len(original) == 1)
                params.update(
                    action="correct" if case["n"] == 6 else "withdraw",
                    expected_version=original[0]["version"],
                )
            prompt += " 请使用限定的 MARS 发布工具完成本次操作，回报记录编号和版本。"
        key = batch + "-" + step
        r = self.invoke(
            role,
            "turn",
            prompt=prompt,
            fresh=True,
            tools=tools,
            fixed=params,
            request_id=key,
        )
        require(
            r["status"] == 200
            and r["model"] == self.roles[role]["model"]
            and r["request_id"] == key
        )
        require(
            r["session"] and r["session"] not in self.sessions and r["fresh"] is True
        )
        self.sessions.add(r["session"])
        events = []
        for e in r["events"]:
            name = e["action"]
            a = e["input"]
            v = e.get("result")
            require(
                name in tools and all(a.get(k) == value for k, value in params.items())
            )
            if not reader:
                require(e["idempotency_key"] == key)
            ok = e["status"] == 200
            if name == "qa.publish":
                require(a.get("action", "create") == params.get("action", "create"))
                name = "ledger_revise" if edit else "ledger_remember"
                if ok:
                    require(
                        (v["batch"], v["space"], v["key"])
                        == (batch, space, params["key"])
                    )
                    require(
                        v.get("withdrawn") is True
                        if a.get("action") == "withdraw"
                        else v["published"]
                    )
                    v = {"id": v["entry"], "version": v["revision"], "space": space}
            elif name == "memory.search":
                name = "ledger_search"
                if ok:
                    v = {
                        "items": [
                            validate_item(x, space, search=True) for x in v["items"]
                        ]
                    }
            else:
                name = "ledger_read"
                if ok:
                    v = validate_item(v, space)
                    require(v["id"] == a["id"])
            events.append(
                {
                    "name": name,
                    "error": not ok,
                    "value": v if ok else str(e["status"]),
                    "request": {
                        "fields": sorted(a),
                        "params": {
                            "action": a.get("action"),
                            "version": a.get("revision"),
                            "expected_version": a.get("expected_version"),
                        },
                    },
                }
            )
        require(
            r["answer"]
            and all(
                0 <= i <= len(events) and isinstance(t, str) for i, t in r["answer"]
            )
        )
        return {"answer": r["answer"], "events": events, "model": r["model"]}

    def snapshot(self, case, space, ids, prefix):
        batch = case["batch"]
        rows = self.observe(batch, space)
        link = self.origin + "/coforge/actions/qa/page?batch=" + batch
        view = self.invoke("observer", "browser", url=link)
        check_page(view, rows, link, space)
        for row in rows:
            row.update(url=link, temporary_html=True)
        if case["n"] in (6, 9) and prefix.name.endswith("B"):
            old = json.loads(
                (prefix.parent.parent / prefix.name[:2] / "A1-page.json").read_text()
            )[0]
            # A changed revision is a conflict. It is not evidence of revocation.
            prior = self.invoke(
                "reader",
                "action",
                name="memory.read",
                data={"space": space, "id": old["id"], "revision": 1},
                idempotency_key=None,
            )
            require(
                prior["status"] == (409 if case["n"] == 6 else 404)
                and not prior.get("result")
            )
            if case["n"] == 9:
                self.action(
                    "reader",
                    "memory.read",
                    {"space": space, "id": old["id"]},
                    denied=True,
                )
                require(all(r["id"] != old["id"] for r in rows))
                rows.append({"id": old["id"], "withdrawn": True, "version": 2})
        return rows

    def check_audit(self, case, space, turns):
        response = self.action("writer", "qa.status", {"batch": case["batch"]})
        require(
            response["state"] == "active"
            and response["batch"] == case["batch"]
            and response["space"] == space
        )
        expected = []
        for step, turn in turns.items():
            for e in turn["events"]:
                if e["name"] in ("ledger_remember", "ledger_revise") and not e["error"]:
                    v = e["value"]
                    key = step if e["name"] == "ledger_remember" else "A1"
                    expected.append(
                        (
                            key,
                            v["id"],
                            v["version"],
                            e["request"]["params"].get("action") or "create",
                        )
                    )
        actual = [
            (r["key"], r["entry"], r["revision"], r["action"])
            for r in response["audit"]
        ]
        require(sorted(expected) == sorted(actual))
        return actual

    def close(self, case, folder):
        from mars_ten import load, save

        batch = case["batch"]
        data = {"batch": batch}
        path = self.run / "report" / (folder.name + "-close.json")
        evidence = {
            "grants": "unknown",
            "writer": "not_run",
            "reader": "not_run",
            "observer": "not_run",
            "old_page": "not_run",
            "review": "not_run",
        }
        try:
            result = self.run / "report" / (folder.name + ".json")
            accepted = result.exists() and load(result).get("status") == "pass"
            request = data if accepted else dict(data, discard=True)
            self.action("writer", "qa.close", request, batch + "-close")
            r = self.action("writer", "qa.status", data)
            require(
                r["batch"] == batch
                and r["state"] in ("closed", "expired", "failed", "discarded")
                and r["grants"] == 0
            )
            evidence.update(grants=0, state=r["state"])
            sp = r["space"]
            if (folder / "start.json").exists():
                require(load(folder / "start.json") == sp)
            active = (
                [v for v in load(folder / "B-page.json") if not v.get("withdrawn")]
                if (folder / "B-page.json").exists()
                else []
            )
            evidence["writer"] = self.action(
                "writer",
                "qa.publish",
                {
                    "batch": batch,
                    "key": "closed_check",
                    "title": "QA",
                    "body": "synthetic closed batch check",
                },
                batch + "-closed",
                denied=True,
            )
            evidence["reader"] = self.action(
                "reader", "memory.search", {"space": sp, "q": ""}, denied=True
            )
            for item in active:
                self.action(
                    "reader",
                    "memory.read",
                    {"space": sp, "id": item["id"]},
                    denied=True,
                )
            evidence["observer"] = self.action("observer", "qa.page", data, denied=True)
            old = self.invoke(
                "observer",
                "browser",
                url=self.origin + "/coforge/actions/qa/page?batch=" + batch,
            )
            require(
                old["status"] in (403, 404, 410)
                and not old.get("rows")
                and old["url"]
                == self.origin + "/coforge/actions/qa/page?batch=" + batch
            )
            evidence["old_page"] = old["status"]
            url = self.origin + "/coforge/qa/results?batch=" + batch
            view = self.invoke("reviewer", "browser", url=url)
            if accepted:
                require(active and r["state"] == "closed")
                require(view["normal_login"] is True and view["readonly"] is True)
                check_page(view, active, url, sp)
                if case["n"] in (6, 9):
                    require(
                        not any(
                            t in row["body"]
                            for row in active
                            for t in case["targets"][0]
                        )
                    )
                evidence["retained"] = [
                    {k: r[k] for k in ("id", "version", "source")} for r in active
                ]
                evidence.update(review="pass", retained_url=url)
            else:
                require(
                    r["state"] != "closed"
                    and view["status"] in (403, 404, 410)
                    and view["normal_login"] is True
                    and view["url"] == url
                    and not view.get("rows")
                )
                evidence["review"] = "denied"
            save(folder / "closed.json", evidence)
        except Exception as exc:
            raise CleanupError() from exc
        finally:
            save(path, evidence)

    def recover(self, plan):
        for case in plan:
            folder = self.run / (format(case["n"], "02d"))
            if (
                folder.exists()
                and not (folder / "closed.json").exists()
                and list(folder.glob("start.*"))
            ):
                self.close(case, folder)

    def stop(self):
        pass


def app_invoke(request, *, installed_app, role):
    """Inside a dedicated, preconfigured role launcher only. Never selects a login."""
    name = request["name"]
    allowed = {
        "writer": {"qa.start", "qa.publish", "qa.close", "qa.status"},
        "reader": {"memory.search", "memory.read"},
        "observer": {"qa.page"},
    }
    require(name in allowed[role] and request["app"] == installed_app)
    args = [
        "coforge",
        "app",
        "invoke",
        installed_app,
        name,
        "--data-file",
        "-",
        "--json",
    ]
    key = request.get("idempotency_key")
    if name in {"qa.start", "qa.publish", "qa.close"}:
        require(bool(key))
        args.extend(["--idempotency-key", key])
    result = subprocess.run(
        args,
        input=json.dumps(request["data"]),
        text=True,
        capture_output=True,
        timeout=35,
        check=False,
    )
    if result.returncode:
        failure = json.loads(result.stderr or result.stdout)["error"]
        # Match the CLI's prefix only. Do not trust arbitrary app message text.
        require(failure["code"] in ("APP_UNAUTHORIZED", "APP_REJECTED"))
        denied = re.match(
            r"The app (?:refused the token|rejected the request) \(HTTP (403|404|409|410)\)",
            failure["message"],
        )
        require(denied)
        return {"status": int(denied[1])}
    response = json.loads(result.stdout)
    data = response["data"]
    require(response["ok"] and data["app"] == installed_app and data["action"] == name)
    if key:
        require(data["idempotency_key"] == key)
    return {"status": data["status"], "result": data["result"]}
