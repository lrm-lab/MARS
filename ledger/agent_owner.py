"""MARS policy for use by a trusted host adapter, never from browser claims."""
from dataclasses import dataclass

from .coforge_identity import trusted_issuer
from .scoped import uuid_argument


@dataclass(frozen=True)
class Binding:
    issuer: str
    workspace: str
    agent: str

    def __post_init__(self):
        trusted_issuer(self.issuer)
        uuid_argument(self.workspace, "workspace")
        uuid_argument(self.agent, "agent")


@dataclass(frozen=True)
class Receipt:
    """Already authenticated host evidence. Never deserialize this from a client."""
    binding: Binding
    source: str
    revision: int
    phase: str
    active: str | None = None

    def matches(self, target, source, revision):
        return (self.binding == target and self.source == source and source in ("private", "team")
                and type(self.revision) is type(revision) is int and revision >= 0 and self.revision == revision)


def verify_owner(target, human_issuer, human, live_userinfo):
    """Verified human session + uncached Agent UserInfo, fetched for this binding on every use.

    live_userinfo must select a server-held Agent session for this issuer,
    workspace and subject. Neither a directory listing nor an ID token is sufficient.
    """
    subject = human.get("sub")
    if (human_issuer != target.issuer or not isinstance(subject, str) or not subject.strip()
            or human.get("workspace_id") != target.workspace or human.get("type", "user") != "user"):
        raise PermissionError("Unverified owner")
    try:
        info = live_userinfo(target)
    except Exception:
        raise PermissionError("Agent UserInfo unavailable") from None
    if (not isinstance(info, dict) or info.get("type") != "agent" or info.get("sub") != target.agent
            or info.get("iss", target.issuer) != target.issuer or info.get("workspace_id") != target.workspace
            or info.get("owner_sub") != subject):
        raise PermissionError("Unverified owner")


def require_migration(target, revision, confirmation, receipt, **session):
    verify_owner(target, **session)
    if (type(confirmation) is not int or confirmation != revision or not isinstance(receipt, Receipt)
            or not receipt.matches(target, "private", revision) or receipt.phase != "stopped"):
        raise PermissionError("Confirm this revision and verify the stopped host separately")


def source_status(target, source, selected, revision, receipt=None):
    """Selection alone cannot prove a running backend. Treat stale evidence as unknown."""
    if selected not in ("native", "mars") or source not in ("private", "team"):
        raise ValueError("Invalid selection")
    result = dict(selected=selected, active=None, phase="unknown")
    if not isinstance(receipt, Receipt) or not receipt.matches(target, source, revision):
        return result
    if receipt.phase == "stopped":
        return {**result, "phase": "paused"}
    if receipt.phase in ("restart_required", "failed", "running"):
        active = receipt.active if receipt.active in ("native", "mars") else None
        phase = receipt.phase
        if phase == "running":
            phase = "effective" if active == selected else "unconfirmed"
        return dict(selected=selected, active=active, phase=phase)
    return result
