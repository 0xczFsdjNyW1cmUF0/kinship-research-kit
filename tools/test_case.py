"""Portable case exchange tests. Only fictional records, no external skills."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CODE = Path(__file__).resolve().parents[1]
TABLES = {
    "person-register.csv": "person_id,preferred_label,source_artifact_ids\nP1,One,A1\nP2,Two,A1\n",
    "artifact-register.csv": "artifact_id,source_title,archival_reference,record_date,person_ids,status,related_claim_ids,extra\nA1,Doc,X,1900,P1;P2,ok,C1,\"a,b\"\n",
    "claims-register.csv": "claim_id,subject_person_ids,claim_text,status,confidence,artifact_ids,contradicting_artifact_ids\nC1,P1;P2,Test,hypothesis,low,A1,\n",
    "relationship-register.csv": "relationship_id,person_a_id,person_b_id,relationship_type,claim_ids,supporting_artifact_ids\nR1,P1,P2,parent-of,C1,A1\n",
    "search-log.csv": "search_id,timestamp,target_person_ids,research_goal,result_status,artifact_ids\nS1,0,P1,Demo,negative,\n",
}


class Exchange(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.src, self.w = self.home/"input", self.home/"new case"
        self.src.mkdir()
        for name, text in TABLES.items():
            (self.src/name).write_bytes(text.replace("\n","\r\n").encode("utf-8-sig"))

    def cli(self, *args, root=None, profile=False, ok=True):
        dest = root or self.w
        location = ["--workspace", dest]
        if profile:
            path = self.home/"config.json"
            path.write_text(json.dumps({"workspace":str(dest)}))
            location = ["--profile", path]
        p = subprocess.run([sys.executable, "-IB", CODE/"toolkit.py", *location, *args],
                           capture_output=True, encoding="utf-8", cwd=self.home)
        self.assertNotIn("Traceback", p.stderr)
        self.assertEqual(p.returncode == 0, ok, p.stdout+p.stderr)
        return p.stdout+p.stderr

    def inspect(self):
        return self.cli("case","inspect",self.src).splitlines()[-1].split()[-1]

    def create(self):
        self.cli("case","import",self.src,self.inspect(),profile=True)

    def test_roundtrip(self):
        (self.src/"claims-history.csv").write_text("claim_id,seq,text\nC1,1,old\nC1,2,new\n")
        (self.src/"case-intake.yaml").write_text("purpose: demo\n")
        (self.src/"photos").mkdir()
        (self.src/"photos/README.md").write_text("Demo")
        (self.src/"photos/private.jpg").write_bytes(b"demo")
        inspection = json.loads(self.cli("case","inspect",self.src,"--json"))
        self.assertEqual(inspection["sha256"], self.inspect())
        self.assertEqual(inspection["excluded"], ["photos/private.jpg"])
        self.create()
        audit = json.loads(self.cli("case","audit","--json"))
        self.assertEqual(audit["rows"]["person-register.csv"],2)
        self.assertFalse(audit["kinship_verified"])
        self.cli("index","refresh","--initialize")
        self.assertIn("P1",self.cli("store","search","One","--literal"))
        self.cli("case","audit")
        report = self.cli("store","backup")
        self.assertIn("person-register.csv", report)
        snap, digest = report.splitlines()[-1].rsplit(" ",1)
        restored = self.home/"recovered"
        self.cli("restore",snap,digest,root=restored)
        target = self.home/"output"
        self.cli("case","export",target,root=restored)
        self.cli("case","export",target,ok=False)
        for p in self.src.rglob("*"):
            if p.is_file() and p.suffix != ".jpg":
                self.assertEqual(p.read_bytes(),(target/p.relative_to(self.src)).read_bytes())
        self.assertFalse((target/"photos/private.jpg").exists())
        self.assertFalse((target/"search-register.csv").exists())

    def test_empty_templates_and_extra_columns(self):
        for p in self.src.iterdir():
            p.write_bytes(p.read_bytes().splitlines(keepends=True)[0])
        self.create()
        self.cli("index","refresh","--initialize")
        self.cli("store","verify","--live")

    def test_invalid_inputs(self):
        for name, text in (("person-register.csv","P1,again,A1\n"),
                           ("claims-history.csv","claim_id,seq,text\nC1,1,a\nC1,01,b\n"),
                           ("search-log.csv","S2,0,P9,test,ok,\n"),
                           ("relationship-register.csv","R2,P1,P2,parent-of,C9,A1\n"),
                           ("claims-register.csv","C2,P1,test,hypothesis,low,A9,\n")):
            p = self.src/name
            old = p.read_bytes() if p.exists() else None
            p.write_bytes((old or b"")+text.encode())
            self.cli("case","inspect",self.src,ok=False)
            if old is None:
                p.unlink()
            else:
                p.write_bytes(old)
        self.assertFalse(self.w.exists())

    def test_changed_source_and_links(self):
        pin = self.inspect()
        p = self.src/"person-register.csv"
        p.write_bytes(p.read_bytes()+b"P3,Three,A1\n")
        self.cli("case","import",self.src,pin,ok=False)
        self.assertFalse(self.w.exists())
        p.rename(self.home/"copy")
        if os.name == "nt":
            p.hardlink_to(self.home/"copy")
        else:
            p.symlink_to(self.home/"copy")
        self.cli("case","inspect",self.src,ok=False)

    def test_update_rolls_back(self):
        self.create()
        key = "registers/claims-register.csv"
        p = self.w/key
        old = p.read_bytes()
        rev = self.cli("store","status").split()[1]
        for data in (old.splitlines(keepends=True)[0],old.replace(b"A1",b"A9")):
            p.write_bytes(data)
            self.cli("store","import","--author","tester","--base",rev,
                     "--file",key,sha256(data).hexdigest(),ok=False)
            self.assertEqual(self.cli("store","status").split()[1],rev)
        p.write_bytes(old)
        self.cli("case","audit")

    def test_nested_and_ambiguous_layouts(self):
        nested = self.src/"registers"
        nested.mkdir()
        for name in TABLES:
            (self.src/name).rename(nested/name)
        other = self.src/"claims-register.csv"
        other.write_text(TABLES[other.name])
        self.assertIn("ambiguous", self.cli("case","inspect",self.src,ok=False))
        other.unlink()
        (nested/"search-register.csv").write_text("private")
        report = self.cli("case","inspect",self.src)
        self.assertIn("exclude registers/search-register.csv",report)
        self.create()
        self.assertNotEqual((self.w/"registers/search-register.csv").read_text(),"private")
        self.cli("case","import",self.src,self.inspect(),ok=False)

    def test_missing_and_private_files(self):
        path = self.src/"claims-register.csv"
        if os.name == "nt":
            (self.home/"extra").hardlink_to(path)
            self.cli("case","inspect",self.src,ok=False)
        else:
            path.chmod(0o644)
            self.assertIn("private",self.cli("case","inspect",self.src,ok=False))
        path.unlink()
        self.assertIn("missing",self.cli("case","inspect",self.src,ok=False))

    def test_legacy_and_transaction(self):
        self.cli("init")
        (self.w/"extra.csv").write_text("not tracked")
        report = self.cli("store","backup")
        self.assertIn("Excluded CSV: extra.csv",report)
        self.assertIn("Incomplete upstream case",report)
        self.cli("case","audit",ok=False)
        rev = self.cli("store","status").split()[1]
        args = ["store","import","--base",rev,"--author","tester"]
        for name in TABLES:
            key = "registers/"+name
            data = (self.src/name).read_bytes()
            (self.w/key).write_bytes(data)
            args.extend(["--file",key,sha256(data).hexdigest()])
        self.cli("store","backup",ok=False)
        self.cli(*args)
        self.cli("case","audit")
        self.cli("store","verify","--live")
