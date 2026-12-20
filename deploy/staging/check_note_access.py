"""Offline, synthetic staging contract. No Docker daemon, deployment files or network required."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch
from uuid import uuid4

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from ledger import coforge_app, hosted_dm, hosted_graph, personal_devices

BASE = ("compose", "hosted", "postgres", "graph", "personal-clients")
PAIR = (*BASE, "default-personal", "delegated-dm")
NOTE = (*PAIR, "note-access")
BINDING = "/run/secrets/mars_delegated_dm"
FOUR = ["spaces.list", "memory.search", "memory.read", "graph.query"]
PERSONAL = ["personal.search", "personal.read", "personal.remember", "personal.revise"]


def render(root, layers, workspace, owner, group="10000000-0000-4000-8000-000000000001"):
    # Copy only tracked YAML names, never a .env file or a secrets directory.
    flags = []
    for name in layers:
        file = name + ".yaml"
        shutil.copyfile(HERE / file, root / file)
        flags.extend(["-f", file])
    env = dict(PATH=os.environ["PATH"], HOME=str(root), DOCKER_HOST="unix:///nonexistent",
               MARS_IMAGE="mars:offline", MARS_GRAPH_GROUPS=group,
               MARS_PERSONAL_ACCOUNTS=workspace + ":" + owner)
    text = subprocess.check_output(["docker", "compose", "--env-file", "/dev/null", *flags,
                                    "config", "--format", "json"], cwd=root, env=env)
    return json.loads(text)


def binding(workspace, owner, until):
    return dict(workspace=workspace, owner=owner, expires_at=until, agents={
        name: dict(agent=str(uuid4()), conversation=str(uuid4())) for name in ("product", "development")})


def preflight(env):
    """Require a live pair, even though the service can safely start with a closed window."""
    if (env.get("MARS_NOTE_ACCESS") != "enabled" or env.get("MARS_STORAGE") != "postgres"
            or "MARS_PRIVATE_TRIAL" in env or "MARS_PRIVATE_TOOLS" in env):
        raise ValueError("Expected the dedicated note access overlay")
    app = coforge_app.manifest(env["APP_ORIGIN"])
    accounts = personal_devices.configure(env, app)
    window = hosted_dm.configure(env, app, accounts)
    now = time.time()
    if not isinstance(window, hosted_dm.Pair) or not now < window.expires_at <= now + 86400:
        raise ValueError("Expected an active pair")
    return window


def check_mount(env):
    path = hosted_dm.BINDING
    if (os.geteuid(), os.getegid()) != (10001, 10001):
        raise ValueError("Expected the service user")
    if not path.is_file() or path.is_symlink():
        raise ValueError("Expected a regular binding file")
    if not (os.statvfs(path).f_flag & os.ST_RDONLY):
        return "writable"
    try:
        preflight(env)  # Reads with the effective user, never prints the binding.
    except PermissionError:
        return "unreadable"
    return "pass"


def namespace(root, env, file):
    # Use a private mount namespace, independent of the host's Docker UID mapping.
    command = ["bwrap", "--unshare-user", "--uid", "10001", "--gid", "10001",
               "--unshare-net", "--unshare-pid", "--die-with-parent", "--cap-drop", "ALL",
               "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
               "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev",
               "--ro-bind", str(ROOT / "ledger"), "/src/ledger",
               "--ro-bind", str(Path(__file__).resolve()), "/src/deploy/staging/check_note_access.py"]
    for option, mode, expected in [("--ro-bind", 0o400, "pass"), ("--ro-bind", 0, "unreadable"),
                                   ("--bind", 0o600, "writable")]:
        file.chmod(mode)
        program = ("import os, sys; sys.path.insert(0, '/src'); "
                   "from deploy.staging.check_note_access import check_mount; "
                   "print(check_mount(os.environ))")
        result = subprocess.check_output([*command, option, str(file), BINDING, "/usr/bin/python3",
                                          "-I", "-B", "-c", program], env=dict(env, PATH="/usr/bin", HOME="/tmp"),
                                         text=True, cwd=root)
        assert result.strip() == expected
        print("UID:GID 10001:10001", option, oct(mode), expected)
    file.chmod(0o400)


def check_team_reads(actions, original):
    assert [a["name"] for a in actions] == FOUR
    assert actions[:3] == original
    assert all(a["effect"] == "read" and a["endpoint"]["method"] == "GET" for a in actions)
    graph = actions[-1]
    assert graph["endpoint"]["path"] == "/spaces/{space}/graph"
    assert graph["required_scopes"] == [] and graph["idempotency"] == "safe"
    schema = graph["input_schema"]
    assert schema["required"] == ["space"] and schema["additionalProperties"] is False
    fields = schema["properties"]
    assert set(fields) == {"space", "q", "offset", "axis", "until"}
    assert fields["axis"]["type"] == "string" and fields["axis"]["enum"] == ["event", "recorded"]
    assert fields["until"]["type"] == "string" and fields["until"]["maxLength"] == 48


def check():
    if not __debug__:
        sys.exit("Run without optimization")
    with TemporaryDirectory() as folder:
        root = Path(folder)
        workspace, owner = str(uuid4()), str(uuid4())
        for writes in ((), ("personal-writes",)):
            old = render(root, PAIR + writes, workspace, owner)
            new = render(root, NOTE + writes, workspace, owner)
            service = new["services"]["mars"]
            env = service["environment"].copy()
            assert service["environment"].pop("MARS_NOTE_ACCESS") == "enabled"
            assert new == old and "MARS_NOTE_ACCESS" not in old["services"]["mars"]["environment"]
            assert env.get("MARS_PERSONAL_WRITES") == ("enabled" if writes else None)
            assert service["user"] == "10001:10001" and service["read_only"] and not service.get("ports")
            assert service["cap_drop"] == ["ALL"] and service["pull_policy"] == "never"
            mounts = [s for s in service["secrets"] if s["source"] == "mars_delegated_dm"]
            assert len(mounts) == 1 and mounts[0]["target"] == BINDING
            assert new["secrets"]["mars_delegated_dm"]["file"] == str(root / "secrets/mars_delegated_dm")
            assert not any(v["target"].startswith("/run") for v in service["volumes"])
            if not writes:
                readonly = env
            print("Compose delta only MARS_NOTE_ACCESS, device writes", bool(writes))
        env = readonly
        doc = binding(workspace, owner, int(time.time()) + 600)
        file = root / "fixture"
        file.write_text(json.dumps(doc))
        namespace(root, env, file)
        file.chmod(0o600)
        with patch.object(hosted_dm, "BINDING", file):
            pair = preflight(env)
            app = coforge_app.manifest(env["APP_ORIGIN"])
            original = coforge_app.manifest(env["APP_ORIGIN"])["actions"]
            hosted_graph.configure(env, app)
            check_team_reads(app["actions"], original)
            expanded = hosted_dm.discovery(app, pair)["actions"]
            assert [a["name"] for a in expanded] == FOUR + PERSONAL and expanded[:4] == app["actions"]
            with patch.object(hosted_dm, "time", return_value=pair.expires_at):
                assert hosted_dm.discovery(app, pair) == app
            print("Discovery 4 -> 8 -> 4, graph.query retains optional axis and until")

            def reject(name, fields=env, row=doc):
                file.write_text(json.dumps(row) if isinstance(row, dict) else row)
                try:
                    preflight(fields)
                except ValueError:
                    print("Rejected", name)
                else:
                    raise AssertionError(name)

            for key in ("MARS_NOTE_ACCESS", "MARS_DEFAULT_PERSONAL", "MARS_DELEGATED_DM",
                        "MARS_PERSONAL_CLIENTS", "MARS_PERSONAL_ACCOUNTS", "MARS_STORAGE"):
                reject("missing " + key, {k: v for k, v in env.items() if k != key})
            reject("disabled value", dict(env, MARS_NOTE_ACCESS="disabled"))
            reject("registration", dict(env, MARS_MODE="registration"))
            reject("private trial", dict(env, MARS_PRIVATE_TRIAL="enabled"))
            reject("other client", dict(env, COFORGE_CLIENT_ID="other"))
            reject("other issuer", dict(env, COFORGE_ISSUER="https://other.invalid/oidc"))
            reject("other origin", dict(env, APP_ORIGIN="https://other.invalid"))
            reject("workspace", row=dict(doc, workspace=str(uuid4())))
            reject("owner", row=dict(doc, owner=str(uuid4())))
            reject("workspace and owner authorized separately",
                   dict(env, MARS_PERSONAL_ACCOUNTS=f"{workspace}:{uuid4()},{uuid4()}:{owner}"))
            reject("duplicate field", row='{"owner":"duplicate",' + json.dumps(doc)[1:])
            agents = doc["agents"]
            reject("missing scope", row=dict(doc, agents={"product": agents["product"]}))
            for key in ("conversation", "agent"):
                duplicate = dict(agents["development"], **{key: agents["product"][key]})
                reject("same " + key, row=dict(doc, agents=dict(agents, development=duplicate)))
            reject("single Agent", row=dict(workspace=workspace, owner=owner, space=str(uuid4()),
                                            expires_at=doc["expires_at"], **agents["product"]))
            reject("mixed schema", row=dict(doc, space=str(uuid4())))
            now = int(time.time())
            with patch.object(hosted_dm, "time", return_value=now), patch.object(time, "time", return_value=now):
                for label, n in (("expired", now - 1), ("boundary", now), ("over 24h", now + 86401),
                                 ("boolean", True), ("string", str(now + 1))):
                    reject("expiry " + label, row=dict(doc, expires_at=n))
                file.write_text(json.dumps(dict(doc, expires_at=now + 86400)))
                preflight(env)
            print("Active 24h upper boundary accepted")


if __name__ == "__main__":
    check()
