"""Exercise graph recall, scoped conflict review, topic synthesis and backup."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger.intelligence import Intelligence, ModelError
from ledger.store import Store


class TopicModel:
    invalid = False

    def configured(self):
        return {"chat": True, "semantic": False}

    def chat(self, instructions, data):
        if "known_entities" in data:
            return json.dumps({"entities": [{"name": "Workshop", "aliases": ["Studio"]}], "relations": [],
                "claims": [{"entity": "Workshop", "property": "schedule", "value": "daily",
                            "quote": "fabricated" if self.invalid else "The workshop runs daily."}]})
        return "Daily workshop [1], staffed on weekdays [2], with audio archiving [3]." if not self.invalid else "Missing sources [1]."


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "knowledge.db")
        store.save_space({"id": "work", "name": "Work"})
        store.save_space({"id": "other", "name": "Other"})

        def remember(title, body, *, source="pi", space="work", knowledge=None):
            snapshot = store.capture({"source": source, "native_id": title, "space": space, "project": "/shared",
                "revision": 1, "messages": [{"id": "question", "role": "user", "text": "What did we decide?"},
                                           {"id": "answer", "role": "assistant", "text": body}]})
            payload = {"title": title, "body": body, "space": space, "source": source, "kind": "decision",
                       "origin": snapshot["id"], "origin_message": "answer"}
            if knowledge:
                payload["knowledge"] = knowledge
            return store.save(payload)

        link = remember("Backend dependency", "The billing service depends on a relational store.", knowledge={
            "entities": [{"name": "PostgreSQL", "aliases": ["PG", "Postgres"]}],
            "relations": [{"subject": "Billing", "relation": "depends on", "object": "PostgreSQL",
                           "quote": "depends on a relational store"}]})
        rollout = remember("Canary rollout", "Use 20 percent during the first day.", source="codex", knowledge={
            "entities": [{"name": "Billing"}]})
        pruned = remember("Restricted record", "Do not surface this record in Work.", space="other", knowledge={
            "entities": [{"name": "PostgreSQL", "aliases": ["PG"]}]})
        ai = Intelligence(store, auto_distill=False)
        hits = ai.search("work", "memories", "Could you recall our PG history?", "", 10, 0, "keyword")["items"]
        assert {item["id"] for item in hits} == {link["id"], rollout["id"]}
        via = next(item for item in hits if item["id"] == rollout["id"])["graph_match"]
        assert via["via"] == "PostgreSQL" and via["source_id"] == link["id"] and pruned["id"] not in {h["id"] for h in hits}

        old = remember("First retention value", "Redis | TTL = 10 min")
        new = remember("New retention value", "Redis 的 TTL 改为 20 分钟。", source="codex")
        checks = remember("Retention deployment checks", "Redis | Verification = inspect staging keys before rollout")
        same = remember("Equivalent retention", "Redis | TTL = 600 秒")
        remember("Staging exception", "Isolated staging has a shorter timeout.", knowledge={"claims": [
            {"entity": "Redis", "property": "TTL", "value": "1 min", "scope": "staging"}]})
        overview = ai.knowledge.overview("work")
        pairs = overview["conflicts"]
        assert len(pairs) == 2 and all(new["id"] in (pair["older"]["id"], pair["newer"]["id"]) for pair in pairs), pairs
        pair = next(pair for pair in pairs if pair["older"]["id"] == old["id"])
        assert pair["newer"]["id"] == new["id"] and pair["resolution"] == "open"
        assert any(candidate["title"] == "Redis" and len(candidate["sources"]) >= 3 for candidate in overview["suggestions"])
        assert not any({old["id"], same["id"]} == {pair["older"]["id"], pair["newer"]["id"]} for pair in pairs)

        requested = {"space": "work", "title": "Retention reference", "sources": [old["id"], new["id"], checks["id"]]}
        topic = ai.synthesize_topic(requested)
        assert all(f"[{index}]" in topic["body"] for index in (1, 2, 3)) and "待核对" in topic["body"]
        assert [item["status"] for item in topic["sources"]] == ["current"] * 3
        assert [item["origin_message"] for item in topic["sources"]] == ["answer"] * 3
        result = ai.search("work", "topics", "Redis", "", 12, 0, "keyword")
        assert result["items"][0]["id"] == topic["id"]
        decided = ai.knowledge.review("work", pair["id"], "newer_current")
        assert decided["resolution"] == "newer_current"
        assert ai.knowledge.topic_sources(topic)[0]["status"] == "changed"
        topic = ai.synthesize_topic({**requested, "sources": list(reversed(requested["sources"]))}, topic["id"])
        assert "现行值见较新来源" in topic["body"] and len(store.versions(topic["id"])) == 1
        assert [item["id"] for item in topic["sources"]] == list(reversed(requested["sources"]))
        topic = ai.knowledge.restore_topic_version("work", topic["id"], 1)
        assert [item["id"] for item in topic["sources"]] == requested["sources"] and "待核对" in topic["body"]
        store.save({"body": "Redis | Verification = inspect production keys before rollout"}, checks["id"])
        assert ai.knowledge.topic_sources(topic)[2]["status"] == "changed"

        restored = Store(Path(tmp) / "restored.db")
        restored.restore(store.export())
        restored_ai = Intelligence(restored, auto_distill=False)
        assert any(item["resolution"] == "newer_current" for item in restored_ai.knowledge.overview("work")["conflicts"])
        assert restored_ai.knowledge.topic_sources(restored.get(topic["id"]))[2]["status"] == "changed"
        assert restored_ai.search("work", "memories", "PG", "", 8, 0, "keyword")["items"]
        restored.delete(checks["id"])
        assert restored_ai.knowledge.topic_sources(restored.get(topic["id"]))[2]["status"] == "missing"

        model = TopicModel()
        agent = Intelligence(store, model, auto_distill=False)
        workshop = remember("Workshop timing", "The workshop runs daily.")
        staffed = remember("Workshop coverage", "Staffed during weekdays.")
        archive = remember("Workshop archive", "The workshop archives audio.")
        assert agent.analyze_memory(workshop["id"])["claims"][0]["value"] == "daily"
        assert agent.search("work", "memories", "Studio", "", 5, 0, "keyword")["items"][0]["id"] == workshop["id"]
        proposal = {"space": "work", "title": "Workshop guide", "sources": [workshop["id"], staffed["id"], archive["id"]]}
        assert len(agent.synthesize_topic(proposal)["sources"]) == 3
        model.invalid = True
        try:
            agent.analyze_memory(workshop["id"])
        except ValueError:
            pass
        else:
            raise AssertionError("A fabricated quote was accepted")
        try:
            agent.synthesize_topic(proposal)
        except ModelError:
            pass
        else:
            raise AssertionError("An incomplete topic was accepted")
        check(len(store.search("work", "topics")["items"]) == 2, "Failed synthesis changed saved topics")

        mixed = remember("RelayA still uses 45 seconds", "RelayA | debounce = 45 seconds\nRelayB | debounce = 20 seconds")
        corroboration = remember("Earlier RelayA corroboration", "RelayA | debounce = 45 秒")
        revised = remember("Revised RelayA", "RelayA | debounce = 75 seconds")
        conflict = next(pair for pair in ai.knowledge.overview("work")["conflicts"]
                        if pair["older"]["id"] == mixed["id"] and pair["newer"]["id"] == revised["id"])
        ai.knowledge.review("work", conflict["id"], "newer_current")
        recall = ai.search("work", "memories", "RelayB", "", 10, 0, "keyword")["items"]
        retained = next(hit for hit in recall if hit["id"] == mixed["id"])
        assert "20 seconds" in retained["excerpt"] and "45 seconds" not in retained["title"] + retained["excerpt"]
        assert corroboration["id"] not in {hit["id"] for hit in ai.search("work", "memories", "RelayA", "", 10, 0, "")["items"]}
        later = remember("Reopened RelayA setting", "RelayA | debounce = 45 sec")
        hits = ai.search("work", "memories", "RelayA", "", 10, 0, "")["items"]
        assert any(hit["id"] == later["id"] and any(pair["resolution"] == "open" for pair in hit["conflicts"])
                   for hit in hits)
    print("Knowledge passed: alias and relation recall, conflict scope and review, source-backed topics, stale citations, backups, model validation")


if __name__ == "__main__":
    main()
