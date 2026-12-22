"""Synthetic data only. No external tools, linked parts or rendered markup."""
import base64
import io
from pathlib import Path
import re
import runpy
import unittest
import zipfile
import test_onboard_move

api = runpy.run_path(str(Path(__file__).with_name("onboard_text.py")))
extract = api["extract"]


def archive(entries):
    output = io.BytesIO()
    with zipfile.ZipFile(output,"w",compression=zipfile.ZIP_DEFLATED) as z:
        for name,value in entries.items():
            z.writestr(name,value)
    return output.getvalue()


class Text(unittest.TestCase):
    def test_strict_encoding(self):
        for suffix in (".TXT",".md",".csv",".tsv",".markdown"):
            for encoding in ("utf-8","utf-8-sig","utf-16"):
                text = "Имя\tДата\r\nИван,1897"
                self.assertEqual(extract("a"+suffix,text.encode(encoding)),(text,"ok"))
        self.assertEqual(extract("a.txt","Иван".encode("cp1251")),(None,"encoding"))
        self.assertEqual(extract("a.txt",b"a\0b"),(None,"encoding"))
        self.assertEqual(extract("a.txt",b"X"*(2*1024**2+1)),(None,"limit"))
        self.assertEqual(extract("a.txt",b"\x1b[31m"),(None,"unsafe"))

    def test_html(self):
        text,status = extract("a.HTM",b"<!DOCTYPE html><head>meta</head><p>One &amp; Two</p>"
                              b"<script>bad</script><img src='file:forbidden'><style>style</style>")
        self.assertEqual(status,"partial")
        self.assertEqual(text.strip(),"One & Two")
        self.assertEqual(extract("a.html",b'<!ENTITY a "bad"><p>hello'),(None,"unsafe"))

    def test_mail_attachments(self):
        encoded = base64.b64encode("Буквы".encode())
        mail = (b"Content-Type: multipart/mixed; boundary=z\r\n\r\n"
                b"--z\r\nContent-Type: text/plain; charset=utf-8\r\n"
                b"Content-Transfer-Encoding: base64\r\n\r\n"+encoded+
                b"\r\n--z\r\nContent-Type: text/plain\r\nContent-Disposition: attachment; filename=x\r\n"
                b"\r\nDo not include\r\n--z--\r\n")
        text,status = extract("x.eml",mail)
        self.assertEqual((text.strip(),status),("Буквы","partial"))
        self.assertEqual(extract("x.eml",mail.replace(b"utf-8",b"windows-1251")),(None,"encoding"))

    def test_mail_header_only_multipart_defect(self):
        from email.errors import MultipartInvariantViolationDefect, MissingHeaderBodySeparatorDefect
        from unittest.mock import patch
        parser = api["BytesHeaderParser"]
        original = parser.parsebytes
        mail = (b"Content-Type: multipart/mixed; boundary=z\n\n--z\n"
                b"Content-Type: text/plain\n\nbody\n--z--\n")
        problems = [MultipartInvariantViolationDefect()]
        def header_only(self, raw):
            message = original(self,raw)
            if raw.startswith(b"Content-Type: multipart/"):
                message.defects[:] = problems
            return message
        with patch.object(parser,"parsebytes",header_only):
            self.assertEqual(extract("x.eml",mail),("body\n","partial"))
            for bad in (mail.replace(b"--z--",b""),mail.replace(b"boundary=z",b"boundary=y"),
                        mail.replace(b"mixed",b"unrecognized")):
                self.assertIsNone(extract("x.eml",bad)[0])
            problems.append(MissingHeaderBodySeparatorDefect())
            self.assertEqual(extract("x.eml",mail),(None,"invalid"))

    def test_documents(self):
        document = ('<w:document xmlns:w="'+api["WORD"][1:-1]+'"><w:body><w:p>'
                    '<w:r><w:t>Ив</w:t><w:t>ан</w:t><w:instrText>ignore</w:instrText></w:r>'
                    '</w:p></w:body></w:document>')
        content = archive({"word/document.xml":document,"word/embeddings/file.bin":"not opened"})
        self.assertEqual(extract("a.docx",content),("Иван","partial"))
        self.assertEqual(extract("a.zip",content),(None,"unsupported"))
        self.assertIsNone(extract("x.docx",b"not a zip")[0])
        odt = ('<o:document-content xmlns:o="'+api["OD"][1:-1]+'" xmlns:t="'+api["TEXT"][1:-1]+
               '"><o:body><o:text><t:p>Учёт</t:p></o:text></o:body></o:document-content>')
        self.assertEqual(extract("a.odt",archive({"content.xml":odt})),("Учёт","partial"))

    def test_workbook(self):
        ns = api["SHEET"][1:-1]
        entries = {"xl/sharedStrings.xml":f'<sst xmlns="{ns}"><si><t>One</t></si></sst>',
                   "xl/worksheets/sheet1.xml":f'<worksheet xmlns="{ns}"><sheetData><row>'
                   '<c t="s"><v>0</v></c><c><f>1+2</f><v>3</v></c>'
                   '<c t="inlineStr"><is><t>Two</t></is></c></row></sheetData></worksheet>'}
        self.assertEqual(extract("a.xlsx",archive(entries)),("One\nTwo","partial"))
        entries["xl/sharedStrings.xml"] = f'<sst xmlns="{ns}"/>'
        self.assertEqual(extract("a.xlsx",archive(entries)),(None,"invalid"))

    def test_reject_unsafe_containers(self):
        key = "word/document.xml"
        for entries,status in (({key:'<!DOCTYPE x [<!ENTITY x "x">]><x/>'.encode("utf-16")},"unsafe"),
                               ({key:b"X"*1000000},"limit"),({key:b"x","../outside":"x"},"unsafe"),
                               ({key:b"x","Word/Document.xml":"x"},"unsafe"),
                               ({key:b"<x>"*150+b"</x>"*150},"limit")):
            self.assertEqual(extract("a.docx",archive(entries)),(None,status))


class Structured(unittest.TestCase):
    def test_yaml_ancestor_scope(self):
        sequence = b"case:\n  credentials:\n  - name: OMIT\n  - name: OMIT\n  people:\n  - name: One\n  - name: Two\n"
        self.assertEqual(extract("a.yml",sequence),("name: One\nname: Two","partial"))
        body = """case:
  people:
    - name: Иван
      birth:
        year: 1897
        place: Казань
      private:
        person:
          name: OMIT
    - name: Мария
  sources:
    - archive: Городской архив
      fond: 123
      title: |
        name: OMIT
      credentials:
        name: OMIT
      title: Секрет OMIT
  secret: >
    records:
      year: 2111
  unknown:
    - name: OMIT
    - birth:
        date: OMIT
  person: &hidden
    name: OMIT
  event:
    date: '1900'
"""
        expected = ("name: Иван\nyear: 1897\nplace: Казань\nname: Мария\n"
                    "archive: Городской архив\nfond: 123\ndate: 1900")
        for suffix in ("yaml","yml"):
            self.assertEqual(extract("a."+suffix,body.encode()),(expected,"partial"))
        self.assertEqual(extract("a.log",body.encode()),(None,"no_safe_fields"))
        for fragment in ('secret: "open\nname: OMIT\nclose"', 'private: [\nname: OMIT\n]',
                         'person:\n\tname: OMIT', 'private:\n  name: OMIT',
                         'people:\n  - secret: |\n      name: OMIT'):
            self.assertIsNone(extract("a.yaml",fragment.encode())[0])

    def test_selective_records(self):
        record = ('name: Иван\napi_key: OMIT\nsecret: |\n  name: OMIT\n'
                  'place: !include OMIT\nplace: https://example.invalid/OMIT\n'
                  'date: 1901\nname: "token OMIT"\n').encode()
        for suffix in ("yaml","yml","log"):
            self.assertEqual(extract("a."+suffix,record),("name: Иван\ndate: 1901","partial"))
        for line in (b"secret: |\n  OMIT",b"name: *alias",b"[DEBUG] password: OMIT"):
            self.assertEqual(extract("entry.log",line),(None,"no_safe_fields"))
        data = b'{"name":"One","token":"OMIT"}\r\n{"name":"Authorization","value":"OMIT"}\n'
        self.assertEqual(extract("data.jsonl",data),("One","partial"))
        self.assertEqual(extract("data.jsonl",data+b"{"),(None,"invalid"))
        self.assertEqual(extract("data.jsonl",b"\n"*50001),(None,"limit"))

    def test_print_and_legacy_coverage(self):
        self.assertEqual(extract("print.txt",b"Page 1\fPage 2"),("Page 1\nPage 2","partial"))
        self.assertEqual(extract("print.txt",b"Page \xa7\fEnd"),("Page §\nEnd","partial"))
        rows = [dict(path="note.md",destination=None,status="ok"),
                dict(path="empty.txt",destination=None,status="partial"),
                dict(path="old.log",destination="a",metadata_only=True,status="unsupported"),
                dict(path="imported-documents/page.html.data",destination="b",status="partial")]
        summary = api["text_summary"](rows)
        self.assertEqual([summary[key] for key in ("total","complete","partial","without_text","metadata_only")],
                         [4,1,1,2,1])
        self.assertEqual({row["format"] for row in summary["groups"]},{"html","txt","log"})
        self.assertNotIn("old.log",str(summary))
        self.assertEqual(api["text_summary"](rows,{"b"})["searchable"],1)

    def test_split_credentials(self):
        guard = re.compile(r"authorization\s+\S+",re.I)
        raw = (b'[{"name":"Authorization","value":"SYNTHETIC_OMIT"},'
               b'{"value":["SYNTHETIC_OMIT"],"KEY":"Api-Key"},{"label":"Keep"}]')
        self.assertEqual(extract("a.json",raw,unsafe=guard),("Keep","partial"))
        raw = b'["Authorization","SYNTHETIC_OMIT"]'
        self.assertEqual(extract("a.json",raw,unsafe=guard),(None,"unsafe"))

    def test_html_declaration(self):
        body = "<p>Кириллица</p>".encode("cp1251")
        meta = b'<meta http-equiv="Content-Type" content="text/html; charset=windows-1251">'
        doc = b"<head>"+b" "*3200+meta+b"</head>"+body
        text,status = extract("a.HTM",doc)
        self.assertEqual((text.strip(),status),("Кириллица","partial"))
        for prefix in (b"",b"<!--"+meta+b"-->",b'<meta charset="UTF-8">'+meta,b"\xef\xbb\xbf"+meta):
            self.assertEqual(extract("a.html",prefix+body),(None,"encoding"))
        self.assertEqual(extract("a.html",b"<p>token&#61;omit</p>"),(None,"unsafe"))

    def test_json(self):
        for encoding in ("utf-8-sig","utf-16"):
            raw = '{"entries":[{"name":"Иван","year":1897,"note":"\\u0410"}]}'.encode(encoding)
            text,status = extract("a.JSON",raw)
            self.assertEqual(status,"partial")
            self.assertIn("Иван",text)
            self.assertIn("1897",text)
            self.assertIn("А",text)
        for raw in (b'{"k":1,"k":2}',b'{"k":NaN}',b'{"k":Infinity}',b'[1,',b'{"k":"\\u0000"}',
                    b"["*90+b'"test"'+b"]"*90,b" "*2097153):
            self.assertIsNone(extract("a.json",raw)[0])

    def test_json_exclusions(self):
        raw = (b'{"name":"Example","api_\\u006bey":"omit","Authorization":["omit"],'
               b'"cookie":{"nested":"omit"},"url":"https://example.invalid/omit",'
               b'"value":"password=omit","privateKey":"omit","other":"Bearer omit"}')
        text,status = extract("a.json",raw)
        self.assertEqual(status,"partial")
        self.assertIn("Example",text)
        self.assertNotIn("omit",text)


class Migrated(unittest.TestCase):
    setUp = test_onboard_move.Move.setUp
    cli = test_onboard_move.Move.cli
    scan = test_onboard_move.Move.scan
    move = test_onboard_move.Move.move

    def test_search_derivatives(self):
        docs = {"old.html":'<meta charset="windows-1251"><p>Синтетика</p><script>Suppressed</script>'.encode("cp1251"),
                "records.json":(b'{"label":"DemoRecord","token":"Suppressed","note":"session_id=Suppressed",'
                                b'"headers":[{"name":"Authorization","value":"Suppressed"}],"link":"file:///Suppressed"}')}
        for name,raw in docs.items():
            (self.src/name).write_bytes(raw)
        result = self.move(self.scan()["sha256"],profile=True)
        for item in result["derived"]:
            if item["path"] in docs:
                self.assertEqual(item["status"],"partial")
                self.assertNotIn(b"Suppressed",(self.w/item["destination"]).read_bytes())
        for name,raw in docs.items():
            key = "imported-documents/"+name+".data"
            self.assertEqual((self.w/key).read_bytes(),raw)
            self.assertNotIn(key,result["unindexed"])
        for word in ("Синтетика","DemoRecord"):
            self.assertIn("krk-extracts/",self.cli("store","search",word))
