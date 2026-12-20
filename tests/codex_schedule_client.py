"""Real Codex CLI, synthetic inference and temporary MARS. Run isolated, loopback only."""

import io
import json
import os
import shutil
import subprocess
import sys
import threading
from contextlib import ExitStack
from http.server import ThreadingHTTPServer

from connectors_smoke import ROOT, InferenceFixture, endpoint
from personal_devices_smoke import PersonalDevices
from private_startup_smoke import OwnerFixture, save, setup_profile

from ledger.private_codex import private_codex


class Scripted(InferenceFixture):
    def do_POST(self):
        # Select the fixture script only inside the synthetic provider.
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        data["input"].append({"role": "user", "content": "REVISION_HANDOFF"})
        buf = json.dumps(data).encode()
        self.headers.replace_header("Content-Length", str(len(buf)))
        self.rfile = io.BytesIO(buf)
        super().do_POST()


def launch(stack, mode):
    fixture = OwnerFixture()
    stack.callback(fixture.doCleanups)
    fixture.setUp()
    home = fixture.root
    model = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Scripted))
    threading.Thread(target=model.serve_forever, daemon=True).start()
    stack.callback(model.shutdown)
    codex = home / "codex"
    codex.mkdir(mode=0o700)
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "CODEX_HOME": str(codex),
        "LEDGER_FIXTURE_KEY": "local-test",
        "LEDGER_CAPTURE": "0",
        "LEDGER_AUTO_DISTILL": "0",
        "LEDGER_DATA": str(home / "test-store"),
    }
    install = home / ".local/opt/mars/test"
    install.mkdir(parents=True)
    for name in ("connectors", "ledger", "web"):
        (install / name).symlink_to(ROOT / name)
    shutil.copyfile(ROOT / "release/mars.py", install / "mars")
    (install / "mars").chmod(0o700)
    mars = home / ".local/bin/mars"
    mars.parent.mkdir()
    mars.symlink_to(install / "mars")
    config = f"""model="gpt-5.4"
model_provider="fixture"
web_search="disabled"
approval_policy="never"
[features]
hooks=true
memories=false
[model_providers.fixture]
name="Fixture"
base_url="http://127.0.0.1:{model.server_port}/v1"
env_key="LEDGER_FIXTURE_KEY"
request_max_retries=0
stream_max_retries=0
"""
    command = [str(mars), "codex"]
    server = "mars_local"
    if mode == "private":
        profile = home / "startup.json"
        cfg = setup_profile(fixture)
        cfg["runtime"] = {"tools": True, "revisions": True}
        save(profile, cfg)
        plan = private_codex(profile, codex)
        env.update(plan["env"])
        server = "mars_private"
        row = plan["mcp_servers"][server]
        command = ["codex"]
        config += f"""[mcp_servers.mars_private]
command={json.dumps(row["command"])}
args={json.dumps(row["args"])}
[mcp_servers.mars_private.env]
MARS_PRIVATE_STARTUP={json.dumps(str(profile))}
"""
        (codex / "hooks.json").write_text(json.dumps({"hooks": plan["hooks"]}))
    else:
        if mode != "default":
            subprocess.run([mars, "codex-hooks", "install"], cwd=home, env=env, check=True, capture_output=True)
        if mode == "device":
            device = PersonalDevices()
            stack.callback(device.doCleanups)
            device.setUp()
            fixture.device = device
            device.catalog.personal_writes = True
            grant, _, profile = device.device("test", write=True)
            device.alice(device.clients, grant)
            command += ["--personal-write-profile", str(profile)]
            server = "mars_personal"
        else:
            app = subprocess.Popen(
                [sys.executable, "-m", "ledger.server", "--port", "0"],
                cwd=ROOT,
                env=env,
                stdout=subprocess.PIPE,
                text=True,
            )
            stack.callback(app.wait, timeout=5)
            stack.callback(app.terminate)
            fixture.url = app.stdout.readline().strip().split()[-1]
            token = (home / "test-store/access-token").read_text().strip()
            fixture.api = lambda route: endpoint(fixture.url, token, route)
    (codex / "config.toml").write_text(config)
    prefix = "mars_" if mode == "device" else "ledger_"
    # Test fixture only. Production launch flags and approval settings are unchanged.
    for action in ("remember", "revise"):
        command += ["-c", f'mcp_servers.{server}.tools.{prefix}{action}.approval_mode="approve"']
    command += ["exec", "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never"]
    if mode != "default":
        # Exclusively for the generated, reviewed fixture hooks inside the sandbox.
        command.append("--dangerously-bypass-hook-trust")

    def run(prompt, *actions):
        model.requests = []
        model.revision_steps = [
            (prefix + verb, dict(params, space="personal") if mode == "device" else params)
            for verb, params in actions
        ]
        p = subprocess.run(
            [*command, prompt],
            env=env,
            cwd=home,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if p.returncode or not model.requests:
            raise AssertionError(p.stderr[-900:])
        outputs = [x["output"] for x in model.requests[-1]["input"] if x.get("type") == "function_call_output"]
        assert len(outputs) == len(actions), len(outputs)
        decoded = []
        for output in outputs:
            raw = output[-1]["text"] if isinstance(output, list) else output
            try:
                item = json.loads(raw)
            except ValueError:
                item = raw
            decoded.append(item)
        print(
            mode,
            prompt,
            [
                item if isinstance(item, str) else {k: item[k] for k in ("id", "version", "state") if k in item}
                for item in decoded
            ],
            flush=True,
        )
        return decoded

    def parallel():
        from concurrent.futures import ThreadPoolExecutor

        # Identical action under two simultaneous, contradictory user requests.
        model.requests = []
        model.revision_steps = [("ledger_remember", {"title": "并行", "body": "每周五 16:00 并行"})]

        def submit(prompt):
            p = subprocess.run(
                [*command, prompt],
                env=env,
                cwd=home,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            assert not p.returncode

        with ThreadPoolExecutor(2) as pool:
            list(pool.map(submit, ["请记住并行甲周五 16:00 的安排", "请记住并行乙每周五 16:00 的安排"]))
        results = {}
        for request in model.requests:
            inputs = request["input"]
            outputs = [x["output"] for x in inputs if x.get("type") == "function_call_output"]
            if outputs:
                user = json.dumps([x for x in inputs if x.get("role") == "user"], ensure_ascii=False)
                results["A" if "并行甲" in user else "B"] = json.dumps(outputs, ensure_ascii=False)
        assert set(results) == {"A", "B"} and "Unsupported recurrence" in results["A"]
        assert "每周五 16:00 并行" in results["B"] and "Unsupported recurrence" not in results["B"]
        rows = fixture.api("search?space=default&collection=memories")["items"]
        assert sum(row["title"] == "并行" for row in rows) == 1
        print(
            "Identical HOME, CODEX_HOME, store and action. Bare weekday rejected and explicit weekly saved once."
        )

    fixture.parallel = parallel
    return run, fixture


def main(mode):
    with ExitStack() as stack:
        run, fixture = launch(stack, mode)
        prompt = "请记住训练计划 TABC1 每天 09:00 至 10:00 训练。"
        body = "每天 09:00 至 10:00 训练"
        wrong = ("remember", {"title": "训练", "body": body[3:]})
        right = ("remember", {"title": "训练", "body": body})
        if mode == "default":
            (result,) = run(prompt, wrong)
            assert result["body"] == body[3:] and result["version"] == 1
            print("No hook: unavailable, old behavior kept")
            assert not (fixture.root / "codex/hooks.json").exists()
            return
        error, created = run(prompt, wrong, right)
        assert "Missing recurrence" in error
        if mode == "private":
            from ledger.private_recall import samples
            from ledger.private_startup import selected

            def private_row():
                with selected(fixture.root / "startup.json", "codex", "mcp-global", str(fixture.root)) as (
                    cfg,
                    records,
                    _,
                ):
                    values = list(samples(records, cfg["space"], None).values())
                    assert len(values) == 1
                    return values[0]

            row = private_row()
            key, version = row["id"], row["revision"]
            assert row["key"] == created["entries"][0]["key"] and row["body"] == body
        else:
            key, version = created["id"], created["version"]
            assert version == 1

        def snapshot(v, text):
            if mode == "local":
                from ten_local import browser

                rows = fixture.api("search?space=default&collection=memories")["items"]
                assert len(rows) == 1 and rows[0]["id"] == key
                url = fixture.url + "/?space=default#memories/" + key
                seen = browser(
                    origin=fixture.url,
                    url=url,
                    id=key,
                    space="default",
                    file=os.getenv("MARS_TEST_SHOTS", str(fixture.root)) + "/v" + str(v),
                )
                assert {r["width"] for r in seen} == {390, 1440}
                assert all(
                    r["visible"] and r["body"] == text and r["version"] == v and r["source"] == "codex"
                    for r in seen
                )
                print("Chromium reload", key, v, text, "codex", flush=True)
            if mode == "device":
                rows = fixture.device.alice(fixture.device.path)["items"]
                assert len(rows) == 1 and rows[0]["id"] == key
                detail = fixture.device.alice(fixture.device.path + "/" + key)
                assert detail["version"] == v and detail["body"] == text
                print("Device detail", key, v, text, flush=True)

        snapshot(1, body)
        read = ("read", {"id": key})

        def edit(value):
            payload = {
                "id": key,
                "expected_version": version,
                "action": "correct",
                "title": "训练",
                "body": value,
                "reason": "修改时刻",
            }
            if mode != "private":
                payload["expected_body_length"] = len(body)
            return ("revise", payload)

        new = "每天 14:00 至 15:00 训练"
        first, bad, changed = run(
            "不另建，替换原记录。\n请将训练计划 TABC1 更正为每天 14:00 至 15:00。",
            read,
            edit(new[3:]),
            edit(new),
        )
        assert first["version"] == version and first["body"] == body and "Missing recurrence" in bad
        if mode == "private":
            now = private_row()
            assert now["key"] == row["key"] == changed["key"]
            assert now["revision"] == changed["version"] != version and now["body"] == new
            print("private stable key", now["key"], "new revision and current body verified", flush=True)
        else:
            assert changed["id"] == key and changed["version"] == 2
            snapshot(2, new)
        if mode == "local":
            hits, actual = run("核对当前训练时间", ("search", {"query": "训练"}), read)
            assert any(r["id"] == key for r in hits["items"])
            assert actual["body"] == new and actual["version"] == 2
            print("Fresh process search and current read verified")
            version = 2
            body = new
            later = "每天 16:00 至 17:00 训练"
            first, bad, changed = run(
                "只改时间到 16:00 至 17:00，周期不变。", read, edit(later[3:]), edit(later)
            )
            assert "lost the prior recurrence" in bad and changed["id"] == key and changed["version"] == 3
            snapshot(3, later)
            fixture.parallel()


if __name__ == "__main__":
    if os.getenv("MARS_TEST_LOOPBACK") != "1":
        raise SystemExit("Requires an isolated loopback test environment")
    main(sys.argv[1])
