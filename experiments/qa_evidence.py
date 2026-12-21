"""Read deployment-owned attestations independently of launcher input."""
import hashlib
import json
import re
import time
import uuid
from pathlib import Path


ROLES = {"writer", "reader", "observer", "reviewer"}


class DeploymentUnavailable(Exception):
    pass


def metadata(path):
    p = Path(path)
    if not (p.is_absolute() and p.is_file() and not p.is_symlink()
            and not p.stat().st_mode & 0o022):
        raise DeploymentUnavailable()
    return json.loads(p.read_text())


def role_digest(roles):
    return hashlib.sha256(json.dumps(roles, sort_keys=True).encode()).hexdigest()


def evidence(live, expected):
    """Do not forward paths, raw provider output or user identifiers to reports."""
    try:
        web = live["web_build"]
        image = live["image_digest"]
        revision = live["revision"]
        valid = (
            live["environment"] == "staging"
            and live["synthetic_only"] is True
            and live["health_status"] == 200
            and re.fullmatch("[a-f0-9]{9,40}", web)
            and re.fullmatch("sha256:[a-f0-9]{64}", image)
            and re.fullmatch("[a-f0-9]{40}", revision)
            and revision == live["commit"] == expected["commit"]
            and image == expected["image_digest"]
            and web == expected["web_build"]
            and type(live["expires"]) is int and live["expires"] > time.time()
            and all(live[k] == expected[k] for k in ("origin", "workspace", "app"))
            and bool(live["workspace"])
            and set(live["roles"]) == ROLES
            and len(set(live["roles"].values())) == 4
            and all(str(uuid.UUID(x)) == x for x in live["roles"].values())
            and all(live["ready"][r] is True and live["authorized"][r] is True
                    for r in ROLES)
        )
        if valid:
            return dict(web_build=web, image_digest=image, revision=revision,
                        health_status=200, expires=live["expires"],
                        roles_sha256=role_digest(live["roles"]))
    except (KeyError, AttributeError, TypeError, ValueError):
        pass
    raise DeploymentUnavailable()


def deployment(config):
    try:
        live = metadata(config["deployment"])
        proof = evidence(live, config)
        if live["roles"] == {r: spec["id"] for r, spec in config["roles"].items()}:
            return proof
    except (KeyError, TypeError, OSError, ValueError):
        pass
    raise DeploymentUnavailable()
