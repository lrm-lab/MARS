"""Two disposable conversations, real storage, synthetic messages and inference."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import main, skipUnless
from unittest.mock import patch
from uuid import uuid4

from private_startup_smoke import OwnerFixture, save, setup_profile, startup
from hosted_search_smoke import FixtureModel, installed
from ledger import private_capture as capture
from ledger import private_recall as recall
from ledger.private_owner import LocalOwner


class Retention(OwnerFixture):
    def setUp(self):
        super().setUp()
        self.cfg = setup_profile(self)
        self.profile = self.root / "profile"
        self.folder = self.root / "sessions"
        self.folder.mkdir(mode=0o700)
        self.a, self.b = str(uuid4()), str(uuid4())
        self.runtime = self.cfg["runtime"] = dict(
            tools=True, capture=True, sessionsRoot={"codex": str(self.folder)},
            sourceSessions={"codex": [self.a, self.b]}, backupSessions={"codex": [self.b]})
        save(self.profile, self.cfg)
        self.enterContext(patch.dict(os.environ, MARS_PRIVATE_STARTUP=str(self.profile), LEDGER_CAPTURE="1"))

    def write(self, session, prompts):
        path = self.folder / (session + ".jsonl")
        rows = [dict(type="session_meta", payload=dict(id=session, cwd=str(self.root)))]
        for i, prompt in enumerate(prompts):
            for role, text in [("user", prompt), ("assistant", "AssistantOnly-" + session)]:
                rows.append(dict(type="response_item", timestamp=f"2026-12-01T10:{i:02d}:00Z",
                                 payload=dict(type="message", role=role, content=text)))
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
        return path

    def put(self, session, *prompts):
        return recall.capture("codex", session, str(self.root), self.write(session, prompts))

    def tool(self, name, **kw):
        return recall.tool("codex", self.a, str(self.root), "ledger_" + name, kw)

    def hit(self, query="周报"):
        return self.tool("search", query=query)["items"][0]

    def backup(self, session):
        return capture.backup_snapshot(self.profile, "codex", session, str(self.root))

    def test_explicit_revision_grant_and_private_history(self):
        self.tool("remember", title="客户周报", body="周一提交")
        first = self.hit()
        old = self.tool("read", id=first["id"])
        args = dict(id=old["id"], expected_version=old["version"], action="correct", reason="新决定", body="周五提交")
        with self.assertRaises(PermissionError):
            self.tool("revise", **args)
        self.runtime["revisions"] = True
        save(self.profile, self.cfg)
        receipt = self.tool("revise", **args)
        second = self.tool("read", id=self.hit()["id"])
        self.assertEqual((second["version"], second["body"]), (receipt["version"], "周五提交"))
        with self.assertRaises(KeyError):
            self.tool("revise", **args)
        self.tool("revise", id=second["id"], expected_version=second["version"], action="withdraw", reason="撤回")
        self.assertFalse(self.tool("search", query="周报")["items"])
        past = self.tool("search", query="周一", include_history=True)["items"][0]
        self.assertEqual(past["head_state"], "withdrawn")
        self.assertEqual(self.tool("read", id=past["id"], version=past["version"])["body"], "周一提交")
        with self.assertRaises(ValueError):
            self.tool("read", id=past["id"], version=past["version"], original=True)
        self.runtime["revisions"] = False
        save(self.profile, self.cfg)
        with self.assertRaises(PermissionError):
            self.tool("search", query="周报", include_history=True)

    def test_only_selected_conversation(self):
        logs = StringIO()
        with redirect_stderr(logs), redirect_stdout(logs):
            self.assertTrue(self.put(self.a, "以后周报用中文。OnlyDiscardA"))
            self.assertTrue(self.put(self.b, "OnlyBackupB", "决定：银河项目周四发布。"))
            self.put(self.b, "OnlyBackupB", "决定：银河项目周四发布。")
        self.assertFalse(logs.getvalue())
        self.assertIn("以后周报用中文", startup(self.profile, "codex", str(uuid4()), str(self.root)))
        with self.assertRaises(PermissionError):
            self.backup(self.a)
        self.assertEqual(len(self.backup(self.b)), 4)
        self.assertEqual(self.backup(self.b)[0]["text"], "OnlyBackupB")
        raw = b"".join(f.read_bytes() for f in self.data.rglob("*") if f.is_file())
        for value in ["OnlyDiscardA", "AssistantOnly-" + self.a]:
            self.assertNotIn(value.encode(), raw)
        self.assertIn(b"OnlyBackupB", raw)
        self.assertEqual(len(self.memory("list")["entries"]), 2)
        self.assertNotIn("OnlyBackupB", self.tool("working_memory")["text"])
        self.assertFalse(self.tool("search", query="OnlyBackupB")["items"])
        self.runtime["backupSessions"] = {}
        save(self.profile, self.cfg)
        self.put(self.b, "OnlyBackupB", "决定：银河项目周四发布。", "OnlyDiscardB")
        with self.assertRaises(PermissionError):
            self.backup(self.b)
        self.runtime["backupSessions"] = {"codex": [self.b]}
        save(self.profile, self.cfg)
        self.assertEqual(len(self.backup(self.b)), 4)

    def test_owner_export_and_no_grant_by_tool(self):
        self.put(self.b, "重要：银河项目周报。BackupMarker")
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        cmd = [sys.executable, "-m", "ledger.private_capture", str(self.profile), "codex"]
        result = subprocess.run([*cmd, self.b], cwd=self.root, env=env, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout)["source"], "backup")
        self.assertIn(b"BackupMarker", result.stdout)
        other = subprocess.run([*cmd, self.a], cwd=self.root, env=env, capture_output=True)
        self.assertNotEqual(other.returncode, 0)
        self.assertNotIn(b"BackupMarker", other.stderr + other.stdout)
        with self.assertRaises(ValueError):
            self.tool("backup", session=self.b)

    def test_followup_emphasis_never_reads_unseen_history(self):
        self.runtime.pop("backupSessions")
        save(self.profile, self.cfg)
        self.assertFalse(self.put(self.a, "客户周报不写报价"))
        self.assertFalse(self.put(self.b, "此前没有授权的内容", "这个事情很重要"))
        self.assertTrue(self.put(self.a, "客户周报不写报价", "这个事情很重要"))
        self.assertEqual(self.tool("read", id=self.hit()["id"], original=True)["message"]["text"],
                         "客户周报不写报价")
        self.assertFalse(self.put(self.a, "客户周报不写报价", "这个事情很重要"))
        self.assertEqual(len(self.memory("list")["entries"]), 1)
        self.assertFalse(self.put(self.a, "不要记录这个细节"))
        self.assertFalse(self.put(self.a, "不要记录这个细节", "这个事情很重要"))

    def test_revoke_before_commit(self):
        def revoke(*args):
            capture.capture_turn(*args)
            self.runtime["backupSessions"] = {}
            save(self.profile, self.cfg)
        with patch.object(recall, "capture_turn", side_effect=revoke), self.assertRaises(PermissionError):
            self.put(self.b, "重要：客户周报。Discard")
        self.runtime["backupSessions"] = {"codex": [self.b]}
        save(self.profile, self.cfg)
        self.assertFalse(self.memory("list")["entries"])
        with self.assertRaises(KeyError):
            self.backup(self.b)

    def test_live_lookup_and_no_backup_substitution(self):
        self.put(self.b, "客户周报别放报价，内部成本表要保留。这很重要。OnlyBackupB")
        row = self.hit()
        self.assertEqual(row["signal"], "correction")
        self.assertIn("内部成本表", self.tool("read", id=row["id"])["body"])
        self.assertNotIn("OnlyBackupB", str(self.tool("read", id=row["id"])))
        def read():
            return self.tool("read", id=row["id"], original=True)
        self.assertIn("OnlyBackupB", read()["message"]["text"])
        path = self.write(self.b, ["已改原文"])
        self.assertEqual(read(), dict(status="changed"))
        path.rename(self.folder / "moved.jsonl")
        self.assertEqual(read(), dict(status="missing"))
        self.assertEqual(len(self.backup(self.b)), 2)
        self.runtime["sourceSessions"] = {}
        save(self.profile, self.cfg)
        self.assertEqual(read(), dict(status="denied"))
        self.assertEqual(len(self.backup(self.b)), 2)

    def test_inflight_source_revocation(self):
        self.put(self.b, "重要：保留周报")
        hit = self.hit()
        def revoke(*args):
            value = capture.original(*args)
            self.assertEqual(value["status"], "available")
            self.runtime.pop("sourceSessions")
            save(self.profile, self.cfg)
            return value
        with patch.object(recall, "original", side_effect=revoke), self.assertRaises(PermissionError):
            self.tool("read", id=hit["id"], original=True)
        self.assertEqual(self.tool("read", id=hit["id"], original=True), dict(status="denied"))

    def test_live_change_during_read(self):
        self.put(self.a, "以后周报用中文")
        hit = self.hit()
        def rewrite(*args):
            result = recall.read_transcript(*args)
            self.write(self.a, ["different"])
            return result
        with patch.object(capture, "read_transcript", side_effect=rewrite):
            self.assertEqual(self.tool("read", id=hit["id"], original=True), dict(status="changed"))

    def test_scope_and_archive(self):
        scope = str(uuid4())
        self.cfg["sessions"] = {"codex": {self.a: [scope], self.b: [scope]}}
        save(self.profile, self.cfg)
        self.put(self.b, "以后周报用中文")
        hit = self.hit()
        with self.assertRaises(KeyError):
            recall.tool("codex", str(uuid4()), str(self.root), "ledger_read", dict(id=hit["id"], original=True))
        self.memory("archive", key=hit["key"], revision=hit["revision"])
        self.put(self.b, "以后周报用中文")
        self.assertFalse(self.tool("search", query="周报")["items"])
        with self.assertRaises(KeyError):
            self.tool("read", id=hit["id"], original=True)
        self.cfg["sessions"] = {}
        save(self.profile, self.cfg)
        with self.assertRaises(KeyError):
            self.backup(self.b)
        with self.assertRaises(PermissionError):
            self.put(self.b, "重要：周报")

    def test_legacy_turns_do_not_enter_candidates(self):
        owner = LocalOwner(self.data, self.root, self.cfg["binding"])
        with owner.session(startup=True):
            with owner.bound(self.cfg["space"]).store.connect(write=True) as db:
                db.execute("CREATE TABLE private_turns(body TEXT)")
                db.execute("INSERT INTO private_turns VALUES('OldRawOnly')")
        self.put(self.a, "决定：周报推迟。DiscardMe")
        self.assertFalse(self.tool("search", query="OldRawOnly")["items"])
        with owner.session(startup=True):
            with owner.bound(self.cfg["space"]).store.connect() as db:
                self.assertEqual(db.execute("SELECT body FROM private_turns").fetchone()[0], "OldRawOnly")

    def test_no_implicit_grants(self):
        for wrong in [True, "*", {"codex": "*"}, {"pi": ["*"]}, {"other": [self.a]}]:
            self.runtime["sourceSessions"] = wrong
            save(self.profile, self.cfg)
            with self.assertRaises(ValueError):
                self.put(self.a, "重要：周报")
        self.runtime.pop("sourceSessions")
        self.runtime.pop("backupSessions")
        save(self.profile, self.cfg)
        self.put(self.a, "重要：客户周报")
        self.assertEqual(self.tool("read", id=self.hit()["id"], original=True), dict(status="denied"))
        with self.assertRaises(PermissionError):
            self.backup(self.a)

    def test_informal_phrases(self):
        for phrase in ["两个方案都还没决定", "还没决定什么时候上线", "这次先发中文，下次再决定",
                       "以后都按这个来。", "以后就照这样吧。", "No decision yet.",
                       "别记录，重要事情不能外传。", "不要把这件事记下来。重要：周报"]:
            self.assertFalse(capture.highlights(phrase), phrase)
        for phrase, signal in [
            ("不要把客户电话写在周报里。", "correction"),
            ("周二定了，客户周报去掉报价。周五才补录。", "decision"),
            ("客户邮件用英文，内部邮件用中文。这个很重要。", "important"),
            ("以后周报都用中文，临时编号 ABC 明天过期。", "preference"),
        ]:
            value = capture.highlights(phrase)
            self.assertEqual(value[0][0], signal, phrase)
            self.assertNotIn("ABC", str(value))
        self.assertEqual(capture.highlights("决定：A方案。" * 2 + "以后周报用中文。"),
                         [("decision", "decision", "A方案"), ("preference", "preference", "以后周报用中文")])

    def test_durable_spans_and_exceptions(self):
        base = "以后周报使用中文"
        aside = "今天午饭吃了橙子 SNACK735"
        for sep in ("，", ", ", "。", "；", "\n", " ", "", "——", " - "):
            self.assertEqual(capture.highlights(base + sep + aside),
                             [("preference", "preference", base)], sep)
        for text, body in [
            (aside + "，" + base, base),
            (base + "，取件号 BOX382", base),
            (base + "，临时编号 CODE382", base),
            (base + "，但海外客户仍用英文，" + aside, base + "，但海外客户仍用英文"),
            (base + "，除非客户要求英文。", base + "，除非客户要求英文"),
            ("客户周报别放报价，内部成本表要保留，" + aside, "客户周报别放报价，内部成本表要保留"),
            ("Always use English, but keep French for Paris, I had tea today",
             "Always use English, but keep French for Paris"),
            ("决定：周五发布，快递单号 BOX382", "周五发布"),
            ("决定：今天发布新版本", "今天发布新版本"),
            ("以后邮件用中文，刚才买了咖啡", "以后邮件用中文"),
            ("重要：周报用中文，" + aside, "周报用中文"),
        ]:
            self.assertEqual([r[2] for r in capture.highlights(text)], [body], text)
        self.assertEqual(capture.highlights("决定：周五发布，以后周报用中文，取件码 BOX382"),
                         [("decision", "decision", "周五发布"),
                          ("preference", "preference", "以后周报用中文")])

    def test_ambiguous_scope_never_falls_back_to_sentence(self):
        for text in [
            "今天午饭吃橙子", "取件号 BOX382", "临时决定：先发草稿", "以后就按这个来",
            "以后周报用中文，但海外客户还没定", "以后周报用中文，那个看情况",
            "以后周报用中文，不过这次先用法语",
            "以后周报用中文，附件里的那个", "以后周报用中文（另一个方案待确认）",
            "以后周报用中文 SNACK735", "以后周报用中文，天气挺好",
            "以后周报用中文 今天要接孩子",
            "以后周报用中文我刚下班", "以后周报用中文，今天需要带伞",
            "重要：取件号 123456", "以后不要保留取件号", "以后周报用中文，别记录",
            "Always use English, unless maybe the other one", "如果还没决定，以后周报用中文",
        ]:
            for emphasis in (False, True):
                self.assertFalse(capture.highlights(text, followup=emphasis), (text, emphasis))
            self.assertFalse(capture.highlights(text + "。这很重要。"), text)

    def test_followup_uses_same_filter_and_preserves_source(self):
        mixed = "客户周报不写报价，今天午饭吃了橙子 SNACK735"
        self.assertFalse(self.put(self.a, mixed))
        self.assertTrue(self.put(self.a, mixed, "这很重要"))
        hit = self.hit()
        self.assertEqual(self.tool("read", id=hit["id"])["body"], "客户周报不写报价")
        self.assertEqual(self.tool("read", id=hit["id"], original=True)["message"]["text"], mixed)
        other = "客户周报不写报价，那个可能要改"
        self.assertFalse(self.put(self.a, other))
        self.assertFalse(self.put(self.a, other, "这很重要"))
        self.assertEqual(len(self.memory("list")["entries"]), 1)
        self.assertNotIn("SNACK735", startup(self.profile, "codex", str(uuid4()), str(self.root)))
        self.assertFalse(self.tool("search", query="SNACK735")["items"])
        for path in self.data.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"SNACK735", path.read_bytes(), path)

    def test_filtered_highlight_is_separate_from_granted_backup(self):
        rule = "以后周报用中文，但海外客户仍用英文"
        text = rule + "，今天午饭吃了橙子 SNACK735"
        self.put(self.b, text)
        self.assertEqual(self.backup(self.b)[0]["text"], text)
        self.assertEqual(self.tool("read", id=self.hit()["id"])["body"], rule)
        self.assertNotIn("SNACK735", self.tool("working_memory")["text"])
        self.runtime.pop("sourceSessions")
        save(self.profile, self.cfg)
        self.assertEqual(self.tool("read", id=self.hit()["id"], original=True), {"status": "denied"})
        self.assertEqual(self.backup(self.b)[0]["text"], text)

    def test_prior_highlights_are_not_silently_rewritten(self):
        old = "以后周报用中文，今天午饭吃了橙子 LEGACY735"
        with patch.object(capture, "highlights", return_value=[("preference", "preference", old)]):
            self.put(self.a, old)
        hit = self.hit("LEGACY735")
        self.put(self.a, old, "以后邮件用英文，今天午饭吃了橙子 NEW735")
        self.assertEqual(self.tool("read", id=hit["id"])["body"], old)
        self.assertFalse(self.tool("search", query="NEW735")["items"])

    def test_continuations_need_shared_scope(self):
        rule = "以后周报用中文"
        exception = rule + "，但海外客户仍用英文"
        english = "Always use English"
        def bodies(text):
            return [r[2] for r in capture.highlights(text)]
        for main, noise in [
            (rule, "孩子的手工作业需要胶水"),
            (rule, "今天我还需要去拿外卖"),
            (exception, "孩子的手工作业需要胶水"),
            (rule, "孩子的手工作业需要中文贴纸"),
            (rule, "但孩子的手工作业需要英文贴纸"),
            (rule, "但孩子的作业仍需要胶水"),
            ("以后报告用中文", "搬家公司的验收报告需要附房东的手机号"),
            (english, "use gate 3 for the courier"),
            (english + ", but keep French for Paris", "use gate 3 for the courier"),
            ("Always use English for reports", "use French labels for the courier parcel"),
        ]:
            self.assertEqual(bodies(main + ", " + noise), [main])
        for text in ["以后照前面那个做", "以后周报改为英文，撤回这个决定",
                     "取消刚才的决定", "决定周三上线。刚才那句作废。"]:
            self.assertEqual(bodies(text), [])
        self.assertEqual(bodies("决定撤回上次要求。以后周报改用英文。"), ["以后周报改用英文"])
        for mixed in ["以后周报用中文 孩子的作业需要英文翻译", "Always use English / use French for the courier",
                      "以后周报用中文 家里的小票需要中文翻译"]:
            self.assertNotRegex(str(bodies(mixed)), "courier|作业|小票")
        self.assertEqual(bodies(rule + "，今天午饭吃橙子，但海外客户仍用英文"), [exception])
        self.assertCountEqual(bodies(rule + "，内部合规周报需附决策列表"),
                              [rule, "内部合规周报需附决策列表"])
        for text in ["Always use meters, except for existing charts in feet", exception]:
            self.assertEqual(bodies(text), [text])

    def test_delivery_notes_and_scoped_language(self):
        for rule, exception, aside, sep in [
            ("今后会议纪要默认用中文", "但伦敦分部仍用英文", "今天快递放前台", "，"),
            ("By default use English", "except for Rome where we use Italian", "I had dumplings", ", "),
            ("今后通知用荷兰语", "但海外团队仍用葡萄牙语", "昨天买了面包", "，"),
            ("By default write meeting minutes in Chinese", "except for London where we use English",
             "my parcel arrived today", ", "),
        ]:
            for joiner in (sep, " — ", " / ", " ("):
                text = rule + joiner + aside + (")" if joiner == " (" else "")
                self.assertEqual([r[2] for r in capture.highlights(text)], [rule])
            mixed = sep.join([rule, aside, exception])
            self.assertEqual([r[2] for r in capture.highlights(mixed)], [rule + sep + exception])

    def test_explicit_withdrawal_and_replacement_are_reversible(self):
        old = "以后周报用中文"
        self.put(self.a, old)
        hit = self.hit()
        self.assertTrue(self.put(self.a, old, "撤回上一条周报语言偏好"))
        self.assertFalse(self.tool("search", query="周报")["items"])
        self.assertNotIn(old, self.tool("working_memory")["text"])
        with self.assertRaises(KeyError):
            self.tool("read", id=hit["id"])
        self.assertEqual(len(self.memory("list", archived=True)["entries"]), 1)
        self.assertEqual(self.memory("get", key=hit["key"], revision=hit["revision"])["entries"][0]["content"], old)
        self.put(self.b, old)
        self.put(self.b, old, "更正：以后周报改为法文")
        self.assertEqual([self.tool("read", id=r["id"])["body"] for r in self.tool("search", query="周报")["items"]],
                         ["以后周报改为法文"])
        self.assertNotIn(old, startup(self.profile, "codex", str(uuid4()), str(self.root)))
        self.assertEqual(len(self.memory("list", archived=True)["entries"]), 2)

    def test_intervening_turns_and_hook_replays(self):
        old, other = "以后周报用中文", "以后邮件用日语"
        prompts = [old, other, "今天午饭吃面"]
        for i in range(1, len(prompts) + 1):
            self.put(self.a, *prompts[:i])
        hit = self.hit()
        prompts.append("更正：以后周报改为法文")
        self.put(self.a, *prompts)
        self.put(self.a, *prompts)
        self.assertEqual([r["title"] for r in self.tool("search", query="周报")["items"]], ["以后周报改为法文"])
        self.assertNotIn(old, startup(self.profile, "codex", str(uuid4()), str(self.root)))
        with self.assertRaises(KeyError):
            self.tool("read", id=hit["id"])
        self.assertEqual(self.memory("get", key=hit["key"], revision=hit["revision"])["entries"][0]["content"], old)
        for message in ["谢谢", "撤回周报用中文的要求"]:
            prompts.append(message)
            self.put(self.a, *prompts)
        self.assertEqual(self.hit()["title"], "以后周报改为法文")
        prompts.append("撤回周报用法文的要求。以后发票默认用 PDF。")
        self.put(self.a, *prompts)
        self.put(self.a, *prompts)
        self.assertCountEqual([r["content"] for r in self.memory("list")["entries"]], [other, "以后发票默认用 PDF"])
        self.assertEqual(len(self.memory("list", archived=True)["entries"]), 2)
        self.assertFalse(self.tool("search", query="周报")["items"])
        self.assertNotIn("周报", self.tool("working_memory")["text"])

    def test_withdraw_after_restart_without_backup_or_source_grant(self):
        self.runtime.pop("sourceSessions")
        self.runtime.pop("backupSessions")
        save(self.profile, self.cfg)
        old, other = "以后周报用中文", "以后月报用法文"
        self.put(self.a, old)
        self.put(self.a, old, other)
        path = self.write(self.a, [old, other, "撤回上一条周报语言偏好"])
        # Reopen the existing store from a separate process, then replay Stop.
        for _ in range(2):
            subprocess.run([sys.executable, "-c",
                            "import sys; from ledger.private_recall import capture; capture(*sys.argv[1:])",
                            "codex", self.a, str(self.root), str(path)],
                           cwd=Path(__file__).resolve().parents[1], check=True)
        self.assertEqual([e["content"] for e in self.memory("list")["entries"]], [other])
        self.assertEqual(len(self.memory("list", archived=True)["entries"]), 1)
        self.assertNotIn(old, startup(self.profile, "codex", str(uuid4()), str(self.root)))

    def test_ambiguous_or_manually_edited_rules_are_not_retired(self):
        first, second = "以后周报用中文", "以后周报用英文"
        self.put(self.a, first)
        self.put(self.a, first, second)
        self.put(self.a, first, second, "撤回周报用中文的要求")
        self.put(self.a, first, second, "撤回周报用中文的要求", "撤回上一条周报语言偏好")
        self.assertFalse(self.memory("list", archived=True)["entries"])
        self.put(self.b, first)
        hit = next(r for r in self.tool("search", query="周报")["items"] if r["session"] == self.b)
        self.memory("save", key=hit["key"], revision=hit["revision"], title="手改",
                    content=first, kind="preference", source="owner", applicability="")
        self.put(self.b, first, "你好")
        self.put(self.b, first, "你好", "撤回上一条周报语言偏好")
        self.assertFalse(self.memory("list", archived=True)["entries"])
        self.assertEqual(len(self.memory("list")["entries"]), 3)

    def test_wrong_transcript_session_scope_or_changed_origin(self):
        old, gap, undo = "以后周报用中文", "你好", "撤回上一条周报语言偏好"
        self.put(self.a, old)
        self.put(self.a, old, gap)
        self.put(self.b, gap)
        self.put(self.b, gap, undo)
        self.put(self.a, "以后周报用中文。", gap, undo)  # Same rule, changed message digest.
        self.assertEqual(self.hit()["title"], old)
        self.put(self.a, old, gap)
        moved = self.write(self.a, [old, gap, undo]).rename(self.folder / "other.jsonl")
        recall.capture("codex", self.a, str(self.root), moved)
        self.assertEqual(self.hit()["title"], old)
        self.cfg["sessions"] = {"codex": {self.a: [str(uuid4())]}}
        save(self.profile, self.cfg)
        with self.assertRaises(PermissionError):
            self.put(self.a, old, gap, undo)
        self.assertFalse(self.memory("list", archived=True)["entries"])

    def test_correction_failure_rolls_back_archive_and_cursor(self):
        from ledger.private_records import PrivateRecords
        old, gap, change = "以后周报用中文", "你好", "更正：以后周报改为法文"
        self.put(self.a, old)
        self.put(self.a, old, gap)
        insert = PrivateRecords.insert
        def fail(db, document, entry, stamp):
            if entry["status"] == "active":
                raise RuntimeError("Synthetic write failure")
            insert(db, document, entry, stamp)
        with patch.object(PrivateRecords, "insert", side_effect=fail), self.assertRaises(RuntimeError):
            self.put(self.a, old, gap, change)
        self.assertEqual(self.hit()["title"], old)
        self.assertFalse(self.memory("list", archived=True)["entries"])
        self.put(self.a, old, gap, change)
        self.assertEqual(self.hit()["title"], "以后周报改为法文")
        self.assertEqual(len(self.memory("list", archived=True)["entries"]), 1)

    def test_old_residue_review_requires_source_grant_and_does_not_mutate(self):
        old, gap = "以后周报用中文", "你好"
        for session, action in [(self.a, "更正：以后周报改为法文"), (self.b, "撤回上一条周报语言偏好")]:
            self.put(session, old)
            self.put(session, old, gap)
            # Simulate a pre-upgrade capture that did not archive across a gap.
            with patch.object(capture, "retire_previous", return_value=False):
                self.put(session, old, gap, action)
            self.put(session, old, gap, action)
            before = self.memory("list")
            row = next(r for r in self.tool("search", query="周报")["items"]
                       if r["title"] == old and r["session"] == session)
            args = self.profile, "codex", session, str(self.root), self.folder / (session + ".jsonl")
            self.assertEqual(capture.review_changes(*args), [dict(key=row["key"], revision=row["revision"])])
            self.assertEqual(before, self.memory("list"))
            self.assertFalse(self.memory("list", archived=True)["entries"])
            self.runtime["sourceSessions"]["codex"].remove(session)
            save(self.profile, self.cfg)
            with self.assertRaises(PermissionError):
                capture.review_changes(*args)

    def test_ambiguous_updates_do_not_retire_other_subjects(self):
        old = "以后周报用中文"
        self.put(self.a, old)
        self.put(self.a, old, "撤回上一条日报语言偏好")
        self.put(self.b, old, "撤回上一条周报语言偏好")
        self.put(self.a, old, "撤回上一条日报语言偏好", "那个不要了")
        self.assertEqual(self.tool("read", id=self.hit()["id"])["body"], old)
        self.assertFalse(self.memory("list", archived=True)["entries"])

    def test_withdrawal_cannot_archive_a_manual_revision(self):
        rule = "以后月报用意大利语"
        self.put(self.a, rule)
        hit = self.hit("月报")
        self.memory("save", key=hit["key"], revision=hit["revision"], title="新版月报",
                    content="以后月报用俄语", kind="preference", source="owner", applicability="")
        self.put(self.a, rule, "撤回上一条月报语言偏好")
        self.assertEqual(self.tool("read", id=self.hit("月报")["id"])["body"], "以后月报用俄语")
        self.assertFalse(self.memory("list", archived=True)["entries"])

    def test_complete_predicates_and_coordination(self):
        for text in [
            "以后周报用中文和英文", "以后周报和月报都用中文", "以后周报用中文，但伦敦和巴黎团队仍用英文",
            "Always write reports in English and French", "Always write reports and invoices in English",
            "Always write reports in English, but use French for Paris and Lyon",
        ]:
            self.assertEqual([r[2] for r in capture.highlights(text)], [text])
        for rule, aside, joins in [
            ("以后周报用中文", "走廊里放着两个纸箱", ("，", " ", "", "还有", "以及", "。")),
            ("Always write reports in English", "my hat is on the rack", (", ", " ", " and ", " plus ", " — ")),
        ]:
            for join in joins:
                self.assertEqual([r[2] for r in capture.highlights(rule + join + aside)], [rule])
        for text in ["以后周报用中文还有一段不明内容", "Always use English and make it like that",
                     "以后周报用中文 接着随便说点什么", "决定周五发布尚有其他要求"]:
            self.assertFalse(capture.highlights(text), text)

    def test_named_withdrawal_checks_value_and_keeps_new_rule(self):
        old = "以后周报用中文。"
        self.put(self.a, old)
        self.put(self.a, old, "撤回周报用日语的要求。")
        self.assertEqual(len(self.memory("list")["entries"]), 1)
        self.put(self.b, "以后月报用中文。")
        self.put(self.b, "以后月报用中文。", "撤回月报用中文的要求。以后发票默认用 PDF。")
        active = [e["content"] for e in self.memory("list")["entries"]]
        self.assertCountEqual(active, ["以后周报用中文", "以后发票默认用 PDF"])
        self.assertEqual(len(self.memory("list", archived=True)["entries"]), 1)

    def test_signals(self):
        for value in ["重要吗？", "以后要重启吗？", "临时决定只限这次", "随便聊聊",
                      "假设我决定用英文", "不要保存。以后周报用中文", "这很重要"]:
            self.assertFalse(capture.highlights(value))
        self.assertEqual(capture.highlights("对外稿不写报价。这很重要。"),
                         [("important", "fact", "对外稿不写报价")])
        self.assertEqual(capture.highlights("不对！")[0][0], "unresolved")
        self.assertEqual(capture.highlights("决定：新版本周四发布")[0][0], "decision")
        self.assertEqual(capture.highlights("以后报告用中文")[0][0], "preference")

    @skipUnless(installed, "requires requirements-deep6.txt")
    def test_no_raw_index_or_model_payload(self):
        model = FixtureModel()
        turns = []
        for i in range(15):
            extra = "长城 审批" if i < 2 else ""
            turns.append(f"决定：北辰项目 北京 会议 {extra} {i}，今天午饭吃了橙子 MixedOnly735。OnlyBackupB")
            self.put(self.b, *turns)
        with patch.object(recall, "PrivateModel", return_value=model):
            result = self.tool("search", query="北辰项目 北京 会议 长城")
        self.assertEqual(result["mode"], "ces")
        self.assertTrue(all(result["signal_counts"].values()), result["signal_counts"])
        for marker in ("OnlyBackupB", "AssistantOnly-", "MixedOnly735", "午饭"):
            self.assertNotIn(marker, str(model.calls))
            self.assertNotIn(marker, str(result))


if __name__ == "__main__":
    main()
