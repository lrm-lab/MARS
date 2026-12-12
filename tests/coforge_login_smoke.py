"""Exercise the human CoForge OIDC flow with a signed provider fixture."""
from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
from tempfile import TemporaryDirectory
from time import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import build_opener, Request
from uuid import uuid4
import json
import unittest

from coforge_identity_smoke import APP, ISSUER, FixtureKeys, jwt, ec
from scoped_smoke import exchange, scoped_server, url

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
        self.profile_status = None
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
            if self.profile_status is not None:
                raise HTTPError(request.full_url, self.profile_status, "temporarily unavailable", {}, None)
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

    def fetch(self, path, *, cookie="", method="GET", origin=None, data=None, workspace=None):
        headers = {"Cookie": cookie}
        if origin:
            headers["Origin"] = origin
        if data is not None:
            headers["Content-Type"] = "application/json"
        if workspace is not None:
            headers["X-MARS-Workspace"] = workspace
        request = Request(self.endpoint + path, headers=headers, method=method,
                          data=None if data is None else json.dumps(data).encode())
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

    def test_userinfo_timeout_and_rate_limiting_do_not_end_the_session(self):
        flow_cookie, callback = self.begin()
        _, headers, _ = self.fetch(callback, cookie=flow_cookie)
        session = headers["Set-Cookie"].split(";", 1)[0]
        listing = "/coforge/personal-spaces"
        self.assertEqual(self.fetch(listing, cookie=session, method="POST", origin=ORIGIN,
                                    data={"name": "Release notes"})[0], 200)
        for code in (408, 429):
            with self.subTest(code=code):
                self.provider.profile_status = code
                with self.assertLogs(level="ERROR"):
                    status, _, result = self.fetch(listing, cookie=session)
                    self.assertEqual(status, 503)
                    self.assertNotIn("items", result)
                self.provider.profile_status = None
                status, _, result = self.fetch(listing, cookie=session)
                self.assertEqual(status, 200)
                self.assertEqual([item["name"] for item in result["items"]], ["Release notes"])
        self.assertEqual(self.provider.token_requests, 1)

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

    def test_personal_profiles_and_connectors_are_bound_to_the_current_login(self):
        listing = "/coforge/personal-spaces"
        self.assertEqual(self.fetch(listing)[0], 401)
        flow_cookie, callback = self.begin()
        _, headers, _ = self.fetch(callback, cookie=flow_cookie)
        session = headers["Set-Cookie"].split(";", 1)[0]

        def post(path, data, origin=ORIGIN):
            return self.fetch(path, cookie=session, method="POST", origin=origin, data=data)

        self.assertEqual(post(listing, {"name": "Pi"}, "https://other.test")[0], 403)
        self.assertEqual(post(listing, {"name": "Pi", "owner": "other-human"})[0], 400)
        profiles = [post(listing, {"name": name}) for name in ("Pi", "Codex", "共享")]
        self.assertTrue(all(status == 200 for status, _, _ in profiles))
        first, second, shared = (item["space"] for _, _, item in profiles)
        self.assertEqual(len({first, second, shared}), 3)
        self.assertEqual(post(listing, {"name": "Pi"})[2]["space"], first)
        clients = listing + f"/{shared}/clients"
        pi = post(clients, {"name": "Pi", "role": "write"})[2]
        codex = post(clients, {"name": "Codex", "role": "read"})[2]
        self.assertNotEqual(pi["token"], codex["token"])
        self.assertEqual(exchange(self.endpoint, url(shared), pi["token"])[0], 200)
        self.assertEqual(exchange(self.endpoint, url(first), pi["token"])[0], 403)
        note = {"request_id": str(uuid4()), "title": "Shared preference", "body": "Work in small batches."}
        self.assertEqual(exchange(self.endpoint, url(shared), pi["token"], note)[0], 200)
        self.assertEqual(exchange(self.endpoint, url(shared), codex["token"], note)[0], 403)
        entries = listing + f"/{shared}/entries"
        self.assertEqual(self.fetch(entries + "?q=batches", cookie=session)[2]["items"][0]["title"],
                         "Shared preference")
        client_list = self.fetch(clients, cookie=session)[2]
        self.assertEqual({row["name"] for row in client_list["items"]}, {"Pi", "Codex"})
        self.assertNotIn("token", json.dumps(client_list))
        self.provider.override_profile = {"workspace_id": "workspace-b"}
        self.assertEqual(self.fetch(listing, cookie=session)[2], {"items": []})
        self.assertEqual(self.fetch(clients, cookie=session)[0], 404)
        self.assertEqual(self.fetch(entries, cookie=session)[0], 404)
        self.provider.override_claims = {"sub": "human-b"}
        self.provider.override_profile = {"sub": "human-b"}
        other_flow, other_callback = self.begin()
        _, other_headers, _ = self.fetch(other_callback, cookie=other_flow)
        other_session = other_headers["Set-Cookie"].split(";", 1)[0]
        self.assertEqual(self.fetch(listing, cookie=other_session)[2], {"items": []})
        self.assertEqual(self.fetch(entries, cookie=other_session)[0], 404)
        self.assertEqual(self.fetch(clients + "/" + codex["credential"], cookie=other_session,
                                    method="DELETE", origin=ORIGIN)[0], 404)
        self.provider.override_claims = {}
        self.provider.override_profile = {}
        status, _, _ = self.fetch(clients + "/" + pi["credential"], cookie=session,
                                  method="DELETE", origin=ORIGIN)
        self.assertEqual(status, 200)
        self.assertEqual(exchange(self.endpoint, url(shared), pi["token"])[0], 401)
        self.assertEqual(exchange(self.endpoint, url(shared), codex["token"])[0], 200)

    def test_workspace_precondition_rejects_writes_from_a_stale_tab(self):
        listing = "/coforge/personal-spaces"
        flow, callback = self.begin()
        _, headers, _ = self.fetch(callback, cookie=flow)
        session = headers["Set-Cookie"].split(";", 1)[0]
        data = {"name": "Release", "kind": "shared"}
        self.provider.override_profile = {"workspace_id": "workspace-b"}
        self.assertEqual(self.fetch(listing, cookie=session, workspace="workspace-a")[0], 412)
        self.assertEqual(self.fetch(listing, cookie=session, method="POST", origin=ORIGIN,
                                    data=data, workspace="workspace-a")[0], 412)
        self.assertEqual(self.fetch(listing, cookie=session, workspace="workspace-b")[2], {"items": []})
        self.assertEqual(self.fetch(listing, cookie=session, method="POST", origin=ORIGIN,
                                    data=data, workspace="workspace-b")[0], 200)

    def test_shared_workspace_grants_revoke_only_one_collaborators_connectors(self):
        listing = "/coforge/personal-spaces"

        def sign_in(subject):
            self.provider.override_profile = {"sub": subject}
            self.provider.override_claims = {"sub": subject}
            flow, callback = self.begin()
            _, headers, _ = self.fetch(callback, cookie=flow)
            return headers["Set-Cookie"].split(";", 1)[0]

        def request(session, path, method="GET", data=None):
            return self.fetch(path, cookie=session, origin=ORIGIN, method=method, data=data)

        first_session = sign_in("human-a")
        status, _, shared = request(first_session, listing, "POST", {"name": "Release", "kind": "shared"})
        self.assertEqual(status, 200)
        space = shared["space"]
        clients = listing + f"/{space}/clients"
        members = listing + f"/{space}/members"
        owner = request(first_session, clients, "POST", {"name": "Owner Pi", "role": "write"})[2]
        self.assertEqual(request(first_session, members, "POST",
                                 {"member": "human-b", "role": "write"})[0], 200)
        second_session = sign_in("human-b")
        self.assertEqual(request(second_session, listing)[2]["items"][0]["space"], space)
        guest = request(second_session, clients, "POST", {"name": "Guest Codex", "role": "write"})[2]
        guest_read = request(second_session, clients, "POST", {"name": "Guest reader", "role": "read"})[2]
        self.assertEqual(request(second_session, members, "POST",
                                 {"member": "human-c", "role": "read"})[0], 404)
        outsider = sign_in("human-c")
        self.assertEqual(request(outsider, listing)[2], {"items": []})
        self.assertEqual(request(outsider, clients)[0], 404)
        self.provider.override_profile = {"sub": "human-a"}
        self.assertEqual(request(first_session, members, "POST",
                                 {"member": "human-b", "role": "read"})[0], 200)
        self.assertEqual(exchange(self.endpoint, url(space), guest["token"])[0], 401)
        self.assertEqual(exchange(self.endpoint, url(space), guest_read["token"])[0], 200)
        self.assertEqual(request(first_session, members, "POST",
                                 {"member": "human-b", "role": None})[0], 200)
        self.assertEqual(exchange(self.endpoint, url(space), guest_read["token"])[0], 401)
        self.assertEqual(exchange(self.endpoint, url(space), owner["token"])[0], 200)
        self.provider.override_profile = {"sub": "human-b"}
        self.assertEqual(request(second_session, listing)[2], {"items": []})


if __name__ == "__main__":
    unittest.main()
