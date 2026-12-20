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
