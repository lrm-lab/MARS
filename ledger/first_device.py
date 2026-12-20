"""Short lived login continuation. Only the terminal has the read credential."""
from hashlib import sha256
from hmac import compare_digest
from secrets import token_urlsafe
from threading import Lock
from time import time
from uuid import UUID

from . import published_pairing
from .revisions import Conflict


class Connections:
    """Same process lifetime as the browser login. Restart fails closed."""
    def __init__(self):
        self.lock = Lock()
        self.pending = {}

    def terminal(self, catalog, token, payload):
        key = sha256(token.encode()).hexdigest()
        with self.lock:
            for ticket in [t for t, r in self.pending.items() if r["expires"] <= time()]:
                del self.pending[ticket]
            if payload.keys() == {"ticket", "action"}:
                ticket = payload["ticket"]
                if not isinstance(ticket, str) or not compare_digest(self.pending.get(ticket, {}).get("key", ""), key):
                    raise Conflict("Restart connection")
                row = self.pending[ticket]
                if payload["action"] == "cancel" and not row.get("grant"):
                    row["cancelled"] = True
                elif payload["action"] != "poll":
                    raise Conflict("Check Clients before retrying")
                if row.get("cancelled"):
                    return {"state": "cancelled"}
                if row.get("grant"):
                    return {"state": "approved", **row["grant"]}
                return {"state": "pending"}
            if payload.keys() != {"client", "group", "workspace"} or payload["client"] not in ("Pi", "Codex"):
                raise ValueError("Expected a local client")
            group, workspace = payload["group"], payload["workspace"]
            if group is None:
                if workspace is not None or not catalog.personal_defaults or not catalog.personal_accounts:
                    raise KeyError("Personal pairing unavailable")
            elif (not catalog.published_clients or
                  any(not isinstance(v, str) or str(UUID(v)) != v for v in (group, workspace))):
                raise ValueError("Expected the original invitation workspace and group")
            if len(self.pending) >= 256:
                raise Conflict("Too many pending connections")
            ticket = token_urlsafe(32)
            code = published_pairing.challenge(catalog.preview_key, group, token)["code"] if group else None
            expires = int(time()) + published_pairing.TTL
            self.pending[ticket] = dict(payload, key=key, code=code, expires=expires)
            return dict(ticket=ticket, expires=expires)

    def browser(self, viewer, payload):
        if payload.keys() != {"ticket", "action", "space", "client"} or not isinstance(payload["ticket"], str):
            raise ValueError("Expected a device request")
        with self.lock:
            row = self.pending.get(payload["ticket"])
            if (not row or row["expires"] <= time() or row.get("cancelled") or row.get("grant")
                    or payload["client"] != row["client"]):
                raise Conflict("Restart connection")
            if payload["action"] == "cancel":
                row["cancelled"] = True
                return {"state": "cancelled"}
            space = payload["space"]
            if payload["action"] != "approve" or not isinstance(space, str):
                raise ValueError("Confirm a space")
            if row["group"]:
                if (viewer.owner[1], space) != (row["workspace"], row["group"]):
                    raise KeyError(space)
                code, role = row["code"], "published"
            else:
                if (not viewer.catalog.personal_defaults or viewer.owner[1:] not in viewer.catalog.personal_accounts
                        or viewer.personal_home()["default_space"] != space):
                    raise KeyError(space)
                code, role = "M1."+space+"."+row["key"], "personal"
            row["grant"] = viewer.issue(space, dict(name=row["client"], role=role, code=code))
            return {"state": "approved", "space": space, "role": role}
