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
CREATE TABLE IF NOT EXISTS coforge_channel_spaces (
    space TEXT PRIMARY KEY REFERENCES coforge_spaces(space),
    channel TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS coforge_live_rosters (
    space TEXT PRIMARY KEY REFERENCES coforge_channel_spaces(space),
    target TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS coforge_roster_generations (
    space TEXT PRIMARY KEY REFERENCES coforge_channel_spaces(space),
    generation INTEGER NOT NULL,
    applied INTEGER NOT NULL DEFAULT 0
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

    def _verified_claims(self, authorization):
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
        return claims

    def verify(self, authorization, *, task=False):
        claims = self._verified_claims(authorization)
        workspace, agent = claims["workspace_id"], claims["sub"]
        if task:
            return self.issuer, workspace, agent, claims.get("mars_context")
        if "mars_context" in claims:
            raise InvalidAgentToken("Task credentials cannot access general endpoints")
        return self.issuer, workspace, agent

    def verify_dm(self, authorization):
        """Strict first subset of CoForge agent-delegation v1. No task or thread scope."""
        claims = self._verified_claims(authorization)
        actor, conversation, proof = (claims.get(k) for k in ("act", "conversation", "delegation"))
        if ("mars_context" in claims or not isinstance(actor, dict) or actor.keys() != {"sub"}
                or not isinstance(conversation, dict) or conversation.keys() != {"id", "kind"}
                or conversation["kind"] != "dm" or not isinstance(proof, dict)
                or proof.keys() != {"version", "context_id", "basis"}
                or type(proof["version"]) is not int or proof["version"] != 1
                or proof["basis"] != "human_message"):
            raise InvalidAgentToken("Expected a delegated direct message")
        fields = (actor["sub"], conversation["id"], claims.get("jti"), proof["context_id"])
        if any(not isinstance(x, str) or not 0 < len(x) <= 200 or x.strip() != x for x in fields):
            raise InvalidAgentToken("Invalid delegation fields")
        scope = (self.issuer, claims["workspace_id"], claims["sub"], actor["sub"], conversation["id"])
        return scope, claims["jti"], proof["context_id"], claims["exp"]


def set_modes(db, issuer, workspace, agent, *, personal=None, team=None):
    if personal is None and team is None:
        raise ValueError("Supply a personal or team setting")
    # Both databases store these optional switches as integer flags.
    personal = None if personal is None else int(personal)
    team = None if team is None else int(team)
    db.execute("""INSERT INTO coforge_agent_settings VALUES (?, ?, ?, coalesce(?, 0), coalesce(?, 0))
        ON CONFLICT(issuer, workspace, agent) DO UPDATE SET
            personal=coalesce(?, coforge_agent_settings.personal), team=coalesce(?, coforge_agent_settings.team)""",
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
    if db.execute("SELECT 1 FROM coforge_channel_spaces WHERE space=?", (space,)).fetchone() is not None:
        raise ValueError("Channel-bound Spaces take their grants from the CoForge roster")
    expires_at = int(time()) + seconds
    db.execute("""INSERT INTO coforge_team_access VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(issuer, workspace, agent, space) DO UPDATE SET expires_at=excluded.expires_at""",
               (issuer, workspace, agent, space, expires_at))
    return {"granted": True, "expires_at": expires_at}


def reserve_channel_refresh(db, issuer, workspace, space, channel):
    if db.execute("""SELECT 1 FROM coforge_channel_spaces p JOIN coforge_spaces c ON c.space=p.space
        JOIN spaces s ON s.id=p.space WHERE p.space=? AND p.channel=? AND c.issuer=? AND s.workspace=?""",
                  (space, channel, issuer, workspace)).fetchone() is None:
        raise ValueError("Space is not bound to the specified CoForge channel")
    row = db.execute("""INSERT INTO coforge_roster_generations (space, generation) VALUES (?, 1)
        ON CONFLICT(space) DO UPDATE SET generation=coforge_roster_generations.generation+1 RETURNING generation""", (space,)).fetchone()
    return row["generation"]


def replace_channel_grants(db, issuer, workspace, space, generation, members, seconds):
    if not 15 <= seconds <= 300:
        raise ValueError("Channel grant lease must be between 15 and 300 seconds")
    changed = db.execute("""UPDATE coforge_roster_generations SET applied=? WHERE space=?
        AND generation=? AND applied<? AND EXISTS (
            SELECT 1 FROM coforge_spaces c JOIN spaces s ON s.id=c.space
            WHERE c.space=? AND c.issuer=? AND s.workspace=?
        )""", (generation, space, generation, generation, space, issuer, workspace)).rowcount
    if not changed:
        return {"superseded": True}
    previous = {row["agent"] for row in db.execute("""SELECT agent FROM coforge_team_access
        WHERE issuer=? AND workspace=? AND space=?""", (issuer, workspace, space))}
    removed = previous - members
    db.executemany("""DELETE FROM coforge_team_access
        WHERE issuer=? AND workspace=? AND space=? AND agent=?""",
                   ((issuer, workspace, space, agent) for agent in removed))
    expires_at = int(time()) + seconds
    db.executemany("""INSERT INTO coforge_team_access VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(issuer, workspace, agent, space) DO UPDATE SET expires_at=excluded.expires_at""",
                   ((issuer, workspace, agent, space, expires_at) for agent in members))
    return {"renewed": len(members), "revoked": len(removed)}


def accessible_spaces(db, identity, space=None, *, app_only=False):
    issuer, workspace, agent = identity
    rows = db.execute("""SELECT s.id, s.kind
        FROM spaces s JOIN coforge_spaces c ON c.space=s.id
        JOIN coforge_agent_settings a ON a.issuer=? AND a.issuer=c.issuer AND a.workspace=s.workspace AND a.agent=?
        LEFT JOIN coforge_team_access acl ON acl.issuer=a.issuer AND acl.workspace=a.workspace
            AND acl.agent=a.agent AND acl.space=s.id
        WHERE s.workspace=? AND (? IS NULL OR s.id=?)
            AND (NOT ? OR s.kind='team')
            AND ((s.kind='agent' AND s.owner=a.agent AND a.personal=1)
              OR (s.kind='team' AND a.team=1 AND acl.expires_at>?))
        ORDER BY s.id LIMIT ?""", (issuer, agent, workspace, space, space, app_only, time(), 1 if space else 200))
    items = [dict(row) for row in rows]
    if app_only:
        # Only the three manifest actions see these opt-in, portal-managed grants.
        groups = db.execute("""SELECT s.id, s.kind, p.name
            FROM browser_app_readers a JOIN browser_personal_spaces p ON p.space=a.space
            JOIN spaces s ON s.id=p.space AND s.workspace=p.workspace
            WHERE a.member=? AND p.issuer=? AND p.workspace=? AND s.kind='shared'
              AND (? IS NULL OR s.id=?) ORDER BY p.name, s.id LIMIT 200""",
                            (agent, issuer, workspace, space, space))
        items.extend(dict(row) for row in groups)
    return items
