"""Login with CoForge for hosted human sessions."""
from base64 import b64encode, urlsafe_b64encode
from hashlib import sha256
from hmac import compare_digest
from http.cookies import CookieError, SimpleCookie
import json
import re
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import quote_plus, urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .coforge_app import manifest


LOGIN = "/coforge/login"
CALLBACK = LOGIN + "/callback"
SESSION = "/coforge/session"
LOGOUT = "/coforge/logout"
FLOW_COOKIE = "__Host-mars_flow"
SESSION_COOKIE = "__Host-mars_session"
OPAQUE = re.compile(r"[a-zA-Z0-9_-]{43}")
# These are portal navigation hints only. Never accept URLs, arbitrary
# fragments (notably device codes), or arbitrary provider parameters.
_ROUTE_ID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
GROUP_RETURN = re.compile(
    rf"/app/#/(?:w/(?P<space_ws>{_ROUTE_ID})/(?P<space_id>{_ROUTE_ID})/"
    rf"(?:(?P<documents>documents)|overview|access|clients|(?:memory|graph|timeline|library)"
    rf"(?:\?entry={_ROUTE_ID}&revision=(?P<revision>[1-9][0-9]{{0,15}}))?)"
    rf"|join/(?P<join_ws>{_ROUTE_ID})/{_ROUTE_ID})"
)
FLOW_SECONDS = 300
SESSION_SECONDS = 3600
MAX_ACTIVE = 4096
MAX_RESPONSE = 65536


class LoginDenied(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def base64url(value):
    return urlsafe_b64encode(value).decode().rstrip("=")


def cookie_value(header, name):
    try:
        cookie = SimpleCookie(header).get(name)
    except CookieError:
        return None
    return cookie.value if cookie and OPAQUE.fullmatch(cookie.value) else None


def set_cookie(name, value, age):
    return f"{name}={value}; Path=/; Max-Age={age}; Secure; HttpOnly; SameSite=Lax"


class BrowserLogin:
    def __init__(self, origin, verifier, client_secret, opener=None):
        self.origin = manifest(origin)["app_origin"]
        self.verifier = verifier
        if not client_secret or len(client_secret) > 1024:
            raise ValueError("Supply the CoForge OIDC app client secret")
        basic = f"{quote_plus(verifier.audience)}:{quote_plus(client_secret)}".encode()
        self.client_auth = "Basic " + b64encode(basic).decode()
        self.opener = opener if opener is not None else build_opener(ProxyHandler({}), NoRedirect())
        from .first_device import Connections
        self.connections = Connections()
        self.flows = {}
        self.sessions = {}
        self.lock = Lock()

    def retain(self, collection, key, expires, data):
        with self.lock:
            for expired in [identifier for identifier, item in collection.items() if item[0] <= monotonic()]:
                del collection[expired]
            if len(collection) >= MAX_ACTIVE:
                raise OSError("Login capacity temporarily unavailable")
            collection[key] = (expires, data)

    def begin(self, return_to=None, *, select_account=False):
        target = GROUP_RETURN.fullmatch(return_to) if return_to is not None else None
        if (return_to is not None or select_account) and not target:
            raise ValueError("Invalid group return path")
        if target and target["revision"] and int(target["revision"]) > 2**53 - 1:
            raise ValueError("Invalid publication revision")
        state = token_urlsafe(32)
        nonce = token_urlsafe(32)
        verifier = token_urlsafe(32)
        self.retain(self.flows, state, monotonic() + FLOW_SECONDS, (nonce, verifier, return_to))
        params = {"client_id": self.verifier.audience, "redirect_uri": self.origin + CALLBACK,
                  "response_type": "code", "scope": "openid profile identity", "state": state,
                  "nonce": nonce, "code_challenge_method": "S256",
                  "code_challenge": base64url(sha256(verifier.encode()).digest())}
        if target:
            # Only suggest a workspace. The provider chooses from eligible memberships.
            params["workspace_hint"] = target["space_ws"] or target["join_ws"]
            if select_account:
                # A single remembered workspace can otherwise redirect to the same wrong identity.
                params["prompt"] = "select_account"
        return self.verifier.issuer + "/auth?" + urlencode(params), set_cookie(FLOW_COOKIE, state, FLOW_SECONDS)

    def provider(self, path, authorization, data=None):
        headers = {"Authorization": authorization, "Accept": "application/json"}
        if data:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        request = Request(self.verifier.issuer + path, headers=headers,
                          data=None if data is None else urlencode(data).encode())
        try:
            with self.opener.open(request, timeout=5) as response:
                raw = response.read(MAX_RESPONSE + 1)
        except HTTPError as error:
            error.close()
            if 400 <= error.code < 500 and error.code not in (408, 429):
                raise LoginDenied("CoForge sign-in was declined") from None
            raise OSError("CoForge sign-in is temporarily unavailable") from None
        if len(raw) > MAX_RESPONSE:
            raise OSError("CoForge returned an oversized sign-in response")
        try:
            response = json.loads(raw)
        except ValueError:
            raise OSError("CoForge returned an invalid sign-in response") from None
        if not isinstance(response, dict):
            raise OSError("CoForge returned an invalid sign-in response")
        return response

    def finish(self, cookie, state, code, *, owns_documents=None):
        expected = cookie_value(cookie, FLOW_COOKIE)
        if not expected or not isinstance(state, str) or not compare_digest(state.encode(), expected.encode()):
            raise LoginDenied("Invalid CoForge sign-in state")
        if not isinstance(code, str) or not code or len(code) > 4096:
            raise LoginDenied("Missing CoForge authorization code")
        with self.lock:
            flow = self.flows.pop(expected, None)
        if flow is None or flow[0] <= monotonic():
            raise LoginDenied("CoForge sign-in expired or already completed")
        nonce, pkce, return_to = flow[1]
        data = self.provider("/token", self.client_auth, {
            "grant_type": "authorization_code", "code": code, "code_verifier": pkce,
            "redirect_uri": self.origin + CALLBACK,
        })
        access = data.get("access_token")
        expires = data.get("expires_in")
        if (data.get("token_type") != "Bearer" or not isinstance(access, str) or not access
                or not access.isascii() or any(char.isspace() for char in access) or len(access) > 8192
                or type(expires) is not int or expires <= 0):
            raise LoginDenied("Invalid CoForge token response")
        subject = self.subject(data.get("id_token"), nonce, access)
        profile = self.profile(access, subject)
        target = GROUP_RETURN.fullmatch(return_to) if return_to else None
        # A document return must belong to this principal before issuing a
        # session. The portal and document endpoints still verify it on use.
        if target and target["documents"]:
            if (profile["workspace_id"] != target["space_ws"] or owns_documents is None
                    or not owns_documents(profile, target["space_id"])):
                raise LoginDenied("Personal library unavailable")
        secret = token_urlsafe(32)
        lifetime = min(expires, SESSION_SECONDS)
        self.retain(self.sessions, secret, monotonic() + lifetime, (access, subject))
        return set_cookie(SESSION_COOKIE, secret, lifetime), return_to

    def subject(self, token, nonce, access):
        signing = self.verifier
        try:
            if not isinstance(token, str) or len(token) > 8192:
                raise LoginDenied("Invalid CoForge ID token")
            header = signing.jwt.get_unverified_header(token)
            if header.get("typ") != "JWT" or header.get("alg") != "ES256" or not header.get("kid"):
                raise LoginDenied("Invalid CoForge ID token")
            key = signing.keys.get_signing_key_from_jwt(token).key
            payload = signing.jwt.decode(token, key, algorithms=["ES256"], issuer=signing.issuer,
                                         audience=signing.audience,
                                         options={"require": ["sub", "iat", "exp", "nonce", "at_hash"]})
        except signing.exceptions.PyJWKClientConnectionError:
            raise OSError("CoForge signing keys are unavailable") from None
        except (signing.exceptions.InvalidTokenError, signing.exceptions.PyJWKClientError, TypeError, OverflowError):
            raise LoginDenied("Invalid CoForge ID token") from None
        if (payload.get("aud") != signing.audience or payload.get("nonce") != nonce
                or payload.get("at_hash") != base64url(sha256(access.encode()).digest()[:16])
                or not isinstance(payload.get("sub"), str) or not payload["sub"]):
            raise LoginDenied("Invalid CoForge ID token")
        return payload["sub"]

    def profile(self, access, subject):
        claims = self.provider("/me", "Bearer " + access)
        if (claims.get("sub") != subject or claims.get("type") != "user"
                or not isinstance(claims.get("workspace_id"), str) or not claims["workspace_id"]
                or claims.get("workspace_role") not in ("owner", "admin", "member")):
            raise LoginDenied("CoForge identity scope is unavailable")
        return {key: claims[key] for key in ("sub", "workspace_id", "workspace_slug", "workspace_role", "name")
                if key in claims and isinstance(claims[key], str)}

    def current(self, cookie):
        key = cookie_value(cookie, SESSION_COOKIE)
        with self.lock:
            session = self.sessions.get(key)
        if session is None or session[0] <= monotonic():
            raise LoginDenied("Sign in with CoForge")
        try:
            return self.profile(*session[1])
        except LoginDenied:
            self.logout(cookie)
            raise

    def logout(self, cookie):
        key = cookie_value(cookie, SESSION_COOKIE)
        with self.lock:
            self.sessions.pop(key, None)
        return set_cookie(SESSION_COOKIE, "", 0)
