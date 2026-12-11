"""Exercise the human CoForge OIDC flow with a signed provider fixture."""
from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
from tempfile import TemporaryDirectory
from time import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import build_opener, Request
import json
import unittest

from coforge_identity_smoke import APP, ISSUER, FixtureKeys, jwt, ec
from scoped_smoke import scoped_server

from ledger.coforge_identity import CoForgeVerifier
from ledger.coforge_login import BrowserLogin, CALLBACK, LOGIN, LOGOUT, SESSION, NoRedirect, base64url
from ledger.scoped import SpaceCatalog

ORIGIN = "https://mars.test"


class ProviderFixture:
    def __init__(self, signing):
        self.signing = signing
        self.access = "fixture-user-bearer"
        self.redirect = None
        self.revoked = False
        self.override_claims = {}
        self.override_profile = {}
        self.token_requests = 0

    def open(self, request, timeout):
        path = urlsplit(request.full_url).path
        if path.endswith("/token"):
            self.token_requests += 1
            config = self.redirect
            form = parse_qs(request.data.decode())
            assert len(set(form) - {"grant_type", "code", "code_verifier", "redirect_uri"}) == 0
            assert form["grant_type"] == ["authorization_code"]
            assert form["redirect_uri"] == [ORIGIN + CALLBACK]
            assert form["code"] == ["fixture-code"]
            calculated = base64url(sha256(form["code_verifier"][0].encode()).digest())
            assert config["code_challenge"] == [calculated]
            assert request.get_header("Authorization").startswith("Basic ")
            now = int(time())
            claims = {"iss": ISSUER, "sub": "human-a", "aud": APP, "iat": now - 1, "exp": now + 3599,
                      "nonce": config["nonce"][0], "at_hash": base64url(sha256(self.access.encode()).digest()[:16]),
                      **self.override_claims}
            body = {"token_type": "Bearer", "access_token": self.access, "expires_in": 3600,
                    "id_token": jwt.encode(claims, self.signing, algorithm="ES256",
                                           headers={"typ": "JWT", "kid": "fixture"})}
        else:
            assert path.endswith("/me")
            assert request.get_header("Authorization") == "Bearer " + self.access
            if self.revoked:
                raise HTTPError(request.full_url, 401, "revoked", {}, None)
            body = {"sub": "human-a", "type": "user", "workspace_id": "workspace-a",
                    "workspace_role": "owner", "name": "Example", **self.override_profile}
        return BytesIO(json.dumps(body).encode())


class BrowserLoginSmoke(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        root = resources.enter_context(TemporaryDirectory())
        signing = ec.generate_private_key(ec.SECP256R1())
        self.provider = ProviderFixture(signing)
        verifier = CoForgeVerifier(ISSUER, APP, keys=FixtureKeys(signing.public_key()))
        login = BrowserLogin(ORIGIN, verifier, "fixture-app-secret", opener=self.provider)
        self.endpoint = resources.enter_context(scoped_server(SpaceCatalog(root), browser_login=login))
        self.opener = build_opener(NoRedirect())

    def fetch(self, path, *, cookie="", method="GET", origin=None):
        headers = {"Cookie": cookie}
        if origin:
            headers["Origin"] = origin
        request = Request(self.endpoint + path, headers=headers, method=method)
        try:
            response = self.opener.open(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.code, response.headers, json.load(response)

    def begin(self):
        status, headers, body = self.fetch(LOGIN)
        self.assertEqual(status, 302)
        self.assertEqual(body, {})
        self.assertEqual(urlsplit(headers["Location"]).hostname, "coforge.test")
        auth = parse_qs(urlsplit(headers["Location"]).query)
        self.assertEqual(auth["scope"], ["openid profile identity"])
        self.assertEqual(auth["code_challenge_method"], ["S256"])
        self.assertNotIn("code_verifier", auth)
        self.assertNotIn("client_secret", auth)
        self.provider.redirect = auth
        flow_cookie = headers["Set-Cookie"]
        self.assertIn("Secure; HttpOnly; SameSite=Lax", flow_cookie)
        callback = CALLBACK + "?" + urlencode({"state": auth["state"][0], "code": "fixture-code"})
        return flow_cookie.split(";", 1)[0], callback

    def test_coforge_sign_in_and_recheck_live_workspace_grant(self):
        flow_cookie, callback = self.begin()
        self.assertEqual(self.fetch(callback)[0], 401)
        self.assertEqual(self.provider.token_requests, 0)
        status, headers, _ = self.fetch(callback, cookie=flow_cookie)
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/")
        self.assertEqual(self.fetch(callback, cookie=flow_cookie)[0], 401)
        self.assertEqual(self.provider.token_requests, 1)
        session = headers["Set-Cookie"].split(";", 1)[0]
        self.assertNotIn(self.provider.access, session)
        status, _, data = self.fetch(SESSION, cookie=session)
        self.assertEqual(status, 200)
        self.assertEqual(data["user"]["sub"], "human-a")
        self.assertEqual(data["user"]["workspace_id"], "workspace-a")
        self.assertEqual(self.fetch(LOGOUT, cookie=session, method="POST", origin="https://other.test")[0], 403)
        self.provider.revoked = True
        self.assertEqual(self.fetch(SESSION, cookie=session)[0], 401)
        self.provider.revoked = False
        self.assertEqual(self.fetch(SESSION, cookie=session)[0], 401)

    def test_nonce_access_hash_and_userinfo_subject_are_required(self):
        for claim in ({"nonce": "wrong"}, {"at_hash": "wrong"}, {"aud": "other-app"}):
            self.provider.override_claims = claim
            flow_cookie, callback = self.begin()
            self.assertEqual(self.fetch(callback, cookie=flow_cookie)[0], 401)
        self.provider.override_claims = {}
        self.provider.override_profile = {"sub": "another-user"}
        flow_cookie, callback = self.begin()
        self.assertEqual(self.fetch(callback, cookie=flow_cookie)[0], 401)

    def test_same_origin_logout_ends_session(self):
        flow_cookie, callback = self.begin()
        _, headers, _ = self.fetch(callback, cookie=flow_cookie)
        session = headers["Set-Cookie"].split(";", 1)[0]
        status, headers, data = self.fetch(LOGOUT, cookie=session, method="POST", origin=ORIGIN)
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True})
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertEqual(self.fetch(SESSION, cookie=session)[0], 401)

    def test_hosted_portal_serves_its_own_login_entrypoint(self):
        with self.opener.open(self.endpoint + "/", timeout=5) as response:
            self.assertEqual(response.headers.get_content_type(), "text/html")
            self.assertIn("使用 CoForge 登录", response.read().decode())
        with self.opener.open(self.endpoint + "/coforge/portal.js", timeout=5) as response:
            self.assertEqual(response.headers.get_content_type(), "application/javascript")


if __name__ == "__main__":
    unittest.main()
