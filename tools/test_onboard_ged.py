"""Private questionnaire fixtures. The renderer must never edit an existing tree."""
from hashlib import sha256
import unittest

import validate_gedcom


def row(**overrides):
    data = dict(line=2, name="Пётр Иванов", birth="1892", death="1956-02-29", father="Иван",
                mother="Анна", spouse="Мария", review=False, path="Анкеты/лист 1.csv",
                sha256=sha256(b"fictional questionnaire").hexdigest())
    return dict(data,**overrides)


class Questionnaire(unittest.TestCase):
    def generate(self,rows):
        import onboard_ged
        raw = onboard_ged.render(rows)
        self.assertIsInstance(raw,bytes)
        fields = validate_gedcom.validated_fields(raw)
        self.assertEqual(raw,onboard_ged.render(rows))
        text = raw.decode("utf-8")
        self.assertIn("2 VERS 5.5.1",text)
        self.assertIn("1 CHAR UTF-8",text)
        self.assertTrue(all(len(line)<=255 for line in raw.splitlines(keepends=True)))
        self.assertNotIn("SEX",{tag for _,_,tag,_ in fields})
        self.assertNotIn("MARR",{tag for _,_,tag,_ in fields})
        return fields,text

    def test_separate_rows_and_roles(self):
        rows = [row(),row(line=7),row(line=9,review=True,name="Never copy",path="blocked.csv")]
        fields,text = self.generate(rows)
        self.assertNotIn("Never copy",text)
        self.assertNotIn("blocked.csv",text)
        self.assertIn("hypothesis",text.lower())
        self.assertIn(rows[0]["path"],text)
        self.assertIn(rows[0]["sha256"],text)
        self.assertIn("PAGE line 7",text)
        self.assertIn("2 DATE 29 FEB 1956",text)
        self.assertIn("2 DATE 1892",text)
        self.assertEqual(text.count("1 NAME Пётр Иванов"),2)
        records = {}
        for depth,xid,tag,value in fields:
            if depth==0:
                current = []
                if xid:
                    records[xid] = tag,current
            else:
                current.append((tag,value))
        self.assertEqual(sum(kind=="INDI" for kind,_ in records.values()),8)
        self.assertEqual(sum(kind=="FAM" for kind,_ in records.values()),2)
        self.assertEqual(sum(kind=="SOUR" for kind,_ in records.values()),2)
        for xid,(kind,parts) in records.items():
            if kind not in {"INDI","FAM"}:
                continue
            source, = {v for k,v in parts if k=="SOUR"}
            self.assertEqual(records[source.strip("@")][0],"SOUR")
            for tag,ref in parts:
                if tag in {"HUSB","WIFE","CHIL","FAMS","FAMC","ASSO"}:
                    other = records[ref.strip("@")][1]
                    self.assertIn(("SOUR",source),other)
                    if tag=="ASSO":
                        self.assertIn(("ASSO","@"+xid+"@"),other)
        self.assertEqual(sum(tag=="ASSO" for _,_,tag,_ in fields),4)

    def test_partial_and_unknown_roles(self):
        fields,_ = self.generate([row(father="",spouse="",birth="",death="")])
        self.assertEqual([tag for depth,_,tag,_ in fields if not depth and tag=="FAM"],["FAM"])
        self.assertEqual([tag for _,_,tag,_ in fields if tag in {"HUSB","WIFE","CHIL"}],["WIFE","CHIL"])
        self.assertFalse(any(tag in {"BIRT","DEAT","ASSO"} for _,_,tag,_ in fields))
        fields,_ = self.generate([row(father="",mother="")])
        self.assertFalse(any(tag in {"HUSB","WIFE","FAM","FAMC","FAMS"} for _,_,tag,_ in fields))
        self.assertEqual(sum(tag=="ASSO" for _,_,tag,_ in fields),2)

    def test_uncertain_dates_stay_notes(self):
        for birth,death in (("1899?","май 1950"),("1900-02-29","03/04/1923"),("1956","1955-12-31")):
            with self.subTest(birth=birth):
                fields,text = self.generate([row(birth=birth,death=death)])
                self.assertNotIn("DATE",{tag for _,_,tag,_ in fields})
                self.assertIn(birth,text)
                self.assertIn(death,text)
        fields,_ = self.generate([row(birth="1899-12-31",death="1899")])
        self.assertEqual([v for _,_,tag,v in fields if tag=="DATE"],["31 DEC 1899","1899"])

    def test_literal_and_long_values(self):
        path = "Анкеты/"+("Д"*230)+"@I90@.csv"
        fields,text = self.generate([row(name="@F23@",spouse="Человек /из анкеты/",path=path)])
        self.assertIn("1 NAME @@F23@@",text)
        self.assertNotIn("1 NAME Человек /",text)
        self.assertIn("Человек /из анкеты/",text)
        self.assertIn("2 CONC ",text)
        self.assertIn("Path: "+path.replace("@","@@"),[v for _,_,tag,v in fields if tag=="NOTE"])

    def test_injection_and_invalid_inputs(self):
        import onboard_ged
        for key in ("name","birth","death","father","mother","spouse","path"):
            for sep in ("\r","\n","\0","\u0085","\u2028","\u2029","\u202e"):
                with self.subTest(key=key,sep=sep),self.assertRaises(ValueError):
                    onboard_ged.render([row(**{key:"А"+sep+"0 @I99@ INDI"})])
        for bad in (dict(name="  "),dict(line=True),dict(line=0),dict(review=0),
                    dict(path="../x.csv"),dict(path="https://invalid.example/name"),dict(sha256="0"*63)):
            with self.assertRaises(ValueError):
                onboard_ged.render([row(**bad)])
        with self.assertRaises(ValueError):
            onboard_ged.render([row(review=True)])
        _,text = self.generate([dict(review=True,name="\n0 TRLR"),row()])
        self.assertEqual(text.count("0 TRLR"),1)
