"""Real signed App reads and background jobs using synthetic model responses."""
from http.client import IncompleteRead
import json
from threading import Event
from unittest import TestCase, main, skipUnless
from unittest.mock import patch
from uuid import uuid4
from urllib.parse import urlencode

import coforge_login_smoke as login
from coforge_login_smoke import APP_PREFIX, exchange
from six_smoke import installed
from ledger import deep, hosted_search
from ledger.intelligence import ModelClient, ModelError


class FixtureModel(ModelClient):
    def __init__(self):
        super().__init__({"LEDGER_AI_URL": "https://fixture.test/v1", "LEDGER_EMBED_MODEL": "dense",
                          "LEDGER_CHAT_MODEL": "chat"})
        self.calls = []

    def post(self, path, data, timeout):
        self.calls.append(data)
        if path == "/embeddings":
            return {"data": [{"index": i, "embedding": [1, 0]} for i, _ in enumerate(data["input"])]}
        prompt, payload = [message["content"] for message in data["messages"]]
        if prompt == deep.RANK:
            rows = json.loads(payload)["rows"]
            result = [i for i, title, body, tags in rows if "审批" not in body][:10]
        else:
            result = {"entities": [], "relations": [], "claims": []}
        return {"choices": [{"message": {"content": json.dumps(result)}}]}


@skipUnless(installed, "requires requirements-deep6.txt")
class HostedSearch(TestCase):
    def setUp(self):
        ctx = login.BrowserLoginSmoke()
        self.addCleanup(ctx.doCleanups)
        ctx.setUp()
        self.catalog = ctx.catalog
        self.owner = ctx.browser("human-a")
        self.source, self.note = ctx.private_note(self.owner)
        self.a, self.b = [self.owner("", {"name": name, "kind": "shared"})["space"] for name in ("A", "B")]
        self.agent = str(uuid4())
        self.grant = {"kind": "app_agent", "member": self.agent, "role": "read"}
        self.models = {}
        for space in (self.a, self.b):
            self.owner(f"/{space}/members", self.grant)
            self.models[space] = FixtureModel()
            self.catalog.group_search[space] = hosted_search.GroupSearch(self.catalog, space, self.models[space])
        self.group = self.catalog.group_search[self.a]
        self.model = self.models[self.a]
        self.path = lambda space: f"/{space}/entries?" + urlencode({"q": "北京项目 长城 审批"})
        self.search = lambda space, suffix="": exchange(ctx.endpoint, APP_PREFIX + "/spaces" + self.path(space) + suffix,
                                             ctx.app_token(self.agent))

    def publish(self, group, note, body):
        url = f"/{self.source}/publications/{note}"
        data = {"target": group, "title": "北京项目", "body": body}
        preview = self.owner(url, data)
        return self.owner(url, {**data, "confirmation": preview["confirmation"]})["entry"]

    def test_conflicts_use_current_published_versions_only(self):
        other = self.catalog.store(self.source).save({"title": "Private", "body": "P"})["id"]
        self.publish(self.a, self.note, "北京项目的时间是周一。")
        self.publish(self.a, other, "北京项目的时间是周二。")
        self.group.tick()
        result = self.search(self.a)[1]["items"]
        self.assertEqual(len(result), 2)
        for item in result:
            self.assertIn("conflictWarning", item)
            self.assertEqual(item["conflictsWith"][0]["revision"], 1)
        self.publish(self.a, other, "北京项目的时间是周一。")
        for item in self.search(self.a)[1]["items"]:
            self.assertNotIn("conflictWarning", item)

    def test_actual_index_analysis_all_lanes_document_ces_and_scope(self):
        self.catalog.store(self.a).save({"title": "北京项目", "body": "UNPUBLISHED"})
        self.publish(self.b, self.note, "OTHER GROUP")
        self.catalog.group_search[self.b].tick()
        for i in range(10):
            note = self.catalog.store(self.source).save({"title": "Private", "body": str(i)})["id"]
            self.publish(self.a, note, f"北京项目 长城 交付 {i}" if i < 2 else f"北京项目 交付 {i}")
        extra = self.publish(self.a, self.note, "北京项目 长城 审批")
        self.assertEqual(self.search(self.a)[1]["fallback"], "index_incomplete")
        for _ in range(11):
            self.group.tick()
        with self.group.index.connect(write=True) as db:
            db.execute("UPDATE background_scans SET due=0")
        self.group.engine.background.run_pending()
        status, result = self.search(self.a)
        self.assertEqual(status, 200)
        self.assertEqual(result["mode"], "ces", result)
        self.assertEqual(result["background"]["analyzed"], 11)
        self.assertEqual(result["background"]["indexed"], 11)
        self.assertEqual(result["background"]["briefs"], 1)
        self.assertEqual(result["selection"], "replaced")
        self.assertIn(extra, [r["id"] for r in result["items"]])
        self.assertEqual(len(result["signal_counts"]), 6)
        self.assertTrue(all(result["signal_counts"].values()), result["signal_counts"])
        self.assertTrue(all(r["provenance"]["space"] == self.a for r in result["items"]))
        page = self.owner(self.path(self.a).replace("?", "?published=1&"))
        self.assertIn("provenance.entry", result.pop("read_hint"))
        self.assertEqual(page, result)
        for value in ("UNPUBLISHED", "Private", self.source, self.note, "OTHER GROUP", self.b):
            self.assertNotIn(value, json.dumps([self.model.calls, result]))
        print("Signals", result["signal_counts"], "CES", result["selection"], result["background"])

    def test_revoke_during_query_and_refresh_revision(self):
        self.publish(self.a, self.note, "北京项目 old")
        self.publish(self.b, self.note, "北京项目 B")
        self.group.tick()
        self.catalog.group_search[self.b].tick()
        embed = self.model.embed

        def edit(texts):
            self.publish(self.a, self.note, "北京项目 new")
            return embed(texts)
        with patch.object(self.model, "embed", side_effect=edit):
            self.assertEqual(self.search(self.a)[0], 409)
        self.group.tick()
        self.assertEqual(self.search(self.a)[1]["items"][0]["provenance"]["revision"], 2)

        def revoke(texts):
            self.owner(f"/{self.a}/members", {**self.grant, "role": None})
            return embed(texts)
        with patch.object(self.model, "embed", side_effect=revoke):
            self.assertEqual(self.search(self.a)[0], 403)
        self.assertEqual(self.search(self.a)[0], 403)
        self.assertEqual(self.search(self.b)[1]["items"][0]["excerpt"], "北京项目 B")

    def test_paging_freezes_order_and_keyword_fallback_until_restart(self):
        for n in range(12):
            note = self.catalog.store(self.source).save({"title": "Private", "body": str(n)})["id"]
            self.publish(self.a, note, f"北京项目 长城 审批 {n}")
        for suffix in ("", "&limit=50"):
            page = self.search(self.a, suffix)[1]
            self.assertEqual((page["mode"], len(page["items"]), page["next_offset"]), ("keyword", 10, 10))
        first = self.search(self.a, "&limit=10")[1]
        self.assertEqual(first["next_offset"], 10)
        for _ in range(2):
            self.group.tick()
        second = self.search(self.a, "&limit=10&offset=10")[1]
        self.assertEqual((second["mode"], len(second["items"])), ("keyword", 2))
        ranks = [json.dumps(list(range(10))), json.dumps(list(reversed(range(10))))]
        with patch.object(self.model, "chat", side_effect=ranks) as chat:
            first = self.search(self.a, "&limit=5")[1]
            second = self.search(self.a, "&limit=5&offset=5")[1]
            self.assertEqual(len({i["id"] for i in first["items"] + second["items"]}), 10)
            self.assertIsNone(second["next_offset"])
            chat.assert_called_once()
        self.publish(self.a, self.note, "Changed")
        self.assertEqual(self.search(self.a, "&limit=5&offset=5")[0], 409)

    def test_dimension_mismatch_is_not_a_zero_score(self):
        self.publish(self.a, self.note, "北京项目 长城 审批")
        self.group.tick()
        with patch.object(self.model, "embed", return_value=[[1, 0, 0]]):
            page = self.search(self.a)[1]
            self.assertEqual((page["mode"], page.get("fallback")), ("keyword", "dimension_mismatch"))
        with patch.object(self.model, "embed", return_value=[[0, 1]]):
            page = self.search(self.a)[1]
            self.assertEqual(page["signal_counts"]["vector"], 0)
            self.assertEqual((page["mode"], page["selection"]), ("deep6", "insufficient"))

    def test_generated_topic_is_internal_and_does_not_block_later_publications(self):
        ids = []
        for n in range(3):
            note = self.catalog.store(self.source).save({"title": "Private", "body": str(n)})["id"]
            ids.append(self.publish(self.a, note, f"北京项目 长城 审批 {n}"))
        self.group.tick()
        with patch.object(self.model, "chat", return_value="INTERNAL TOPIC [1] [2] [3]"):
            self.group.engine.synthesize_topic({"title": "Summary", "sources": ids})
        self.publish(self.a, self.note, "北京项目 长城 审批 fourth")
        embed = self.model.embed

        def reject_internal(texts):
            if any("INTERNAL TOPIC" in text for text in texts):
                raise ModelError("Internal topic leaked to embeddings")
            return embed(texts)

        with patch.object(self.model, "embed", side_effect=reject_internal):
            self.group.tick()
        self.assertEqual(self.group.progress()["indexed"], 4)
        status, result = self.search(self.a)
        self.assertEqual((status, result["mode"]), (200, "deep6"))
        self.assertEqual(len(result["items"]), 4)
        self.assertNotIn("INTERNAL TOPIC", json.dumps([self.model.calls, result]))

    def test_partial_http_200_falls_back_and_scheduler_continues(self):
        self.publish(self.a, self.note, "北京项目 长城 审批")
        self.publish(self.b, self.note, "北京项目 B")
        self.group.tick()
        second = self.catalog.group_search[self.b]
        stop = Event()

        advance = second.tick

        def finish_round():
            advance()
            stop.set()

        with patch.object(self.model, "post", ModelClient.post.__get__(self.model)), \
                patch("urllib.request.build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.read.side_effect = IncompleteRead(b"{", 9)
            status, page = self.search(self.a)
            self.assertEqual((status, page["mode"], page["fallback"]), (200, "keyword", "model_error"))
            self.assertEqual(len(page["items"]), 1)
            self.publish(self.a, self.note, "北京项目 更新")
            with patch.object(second, "tick", side_effect=finish_round) as tick:
                with self.assertLogs(level="WARNING"):
                    hosted_search.serve(self.catalog.group_search, stop)
                tick.assert_called_once()
                self.assertEqual(second.progress()["indexed"], 1)
            self.assertEqual(self.group.progress()["indexed"], 0)
        self.group.tick()
        self.assertEqual(self.group.progress()["indexed"], 1)

    def test_model_outage_and_bad_config(self):
        self.publish(self.a, self.note, "北京项目 长城 审批")
        self.group.tick()
        with patch.object(self.model, "embed", side_effect=ModelError("provider unavailable")):
            status, result = self.search(self.a)
            self.assertEqual((status, result["mode"], result["fallback"]), (200, "keyword", "model_error"))
            self.assertEqual(len(result["items"]), 1)
        with self.assertRaises(ValueError):
            hosted_search.GroupSearch(self.catalog, self.source, self.model)
        file = self.catalog.root / "config.json"
        settings = {"LEDGER_AI_URL": "https://chat.test/v1", "LEDGER_CHAT_MODEL": "chat",
                    "LEDGER_EMBED_URL": "https://embed.test/v1", "LEDGER_EMBED_MODEL": "dense"}
        file.write_text(json.dumps({"groups": [self.a], "models": settings}))
        with self.assertRaises(SystemExit):
            hosted_search.configure(self.catalog, file)
        settings["LEDGER_EMBED_KEY"] = ""
        file.write_text(json.dumps({"groups": [self.a], "models": settings}))
        self.assertEqual(list(hosted_search.configure(self.catalog, file)), [self.a])


if __name__ == "__main__":
    main()
