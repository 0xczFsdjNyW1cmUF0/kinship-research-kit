"""Synthetic local leads only."""
import hashlib
import json
from pathlib import Path
import re
import runpy
import sys
import types
import unittest
from unittest.mock import patch


def module(name):
    return types.SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name(name+".py"))))


links = module("link_sources")
reader = module("onboard_text")


def synthetic_pdf(blank=1, padding=0):
    stream = b"BT /F1 14 Tf 40 200 Td (Alderstone Rosewood) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids ["+b"".join(b"%d 0 R "%i for i in range(6,6+blank))
        + b"3 0 R] /Count %d /MediaBox [0 0 400 400] >>"%(blank+1),
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n"%len(stream)+stream+b"\nendstream",
    ]
    objects.extend([b"<< /Type /Page /Parent 2 0 R >>"]*blank)
    raw = bytearray(b"%PDF-1.4\n"+b" "*padding)
    xref = b"xref\n0 %d\n0000000000 65535 f \n"%(len(objects)+1)
    for index,obj in enumerate(objects,1):
        xref += b"%010d 00000 n \n"%len(raw)
        raw += b"%d 0 obj\n"%index+obj+b"\nendobj\n"
    return bytes(raw+xref+b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n"%(len(objects)+1,len(raw))+b"%%EOF\n")


class Fragments(unittest.TestCase):
    def setUp(self):
        links.prepare_pdfkit.cache_clear()

    def test_pdfkit_prepares_without_documents_outside_scan_budget(self):
        adapter = module("link_sources")
        inputs = [synthetic_pdf(),synthetic_pdf(blank=2)]
        elapsed = [0]
        def fake(argv,**kw):
            if "-e" in argv:
                elapsed[0] += 110
                return types.SimpleNamespace(returncode=0)
            elapsed[0] += 1
            return types.SimpleNamespace(returncode=0,stdout=b'{"start":0,"total":1,"pages":["Alderstone Rosewood"]}')
        with patch.object(adapter.sys,"platform","darwin"), patch.object(adapter.subprocess,"run",side_effect=fake) as run, \
                patch.object(adapter.time,"monotonic",side_effect=lambda:elapsed[0]):
            hits,stats = adapter.fragments([dict(artifact_id="A",query="Alderstone Rosewood")],
                [("a.pdf",inputs[0]),("b.pdf",inputs[1])],reader,re.compile("PRIVATE"))
        self.assertEqual(len(run.call_args_list),3)
        prepare,*blocks = run.call_args_list
        self.assertEqual(prepare.args[0][:2],["/usr/bin/sandbox-exec","-p"])
        self.assertIn("deny network*",prepare.args[0][2])
        self.assertEqual(prepare.args[0][3:5],["/usr/bin/swift","-e"])
        self.assertIn("import PDFKit",prepare.args[0][5])
        self.assertEqual(prepare.kwargs["stdin"],adapter.subprocess.DEVNULL)
        self.assertNotIn("input",prepare.kwargs)
        self.assertGreater(prepare.kwargs["timeout"],110)
        for call,raw in zip(blocks,inputs):
            self.assertEqual(call.args[0][:4],prepare.args[0][:4])
            self.assertEqual(call.kwargs["input"],raw)
            self.assertEqual(call.kwargs["timeout"],30)
        self.assertEqual((len(hits["A"]),stats["pdf_pages_read"],stats["pdf_gaps"]),(2,2,0))

    def test_pdfkit_failed_start_never_receives_pdf(self):
        for response,reason in (
                (OSError("PRIVATE"),"pdfkit_prepare_failed"),
                (types.SimpleNamespace(returncode=1,stderr=b"PRIVATE"),"pdfkit_prepare_failed"),
                (links.subprocess.TimeoutExpired("swift",240),"pdfkit_prepare_timeout")):
            adapter = module("link_sources")
            with self.subTest(reason=reason), patch.object(adapter.sys,"platform","darwin"), \
                    patch.object(adapter.subprocess,"run",side_effect=[response]) as run:
                hits,stats = adapter.fragments([dict(artifact_id="A",query="Rosewood Alderstone")],
                    [("a.pdf",synthetic_pdf()),("b.pdf",synthetic_pdf())],reader,re.compile("PRIVATE"))
                self.assertEqual(run.call_count,1)
                self.assertNotIn("input",run.call_args.kwargs)
                self.assertEqual((hits["A"],stats[reason],stats["pdf_gaps"]),([],2,2))
                self.assertEqual(stats["limits_reached"],reason=="pdfkit_prepare_timeout")
                self.assertNotIn("PRIVATE",str(stats))

    def test_pdfkit_only_for_supported_pdf(self):
        for system,raw in (("linux",synthetic_pdf()),("darwin",b"not a PDF"),("darwin",None)):
            adapter = module("link_sources")
            with patch.object(adapter.sys,"platform",system), patch.object(adapter.subprocess,"run") as run:
                self.assertFalse(list(adapter.pdf_pages(raw,30,reader,re.compile("PRIVATE"),{})))
                run.assert_not_called()

    def discover(self, row, documents):
        hits, stats = links.fragments([dict(row, artifact_id="A1")], iter(documents), reader,
                                      re.compile("PRIVATE"))
        self.assertFalse(stats["coverage_complete"])
        self.assertNotIn("PRIVATE", str((hits, stats)))
        return hits["A1"]

    def test_pdf_layer(self):
        raw = synthetic_pdf()
        row = dict(query="Alderstone Rosewood")
        with patch.object(links.sys, "platform", "darwin"), patch.object(links.subprocess,"run") as call:
            call.return_value = types.SimpleNamespace(returncode=0, stdout=b'{"start":0,"total":2,"pages":["","Alderstone Rosewood"]}')
            hit, = self.discover(row,[("x.pdf",raw)])
            self.assertEqual((hit["page"],hit["sha256"]), (2,hashlib.sha256(raw).hexdigest()))
            self.assertEqual(call.call_args.kwargs["input"],raw)
            self.assertIn("deny network*",call.call_args.args[0][2])
            call.side_effect = OSError()
            self.assertFalse(self.discover(row,[("x.pdf",raw)]))
            self.assertEqual(call.call_count,3)

    @unittest.skipUnless(sys.platform=="darwin" and "--native-pdf" in sys.argv, "optional PDFKit")
    def test_native_large_pdf(self):
        raw = synthetic_pdf(blank=512,padding=33*1024**2)
        hits,stats = links.fragments([dict(artifact_id="A",query="Alderstone Rosewood")],
                                     [("x.pdf",raw)],reader,re.compile("PRIVATE"))
        hit, = hits["A"]
        self.assertEqual((hit["page"],hit["line"],hit["sha256"]),(513,1,hashlib.sha256(raw).hexdigest()))
        self.assertEqual((stats["pdf_pages_empty"],stats["pdf_pages_read"],stats["pdf_gaps"]),(512,1,1))

    def test_pdf_pagination_and_partial(self):
        def block(start,*pages):
            return types.SimpleNamespace(returncode=0,stdout=json.dumps(dict(start=start,total=4,pages=pages)).encode())
        def scan(second):
            links.prepare_pdfkit.cache_clear()
            with patch.object(links.sys,"platform","darwin"), patch.object(links.subprocess,"run") as call:
                call.side_effect = [types.SimpleNamespace(returncode=0),
                                    block(0,"PRIVATE Alderstone Rosewood","first\nAlderstone Rosewood"),second]
                hits,stats = links.fragments([dict(artifact_id="A",query="Alderstone Rosewood")],
                                             [("x.pdf",synthetic_pdf())],reader,re.compile("PRIVATE"))
                self.assertEqual([x.args[0][-1] for x in call.call_args_list[1:]],["0","2"])
                hit, = hits["A"]
                self.assertEqual((hit["page"],hit["line"]),(2,2))
                self.assertNotIn("PRIVATE",str((hits,stats)))
                self.assertEqual(stats["pdf_pages_unsafe"],1)
                self.assertEqual(stats["pdf_gaps"],1)
                return stats
        self.assertEqual(scan(block(2,"","end"))["pdf_pages_empty"],1)
        self.assertEqual(scan(block(1,"wrong","offset"))["pdf_pages_unread"],2)
        stats = scan(links.subprocess.TimeoutExpired("swift",30))
        self.assertTrue(stats["limits_reached"])
        self.assertEqual(stats["pdf_pages_unread"],2)

    def test_mixed_journal(self):
        row = dict(artifact_id="A",source_title="Крапивное 1890–1891 дело № 71",
                   source_url_or_path="старое имя (3 строки)")
        rows = [dict(note="PRIVATE"),dict(yr=1891),dict(yr=1890),dict(yr="?")]
        for item in rows[1:]:
            item.update(month=1,part=2,n=3,hits=[])
        raw = "\r\n".join(map(json.dumps,rows)).encode("utf-8-sig")
        hits,stats = links.fragments([row],[("71.jsonl",raw)],reader,re.compile("PRIVATE"))
        self.assertNotIn("PRIVATE",str((hits,stats)))
        hit, = hits["A"]
        self.assertEqual((hit["basis"],hit["line"]),("log_scope_partial_dates",3))
        self.assertEqual((hit["rows"],hit["matched_rows"],hit["ignored_rows"]),(4,3,1))
        self.assertEqual((hit["distinct_pages"],hit["repeated_pages"]),(1,2))
        self.assertEqual((stats["log_gaps"],stats["log_ignored_rows"],stats["log_unknown_years"]),(1,1,1))

    def test_pdf_partial_page(self):
        block = dict(start=0,total=3,pages=[None,"Alderstone Rosewood\n"*10001,"end"])
        with patch.object(links.sys,"platform","darwin"), patch.object(links.subprocess,"run") as call:
            call.return_value = types.SimpleNamespace(returncode=0,stdout=json.dumps(block).encode())
            hits,stats = links.fragments([dict(artifact_id="A",query="Alderstone Rosewood")],
                                         [("x.pdf",synthetic_pdf())],reader,re.compile("PRIVATE"))
        hit, = hits["A"]
        self.assertTrue(hit["partial_layer"])
        self.assertEqual((hit["page"],hit["pages_read"],hit["pages_total"]),(2,0,3))
        self.assertEqual((stats["pdf_pages_partial"],stats["pdf_pages_unread"]),(1,2))
        self.assertTrue(stats["limits_reached"])

    def test_exact_terms_and_strongest_line(self):
        row = dict(query="Alderstone Rosewood Springland")
        fake = (b" "*493+b"Alderstone Rosewoodville")
        self.assertFalse(self.discover(row,[("x.txt",fake)]))
        real = b"Alderstone Rosewood\nSpringland Alderstone Rosewood"
        hit, = self.discover(row,[("x.txt",real)])
        self.assertEqual((hit["line"],hit["shared_terms"]),(2,3))

    def test_identifier_is_not_a_post(self):
        row = dict(summary="Person P1",query="Alderstone Rosewood")
        hit, = self.discover(row,[("x.txt",b"P1 unrelated"),("good.txt",b"Alderstone Rosewood")])
        self.assertEqual(hit["file"],"good.txt")
        row = dict(source_url_or_path="https://example.invalid/#post123")
        hit, = self.discover(row,[("q.txt",b"#post123"),("other.html",b'<div style="display:none"><div>x</div><p id="post123">test</p></div>')])
        self.assertEqual(hit["basis"],"post_mention")

    def test_precise_log_beats_weak_text(self):
        row = dict(query="Alderstone Rosewood",source_title="Крапивное 1890–1891 дело № 71",
                   source_url_or_path="старое имя (3 строки)")
        raw = b"\n".join(json.dumps(dict(yr=year, part="birth", n=i, month=3, hits=[])).encode()
                        for i,year in enumerate((1890,1891,"?")))
        docs = [(f"{i}.txt",b"Alderstone Rosewood") for i in range(20)]+[("71.jsonl",raw)]
        hits = self.discover(row,docs)
        self.assertEqual(hits[0]["basis"],"log_scope_partial_dates")
        self.assertEqual(hits[0]["unknown_years"],1)
        self.assertEqual(len(hits),2)

    def test_anchor_outranks_mentions(self):
        row = dict(source_url_or_path="https://example.invalid/#post123")
        docs = [(f"a{i}.txt",f"Mention {i} #post123".encode()) for i in range(20)]
        docs.append(("z.html",b'<div id="post123">Original</div>'))
        hits = self.discover(row,docs)
        self.assertEqual(len(hits),16)
        self.assertEqual(hits[0]["basis"],"post_anchor")

    def test_exact_anchor(self):
        raw = (b'<a href="#post123">other</a><p id="post1234">wrong</p>'
               b'<script>post123</script><div hidden id="post123">hidden</div>\n'
               b'<div id="post123">visible</div>')
        row = dict(source_url_or_path="https://example.invalid/thread#post123")
        self.assertFalse(self.discover(row, [("x.html", raw.splitlines()[0])]))
        hit, = self.discover(row, [("x.html", raw)])
        self.assertEqual((hit["basis"], hit["line"], hit["sha256"]),
                         ("post_anchor", 2, hashlib.sha256(raw).hexdigest()))

    def test_query_page_and_isolation(self):
        row = dict(query="Янтарноград Зеленоборский")
        raw = "первая\fЯнтарноград Зеленоборский".encode()
        hit, = self.discover(row, [("x.pdf", raw), ("x.pdf.txt", raw),
                                   ("a.txt", raw+b" PRIVATE"), ("b.txt", raw+b"suffix")])
        self.assertEqual((hit["file"], hit["page"], hit["basis"]),
                         ("x.pdf.txt", 2, "query_terms"))
        self.assertFalse(self.discover(dict(query="search archive page 2026"),
                                       [("x.txt", b"search archive page 2026")]))

    def test_renamed_log(self):
        row = dict(source_title="Крапивное 1890–1891 дело № 71",
                   source_url_or_path="старое имя (2 строки)")
        def log(year, n):
            return json.dumps(dict(yr=year, part="birth", n=n, month=3, hits=[])).encode()
        raw = log(1890, 1)+b"\n"+log(1891, 2)
        hit, = self.discover(row, [("imported-documents/Крапивное_71_renamed.jsonl.data", raw),
                                   ("71_bad.jsonl", raw+b"\n{"),
                                   ("71_later.jsonl", raw.replace(b"1891", b"1892")),
                                   ("wrong_711.jsonl", raw),
                                   ("71_partial.jsonl", log(1890,1))])
        self.assertEqual(hit["basis"], "log_scope_date_pages")

    def test_log_case_and_partial_coverage(self):
        def scan(name,years=(1890,1892),pages=(1,1),ref="дело № 71"):
            row = dict(source_title="Крапивное 1890–1892 "+ref,source_url_or_path=f"{len(years)} строки")
            raw = b"\n".join(json.dumps(dict(yr=y,n=n,month=1,part=2,hits=[])).encode()
                             for y,n in zip(years,pages))
            return self.discover(row,[(name+".jsonl",raw)])
        for name in ("фонд-71-дело-25","фонд-71","ф.71-2-25","71-2-25","фонд_71_д.25","дело-71-дело-25"):
            self.assertFalse(scan(name),name)
        self.assertFalse(scan("ф.44-2-71",ref="ф.45-2-71"))
        self.assertFalse(scan("ф.45-3-71",ref="ф.45-2-71"))
        self.assertFalse(scan("дело-71",ref="ф.45-2-24 дело № 71"))
        self.assertEqual(scan("дело-71",pages=(1,2))[0]["basis"],"log_scope_partial_dates")
        self.assertEqual(scan("дело-71",(1890,1891,1892),(1,1,2))[0]["basis"],"log_scope_partial_dates")
        self.assertEqual(scan("ф.45-2-71",(1890,1891,1892),(1,2,3),
                              "фонд № 45 оп. 2 дело № 71")[0]["basis"],"log_scope_date_pages")

    def test_sweep(self):
        row = dict(source_title="СПЛОШНОЕ ЛИСТАНИЕ МК с. Новое-Полевое 1901–1907 (Архив ф.123-1-555, 400 сканов)",
                   source_url_or_path="agent-capture: свип-лог /tmp/novoe-sweep.jsonl (408 записей, 0 ошибок)")
        raw = b"\n".join(json.dumps(dict(yr=1901+i%7, month=1, part=2, n=i, hits=0)).encode()
                         for i in range(408))
        name = "novoe-polevoe-555-sweep-log-20260120.jsonl"
        hit, = self.discover(row, [(name,raw), (name.replace("555","5550"),raw),
                                    (name,raw.replace(b"1907", b"1906"))])
        self.assertEqual((hit["file"], hit["rows"], hit["distinct_pages"]),(name,408,408))

    def test_unsafe_and_malformed(self):
        row = dict(query="Янтарноград Зеленоборский")
        self.assertFalse(self.discover(row, [("x.txt", b"PRIVATE"), ("a.html", b"<script>"),
                                              ("bad.jsonl", b'{"a":1,"a":2}'),
                                              ("bad.jsonl", b'{"yr":'+b'9'*5000+b'}')]))

    def test_cp1251(self):
        raw = '<meta charset="windows-1251"><div id="p12345">Текст</div>'.encode("cp1251")
        hit, = self.discover(dict(source_url_or_path="https://example.invalid/pp12345"),
                             [("other.html", raw)])
        self.assertEqual(hit["basis"], "post_anchor")

    def test_screens(self):
        row = dict(summary="скриншоты ScreenA…png, ScreenB...png")
        self.assertEqual([x["file"] for x in self.discover(row, [
            ("screenA-123.png", None), ("ScreenB.png", None), ("other.png",None)])],
            ["screenA-123.png","ScreenB.png"])


if __name__=="__main__":
    unittest.main(argv=[arg for arg in sys.argv if arg!="--native-pdf"])
