"""Hosted browser on a synthetic loopback server. Build portal/dist first."""
from pathlib import Path
from subprocess import PIPE, Popen
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

from coforge_login_smoke import BrowserLoginSmoke, ORIGIN
from document_lookup_smoke import pdf
from scoped_smoke import scoped_server
from deploy.hosted import HostedHandler
from ledger.coforge_app import manifest


def run():
    case = BrowserLoginSmoke()
    try:
        case.setUp()
        owner = case.browser("owner")
        profile = dict(workspace_id="workspace-a", sub="owner", name="Owner")
        login = SimpleNamespace(verifier=case.login.verifier, current=lambda cookie: dict(profile))
        with TemporaryDirectory() as root, scoped_server(case.catalog, manifest(ORIGIN), login,
                                                        handler=HostedHandler) as base:
            login.origin = base
            for width in (390, 1440):
                profile["sub"] = "owner"
                a = owner("", dict(name="Atlas"+str(width)))["space"]
                b = owner("", dict(name="Other"+str(width)))["space"]
                owner(f"/{a}/entries", dict(request_id=str(uuid4()), title="Private log", body="Record\nOrchid approved code Q-183"))
                Path(root, "scan.pdf").write_bytes(pdf(""))
                Path(root, "Receipt.pdf").write_bytes(pdf("First", "Orchid delivery 14 days"))
                portal = Path(__file__).resolve().parents[1]/"portal"
                with Popen(["node", "document-lookup.test.mjs", base, a, b, root, str(width)],
                           cwd=portal, stdin=PIPE, stdout=PIPE, text=True) as proc:
                    for line in proc.stdout:
                        if line.strip() == "switch":
                            profile["sub"] = "changed"
                            proc.stdin.write("ok\n")
                            proc.stdin.flush()
                        else:
                            print(line, end="")
                    if proc.wait():
                        raise RuntimeError("Document lookup browser failed")
    finally:
        case.doCleanups()


if __name__ == "__main__":
    run()
