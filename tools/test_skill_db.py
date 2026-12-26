"""Read-only skill snapshots over fictional register data."""
from contextlib import closing
import csv
import hashlib
import io
import json
import sqlite3
import unittest
import test_case


class Bridge(unittest.TestCase):
    cli = test_case.Exchange.cli
    create = test_case.Exchange.create
    inspect = test_case.Exchange.inspect

    def setUp(self):
        test_case.Exchange.setUp(self)
        self.create()
        self.path = self.home/"registers.sqlite"
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("pragma application_id=0x4b524442")
            for table,content in zip(("persons","artifacts","claims","relationships","searches"),
                                     test_case.TABLES.values()):
                header,*rows = list(csv.reader(io.StringIO(content)))
                db.execute(f"create table {table}(case_id text,"+",".join(k+" text" for k in header)+")")
                for case in ("chosen","other"):
                    db.executemany(f"insert into {table} values(?"+",?"*len(header)+")",
                                   [(case,*row) for row in rows])
            db.execute("create table claim_history(case_id text,claim_id text,seq integer,text text)")
            db.execute("update claims set claim_text='different' where case_id='other'")

    def query(self,case="chosen",ok=True,pin=None):
        return self.cli("skill-db",self.path,pin or hashlib.sha256(self.path.read_bytes()).hexdigest(),
                        "--case",case,"--claim","C1","--json",profile=True,ok=ok)

    def test_scoped_read(self):
        before = self.path.read_bytes()
        report = json.loads(self.query())
        self.assertEqual(report["claim"]["text"],"Test")
        self.assertEqual(report["claim"]["support"],["A1"])
        self.assertTrue(report["read_only"])
        self.assertEqual(report["rows"]["persons"],2)
        self.assertEqual(self.path.read_bytes(),before)
        self.assertIn("mismatch",self.query("other",False))
        self.assertIn("mismatch",self.query("missing",False))
        self.query(ok=False,pin="0"*64)

    def test_only_complete_relationship_projections(self):
        path = self.src/"relationship-register.csv"
        path.write_bytes(path.read_bytes().replace(b"parent-of",b"child_of")+b"R2,P2,P1,child-of,C1,A1\n")
        self.w = self.home/"converted"
        self.create()
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("update relationships set relationship_type='child_of'")
            db.execute("insert into relationships values('chosen','R2','P2','P1','child-of','C1','A1')")
        self.assertEqual(json.loads(self.query())["relationship_format"],"source")
        def convert(key):
            with closing(sqlite3.connect(self.path)) as db,db:
                db.execute("update relationships set relationship_type='parent-of', "
                           "person_a_id=person_b_id,person_b_id=person_a_id where relationship_id=?",(key,))
        convert("R1")
        self.assertIn("mismatch",self.query(ok=False))
        convert("R2")
        self.assertEqual(json.loads(self.query())["relationship_format"],"current")
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("update relationships set person_b_id=person_a_id")
        self.assertIn("mismatch",self.query(ok=False))

    def test_busy_and_changed(self):
        side = self.home/"registers.sqlite-wal"
        side.write_bytes(b"busy")
        self.assertIn("sidecar",self.query(ok=False))
        side.unlink()
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("update artifacts set extra='changed'")
        self.assertIn("mismatch",self.query(ok=False))

    def test_unsupported(self):
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("drop table claims")
            db.execute("create view claims as select * from persons")
        self.assertIn("unsupported",self.query(ok=False))
