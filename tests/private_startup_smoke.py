"""Exercise selection before any private read, including old settings."""
import json
from pathlib import Path
import sys
from unittest import main
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from private_owner_smoke import B, GOLD, INSTALL, FIELDS, OwnerFixture
from ledger.private_startup import startup
from ledger.private_owner import LocalOwner


def setup_profile(owner):
    owner.activate()
    state = owner.op("started", confirmedStarted=True)
    return dict(version=1, legacy=GOLD["settings"][0], binding=B, workspaceRoot=str(owner.root),
                data=str(owner.data), installation=INSTALL, space=state["space"],
                revision=state["revision"], project=str(owner.root), sessions={}, budget=2048)


def save(path, config):
    path.write_text(json.dumps(config))
    path.chmod(0o600)


class Startup(OwnerFixture):
    def test_legacy_transition_session_scope_and_budget(self):
        cfg = setup_profile(self)
        path = self.root / "profile"
        one, two = str(uuid4()), str(uuid4())
        cfg["sessions"] = {"pi": {"single": [one], "many": [one, two]}}
        for key, scope in (("global", None), ("alpha", one), ("other", two)):
            self.memory("save", revision="new", key=key, conversationId=scope, **{**FIELDS, "content": key + "内容"})
        for legacy in [*GOLD["settings"][1:], {}, None, {"revision": 1, "config": {"personal": {"state": "native"}}}]:
            save(path, {**cfg, "legacy": legacy})
            with patch.object(LocalOwner, "bound", side_effect=AssertionError), self.assertRaises(PermissionError):
                startup(path, "pi", "single", str(self.root))
        save(path, cfg)
        for client, session in [("pi", "single"), ("pi", "many"), ("pi", "new"), ("codex", "single")]:
            text = startup(path, client, session, str(self.root))
            self.assertIn("global内容", text)
            self.assertNotIn("other内容", text)
            self.assertEqual("alpha内容" in text, client == "pi" and session == "single")
        save(path, {**cfg, "budget": 128})
        self.assertLessEqual(len(startup(path, "pi", "single", str(self.root)).encode()), 128)

    def test_ownership_stale_selection_and_stop(self):
        cfg = setup_profile(self)
        path = self.root / "profile"
        for change in [dict(installation=str(uuid4())), dict(space=str(uuid4())), dict(revision=0),
                       dict(project="/"), dict(binding={**B, "issuer": "https://other.test/oidc"})]:
            save(path, {**cfg, **change})
            with patch.object(LocalOwner, "bound", side_effect=AssertionError), self.assertRaises(PermissionError):
                startup(path, "codex", "s", str(self.root))
        save(path, cfg)
        path.chmod(0o644)
        with self.assertRaises(PermissionError):
            startup(path, "codex", "s", str(self.root))
        stopped = self.op("stop", confirmedStopped=True, reason="manual")
        for state in [stopped, self.op("restore")]:
            save(path, {**cfg, "revision": state["revision"]})
            with patch.object(LocalOwner, "bound", side_effect=AssertionError), self.assertRaises(PermissionError):
                startup(path, "codex", "s", str(self.root))


if __name__ == "__main__":
    main()
