"""No host, personal configuration or live connector. Use only synthetic selections."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from contextlib import redirect_stdout
from unittest import main
from unittest.mock import patch

from private_startup_smoke import OwnerFixture, save, setup_profile
from connectors import codex_hook
from ledger.private_codex import private_codex

ROOT = Path(__file__).resolve().parents[1]


class PrivateCodex(OwnerFixture):
    def setUp(self):
        super().setUp()
        self.client = self.root / "dedicated"
        self.client.mkdir(mode=0o700)
        self.profile = self.root / "startup.json"
        self.cfg = setup_profile(self)
        save(self.profile, self.cfg)
        self.enterContext(patch.dict(os.environ, HOME=str(self.root), clear=True))

    def test_fragments_and_opt_ins(self):
        plan = private_codex(self.profile, self.client)
        self.assertEqual(plan["mcp_servers"], {})
        self.assertEqual(list(plan["hooks"]), ["SessionStart"])
        self.cfg["runtime"] = dict(tools=True, capture=True)
        save(self.profile, self.cfg)
        with self.assertRaises(ValueError):
            private_codex(self.profile, self.client)
        self.cfg["runtime"]["sessionsRoot"] = {"codex": str(self.client / "sessions")}
        save(self.profile, self.cfg)
        plan = private_codex(self.profile, self.client)
        self.assertEqual(list(plan["hooks"]), ["SessionStart", "UserPromptSubmit", "Stop"])
        self.assertEqual(plan["env"]["CODEX_HOME"], str(self.client))
        self.assertEqual(list(plan["mcp_servers"]), ["mars_private"])
        mcp = plan["mcp_servers"]["mars_private"]
        self.assertEqual(mcp["env"], {"MARS_PRIVATE_STARTUP": str(self.profile)})
        self.assertEqual(mcp["args"][-1], "--private")
        self.assertEqual(list(self.client.iterdir()), [])
        result = subprocess.run([mcp["command"], *mcp["args"]], input="", text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing private profile", result.stderr)

    def test_reject_reuse_without_edits(self):
        personal = self.root / ".codex"
        personal.mkdir()
        link = self.root / "alias"
        link.symlink_to(self.client)
        for home in (personal, link):
            with self.assertRaises(ValueError):
                private_codex(self.profile, home)
        for name in ("config.toml", "hooks.json"):
            p = self.client / name
            p.write_text("synthetic personal settings")
            with self.assertRaises(ValueError):
                private_codex(self.profile, self.client)
            self.assertEqual(p.read_text(), "synthetic personal settings")
            p.unlink()
        data = self.root / ".local/share/memory-ledger"
        data.mkdir(parents=True)
        save(self.profile, dict(self.cfg, data=str(data)))
        with self.assertRaises(ValueError):
            private_codex(self.profile, self.client)

    def test_private_hook_never_calls_personal_service(self):
        for selector in (None, "", "/missing", str(self.profile)):
            for event in ("SessionStart", "Stop", "SessionEnd", "UserPromptSubmit"):
                if selector is not None:
                    os.environ["MARS_PRIVATE_STARTUP"] = selector
                payload = dict(hook_event_name=event, cwd=str(self.client), session_id="s",
                               prompt="continue", transcript_path="/nonexistent")
                out = io.StringIO()
                with patch.object(sys, "argv", ["hook", "--private", event]), \
                     patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), redirect_stdout(out), \
                     patch.object(codex_hook, "call") as local, patch.object(codex_hook, "snapshot") as snap:
                    codex_hook.main()
                self.assertEqual(json.loads(out.getvalue()), {})
                local.assert_not_called()
                snap.assert_not_called()

    def test_no_dispatch_of_personal_commands(self):
        env = dict(HOME=str(self.root), CODEX_HOME=str(self.client), MARS_PRIVATE_STARTUP="", PATH="")
        for args in (["codex"], ["pi"], ["codex", "--cloud-profile", "absent"],
                     ["codex", "--connection", "synthetic"], ["codex-hooks", "install"],
                     ["codex-hooks", "remove"]):
            result = subprocess.run([sys.executable, "-I", ROOT/"release/mars.py", *args],
                                    env=env, cwd=self.root, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("dedicated Agent launcher", result.stderr)
        self.assertEqual(list(self.client.iterdir()), [])


if __name__ == "__main__":
    main()
