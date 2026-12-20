"""Loose CSV schemas and proposals for synthetic flat inventories."""
import importlib.util
from pathlib import Path
import unittest
import test_case


def load(name):
    spec = importlib.util.spec_from_file_location(name,Path(__file__).with_name(name+".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


r = load("research")
api = load("onboard_sets")


def files():
    return {f"random-{i}.csv":text.replace("\n","\r\n").encode("utf-8-sig")
            for i,text in enumerate(test_case.TABLES.values())}


class Sets(unittest.TestCase):
    def test_loose_duplicates_and_versions(self):
        data = files()
        data["one.csv"] = data["random-0.csv"]
        data["different.csv"] = data["random-2.csv"].replace(b"Test",b"Revised")
        data["noise.csv"] = b"other,other2\n1,2\n"
        data["broken.csv"] = data["random-4.csv"].replace(b"P1",b"P845")
        result = api.discover(r,data)
        self.assertEqual(len(result["sets"]),2)
        self.assertNotEqual(*[row["id"] for row in result["sets"]])
        self.assertTrue(all(row["conflicting_ids"] for row in result["sets"]))
        self.assertEqual(len(result["aliases"]),1)
        self.assertNotIn("noise.csv",result["registers"])
        for row in result["sets"]:
            self.assertNotIn("broken.csv",row["paths"].values())
            self.assertEqual(set(row["paths"]),r.case_format["REQUIRED"])
            self.assertGreater(row["reciprocal_links"],0)
        self.assertEqual(result,api.discover(r,dict(reversed(list(data.items())))))

    def test_no_misleading_empty_combinations(self):
        blank = {k:v.splitlines()[0]+b"\n" for k,v in files().items()}
        self.assertFalse(api.discover(r,blank)["sets"])
        data = files()
        data["random-3.csv"] = blank["random-3.csv"]
        data["variant.csv"] = blank["random-3.csv"]+b"\n"
        self.assertEqual(len(api.discover(r,data)["sets"]),1)
        data["bad.csv"] = data["random-2.csv"]+b"C1,P1,Conflict,test,low,A1,\n"
        data["ambiguous.csv"] = b"person_id,preferred_label,relationship_id,person_a_id,person_b_id,relationship_type\n"
        result = api.discover(r,data)
        self.assertIn("bad.csv",result["invalid"])
        self.assertIn("ambiguous.csv",result["ambiguous"])

    def test_full_linked_set_ranks_before_old_and_unrelated(self):
        data = files()
        data["incomplete.csv"] = data["random-0.csv"].replace(b"P2,Two,A1\r\n",b"")
        data["older.csv"] = data["random-1.csv"].replace(b"ok,C1",b"ok,")
        data["foreign.csv"] = data["random-2.csv"].replace(b"C1,",b"C5,")
        result = api.discover(r,data)
        best = result["sets"][0]
        self.assertEqual(best["rows"],6)
        self.assertEqual(set(best["paths"].values()),set(files()))
        self.assertFalse(result["truncated"])

    def test_large_version_pool(self):
        data = {}
        # Independent revisions retain IDs while adding progressively more rows.
        lengths = (40,89,68,11,45)
        versions = (8,14,14,8,9)
        for kind,text in enumerate(test_case.TABLES.values()):
            header,body = text.split("\n",1)
            key = body.split(",")[0]
            for i in range(versions[kind]):
                n = lengths[kind]-len(body.splitlines())-i
                more = "".join(body.splitlines(True)[0].replace(key+",",f"{key}-{j},",1) for j in range(n))
                raw = (header+"\n"+body+more).encode()
                data[f"{kind}_{i:02}.csv"] = raw
                data[f"copy{kind}_{i:02}.csv"] = raw
        for i in range(10):
            data[f"other-{i}.csv"] = b"unrelated,log\nA,B\n"
        self.assertEqual(len(data),116)
        result = api.discover(r,data)
        self.assertTrue(result["truncated"])
        self.assertTrue(result["sets"])
        self.assertEqual(result["sets"][0]["rows"],sum(lengths))
        self.assertEqual(len(result["aliases"]),sum(versions))
        self.assertEqual(result["combinations_checked"],112896)
        self.assertLessEqual(len(result["sets"]),api.MAX_RESULTS)
