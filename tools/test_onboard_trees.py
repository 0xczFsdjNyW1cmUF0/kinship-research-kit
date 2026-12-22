"""A fresh private directory contains several independent synthetic GEDCOMs."""
import json
import unittest
import test_case


class Trees(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli

    def test_multiple(self):
        src = self.home/"mixed"
        src.mkdir()
        for i in range(2):
            (src/f"{i}.ged").write_bytes(("0 HEAD\n1 SOUR Demo\n1 GEDC\n2 VERS 5.5.1\n"
              "2 FORM LINEAGE-LINKED\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME One /Sample/\n"
              f"1 BIRT\n2 DATE 1900\n1 NOTE alternative {i}\n0 TRLR\n").encode())
        args = ("onboard","--json")
        before = {p.name:p.read_bytes() for p in src.iterdir()}
        plan = json.loads(self.cli(*args,root=src))
        self.assertEqual(plan["strategy"],"compare_trees",plan)
        self.assertGreater(plan["overlap"]["candidate_count"],0)
        cmd = (*args,"--auto",self.w,plan["plan_sha256"])
        result = json.loads(self.cli(*cmd,root=src,ok=False,profile=True))
        self.assertFalse(result["ready"])
        self.assertTrue(result["outputs"]["combined.ged"])
        self.assertEqual((self.w/"combined.ged").read_bytes().count(b" INDI"),2)
        self.assertTrue((self.w/"overlaps.json").exists())
        self.assertEqual(before,{p.name:p.read_bytes() for p in src.iterdir()})
        self.cli(*cmd,root=src,ok=False)
        self.assertFalse((src/".toolkit-v1").exists())

    def test_post_union(self):
        src = self.home/"mixed"
        src.mkdir()
        for i in range(2):
            (src/f"{i}.ged").write_bytes(("0 HEAD\n1 SOUR Demo\n1 GEDC\n2 VERS 5.5.1\n"
              "2 FORM LINEAGE-LINKED\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME One /Sample/\n"
              "1 _UID 1023456789abcdef0123456789abcdef\n1 BIRT\n2 DATE 12 JAN 1900\n"
              f"1 SOUR @S1@\n0 @S1@ SOUR\n1 TITL Book {i}\n0 TRLR\n").encode())
        args = ("onboard","--json")
        plan = json.loads(self.cli(*args,root=src))
        result = json.loads(self.cli(*args,"--auto",self.w,plan["plan_sha256"],root=src,ok=False))
        self.assertEqual(result["post_union_merges"],1)
        raw = (self.w/"combined.ged").read_bytes()
        self.assertEqual(raw.count(b" INDI"),1)
        self.assertEqual(raw.count(b"1 SOUR @"),2)
        self.assertEqual((self.w/"before-dedup.ged.data").read_bytes().count(b" INDI"),2)
        sources = json.loads((self.w/"mapping.json").read_bytes())["mapping"]
        self.assertEqual(sources["0.ged"]["I1"],sources["1.ged"]["I1"])
        self.assertNotEqual(sources["0.ged"]["S1"],sources["1.ged"]["S1"])

    def test_strict_before_any_merge(self):
        import importlib
        import onboard_overlap, onboard_trees, validate_gedcom
        from types import SimpleNamespace
        app = SimpleNamespace(load=lambda key,root:importlib.import_module(key))
        r = SimpleNamespace(ROOT=None)
        def tree(key,extra,other=""):
            return ("0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n"
                    f"0 @{key}@ INDI\n1 NAME One /Test/\n1 _UID 1023456789abcdef0123456789abcdef\n"
                    f"{extra}1 BIRT\n2 DATE 12 JAN 1900\n{other}0 TRLR\n").encode()
        twins = "".join(f"0 @{key}@ INDI\n1 NAME Two /Test/\n1 _UID 3023456789abcdef0123456789abcdef\n"
                        "1 BIRT\n2 DATE 13 JAN 1900\n" for key in ("X","Y"))
        for extra,limit,other,n in [("1 RESN privacy\n",False,"",0),("1 SEX F\n1 SEX M\n",False,"",0),
                                    ("",True,"",0),("",False,twins,1)]:
            raw = [("a",tree("A",extra,other)),("b",tree("B",extra))]
            comparison = onboard_overlap.compare(raw,validate_gedcom)
            comparison["truncated"] = limit
            before,after,report,dedup,review = onboard_trees.consolidate(app,r,raw,validate_gedcom,comparison)
            self.assertEqual(before.count(b" INDI"),2+int(bool(other))*2)
            self.assertEqual(before.count(b" INDI")-after.count(b" INDI"),n)
            self.assertEqual(len(report["uid_conflicts"]),1-n)
            self.assertEqual(len(dedup["redirects"]),n)
            self.assertEqual(review["pending_pairs"],1-n)
            self.assertNotIn("pending_pairs",comparison)

    def test_sparse_tree_matching(self):
        import importlib
        import onboard_overlap, onboard_trees, validate_gedcom
        from types import SimpleNamespace
        app = SimpleNamespace(load=lambda key,root:importlib.import_module(key))
        r = SimpleNamespace(ROOT=None)
        def family(i,rich):
            return (f"0 @{i}A@ INDI\n1 NAME One /Test/\n"
                    +("1 BIRT\n2 DATE 1900\n1 SOUR @S@\n" if rich else "1 NOTE Original\n")+
                    f"1 FAMS @{i}F@\n0 @{i}B@ INDI\n1 NAME Two /Test/\n1 FAMS @{i}F@\n"
                    f"0 @{i}C@ INDI\n1 NAME Child /Test/\n1 FAMC @{i}F@\n"
                    f"0 @{i}F@ FAM\n1 HUSB @{i}A@\n1 WIFE @{i}B@\n1 CHIL @{i}C@\n")
        def tree(body):
            return ("0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n"+body+"0 TRLR\n").encode()
        rich = family("R",True)
        sparse = family("P",False)
        for detailed,plain,expected in [(rich,sparse,3),
                                      (rich.replace("2 DATE 1900","2 DATE 1900\n2 DATE 1902"),sparse,0),
                                      (rich.replace("2 DATE 1900","2 DATE 1900\n1 DEAT\n2 DATE 1890"),sparse,0),
                                      (rich+family("D",True),sparse,0),
                                      (rich,sparse.replace("One","Other"),0),
                                      (rich,sparse.replace("HUSB","TMP").replace("WIFE","HUSB").replace("TMP","WIFE"),0),
                                      (rich,sparse.replace("1 NOTE","1 RESN privacy\n1 NOTE"),0),
                                      (rich,sparse.replace("1 NOTE","1 BIRT\n2 DATE 1901\n1 NOTE"),0)]:
            raw = [("a",tree(plain)),("b",tree(detailed+"0 @S@ SOUR\n1 TITL Book\n"))]
            comparison = onboard_overlap.compare(raw,validate_gedcom)
            before,after,report,dedup,review = onboard_trees.consolidate(app,r,raw,validate_gedcom,comparison)
            self.assertEqual(report["merged_individuals"],expected)
            self.assertEqual(report["merged_families"],int(bool(expected)))
            self.assertIn(b"1 NOTE Original",after)
            self.assertIn(b"2 DATE 1900",after)
            self.assertIn(b"1 SOUR @",after)
            if expected:
                self.assertEqual(after.count(b" INDI"),3)
                self.assertEqual(after.count(b" FAM\r\n"),1)
                self.assertEqual(review["pending_pairs"],0)
            else:
                self.assertEqual(before,after)


class HistoricalBranches(unittest.TestCase):
    def test_independent_branch(self):
        import onboard_trees, onboard_ged, validate_gedcom
        before = (b"0 HEAD\n1 DATE 3 JAN 2024\n2 TIME 09:00\n0 @A@ INDI\n1 NAME John /Smith/\n"
                  b"1 FAMC @F@\n0 @F@ FAM\n1 CHIL @A@\n0 @B@ INDI\n1 NAME Test /Other/\n0 TRLR\n")
        after = before.replace(b"09:00",b"16:00")
        match = dict(left=dict(path="old",xref="A"),right=dict(path="new",xref="A"),reasons=["unique_uid"])
        versions = onboard_trees.historical_versions([("old",before),("new",after)],
                      dict(candidates=[match]),dict(old=100,new=200),onboard_ged)
        remaining = onboard_trees.separate_branches(before,versions["old"],validate_gedcom)
        self.assertIn(b"@B@ INDI",remaining)
        self.assertNotIn(b"@A@",remaining)
        self.assertNotIn(b"@F@",remaining)

        more = before.replace(b"1 FAMC",b"1 NOTE @N@\n1 FAMC").replace(b"0 TRLR",(
            b"0 @C@ INDI\n1 FAMC @X@\n2 STAT disproven\n0 @X@ FAM\n1 CHIL @C@\n"
            b"0 @N@ NOTE old hypothesis\n0 TRLR"))
        kept = onboard_trees.separate_branches(more,versions["old"],validate_gedcom)
        self.assertNotIn(b"hypothesis",kept)
        self.assertNotIn(b"disproven",kept)
        with self.assertRaisesRegex(ValueError,"relationship status"):
            onboard_trees.consolidate(None,None,[("old",more)],validate_gedcom,{})
        for other,pairs,stamps in [(after,[dict(match,conflicts=["different_uid"])],{}),
                                   (after,[match,match],{}),(after,[match],dict(old=200,new=100)),
                                   (after.replace(b"1 DATE",b"1 NOTE"),[match],{})]:
            with self.assertRaises(ValueError):
                onboard_trees.historical_versions([("old",before),("new",other)],
                                                 dict(candidates=pairs),stamps,onboard_ged)
