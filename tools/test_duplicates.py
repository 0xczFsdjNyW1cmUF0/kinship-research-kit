"""Offline byte lookups across a fictional working tree and later receipts."""
from hashlib import sha256
import json
import unittest

import test_review


class Duplicates(unittest.TestCase):
    cli = test_review.Review.cli
    copy = test_review.Review.copy
    dispatch_plan = test_review.Review.dispatch_plan

    def setUp(self):
        test_review.Review.setUp(self)
        self.dispatch_plan()
        self.tree = self.work/"tree.ged"
        self.download = self.home/"different name.pdf"
        self.raw = b"%PDF-1.4\n% synthetic only\n%%EOF\n"
        self.digest = sha256(self.raw).hexdigest()
        self.download.write_bytes(self.raw)
        self.a = "images/record.png"
        self.b = "Другая ветка/копия.pdf"
        (self.work/self.a).write_bytes(self.raw)
        (self.work/self.b).parent.mkdir()
        (self.work/self.b).write_bytes(self.raw)
        (self.work/"images"/self.download.name).write_bytes(b"other")
        self.catalog = self.home/"index.json"
        self.build()

    def build(self):
        self.tree_digest = sha256(self.tree.read_bytes()).hexdigest()
        self.catalog.write_bytes(self.cli("catalog", "build", self.tree.name, self.tree_digest, "--json").encode())
        self.pin = sha256(self.catalog.read_bytes()).hexdigest()

    def query(self, *args, rc=0, profile=False):
        out = self.cli("duplicates", self.catalog, self.pin, self.download, self.digest,
                       "--json", *args, profile=profile, rc=rc)
        if not rc:
            return json.loads(out)

    def test_session_duplicate_pin(self):
        args = ("lookup","--session","--catalog",self.catalog,self.pin,"--file",self.download,self.digest)
        line = json.dumps(dict(file=True))+chr(10)
        import subprocess
        import sys
        import test_case
        expected = self.query("--brief")
        cmd = [sys.executable,"-IB","-X","utf8",test_case.CODE/"toolkit.py","--workspace",self.work,*args]
        with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
            try:
                ready = json.loads(proc.stdout.readline())
                proc.stdin.write(line.encode())
                proc.stdin.flush()
                result = json.loads(proc.stdout.readline())
                self.assertEqual(result.pop("revision"),ready["revision"])
                self.assertIsNone(result.pop("next_offset"))
                self.assertEqual(result,expected)
                self.download.write_bytes(self.raw+b"x")
                out,err = proc.communicate(line.encode())
                self.assertEqual(proc.returncode,1)
                self.assertFalse(json.loads(out)["ready"])
                self.assertNotIn(b"Traceback",err)
            finally:
                if proc.poll() is None:
                    proc.kill()

    def test_branches_and_pages(self):
        report = self.query()
        summary = json.loads(self.cli("lookup","--catalog",self.catalog,self.pin,
                                      "--file",self.download,self.digest,profile=True))
        self.assertEqual(summary["verified_count"],report["verified_count"])
        self.assertNotIn("matches",summary)
        self.assertTrue(summary["details_omitted"])
        self.assertFalse(report["coverage_complete"] or report["verified_fact"])
        self.assertEqual(report["verified_count"], 2)
        paths = {m["file"]:m for m in report["matches"]}
        self.assertEqual(set(paths), {self.a, self.b})
        self.assertTrue(all(m["status"]=="verified" for m in paths.values()))
        self.assertIn(("I1","BIRT"), [(e["xref"],e["event"]) for e in paths[self.a]["events"]])
        first = self.query("--limit","1",profile=True)
        second = self.query("--limit","1","--offset",str(first["next_offset"]))
        self.assertEqual(first["matches"]+second["matches"], report["matches"])
        self.assertIsNone(second["next_offset"])
        self.assertEqual(self.download.read_bytes(), self.raw)
        self.assertFalse((self.work/"evidence-v1").exists())

    def test_receipts_after_build_and_stale_tree(self):
        head = json.loads(self.cli("identity","queue",self.catalog,self.pin,"--json"))["head"]
        self.cli("identity","decide",self.catalog,self.pin,"I1","P1","confirm","--head",head,
                 "--reviewer","operator","--manual","--json",data="Checked source")
        plan = self.home/"receipt.json"
        for artifact in ("A-0001", "A-0002"):
            plan.write_bytes(json.dumps(dict(schema=1, tree=self.tree.name, tree_sha256=self.tree_digest,
                xref="I1", event="BIRT", line=4, artifact=artifact, resource="demo", locator="Book 1 p25",
                captured_at="2026-01-02T18:35:10Z", sha256=self.digest)).encode())
            item = json.loads(self.cli("catalog", "capture", self.download, plan,
                                       sha256(plan.read_bytes()).hexdigest(), "--json"))
        matches = self.query(profile=True)
        self.assertEqual(matches["verified_count"], 3)
        rows = {m["file"]:m for m in matches["matches"]}
        evidence = rows[item["file"]]
        self.assertFalse(evidence["cataloged"])
        self.assertEqual({e["artifact"] for e in evidence["receipts"]}, {"A-0001","A-0002"})
        self.assertEqual(rows[self.a]["events"][0]["person_ids"], ["P1"])
        self.assertTrue(all(e["event_linked"] and e["person_ids"]==["P1"] for e in evidence["receipts"]))
        self.build()
        self.assertEqual(self.query()["total"], 3)
        self.tree.write_bytes(self.tree.read_bytes().replace(b"1900", b"1901"))
        stale = self.query()
        self.assertFalse(stale["tree_current"])
        self.assertEqual(stale["verified_count"], 3)
        for row in stale["matches"]:
            for event in row["events"]+row["receipts"]:
                self.assertFalse(event["tree_current"] or event["person_ids"])
        (self.work/item["file"]).write_bytes(b"edited")
        self.assertEqual(self.query()["stale_count"], 1)
        next((self.work/item["file"]).parent.glob("*.json")).write_bytes(b"{}")
        self.query(rc=1)

    def test_live_and_partial_coverage(self):
        (self.work/self.a).unlink()
        (self.work/self.b).write_bytes(b"changed")
        (self.work/"new.pdf").write_bytes(self.raw)
        report = self.query()
        self.assertEqual(report["verified_count"], 0)
        self.assertEqual(report["stale_count"], 2)
        self.assertEqual({m["file"]:m["status"] for m in report["matches"]},
                         {self.a:"missing",self.b:"changed"})
        self.assertFalse(report["gaps"]["other_new_files_checked"])
        self.build()
        self.assertEqual(self.query()["matches"][0]["file"], "new.pdf")
        self.download.write_bytes(self.raw+b"different")
        self.digest = sha256(self.download.read_bytes()).hexdigest()
        result = self.query()
        self.assertEqual(result["matches"], [])
        self.assertFalse(result["coverage_complete"])

    def test_pins_and_boundaries(self):
        self.query("--limit", "0", rc=1)
        self.query("--offset", "-1", rc=1)
        self.catalog.write_bytes(self.catalog.read_bytes()+b" ")
        self.query(rc=1)
        self.build()
        self.download.write_bytes(self.raw+b"changed")
        self.query(rc=1)
        self.download.write_bytes(b"not an image")
        self.digest = sha256(self.download.read_bytes()).hexdigest()
        self.query(rc=1)
        self.download = self.work/self.a
        self.digest = sha256(self.raw).hexdigest()
        self.query(rc=1)

    def test_catalog_workspace_and_path(self):
        obj = json.loads(self.catalog.read_bytes())
        for changed in (dict(obj, workspace="wrong"),dict(obj, documents={"../escape.pdf":self.digest}),
                        dict(obj, documents={"originals/scan.pdf":self.digest}),
                        dict(obj, documents={"images/RECORD.png":self.digest})):
            self.catalog.write_bytes(json.dumps(changed).encode())
            self.pin = sha256(self.catalog.read_bytes()).hexdigest()
            self.query(rc=1)

    def test_explicit_register_links(self):
        path = self.work/"registers/artifact-register.csv"
        header, row = path.read_text().splitlines()
        path.write_bytes((header+",local_path,sha256\n"+row+","+self.b+","+"0"*64+"\n").encode())
        self.build()
        result = self.query()
        entries = {m["file"]:m["artifacts"] for m in result["matches"]}
        self.assertTrue(result["register_current"])
        self.assertEqual(entries[self.a], [])
        item, = entries[self.b]
        self.assertEqual(item["person_ids"], ["P1","P2"])
        self.assertFalse(item["declared_hash_matches_catalog"])
        path.write_bytes(path.read_bytes().replace(b"P1;P2", b"P2"))
        stale = self.query()
        self.assertFalse(stale["register_current"])
        self.assertFalse(any(m["artifacts"] for m in stale["matches"]))
