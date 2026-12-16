"""Synthetic documents only. No real home, network model or private profile."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger import local_sources
from ledger.store import Store


class Sources(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manifest = self.root / "sources.json"
        self.file = self.root / "会议纪要.md"
        self.file.write_text("before\n评审改到周五。\nafter\n")
        self.store = Store(self.root / "ledger.db")
        self.src = local_sources.LocalSources(self.store, self.manifest)
        self.entry = self.store.save(dict(title="日期", body="周五"))["id"]
        self.grant(self.file.name)

    def grant(self, *paths):
        self.manifest.write_text(json.dumps({"default": paths}))

    def preview(self, start=2, end=2, sheet="", index=0):
        state = self.src.listing(self.entry, "default", owner=True)
        draft = dict(file_key=state["files"][index]["file_key"], start=start, end=end, sheet=sheet,
                     memory_hash=state["memory_hash"])
        result = self.src.passage(self.entry, "default", draft=draft)
        self.assertEqual(result["status"], "available", result)
        return dict(draft, digest=result["digest"])

    def link(self, **kw):
        result = self.src.passage(self.entry, "default", draft=self.preview(**kw))
        self.assertEqual(result["status"], "linked")
        return result["id"]

    def read(self, ref, **kw):
        return self.src.passage(self.entry, "default", reference=ref, **kw)

    def test_incremental(self):
        (self.root / "长记录.txt").write_text("藏" * 4050 + "尾")
        self.grant(self.file.name, "长记录.txt")
        first = self.link()
        second = self.link(index=1, start=1, end=1)
        self.src = local_sources.LocalSources(self.store, self.manifest)
        with patch.object(local_sources, "extract", side_effect=AssertionError):
            listing = self.src.listing(self.entry, "default")
            self.assertEqual(len(listing["references"]), 2)
            self.assertNotIn("评审", json.dumps(listing, ensure_ascii=False))
            self.assertNotIn("评审", json.dumps(self.store.export(), ensure_ascii=False))
            self.assertFalse(self.store.search(query="评审")["items"])
        self.assertEqual(self.read(first)["text"], "评审改到周五。")
        page = self.read(second)
        self.assertEqual(len(page["text"]), 4000)
        self.assertEqual(self.read(second, offset=page["next_offset"])["text"], "藏" * 50 + "尾")
        self.src.remove(self.entry, "default", second)
        with self.assertRaises(KeyError):
            self.read(second)

    def test_file_changed_and_missing(self):
        draft = self.preview()
        ref = self.link()
        self.file.write_text("before\nincorrect\nafter")
        self.assertEqual(self.src.passage(self.entry, "default", draft=draft), {"status": "changed"})
        self.assertEqual(self.read(ref), {"status": "changed"})
        self.file.unlink()
        self.assertEqual(self.read(ref), {"status": "missing"})

    def test_revoked_and_mid_read(self):
        ref = self.link()
        def revoke(*_):
            self.grant()
            return "do not deliver"
        with patch.object(local_sources, "extract", side_effect=revoke):
            self.assertEqual(self.read(ref), {"status": "denied"})
        self.assertEqual(self.read(ref), {"id": ref, "status": "denied"})
        self.manifest.write_text("invalid")
        self.assertNotIn("path", self.read(ref))
        self.manifest.unlink()
        self.assertNotIn("text", self.read(ref))

    def test_memory_change_and_move(self):
        ref = self.link()
        self.store.save({"pinned": True}, self.entry)
        self.assertEqual(self.read(ref)["status"], "available")
        self.store.save({"body": "周四"}, self.entry)
        self.assertEqual(self.read(ref)["status"], "memory_changed")
        self.assertNotIn("text", self.read(ref))
        other = self.store.save_space({"id": "second", "name": "其他"})["id"]
        with self.assertRaises(KeyError):
            self.src.passage(self.entry, other, reference=ref)
        self.store.save({"space": other}, self.entry)
        self.store.save({"space": "default"}, self.entry)
        with self.assertRaises(KeyError):
            self.read(ref)

    def test_authorized_files_only(self):
        ref = self.link()
        self.file.rename(self.root / "other.md")
        self.file.symlink_to(self.root / "other.md")
        self.assertEqual(self.read(ref)["status"], "unavailable")
        for name in ("../other.md", "/other.md", "a/../other.md", "ledger.db"):
            self.grant(name)
            self.assertEqual(self.src.catalog("default"), {})
        self.grant("other.md")
        self.assertNotIn("text", self.read(ref))

    def test_delete_in_flight(self):
        ref = self.link()
        def remove(*_):
            self.src.remove(self.entry, "default", ref)
            return "withdrawn"
        with patch.object(local_sources, "extract", side_effect=remove):
            self.assertEqual(self.read(ref), {"status": "denied"})
        self.link()
        self.store.delete(self.entry)
        with self.store.connect() as db:
            self.assertFalse(db.execute("SELECT * FROM local_references").fetchall())

    def test_range_and_duplicate(self):
        preview = self.preview()
        for start, end in [(0, 1), (2, 1), (1, 81), (True, 2)]:
            with self.assertRaises(ValueError):
                self.src.passage(self.entry, "default", draft=dict(preview, start=start, end=end))
        self.link()
        with self.assertRaisesRegex(ValueError, "已关联"):
            self.src.passage(self.entry, "default", draft=preview)

    def test_recheck_source_during_parse(self):
        ref = self.link()
        def rewrite(*_):
            self.file.write_text("changed")
            return "old"
        with patch.object(local_sources, "extract", side_effect=rewrite):
            self.assertEqual(self.read(ref), {"status": "changed"})

    def test_no_cross_space_or_import_grant(self):
        ref = self.link()
        self.store.save_space({"id": "other", "name": "other"})
        second = self.store.save(dict(title="other", body="other", space="other"))["id"]
        with self.assertRaises(KeyError):
            self.src.passage(second, "other", reference=ref)
        other_store = Store(self.root / "other.db")
        other_store.restore(self.store.export(), "merge")
        service = local_sources.LocalSources(other_store, self.manifest)
        self.assertFalse(service.listing(self.entry, "default")["references"])

    def test_workbook(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("install requirements-sources.txt")
        book = openpyxl.Workbook()
        page = book.active
        page.title = "进度"
        page.append(["not selected"])
        page.append(["设计", 42])
        book.save(self.root / "计划.xlsx")
        self.grant("计划.xlsx")
        self.assertEqual(self.read(self.link(sheet="进度"))["text"], "设计\t42")

    def test_pdf(self):
        try:
            from reportlab.pdfgen.canvas import Canvas
        except ImportError:
            self.skipTest("reportlab needed to generate a synthetic PDF")
        pdf = Canvas(str(self.root / "report.pdf"))
        for text in ["Hidden page", "Metric 123", "Last page"]:
            pdf.drawString(80, 750, text)
            pdf.showPage()
        pdf.save()
        self.grant("report.pdf")
        self.assertEqual(self.read(self.link())["text"].strip(), "Metric 123")


if __name__ == "__main__":
    unittest.main(verbosity=2)
