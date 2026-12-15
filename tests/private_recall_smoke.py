"""Real per-binding databases, transcript parsing and six-way fusion. No provider traffic."""
import json
import os
import select
import subprocess
import sys
from pathlib import Path
from unittest import main, skipUnless
from unittest.mock import patch
from uuid import uuid4

from private_startup_smoke import OwnerFixture, FIELDS, setup_profile, save
from hosted_search_smoke import FixtureModel, installed
from ledger import private_recall as recall
from ledger.intelligence import ModelError
from ledger.private_owner import LocalOwner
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
        base = f"北辰项目 北京 会议 时间 计划 {n}" + (" 长城 审批" if n==0 else "")
        self.dialogue(f"决定：{base} 日程 {n}。重要：{base} 场地 {n}。临时草稿不保存", n)

    def dialogue(self, text, n=0):
        for role in ("user", "assistant"):
            self.rows.append(dict(type="response_item", timestamp=f"2026-12-01T12:{n:02d}:0{int(role=='assistant')}Z",
                                  payload=dict(type="message", role=role,
                                               content=[dict(type="input_text", text=text if role=="user" else "ok")])))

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
        with patch.object(recall, "PrivateModel", return_value=model):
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

    def test_turns_survive_native_round_trip(self):
        self.memory("save", key="structured", revision="new", **FIELDS)
        self.turn(0)
        self.write()
        def originals():
            return {hit["id"]: self.tool("read", id=hit["id"], message_id=hit["message_id"])
                    for hit in self.tool(query="北辰项目")["items"] if "message_id" in hit}

        before = originals()
        self.assertEqual(len(before), 2)
        self.assertEqual({row["session"] for row in before.values()}, {self.session})
        self.op("stop", confirmedStopped=True, reason="manual")
        self.op("restore")
        self.op("confirm")
        self.assertEqual(self.op("started", confirmedStarted=True)["backend"], "native")
        self.assertIn(FIELDS["content"], (self.agent / "notes/knowledge/structured.md").read_text())
        for file in self.agent.rglob("*"):
            if file.is_file():
                self.assertNotIn("临时草稿".encode(), file.read_bytes())
        with self.assertRaises(PermissionError):
            originals()
        self.activate()
        state = self.op("started", confirmedStarted=True)
        self.assertEqual(state["space"], self.cfg["space"])
        with self.assertRaises(PermissionError):
            originals()
        self.cfg["revision"] = state["revision"]
        save(self.path, self.cfg)
        self.assertEqual(originals(), before)

    def with_model(self):
        self.cfg["runtime"]["model"] = dict(LEDGER_AI_URL="http://127.0.0.1:1/v1",
                                            LEDGER_CHAT_MODEL="chat", LEDGER_EMBED_MODEL="dense")
        save(self.path, self.cfg)
        self.turn(0)
        self.write()

    def interrupt_embedding(self, rebind):
        self.with_model()
        model = FixtureModel()
        def interrupt(path, data, timeout):
            self.assertEqual(path, "/embeddings")
            self.op("stop", confirmedStopped=True, reason="manual")
            if rebind:
                self.op("reconnect", newInstallation=str(uuid4()))
                self.op("started", confirmedStarted=True)
            return model.post(path, data, timeout)

        with patch.object(recall.ModelClient, "post", side_effect=interrupt) as post:
            with self.assertRaises(PermissionError):
                self.tool(query="会议")
            self.assertEqual(post.call_count, 1)

    def test_stop_during_embedding(self):
        self.interrupt_embedding(False)

    def test_installation_replaced_during_embedding(self):
        self.interrupt_embedding(True)

    def test_kill_after_indexing(self):
        self.with_model()
        code = """
import sys, time
from ledger import private_recall as r
def hold(engine):
    db = engine.store.db
    assert db.execute('SELECT COUNT(*) FROM embedding_cache').fetchone()[0] == 2
    assert all(not row[2] for row in db.execute('PRAGMA database_list'))
    assert db.execute('PRAGMA temp_store').fetchone()[0] == 2
    print('READY', flush=True)
    time.sleep(60)
r.ModelClient.embed = lambda self, texts: [[1, 0] for _ in texts]
index = r.index_visible
def wait_for_kill(engine):
    index(engine)
    hold(engine)
r.index_visible = wait_for_kill
r.tool('codex', sys.argv[1], sys.argv[2], 'ledger_search', dict(query='会议'))
"""
        before = set(self.data.rglob("*"))
        with subprocess.Popen([sys.executable, "-c", code, self.session, str(self.root)],
                              cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE) as child:
            try:
                self.assertTrue(select.select([child.stdout], [], [], 15)[0])
                self.assertEqual(child.stdout.readline().strip(), b"READY")
            finally:
                child.kill()
                child.wait(timeout=5)
        self.assertFalse(set(self.data.rglob("*")) - before)
        self.assertFalse(list(self.data.rglob(".recall-*")))

    @skipUnless(installed, "requires requirements-deep6.txt")
    def test_batch_scale_and_deadline(self):
        self.with_model()
        owner = LocalOwner(self.data, self.root, self.cfg["binding"])
        with owner.session(startup=True):
            records = owner.bound(self.cfg["space"])
            with records.store.connect(write=True) as db:
                from ledger.private_capture import capture_turn
                for i in range(1198):
                    messages = [dict(id=f"m{i}", role="user", time="2026-12-01T12:00:00Z",
                                     text=f"决定：ScaleProbe {i} 北京 会议"), dict(role="assistant")]
                    capture_turn(db, self.cfg, records, "codex", self.session, None, "scale.jsonl", messages)
        fixture = FixtureModel()
        with patch.object(recall.ModelClient, "post", side_effect=fixture.post):
            found = self.tool(query="ScaleProbe 北京 会议")
        self.assertEqual(found["mode"], "ces")
        self.assertEqual([len(c["input"]) for c in fixture.calls if "input" in c], [24] * 50 + [1])
        self.assertTrue(found["items"])
        self.assertTrue(all(r["session"] == self.session for r in found["items"]))
        with patch.object(recall, "monotonic", side_effect=[0, 29]), patch.object(recall.ModelClient, "post") as post:
            basic = self.tool(query="ScaleProbe")
            post.assert_not_called()
        self.assertEqual((basic["mode"], basic["fallback"]), ("basic", "deadline"))
        self.assertEqual(len(basic["items"]), 10)
        self.assertTrue(all(r["session"] == self.session and "ScaleProbe" in r["excerpt"] for r in basic["items"]))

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
