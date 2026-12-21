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

from ledger.coforge_app import APP_PREFIX, manifest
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
        self.login = login
        self.catalog = SpaceCatalog(root, coforge=verifier)
        self.endpoint = resources.enter_context(scoped_server(self.catalog, manifest(ORIGIN), browser_login=login))
        self.opener = build_opener(NoRedirect())

    def fetch(self, path, *, cookie="", method="GET", origin=None, data=None, workspace=None, member=None):
        headers = {"Cookie": cookie}
        if origin:
            headers["Origin"] = origin
        if data is not None:
            headers["Content-Type"] = "application/json"
        if workspace is not None:
            headers["X-MARS-Workspace"] = workspace
        if member is not None:
            headers["X-MARS-Member"] = member
        request = Request(self.endpoint + path, headers=headers, method=method,
                          data=None if data is None else json.dumps(data).encode())
        try:
            response = self.opener.open(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.code, response.headers, json.load(response)

    def begin(self, path=LOGIN):
        status, headers, body = self.fetch(path)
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

    def test_hosted_container_returns_to_portal_after_sign_in(self):
        from deploy.hosted import HostedHandler
        with scoped_server(self.catalog, manifest(ORIGIN), browser_login=self.login, handler=HostedHandler) as endpoint:
            self.endpoint = endpoint
            status, headers, _ = self.fetch("/")
            self.assertEqual((status, headers["Location"]), (302, "/app/"))
            flow, callback = self.begin()
            self.assertNotIn("workspace_hint", self.provider.redirect)
            self.assertNotIn("prompt", self.provider.redirect)
            status, headers, _ = self.fetch(callback, cookie=flow)
            self.assertEqual((status, headers["Location"]), (303, "/app/"))
            cookie = headers["Set-Cookie"].split(";", 1)[0]
            self.assertEqual(self.fetch(SESSION, cookie=cookie)[2]["user"]["sub"], "human-a")
            self.assertEqual(self.fetch("/coforge/portal.js")[0], 404)

    def test_personal_library_return_requires_current_owner(self):
        from deploy.hosted import HostedHandler
        from ledger.browser_spaces import BrowserSpaces
        ws = str(uuid4())
        owner = BrowserSpaces(self.catalog, ISSUER, dict(workspace_id=ws, sub="human-a"))
        mine = owner.create(dict(name="Mine"))["space"]
        shared = owner.create(dict(name="Group", kind="shared"))["space"]
        other = BrowserSpaces(self.catalog, ISSUER, dict(workspace_id=ws, sub="human-b"))
        foreign = other.create(dict(name="Other"))["space"]
        self.provider.override_profile["workspace_id"] = ws
        target = f"/app/#/w/{ws}/{mine}/documents"
        with scoped_server(self.catalog, manifest(ORIGIN), browser_login=self.login, handler=HostedHandler) as endpoint:
            self.endpoint = endpoint
            for field in ("return_to", "retry_to"):
                for bad in ("//elsewhere.test" + target, target + "/", target + "?",
                            target + "?q=x", target + "?entry=" + mine + "&revision=1",
                            target + "#nested", target + "%2F", target.replace(mine, "bad")):
                    code, headers, _ = self.fetch(LOGIN + "?" + urlencode({field: bad}))
                    self.assertEqual(code, 400)
                    self.assertNotIn("Location", headers)
                    self.assertNotIn("Set-Cookie", headers)
                for wrong in (target.replace(ws, str(uuid4())), target.replace(mine, shared),
                              target.replace(mine, foreign), target.replace(mine, str(uuid4()))):
                    cookie, callback = self.begin(LOGIN + "?" + urlencode({field: wrong}))
                    code, headers, _ = self.fetch(callback, cookie=cookie)
                    self.assertEqual(code, 401)
                    self.assertNotIn("Location", headers)
                    self.assertNotIn("Set-Cookie", headers)
                    self.assertFalse(self.login.sessions)
                cookie, callback = self.begin(LOGIN + "?" + urlencode({field: target}))
                self.assertEqual(self.provider.redirect["workspace_hint"], [ws])
                self.assertNotIn(mine, str(self.provider.redirect))
                self.assertEqual(self.provider.redirect.get("prompt"),
                                 ["select_account"] if field == "retry_to" else None)
                self.assertEqual(self.fetch(callback + "&return_to=x", cookie=cookie)[0], 401)
                code, headers, _ = self.fetch(callback, cookie=cookie)
                self.assertEqual((code, headers["Location"]), (303, target))
                self.assertEqual(self.fetch(callback, cookie=cookie)[0], 401)
                session = headers["Set-Cookie"].split(";", 1)[0]
                self.assertEqual(self.fetch(SESSION, cookie=session)[2]["user"]["workspace_id"], ws)
                self.assertEqual(self.fetch(LOGOUT, cookie=session, origin=ORIGIN, method="POST")[0], 200)
                self.assertFalse(self.login.sessions)

    def test_hosted_login_binds_only_group_routes_to_one_flow(self):
        from deploy.hosted import HostedHandler
        workspace, group = str(uuid4()), str(uuid4())
        prefix = f"/app/#/w/{workspace}/{group}/"
        targets = [prefix + page for page in ("memory", "access", "clients", "graph", "overview", "timeline", "library")]
        targets.extend(prefix + page + f"?entry={uuid4()}&revision=42"
                       for page in ("memory", "graph", "timeline", "library"))
        targets.append(f"/app/#/join/{workspace}/{group}")
        with scoped_server(self.catalog, manifest(ORIGIN), browser_login=self.login, handler=HostedHandler) as endpoint:
            self.endpoint = endpoint
            for target in targets:
                flow, callback = self.begin(LOGIN + "?" + urlencode({"return_to": target}))
                auth = self.provider.redirect
                self.assertEqual(auth["redirect_uri"], [ORIGIN + CALLBACK])
                self.assertEqual(set(auth), {"client_id", "redirect_uri", "response_type", "scope", "state",
                                             "nonce", "code_challenge_method", "code_challenge", "workspace_hint"})
                self.assertEqual(auth["workspace_hint"], [workspace])
                self.assertNotIn(group, str(auth))
                status, headers, _ = self.fetch(callback, cookie=flow)
                self.assertEqual((status, headers["Location"]), (303, target))
                self.assertEqual(self.fetch(callback, cookie=flow)[0], 401)

    def test_group_retry_requests_account_selection_without_binding_identity(self):
        from deploy.hosted import HostedHandler
        workspace, group = str(uuid4()), str(uuid4())
        target = f"/app/#/w/{workspace}/{group}/graph"
        query = urlencode({"retry_to": target})
        with scoped_server(self.catalog, manifest(ORIGIN), browser_login=self.login, handler=HostedHandler) as endpoint:
            self.endpoint = endpoint
            for invalid in ("retry_to=", "retry_to=/app/", query + "&" + query,
                            query + "&" + urlencode({"return_to": target}),
                            query + "&prompt=none", query + "&workspace_hint=" + workspace):
                self.assertEqual(self.fetch(LOGIN + "?" + invalid)[0], 400)
            self.assertFalse(self.login.flows)
            prefix = f"/app/#/w/{workspace}/{group}/"
            pair = f"?entry={uuid4()}&revision="
            for bad in ("unknown", "overview/extra", "overview?x", "Overview", "access"+pair+"1",
                        "overview"+pair+"1", "clients"+pair+"1", "memory?revision=2", "graph?entry=bad&revision=1",
                        "graph?entry="+group, "library"+pair+"01", "timeline"+pair+"0", "graph"+pair+"-1",
                        "memory"+pair+"9007199254740992", "graph"+pair+"1&revision=1",
                        "timeline"+pair+"1&body=x", "library"+pair+"1#x", "graph"+pair+"1/extra"):
                for name in ("return_to", "retry_to"):
                    self.assertEqual(self.fetch(LOGIN + "?" + urlencode({name: prefix + bad}))[0], 400)
            targets = [prefix + page for page in ("memory", "access", "clients", "graph", "overview", "timeline", "library")]
            targets.extend(prefix + page + f"?entry={uuid4()}&revision=42"
                           for page in ("memory", "graph", "timeline", "library"))
            for target in targets + [f"/app/#/join/{workspace}/{group}"]:
                query = urlencode({"retry_to": target})
                flow, callback = self.begin(LOGIN + "?" + query)
                auth = self.provider.redirect
                self.assertEqual(auth["workspace_hint"], [workspace])
                self.assertEqual(auth["prompt"], ["select_account"])
                self.assertNotIn(group, str(auth))
                self.assertEqual(self.fetch(callback + "&" + query, cookie=flow)[0], 401)
                status, headers, _ = self.fetch(callback, cookie=flow)
                self.assertEqual((status, headers["Location"]), (303, target))
                cookie = headers["Set-Cookie"].split(";", 1)[0]
                self.assertEqual(self.fetch(SESSION, cookie=cookie)[2]["user"]["workspace_id"], "workspace-a")
                self.assertEqual(self.fetch(callback, cookie=flow)[0], 401)

    def test_hosted_login_rejects_bad_routes_and_callback_substitution(self):
        from deploy.hosted import HostedHandler
        prefix = f"/app/#/w/{uuid4()}/{uuid4()}/"
        target = prefix + "memory"
        query = urlencode({"return_to": target})
        self.assertEqual(self.fetch(LOGIN + "?" + query)[0], 404)  # No /app/ on classic server.
        with scoped_server(self.catalog, manifest(ORIGIN), browser_login=self.login, handler=HostedHandler) as endpoint:
            self.endpoint = endpoint
            for bad in ("", ORIGIN + target, "//other.test", "/app/#device=example", "/app/#/join/bad/id",
                        prefix + "..", prefix + "other", target + "?x", target + "#x", target + "\\",
                        target + "%2F", target + "\r\n"):
                status, headers, _ = self.fetch(LOGIN + "?" + urlencode({"return_to": bad}))
                self.assertEqual(status, 400, bad)
                self.assertNotIn("Location", headers)
                self.assertNotIn("Set-Cookie", headers)
            for extra in ("&" + query, "&workspace=x", "&return_to="):
                self.assertEqual(self.fetch(LOGIN + "?" + query + extra)[0], 400)
            self.assertFalse(self.login.flows)
            flow, callback = self.begin(LOGIN + "?" + query)
            for suffix in ("&state=", "&code=", "&error=access_denied",
                           "&" + urlencode({"return_to": prefix + "graph"})):
                self.assertEqual(self.fetch(callback + suffix, cookie=flow)[0], 401)
            self.assertEqual(self.fetch(callback, cookie=flow.replace("=", "=x"))[0], 401)
            state = self.provider.redirect["state"][0]
            self.assertEqual(self.fetch(callback.replace(state, state[::-1]), cookie=flow)[0], 401)
            self.login.flows[state] = (0, self.login.flows[state][1])
            self.assertEqual(self.fetch(callback, cookie=flow)[0], 401)
            self.assertEqual(self.provider.token_requests, 0)
            self.assertFalse(self.login.sessions)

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

    def test_default_first_login_serializes_and_keeps_account_boundaries(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from ledger.browser_spaces import BrowserSpaces

        self.catalog.personal_defaults = True
        ask = self.browser("first")
        gate = Barrier(5, timeout=5)

        def load(_):
            gate.wait()
            return ask()

        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(load, range(5)))
        self.assertTrue(all(result == ask() for result in results))
        home = results[0]
        self.assertFalse(home["needs_default"])
        self.assertEqual(len(home["items"]), 1)
        space = home["default_space"]
        self.assertEqual(home["items"], [dict(space=space, name="个人空间", kind="user",
                                             owner=True, role="write", is_default=True)])
        self.assertEqual(ask(f"/{space}/clients"), {"items": []})
        ask("", dict(name="Another"))
        self.assertEqual(self.browser("first")()["default_space"], space)
        other = self.browser("second")
        self.assertNotEqual(other()["default_space"], space)
        other(f"/{space}/default", {"revision": home["default_revision"]}, expected=404)
        for issuer, work in [(ISSUER, "workspace-b"), ("https://other.test/oidc", "workspace-a")]:
            viewer = BrowserSpaces(self.catalog, issuer, dict(workspace_id=work, sub="first"))
            self.assertNotEqual(viewer.personal_home()["default_space"], space)

    def test_default_existing_and_explicit_multiple_choice(self):
        single = self.browser("one")
        old = single("", {"name": "Old"})["space"]
        self.catalog.personal_defaults = True
        self.assertEqual(single()["default_space"], old)
        multi = self.browser("multi")
        group = multi("", {"name": "个人空间", "kind": "shared"})["space"]
        a, b = [multi("", {"name": name})["space"] for name in ("A", "B")]
        pending = multi()
        self.assertTrue(pending["needs_default"])
        self.assertIsNone(pending["default_space"])
        self.assertFalse(any("is_default" in item for item in pending["items"]))
        rev = dict(revision=pending["default_revision"])
        multi(f"/{group}/default", rev, expected=404)
        multi(f"/{a}/default", rev, member="other", expected=412)
        multi("", dict(name="C"))
        multi(f"/{a}/default", rev, expected=409)
        rev = dict(revision=multi()["default_revision"])
        selected = multi(f"/{b}/default", rev)
        self.assertEqual(selected, multi())
        self.assertEqual(selected["items"][0]["space"], b)
        multi(f"/{a}/default", rev, expected=409)
        self.assertEqual(multi()["default_space"], b)
        group_only = self.browser("group-only")
        group_only("", {"name": "个人空间", "kind": "shared"})
        self.assertEqual(group_only()["items"][0]["name"], "个人空间 2")

    def browser(self, subject):
        self.provider.override_claims = self.provider.override_profile = {"sub": subject}
        flow, callback = self.begin()
        status, headers, _ = self.fetch(callback, cookie=flow)
        self.assertEqual(status, 303)
        session = headers["Set-Cookie"].split(";", 1)[0]

        def request(path="", data=None, *, expected=200, member=subject, method=None):
            self.provider.override_profile = {"sub": subject}
            status, _, result = self.fetch("/coforge/personal-spaces" + path, cookie=session,
                                           origin=ORIGIN, method=method or ("GET" if data is None else "POST"),
                                           data=data, workspace="workspace-a", member=member)
            self.assertIn(status, expected if isinstance(expected, tuple) else (expected,), result.get("error"))
            return result

        return request

    def private_note(self, browser):
        source = browser("", {"name": "Pi"})["space"]
        client = browser(f"/{source}/clients", {"name": "Pi", "role": "write"})
        status, note = exchange(self.endpoint, url(source), client["token"],
                                {"request_id": str(uuid4()), "title": "Private title", "body": "Private original"})
        self.assertEqual(status, 200)
        return source, note["id"]

    def app_token(self, member, workspace="workspace-a"):
        now = int(time())
        claims = {"iss": ISSUER, "aud": APP, "sub": member, "client_id": APP, "type": "agent",
                  "workspace_id": workspace, "iat": now - 1, "exp": now + 299}
        return jwt.encode(claims, self.provider.signing, algorithm="ES256",
                          headers={"typ": "at+jwt", "kid": "fixture"})

    def test_personal_overview_scope_and_paging(self):
        from ledger.scoped import save_memory
        owner, other = self.browser("owner"), self.browser("other")
        space = owner("", {"name": "Synthetic"})["space"]
        path = f"/{space}/personal-overview"
        empty = owner(path)
        self.assertEqual(empty, dict(space=space, counts=dict(memories=0, topics=None, threads=None, library=0),
                                     items=[], sources=[], next_offset=None))
        store = self.catalog.store(space)
        sources = [""] * 9 + ["coforge-dm", "dm-product-"+"a"*25, "dm-development-"+"b"*25, "unknown"]
        for index, source in enumerate(sources):
            save_memory(store, dict(title=f"Item {index}", body="Not in summary", request_id=str(uuid4()),
                                    pinned=index < 8), source=source)
        original = owner(f"/{space}/entries?limit=20")["items"]
        first, second = owner(path), owner(path+"?offset=8")
        self.assertEqual((first["next_offset"], second["next_offset"]), (8, None))
        rows = first["items"]+second["items"]
        self.assertEqual([r["id"] for r in rows], [r["id"] for r in original])
        self.assertTrue(all(r["pinned"] for r in first["items"]))
        self.assertFalse(owner(path+"?order=recent")["items"][0]["pinned"])
        self.assertEqual(first["counts"]["memories"], 13)
        self.assertEqual({s["source"]:s["count"] for s in first["sources"]},
                         {"personal":9, "product":1, "development":1, "coforge-dm":1, "other":1})
        for source in first["sources"]:
            query = path+"?source="+source["source"]
            data = owner(query)
            self.assertEqual(data["counts"], first["counts"])
            self.assertEqual(data["sources"], first["sources"])
            matches = data["items"]
            if data["next_offset"]:
                matches += owner(query+"&offset=8")["items"]
            self.assertEqual(matches, [r for r in rows if r["source"] == source["source"]])
        for row in rows:
            self.assertEqual(set(row), {"id","title","updated_at","source","version","pinned"})
            self.assertEqual(row["version"], owner(f"/{space}/entries/"+row["id"])["version"])
        self.assertNotIn("dm-product-", json.dumps(rows))
        self.assertEqual(other(path, expected=404), other(f"/{uuid4()}/personal-overview", expected=404))
        self.assertEqual(owner(f"/{owner('', dict(name='Other'))['space']}/personal-overview")["items"], [])
        group = owner("", dict(name="Group", kind="shared"))["space"]
        owner(f"/{group}/personal-overview", expected=404)
        owner(path, member=None, expected=412)
        owner(path, member="stale", expected=412)
        owner(path+"/"+str(uuid4()), expected=404)
        owner(path, {}, expected=404)
        for invalid in ("offset=-1","source=","source=raw","order=x","offset=0&offset=1","limit=1000"):
            owner(path+"?"+invalid, expected=400)

    def test_only_owner_browser_search_has_current_versions(self):
        self.catalog.personal_accounts = {("workspace-a", "owner")}
        owner = self.browser("owner")
        space = owner("", {"name": "Private"})["space"]
        client = owner(f"/{space}/clients", {"name": "Pi", "role": "read"})
        path = f"/{space}/entries"
        query = "?q=Atlas&limit=10"
        for i in range(10):
            key = owner(path, dict(title=f"Atlas {i}", body="Original", request_id=str(uuid4())))["id"]
        for expected in (1, 2):
            rows = owner(path + query)["items"]
            self.assertEqual(len(rows), 10)
            hit, = [r for r in rows if r["id"] == key]
            self.assertEqual(hit["version"], expected)
            self.assertEqual(hit["version"], owner(path + "/" + key)["version"])
            status, result = exchange(self.endpoint, url(space, query), client["token"])
            self.assertEqual(status, 200)
            self.assertEqual(result["items"], [{k: v for k, v in row.items() if k != "version"} for row in rows])
            if expected == 1:
                owner(path + "/" + key, dict(action="correct", title="Atlas new", body="Edited",
                                              expected_version=1, reason="edit"))
        owner(path + "/" + key, dict(action="withdraw", expected_version=2, reason="remove"))
        self.assertNotIn(key, {row["id"] for row in owner(path + query)["items"]})
        owner(path + "/" + key, expected=404)
        owner(path + query, member="other", expected=412)
        self.browser("other")(path + query, expected=404)

    def test_personal_overview_current_revision(self):
        self.catalog.personal_accounts = {("workspace-a","owner")}
        owner = self.browser("owner")
        space = owner("", {"name":"Private"})["space"]
        path = f"/{space}/personal-overview"
        entries = f"/{space}/entries"
        key = owner(entries, dict(title="Old", body="Original", request_id=str(uuid4())))["id"]
        owner(entries+"/"+key, dict(action="correct", title="New", body="Edited", expected_version=1, reason="edit"))
        data = owner(path)
        self.assertEqual(data["counts"]["memories"], 1)
        item, = data["items"]
        self.assertEqual((item["id"], item["title"], item["version"]), (key,"New",2))
        owner(entries+"/"+key, dict(action="withdraw", expected_version=2, reason="remove"))
        self.assertEqual(owner(path)["counts"]["memories"], 0)
        self.assertEqual(owner(path)["sources"], [])

    def test_personal_overview_owner_removed_during_final_login(self):
        from contextlib import closing
        from unittest.mock import patch
        owner = self.browser("owner")
        space, _ = self.private_note(owner)
        path = f"/{space}/personal-overview"
        self.assertEqual(owner(path)["counts"]["memories"], 1)
        current = self.login.current
        calls = 0

        def remove_before_return(cookie):
            nonlocal calls
            profile = current(cookie)
            calls += 1
            if calls == 2:
                with closing(self.catalog.connect()) as db, db:
                    db.execute("DELETE FROM browser_personal_spaces WHERE space=?", (space,))
            return profile

        with patch.object(self.login, "current", remove_before_return):
            denied = owner(path, expected=404)
        self.assertEqual(calls, 2)
        self.assertEqual(denied, owner(f"/{uuid4()}/personal-overview", expected=404))
        self.assertNotIn("items", denied)
        self.assertNotIn("counts", denied)
        self.assertEqual(owner(path, expected=404), denied)

    def test_personal_overview_withdraw_during_final_login(self):
        from unittest.mock import patch
        self.catalog.personal_accounts = {("workspace-a", "owner")}
        owner = self.browser("owner")
        space = owner("", {"name": "Private"})["space"]
        entries = f"/{space}/entries"
        key = owner(entries, dict(title="Removed title", body="Fixture", request_id=str(uuid4())))["id"]
        path = f"/{space}/personal-overview"
        current = self.login.current
        calls = 0

        def withdraw_before_return(cookie):
            nonlocal calls
            profile = current(cookie)
            calls += 1
            if calls == 2:
                owner(entries+"/"+key, dict(action="withdraw", expected_version=1, reason="test"))
            return profile

        with patch.object(self.login, "current", withdraw_before_return):
            denied = owner(path, expected=409)
        self.assertNotIn("Removed title", str(denied))
        self.assertNotIn("items", denied)
        self.assertEqual(owner(path)["counts"]["memories"], 0)

    def test_personal_overview_recheck(self):
        from ledger import personal_overview
        from ledger.scoped import save_memory
        from unittest.mock import patch
        owner = self.browser("owner")
        space = owner("", {"name":"Private"})["space"]
        path = f"/{space}/personal-overview"
        original = personal_overview.snapshot
        def changed(*args):
            data = original(*args)
            save_memory(args[0], dict(title="Late", body="Synthetic", request_id=str(uuid4())))
            return data
        with patch.object(personal_overview, "snapshot", changed):
            owner(path, expected=409)
        def switched(*args):
            self.provider.override_profile = dict(sub="owner", workspace_id="workspace-b")
            return original(*args)
        with patch.object(personal_overview, "snapshot", switched):
            owner(path, expected=412)
        def revoked(*args):
            self.provider.revoked = True
            return original(*args)
        with patch.object(personal_overview, "snapshot", revoked):
            owner(path, expected=401)
        self.provider.revoked = False
        owner(path, expected=401)

    def test_owner_facts_pagination_and_isolation(self):
        owner = self.browser("writer")
        self.catalog.personal_accounts = {("workspace-a","writer")}
        def note(name,value):
            space = owner("",dict(name=name))["space"]
            body = "\n".join(f"North | field{i} = {value}" for i in range(13))
            path = f"/{space}/entries"
            key = owner(path,dict(request_id=str(uuid4()),title="Shared title",body=body))["id"]
            return path+"/"+key+"?review"
        path = note("First","A")
        note("Second","Excluded")
        request = dict(action="timeline",head=1,axis="recorded",offset=0,until="")
        first, second = owner(path,request), owner(path,dict(request,offset=12))
        self.assertEqual((first["total"],len(first["items"]),len(second["items"])),(13,12,1))
        self.assertEqual(len({f["id"] for f in first["items"]+second["items"]}),13)
        self.assertNotIn("Excluded",json.dumps([first,second]))

    def test_owner_restore_private_history(self):
        owner, reader = self.browser("owner"), self.browser("reader")
        self.catalog.personal_accounts = {("workspace-a","owner"), ("workspace-a","reader")}
        space = owner("", dict(name="Private"))["space"]
        group = owner("", dict(name="Public", kind="shared"))["space"]
        owner(f"/{group}/members", dict(member="reader",role="read"))
        path = f"/{space}/entries"
        note = owner(path, dict(title="Original",body="Atlas | owner = Alice",request_id=str(uuid4())))["id"]
        route = path+"/"+note
        owner(route, dict(action="correct", reason="Update", expected_version=1, title="Second", body="张"*30000))
        review = route+"?review"
        compare = dict(action="compare", head=2, version=1)
        before = owner(review, compare)
        self.assertEqual(before["previous"]["title"], "Original")
        self.assertEqual(len(before["current"]["body"]), 30000)
        self.assertEqual(owner(route)["version"],2)
        restore = dict(compare, action="restore",confirmation=before["confirmation"])
        for other in (reader, owner):
            other(f"/{group}/entries/{note}?review", compare, expected=404)
        reader(review, compare, expected=404)
        owner(review, compare, member=None, expected=412)
        owner(review, compare, member="reader", expected=412)
        owner(review, dict(restore,body="Tamper"), expected=400)
        owner(review, dict(restore,confirmation="changed"), expected=409)
        self.catalog.personal_accounts = set()
        owner(review, restore, expected=404)
        self.catalog.personal_accounts = {("workspace-a","owner")}
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(2) as pool:
            attempts = list(pool.map(lambda _: owner(review, restore, expected=(200,409)), range(2)))
        self.assertEqual([a["version"] for a in attempts if "version" in a], [3])
        self.assertEqual(owner(route)["body"], "Atlas | owner = Alice")
        owner(review, restore, expected=409)
        self.assertEqual(owner(review,dict(compare,head=3,version=2))["previous"], dict(
            before["current"], recorded_until=owner(route)["updated_at"]))
        owner(route, dict(action="withdraw", reason="Remove", expected_version=3))
        owner(review, dict(compare,head=4), expected=404)

    def test_owner_recorded_replay_and_conflict(self):
        from unittest.mock import patch
        owner = self.browser("writer")
        self.catalog.personal_accounts = {("workspace-a","writer")}
        space = owner("", dict(name="Private"))["space"]
        path = f"/{space}/entries"
        def moment(day):
            return f"2022-01-{day:02}T08:00:00.000000+00:00"
        def save(day,name):
            with patch("ledger.store.now",return_value=moment(day)):
                return owner(path,dict(title=name,body="Atlas | owner = "+name,request_id=str(uuid4())))["id"]
        first = save(2,"Ada")
        second = save(4,"Ben")
        route = path+"/"+first
        with patch("ledger.store.now",return_value=moment(6)):
            owner(route,dict(action="correct",body="Atlas | owner = Carol",reason="Update",expected_version=1))
        review = route+"?review"
        timeline = dict(action="timeline",head=2,axis="recorded",until="",offset=0)
        def facts(day):
            return owner(review,dict(timeline,until=moment(day)))
        self.assertEqual(facts(1)["items"],[])
        self.assertEqual(facts(2)["items"][0]["values"],["Ada"])
        self.assertEqual(facts(4)["selected"]["version"],1)
        self.assertEqual(set(facts(4)["items"][0]["values"]),{"Ada","Ben"})
        self.assertEqual(facts(6)["selected"]["version"],2)
        self.assertEqual(set(facts(6)["items"][0]["values"]),{"Carol","Ben"})
        owner(review, dict(timeline,until="2022-01-04"), expected=400)
        owner(review, dict(timeline,axis="bad"), expected=400)
        self.assertEqual(owner(review,dict(timeline,axis="event",until=moment(2)))["items"],[])
        def choose(resolution):
            pair = owner(review,timeline)["items"][0]["conflicts"][0]
            args = dict(action="preview",head=2,conflict=pair["id"],revision=pair["revision"],resolution=resolution)
            result = owner(review,args)
            return dict(args,action="resolve",confirmation=result["confirmation"])
        apply = choose("newer_current")
        self.assertTrue(owner(review,timeline)["items"][0]["disputed"])
        owner(review,dict(apply,resolution="older_current"),expected=409)
        owner(review,apply)
        self.assertEqual(owner(review,timeline)["items"][0]["values"],["Carol"])
        owner(review,apply,expected=409)
        self.assertTrue(facts(6)["items"][0]["disputed"])
        owner(review,choose("open"))
        self.assertTrue(owner(review,timeline)["items"][0]["disputed"])
        earlier = choose("older_current")
        owner(review, earlier)
        self.assertEqual(owner(review,timeline)["items"][0]["values"],["Ben"])
        owner(review,choose("open"))
        owner(review,earlier,expected=409)
        owner(review,choose("separate_contexts"))
        self.assertFalse(owner(review,timeline)["items"][0]["disputed"])
        self.assertEqual(set(owner(review,timeline)["items"][0]["values"]),{"Carol","Ben"})
        owner(review,choose("open"))
        stale = choose("separate_contexts")
        owner(path+"/"+second,dict(action="withdraw",reason="Remove",expected_version=1))
        owner(review,stale,expected=409)
        self.assertNotIn("Ben", json.dumps(facts(4)))

    def test_overview_only_current_group_publications(self):
        from unittest.mock import patch
        from ledger import hosted_graph
        owner, reader = self.browser("publisher"), self.browser("reader")
        source, key = self.private_note(owner)
        group, other = [owner("", dict(kind="shared", name=n))["space"] for n in ("Blue", "Red")]
        members, url = f"/{group}/members", f"/{group}/overview"
        owner(members, dict(member="reader", role="read"))
        reader(url, member=None, expected=412)
        reader(url, member="wrong", expected=412)
        reader(url + "?include_history=1", expected=404)
        reader(f"/{other}/overview", expected=404)
        owner(f"/{source}/overview", expected=404)
        self.assertEqual(reader(url), dict(space=group, items=[], total=0, graph="disabled",
                                           source="mars-publication", entities=None, edges=None))
        route = f"/{source}/publications/{key}"

        def publish(payload):
            preview = owner(route, payload)
            return owner(route, dict(payload, confirmation=preview["confirmation"]))

        draft = dict(target=group, title="Public", body="A -> mentions -> B\nPlain text")
        entry = publish(draft)["entry"]
        disabled = reader(url)
        self.assertEqual(disabled["items"], [dict(id=entry, revision=1, title="Public")])
        self.assertIsNone(disabled["entities"])
        self.catalog.graph_groups = {group}
        result = reader(url)
        self.assertEqual(result["total"], 1)
        self.assertEqual(len(result["edges"]), 3)
        self.assertEqual(len(result["entities"]), 2)
        self.assertEqual(result["items"][0]["effective_at"],
                         reader(f"/{group}/graph?axis=recorded")["sources"][0]["effective_at"])
        for forbidden in (key, source, "Plain text", "Private original", "Private title", "binding", "body"):
            self.assertNotIn(forbidden, json.dumps(result))
        correct = dict(draft, action="correct", entry=entry, expected_version=1, reason="fix", body="Text")
        publish(correct)
        revised = reader(url)
        self.assertEqual(revised["items"][0]["revision"], 2)
        self.assertEqual((revised["total"], revised["edges"], revised["entities"]), (1, [], []))
        reader(f"/{group}/graph/{entry}?revision=1", expected=409)
        publish(dict(target=group, entry=entry, expected_version=2, action="withdraw", reason="end"))
        self.assertEqual(reader(url)["total"], 0)
        self.assertEqual(reader(url)["items"], [])

        original = hosted_graph.overview
        def revoked(*args):
            data = original(*args)
            owner(members, dict(member="reader", role=None))
            return data
        with patch.object(hosted_graph, "overview", revoked):
            reader(url, expected=404)
        reader(url, expected=404)

    def test_overview_unique_evidence_and_bounds(self):
        from unittest.mock import patch
        from ledger import hosted_graph
        owner = self.browser("owner")
        group = owner("", dict(name="Group", kind="shared"))["space"]
        self.catalog.graph_groups = {group}
        path = f"/{group}/overview"
        for body in ("\n".join(f"Atlas -> uses -> X{i}" for i in range(9)),
                     "Atlas -> uses -> X0", "Atlas -> mentions -> X0"):
            source, key = self.private_note(owner)
            route = f"/{source}/publications/{key}"
            data = dict(target=group, title="Duplicate", body=body)
            owner(route, dict(data, confirmation=owner(route, data)["confirmation"]))
        v = owner(path)
        self.assertEqual(v["total"], 3)
        self.assertEqual(len(v["entities"]), 10)
        self.assertEqual(sum(e["entry"] == e["b"] for e in v["edges"]), 14)
        self.assertEqual(sum(e["entry"] != e["b"] for e in v["edges"]), 11)
        self.assertEqual(len({(e["a"], e["b"], e["relation"], e["entry"]) for e in v["edges"]}), 25)
        for field in ("EVIDENCE_LIMIT", "PROFILE_CHARS", "OVERVIEW_LIMIT"):
            with self.subTest(field=field), patch.object(hosted_graph, field, 2):
                limited = owner(path)
                self.assertEqual((limited["total"], limited["graph"]), (3, "limited"))
                self.assertIsNone(limited["entities"])
                self.assertIsNone(limited["edges"])
                self.assertEqual(len(limited["items"]), 2 if field == "OVERVIEW_LIMIT" else 3)
        original = hosted_graph.overview
        def race(*args):
            result = original(*args)
            self.catalog.graph_groups = set()
            return result
        with patch.object(hosted_graph, "overview", race):
            owner(path, expected=409)
        self.assertEqual(owner(path)["graph"], "disabled")

    def test_hosted_graph_publication_clocks(self):
        from unittest.mock import patch
        owner, viewer = self.browser("writer"), self.browser("reader")
        source, note = self.private_note(owner)
        group, other = [owner("", dict(name=n, kind="shared"))["space"] for n in ("A", "B")]
        route = f"/{source}/publications/{note}"
        graph = f"/{group}/graph"
        members = f"/{group}/members"
        owner(members, dict(member="reader", role="read"))
        agent = str(uuid4())
        owner(members, dict(kind="app_agent", member=agent, role="read"))
        signed = self.app_token(agent)
        app = APP_PREFIX + "/spaces"
        def read(path, expected=200):
            status, data = exchange(self.endpoint, app+path, signed)
            self.assertEqual(status, expected)
            return data
        draft = dict(title="Review", body="Atlas -> uses -> Nova", target=group)
        timed = dict(draft, event_time="2022-01-06T00:30:00+08:00")
        owner(route, timed, expected=400)
        self.catalog.graph_groups = {group}
        owner(route, dict(timed, target=other), expected=400)
        viewer(route, timed, expected=404)
        owner(route, timed, member=None, expected=412)
        owner(route, timed, member="stale", expected=412)
        for bad in ("", None, "2022-01-05", "2022-01-05T09:00", "not-a-date"):
            owner(route, dict(draft, event_time=bad), expected=400)
        for bad in ("axis=other", "until=2022-01-01", "axis=event&until=2022-01-01T09:00",
                    "axis=event&axis=recorded", "axis=recorded&include_history=1"):
            viewer(graph+"?"+bad, expected=400)
            read(graph+"?"+bad, 400)
        read(graph+"?until=2022-01-05T16:30:00Z", 400)
        def commit(payload, when):
            preview = owner(route, payload)
            with patch("ledger.store.now", return_value=when):
                return owner(route, dict(payload, confirmation=preview["confirmation"]))
        # Even a dated private record cannot contribute a clock implicitly.
        private = self.catalog.store(source)
        with private.connect(write=True) as db:
            private.save_entry(db, {"event_time": "2001-01-01T10:00:00Z"}, note)
        preview = owner(route, timed)
        self.assertEqual(preview["event_time"], "2022-01-05T16:30:00.000000+00:00")
        owner(route, dict(draft, confirmation=preview["confirmation"]), expected=409)
        owner(route, dict(timed, event_time="2022-01-06T00:30:00Z",
                          confirmation=preview["confirmation"]), expected=409)
        created, changed = "2025-01-01T00:00:00.000000+00:00", "2025-02-01T00:00:00.000000+00:00"
        entry = commit(timed, created)["entry"]
        def view(axis, until="", offset=0):
            path = graph+"?"+urlencode(dict(axis=axis, until=until, q="Atlas", offset=offset))
            data = viewer(path)
            self.assertEqual(read(path), data)
            for hidden in (source, note, "Private original", "Private title", "2001-01-01"):
                self.assertNotIn(hidden, json.dumps(data))
            return data["sources"]
        self.assertEqual(view("event", "2022-01-05T23:59:59.999999+08:00"), [])
        self.assertEqual(view("event", "2022-01-05T16:30:00Z"), [
            dict(id=entry, revision=1, space=group, event_time=preview["event_time"],
                 recorded_at=created, effective_at=created)])
        self.assertEqual(view("recorded", "2022-01-05T23:59:59Z"), [])
        self.assertEqual(view("event", "2022-01-06T00:29:59.999999+08:00"), [])
        self.assertEqual(view("recorded", "2024-12-31T23:59:59.999999Z"), [])
        self.assertEqual(view("recorded", created)[0]["id"], entry)
        correct = dict(timed, entry=entry, expected_version=1, action="correct", reason="move",
                       event_time="2022-01-04T00:00:00Z")
        self.assertEqual(commit(correct, changed)["entry"], entry)
        self.assertEqual(view("recorded", created), [])
        self.assertEqual(view("recorded", changed)[0]["recorded_at"], created)
        self.assertEqual(view("event")[0]["effective_at"], changed)
        self.assertEqual(view("event")[0]["event_time"], "2022-01-04T00:00:00.000000+00:00")
        citation = f"/{group}/entries/{entry}?revision="
        read(citation+"1", 409)
        current = view("recorded", changed)[0]
        item = read(citation+str(current["revision"]))
        self.assertEqual(item["provenance"], dict(space=current["space"], entry=current["id"], revision=2))
        self.assertEqual(item["body"], draft["body"])
        viewer(graph+"/"+entry+"?revision=1", expected=409)
        self.assertEqual(viewer(graph+"/"+entry+"?revision=2")["body"], draft["body"])
        owner(route, correct, expected=409)
        viewer(graph+"?axis=event", member="stale", expected=412)
        second = dict(draft, action="correct", entry=entry, expected_version=2, reason="uncertain")
        latest = "2025-03-01T00:00:00.000000+00:00"
        self.assertEqual(commit(second, latest)["revision"], 3)
        viewer(graph+"/"+entry+"?revision=2", expected=409)
        self.assertEqual(view("recorded", changed), [])
        self.assertEqual(view("recorded", latest), [
            dict(id=entry, revision=3, space=group, event_time=None, recorded_at=created, effective_at=latest)])
        self.assertIsNone(view("event")[0]["event_time"])
        self.assertEqual(view("event", "2026-01-01T00:00Z"), [])
        withdrawal = dict(target=group, entry=entry, expected_version=3, action="withdraw", reason="cancel")
        owner(route, dict(withdrawal, event_time=timed["event_time"]), expected=400)
        self.assertTrue(commit(withdrawal, "2025-04-01T00:00:00.000000+00:00")["withdrawn"])
        self.assertEqual(view("recorded", "2026-01-01T00:00Z"), [])
        self.assertEqual(view("event"), [])
        read(citation+"3", 404)
        viewer(graph+"/"+entry+"?revision=3", expected=404)
        owner(members, dict(member="reader", role=None))
        viewer(graph+"?axis=event", expected=404)

    def test_hosted_graph_filter_before_paging(self):
        owner = self.browser("owner")
        group = owner("", dict(name="Test", kind="shared"))["space"]
        self.catalog.graph_groups = {group}
        agent = str(uuid4())
        owner(f"/{group}/members", dict(kind="app_agent", member=agent, role="read"))
        signed = self.app_token(agent)
        keys = []
        for day in range(1, 12):
            source, note = self.private_note(owner)
            path = f"/{source}/publications/{note}"
            draft = dict(title="Same", body=f"Atlas -> links -> R{day}", target=group,
                         event_time=f"2022-01-{day:02d}T12:00:00Z")
            keys.append(owner(path, dict(draft, confirmation=owner(path, draft)["confirmation"]))["entry"])
        path = f"/{group}/graph?axis=event&until=2022-01-09T23:59:59Z&q=Atlas&offset="
        first, last = owner(path+"0"), owner(path+"8")
        for offset, expected in (("0", first), ("8", last)):
            self.assertEqual(exchange(self.endpoint, APP_PREFIX+"/spaces"+path+offset, signed), (200, expected))
        self.assertEqual(first["next_offset"], 8)
        self.assertIsNone(last["next_offset"])
        self.assertEqual([s["id"] for s in first["sources"]+last["sources"]], keys[:9][::-1])
        self.assertEqual([s["id"] for s in owner(f"/{group}/graph?axis=recorded")["sources"]], keys[::-1][:8])

    def test_graph_group_config(self):
        from ledger.hosted_graph import configure
        app = manifest("https://mars-staging.coforge.cn")
        self.assertFalse(configure({}, app))
        self.assertEqual(len(app["actions"]),3)
        group = str(uuid4())
        env = dict(MARS_GRAPH_GROUPS=group, MARS_MODE="hosted", COFORGE_CLIENT_ID="mars-staging",
                   COFORGE_ISSUER="https://staging.coforge.cn/oidc")
        for change in (dict(MARS_MODE="registration"), dict(MARS_GRAPH_GROUPS="*"),
                       dict(COFORGE_ISSUER="https://coforge.cn/oidc"), dict(COFORGE_CLIENT_ID="other")):
            with self.assertRaises(ValueError):
                configure({**env,**change}, app)
        with self.assertRaises(ValueError):
            configure(env,manifest("https://other.test"))
        self.assertEqual(configure(env, app),{group})
        self.assertEqual(app["actions"][-1]["name"],"graph.query")
        schema = app["actions"][-1]["input_schema"]
        self.assertEqual(schema["required"], ["space"])
        self.assertEqual(schema["properties"]["axis"]["enum"], ["event", "recorded"])
        self.assertEqual(schema["properties"]["until"]["type"], "string")

    def test_graph_pages_beyond_local_profile_limits(self):
        from ledger.knowledge import direct_profile
        owner = self.browser("human-a")
        source, note = self.private_note(owner)
        group = owner("", {"name": "Graph", "kind": "shared"})["space"]
        agent = str(uuid4())
        owner(f"/{group}/members", dict(kind="app_agent",member=agent,role="read"))
        self.catalog.graph_groups = {group}
        token = self.app_token(agent)
        lines = [f"Unit{i:02d} -> owns -> Desk{i:02d}" for i in range(1,32)]
        lines.extend(f"Release{i:02d} | limit = {i} min" for i in range(1,32))
        body = "\n".join(lines)
        local = direct_profile(dict(body=body,tags=[]))
        self.assertEqual((len(local["relations"]),len(local["claims"])), (30,30))
        draft = dict(target=group,title="Catalog",body=body)
        route = f"/{source}/publications/{note}"
        preview = owner(route,draft)
        published = owner(route,dict(draft,confirmation=preview["confirmation"]))
        def page(q,offset=0):
            path = f"/{group}/graph?" + urlencode(dict(q=q,offset=offset))
            result = owner(path)
            self.assertEqual(exchange(self.endpoint,APP_PREFIX+"/spaces"+path,token),(200,result))
            self.assertEqual(result["sources"],[dict(space=group,id=published["entry"],revision=1)])
            return result
        for label, prefix in (("owns","Unit"),("limit","Release")):
            subjects = []
            offset = 0
            while offset is not None:
                data = page(label,offset)
                subjects.extend(e["a"] for e in data["edges"] if e["relation"]==label)
                offset = data["next_offset"]
                self.assertLessEqual(len(subjects),31)
            self.assertEqual(subjects,[f"entity:{prefix.lower()}{i:02d}" for i in range(1,32)])
            last = page(prefix+"31")
            self.assertEqual([e["a"] for e in last["edges"] if e["relation"]==label],subjects[-1:])

    def test_published_graph_web_agent_recheck_and_revocation(self):
        from unittest.mock import patch
        from ledger import hosted_graph
        owner = self.browser("human-a")
        source, note = self.private_note(owner)
        group, other = [owner("", {"name": name, "kind": "shared"})["space"] for name in ("Alpha","Beta")]
        agent, member = str(uuid4()), str(uuid4())
        browser = self.browser(member)
        token = self.app_token(agent)
        members = f"/{group}/members"
        grant = dict(kind="app_agent",member=agent,role="read")
        human = dict(kind="user",member=member,role="read")
        owner(members,grant)
        owner(members,human)
        path = f"/{group}/graph"
        app = APP_PREFIX + "/spaces" + path
        def read(route=app, status=200, signed=token):
            code, data = exchange(self.endpoint, route, signed)
            self.assertEqual(code,status,data)
            return data
        read(status=404)
        owner(path,expected=404)
        self.catalog.graph_groups = {group,other}
        self.assertTrue(next(r for r in browser()["items"] if r["space"]==group)["graph"])
        read(APP_PREFIX+f"/spaces/{other}/graph",403)
        read(APP_PREFIX+f"/spaces/{source}/graph",403)
        read(signed=self.app_token(agent, "workspace-b"),status=403)
        read(app+"?q=test&q=x",400)
        read(app+"?include_history=1",400)
        read(app+"?axis=unknown",400)
        read(APP_PREFIX+f"/spaces/{other}/graph?axis=event",403)
        read(app+"?axis=recorded",403,signed=self.app_token(agent, "workspace-b"))
        browser(f"/{other}/graph",expected=404)
        browser(path,member="stale",expected=412)
        self.catalog.store(group).save({"title":"Internal", "body":"Hidden -> cannot -> leak"})
        self.assertEqual(read()["nodes"],[])
        def publish(target,body,**change):
            route = f"/{source}/publications/{note}"
            draft = dict(target=target,**change)
            if body:
                draft.update(title="Review", body=body)
            preview = owner(route, draft)
            return owner(route,dict(draft,confirmation=preview["confirmation"]))
        publish(other,"Hidden -> same -> word")
        body = "客户评审会的时间是周三。\nAlpha -> uses -> Beta"
        entry = publish(group,body)["entry"]
        graph = read()
        self.assertEqual(browser(path),graph)
        self.assertEqual([e["relation"] for e in graph["edges"] if e["relation"]!="mentions"],["uses","时间"])
        self.assertEqual(graph["sources"],[dict(id=entry,revision=1,space=group)])
        for hidden in (source,note,"Private original","Hidden","Internal"):
            self.assertNotIn(hidden,json.dumps(graph))
        self.assertEqual(len(read(app+"?q=uses")["nodes"]),3)
        self.assertEqual(read(app+"?q=other")["nodes"],[])
        detail = path+"/"+entry+"?revision=1"
        old = APP_PREFIX+f"/spaces/{group}/entries/{entry}?revision=1"
        self.assertEqual(browser(detail)["body"],body)
        self.assertEqual(read(old)["body"],body)
        publish(group,"\n".join(f"Item{n} -> uses -> Beta" for n in range(9)))
        browser(detail,expected=409)
        read(old,409)
        self.assertEqual(read()["next_offset"],8)
        self.assertEqual(len(read(app+"?offset=8")["nodes"]),3)
        self.assertEqual(read(app+"?q=Alpha")["nodes"],[])
        original = hosted_graph.page
        def revoke(*args, **kwargs):
            page = original(*args, **kwargs)
            if revoke.first:
                revoke.first = False
                owner(members,dict(grant,role=None))
            return page
        revoke.first = True
        with patch.object(hosted_graph,"page",revoke):
            read(app+"?axis=event",403)
        read(old,403)
        read(status=403)
        browser(path)
        owner(members,dict(human,role=None))
        browser(path,expected=404)
        browser(path+"/"+entry+"?revision=2",expected=404)
        owner(members,grant)
        publish(group,None,action="withdraw",entry=entry,expected_version=2,reason="cancel")
        self.assertFalse(read()["nodes"])
        read(old,404)
        owner(path+"/"+entry+"?revision=2",expected=404)

    def test_app_reads_only_published_group_conclusions_and_their_shared_provenance(self):
        owner = self.browser("human-a")
        source, note = self.private_note(owner)
        group = owner("", {"name": "Release", "kind": "shared"})["space"]
        agent = str(uuid4())
        token = self.app_token(agent)
        listing = APP_PREFIX + "/spaces"
        search = f"{listing}/{group}/entries"
        grant = {"kind": "app_agent", "member": agent, "role": "read"}
        members = f"/{group}/members"
        publish = f"/{source}/publications/{note}"
        draft = {"target": group, "title": "Checklist", "body": "Confirm delivery"}
        preview = owner(publish, draft)
        self.assertEqual(owner(members, grant), grant)
        self.assertIn(grant, owner(members)["items"])
        owner(publish, {**draft, "confirmation": preview["confirmation"]}, expected=409)
        preview = owner(publish, draft)
        self.assertIn(grant, preview["recipients"])
        saved = owner(publish, {**draft, "confirmation": preview["confirmation"]})
        self.assertEqual(exchange(self.endpoint, listing, token),
                         (200, {"items": [{"id": group, "name": "Release", "kind": "shared"}]}))
        unpublished = self.catalog.store(group).save({"title": "Checklist", "body": "Unsynced draft"})
        status, found = exchange(self.endpoint, search + "?q=Checklist&limit=1", token)
        self.assertEqual(status, 200)
        self.assertEqual([row["id"] for row in found["items"]], [saved["entry"]])
        self.assertIsNone(found["next_offset"])
        for field in ("memory.read", "provenance.space", "--param space=", "provenance.entry", "--param id="):
            self.assertIn(field, found["read_hint"])
        ref = found["items"][0]["provenance"]
        read = f"{listing}/{ref['space']}/entries/{ref['entry']}"
        other_group = owner("", {"name": "Other", "kind": "shared"})["space"]
        owner(f"/{other_group}/members", grant)
        wrong = f"{listing}/{other_group}/entries/{ref['entry']}"
        self.assertEqual(exchange(self.endpoint, wrong, token)[0], 404)
        status, empty = exchange(self.endpoint, f"{listing}/{other_group}/entries", token)
        self.assertEqual(status, 200)
        self.assertEqual(empty["items"], [])
        self.assertNotIn("read_hint", empty)
        status, item = exchange(self.endpoint, read, token)
        self.assertEqual(status, 200)
        self.assertNotIn("read_hint", item)
        self.assertEqual(item["body"], draft["body"])
        self.assertEqual(item["provenance"], {"space": group, "entry": saved["entry"], "revision": 1})
        for value in (source, note, "Private original", "Private title", "Unsynced draft"):
            self.assertNotIn(value, json.dumps([item, found]))
        self.assertEqual(exchange(self.endpoint, search + "/" + unpublished["id"], token)[0], 404)
        self.assertEqual(exchange(self.endpoint, f"{listing}/{source}/entries", token)[0], 403)
        for other in (self.app_token(str(uuid4())), self.app_token(agent, "workspace-b")):
            self.assertEqual(exchange(self.endpoint, listing, other), (200, {"items": []}))
            for action in (search, read):
                self.assertEqual(exchange(self.endpoint, action, other)[0], 403)

    def test_app_references_recheck_version_and_grant_without_leaking_missing_evidence(self):
        from unittest.mock import patch
        owner = self.browser("human-a")
        source, note = self.private_note(owner)
        group = owner("", {"name": "Release", "kind": "shared"})["space"]
        agent = str(uuid4())
        token = self.app_token(agent)
        grant = {"kind": "app_agent", "member": agent, "role": "read"}
        members = f"/{group}/members"
        owner(members, grant)

        def publish(key, text):
            path = f"/{source}/publications/{key}"
            data = {"target": group, "title": "Launch", "body": text}
            preview = owner(path, data)
            return owner(path, {**data, "confirmation": preview["confirmation"]})["entry"]

        first = publish(note, "Monday")
        other = self.catalog.store(source).save({"title": "Other", "body": "Private"})["id"]
        second = publish(other, "Tuesday")
        db = self.catalog.store(group)
        secret = db.save({"title": "Unpublished", "body": "Private"})["id"]
        for peer in (second, secret):
            db.link({"a": first, "b": peer, "relation": "conflict"})
        path = f"{APP_PREFIX}/spaces/{group}/entries/{first}"
        code, data = exchange(self.endpoint, path, token)
        self.assertEqual(code, 200)
        link = path + "?revision=1"
        self.assertEqual(data["citation"]["url"], ORIGIN + link)
        self.assertEqual([r["id"] for r in data["conflictsWith"]], [second])
        self.assertIn("missing", data["conflictWarning"])
        self.assertNotIn(secret, json.dumps(data))
        self.assertNotIn("Tuesday", json.dumps(data))
        self.assertEqual(exchange(self.endpoint, link, token), (200, data))
        self.assertEqual(exchange(self.endpoint, link, self.app_token(str(uuid4())))[0], 403)
        self.assertEqual(exchange(self.endpoint, link + "&revision=2", token)[0], 400)
        original = self.catalog.authorize
        calls = 0

        def edit_on_recheck(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                publish(note, "Wednesday")
            return original(*args, **kwargs)

        with patch.object(self.catalog, "authorize", side_effect=edit_on_recheck):
            code, stale = exchange(self.endpoint, link, token)
        self.assertEqual(code, 409)
        self.assertNotIn("Monday", str(stale))
        code, stale = exchange(self.endpoint, link, token)
        self.assertEqual(code, 409)
        self.assertNotIn("Wednesday", str(stale))
        self.assertEqual(exchange(self.endpoint, path, token)[1]["citation"]["revision"], 2)
        owner(members, {**grant, "role": None})
        self.assertEqual(exchange(self.endpoint, path + "?revision=2", token)[0], 403)

    def test_app_grants_are_independent_read_only_and_revocable_during_search(self):
        from unittest.mock import patch
        owner = self.browser("human-a")
        first, second = [owner("", {"name": name, "kind": "shared"})["space"] for name in ("A", "B")]
        agent = str(uuid4())
        token = self.app_token(agent)
        grant = {"kind": "app_agent", "member": agent, "role": "read"}
        members = f"/{first}/members"
        listing = APP_PREFIX + "/spaces"
        search = f"{listing}/{first}/entries"
        owner(members, {**grant, "kind": "agent"})
        self.assertEqual(exchange(self.endpoint, listing, token), (200, {"items": []}))
        owner(members, {**grant, "role": "write"}, expected=400)
        owner(members, grant)
        self.assertEqual(exchange(self.endpoint, f"{listing}/{second}/entries", token)[0], 403)
        self.assertEqual(exchange(self.endpoint, url(first), token)[0], 403)
        owner(f"/{second}/members", grant)
        store = self.catalog.store(first)
        original = store.search

        def revoke(**kwargs):
            result = original(**kwargs)
            owner(members, {**grant, "role": None})
            return result

        with patch.object(store, "search", side_effect=revoke):
            self.assertEqual(exchange(self.endpoint, search, token)[0], 403)
        self.assertEqual(exchange(self.endpoint, search, token)[0], 403)
        self.assertEqual([s["id"] for s in exchange(self.endpoint, listing, token)[1]["items"]], [second])
        self.assertEqual(owner(members)["items"], [{**grant, "kind": "agent"}])

    def test_portal_publications_isolate_two_groups_with_the_same_topic(self):
        owner = self.browser("human-a")
        source = owner("", {"name": "Private"})["space"]
        notes = f"/{source}/entries"
        draft = {"request_id": str(uuid4()), "title": "Schedule", "body": "Private Sunday"}
        note = owner(notes, draft)["id"]
        self.assertEqual(owner(notes, draft)["id"], note)
        private = owner(notes, {**draft, "request_id": str(uuid4()), "body": "Private Tuesday"})["id"]
        agent = str(uuid4())
        token = self.app_token(agent)
        stranger = self.app_token(str(uuid4()))
        grant = {"kind": "app_agent", "member": agent, "role": "read"}
        listing = APP_PREFIX + "/spaces"
        spaces = {}
        for name, day in (("A", "Monday"), ("B", "Friday")):
            group = owner("", {"name": name, "kind": "shared"})["space"]
            owner(f"/{group}/entries", draft, expected=404)
            owner(f"/{group}/members", grant)
            route = f"/{source}/publications/{note}"
            conclusion = {"target": group, "title": "Schedule", "body": day}
            preview = owner(route, conclusion)
            saved = owner(route, {**conclusion, "confirmation": preview["confirmation"]})
            spaces[group] = (day, saved["entry"])
        first, second = spaces
        self.assertEqual([r["id"] for r in exchange(self.endpoint, listing, token)[1]["items"]], [first, second])

        def check(space, other):
            day, entry = spaces[space]
            path = f"{listing}/{space}/entries"
            status, results = exchange(self.endpoint, path + "?q=Schedule", token)
            self.assertEqual(status, 200)
            self.assertEqual([r["id"] for r in results["items"]], [entry])
            status, item = exchange(self.endpoint, path + "/" + entry, token)
            self.assertEqual(status, 200)
            self.assertEqual(item["body"], day)
            self.assertEqual(item["provenance"], {"space": space, "entry": entry, "revision": 1})
            for hidden in (private, note, source, "Sunday", "Tuesday", *spaces[other]):
                self.assertNotIn(hidden, json.dumps([results, item]))
            self.assertEqual(exchange(self.endpoint, path + "/" + spaces[other][1], token)[0], 404)
            for action in (path + "?q=Schedule", path + "/" + entry):
                self.assertEqual(exchange(self.endpoint, action, stranger)[0], 403)

        check(first, second)
        check(second, first)
        owner(f"/{first}/members", {**grant, "role": None})
        self.assertEqual([r["id"] for r in exchange(self.endpoint, listing, token)[1]["items"]], [second])
        for suffix in ("?q=Schedule", "/" + spaces[first][1]):
            self.assertEqual(exchange(self.endpoint, f"{listing}/{first}/entries" + suffix, token)[0], 403)
        check(second, first)

    def test_publication_dependencies(self):
        a, b, c = [self.browser("human-" + x) for x in "abc"]
        group = a("", {"name": "Release", "kind": "shared"})["space"]
        members = f"/{group}/members"
        a(members, dict(member="human-b", role="write"))
        a(members, dict(member="human-c", role="read"))

        def route(user):
            source, note = self.private_note(user)
            return f"/{source}/publications/{note}"

        def confirm(user, path, data):
            signed = dict(data, confirmation=user(path, data)["confirmation"])
            receipt = user(path, signed)
            self.assertEqual(receipt, user(path, signed))
            return dict(entry=receipt["entry"], revision=receipt["revision"])

        first, second, third = route(a), route(b), route(b)
        draft = dict(target=group, title="Same", body="Initial")
        x = confirm(a, first, draft)
        y = confirm(b, second, dict(draft, references=[x]))
        z = confirm(b, third, dict(draft, references=[y]))
        entries = f"/{group}/entries"

        def page(user):
            return {r["id"]: r for r in user(entries + "?published=1")["items"]}

        self.assertFalse(any(row["needs_review"] for row in page(c).values()))
        edit = dict(draft, action="correct", entry=x["entry"], expected_version=1, body="Revised",
                    reason="private reason", change_kind="correction", effective_at="2026-01-01T08:00:00+08:00")
        pending = route(b)
        waiting = dict(draft, references=[x])
        signed = dict(waiting, confirmation=b(pending, waiting)["confirmation"])
        x2 = confirm(a, first, edit)
        b(pending, signed, expected=409)
        b(second, draft, expected=400)
        self.assertEqual(b(second, dict(target=group, history=True))["items"][0]["references"], [x])
        for user in (b, c):
            items = page(user)
            self.assertEqual(items[y["entry"]]["references"], [dict(x, status="changed", current_revision=2)])
            self.assertEqual(items[y["entry"]]["review_depth"], 1)
            self.assertEqual(items[z["entry"]]["review_depth"], 2)
            self.assertNotIn("private reason", json.dumps(items))
            self.assertNotIn("private reason", json.dumps(user(entries + "/" + x["entry"])))
            user(first, dict(target=group, history=True), expected=404)
        history = a(first, dict(target=group, history=True))["items"]
        self.assertEqual(history[0]["reason"], "private reason")
        self.assertEqual(history[0]["effective_at"], "2026-01-01T00:00:00.000000+00:00")

        confirm(a, first, dict(target=group, action="withdraw", entry=x2["entry"],
                               expected_version=2, reason="cancel"))
        self.assertEqual(page(c)[y["entry"]]["references"], [dict(x, status="withdrawn")])
        self.assertTrue(page(c)[z["entry"]]["needs_review"])

    def test_publication_preview_is_bound_to_the_member_content_and_audience(self):
        owner = self.browser("human-a")
        source, note = self.private_note(owner)
        target = owner("", {"name": "Release", "kind": "shared"})["space"]
        route = f"/{source}/publications/{note}"
        members = f"/{target}/members"
        draft = {"target": target, "title": "Checklist", "body": "Run tests"}
        owner(route, draft, expected=412, member="different-member")
        owner(members, expected=412, member="different-member")
        preview = owner(route, draft)
        self.assertEqual((preview["revision"], preview["group"]), (0, "Release"))
        self.assertEqual((preview["title"], preview["body"]), ("Checklist", "Run tests"))
        self.assertNotIn("Private", json.dumps(preview))
        self.assertNotIn(note, json.dumps(preview))
        self.assertEqual(preview["recipients"], [{"kind": "user", "member": "human-a", "role": "write"}])
        commit = {**draft, "confirmation": preview["confirmation"]}
        owner(route, {**commit, "body": "Unapproved text"}, expected=409)
        owner(route, {**commit, "title": "Unapproved title"}, expected=409)
        agent = {"kind": "agent", "member": str(uuid4()), "role": "read"}
        owner(members, agent)
        owner(route, commit, expected=409)
        self.assertEqual(owner(members)["items"], [agent])
        preview = owner(route, draft)
        self.assertIn(agent, preview["recipients"])
        owner(members, {**agent, "role": "write"})
        owner(route, {**draft, "confirmation": preview["confirmation"]}, expected=409)
        owner(members, {**agent, "role": None})
        self.assertEqual(owner(members)["items"], [])
        # Simulate the source being edited after opening a fresh preview.
        fresh = owner(route, draft)
        store = self.catalog.store(source)
        with store.connect(write=True) as db:
            store.save_entry(db, {"body": "Updated private note"}, note)
        owner(route, {**draft, "confirmation": fresh["confirmation"]}, expected=409)
        self.assertEqual(owner(f"/{target}/entries")["items"], [])

    def test_publication_retries_and_updates_only_one_shared_conclusion(self):
        owner, reader = self.browser("human-a"), self.browser("human-b")
        source, note = self.private_note(owner)
        target = owner("", {"name": "Release", "kind": "shared"})["space"]
        owner(f"/{target}/members", {"member": "human-b", "role": "read"})
        route, entries = f"/{source}/publications/{note}", f"/{target}/entries"
        draft = {"target": target, "title": "Checklist", "body": "quartz"}
        preview = owner(route, draft)
        self.assertEqual(reader(entries)["items"], [])
        first = {**draft, "confirmation": preview["confirmation"]}
        result = owner(route, first)
        self.assertTrue(result["published"])
        self.assertEqual(result["revision"], 1)
        self.assertEqual(owner(route, first), result)
        public = result["entry"]
        self.assertNotEqual(public, note)
        self.assertEqual([row["id"] for row in reader(entries + "?q=quartz")["items"]], [public])
        view = reader(entries + "/" + public)
        self.assertEqual(view["body"], "quartz")
        for private in ("Private", note, source, first["confirmation"]):
            self.assertNotIn(private, json.dumps(view))
        update = {**draft, "body": "osmium"}
        preview = owner(route, update)
        self.assertEqual(preview["revision"], 1)
        second = {**update, "confirmation": preview["confirmation"]}
        updated = owner(route, second)
        self.assertEqual(updated, {**result, "revision": 2})
        self.assertEqual(owner(route, second), updated)
        owner(route, first, expected=409)
        self.assertEqual(reader(entries + "?q=quartz")["items"], [])
        self.assertEqual([row["id"] for row in reader(entries)["items"]], [public])
        view = reader(entries + "/" + public)
        self.assertEqual(view["body"], "osmium")
        self.assertNotIn("quartz", json.dumps(view))
        self.assertEqual(owner(f"/{source}/entries/{note}")["body"], "Private original")

    def test_publication_revision_and_withdrawal_require_confirmation(self):
        from ledger.scoped import ScopedHandler
        owner, reader = self.browser("human-a"), self.browser("human-b")
        source, note = self.private_note(owner)
        group = owner("", {"name": "Review", "kind": "shared"})["space"]
        owner(f"/{group}/members", {"member": "human-b", "role": "read"})
        route, entries = f"/{source}/publications/{note}", f"/{group}/entries"
        draft = {"target":group,"title":"Weekly","body":"Monday"}
        def commit(data):
            payload = dict(data,confirmation=owner(route,data)["confirmation"])
            result = owner(route,payload)
            self.assertEqual(owner(route,payload), result)
            return result
        key = commit(draft)["entry"]
        def propose(**fields):
            result = ScopedHandler.revise(self.catalog.store(group),group,"shared",key,fields)
            self.assertFalse(result["published"])
            return result["proposal"]
        proposal = propose(action="correct",expected_version=1,reason="schedule",body="Friday")
        self.assertEqual(reader(entries+"/"+key)["body"],"Monday")
        self.assertEqual(commit(proposal)["revision"],2)
        owner(route,proposal,expected=409)
        self.assertFalse(reader(entries+"?q=Monday")["items"])
        reader(entries+"/"+key+"?version=1",expected=400)
        self.assertEqual(reader(entries+"/"+key)["body"],"Friday")
        withdrawal = propose(action="withdraw",expected_version=2,reason="cancelled")
        self.assertTrue(commit(withdrawal)["withdrawn"])
        reader(entries+"/"+key,expected=404)
        self.assertFalse(reader(entries+"?q=Weekly")["items"])
        self.catalog.personal_accounts = {("workspace-a","human-b")}
        reader(entries+"/"+key+"?review",dict(action="compare",head=3,version=1),expected=404)
        audit = dict(target=group,history=True)
        reader(route,audit,expected=404)
        history = owner(route,audit)
        self.assertEqual([r["body"] for r in history["items"]],["Friday","Monday"])
        self.assertNotIn("Private",json.dumps(history))
        self.assertEqual(commit(dict(draft,body="Sunday"))["revision"],4)
        self.assertEqual(reader(entries+"/"+key)["body"],"Sunday")

    def test_publication_checks_source_ownership_and_current_write_access(self):
        owner, guest = self.browser("human-a"), self.browser("human-b")
        source, note = self.private_note(guest)
        target = owner("", {"name": "Release", "kind": "shared"})["space"]
        grant = {"member": "human-b", "role": "write"}
        members = f"/{target}/members"
        owner(members, grant)
        route = f"/{source}/publications/{note}"
        draft = {"target": target, "title": "Checklist", "body": "Run tests"}
        owner(route, draft, expected=404)
        preview = guest(route, draft)
        commit = {**draft, "confirmation": preview["confirmation"]}
        owner(route, commit, expected=404)
        owner(members, {**grant, "role": "read"})
        guest(route, draft, expected=404)
        guest(route, commit, expected=404)
        self.assertEqual(owner(f"/{target}/entries")["items"], [])

    def test_two_owner_sessions_cannot_overwrite_changed_grants(self):
        first, second = self.browser("human-a"), self.browser("human-a")
        group = first("", {"name": "Group", "kind": "shared"})["space"]
        path = f"/{group}/members"
        reader = {"member": "human-b", "role": "read"}
        self.assertEqual(first(path)["items"], [])
        self.assertEqual(second(path)["items"], [])
        first(path, {**reader, "expected_role": None})
        second(path, {**reader, "role": "write", "expected_role": None}, expected=409)
        self.assertEqual(second(path)["items"], [reader])
        first(path, {**reader, "role": "write", "expected_role": "read"})
        second(path, {**reader, "role": None, "expected_role": "read"}, expected=409)
        self.assertEqual(second(path)["items"], [{**reader, "role": "write"}])
        second(path, {**reader, "role": None, "expected_role": "write"})
        first(path, {**reader, "expected_role": "write"}, expected=409)
        self.assertEqual(first(path)["items"], [])
        # A legacy API client can still issue an unconditional change.
        first(path, reader)
        second(path, {**reader, "role": "write"})
        self.assertEqual(first(path)["items"], [{**reader, "role": "write"}])

    def test_expected_role_scoped_by_kind_and_checked_before_side_effects(self):
        owner, guest = self.browser("human-a"), self.browser("human-b")
        group = owner("", {"name": "Group", "kind": "shared"})["space"]
        path, applications = f"/{group}/members", f"/{group}/applications"
        grant = {"member": "human-b", "role": "read", "expected_role": None}
        pending = guest(applications, {"role": "read"})["request"]
        guest(path, {**grant, "member": "human-c", "expected_role": "read"}, expected=404)
        owner(path, {**grant, "expected_role": "reader"}, expected=400)
        owner(path, {**grant, "expected_role": "read"}, expected=409)
        self.assertEqual(owner(applications)["items"][0]["request"], pending)
        for kind in ("agent", "app_agent"):
            owner(path, {**grant, "kind": kind})
            owner(path, {**grant, "kind": kind, "role": None}, expected=409)
        owner(path, {**grant, "kind": "app_agent", "expected_role": "write"}, expected=400)
        owner(path, grant)
        self.assertEqual(len(owner(path)["items"]), 3)
        for kind in ("agent", "app_agent", "user"):
            owner(path, {**grant, "kind": kind, "role": None, "expected_role": "read"})
        self.assertEqual(owner(path)["items"], [])

    def test_group_application_uses_login_and_requires_explicit_current_owner_review(self):
        owner, first, second = (self.browser(s) for s in ("human-a", "human-b", "human-c"))
        group = owner("", {"name": "Group", "kind": "shared"})["space"]
        base = f"/{group}/applications"
        first(base, {"role": "read", "member": "human-c"}, expected=400)
        first(base, {"role": "read", "kind": "agent"}, expected=400)
        first(base, {"role": "read"}, member="human-c", expected=412)
        first(base, {"role": "read"}, member=None, expected=412)
        owner(base, {"role": "read"}, expected=404)
        original = first(base, {"role": "read"})["request"]
        other = second(base, {"role": "read"})["request"]
        self.assertEqual(first()["items"], [])
        self.assertEqual(owner(f"/{group}/members")["items"], [])
        first(base, expected=404)
        rows = owner(base)["items"]
        self.assertEqual([(r["name"], r["member"], r["kind"], r["workspace"]) for r in rows],
                         [("Example", s, "user", "workspace-a") for s in ("human-b", "human-c")])
        decision = {"member": "human-b", "role": "read", "action": "approve"}
        second(base + "/" + original, decision, expected=404)
        owner(base + "/" + other, decision, expected=409)
        latest = first(base, {"role": "write"})["request"]
        owner(base + "/" + original, decision, expected=409)
        owner(base + "/" + latest, decision, expected=409)
        self.assertEqual(first()["items"], [])
        decision["role"] = "write"
        owner(base + "/" + latest, decision)
        owner(base + "/" + latest, decision, expected=409)
        first(base, {"role": "read"}, expected=409)
        self.assertEqual(first()["items"][0]["role"], "write")
        owner(base + "/" + other, {"member": "human-c", "role": "read", "action": "reject"})
        self.assertEqual(second()["items"], [])
        self.assertEqual(owner(base)["items"], [])
        self.assertEqual(owner(f"/{group}/members")["items"], [{"member": "human-b", "role": "write"}])

    def test_group_application_cannot_survive_scope_change_expiry_or_removal(self):
        from contextlib import closing
        owner, guest = self.browser("human-a"), self.browser("human-b")
        group = owner("", {"name": "Group", "kind": "shared"})["space"]
        private = owner("", {"name": "Private"})["space"]
        other = owner("", {"name": "Other", "kind": "shared"})["space"]
        guest(f"/{private}/applications", {"role": "read"}, expected=404)
        base = f"/{group}/applications"
        request = guest(base, {"role": "read"})["request"]
        decision = {"member": "human-b", "role": "read", "action": "approve"}
        owner(f"/{other}/applications/{request}", decision, expected=409)
        with closing(self.catalog.connect()) as db, db:
            db.execute("UPDATE browser_join_requests SET expires=0 WHERE request=?", (request,))
        self.assertEqual(owner(base)["items"], [])
        owner(base + "/" + request, decision, expected=409)
        request = guest(base, {"role": "read"})["request"]
        owner(f"/{group}/members", {"member": "human-b", "role": "read"})
        owner(f"/{group}/members", {"member": "human-b", "role": None})
        owner(base + "/" + request, decision, expected=409)
        self.assertEqual(guest()["items"], [])
        self.provider.override_claims = {"sub": "human-b"}
        self.provider.override_profile = {"sub": "human-b", "workspace_id": "workspace-b"}
        flow, callback = self.begin()
        _, headers, _ = self.fetch(callback, cookie=flow)
        session = headers["Set-Cookie"].split(";", 1)[0]
        self.assertEqual(self.fetch("/coforge/personal-spaces" + base, method="POST", origin=ORIGIN,
                                    cookie=session, data={"role": "read"},
                                    workspace="workspace-b", member="human-b")[0], 404)
        self.assertEqual(owner(base)["items"], [])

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
