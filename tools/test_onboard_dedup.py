"""Fictional GEDCOM drafts only."""
import unittest
import onboard_union as union
import validate_gedcom as validate


def person(key,name="One /Test/",uid="a",birth="5 MAY 1900",extra=""):
    return (f"0 @{key}@ INDI\n1 NAME {name}\n1 _UID {uid*16}0123456789abcdef\n"
            f"1 BIRT\n2 DATE {birth}\n"+extra)


def draft(body):
    source = ("0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n"+body+"0 TRLR\n").encode()
    return union.combine([("test.ged",source)],validate)[0]


class Dedup(unittest.TestCase):
    def run_pass(self,raw):
        from onboard_dedup import deduplicate
        out,report = deduplicate(raw,union,validate)
        self.assertEqual(out.count(b"0 HEAD\r\n"),1)
        self.assertEqual(out.count(b"0 TRLR\r\n"),1)
        validate.validated_fields(out)
        return out,report

    def test_links_sources_and_second_pass(self):
        def branch(i):
            return (person("I"+i,extra=f"1 FAMS @F{i}@\n1 SOUR @S{i}@\n")+
                    person("W"+i,"Two /Test/","b","1899",f"1 FAMS @F{i}@\n")+
                    f"0 @C{i}@ INDI\n1 NAME Child /{i}/\n1 FAMC @F{i}@\n"
                    f"0 @F{i}@ FAM\n1 HUSB @I{i}@\n1 WIFE @W{i}@\n1 CHIL @C{i}@\n1 NOTE Family {i}\n"
                    f"0 @S{i}@ SOUR\n1 TITL Book {i}\n")
        raw = draft(branch("1")+branch("2")+"0 @X@ _TEST\n1 _OWNER @I2@\n")
        out,report = self.run_pass(raw)
        self.assertEqual(report["redirects"],{"K6":"K1"})
        self.assertEqual(report["mapping"]["K6"],"K1")
        self.assertEqual(report["merged_individuals"],1)
        self.assertEqual(out.count(b" INDI\r\n"),5)
        self.assertEqual(out.count(b" HUSB @K1@"),2)
        self.assertEqual(out.count(b"1 FAMS "),4)
        self.assertIn(b"1 _OWNER @K1@",out)
        for tag in (b"Family 1",b"Family 2",b"Book 1",b"Book 2",b"1 SOUR @K5@",b"1 SOUR @K10@"):
            self.assertIn(tag,out)
        self.assertEqual(self.run_pass(out)[0],out)

    def test_refusals(self):
        for opts in (dict(name="Private /Test/"),dict(birth="29 FEB 1900"),dict(birth="1900"),
                     dict(extra="1 RESN privacy\n"),dict(extra="1 _PRIV Y\n"),
                     dict(extra="1 BIRT\n2 DATE 5 MAY 1900\n"),dict(extra="1 DEAT\n2 DATE 1 JAN 1890\n"),
                     dict(extra="1 SEX F\n1 SEX M\n"),dict(extra="1 _UID abcdef0123456789abcdef0123456789\n")):
            with self.subTest(opts=opts):
                raw = draft(person("A",**opts)+person("B",**opts))
                self.assertEqual(self.run_pass(raw)[0],raw)
        for b in (person("B",extra="1 _UNKNOWN value\n"),person("B",birth="6 MAY 1900"),
                  person("B",name="Other /Test/"),person("B")+person("C")):
            raw = draft(person("A")+b)
            self.assertEqual(self.run_pass(raw)[0],raw)

    def test_conflicting_parents_and_spouses(self):
        for role,back in (("CHIL","FAMC"),("HUSB","FAMS")):
            def side(i,uid):
                return (person(i,extra=f"1 {back} @F{i}@\n")+
                        person("W"+i,"Two /Test/",uid,"1899",f"1 FAMS @F{i}@\n")+
                        f"0 @F{i}@ FAM\n1 {role} @{i}@\n1 WIFE @W{i}@\n")
            raw = draft(side("A","b")+side("B","c"))
            self.assertEqual(self.run_pass(raw)[0],raw)
            out,report = self.run_pass(draft(side("A","b")+side("B","b")))
            self.assertEqual(report["merged_individuals"],1)
            self.assertEqual(out.count(f"1 {role} @K1@".encode()),2)

    def test_sibling_marriage_and_self_parent_refused(self):
        raw = draft(person("A",extra="1 FAMS @F@\n")+person("B",extra="1 FAMC @F@\n")+
                    "0 @F@ FAM\n1 HUSB @A@\n1 CHIL @B@\n")
        self.assertEqual(self.run_pass(raw)[0],raw)

    def test_conflicting_parents_of_spouse(self):
        def branch(i):
            return (person(i,extra=f"1 FAMS @F{i}@\n")+
                    person("W"+i,"Two /Test/","b","1899",f"1 FAMS @F{i}@\n1 FAMC @P{i}@\n")+
                    f"0 @F{i}@ FAM\n1 HUSB @{i}@\n1 WIFE @W{i}@\n"
                    f"0 @P{i}@ FAM\n1 HUSB @D{i}@\n1 CHIL @W{i}@\n"
                    f"0 @D{i}@ INDI\n1 NAME Parent /{i}/\n1 FAMS @P{i}@\n")
        raw = draft(branch("A")+branch("B"))
        self.assertEqual(self.run_pass(raw)[0],raw)

    def test_sibling_marriage_refused(self):
        raw = draft(person("A",extra="1 FAMS @F@\n")+person("B",extra="1 FAMS @G@\n")+
                    "0 @F@ FAM\n1 HUSB @A@\n1 CHIL @C@\n0 @G@ FAM\n1 HUSB @B@\n1 CHIL @D@\n"
                    "0 @C@ INDI\n1 FAMC @F@\n1 FAMS @M@\n0 @D@ INDI\n1 FAMC @G@\n1 FAMS @M@\n"
                    "0 @M@ FAM\n1 HUSB @C@\n1 WIFE @D@\n")
        self.assertEqual(self.run_pass(raw)[0],raw)
