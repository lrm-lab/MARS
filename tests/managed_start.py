"""Run only through managed_start.sh. Real hosted process with ephemeral issuer and Unix status fixture."""
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
from threading import Thread
import time
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from ledger import agent_invites
from ledger.agent_status import MARKER, SOCKET
from ledger.browser_spaces import BrowserSpaces
from ledger.coforge_app import APP_PREFIX
from ledger.scoped import SpaceCatalog


def isolated():
    mounts = {row.split()[4]: row.split(" - ")[1].split()[0]
              for row in Path("/proc/self/mountinfo").read_text().splitlines()}
    if (__file__ != "/src/test.py" or not __debug__ or os.getpid() != 2
            or any(mounts.get(p) != "tmpfs" or list(Path(p).iterdir()) for p in ("/data", "/run", "/tmp"))
            or [x.split(":")[0].strip() for x in Path("/proc/net/dev").read_text().splitlines()[2:]] != ["lo"]):
        raise SystemExit("Use the isolated managed_start.sh runner")


class Keys(BaseHTTPRequestHandler):
    def do_GET(self):
        assert self.path == "/oidc/jwks"
        self.send_response(200)
        self.end_headers()
        self.wfile.write(self.server.keys)

    def log_message(self, *args):
        pass


def issuer():
    subprocess.run(["openssl", "req", "-config", "/dev/null", "-new", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                    "-nodes", "-keyout", "/tmp/key", "-out", "/tmp/cert", "-subj", "/CN=127.0.0.1",
                    "-addext", "subjectAltName=IP:127.0.0.1", "-days", "1"], check=True, capture_output=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Keys)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain("/tmp/cert", "/tmp/key")
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    key = ec.generate_private_key(ec.SECP256R1())
    public = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key()))
    server.keys = json.dumps({"keys": [dict(public, kid="fixture", alg="ES256", use="sig")]}).encode()
    Thread(target=server.serve_forever, daemon=True).start()
    return "https://127.0.0.1:"+str(server.server_port)+"/oidc", key


class Source:
    enabled = True
    ready = True
    pause = 0
    calls = 0

    def __init__(self, subject, group):
        self.subject, self.group = subject, group
        SOCKET.parent.mkdir(mode=0o700)
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.listener.bind(str(SOCKET))
        self.listener.listen()
        Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            conn, _ = self.listener.accept()
            with conn:
                request = json.loads(conn.recv(4096))
                if request == {"check": True}:
                    response = dict(ready=self.ready)
                else:
                    assert request == self.subject
                    self.calls += 1
                    if self.calls == self.pause:
                        time.sleep(1.2)
                    response = dict(request, installed=True, enabled=self.enabled, spaces={self.group: "read"})
                try:
                    conn.sendall(json.dumps(response).encode())
                except BrokenPipeError:
                    pass


def command(env, expected, *args):
    p = subprocess.run(["python", "hosted.py", *args], env=env, capture_output=True, timeout=7, text=True)
    assert (p.returncode == 0) == bool(args and expected.startswith("MARS_AGENT_ACCESS="))
    assert (p.stdout+p.stderr).strip() == expected
    print("check" if args else "startup refused", expected)


@contextmanager
def running(env, mode):
    p = subprocess.Popen(["python", "hosted.py"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(100):
            assert p.poll() is None
            try:
                with socket.create_connection(("127.0.0.1", 14244), timeout=.2):
                    break
            except OSError:
                time.sleep(.05)
        command(env, "MARS_AGENT_ACCESS="+mode, "check")
        yield
    finally:
        p.terminate()
        p.wait(timeout=5)
        assert not p.stderr.read()


def main():
    isolated()
    os.umask(0o077)
    origin, key = issuer()
    Path("/run/secrets").mkdir()
    Path("/run/secrets/mars_client_secret").write_text("isolated-fixture")
    work, agent = str(uuid4()), str(uuid4())
    catalog = SpaceCatalog("/data")
    viewer = BrowserSpaces(catalog, origin, dict(workspace_id=work, sub=str(uuid4())))
    group = viewer.create(dict(name="Synthetic", kind="shared"))["space"]
    invite = agent_invites.create(viewer, group, dict(member=agent))
    env = dict(os.environ, MARS_MODE="hosted", APP_ORIGIN="https://mars.test", COFORGE_ISSUER=origin,
               COFORGE_CLIENT_ID="fixture", MARS_INVITE_GROUPS=group, SSL_CERT_FILE="/tmp/cert")
    managed = dict(env, MARS_AGENT_ACCESS="managed")
    now = int(time.time())
    claims = dict(iss=origin, client_id="fixture", aud="fixture", sub=agent, type="agent",
                  workspace_id=work, iat=now-1, exp=now+240)
    token = jwt.encode(claims, key, algorithm="ES256", headers={"typ": "at+jwt", "kid": "fixture"})

    def request(expected, join=False, visible=False):
        headers = {"Authorization": "Bearer "+token, "Content-Type": "application/json", "Idempotency-Key": "one"}
        with closing(HTTPConnection("127.0.0.1", 14244, timeout=4)) as client:
            body = json.dumps(dict(space=group, invite=invite["invite"])) if join else None
            client.request("POST" if join else "GET", APP_PREFIX+"/spaces"+("/join" if join else ""), body, headers)
            response = client.getresponse()
            result = json.load(response)
            assert response.status == expected, response.status
            if expected != 200:
                assert result.keys() == {"error"}
            elif join:
                assert result["space"] == group and result["member"] == agent and result["role"] == "read"
            else:
                assert [i["id"] for i in result["items"]] == ([group] if visible else [])
        print("join" if join else "list", expected)

    with running(env, "legacy"):
        request(200)
        command(dict(env, MARS_AGENT_ACCESS="typo"), "Invalid managed Agent configuration")
        command(managed, "Managed Agent status unavailable", "check")
        assert not MARKER.exists()
        command(managed, "Managed Agent status unavailable")
        command(env, "Managed Agent configuration required")
        source = Source(dict(issuer=origin, client_id="fixture", workspace_id=work, agent_id=agent), group)
        source.ready = False
        command(managed, "Managed Agent status unavailable")
        source.ready = True
        # A checker configured as managed must detect the still-running legacy process.
        command(managed, "Unexpected MARS Agent access mode", "check")
    with running(managed, "managed"):
        source.pause = 2
        request(503, join=True)
        assert source.calls == 2 and agent_invites.pending(viewer, group) == [invite]
        assert viewer.members(group) == []
        print("timeout on second decision, original invitation pending, no reader")
        request(200, join=True)
        assert not agent_invites.pending(viewer, group) and len(viewer.members(group)) == 1
        request(200, visible=True)
        source.enabled = False
        request(403)
        command(env, "Managed Agent configuration required", "check")
    command(env, "Managed Agent configuration required")
    with running(managed, "managed"):
        request(403)
        source.enabled = True
        request(200, visible=True)
        viewer.grant(group, dict(member=agent, kind="app_agent", role=None))
        request(200)
        request(404, join=True)
        viewer.grant(group, dict(member=agent, kind="app_agent", role="read"))
        request(200, visible=True)
        SOCKET.unlink()
        request(503)
        command(managed, "Managed Agent status unavailable", "check")
    command(managed, "Managed Agent status unavailable")
    SOCKET.parent.rmdir()
    command(env, "Managed Agent configuration required")
    assert len(viewer.members(group)) == 1
    print("original grant preserved, same volume protected, no fallback")


if __name__ == "__main__":
    main()
