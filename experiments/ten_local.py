"""Local transport. A new process per turn, with only the repository extension."""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MODEL = "deepseek-v4.1-flash"


def browser(**spec):
    env = {
        k: os.environ[k]
        for k in (
            "PATH",
            "HOME",
            "NODE_PATH",
            "LEDGER_PLAYWRIGHT",
            "PLAYWRIGHT_BROWSERS_PATH",
        )
        if k in os.environ
    }
    result = subprocess.run(
        ["node", str(HERE / "ten_browser.cjs")],
        input=json.dumps(spec),
        env=env,
        text=True,
        capture_output=True,
        check=True,
        timeout=55,
    )
    return [json.loads(line) for line in result.stdout.splitlines()]


def parse(raw):
    starts = {}
    events = []
    answer = []
    models = set()
    for line in raw.splitlines():
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if not isinstance(x, dict):
            continue
        kind = x.get("type")
        if kind == "tool_execution_start":
            a = x.get("args") or {}
            starts[x["toolCallId"]] = {
                "fields": sorted(a),
                "params": {
                    k: a[k]
                    for k in (
                        "id",
                        "version",
                        "action",
                        "expected_version",
                        "expected_body_length",
                        "include_history",
                        "collection",
                    )
                    if k in a
                },
            }
        if kind == "tool_execution_end":
            v = x["result"]["content"][0]["text"]
            try:
                v = json.loads(v)
            except ValueError:
                pass
            events.append(
                {
                    "request": starts.pop(x["toolCallId"]),
                    "name": x["toolName"],
                    "error": x.get("isError"),
                    "value": v,
                }
            )
        if kind == "message_end" and x["message"].get("role") == "assistant":
            m = x["message"]
            models.add(m.get("model", ""))
            text = "".join(
                y.get("text", "") for y in m.get("content", []) if y["type"] == "text"
            )
            if text:
                answer.append([len(events), text])
    return {
        "events": events,
        "answer": answer,
        "models": sorted(models),
        "unfinished": list(starts.values()),
    }


class Local:
    staging = False
    server = None

    def __init__(self, run):
        self.run = run
        self.data = run / "data"

    def api(self, path, body=None):
        if self.server.poll() is not None:
            raise RuntimeError("server stopped")
        req = urllib.request.Request(
            self.url + "/api/" + path,
            headers={
                "Authorization": "Bearer "
                + (self.data / "access-token").read_text().strip(),
                "Content-Type": "application/json",
            },
            data=None if body is None else json.dumps(body).encode(),
        )
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            req, timeout=12
        ) as r:
            return json.load(r)

    def preflight(self):
        browser()
        self.data.mkdir(exist_ok=True)
        endpoint = self.data / "endpoint"
        if endpoint.exists():
            port = endpoint.read_text().strip().split(":")[-1]
            if not port.isdigit():
                raise ValueError("bad port")
        else:
            port = "0"
        env = {
            "HOME": str(self.run),
            "PATH": os.environ["PATH"],
            "LEDGER_DATA": str(self.data),
        }
        self.server = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-m",
                "ledger.server",
                "--host",
                "127.0.0.1",
                "--port",
                port,
                "--data",
                str(self.data),
            ],
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        import select

        if not select.select([self.server.stdout], [], [], 15)[0]:
            raise TimeoutError()
        line = self.server.stdout.readline()
        self.url = endpoint.read_text().strip()
        if (
            not re.fullmatch(r"http://127\.0\.0\.1:\d+", self.url)
            or self.url not in line
        ):
            raise RuntimeError("no isolated server")
        version = subprocess.check_output(
            ["pi", "--version"], text=True, timeout=10
        ).strip()
        probe = self.pi("default", "probe", "Respond with OK only.")
        if probe["events"] or "OK" not in probe["answer"][-1][1]:
            raise RuntimeError("model unavailable")
        return {
            "pi": version,
            "model": MODEL,
            "origin": self.url,
            "identity": "independent Pi processes, no CoForge grants",
        }

    def stop(self):
        if self.server:
            self.server.terminate()
            try:
                self.server.wait(timeout=6)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait()
            self.server.stdout.close()

    def pi(self, space, step, prompt):
        tools = ["ledger_search", "ledger_read"]
        if step.startswith("A"):
            tools += ["ledger_remember", "ledger_revise"]
        flags = (
            ["-e", str(ROOT / "connectors/pi.ts"), "--tools", ",".join(tools)]
            if step != "probe"
            else ["--no-tools"]
        )
        args = [
            "pi",
            "--no-session",
            "--no-extensions",
            "--no-context-files",
            "--no-skills",
            "--no-prompt-templates",
            "--no-themes",
            "--no-approve",
            "--no-builtin-tools",
            *flags,
            "--provider",
            "zhizengzeng",
            "--model",
            MODEL,
            "--thinking",
            "off",
            "--mode",
            "json",
            "-p",
            prompt,
        ]
        env = {
            k: os.environ[k]
            for k in ["HOME", "PATH", "LANG", "USER"]
            if k in os.environ
        }
        env.update(
            LEDGER_DATA=str(self.data),
            LEDGER_SPACE=space,
            LEDGER_URL=self.url,
            LEDGER_CAPTURE="0",
            PI_SKIP_VERSION_CHECK="1",
        )
        start = time.monotonic()
        with tempfile.TemporaryDirectory() as cwd:
            r = subprocess.run(
                args,
                check=False,
                env=env,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=180,
            )
        item = parse(r.stdout)
        item.update(elapsed=round(time.monotonic() - start, 2), prompt=prompt)
        if (
            r.returncode
            or item["models"] != [MODEL]
            or not item["answer"]
            or item["unfinished"]
            or any(e["name"] not in tools for e in item["events"])
        ):
            raise RuntimeError("incomplete Pi turn")
        return item

    def begin(self, case):
        sp = "qa-" + case["batch"]
        if self.api("spaces", {"id": sp, "name": "QA " + case["batch"]})[
            "id"
        ] != sp or self.current(sp):
            raise RuntimeError("space not empty")
        return sp

    def current(self, space):
        return self.api("search?space=" + space + "&collection=memories")["items"]

    def turn(self, case, space, step, prompt):
        return self.pi(
            space,
            step,
            prompt
            + (
                " 请先查询 MARS 并打开对应原文核实，再答复并附记录完整 ID 和版本。"
                if step == "B"
                else " 请在 MARS 实际完成，简短回报记录编号和版本。"
            ),
        )

    def snapshot(self, case, space, ids, prefix):
        current = {r["id"] for r in self.current(space)}
        rows = []
        for k in sorted(current | set(ids)):
            if not re.fullmatch("[0-9a-f-]{36}", k):
                raise ValueError("id")
            url = f"{self.url}/?space={space}#memories/{k}"
            file = str(prefix) + "-" + k
            desktop, mobile = browser(
                origin=self.url, url=url, id=k, space=space, file=file
            )
            desktop.pop("width")
            mobile.pop("width")
            if desktop != mobile or not desktop["visible"]:
                raise RuntimeError("page mismatch")
            if desktop["status"] == 404:
                old = self.api(f"entries/{k}?space={space}&version=1")
                if old["head_state"] != "withdrawn" or k in current:
                    raise RuntimeError("unconfirmed withdrawal")
                desktop.update(
                    id=k,
                    version=old["head_version"],
                    withdrawn=True,
                    history=old["body"],
                )
            elif k not in current:
                raise RuntimeError("missing search result")
            desktop.update(
                url=url,
                images=[Path(file).name + "-" + str(w) + ".png" for w in (1440, 390)],
            )
            rows.append(desktop)
        return rows
