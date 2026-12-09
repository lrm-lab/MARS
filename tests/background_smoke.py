"""Exercise the durable background cascade without waiting for the production scheduler."""
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ledger.intelligence import Intelligence
from ledger.review import list_drafts, review_draft
from ledger.store import Store


class Offline:
    def configured(self):
        return {"chat": False, "semantic": False}


class RepeatedMemory(Offline):
    def chat(self, prompt, data):
        return json.dumps([{"title": "Debounce", "kind": "decision", "evidence": 1,
                            "quote": "Aster Relay debounce is 45 seconds", "body": "Aster Relay debounce is 45 seconds"}])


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
        a = add(store, "1", "pi", "Debounce", "Aster Relay | debounce = 45 seconds")
        store.save({"title": "Extra from same conversation", "body": "Aster Relay | region = west",
                    "origin": a["origin"], "origin_message": "u", "source": "pi", "tags": ["Aster Relay"]})
        add(store, "2", "codex", "Pager", "Aster Relay -> alerts -> Watch Team")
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
        add(store, "4", "codex", "Debounce revision", "Aster Relay | debounce = 75 seconds")
        run(ai)
        assert store.get(topic_id)["body"] == saved["body"]
        review = ai.knowledge.topic_review(saved)
        assert review["state"] == "confirmed" and review["stale"] and len(review["proposed"]) == 4
        assert len(store.search(collection="topics")["items"]) == 1

        graph = ai.knowledge.overview("default")
        conflict, = graph["conflicts"]
        assert any(edge["type"] == "challenges" for edge in graph["evolution"])
        ai.knowledge.review("default", conflict["id"], "newer_current")
        assert any(edge["type"] == "replaces" for edge in ai.knowledge.overview("default")["evolution"])
        ai.knowledge.review_topic("default", topic_id, "dismissed", saved["updated_at"])
        assert not ai.search("default", "topics", "Aster Relay", "", 20, 0, "")["items"]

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
