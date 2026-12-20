"""Short lived login continuation. Only the terminal has the device credential."""
from hashlib import sha256
from hmac import compare_digest
import re
from secrets import token_urlsafe
from threading import Lock
from time import time
from uuid import UUID

from . import personal_devices, published_pairing
from .revisions import Conflict


class Connections:
    """Same process lifetime as the browser login. Restart fails closed."""
    def __init__(self):
        self.lock = Lock()
        self.pending = {}

    @staticmethod
    def personal(viewer, space):
        catalog = viewer.catalog
        if (not catalog.personal_defaults or viewer.owner[1:] not in catalog.personal_accounts
                or viewer.owner[0] != catalog.coforge.issuer
                or viewer.personal_home()["default_space"] != space):
            raise KeyError(space)

    @staticmethod
    def check_device(row, db, reader=None):
        # Called inside the issuance transaction. A delayed commit must roll back.
        if reader and db.execute("SELECT 1 FROM credentials WHERE token_digest=?",
                                 (personal_devices.fingerprint(reader),)).fetchone():
            raise Conflict("Start with a fresh device")
        if row["expires"] <= time():
            raise Conflict("Restart connection")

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
                # M2 depends on the selected Space and the original terminal secret.
                # Never put that secret in pending state or the browser.
                if "consent" in row and not row.get("grant"):
                    # A failed final check consumes consent, even if access is restored.
                    row["cancelled"] = True
                    viewer, space = row.pop("consent")
                    if viewer.catalog is not catalog or not catalog.personal_writes:
                        raise KeyError(space)
                    self.personal(viewer, space)
                    if row["expires"] <= time():
                        raise Conflict("Restart connection")
                    code = personal_devices.writer_code(space, token)
                    reader = personal_devices.pairing_code(space, token)
                    row["grant"] = viewer.issue(
                        space, dict(name=row["name"], role="personal-write", code=code),
                        check_device=lambda db: self.check_device(row, db, reader))
                    row.pop("cancelled")
                if row.get("grant"):
                    return {"state": "approved", **row["grant"]}
                return {"state": "pending"}
            fields = {"client", "group", "workspace"}
            if "device" in payload:
                fields.add("device")
                if (payload.get("group") is not None or not isinstance(payload["device"], str)
                        or not re.fullmatch("[a-f0-9]{10}", payload["device"])):
                    raise ValueError("Expected a personal device label")
            if payload.keys() != fields or payload["client"] not in ("Pi", "Codex"):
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
            name = payload["client"] + (" " + payload["device"] if "device" in payload else "")
            self.pending[ticket] = dict(payload, key=key, code=code, name=name, expires=expires)
            return dict(ticket=ticket, expires=expires)

    def browser(self, viewer, payload):
        fields = {"ticket", "action", "space", "client"}
        if payload.keys() not in (fields, fields | {"device"}) or not isinstance(payload["ticket"], str):
            raise ValueError("Expected a device request")
        with self.lock:
            row = self.pending.get(payload["ticket"])
            if (not row or row["expires"] <= time() or row.get("cancelled") or row.get("grant")
                    or "consent" in row or payload["client"] != row["client"]
                    or ("device" in payload) != ("device" in row) or payload.get("device") != row.get("device")):
                raise Conflict("Restart connection")
            if payload["action"] == "cancel":
                row["cancelled"] = True
                return {"state": "cancelled"}
            space = payload["space"]
            action = payload["action"]
            if not isinstance(space, str):
                raise ValueError("Confirm a space")
            if "device" in row:
                # Bind the review to this login, including when two allowed owners
                # share a workspace. Re-check owner and default at confirmation.
                identity = (viewer.owner, space)
                if row.get("review", identity) != identity:
                    raise Conflict("Restart connection")
                self.personal(viewer, space)
                if action == "review":
                    row["review"] = identity
                    row["writable"] = viewer.catalog.personal_writes
                    return dict(state="review", space=space, device=row["device"],
                                writable=viewer.catalog.personal_writes)
                if row.get("review") != identity or row["expires"] <= time():
                    raise Conflict("Restart connection")
                if action == "approve-write":
                    if not row["writable"] or not viewer.catalog.personal_writes:
                        raise KeyError(space)
                    row["consent"] = (viewer, space)
                    return dict(state="confirmed", space=space, role="personal-write")
            if action != "approve":
                raise ValueError("Confirm a space")
            if row["group"]:
                if (viewer.owner[1], space) != (row["workspace"], row["group"]):
                    raise KeyError(space)
                code, role = row["code"], "published"
            else:
                if "device" not in row:
                    self.personal(viewer, space)
                code, role = "M1."+space+"."+row["key"], "personal"
            row["grant"] = viewer.issue(space, dict(name=row["name"], role=role, code=code),
                                        check_device=lambda db: self.check_device(row, db))
            return {"state": "approved", "space": space, "role": role}
