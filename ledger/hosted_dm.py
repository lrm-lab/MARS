"""One synthetic staging DM or an owner-confirmed pair. No automatic enrollment."""
from dataclasses import dataclass
import json
from pathlib import Path
from time import time

from . import delegated_dm
from .coforge_app import ID
from .dm_grants import Pair
from .scoped import uuid_argument

BINDING = Path("/run/secrets/mars_delegated_dm")


@dataclass(frozen=True)
class Window:
    scope: tuple
    space: str
    expires_at: int

    def receiver(self, login):
        if login.verifier.issuer != self.scope[0]:
            raise ValueError("Unexpected delegation issuer")
        return delegated_dm.LocalReceiver({self.scope: self.space}, login=login, expires_at=self.expires_at)


def configure(env, app, accounts):
    # accounts comes from personal_devices.configure, which pins the staging
    # issuer, client, origin, hosted mode and explicit workspace/user pairs.
    if "MARS_DELEGATED_DM" not in env:
        return None
    if (env["MARS_DELEGATED_DM"] != "enabled" or not accounts or "MARS_PRIVATE_TRIAL" in env
            or env.get("MARS_MODE") != "hosted" or app["app_origin"] != "https://mars-staging.coforge.cn"
            or env.get("COFORGE_ISSUER") != "https://staging.coforge.cn/oidc"
            or env.get("COFORGE_CLIENT_ID") != "mars-staging"):
        raise ValueError("Delegated DM requires dedicated staging and approved personal accounts")
    row = json.loads(BINDING.read_text(), object_pairs_hook=delegated_dm.unique_fields)
    dual = isinstance(row, dict) and "agents" in row
    fields = ("workspace", "owner") if dual else ("workspace", "agent", "owner", "conversation", "space")
    if not isinstance(row, dict) or row.keys() != set(fields).union({"expires_at", "agents"} if dual else {"expires_at"}):
        raise ValueError("Expected one dedicated DM binding")
    for name in fields:
        uuid_argument(row[name], name)
    expires = row["expires_at"]
    if (type(expires) is not int or not 0 < expires <= time() + 86400
            or (row["workspace"], row["owner"]) not in accounts):
        raise ValueError("Expected an approved user and a window of at most 24 hours")
    if dual:
        agents = row["agents"]
        if (env.get("MARS_DEFAULT_PERSONAL") != "enabled" or not isinstance(agents, dict)
                or agents.keys() != {"product", "development"}):
            raise ValueError("Expected two personal scopes and default Space support")
        pairs = []
        for purpose, entry in sorted(agents.items()):
            if not isinstance(entry, dict) or entry.keys() != {"agent", "conversation"}:
                raise ValueError("Expected dedicated Agent and DM")
            pairs.append((purpose, uuid_argument(entry["agent"], "agent"),
                          uuid_argument(entry["conversation"], "conversation")))
        if pairs[0][1] == pairs[1][1] or pairs[0][2] == pairs[1][2]:
            raise ValueError("Use distinct Agents and DMs")
        return Pair((env["COFORGE_ISSUER"], row["workspace"], row["owner"]), tuple(pairs), expires)
    scope = (env["COFORGE_ISSUER"], row["workspace"], row["agent"], row["owner"], row["conversation"])
    return Window(scope, row["space"], expires)


def discovery(app, window):
    if window is None or time() >= window.expires_at:
        return app

    def spec(name, description, effect, fields, required):
        path = "/personal/entries" + ("/{id}" if "id" in fields else "")
        return {"name": "personal." + name, "description": "Approved single-human staging DM only. " + description,
                "effect": effect, "endpoint": {"method": "GET" if effect == "read" else "POST", "path": path},
                "idempotency": {"read": "safe", "create": "key_required", "update": "non_idempotent"}[effect],
                **({"idempotency_header": "Idempotency-Key"} if effect == "create" else {}),
                "required_scopes": [], "input_schema": {"type": "object", "properties": fields,
                                                        "required": required, "additionalProperties": False}}

    text = {"type": "string", "minLength": 1}
    note = {"title": {**text, "maxLength": 240}, "body": {**text, "maxLength": 400000}}
    positive = {"type": "integer", "minimum": 1}
    actions = [
        spec("search", "Search current personal notes.", "read",
             {"q": {**text, "maxLength": 400}, "limit": {**positive, "maximum": 20},
              "offset": {"type": "integer", "minimum": 0}}, ["q"]),
        spec("read", "Read one current personal note.", "read", {"id": ID}, ["id"]),
        spec("remember", "Save one requested private note. Never publish.", "create", note, ["title", "body"]),
        spec("revise", "On explicit request correct (full body) or withdraw (no title/body).", "update",
             {"id": ID, "action": {**text, "enum": ["correct", "withdraw"]}, "expected_version": positive,
              "reason": {**text, "maxLength": 500}, **note}, ["id", "action", "expected_version", "reason"]),
    ]
    if isinstance(window, Pair):
        remember = next(a for a in actions if a["name"] == "personal.remember")
        remember["description"] = ("Only on the current human's explicit request to remember (记住). "
                                   "Save one note in this Agent's approved scope. Never publish.")
        remember["input_schema"]["properties"] = {**note, "intent": {"type": "string", "enum": ["remember"]}}
        remember["input_schema"]["required"].append("intent")
    return {**app, "actions": app["actions"] + actions}
