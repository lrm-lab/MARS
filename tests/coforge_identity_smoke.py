"""Exercise signed CoForge Agent claims, independent switches and team grants."""
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from types import SimpleNamespace
from uuid import uuid4
import unittest
from unittest.mock import patch
import json
from hashlib import sha256

from scoped_smoke import exchange, scoped_server, url

import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from ledger.browser_spaces import BrowserSpaces
from ledger.coforge_app import APP_PREFIX, MANIFEST_PATH, manifest
from ledger.coforge_identity import CoForgeVerifier, set_modes, set_team_access
from ledger.private_records import RevisionConflict
from ledger.scoped import SpaceCatalog

ISSUER = "https://coforge.test/oidc"
APP = "mars-memory"
WORK = "workspace-a"


class FixtureKeys:
    def __init__(self, public_key):
        self.public_key = public_key

    def get_signing_key_from_jwt(self, token):
        if jwt.get_unverified_header(token)["kid"] != "fixture":
            raise jwt.PyJWKClientError("No matching key")
        return SimpleNamespace(key=self.public_key)


class IdentitySmoke(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        directory = resources.enter_context(TemporaryDirectory())
        self.signing = ec.generate_private_key(ec.SECP256R1())
        verifier = CoForgeVerifier(ISSUER, APP, keys=FixtureKeys(self.signing.public_key()))
        self.catalog = SpaceCatalog(directory, coforge=verifier)
        self.a = self.catalog.create_space(WORK, "agent", "agent-a", issuer=ISSUER)["space"]
        self.b = self.catalog.create_space(WORK, "agent", "agent-b", issuer=ISSUER)["space"]
        self.team = self.catalog.create_space(WORK, "team", "project-1", issuer=ISSUER)["space"]
        self.sync = self.catalog.issue(self.team, "mirror-job", "sync")["token"]
        self.endpoint = resources.enter_context(scoped_server(self.catalog, manifest("https://mars.test")))

    def bearer(self, agent="agent-a", *, key=None, claims=None, headers=None):
        now = int(time())
        data = {"iss": ISSUER, "aud": APP, "sub": agent, "client_id": APP, "type": "agent",
                "workspace_id": WORK, "iat": now - 1, "exp": now + 299, **(claims or {})}
        return jwt.encode(data, key or self.signing, algorithm="ES256",
                          headers={"typ": "at+jwt", "kid": "fixture", **(headers or {})})

    def configure(self, **changes):
        with closing(self.catalog.connect()) as db, db:
            return set_modes(db, ISSUER, WORK, "agent-a", **changes)

    def grant(self, seconds):
        with closing(self.catalog.connect()) as db, db:
            return set_team_access(db, ISSUER, WORK, "agent-a", self.team, seconds)

    def test_private_space_lookup_is_bound_to_the_signed_agent_and_current_mode(self):
        path = "/v1/agent-private-space"
        context = {"version": 1, "purpose": "private-inventory"}
        claims = {"mars_context": json.dumps(context)}
        auth = self.bearer(claims=claims)
        empty = (200, {"space": None})
        self.configure(personal=False, team=True)
        self.grant(120)
        self.assertEqual(exchange(self.endpoint, path, auth), empty)
        self.configure(personal=True)
        self.assertEqual(exchange(self.endpoint, path, auth), (200, {"space": self.a}))
        self.assertEqual(exchange(self.endpoint, path, self.bearer("agent-b", claims=claims)), empty)
        self.catalog.create_space("workspace-b", "agent", "agent-a", issuer="https://other.test/oidc")
        with closing(self.catalog.connect()) as db, db:
            set_modes(db, ISSUER, "workspace-b", "agent-a", personal=True)
        other = self.bearer(claims={**claims, "workspace_id": "workspace-b"})
        self.assertEqual(exchange(self.endpoint, path, other), empty)
        self.assertEqual(exchange(self.endpoint, path + "?agent=agent-b", auth)[0], 400)
        self.assertEqual(exchange(self.endpoint, path + "?space=" + self.b, auth)[0], 400)
        for token in ("", self.bearer(), self.sync, self.bearer(claims={"mars_context": "{}"}),
                      self.bearer(claims={"mars_context": json.dumps({**context, "agent": "agent-b"})}),
                      self.bearer(claims={"mars_context": json.dumps({"version": 1, "purpose": "inventory",
                                                                     "requester": "owner"})})):
            self.assertEqual(exchange(self.endpoint, path, token)[0], 403)
        self.assertEqual(exchange(self.endpoint, "/v1/agent-shared-spaces", auth)[0], 403)
        private = f"/v1/spaces/{self.a}/private-memory"
        self.assertEqual(exchange(self.endpoint, private + "/manifest", auth)[0], 401)
        self.assertEqual(exchange(self.endpoint, private, auth, {"operation": "list"})[0], 401)
        self.configure(personal=False)
        self.assertEqual(exchange(self.endpoint, path, auth), empty)

    def test_inventory_paginates_tied_names_and_rechecks_both_grants_by_id(self):
        path = "/v1/agent-shared-spaces"
        auth = self.bearer(claims={"mars_context": json.dumps(
            {"version": 1, "purpose": "inventory", "requester": "reader"})})
        owners = {}
        with closing(self.catalog.connect()) as db, db:
            for index in range(201):
                space = str(uuid4())
                owner = "creator-" + str(index % 5)
                owners[space] = owner
                db.execute("INSERT INTO spaces VALUES (?, ?, 'shared', ?)", (space, WORK, str(uuid4())))
                db.execute("INSERT INTO browser_personal_spaces VALUES (?, ?, ?, ?, ?)",
                           (space, ISSUER, WORK, owner, f"Team{min(index, 199):03d}"))
                db.execute("INSERT INTO browser_space_members VALUES (?, 'reader', 'read')", (space,))
                db.execute("INSERT INTO browser_space_agents VALUES (?, 'agent-a', 'read')", (space,))
        status, page = exchange(self.endpoint, path, auth)
        self.assertEqual(status, 200)
        self.assertEqual(len(page["items"]), 200)
        after = page["items"][-1]["space"]
        self.assertEqual(page.get("nextAfter"), after)
        next_page = path + "?after=" + after
        status, tail = exchange(self.endpoint, next_page, auth)
        self.assertEqual(status, 200)
        self.assertEqual(len(tail["items"]), 1)
        self.assertNotIn("nextAfter", tail)
        target = tail["items"][0]["space"]
        self.assertEqual({row["space"] for row in page["items"]} | {target}, set(owners))
        by_id = path + "?space=" + target
        self.assertEqual(exchange(self.endpoint, by_id, auth), (200, tail))
        self.assertEqual(exchange(self.endpoint, by_id + "&after=" + after, auth)[0], 400)
        owner = BrowserSpaces(self.catalog, ISSUER, {"workspace_id": WORK, "sub": owners[target]})
        for kind, member in (("user", "reader"), ("agent", "agent-a")):
            owner.grant(target, {"member": member, "kind": kind, "role": None})
            self.assertEqual(exchange(self.endpoint, by_id, auth), (200, {"items": []}))
            self.assertEqual(exchange(self.endpoint, next_page, auth), (200, {"items": []}))
            owner.grant(target, {"member": member, "kind": kind, "role": "read"})

    def test_task_recall_is_scoped_to_signed_audience_and_current_grants(self):
        owner = BrowserSpaces(self.catalog, ISSUER, {"workspace_id": WORK, "sub": "owner"})
        group = owner.create({"name": "Project", "kind": "shared"})["space"]
        personal = owner.create({"name": "Private"})["space"]
        self.catalog.store(group).save({"title": "Release", "body": "Monday"})
        self.catalog.store(personal).save({"title": "Release", "body": "Personal budget"})
        owner.grant(group, {"member": "reader", "role": "read"})
        owner.grant(group, {"member": "agent-a", "role": "write", "kind": "agent"})
        owner.grant(group, {"member": "agent-b", "role": "read", "kind": "agent"})
        context = {"version": 1, "space": group, "requester": "owner", "users": ["owner", "reader"],
                   "agents": ["agent-a", "agent-b"], "queryHash": sha256(b"Release").hexdigest()}

        def token(**changes):
            return self.bearer(claims={"mars_context": json.dumps({**context, **changes})})

        def recall(auth, space=group, query="Release"):
            return exchange(self.endpoint, f"/v1/spaces/{space}/task-recall", auth, {"query": query})

        listing = "/v1/agent-shared-spaces"
        self.assertEqual(exchange(self.endpoint, listing, self.bearer())[0], 403)
        self.assertEqual(exchange(self.endpoint, listing, token())[0], 403)
        inventory = token(purpose="inventory")
        self.assertEqual(exchange(self.endpoint, listing, inventory),
                         (200, {"items": [{"space": group, "name": "Project", "role": "write"}]}))
        outsider = token(purpose="inventory", requester="stranger")
        self.assertEqual(exchange(self.endpoint, listing, outsider), (200, {"items": []}))
        self.assertEqual(recall(inventory)[0], 403)
        signed = token()
        status, result = recall(signed)
        self.assertEqual(status, 200)
        self.assertEqual(result["items"][0]["content"], "Monday")
        self.assertNotIn("Personal budget", str(result))
        self.assertEqual(recall(self.bearer())[0], 403)
        self.assertEqual(recall(signed, query="budget")[0], 403)
        self.assertEqual(recall(signed, personal)[0], 403)
        self.assertEqual(recall(token(space=personal), personal)[0], 403)
        self.configure(personal=True)
        self.assertIn(exchange(self.endpoint, url(self.a), signed)[0], (401, 403))
        self.assertIn(exchange(self.endpoint, url(group), signed)[0], (401, 403))
        self.assertEqual(exchange(self.endpoint, url(group), self.bearer())[0], 403)
        for change in ({"requester": "stranger"}, {"users": ["owner", "agent-b"]},
                       {"agents": ["agent-b"]}, {"users": []}, {"agents": ["agent-a", "reader"]},
                       {"users": ["owner", "outsider"]}, {"version": 2}):
            self.assertEqual(recall(token(**change))[0], 403, change)
        owner.grant(group, {"member": "agent-b", "role": None, "kind": "agent"})
        self.assertEqual(recall(signed)[0], 403)
        self.assertEqual(recall(token(agents=["agent-a"]))[0], 200)
        store = self.catalog.store(group)
        search = store.search

        def revoke_during_search(**kwargs):
            rows = search(**kwargs)
            owner.grant(group, {"member": "reader", "role": None})
            return rows

        with patch.object(store, "search", side_effect=revoke_during_search):
            self.assertEqual(recall(token(agents=["agent-a"]))[0], 403)
        self.assertEqual(recall(token(agents=["agent-a"]))[0], 403)
        with self.assertRaises(ValueError):
            self.catalog.issue(group, "ghost", "read")

    def recall_case(self, text):
        from ledger.task_recall import task_recall
        owner = BrowserSpaces(self.catalog, ISSUER, {"workspace_id": WORK, "sub": "owner"})
        group = owner.create({"name": text, "kind": "shared"})["space"]
        store = self.catalog.store(group)
        store.save({"title": "Release", "body": text})
        owner.grant(group, dict(member="agent-a", kind="agent", role="read"))
        context = dict(version=1, space=group, requester="owner", users=["owner"],
                       agents=["agent-a"], queryHash=sha256(b"Release").hexdigest())
        auth = "Bearer " + self.bearer(claims={"mars_context": json.dumps(context)})

        def recall():
            return task_recall(self.catalog, auth, group, {"query": "Release"})["items"][0]["content"]

        return store, recall

    def test_recall_reuse(self):
        from ledger.publications import recipients
        _, first = self.recall_case("Monday")
        _, second = self.recall_case("Tuesday")
        with patch("ledger.task_recall.recipients", wraps=recipients) as checks:
            self.assertEqual([first(), second(), first()], ["Monday", "Tuesday", "Monday"])
            self.assertEqual(checks.call_count, 6)

    def test_recall_search_failure(self):
        store, recall = self.recall_case("Monday")
        with patch.object(store, "search", side_effect=OSError("search failed")):
            with self.assertRaises(OSError):
                recall()
        self.assertEqual(recall(), "Monday")

    def test_recall_final_acl_failure(self):
        from ledger.publications import recipients
        _, recall = self.recall_case("Monday")
        calls = []

        def faulty(db, space):
            calls.append(space)
            if len(calls) == 2:
                db.execute("SELECT * FROM missing_recall_fixture")
            return recipients(db, space)

        import sqlite3
        with patch("ledger.task_recall.recipients", side_effect=faulty):
            with self.assertRaises((OSError, sqlite3.OperationalError)):
                recall()
        self.assertEqual(len(calls), 2)
        self.assertEqual(recall(), "Monday")

    def test_signed_identity_and_independent_switches(self):
        bearer = self.bearer()
        self.grant(300)
        self.assertEqual(exchange(self.endpoint, url(self.a), bearer)[0], 403)
        self.assertEqual(exchange(self.endpoint, url(self.team), bearer)[0], 403)

        self.assertEqual(self.configure(personal=True), {"personal": True, "team": False})
        payload = {"request_id": str(uuid4()), "title": "Private review", "body": "Briefing with private context"}
        rules = {**payload, "agent": "agent-b"}
        self.assertEqual(exchange(self.endpoint, url(self.a), bearer, rules)[0], 400)
        self.assertEqual(exchange(self.endpoint, url(self.a), bearer, payload)[0], 200)
        self.assertEqual(exchange(self.endpoint, url(self.b), bearer)[0], 403)
        self.assertEqual(exchange(self.endpoint, url(self.team), bearer)[0], 403)

        self.assertEqual(self.configure(team=True), {"personal": True, "team": True})
        self.assertEqual(exchange(self.endpoint, url(self.a), bearer)[0], 200)
        path = f"/v1/spaces/{self.team}/mirrors/{uuid4()}"
        event = {"version": 1, "state": "active", "title": "Release", "body": "Proceed with morning release",
                 "source_url": "https://coforge.test/message/release"}
        self.assertEqual(exchange(self.endpoint, path, bearer, event, "PUT")[0], 403)
        self.assertEqual(exchange(self.endpoint, path, self.sync, event, "PUT")[0], 200)
        self.assertEqual(exchange(self.endpoint, url(self.team, "?q=release"), bearer)[1]["items"][0]["title"], "Release")
        self.assertEqual(self.configure(personal=False), {"personal": False, "team": True})
        self.assertEqual(exchange(self.endpoint, url(self.a), bearer)[0], 403)
        self.assertEqual(exchange(self.endpoint, url(self.team), bearer)[0], 200)
        self.assertEqual(self.grant(0), {"granted": False})
        self.assertEqual(exchange(self.endpoint, url(self.team), bearer)[0], 403)

    def test_wrong_tokens_fail_closed(self):
        self.configure(personal=True)
        unbound = self.catalog.create_space(WORK, "agent", "agent-unbound")["space"]
        now = int(time())
        controls = [
            self.bearer(claims={"iss": "https://other.test/oidc"}),
            self.bearer(claims={"aud": "wrong"}),
            self.bearer(claims={"client_id": "wrong"}),
            self.bearer(claims={"type": "user"}),
            self.bearer(claims={"exp": now - 5, "iat": now - 305}),
            self.bearer(claims={"exp": now + 301, "iat": now - 1}),
            self.bearer(key=ec.generate_private_key(ec.SECP256R1())),
            self.bearer(headers={"typ": "JWT"}),
            self.bearer(headers={"kid": "unknown"}),
        ]
        for invalid in controls:
            self.assertEqual(exchange(self.endpoint, url(self.a), invalid)[0], 401)
        self.assertEqual(exchange(self.endpoint, url(self.a), self.bearer(claims={"workspace_id": "wrong"}))[0], 403)
        self.assertEqual(exchange(self.endpoint, url(self.a), self.bearer("agent-b"))[0], 403)
        with closing(self.catalog.connect()) as db, db:
            set_modes(db, ISSUER, WORK, "agent-unbound", personal=True)
        self.assertEqual(exchange(self.endpoint, url(unbound), self.bearer("agent-unbound"))[0], 403)

    def test_agent_app_token_opens_only_its_explicitly_enabled_private_backend(self):
        def endpoint(space):
            return f"/v1/spaces/{space}/private-memory"

        bearer = self.bearer()
        conversation = str(uuid4())
        save = {"operation": "save", "key": "handoff", "revision": "new",
                "kind": "decision", "title": "Private handoff", "content": "Move the signed review.",
                "source": "Approved handoff", "applicability": "", "conversationId": conversation}
        listing = {"operation": "list"}
        self.configure(team=True)
        self.grant(300)
        self.assertEqual(exchange(self.endpoint, endpoint(self.a), bearer, listing)[0], 403)
        self.configure(personal=True)
        self.assertEqual(exchange(self.endpoint, endpoint(self.a), bearer, save)[0], 200)
        self.assertEqual(exchange(self.endpoint, endpoint(self.a), bearer, listing)[1], {"entries": []})
        status, visible = exchange(self.endpoint, endpoint(self.a), bearer,
                                   {**listing, "conversationId": conversation})
        self.assertEqual(status, 200)
        self.assertEqual(visible["entries"][0]["content"], "Move the signed review.")
        self.assertEqual(exchange(self.endpoint, endpoint(self.b), bearer, listing)[0], 403)
        self.assertEqual(exchange(self.endpoint, endpoint(self.team), bearer, listing)[0], 403)
        self.assertEqual(exchange(self.endpoint, endpoint(self.a), self.bearer("agent-b"), listing)[0], 403)
        wrong_workspace = self.bearer(claims={"workspace_id": "workspace-b"})
        self.assertEqual(exchange(self.endpoint, endpoint(self.a), wrong_workspace, listing)[0], 403)
        user_token = self.bearer(claims={"type": "user"})
        self.assertEqual(exchange(self.endpoint, endpoint(self.a), user_token, listing)[0], 401)
        self.configure(personal=False)
        self.assertEqual(exchange(self.endpoint, endpoint(self.a), bearer, listing)[0], 403)
        self.assertEqual(exchange(self.endpoint, APP_PREFIX + "/spaces", bearer)[1],
                         {"items": [{"id": self.team, "kind": "team"}]})

    def test_activation_requires_an_exactly_verified_snapshot(self):
        with TemporaryDirectory() as directory:
            records = self.catalog.private_records(self.a)
            binding = self.catalog.agent_binding(self.a)
            path = Path(directory) / "native-transfer.json"
            records.export_file(path, binding)
            records.save("pending", "new", fields={"kind": "fact", "title": "Migration unit",
                                                   "content": "Fictional", "source": "Test", "applicability": ""})
            private = f"/v1/spaces/{self.a}/private-memory"
            self.configure(team=True)
            with self.assertRaises(RevisionConflict):
                self.catalog.activate_private(self.a, path)
            self.assertEqual(exchange(self.endpoint, private, self.bearer(), {"operation": "list"})[0], 403)
            correct = Path(directory) / "verified-transfer.json"
            records.export_file(correct, binding)
            result = self.catalog.activate_private(self.a, correct)
            self.assertTrue(result["personal"])
            self.assertTrue(result["team"])
            self.assertEqual(result["manifest"]["count"], 1)
            self.assertEqual(exchange(self.endpoint, private, self.bearer(), {"operation": "list"})[0], 200)
            self.assertEqual(exchange(self.endpoint, private + "/manifest", self.bearer())[1],
                             result["manifest"])
            self.assertEqual(exchange(self.endpoint, private + "/manifest", self.bearer("agent-b"))[0], 403)
            self.assertEqual(exchange(self.endpoint, private + "/manifest?content=1", self.bearer())[0], 404)

    def test_standard_hosted_dispatch_never_injects_task_recall(self):
        from deploy.hosted import HostedHandler
        with scoped_server(self.catalog, manifest("https://mars.test"), browser_login=True,
                           handler=HostedHandler) as endpoint:
            for task in ({"visibility": "public"}, {}, {"assignee": "changed"},
                         {"revoked": True}, {"users": ["new-member"]}):
                token = self.bearer(claims={"mars_context": json.dumps(task)})
                code, data = exchange(endpoint, f"/v1/spaces/{self.team}/task-recall", token, {"query": "Q"})
                self.assertEqual(code, 404)
                self.assertNotIn("items", data)

    def test_hosted_app_lists_only_authorized_spaces_and_uses_signed_identity(self):
        status, spec = exchange(self.endpoint, MANIFEST_PATH)
        self.assertEqual(status, 200)
        self.assertEqual(spec["execution"]["base_url"], "https://mars.test" + APP_PREFIX)
        actions = {item["name"]: item["endpoint"]["path"] for item in spec["actions"]}
        self.assertEqual({"spaces.list", "memory.search", "memory.read"}, actions.keys())
        listing = APP_PREFIX + actions["spaces.list"]
        self.assertEqual(exchange(self.endpoint, listing, self.bearer())[1], {"items": []})
        self.configure(personal=True, team=True)
        self.grant(300)
        with self.assertRaises(ValueError):
            self.catalog.issue(self.team, "reader", "read")
        with closing(self.catalog.connect()) as db, db:
            reader = self.catalog.mint_credential(db, self.team, "reader", "read")["token"]
        self.assertEqual(exchange(self.endpoint, url(self.team), reader)[0], 403)
        self.assertEqual(exchange(self.endpoint, listing, reader)[0], 401)
        _, spaces = exchange(self.endpoint, listing, self.bearer())
        self.assertEqual({self.team}, {space["id"] for space in spaces["items"]})
        search = APP_PREFIX + actions["memory.search"].replace("{space}", self.team)
        private = APP_PREFIX + actions["memory.search"].replace("{space}", self.a)
        self.assertEqual(exchange(self.endpoint, private, self.bearer())[0], 403)
        self.assertEqual(exchange(self.endpoint, search, reader)[0], 401)
        self.assertEqual(exchange(self.endpoint, search, self.bearer("agent-b"))[0], 403)
        self.assertEqual(exchange(self.endpoint, search, self.bearer())[0], 200)
        self.assertEqual(exchange(self.endpoint, search, self.bearer(), {}, "POST")[0], 404)

    def test_overlapping_groups_revoke_independently(self):
        other = self.catalog.create_space(WORK, "team", "project-2", issuer=ISSUER)["space"]
        groups = {self.team: ["agent-a", "agent-b"], other: ["agent-b", "agent-c"]}
        records = {}
        for index, (space, members) in enumerate(groups.items(), start=1):
            sync = self.catalog.issue(space, "mirror-job", "sync")["token"]
            event = {"version": 1, "state": "active", "title": f"Project {index}",
                     "body": f"Confirmed handoff {index}", "source_url": f"https://coforge.test/records/{index}"}
            path = f"/v1/spaces/{space}/mirrors/{uuid4()}"
            status, mirror = exchange(self.endpoint, path, sync, event, "PUT")
            self.assertEqual(status, 200)
            records[space] = mirror["entry_id"]
            with closing(self.catalog.connect()) as db, db:
                for member in members:
                    set_modes(db, ISSUER, WORK, member, team=True)
                    set_team_access(db, ISSUER, WORK, member, space, 300)

        def confirm_access(agent, permitted, blocked):
            token = self.bearer(agent)
            status, response = exchange(self.endpoint, APP_PREFIX + "/spaces", token)
            self.assertEqual(status, 200)
            self.assertEqual({space["id"] for space in response["items"]}, set(permitted))
            for space in permitted:
                read = APP_PREFIX + f"/spaces/{space}/entries/{records[space]}"
                status, entry = exchange(self.endpoint, read, token)
                self.assertEqual(status, 200)
                self.assertIn("Confirmed handoff", entry["body"])
            for space in blocked:
                read = APP_PREFIX + f"/spaces/{space}/entries/{records[space]}"
                self.assertEqual(exchange(self.endpoint, read, token)[0], 403)

        confirm_access("agent-a", [self.team], [other])
        confirm_access("agent-b", [self.team, other], [])
        confirm_access("agent-c", [other], [self.team])
        with closing(self.catalog.connect()) as db, db:
            set_team_access(db, ISSUER, WORK, "agent-b", self.team, 0)
        confirm_access("agent-a", [self.team], [other])
        confirm_access("agent-b", [other], [self.team])
        confirm_access("agent-c", [other], [self.team])

    def test_enabling_personal_memory_does_not_hide_a_team_space_at_the_listing_limit(self):
        agent = "agent-listing-limit"
        private = "00000000-0000-4000-8000-000000000001"
        teams = [f"10000000-0000-4000-8000-{index:012x}" for index in range(200)]
        with closing(self.catalog.connect()) as db, db:
            db.executemany("INSERT INTO spaces VALUES (?, ?, ?, ?)", [
                (private, WORK, "agent", agent),
                *((space, WORK, "team", f"listing-team-{index}") for index, space in enumerate(teams)),
            ])
            db.executemany("INSERT INTO coforge_spaces VALUES (?, ?)",
                           ((space, ISSUER) for space in (private, *teams)))
            set_modes(db, ISSUER, WORK, agent, team=True)
            for space in teams:
                set_team_access(db, ISSUER, WORK, agent, space, 300)

        def list_teams():
            status, response = exchange(self.endpoint, APP_PREFIX + "/spaces", self.bearer(agent))
            self.assertEqual(status, 200)
            return [item["id"] for item in response["items"]]

        self.assertEqual(list_teams(), teams)
        with closing(self.catalog.connect()) as db, db:
            set_modes(db, ISSUER, WORK, agent, personal=True)
        self.assertEqual(list_teams(), teams)
        with closing(self.catalog.connect()) as db, db:
            set_team_access(db, ISSUER, WORK, agent, teams[0], 0)
        self.assertEqual(list_teams(), teams[1:])


if __name__ == "__main__":
    unittest.main()
