"""Synthetic browser sessions only. No production data or external service."""
from base64 import b64encode
from io import BytesIO
from unittest import TestCase, main
from uuid import uuid4

from reportlab.pdfgen.canvas import Canvas

import coforge_login_smoke as login


def pdf(*pages):
    data = BytesIO()
    writer = Canvas(data)
    for page in pages:
        if page:
            writer.drawString(50, 700, page)
        writer.showPage()
    writer.save()
    return data.getvalue()


class Evidence(TestCase):
    def setUp(self):
        self.ctx = login.BrowserLoginSmoke()
        self.addCleanup(self.ctx.doCleanups)
        self.ctx.setUp()
        self.call = self.ctx.browser("owner")
        self.space = self.call("", dict(name="Synthetic"))["space"]
        self.docs = f"/{self.space}/documents"
        self.entries = f"/{self.space}/entries"

    def save(self, body, *, note=False, title="Unnamed", **extra):
        return self.call(self.entries if note else self.docs,
                         dict(title=title, body=body, request_id=str(uuid4()), **extra))["id"]

    def extract(self, *pages):
        return self.call(self.docs+"?extract_pdf", dict(action="extract_pdf", data=b64encode(pdf(*pages)).decode()))

    def search(self, q):
        return self.call(self.docs, dict(action="lookup", q=q))

    def test_joint(self):
        preview = self.extract("Contents", "Orchid acceptance requires 5 days")
        self.assertEqual(preview["status"], "ready")
        self.assertEqual(self.call(self.docs)["total_documents"], 0)
        source = self.save(preview["body"], pdf_proof=preview["pdf_proof"])
        extra = self.save("Amendment\n\nOrchid acceptance now requires 7 days")
        note = self.save("Meeting\nOrchid acceptance awaits signature", note=True)
        result = self.search("How long does Orchid acceptance take?")
        self.assertEqual(result["space"], self.space)
        docs = {item["id"]: item for item in result["documents"]["items"]}
        self.assertEqual(set(docs), {source, extra})
        self.assertEqual(docs[source]["page"], 2)
        self.assertEqual(docs[extra]["paragraph"], 3)
        memory, = result["memories"]["items"]
        self.assertEqual((memory["id"], memory["paragraph"]), (note, 2))
        for key, item in docs.items():
            doc = self.call(f"{self.docs}/{key}?version=1&paragraph={item['paragraph']}")
            self.assertIn(item["excerpt"], doc["paragraphs"][0]["text"])
        self.assertIn(memory["excerpt"], self.call(self.entries+"/"+note)["body"])


    def test_identifier_boundaries(self):
        self.save("批次RX-710蓝标\n前缀ARX-71及RX-71A\n型号rx-71状态待核", note=True)
        for q in ("RX-71", "请核对RX-71的维修期", "RX-71 状态"):
            row, = self.search(q)["memories"]["items"]
            self.assertEqual(row["paragraph"], 3)
        self.save("RX-710才可签收")
        self.save("可签收RX-71设备")
        self.save("标记橙色RX-71", note=True)
        item, = self.search("橙色")["documents"]["items"]
        self.assertTrue(item["related"])
        self.assertEqual(item["excerpt"], "可签收RX-71设备")

    def test_excerpt_coverage(self):
        body = "检修计划" + "ß中"*300 + "计划检修时间为周五。"
        self.save(body)
        item, = self.search("检修计划时间是周几")["documents"]["items"]
        self.assertIn(item["excerpt"], body)
        self.assertIn("周五", item["excerpt"])

    def test_signed_pages(self):
        p = self.extract("", "Approved", "")
        self.assertEqual((p["pages"], p["empty"]), (3, 2))
        self.assertEqual(self.extract("")["status"], "no_text")
        self.assertEqual(self.extract(*["ok"]*81)["status"], "limit")
        data = dict(request_id=str(uuid4()), title="Same.pdf", body=p["body"], pdf_proof=p["pdf_proof"])
        self.call(self.docs, dict(data, body="Approved"), expected=409)
        self.call(self.docs, dict(data, page=7), expected=400)
        original = self.call(self.docs, data)
        self.assertEqual(original, self.call(self.docs, data))
        memo = self.save("Decision", note=True)
        path = self.docs+"/"+original["id"]
        cite = dict(request_id=str(uuid4()), action="cite", expected_version=1, paragraph=1,
                    memory=memo, memory_version=1)
        self.call(path, cite, expected=400)
        self.call(path, dict(cite, paragraph=2))
        other = self.save(p["body"], title=data["title"])
        results = {hit["id"]:hit for hit in self.search("Approved")["documents"]["items"]}
        self.assertEqual(results[original["id"]]["page"], 2)
        self.assertNotIn("page", results[other])
        self.call(self.docs+"/"+original["id"], dict(action="correct", expected_version=1,
                  title="Same.pdf", request_id=str(uuid4()), body=p["body"]))
        self.assertTrue(all("page" not in item for item in self.search("Approved")["documents"]["items"]))

    def test_scope_and_limits(self):
        query = dict(action="lookup", q="case")
        self.call(self.docs, query, member=None, expected=412)
        self.ctx.browser("other")(self.docs, query, expected=404)
        team = self.call("", dict(name="Other", kind="shared"))["space"]
        self.call(f"/{team}/documents", query, expected=404)
        self.call(f"/{team}/documents?extract_pdf", dict(action="extract_pdf",data="x"), expected=404)
        for bad in (dict(query, path="file"),dict(query, q="a"*161),dict(query, q=" ")):
            self.call(self.docs, bad, expected=400)
        self.call(self.docs+"?extract_pdf", query, expected=400)
        self.assertEqual(self.search("absent")["documents"], dict(items=[],limited=False))
        for _ in range(11):
            self.save("case")
        self.assertTrue(self.search("case")["documents"]["limited"])
        self.assertEqual(len(self.search("case")["documents"]["items"]), 10)

    def test_memory_version(self):
        self.ctx.catalog.personal_accounts = {("workspace-a","owner")}
        key = self.save("one\n\nstraße case", note=True)
        path = self.entries+"/"+key
        result, = self.search("STRASSE")["memories"]["items"]
        self.assertEqual(result["paragraph"],3)
        get = dict(action="passage", id=key, version=1, paragraph=3)
        self.assertEqual(self.call(self.docs,get)["text"],"straße case")
        self.call(path,dict(action="correct",expected_version=1,reason="new",body="latest"))
        self.call(self.docs,get,expected=409)
        self.assertFalse(self.search("case")["memories"]["items"])
        self.assertEqual(self.search("latest")["memories"]["items"][0]["version"],2)
        self.call(path,dict(action="withdraw",expected_version=2,reason="remove"))
        self.call(self.docs,dict(get,version=2,paragraph=1),expected=404)
        self.assertFalse(self.search("latest")["memories"]["items"])

    def test_mid_read_revision(self):
        from unittest.mock import patch
        from ledger import revisions
        key = self.save("legacy", note=True)
        for version, request in enumerate([dict(action="lookup", q="legacy"),
                                           dict(action="passage", id=key, version=2, paragraph=1)], 1):
            original = self.ctx.login.current
            calls = 0

            def edit(cookie):
                nonlocal calls
                calls += 1
                if calls == 2:
                    revisions.revise(self.ctx.catalog.store(self.space), "default", key,
                                     dict(action="correct", expected_version=version, reason="test",
                                          body="new"+str(version)), client="personal-web")
                return original(cookie)

            with patch.object(self.ctx.login,"current",edit):
                self.assertEqual(set(self.call(self.docs,request,expected=409)),{"error"})


if __name__ == "__main__":
    main(verbosity=2)
