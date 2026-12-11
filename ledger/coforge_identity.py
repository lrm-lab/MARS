"""Verify CoForge Agent app tokens and evaluate locally provisioned grants."""
from time import time
from urllib.parse import urlsplit

from .store import string


SCHEMA = """
CREATE TABLE IF NOT EXISTS coforge_spaces (
    space TEXT PRIMARY KEY REFERENCES spaces(id),
    issuer TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS coforge_agent_settings (
    issuer TEXT NOT NULL,
    workspace TEXT NOT NULL,
    agent TEXT NOT NULL,
    personal INTEGER NOT NULL,
    team INTEGER NOT NULL,
    PRIMARY KEY (issuer, workspace, agent)
);
CREATE TABLE IF NOT EXISTS coforge_team_access (
    issuer TEXT NOT NULL,
    workspace TEXT NOT NULL,
    agent TEXT NOT NULL,
    space TEXT NOT NULL REFERENCES spaces(id),
    expires_at INTEGER NOT NULL,
    PRIMARY KEY (issuer, workspace, agent, space)
);
"""


class InvalidAgentToken(ValueError):
    pass


def trusted_issuer(issuer):
    url = urlsplit(issuer)
    if (url.scheme != "https" or not url.hostname or url.username is not None or url.query
            or url.fragment or url.path != "/oidc" or any(c.isspace() for c in issuer)):
        raise ValueError("Expected a CoForge HTTPS issuer ending in /oidc")
    return issuer


class CoForgeVerifier:
    def __init__(self, issuer, audience, *, keys=None):
        try:
            import jwt
            from jwt import exceptions
        except ImportError as error:
            raise ValueError("Install requirements-coforge.txt to verify CoForge Agent tokens") from error
        self.jwt = jwt
        self.exceptions = exceptions
        self.issuer = trusted_issuer(issuer)
        self.audience = string(audience, "CoForge app client ID", 200, True)
        self.keys = keys if keys is not None else jwt.PyJWKClient(self.issuer + "/jwks", lifespan=60, timeout=4)

    def verify(self, authorization):
        if not authorization.startswith("Bearer ") or len(authorization) > 8192:
            raise InvalidAgentToken("Expected a CoForge Agent bearer token")
        token = authorization[7:]
        try:
            header = self.jwt.get_unverified_header(token)
            kid = header.get("kid")
            if header.get("typ") != "at+jwt" or header.get("alg") != "ES256" or not (
                    isinstance(kid, str) and 0 < len(kid) <= 128):
                raise InvalidAgentToken("Invalid CoForge access token")
            signing_key = self.keys.get_signing_key_from_jwt(token).key
            claims = self.jwt.decode(token, signing_key, algorithms=["ES256"], issuer=self.issuer,
                                     audience=self.audience, options={"require": ["iat", "exp", "iss", "aud", "sub"]})
        except self.exceptions.PyJWKClientConnectionError as error:
            raise OSError("CoForge signing keys are unavailable") from error
        except (self.exceptions.InvalidTokenError, self.exceptions.PyJWKClientError, TypeError, OverflowError):
            raise InvalidAgentToken("Invalid CoForge access token") from None
        if (claims["aud"] != self.audience or claims.get("client_id") != self.audience
                or claims.get("type") != "agent" or type(claims["iat"]) is not int
                or type(claims["exp"]) is not int or not 0 < claims["exp"] - claims["iat"] <= 300):
            raise InvalidAgentToken("Invalid CoForge Agent claims")
        try:
            workspace = string(claims.get("workspace_id"), "workspace_id", 200, True)
            agent = string(claims["sub"], "sub", 200, True)
        except ValueError:
            raise InvalidAgentToken("Invalid CoForge Agent identity") from None
        if workspace != claims["workspace_id"] or agent != claims["sub"]:
            raise InvalidAgentToken("Invalid CoForge Agent identity")
        return self.issuer, workspace, agent


def set_modes(db, issuer, workspace, agent, *, personal=None, team=None):
    if personal is None and team is None:
        raise ValueError("Supply a personal or team setting")
    db.execute("""INSERT INTO coforge_agent_settings VALUES (?, ?, ?, coalesce(?, 0), coalesce(?, 0))
        ON CONFLICT(issuer, workspace, agent) DO UPDATE SET
            personal=coalesce(?, personal), team=coalesce(?, team)""",
               (issuer, workspace, agent, personal, team, personal, team))
    row = db.execute("""SELECT personal, team FROM coforge_agent_settings
        WHERE issuer=? AND workspace=? AND agent=?""", (issuer, workspace, agent)).fetchone()
    return {"personal": bool(row["personal"]), "team": bool(row["team"])}


def set_team_access(db, issuer, workspace, agent, space, seconds):
    if not 0 <= seconds <= 3600:
        raise ValueError("Team grant duration must be within 0 to 3600 seconds")
    if db.execute("""SELECT 1 FROM spaces s JOIN coforge_spaces c ON c.space=s.id
        WHERE s.id=? AND s.workspace=? AND s.kind='team' AND c.issuer=?""",
                  (space, workspace, issuer)).fetchone() is None:
        raise ValueError("Unknown team Space in the specified workspace")
    if seconds == 0:
        db.execute("DELETE FROM coforge_team_access WHERE issuer=? AND workspace=? AND agent=? AND space=?",
                   (issuer, workspace, agent, space))
        return {"granted": False}
    expires_at = int(time()) + seconds
    db.execute("""INSERT INTO coforge_team_access VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(issuer, workspace, agent, space) DO UPDATE SET expires_at=excluded.expires_at""",
               (issuer, workspace, agent, space, expires_at))
    return {"granted": True, "expires_at": expires_at}


def accessible_spaces(db, identity, space=None):
    issuer, workspace, agent = identity
    rows = db.execute("""SELECT s.id, s.kind
        FROM spaces s JOIN coforge_spaces c ON c.space=s.id
        JOIN coforge_agent_settings a ON a.issuer=? AND a.issuer=c.issuer AND a.workspace=s.workspace AND a.agent=?
        LEFT JOIN coforge_team_access acl ON acl.issuer=a.issuer AND acl.workspace=a.workspace
            AND acl.agent=a.agent AND acl.space=s.id
        WHERE s.workspace=? AND (? IS NULL OR s.id=?)
            AND ((s.kind='agent' AND s.owner=a.agent AND a.personal=1)
              OR (s.kind='team' AND a.team=1 AND acl.expires_at>?))
        ORDER BY s.id LIMIT ?""", (issuer, agent, workspace, space, space, time(), 1 if space else 200))
    return [dict(row) for row in rows]
