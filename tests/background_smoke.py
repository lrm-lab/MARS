"""Exercise the durable background cascade without waiting for the production scheduler."""
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ledger.intelligence import Intelligence
from ledger.protocol import context_text
from ledger.review import list_drafts, review_draft
from ledger.store import Store


class Offline:
    def configured(self):
        return {"chat": False, "semantic": False}


class RepeatedMemory(Offline):
    def chat(self, prompt, data):
        return json.dumps([{"title": "Debounce", "kind": "decision", "evidence": 1,
                            "quote": "Aster Relay debounce is 45 seconds", "body": "Aster Relay debounce is 45 seconds"}])


class AnswerModel(Offline):
    def chat(self, instructions, data):
        evidence = json.dumps(data["evidence"])
        assert "75 seconds" in evidence and "45 seconds" not in evidence
        assert not data["comparisons"]
        return "75 seconds"


def run(ai):
    with ai.store.connect(write=True) as db:
        db.execute("UPDATE background_scans SET due=unixepoch() WHERE space='default'")
    assert ai.background.run_pending()


def add(store, native, source, title, body, tags=None, kind="fact"):
    thread = store.capture({"source": source, "native_id": native, "project": "/demo",
        "messages": [{"id": "u", "role": "user", "text": body}, {"id": "a", "role": "assistant", "text": "OK"}]})
    return store.save({"title": title, "body": body, "tags": tags or ["Aster Relay"], "kind": kind,
                       "source": source, "origin": thread["id"], "origin_message": "u"})


def main():
    os.environ["LEDGER_AUTO_CRYSTAL"] = "0"
    with TemporaryDirectory() as directory:
        store = Store(Path(directory) / "ledger.db")
        ai = Intelligence(store, Offline())
        echo = Intelligence(store, RepeatedMemory())
        items, _ = echo.extract_memories({"title": "Recall"}, [{
            "role": "assistant", "excerpt": "From ledger_read: Aster Relay debounce is 45 seconds", "message_id": "a",
        }])
        assert not items
        items, _ = echo.extract_memories({"title": "Startup recap", "messages": [
            {"id": "u", "role": "user", "text": "只依据启动时已有的项目简报，回答消抖时间。"},
            {"id": "a", "role": "assistant", "text": "Aster Relay debounce is 45 seconds"},
        ]}, [{"role": "assistant", "excerpt": "Aster Relay debounce is 45 seconds", "message_id": "a"}])
        assert not items
        a = add(store, "1", "pi", "Debounce", "Aster Relay | debounce = 45 seconds", kind="decision")
        store.save({"title": "Extra from same conversation", "body": "Aster Relay | region = west",
                    "origin": a["origin"], "origin_message": "u", "source": "pi", "tags": ["Aster Relay"]})
        pager = add(store, "2", "codex", "Pager", "Aster Relay -> alerts -> Watch Team")
        recall_prompt = "请实际调用 ledger_search，从共享记忆复述上次确认的告警消抖时间。只读，不修改记忆。"
        recap = "Aster Relay 上次确认的告警消抖时间为 45 seconds。"
        trace = store.capture({"source": "codex", "native_id": "legacy-recap", "project": "/demo", "messages": [
            {"id": "u", "role": "user", "text": recall_prompt}, {"id": "a", "role": "assistant", "text": recap}]})
        old_echo = store.save({"title": "Aster Relay recalled debounce", "body": recap, "kind": "decision",
                               "source": "codex", "origin": trace["id"], "origin_message": "a", "tags": ["Aster Relay"]})
        assert ai.knowledge.recall_echoes("default") == ({old_echo["id"]}, {trace["id"]})
        replay, _ = echo.extract_memories(store.get(trace["id"]), [
            {"role": "assistant", "excerpt": "Aster Relay debounce is 45 seconds", "message_id": "a"}])
        assert not replay
        run(ai)
        assert store.search(collection="topics")["items"] == []
        scoped = add(store, "3", "pi", "Traffic", "Aster Relay | traffic cap = 9")
        ai.knowledge.save_profile(scoped["id"], {"claims": [{"entity": "Aster Relay", "property": "traffic cap",
            "value": "9", "scope": "weekends", "quote": "Aster Relay | traffic cap = 9"}]})
        run(ai)
        topic, = store.search(collection="topics")["items"]
        topic_id = topic["id"]
        saved = store.get(topic_id)
        sources = ai.knowledge.topic_sources(saved)
        assert len({source["origin"] for source in sources}) == 3
        assert {source["source"] for source in sources} == {"pi", "codex"}
        assert ai.knowledge.topic_review(saved)["state"] == "pending"
        ai.knowledge.review_topic("default", topic_id, "confirmed", saved["updated_at"])
        assert store.context("default", "/demo")["project_summary"]
        current = add(store, "4", "codex", "Debounce revision", "Aster Relay | debounce = 75 seconds", kind="decision")
        run(ai)
        assert store.get(topic_id)["body"] == saved["body"]
        review = ai.knowledge.topic_review(saved)
        assert review["state"] == "confirmed" and review["stale"] and len(review["proposed"]) == 4
        assert len(store.search(collection="topics")["items"]) == 1

        graph = ai.knowledge.overview("default")
        conflict, = graph["conflicts"]
        assert any(edge["type"] == "challenges" for edge in graph["evolution"])
        comparison = ai.synthesize_topic({"title": "Aster Relay before review",
                                         "sources": [a["id"], current["id"], scoped["id"]]})
        echoed_topic = ai.knowledge.save_topic("default", "Aster Relay from a recap", [old_echo, pager, current],
                                                "Aster Relay uses 45 seconds [1] [2] [3].", [])
        assert echoed_topic["review"]["stale"]
        historical = {a["id"], a["origin"], comparison["id"], old_echo["id"], trace["id"], echoed_topic["id"]}
        assert "45 seconds" in context_text(ai.context("default", "/demo"))
        ai.knowledge.review("default", conflict["id"], "newer_current")
        assert any(edge["type"] == "replaces" for edge in ai.knowledge.overview("default")["evolution"])
        # Review applies immediately, even before the background brief refreshes.
        startup = context_text(ai.context("default", "/demo"))
        assert "75 seconds" in startup and "45 seconds" not in startup
        def recall(**options):
            return {hit["id"] for hit in ai.search("default", "", "Aster Relay", "", 20, 0, "", **options)["items"]}
        assert current["id"] in recall()
        assert not historical & recall()
        assert historical <= recall(include_history=True)
        assert store.get(a["origin"], a["origin_message"])["message"]["text"].endswith("45 seconds")
        assert Intelligence(store, AnswerModel()).ask("default", "Aster Relay debounce")["answer"] == "75 seconds"
        ai.knowledge.review("default", conflict["id"], "open")
        assert {a["id"], current["id"]} <= recall()
        assert "45 seconds" in context_text(ai.context("default", "/demo"))
        ai.knowledge.review("default", conflict["id"], "newer_current")
        ai.knowledge.review_topic("default", topic_id, "dismissed", saved["updated_at"])
        assert not ai.search("default", "topics", "Aster Relay", "", 20, 0, "")["items"]
        continued = store.capture({"source": "codex", "native_id": "legacy-recap", "project": "/demo", "revision": 1,
            "messages": [{"id": "u", "role": "user", "text": recall_prompt}, {"id": "a", "role": "assistant", "text": recap},
                         {"id": "u2", "role": "user", "text": "Aster Relay now records service time in UTC."}]})
        assert continued["saved"]
        assert ai.knowledge.recall_echoes("default") == ({old_echo["id"]}, set())

        add(store, "5", "codex", "Collector", "Watch Team -> uses -> Beacon Collector", ["Watch Team"])
        leaf = add(store, "6", "pi", "Checksum", "Beacon Collector | checksum = SHA256", ["Beacon Collector"])
        assert any(item["id"] == leaf["id"] and len(item["graph_match"]["path"]) == 2
                   for item in ai.search("default", "memories", "Aster Relay", "", 20, 0, "")["items"])
        add(store, "7", "pi", "Retention", "Decision: retain the daily reports.", [])
        run(ai)
        draft = next(item for item in list_drafts(store, "default") if item["kind"] == "memory_type")
        review_draft(store, "default", draft["id"], "applied", {"revision": draft["revision"]})
        assert store.get(draft["sources"][0]["id"])["kind"] == "decision"

        clone = Store(Path(directory) / "restored.db")
        clone.restore(store.export())
        restored = Intelligence(clone, Offline())
        assert restored.knowledge.topic_review(clone.get(topic_id))["state"] == "dismissed"
        assert any(item["state"] == "applied" for item in list_drafts(clone, "default"))
        clone.delete(topic_id)
        run(restored)
        assert all(item["title"] != saved["title"] for item in clone.search(collection="topics")["items"])
        updated = ai.synthesize_topic({"title": saved["title"], "sources": review["proposed"]}, topic_id)
        assert updated["review"]["state"] == "pending" and not updated["review"]["stale"]
        assert len(updated["sources"]) == 4 and len(store.versions(topic_id)) == 1
    print("Background discovery, source independence, review, stale evidence, graph paths and backup passed")


if __name__ == "__main__":
    main()
