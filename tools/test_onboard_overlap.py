"""Cross-tree comparisons on fictional records only."""
import importlib.util
import json
from pathlib import Path
import unittest
from uuid import UUID


def module(name):
    spec = importlib.util.spec_from_file_location(name,Path(__file__).with_name(name+".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


validate = module("validate_gedcom")
api = module("onboard_overlap")


def tree(*records):
    return ("0 HEAD\n"+"\n".join(records)+"\n0 TRLR\n").encode()


def person(key,name,birth="",place=""):
    data = f"0 @{key}@ INDI\n1 NAME {name}"
    if birth or place:
        data += "\n1 BIRT"
    if birth:
        data += "\n2 DATE "+birth
    if place:
        data += "\n2 PLAC "+place
    return data


class Overlap(unittest.TestCase):
    def compare(self,left,right):
        return api.compare([("a.ged",left),("b.ged",right)],validate)

    def test_scoped_xrefs_and_conflict(self):
        left = tree(person("I1","Иван /Листовой/","19 MAR 1882","Посёлок"))
        right = tree(person("I1","Пётр /Тестов/","1884"),
                     person("I2","Иван /Листовой/","1882-03-19","Посёлок"),
                     person("I3","Иван /Листовой/","8 APR 1882","Город"))
        report = self.compare(left,right)
        self.assertEqual(report["candidate_count"],3)
        self.assertEqual(report["candidates"][0]["right"]["xref"],"I2")
        matches = {c["right"]["xref"]:c for c in report["candidates"]}
        self.assertEqual(matches["I2"]["status"],"multiple_signals")
        self.assertIn("birth_date",matches["I2"]["reasons"])
        self.assertIn("birth_place",matches["I2"]["reasons"])
        self.assertIn("birth_date",matches["I3"]["conflicts"])
        self.assertIn("same_xref",matches["I1"]["reasons"])
        self.assertEqual(matches["I1"]["status"],"disputed")
        self.assertTrue(all(c["review"] for c in matches.values()))
        self.assertFalse(report["automatic_merge"])
        for secret in ("Иван","Тестов","Посёлок","1882"):
            self.assertNotIn(secret,json.dumps(report,ensure_ascii=False))

    def test_same_name_or_pointer_only(self):
        left = tree(person("I1","Иван /Листовой/","ABT 1901"),person("I2","Иван /Листовой/"))
        right = tree(person("I3","Иван /Листовой/","ABT 1901"))
        matches = self.compare(left,right)["candidates"]
        self.assertEqual(len(matches),2)
        self.assertTrue(all(c["status"]=="partial" for c in matches))
        self.assertTrue(all(c["reasons"]==["name"] for c in matches))
        rows = self.compare(tree("0 @I1@ INDI"),tree("0 @I1@ INDI"))["candidates"]
        self.assertEqual(rows[0]["status"],"partial")
        self.assertEqual(rows[0]["reasons"],["same_xref"])

    def test_family_roles(self):
        def family(i):
            return tree(person(f"S{i}","Анна /Тестова/")+f"\n1 FAMS @F{i}@",
                        person(f"H{i}","Иван /Листовой/")+f"\n1 FAMS @F{i}@",
                        person(f"C{i}","Илья /Листовой/")+f"\n1 FAMC @F{i}@",
                        f"0 @F{i}@ FAM\n1 HUSB @H{i}@\n1 WIFE @S{i}@\n1 CHIL @C{i}@")
        matches = self.compare(family(1),family(2))["candidates"]
        selected = {c["left"]["xref"]:c for c in matches}
        self.assertIn("parent_husb",selected["C1"]["reasons"])
        self.assertIn("parent_wife",selected["C1"]["reasons"])
        self.assertIn("spouse",selected["H1"]["reasons"])
        self.assertIn("child",selected["S1"]["reasons"])

    def test_bounds_and_order(self):
        a = tree(*(person(f"A{i}","Имя /Общее/") for i in range(250)))
        b = tree(*(person(f"B{i}","Имя /Общее/") for i in range(250)))
        first = self.compare(a,b)
        self.assertTrue(first["truncated"])
        self.assertLessEqual(len(first["candidates"]),200)
        self.assertEqual(first,api.compare([("b.ged",b),("a.ged",a)],validate))
        self.assertFalse(api.compare([("a.ged",a)],validate)["candidates"])
        with self.assertRaises(ValueError):
            self.compare(a,b"invalid")

    def test_uid_priority_ambiguity_and_privacy(self):
        uid = str(UUID(int=123456789012345678901)).upper()
        a = tree(person("I1","Иван /Листовой/","1900")+"\n1 _UID "+uid,
                 person("I2","Нина /Тестова/")+"\n1 _UID repeated",
                 person("I3","Анна /Тестова/")+"\n1 _UID repeated")
        b = tree(person("X1","Пётр /Другой/","1901")+"\n1 _UID "+uid.lower().replace("-",""),
                 person("X2","Иван /Листовой/","1900")+"\n1 _UID other",
                 person("X3","Мария /Тестова/")+"\n1 _UID repeated")
        result = self.compare(a,b)
        self.assertEqual((result["shared_unique_uids"],result["uid_pairs"],result["ambiguous_uids"]),(1,1,1))
        first,second = result["candidates"]
        self.assertIn("unique_uid",first["reasons"])
        self.assertEqual(first["status"],"disputed")
        self.assertIn("different_uid",second["conflicts"])
        self.assertNotIn(uid,json.dumps(result))
        self.assertNotIn("repeated",json.dumps(result))

    def test_uid_three_trees_and_conflicting_assignments(self):
        def source(key):
            return tree(f"0 @{key}@ INDI\n1 _UID synthetic-abc")
        data = [(f"{key}.ged",source(key)) for key in ("A","B","C")]
        report = api.compare(data,validate)
        self.assertEqual((report["shared_unique_uids"],report["uid_pairs"]),(1,3))
        self.assertEqual(len(report["candidates"]),3)
        self.assertTrue(all(c["status"]=="partial" for c in report["candidates"]))
        ambiguous = tree("0 @A@ INDI\n1 _UID synthetic-abc\n1 _UID synthetic-def")
        report = self.compare(ambiguous,source("A"))
        self.assertEqual(report["ambiguous_uids"],2)
        self.assertEqual(report["shared_unique_uids"],0)
        self.assertIn("ambiguous_uid",report["candidates"][0]["conflicts"])

    def test_dates_are_event_specific(self):
        a = tree("0 @A@ INDI\n1 DEAT\n2 DATE 21 JUN 1901\n2 PLAC Деревня")
        b = tree(person("B","Лев /Тестов/","21 JUN 1901"),
                 "0 @C@ INDI\n1 DEAT\n2 DATE 1901-06-21\n2 PLAC Деревня")
        match, = self.compare(a,b)["candidates"]
        self.assertEqual(match["right"]["xref"],"C")
        self.assertEqual(match["reasons"],["death_date","death_place"])

    def test_uid_without_underscore(self):
        uid = "0123456789abcdef"*2
        a = tree(person("A","One")+"\n1 UID "+uid)
        b = tree(person("B","One")+"\n1 _UID "+uid)
        self.assertEqual(self.compare(a,b)["shared_unique_uids"],1)
