"""Check deduplication, stale captures, backup merge and model-backed query paths."""
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger.intelligence import Intelligence
from ledger.store import Store


class TestModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        incoming = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/embeddings":
            self.server.embedding_inputs.extend(incoming["input"])
            result = {"data": [{"index": i, "embedding": [0, 1, 0] if "CALIBRATION_INTERNAL" in chunk
                                or chunk == "find acoustic setting" else [1, 0, .1]}
                               for i, chunk in enumerate(incoming["input"])]}
        else:
            parsed = json.loads(incoming["messages"][-1]["content"])
            if "evidence_passages" in parsed:
                self.server.distillation_inputs.append(parsed["evidence_passages"])
                candidates = [{"title": "Dated decision", "body": part["text"], "quote": part["text"],
                               "evidence": part["number"], "kind": "decision"}
                              for part in parsed["evidence_passages"] if part["text"].startswith("Decided:")]
                answer = json.dumps(candidates)
            elif "evidence" in parsed:
                assert parsed["evidence"][0]["title"] == "Storage"
                answer = "Use SQLite locally. Source [1]."
            else:
                assert any("SQLite" in item["content"] for item in parsed["messages"])
                answer = "Use SQLite locally. Source [1]."
            result = {"choices": [{"message": {"content": answer}}]}
        body = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def evidence_and_distillation(root, provider):
    provider.distillation_inputs = []
    store = Store(Path(root) / "evidence.db")
    store.save_space({"id": "work", "name": "Work"})
    store.save({"title": "Zircon", "body": "Confidential Default Space control."})
    messages = [{"id": "q", "role": "user", "text": "Initial audio settings"},
                {"id": "a", "role": "assistant", "text": "x" * 10200 + " CALIBRATION_INTERNAL 48000 Hz " + "y" * 12000}]
    capture = {"source": "pi", "space": "work", "project": "/project", "native_id": "audio", "revision": 1,
               "messages": messages + [{"id": "cjk", "role": "assistant", "text": "数据库上线后由林负责。"}]}
    saved = store.capture(capture)
    assert store.capture({**capture, "space": "default", "revision": 2})["reason"] == "conversation belongs to another Space"
    ai = Intelligence(store, auto_distill=False)
    ai.stop.set()
    ai.indexer.join(5)
    ai.stop.clear()
    try:
        ai.index_pending()
        result = ai.search("work", "threads", "find acoustic setting", "pi", 10, 0, "hybrid")["items"][0]
        assert result["message_id"] == "a" and result["text_offset"] > 4000
        assert "48000 Hz" in store.get(saved["id"], result["message_id"], result["text_offset"])["message"]["text"]
        chinese = ai.search("work", "threads", "数据库什么时候上线", "pi", 10, 0, "keyword")["items"]
        assert len(chinese) == 1 and chinese[0]["message_id"] == "cjk"
        assert not ai.search("work", "", "Zircon control", "", 10, 0, "keyword")["items"]
        # Refuse a stale acknowledgement. A successful append advances the checkpoint once.
        delta = {**capture, "revision": 2, "base_revision": 1, "base_count": 3,
                 "base_checkpoint": saved["checkpoint"], "messages": [
                     {"id": "d", "role": "assistant", "text": "Decided: keep the original calibration."}]}
        assert store.capture({**delta, "base_checkpoint": "stale"})["reason"] == "checkpoint mismatch"
        provider.embedding_inputs.clear()
        next_ack = store.capture(delta)
        assert next_ack["count"] == 4 and store.capture(delta)["reason"] == "checkpoint mismatch"
        ai.index_pending()
        assert set(provider.embedding_inputs) == {"Initial audio settings\nDecided: keep the original calibration."}
        while ai.distill_pending():
            pass
        memory = store.search("work", "memories")["items"][0]
        assert memory["origin_message"] == "d" and memory["project"] == "/project"
        assert store.get(memory["id"])["origin_quote"] in "Decided: keep the original calibration."
        assert store.context("work", "/project")["recent_memories"][0]["id"] == memory["id"]
        assert not store.context("work", "/unrelated")["recent_memories"]
        ai = restart_distillation(ai, store)
        appended = {**delta, "revision": 3, "base_revision": 2, "base_count": 4,
                    "base_checkpoint": next_ack["checkpoint"], "messages": [
                        {"id": "e", "role": "assistant", "text": "Decided: verify calibration before publishing."}]}
        assert store.capture(appended)["saved"]
        assert ai.distill_pending() and not ai.distill_pending()
        assert len(provider.distillation_inputs[-1]) == 1
        assert len(store.search("work", "memories")["items"]) == 2
    finally:
        ai.stop.set()
        ai.indexer.join(5)
    # With semantic retrieval disabled a natural-language question must never fall back to Default Space.
    os.environ["LEDGER_EMBED_MODEL"] = ""
    assert Intelligence(store, auto_distill=False).ask("work", "Where can I find the Zircon control?") == {"answer": "", "sources": []}


def restart_distillation(ai, store):
    ai.stop.set()
    ai.indexer.join(5)
    return Intelligence(store, auto_distill=False)


def main():
    with tempfile.TemporaryDirectory() as root, ThreadingHTTPServer(("127.0.0.1", 0), TestModel) as provider:
        provider.embedding_inputs = []
        threading.Thread(target=provider.serve_forever, daemon=True).start()
        os.environ.update(LEDGER_AI_URL=f"http://127.0.0.1:{provider.server_port}/v1",
                          LEDGER_CHAT_MODEL="fixture-chat", LEDGER_EMBED_MODEL="fixture-embed")
        store = Store(Path(root) / "main.db")
        capture = {"source": "codex", "native_id": "fixture-thread", "revision": 4, "title": "Storage",
                   "messages": [{"id": "q", "role": "user", "text": "Choose storage"},
                                {"id": "a", "role": "assistant", "text": "Use SQLite locally"}]}
        thread = store.capture(capture)
        assert thread["saved"]
        assert store.capture(capture)["reason"] == "unchanged"
        assert store.capture({**capture, "revision": 2})["reason"] == "older snapshot"
        ai = Intelligence(store)
        try:
            ai.index_pending()
            # The shared test vectors ensure semantic hits without keyword overlap.
            assert ai.search("default", "", "unrelated words", "", 4, 0, "hybrid")["items"][0]["id"] == thread["id"]
            assert "Source [1]" in ai.ask("default", "storage")["answer"]
            assert ai.distill(thread["id"], "a")["origin_message"] == "a"
            old = store.save({"title": "Original relay setting", "body": "Relay | debounce = 45 seconds"})
            current = store.save({"title": "Current relay setting", "body": "Relay | debounce = 75 seconds"})
            ai.index_pending()
            conflict, = ai.knowledge.overview("default")["conflicts"]
            ai.knowledge.review("default", conflict["id"], "newer_current")
            hits = ai.search("default", "memories", "unrelated words", "", 10, 0, "hybrid")["items"]
            assert {hit["id"] for hit in hits} == {current["id"]}
            history = ai.search("default", "memories", "unrelated words", "", 10, 0, "hybrid", include_history=True)
            assert {hit["id"] for hit in history["items"]} == {old["id"], current["id"]}
            store.delete(old["id"])
            store.delete(current["id"])
        finally:
            ai.stop.set()
            ai.indexer.join(5)
        memory = {"title": "Persistence", "body": "SQLite", "source": "codex", "deduplicate": True, "origin": thread["id"]}
        created = store.save(memory)
        assert store.save({**memory, "source": "pi"})["id"] == created["id"]
        assert created["source"] == "codex"
        out = store.export()
        other = Store(Path(root) / "restored.db")
        other_id = other.capture(capture)["id"]
        merge = other.restore(out, "merge")
        assert merge["entries"] == 1 and merge["skipped_entries"] == 1
        assert other.get(created["id"])["origin"] == other_id
        store.delete(thread["id"])
        assert store.capture({**capture, "revision": 8})["reason"] == "deleted conversation"
        evidence_and_distillation(root, provider)
        print("Storage, Chinese recall, semantic passages, Space isolation, delta capture and persistent distillation passed")
        provider.shutdown()


if __name__ == "__main__":
    main()
