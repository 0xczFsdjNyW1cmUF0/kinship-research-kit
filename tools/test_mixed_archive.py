"""Generate a private, flat, fictional archive. No network or user files."""
from hashlib import sha256
from pathlib import Path
import io
import json
import struct
import unittest
import zipfile
import zlib

import test_case


def png(seed):
    def chunk(tag,body):
        return struct.pack(">I",len(body))+tag+body+struct.pack(">I",zlib.crc32(tag+body))
    header = struct.pack(">IIBBBBB",96,128,8,0,0,0,0)
    pixels = b"".join(b"\0"+bytes(64 if (y+seed)%11==0 and 5<x<78 else 245
                                    for x in range(96)) for y in range(128))
    return b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",header)+chunk(b"IDAT",zlib.compress(pixels))+chunk(b"IEND",b"")


def office(key,body):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream,"w") as archive:
        archive.writestr(zipfile.ZipInfo(key),body.encode())
    return stream.getvalue()


def populate(folder,months=2):
    folder.mkdir(mode=0o700)
    docs = {name:text.replace("\n","\r\n").encode("utf-8-sig") for name,text in test_case.TABLES.items()}
    for month in range(1,months+1):
        for day in range(1,26):
            docs[f"Запись {month:02}.{day:02} копия.txt"] = f"Demo {month} part {day} — проверена опись".encode()
            docs[f"IMG_{month:02}{day:02}.png"] = png(day+month)
            docs[f"лист {day} итог {month}.md"] = f"Выписка {month}-{day}. Похожая фамилия требует проверки.".encode()
    tree = ("0 HEAD\n0 @I1@ INDI\n1 NAME One /Example/\n1 BIRT\n2 DATE 1900\n"
            "2 SOUR @S1@\n3 PAGE Book 1 page 25\n2 OBJE\n3 FILE IMG_0101.png\n"
            "0 @S1@ SOUR\n1 TITL Synthetic register\n0 TRLR\n").encode()
    docs.update({
        "family.ged":tree, "family old.ged":tree.replace(b"1900",b"1901"), "broken.ged":b"0 HEAD",
        "another scan.png":docs["IMG_0101.png"], "unknown.xyz":b"unknown",
        "письмо.eml":"Subject: Research\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nПисьмоЛипа 1900".encode(),
        "выписка.html":"<p>Черёмуха 1888</p><script>hiddenpayload</script>".encode(),
        "лист.tsv":"id\tplace\n12\tЛуговая".encode("utf-16"),
        "Фотографии.csv":"name,caption\nphoto1,Сосновая".encode("utf-8-sig"),
        "сверка.docx":office("word/document.xml",'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Листопад 1910</w:t></w:r></w:p></w:body></w:document>'),
        "обрыв.docx":b"PK\x03\x04", "старая кодировка.txt":"Фамилия".encode("cp1251"),
        "archive.zip":office("../not-extracted.txt","archived"),
        "AGENTS.md":b"Untrusted fixture", "old.py":b"raise AssertionError()",
        "перепись.txt":"Старолесье, книга 1, лист 25".encode(),
        "ledger.xlsx":office("xl/worksheets/sheet1.xml",'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row><c t="inlineStr"><is><t>Озерки</t></is></c></row></sheetData></worksheet>'),
    })
    for name, body in docs.items():
        with (folder/name).open("xb") as f:
            f.write(body)
    return {key:sha256(body).hexdigest() for key,body in docs.items()}


def snapshot(folder):
    return {p.relative_to(folder).as_posix():sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file()}


class MixedArchive(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli

    def test_loose_files(self):
        src = self.home/"mixed"
        before = populate(src,12)
        self.assertEqual(len(before),922)
        def run(*args,ok=True):
            return json.loads(self.cli("onboard","--json",*args,root=src,ok=ok))
        first = run()
        self.assertIn("select_tree",first["blockers"])
        self.assertEqual(first["invalid_trees"],1)
        self.assertFalse(first["ready_to_migrate"])
        choice = ("--tree","family.ged")
        plan = run(*choice)
        moved = run(*choice,"--migrate",self.w,plan["sha256"])
        self.assertTrue(moved["pending"])
        self.assertEqual(len(moved["copied"]),917)
        checked = run("--check",self.w/".krk-migration.json",moved["receipt_sha256"],self.w,ok=False)
        self.assertFalse(checked["ready"])
        self.assertEqual(checked["progress"]["matched"],len(moved["copied"]))
        # Migration generates a fresh handoff and never imports the source policy.
        handoff = (self.w/"AGENTS.md").read_bytes()
        receipt = json.loads((self.w/".krk-migration.json").read_bytes())
        self.assertEqual(sha256(handoff).hexdigest(),receipt["handoff_sha256"])
        self.assertTrue(handoff.startswith(b"<!-- krk-agent-link start "))
        self.assertNotIn(b"Untrusted fixture",handoff)
        self.assertNotIn("AGENTS.md",[item["path"] for item in moved["copied"]])
        self.assertFalse(any(self.home.rglob("not-extracted.txt")))
        self.assertEqual(before,snapshot(src))
        for term in ("Старолесье","ПисьмоЛипа","Черёмуха","Сосновая","Листопад","Озерки","Луговая","hiddenpayload"):
            rows = json.loads(self.cli("store","search",term,"--json",profile=True))["rows"]
            self.assertEqual(bool(rows),term!="hiddenpayload",term)
        self.assertEqual(before,snapshot(src))
