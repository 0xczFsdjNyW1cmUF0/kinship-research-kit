"""Read-only relinking on synthetic migrated and captured files."""
from hashlib import sha256
import json
import shutil
import unittest

import test_case
import test_identity


class Relink(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli
    create = test_case.Exchange.create
    inspect = test_case.Exchange.inspect

    def start(self,*rows):
        (self.src/"artifact-register.csv").write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,local_path,sha256\n"
            +"".join(f"A{i},Synthetic,Book 25,1900,P1,ok,{name},{digest}\n"
                     for i,(name,digest) in enumerate(rows,1)),encoding="utf-8")
        self.create()

    def relink(self,*args,profile=False):
        return json.loads(self.cli("project","relink","--json",*args,profile=profile))

    def test_move_conflict_and_multiple_copies(self):
        digest = sha256(b"example").hexdigest()
        self.start(("originals/page.jpg",digest),("other.jpg",digest),("","bad"),("",digest))
        folder = self.w/"working-copies"
        folder.mkdir()
        (folder/"page.jpg").write_bytes(b"example")
        (self.w/"other.jpg").write_bytes(b"different")
        before = self.cli("case","audit","--json")
        result = self.relink()
        self.assertEqual([x["state"] for x in result["rows"]],
                         ["relocated","conflict","invalid_digest","by_hash"])
        self.assertIn("migration_path",result["rows"][0]["matches"][0]["reasons"])
        self.assertEqual(result["rows"][1]["conflicts"][0]["file"],"other.jpg")
        brief = self.relink("--brief",profile=True)
        self.assertEqual(brief["counts"],result["counts"])
        for value in ("rows","A1","page.jpg","Synthetic",digest):
            self.assertNotIn(value,json.dumps(brief))
        self.assertEqual(before,self.cli("case","audit","--json"))
        (self.w/"other.jpg").write_bytes(b"example")
        (folder/"page.jpg").rename(folder/"page.untracked")
        self.assertEqual(self.relink()["rows"][1]["state"],"exact")
        (self.w/"other.jpg").write_bytes(b"different")
        (folder/"page.untracked").rename(folder/"page.jpg")
        (self.w/"copy.jpg").write_bytes(b"example")
        page = self.relink("--limit","1")
        self.assertEqual(page["counts"]["ambiguous"],2)
        self.assertEqual(len(page["rows"][0]["matches"]),2)
        self.assertEqual(page["next_offset"],1)
        self.assertEqual(self.relink("--offset","1")["rows"][0]["state"],"conflict")

    def test_weak_hints_scope_and_drift(self):
        outside = self.home/"private.jpg"
        outside.write_bytes(b"outside")
        digest = sha256(b"outside").hexdigest()
        self.start(("../private.jpg",digest),("old/leaf.txt",""),("",""))
        shutil.copytree(self.src,self.w/"foreign/registers")
        (self.w/"foreign/private.jpg").write_bytes(b"outside")
        folder = self.w/"imported-documents"
        folder.mkdir()
        (folder/"leaf.txt.data").write_bytes(b"leaf")
        result = self.relink()
        self.assertEqual(result["counts"]["foreign_cases"],1)
        self.assertEqual(result["rows"][0]["state"],"unresolved")
        self.assertEqual(result["rows"][1]["hints"][0]["reasons"],["basename"])
        (self.w/"Book_25.jpg").write_bytes(b"hint")
        result = self.relink()
        self.assertEqual(result["counts"]["hints_only"],3)
        self.assertEqual(result["rows"][2]["hints"][0]["reasons"],["archival_reference"])
        self.assertFalse(result["rows"][2]["matches"])
        self.assertFalse(result["rows"][0]["hints"][0]["hash_matches"])
        self.assertTrue(result["rows"][1]["multiple_hints"])
        self.assertFalse(result["network_authorized"])
        self.cli("project","relink","--json","--limit","0",ok=False)
        (self.w/"drift.md").write_bytes(b"untracked")
        self.cli("project","relink","--json",ok=False)


class Receipt(unittest.TestCase):
    setUp = test_identity.Identity.setUp
    cli = test_identity.Identity.cli
    copy = test_identity.Identity.copy
    dispatch_plan = test_identity.Identity.dispatch_plan
    build = test_identity.Identity.build
    receipt = test_identity.Identity.receipt

    def test_capture_is_checked(self):
        saved = self.receipt()
        report = json.loads(self.cli("project","relink","--json"))
        self.assertGreater(report["counts"]["documents"],0)
        (self.work/saved["file"]).write_bytes(b"%PDF-Edited")
        self.cli("project","relink","--json",rc=1)


class Compound(unittest.TestCase):
    def test_components(self):
        import relink
        hashes = {key:sha256(key.encode()).hexdigest() for key in ["a.jpg","b.jpg","c.jpg"]}
        index = relink.indices(hashes,[])
        def check(value,expected,files):
            row = dict(artifact_id="A",source_url_or_path=value,sha256=hashes["c.jpg"])
            state,info = relink.evaluate(row,hashes,index,True)
            self.assertEqual(state,expected)
            self.assertEqual(info["local_files"],files)
        check("../a.jpg + ../b.jpg","conflict",["a.jpg","b.jpg"])
        check("../a.jpg + ../missing.jpg","ambiguous",["a.jpg","c.jpg"])
        for separator in (";../",";./",";"," + "):
            check("lost.jpg"+separator+"gone.jpg","ambiguous",["c.jpg"])
        check("https://example.invalid/a + ../b.jpg","conflict",["b.jpg"])
        self.assertNotIn("a.jpg",relink.references("../a.jpg (2).jpg"))
        self.assertNotIn("a.jpg",relink.references("../a.jpg (front) / ../b.jpg"))
        self.assertEqual(relink.references("../../secret.jpg"),[None])
