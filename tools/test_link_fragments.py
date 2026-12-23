"""Synthetic local leads only."""
import hashlib
import json
from pathlib import Path
import re
import runpy
import types
import unittest
from unittest.mock import patch


def module(name):
    return types.SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name(name+".py"))))


links = module("link_sources")
reader = module("onboard_text")


def synthetic_pdf():
    stream = b"BT /F1 14 Tf 40 200 Td (Alderstone Rosewood) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 /MediaBox [0 0 400 400] >>",
        b"<< /Type /Page /Parent 2 0 R >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 5 0 R >> >> /Contents 6 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n"%len(stream)+stream+b"\nendstream",
    ]
    raw = b"%PDF-1.4\n"
    xref = b"xref\n0 7\n0000000000 65535 f \n"
    for index,obj in enumerate(objects,1):
        xref += b"%010d 00000 n \n"%len(raw)
        raw += b"%d 0 obj\n"%index+obj+b"\nendobj\n"
    return raw+xref+b"trailer\n<< /Size 7 /Root 1 0 R >>\nstartxref\n%d\n"%len(raw)+b"%%EOF\n"


class Fragments(unittest.TestCase):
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
            call.return_value = types.SimpleNamespace(returncode=0, stdout=b'["","Alderstone Rosewood"]')
            hit, = self.discover(row,[("x.pdf",raw)])
            self.assertEqual((hit["page"],hit["sha256"]), (2,hashlib.sha256(raw).hexdigest()))
            self.assertEqual(call.call_args.kwargs["input"],raw)
            self.assertIn("deny network*",call.call_args.args[0][2])
            call.side_effect = OSError()
            self.assertFalse(self.discover(row,[("x.pdf",raw)]))
            self.assertEqual(call.call_count,2)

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
    unittest.main()
