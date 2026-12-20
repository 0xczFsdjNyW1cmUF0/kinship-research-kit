"""Start with loose notes only, no tree, earlier database or skill registers."""
import json
import sqlite3
from contextlib import closing
import unittest
import test_case


class Graph(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli

    def test_blind(self):
        src = self.home/"mixed"
        src.mkdir()
        target = self.home/"draft"
        text = "## Листовой Иван Петрович (1891–1972)\n- Отец: Листовой Пётр Сергеевич\n"
        for name in ("001.md","002.txt"):
            (src/name).write_text(text,encoding="utf-8")
        (src/"003.jpg").write_bytes(b"synthetic")
        args = ("onboard","--json")
        pin = json.loads(self.cli(*args,root=src))["plan_sha256"]
        command = (*args,"--draft",target,pin)
        self.cli(*args,"--draft",target,"0"*64,root=src,ok=False)
        self.assertFalse(target.exists())
        result = json.loads(self.cli(*command,root=src,profile=True))
        self.assertEqual(result["individuals"],2)
        self.assertEqual(result["duplicate_files"],1)
        self.assertEqual(result["human_reading"],1)
        self.assertFalse(result["kinship_verified"])
        self.assertIn(b"PAGE lines 1-2",(target/"draft.ged").read_bytes())
        self.assertEqual((target/"draft.ged").read_bytes().count(b" INDI"),2)
        with closing(sqlite3.connect((target/"review.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
            self.assertEqual(db.execute("select count(*) from links").fetchone()[0],1)
            self.assertEqual(db.execute("select count(*) from files").fetchone()[0],3)
        self.cli(*command,root=src,ok=False)
        self.assertEqual(len(list(src.iterdir())),3)

    def test_empty(self):
        src = self.home/"mixed"
        src.mkdir()
        (src/"123.png").write_bytes(b"synthetic")
        dest = self.home/"draft"
        args = ("onboard","--json")
        pin = json.loads(self.cli(*args,root=src))["plan_sha256"]
        result = json.loads(self.cli(*args,"--draft",dest,pin,root=src,ok=False))
        self.assertFalse((dest/"draft.ged").exists())
        self.assertEqual(result["human_reading"],1)

    def test_explicit_and_duplicate(self):
        src = self.home/"mixed"
        src.mkdir()
        text = "ФИО,Год рождения\nИван Иванов,1900\n"
        for key in ("001.txt","002.csv"):
            (src/key).write_text(text,encoding="utf-8")
        (src/"004.md").write_text("Иван Петров родился в 1900 году, по другой версии в 1901 году.",encoding="utf-8")
        (src/"003.txt").write_text("Пётр Иванов и жена его Анна Иванова, оба православные.",encoding="utf-8")
        args = ("onboard","--json")
        pin = json.loads(self.cli(*args,root=src))["plan_sha256"]
        target = self.home/"draft"
        result = json.loads(self.cli(*args,"--draft",target,pin,root=src))
        self.assertEqual(result["events"]["birth"],1)
        self.assertEqual(result["pending_events"],1)
        self.assertEqual(result["individuals"],3)
        ged = (target/"draft.ged").read_bytes()
        self.assertEqual(ged.count(b" FAM\r\n"),1)
        self.assertNotIn(b" MARR",ged)

    def test_from_draft(self):
        src = self.home/"mixed"
        src.mkdir()
        target = self.home/"draft"
        text = "ФИО\tГод рождения\nИван Иванов\t1900\n"
        (src/"random.tsv").write_bytes(text.encode())
        args = ("onboard","--json")
        pin = json.loads(self.cli(*args,root=src))["plan_sha256"]
        self.cli(*args,"--draft",target,pin,root=src)
        (src/"x.ged").write_bytes((target/"draft.ged").read_bytes())
        (src/"random.tsv").rename(src/"different.tsv")
        pin = json.loads(self.cli(*args,root=src))["plan_sha256"]
        cat = self.home/"catalog.json"
        status = json.loads(self.cli(*args,"--start",self.w,pin,"--catalog",cat,root=src,ok=False))
        self.assertEqual(status["source_digests"],dict(matched=1,missing=0,ambiguous=0))
        find = ("catalog","find",cat,status["catalog_sha256"],"I1","BIRT","--json")
        result = json.loads(self.cli(*find))
        self.assertFalse(result["verified_fact"])
        self.assertIn("imported-documents/different.tsv",result["documents"])
        (self.w/"imported-documents/different.tsv").write_bytes(b"edited")
        self.cli(*find,ok=False)

    def test_auto(self):
        src = self.home/"mixed"
        src.mkdir()
        (src/"x.txt").write_text("Пётр Иванов и жена его Анна Иванова, оба православные.",encoding="utf-8")
        args = ("onboard","--json")
        for i in range(2):
            new = self.home/("auto"+str(i))
            plan = json.loads(self.cli(*args,root=src))
            result = json.loads(self.cli(*args,"--auto",new,plan["plan_sha256"],root=src,ok=False,profile=bool(i)))
            self.assertTrue(result["index"]["verified"] and result["store"]["verified"])
            self.assertEqual(result["source_digests"]["matched"],1)
            self.assertTrue((self.home/(new.name+".catalog.json")).exists())
            self.assertEqual((new/"krk-draft.ged").exists(),not i)
            with closing(sqlite3.connect((new/"krk-review.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
                self.assertEqual(db.execute("select count(ged_id) from mentions").fetchone()[0],0 if i else 2)
            self.assertEqual(json.loads(self.cli(*args,root=new))["strategy"],"preserve_store")
            if not i:
                (src/"ready.ged").write_bytes((new/"krk-draft.ged").read_bytes())
            else:
                self.assertEqual((src/"ready.ged").read_bytes(),(new/"ready.ged").read_bytes())
            (new/"krk-review.sqlite").write_bytes(b"changed")
            check = json.loads(self.cli(*args,"--check",new/".krk-migration.json",result["receipt_sha256"],
                                        new,root=src,ok=False))
            self.assertTrue(any(x["path"]=="krk-review.sqlite" for x in check["destination_changes"]))
