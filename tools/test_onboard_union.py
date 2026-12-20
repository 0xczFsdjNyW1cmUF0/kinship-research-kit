"""In-memory fictional trees only."""
import unittest
from uuid import UUID
import validate_gedcom


def tree(records,extra="",charset="1 CHAR UTF-8\n"):
    text = "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n2 FORM LINEAGE-LINKED\n"+charset+extra+records+"0 TRLR\n"
    return text.encode()


class Union(unittest.TestCase):
    def combine(self,*inputs):
        import onboard_union
        raw,result = onboard_union.combine(list(inputs),validate_gedcom)
        fields = validate_gedcom.validated_fields(raw)
        self.assertEqual(len([1 for _,_,tag,_ in fields if tag=="HEAD"]),1)
        self.assertFalse(any(tag=="FILE" for _,_,tag,_ in fields))
        self.assertFalse(result["verified_fact"])
        return raw.decode(),result

    def test_namespace_and_original_headers(self):
        records = ("0 @I1@ INDI\n1 NAME One\n1 SOUR @S1@\n1 OBJE @M1@\n1 _EDGE @X1@\n"
                   "1 NOTE Literal @@I1@@\n0 @S1@ SOUR\n1 TITL Book\n0 @M1@ OBJE\n"
                   "1 FILE https://invalid.example/input.png\n2 FORM png\n"
                   "0 @X1@ _EXTRA\n1 _OWNER @I1@\n0 @U1@ SUBM\n1 NAME Author\n")
        first = tree(records,"1 SUBM @U1@\n1 NOTE Исходные данные\n")
        other = tree(records,"1 NOTE Other header\n",charset="")
        text,result = self.combine(("a.ged",first),("б.ged",other),("copy.ged",first))
        a,b = (result["mapping"][name] for name in ("a.ged","б.ged"))
        self.assertFalse(set(a.values()) & set(b.values()))
        self.assertEqual(a,result["mapping"]["copy.ged"])
        self.assertEqual(len(result["duplicates"]),1)
        self.assertIn("Исходные данные",text)
        self.assertIn("Other header",text)
        self.assertIn("SUBM @"+a["U1"]+"@",text)
        self.assertEqual(result["inactive_files"],2)
        for group in (a,b):
            for tag,key in (("OBJE","M1"),("SOUR","S1"),("_EDGE","X1"),("_OWNER","I1")):
                self.assertIn(tag+" @"+group[key]+"@",text)
        self.assertEqual(text.count("1 NOTE Literal @@I1@@"),2)

    def family(self,prefix="",extra="",daughter="1901",father="1872",pointer="",surname="Smith"):
        return tree(f"0 @{prefix}A@ INDI\n1 NAME Parent /{surname}/\n"
                    f"1 _UID {UUID(int=123456789012345678902)}\n1 BIRT\n2 DATE {father}\n"
                    f"1 FAMS @{prefix}F@\n{extra}"
                    f"0 @{prefix}B@ INDI\n1 NAME Child /{surname}/\n"
                    f"1 UID 42aec55cf0de4f1db63f31ac2a56dc44\n1 BIRT\n2 DATE {daughter}\n"
                    f"1 FAMC @{prefix}F@\n{pointer}"
                    f"0 @{prefix}F@ FAM\n1 HUSB @{prefix}A@\n1 CHIL @{prefix}B@\n")

    def test_union_keeps_subsets_until_dedup(self):
        full = self.family(extra="1 RESI\n2 PLAC Town\n")
        part = self.family(prefix="X")
        text,result = self.combine(("one",full),("two",part))
        self.assertEqual(result["merged_individuals"],0)
        self.assertEqual(result["merged_families"],0)
        self.assertEqual(text.count(" INDI\r\n"),4)
        self.assertIn("2 PLAC Town",text)
        for key in ("A","B","F"):
            self.assertNotEqual(result["mapping"]["one"][key],result["mapping"]["two"]["X"+key])
        for conflict in (self.family("X",daughter="1900"),self.family("X",surname="Other"),
                         self.family("X",extra="1 RESI\n2 PLAC Another town\n"),
                         self.family("X",pointer="1 _PARENT @XA@\n")):
            text,result = self.combine(("one",full),("conflict",conflict))
            self.assertEqual(result["merged_individuals"],0)
            self.assertEqual(result["merged_families"],0)
            self.assertEqual(len(result["uid_conflicts"]),2)
            self.assertEqual(text.count(" INDI\r\n"),4)
            self.assertEqual(text.count(" FAM\r\n"),2)

    def test_unknown_roles_and_repeated_uid(self):
        person = "0 @A@ INDI\n1 NAME One\n1 _UID fab67cbcd5424e4cbcbc2ff222e8dc41\n"
        single = tree(person)
        richer = tree(person+"1 NOTE extra\n")
        _,result = self.combine(("long",richer),("short",single))
        self.assertEqual(result["merged_individuals"],0)
        twins = tree(person+person.replace("@A@","@B@"))
        _,result = self.combine(("one",single),("twins",twins))
        self.assertEqual(result["merged_individuals"],0)
        self.assertEqual(len(result["uid_conflicts"]),2)

    def test_no_dangling_or_mixed_inputs(self):
        import onboard_union
        original = tree("0 @I1@ INDI\n1 NAME One\n")
        for changed in (original.replace(b"5.5.1",b"7.0"),original.replace(b"UTF-8",b"ANSI"),
                        original.replace(b"1 CHAR UTF-8\n",b"1 NOTE \xc3\xa9\n"),
                        original.replace(b"1 CHAR",b"1 CHAR ASCII\n1 CHAR"),
                        tree("0 @B@ INDI\n1 _OTHER @I1@\n"),
                        tree("0 @B@ INDI\n0 @X@ _OTHER @I1@\n"),
                        tree("0 @B@ INDI\n1 NOTE ambiguous @B@ pointer\n")):
            with self.assertRaises(ValueError):
                onboard_union.combine([("one",original),("two",changed)],validate_gedcom)
        for inputs in ([],[("bad\npath",original)],[("one",original),("one",original)]):
            with self.assertRaises(ValueError):
                onboard_union.combine(inputs,validate_gedcom)

    def test_split_pointer_rejected(self):
        import onboard_union
        base = tree("0 @S@ SOUR\n1 TITL Book\n0 @P@ INDI\n1 NAME One\n")
        for parts in ("2 SOUR\n3 CONC @K\n3 CONC 1@\n",
                      "2 _REF @K\n3 CONC 1@\n","2 SOUR @S@\n3 CONC suffix\n"):
            unsafe = tree("0 @P@ INDI\n1 BIRT\n"+parts+"0 @S@ SOUR\n1 TITL Other\n")
            with self.assertRaises(ValueError):
                onboard_union.combine([("a",base),("b",unsafe)],validate_gedcom)

    def test_ambiguous_uid_and_no_facts(self):
        uid = "fab67cbcd5424e4cbcbc2ff222e8dc41"
        name = f"0 @X@ INDI\n1 NAME One\n1 _UID {uid}\n"
        dated = name+"1 BIRT\n2 DATE 1912\n"
        duplicate = f"0 @Y@ INDI\n1 NAME Two\n1 _UID {uid}\n1 _UID 997bb9999f7647f194f293e0ea68aa17\n"
        ambiguous = dated+"1 BIRT\n2 DATE 1903\n"
        repeated = dated+"2 DATE 1903\n"
        for first,second in ((dated+duplicate,dated),(dated,dated+duplicate),(name,name),
                             (ambiguous,ambiguous),(repeated,repeated)):
            _,report = self.combine(("a",tree(first)),("b",tree(second,"1 NOTE other\n")))
            self.assertEqual(report["merged_individuals"],0)

    def test_normalize_only_clear_dates_and_text(self):
        value = "Длинное поле @@ссылка@@ без потери текста и пробелов. "*22+"конец"
        more = "Продолжение с пробелами и @@. "*24+"итог"
        last = "конец"*103
        ged = tree("0 @I@ INDI\n1 NAME One\n1 BIRT\n2 DATE 07  MAY  1901\n"
                   "1 DEAT\n2 DATE 29  FEB 1900\n1 NOTE "+value+"\n2 CONT "+more+"\n2 CONC "+last+"\n"
                   "1 SOUR @S@\n2 PAGE "+value+"\n0 @S@ SOUR\n1 TITL "+more+"\n1 AUTH "+last+"\n"
                   "0 @N@ NOTE "+value+"\n")
        text,report = self.combine(("a",ged))
        self.assertIn("2 DATE 07 MAY 1901\r\n",text)
        self.assertIn("2 DATE 29  FEB 1900\r\n",text)
        self.assertNotIn("3 CONC "+last[:5],text)
        lines = text.splitlines()
        for i,line in enumerate(lines):
            self.assertLessEqual(len(line)+2,255)
            if " CONC " in line:
                self.assertFalse(lines[i-1].endswith(" ") or " CONC  " in line)
                self.assertEqual(line.count("@")%2,0)
        records = list(map(tuple,validate_gedcom.validated_fields(text.encode())))
        self.assertIn((1,None,"NOTE",value+"\n"+more+last),records)
        self.assertIn((2,None,"PAGE",value),records)
        self.assertIn((1,None,"TITL",more),records)
        self.assertIn((1,None,"AUTH",last),records)
        self.assertTrue(any(d==0 and t=="NOTE" and v==value for d,_,t,v in records))
        self.assertEqual(report["normalized_dates"],1)

    def test_strict_dates_and_uid(self):
        uid = "0123456789abcdef"*2
        for fields,more in (("2 DATE 31 FEB 1900",""),("2 DATE BET 1900 AND 1902",""),
                            ("2 DATE 1900\n2 PLAC A\n2 PLAC B",""),
                            ("2 DATE 1900\n1 CHR\n2 DATE 1900\n1 CHR\n2 DATE 1901",""),
                            ("2 DATE 1900","0 @Y@ INDI\n1 _UID {"+uid+"}\n"),
                            ("2 DATE 1900","0 @Y@ INDI\n1 _UID "+uid[:16]+"\n2 CONC "+uid[16:]+"\n")):
            row = "0 @X@ INDI\n1 NAME One\n1 _UID "+uid+"\n1 BIRT\n"+fields+"\n"
            _,result = self.combine(("a.ged",tree(row+more)),("b.ged",tree(row.replace("@X@","@Z@"))))
            self.assertEqual(result["merged_individuals"],0)

    def test_partial_date_and_chronology(self):
        row = "0 @X@ INDI\n1 NAME One\n1 _UID 0123456789abcdef0123456789abcdef\n1 BIRT\n2 DATE 1900\n"
        text,report = self.combine(("a.ged",tree(row+"1 DEAT\n2 DATE 1890\n")),
                                   ("b.ged",tree(row.replace("@X@","@Y@"))),
                                   ("c.ged",tree("0 @Z@ INDI\n1 BIRT\n2 DATE ABT  JAN 1890\n")))
        self.assertIn("2 DATE ABT JAN 1890\r\n",text)
        self.assertEqual(report["merged_individuals"],0)
