"""Start with loose notes only, no tree, earlier database or skill registers."""
import json
import sqlite3
from contextlib import closing
import unittest
import test_case


class Salvage(unittest.TestCase):
    def test_isolated_mentions(self):
        import onboard_ged
        raw = ("0 HEAD\r\n0 @I1@ INDI\r\n1 NAME Иван Петрович /Иванов/\r\n"
               "1 BIRT\r\n2 DATE ABT 1900\r\n2 PLAC Тула, Россия\r\n"
               "2 SOUR @S1@\r\n3 DATA\r\n4 DATE 1910\r\n"
               "1 DEAT Y\r\n2 DATE 12 MAY 1970\r\n2 PLAC Омск\r\n"
               "1 FAMC @missing@\r\n0 @F1@ FAM\r\n1 CHIL @I1@\r\n"
               "0 @I2@ INDI\r\n1 NAME Анна\r\n1 RESI\r\n2 DATE 1920\r\n2 PLAC Тула\r\n"
               "1 NOTE Text\r\n2 CONT More text").encode("utf-8-sig")
        self.assertEqual(onboard_ged.salvage(raw),[
            dict(xref="I1",name="Иван Петрович /Иванов/",birth="ABT 1900",
                 death="12 MAY 1970",place="Тула, Россия",line=2),
            dict(xref="I2",name="Анна",birth="",death="",place="",line=16)])

    def test_reject_ambiguous_or_unsafe_records(self):
        import onboard_ged
        for bad in ("1 NAME @P@", "1 NAME =formula", "1 NAME А\u202eБ", "1 NAME Иван\u20280 TRLR",
                    "1 NAME Иван\n1 NAME Иван", "1 NAME Анна\n2 CONC Иванова",
                    "1 NAME Иван\n1 BIRT\n2 DATE 1900\n2 DATE 1901",
                    "1 NAME Иван\n1 BIRT\n2 DATE 31 FEB 1900",
                    "1 NAME Иван\n1 BIRT\n2 DATE 1900 or 1901",
                    "1 NAME Иван\n1 BIRT\n1 BIRT", "1 NAME Иван\n3 DATE 1900",
                    "1 NAME Иван\n1 BIRT\n2 PLAC @P1@", "1 NAME Иван\ninvalid",
                    "1 NAME Иван\n0 @I1@ FAM", "1 NAME Иван\n0 @I1@ INDI\n1 NAME Пётр"):
            with self.subTest(bad=bad):
                raw = ("0 @I1@ INDI\n"+bad+"\n0 @I2@ INDI\n1 NAME Анна\n").encode()
                self.assertEqual([x["xref"] for x in onboard_ged.salvage(raw)],["I2"])
        self.assertEqual(onboard_ged.salvage(b"0 @I1@ INDI\n1 NAME A\xff"),[])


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


class Enrichment(unittest.TestCase):
    def test_merge_notes(self):
        import onboard_ged as ged
        import validate_gedcom
        raw = b"0 HEAD\r\n0 @I1@ INDI\r\n1 NAME John /Smith/\r\n1 BIRT\r\n2 DATE 12 MAY 1900\r\n0 TRLR\r\n"
        row = dict(name="Smith John",birth="1900-05-12",line=3,sha256="a"*64)
        merged,n = ged.enrich(raw,[row,row],validate_gedcom)
        self.assertEqual(n,1)
        self.assertEqual(merged.count(b" INDI"),1)
        self.assertEqual(ged.enrich(merged,[row],validate_gedcom),(merged,0))
        for change in (dict(birth="1900"),dict(uncertain=True),dict(birth="1900-05-13")):
            self.assertEqual(ged.enrich(raw,[dict(row,**change)],validate_gedcom),(raw,0))
        same = raw.replace(b"0 TRLR",b"0 @I2@ INDI\r\n1 NAME John /Smith/\r\n0 TRLR")
        self.assertEqual(ged.enrich(same,[row],validate_gedcom),(same,0))


class ReciprocalRepair(unittest.TestCase):
    def test_exact_bytes_and_idempotence(self):
        import onboard_ged as ged
        import validate_gedcom as validator
        for ending in (b"\r\n",b"\n",b"\r"):
            fixed = ending.join([b"\xef\xbb\xbf0 HEAD", b"0 @I1@ INDI", "1 NAME Тест".encode(),
                                 b"1 FAMC @F1@",b"0 @I2@ INDI",b"1 FAMC @F1@",b"0 @F1@ FAM",
                                 b"1 CHIL @I1@",b"1 CHIL @I2@",b"0 TRLR"])
            raw = fixed.replace(b"1 FAMC @F1@"+ending,b"",1).replace(b"1 CHIL @I2@"+ending,b"")
            self.assertEqual(ged.repair_reciprocals(raw,validator),(fixed,2))
            self.assertEqual(ged.repair_reciprocals(fixed,validator),(fixed,0))

    def test_no_guessing_or_partial_repair(self):
        import onboard_ged as ged
        import validate_gedcom as validator
        for extra in ("1 FAMS @F1@", "1 BIRT\n2 FAMC @F1@", "1 FAMC @F1@",
                      "1 FAMC @missing@", "1 FAMC @F2@\n0 @F2@ FAM",
                      "0 @I1@ INDI", "bad line", "3 NOTE skipped level",
                      "1 FAMS @F1@\n0 @F2@ FAM\n1 CHIL @I1@"):
            with self.subTest(extra=extra):
                raw = ("0 HEAD\n0 @I1@ INDI\n1 FAMC @F1@\n"+extra+"\n0 @F1@ FAM\n0 TRLR\n").encode()
                self.assertEqual(ged.repair_reciprocals(raw,validator),(raw,0))
        # Adding the missing CHIL would turn an existing spouse into their own child.
        raw = b"0 HEAD\n0 @I@ INDI\n1 FAMS @F@\n1 FAMC @F@\n0 @F@ FAM\n1 HUSB @I@\n0 TRLR\n"
        self.assertEqual(ged.repair_reciprocals(raw,validator),(raw,0))

    def test_past_diagnostic_preview(self):
        import onboard_ged as ged
        import validate_gedcom as validator
        records = "".join(f"0 @I{n}@ INDI\n1 FAMC @F@\n" for n in range(25))
        raw = ("0 HEAD\n"+records+"0 @F@ FAM\n0 TRLR\n").encode()
        fixed,count = ged.repair_reciprocals(raw,validator)
        self.assertEqual(count,25)
        self.assertEqual(fixed.count(b"1 CHIL "),25)
        validator.validated_fields(fixed)
        mixed = raw.replace(b"0 TRLR",b"1 HUSB @I1@\n0 TRLR")
        self.assertEqual(ged.repair_reciprocals(mixed,validator),(mixed,0))


class VersionDecisions(unittest.TestCase):
    def test_prior_hypotheses(self):
        import onboard_ged as ged
        import validate_gedcom
        raw = (b"0 HEAD\n1 DATE 3 JAN 2024\n2 TIME 16:00:00\n0 @I1@ INDI\n"
               b"1 NAME John /Smith/\n1 BIRT\n2 DATE 12 MAY 1900\n2 PLAC Paris\n0 TRLR\n")
        old = raw.replace(b"16:00",b"09:00")
        self.assertEqual(ged.compare_dates(raw,200,old,100)["chronology"],"older")
        self.assertEqual(ged.compare_dates(raw,100,old,200)["chronology"],"conflicting")
        self.assertEqual(ged.export_stamp(b"0 HEAD\n1 NOTE a\xe2\x80\xa81 DATE 3 JAN 2024\n0 TRLR"),("",""))
        row = dict(name="John /Smith/",birth="12 MAY 1900",line=4,sha256="b"*64)
        for changes in (dict(name="Smith /John/"),dict(death="1899"),dict(place="Moscow"),
                        *(dict(chronology=c) for c in ("unknown","same","conflicting","older"))):
            self.assertEqual(ged.enrich(raw,[dict(row,**changes)],validate_gedcom),(raw,0))
        rejected = raw.replace(b"0 TRLR",b"1 FAMC @F@\n2 STAT disproven\n0 @F@ FAM\n0 TRLR")
        self.assertEqual(ged.repair_reciprocals(rejected,validate_gedcom),(rejected,0))

        foster = rejected.replace(b"STAT disproven",b"PEDI Foster")
        repaired,count = ged.repair_reciprocals(foster,validate_gedcom)
        self.assertEqual(count,1)
        self.assertIn(b"2 PEDI Foster",repaired)
        self.assertIn(b"1 CHIL",repaired)

    def test_json_location(self):
        import onboard_text as reader
        raw = b'[{"comment":null},{"name":"John Smith","birth":"1900"}]'
        self.assertEqual(list(reader.json_people(raw,None)),[(2,{"name":"John Smith","birth":"1900"})])
