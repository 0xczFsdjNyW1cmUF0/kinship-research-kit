"""Private card drafts and explicit conflict handling."""
from hashlib import sha256
import json
import unittest
import test_drift


class Draft(unittest.TestCase):
    setUp = test_drift.Drift.setUp
    cli = test_drift.Drift.cli

    def save(self,card,path,rc=0):
        raw = self.cli("draft","save",path,"--author","one","--json",data=json.dumps(card),rc=rc)
        if not rc:
            result = json.loads(raw)
            self.assertEqual(result["sha256"],sha256(path.read_bytes()).hexdigest())
            return result["sha256"]

    def test_conflict(self):
        path = self.home/"private.json"
        card = dict(id="find",base=0,branch="test",kind="finding",summary="Page 5",
                    source="demo",status="possible",next="Check original")
        digest = self.save(card,path)
        self.save(card,path,1)
        def inspect():
            return json.loads(self.cli("draft","inspect",path,digest,"--json",profile=True))
        before = inspect()
        self.assertEqual(before["state"],"ready")
        args = ("draft","apply",path,digest,"--review",before["review_sha256"],"--json")
        self.cli("store","record","--author","two",data=json.dumps(dict(card,summary="Page 6")))
        self.cli(*args,rc=1)
        conflict = inspect()
        self.assertEqual(conflict["state"],"conflict")
        self.assertEqual(conflict["conflicting_fields"],["summary"])
        self.assertNotIn("review_sha256",conflict)
        self.assertEqual(sha256(path.read_bytes()).hexdigest(),digest)
        self.assertIn("Page 6",self.cli("store","read","@find"))
        new = self.home/"reconciled.json"
        revised = dict(card,summary="Pages 5 and 6",base=conflict["current_version"])
        pin = self.save(revised,new)
        report = json.loads(self.cli("draft","inspect",new,pin,"--json"))
        apply = ("draft","apply",new,pin,"--review",report["review_sha256"],"--json")
        self.cli(*apply,profile=True)
        self.cli(*apply,rc=1)
        self.assertIn("Pages 5 and 6",self.cli("store","read","@find"))
        new.write_bytes(new.read_bytes()+b" ")
        self.cli("draft","inspect",new,pin,"--json",rc=1)

    def test_scope_and_controls(self):
        card = dict(id="find",base=0,branch="test",kind="finding",summary="Page 5",
                    source="demo",status="possible",next="Check original")
        path = self.home/"draft.json"
        self.save(card,self.work/"draft.json",1)
        self.save(dict(card,id="krk-scan-fake"),path,1)
        self.assertFalse(path.exists())
        digest = self.save(card,path)
        snap,pin = self.cli("store","backup").splitlines()[-1].rsplit(" ",1)
        self.work = self.home/"other"
        self.cli("restore",snap,pin)
        self.cli("draft","inspect",path,digest,"--json",rc=1)


import test_scan_review


class BlockedDraft(unittest.TestCase):
    setUp = test_scan_review.ScanReview.setUp
    cli = test_scan_review.ScanReview.cli
    copy = test_scan_review.ScanReview.copy
    dispatch_plan = test_scan_review.ScanReview.dispatch_plan
    flag = test_scan_review.ScanReview.flag
    raw = test_scan_review.ScanReview.raw
    image = test_scan_review.ScanReview.image
    reason = test_scan_review.ScanReview.reason
    save = Draft.save

    def test_blocked_scan_retains_draft(self):
        self.flag()
        path = self.home/"pending.json"
        pin = self.save(self.card,path)
        report = json.loads(self.cli("draft","inspect",path,pin,"--json"))
        self.assertEqual(report["state"],"blocked")
        self.assertEqual(report["reason"],"human_reading_required")
        self.assertNotIn("review_sha256",report)
        self.assertEqual(pin,sha256(path.read_bytes()).hexdigest())

    def test_competing_event(self):
        path = self.home/"first.json"
        pin = self.save(self.card,path)
        self.cli("store","record","--author","two",data=json.dumps(dict(self.card,id="competing")))
        other = self.home/"second.json"
        second = self.save(self.card,other)
        for file,digest in ((path,pin),(other,second)):
            report = json.loads(self.cli("draft","inspect",file,digest,"--json"))
            self.assertEqual(report["state"],"blocked")
            self.assertEqual(report["reason"],"event_conflict")
            self.assertNotIn("review_sha256",report)
        self.event.update(query="https://invalid.example/")
        bad = self.home/"bad.json"
        self.save(self.card,bad,rc=1)
        self.assertFalse(bad.exists())


class Sections(unittest.TestCase):
    cli = test_drift.Drift.cli
    report = test_drift.Drift.report
    manifest = test_drift.Drift.manifest
    key = "Полевая запись.md"

    def setUp(self):
        test_drift.Drift.setUp(self)
        self.path = self.home/"черновик.md"

    def store(self, text):
        (self.work/self.key).write_bytes(text.encode())
        self.cli(*self.manifest(self.report()))
        return self.report()["revision"]

    def compare(self, version, text, *, profile=True, rc=0, pin=None, key=None):
        self.path.write_bytes(text.encode())
        digest = pin or sha256(self.path.read_bytes()).hexdigest()
        out = self.cli("draft","sections",key or self.key,str(version),self.path,digest,"--json",
                       profile=profile,rc=rc)
        if not rc:
            return json.loads(out)

    def test_three_versions(self):
        start = "# Case\n## А\nfirst\n## Б\nsecond\n## В\nthird\n## Г\nlast\n"
        base = self.store(start)
        latest = start.replace("first","east").replace("second","both").replace("last","mine")
        draft = start.replace("first","west").replace("second","both").replace("third","theirs")
        current = self.store(latest)
        result = self.compare(base,draft)
        self.assertEqual(result["state"],"conflict")
        self.assertEqual(result["current_version"],current)
        self.assertEqual(result["conflicting_sections"],["## А"])
        self.assertEqual(result["matching_changes"],["## Б"])
        self.assertEqual(result["draft_only"],["## В"])
        self.assertEqual(result["store_only"],["## Г"])
        self.assertIn("# Case",result["unchanged"])
        self.assertFalse(result["applied"])
        self.assertNotIn("west",json.dumps(result))
        self.assertEqual(self.report()["revision"],current)
        self.assertEqual((self.work/self.key).read_bytes(),latest.encode())
        self.assertEqual(self.path.read_bytes(),draft.encode())

    def test_code_and_exact_bytes(self):
        start = "\ufeff# Title\r\n## Alpha\r\n   ````md\r\n# inside\r\n```\r\n````\r\n## Beta\r\nmore\r\n"
        base = self.store(start)
        self.store(start.replace("inside","changed"))
        result = self.compare(base,start.replace("more\r\n","more\n"),profile=False)
        self.assertEqual(result["state"],"compared")
        self.assertEqual(result["store_only"],["## Alpha"])
        self.assertEqual(result["draft_only"],["## Beta"])
        self.assertEqual(result["lines"]["## Beta"],[7,7,7])
        self.assertNotIn("inside",json.dumps(result))
        result = self.compare(base,start.replace("inside","different"))
        self.assertEqual(result["conflicting_sections"],["## Alpha"])

    def test_ambiguous_documents(self):
        start = "# One\nalpha\n# Two\nbeta\n"
        base = self.store(start)
        for draft,warning in (
            ("# One\n# ONE ###\n","duplicate_heading"),
            ("# One\n## Two\n### Three\n","nested_headings"),
            ("# One\n~~~text\n# Two\n","unclosed_fence"),
            ("# One\n> # Two\n","unsupported_markdown"),
            ("# One\n    # Two\n","unsupported_markdown"),
            ("One\n===\n","unsupported_markdown"),
            ("notes only\n","no_headings"),
            ("# Two\n# One\n","heading_structure_changed"),
            ("# One\n# Two\n# Three\n","heading_structure_changed")):
            with self.subTest(warning=warning):
                report = self.compare(base,draft)
                self.assertEqual(report["state"],"manual_review")
                self.assertIn(warning,report["warnings"])
                self.assertFalse(report["conflicting_sections"] or report["draft_only"] or report["lines"])
        self.store("# One\n# One\n")
        self.assertEqual(self.compare(base,start)["warnings"],["duplicate_heading"])

    def test_scope_and_integrity(self):
        source = "# First\n# Second\n"
        base = self.store(source)
        self.compare(base,source,pin="0"*64,rc=1)
        self.compare(base+10,source,rc=1)
        self.compare(base,source,key="RESEARCH-PLAN.md",rc=1)
        self.compare(base,source,key="@another",rc=1)
        self.compare(base,"# One\n\0",rc=1)
        self.path = self.work/"other.md"
        self.compare(base,source,rc=1)
        self.path = self.home/"other.md"
        (self.work/self.key).write_bytes(b"# live drift\n")
        self.compare(base,source,rc=1)
