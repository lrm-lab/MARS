"""Real per-binding databases, transcript parsing and six-way fusion. No provider traffic."""
import json
import os
from pathlib import Path
from unittest import main, skipUnless
from unittest.mock import patch
from uuid import uuid4

from private_startup_smoke import OwnerFixture, FIELDS, setup_profile, save
from hosted_search_smoke import FixtureModel, installed
from ledger import private_recall as recall
from ledger.intelligence import ModelError
from ledger.fusion import WEIGHTS


class Recall(OwnerFixture):
    def setUp(self):
        super().setUp()
        self.cfg = setup_profile(self)
        self.dir = self.root / "sessions"
        self.dir.mkdir(mode=0o700)
        self.cfg["runtime"] = dict(tools=True, capture=True, sessionsRoot={"codex": str(self.dir)})
        self.path = self.root / "profile"
        self.enterContext(patch.dict(os.environ, MARS_PRIVATE_STARTUP=str(self.path), LEDGER_CAPTURE="1"))
        save(self.path, self.cfg)
        self.session = str(uuid4())
        self.input = self.dir / "session.jsonl"
        self.rows = [dict(type="session_meta", payload=dict(id=self.session, cwd=str(self.root)))]

    def turn(self, n):
        for role in ("user", "assistant"):
            self.rows.append(dict(type="response_item", timestamp=f"2026-12-01T12:{n:02d}:0{int(role=='assistant')}Z",
                                  payload=dict(type="message", role=role,
                                               content=[dict(type="input_text", text=f"北辰项目 北京 会议 时间 计划 {role} {n}" + (" 长城 审批" if n==0 else ""))])))

    def write(self):
        self.input.write_text("".join(json.dumps(r)+"\n" for r in self.rows))
        return recall.capture("codex", self.session, str(self.root), self.input)

    def tool(self, name="search", **args):
        return recall.tool("codex", self.session, str(self.root), "ledger_" + name, args)

    def test_capture_bound_and_opt_in(self):
        self.turn(0)
        self.turn(1)
        self.assertTrue(self.write())
        self.assertTrue(self.write())
        self.turn(2)
        self.write()
        found = self.tool(query="会议")
        self.assertEqual(found["fallback"], "no_model")
        self.assertEqual(len(found["items"]), 4)
        for hit in found["items"]:
            row = self.tool("read", id=hit["id"], message_id=hit["message_id"])
            self.assertEqual(row["space"], self.cfg["space"])
            self.assertIn(row["body"][-1], "12")
        with self.assertRaises(PermissionError):
            recall.capture("codex", self.session, str(self.root), self.path)
        self.cfg.pop("runtime")
        save(self.path, self.cfg)
        self.assertFalse(self.write())
        with self.assertRaises(PermissionError):
            self.tool(query="会议")

    def test_revision_and_scope(self):
        old = self.tool("remember", title="Station", body="Astrolabe")["entries"][0]
        before = self.tool(query="Astrolabe")["items"][0]
        self.memory("save", revision=old["revision"], key=old["key"], **FIELDS)
        with self.assertRaises(KeyError):
            self.tool("read", id=before["id"])
        scope = str(uuid4())
        self.cfg["sessions"]["codex"] = {self.session: [scope]}
        save(self.path, self.cfg)
        self.turn(1)
        self.write()
        ref = self.tool(query="会议")["items"][0]["id"]
        self.session = str(uuid4())
        with self.assertRaises(KeyError):
            self.tool("read", id=ref)
        self.cfg["binding"] = dict(self.cfg["binding"], agent=str(uuid4()))
        save(self.path, self.cfg)
        with self.assertRaises((PermissionError, FileNotFoundError)):
            self.tool(query="会议")

    @skipUnless(installed, "requires requirements-deep6.txt")
    def test_six_and_ces(self):
        self.memory("save", key="other", conversationId=str(uuid4()), revision="new",
                    **{**FIELDS, "content": "ForbiddenMarker"})
        model = FixtureModel()
        with patch.object(recall, "ModelClient", return_value=model):
            self.turn(0)
            self.write()
            short = self.tool(query="北辰项目 北京 会议 长城")
            self.assertEqual((short["mode"], short["selection"]), ("deep6", "insufficient"))
            for i in range(1, 9):
                self.turn(i)
                self.write()
            result = self.tool(query="北辰项目 北京 会议 长城")
            self.assertEqual(set(result["signal_counts"]), set(WEIGHTS))
            self.assertTrue(all(result["signal_counts"].values()), result["signal_counts"])
            self.assertEqual(result["mode"], "ces")
            self.assertIn(result["selection"], ("retained", "replaced"))
            self.assertNotIn("ForbiddenMarker", json.dumps([model.calls, result]))
            self.assertEqual(len(result["items"]), 10)
            print("private", result["mode"], result["selection"], result["signal_counts"])
            with patch.object(model, "embed", side_effect=ModelError("offline")):
                basic = self.tool(query="会议")
                self.assertEqual(basic["mode"], "basic")
                self.assertTrue(basic["items"])
            self.assertFalse(list(self.data.rglob(".recall-*")))

    def test_model_settings_and_stale_results(self):
        self.cfg["runtime"]["model"] = None
        save(self.path, self.cfg)
        with self.assertRaises(ValueError):
            self.tool(query="meeting")
        self.cfg["runtime"].pop("model")
        save(self.path, self.cfg)
        with patch.dict(os.environ, LEDGER_AI_URL="https://unused.invalid", LEDGER_CHAT_MODEL="global",
                        LEDGER_EMBED_MODEL="global"):
            self.assertEqual(self.tool(query="meeting")["fallback"], "no_model")
        def edit(*args):
            self.memory("save", key="new", revision="new", **FIELDS)
            return {"items": ["stale"]}
        with patch.object(recall, "rank", side_effect=edit), self.assertRaises(PermissionError):
            self.tool(query="meeting")

    def test_stop_while_ranking(self):
        def stop(*args):
            self.op("stop", confirmedStopped=True, reason="manual")
            return {"items": ["stale"]}
        self.turn(1)
        self.write()
        with patch.object(recall, "rank", side_effect=stop), self.assertRaises(PermissionError):
            self.tool(query="会议")
        with self.assertRaises(PermissionError):
            self.write()


if __name__ == "__main__":
    main()
