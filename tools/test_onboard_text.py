"""Synthetic data only. No external tools, linked parts or rendered markup."""
import base64
import io
from pathlib import Path
import runpy
import unittest
import zipfile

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
