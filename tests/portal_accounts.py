"""Local browser fixture. Two fixed human profiles share a temporary hosted catalog."""
from contextlib import ExitStack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import sys

from scoped_smoke import scoped_server
from deploy.hosted import HostedHandler
from ledger.scoped import SpaceCatalog


class LocalProfile:
    verifier = SimpleNamespace(issuer="https://issuer.example.test")

    def __init__(self, member):
        self.member = member

    def current(self, cookie):
        return {"workspace_id": "workspace-test", "sub": self.member, "name": "Morgan"}


class InviteCatalog(SpaceCatalog):
    def insert_space(self, db, workspace, kind, owner, issuer=None):
        group = super().insert_space(db, workspace, kind, owner, issuer)
        if kind == "shared":
            self.invite_groups = frozenset([group])
        return group


if __name__ == "__main__":
    with ExitStack() as stack:
        catalog = InviteCatalog(stack.enter_context(TemporaryDirectory()))
        catalog.published_clients = True
        origins = {}
        for member in ("owner", "guest"):
            profile = LocalProfile(member)
            profile.origin = stack.enter_context(scoped_server(catalog, browser_login=profile, handler=HostedHandler))
            origins[member] = profile.origin
        print(json.dumps(origins), flush=True)
        sys.stdin.read()
