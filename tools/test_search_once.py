"""One fictional search, two consumers, no live file edits."""
import csv
import json
import unittest
import test_review
import test_scan_review


class SearchOnce(unittest.TestCase):
    cli = test_review.Review.cli
    copy = test_review.Review.copy
    report = test_review.Review.report
    manifest = test_review.Review.manifest
    flag = test_scan_review.ScanReview.flag
    image = test_scan_review.ScanReview.image
    raw = test_scan_review.ScanReview.raw
    reason = test_scan_review.ScanReview.reason

    def setUp(self):
        test_review.Review.setUp(self)
        self.event.update(timestamp=self.event["date"]+"T12:00:00+03:00")
        self.request = dict(card=self.card,research_goal="Поиск, тест",language_locale="ru",
                            artifact_ids=[],blocker="")
        self.rev = self.report()["revision"]
        self.path = self.work/"registers/search-log.csv"

    def run_once(self, target=None, rc=0, revision=None):
        args = ["--author","writer"] if target is None else ["--export",target]
        out = self.cli("search-once","--json","--revision",str(self.rev if revision is None else revision),
                       *args,profile=target is not None,rc=rc,data=json.dumps(self.request) if target is None else "")
        if not rc:
            return json.loads(out)

    def test_no_isolation_with_pending_export(self):
        self.rev = self.run_once()["revision"]
        target = self.home/"isolated"
        self.cli("start","--json","--into",target,rc=1)
        self.assertIn("export pending search events",self.stderr)
        self.assertFalse(target.exists())

    def test_roundtrip(self):
        raw = self.path.read_bytes()
        base = self.rev
        self.rev = self.run_once()["revision"]
        self.assertEqual(self.rev,base+2)
        self.run_once(rc=1,revision=base)
        self.run_once(rc=1)
        self.assertEqual(self.report()["revision"],self.rev)
        out = self.home/"Журнал 1"
        self.assertEqual(self.run_once(out)["added"],1)
        self.run_once(out,rc=1)
        self.assertEqual(raw,self.path.read_bytes())
        result = (out/"search-log.csv").read_bytes()
        rows = list(csv.DictReader(result.decode().splitlines()))
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]["timestamp"],"0")
        self.assertEqual(rows[0]["query"],"")
        self.assertEqual(rows[1]["target_person_ids"],"P1")
        self.assertEqual(rows[1]["research_goal"],"Поиск, тест")
        self.assertEqual(rows[1]["query"],self.event["query"])
        scope = json.loads(rows[1]["filters"])
        for field in ("range","period","variants","locator","coverage","reviewed"):
            self.assertEqual(scope[field],self.event[field])
        self.path.write_bytes(result)
        self.cli(*self.manifest(self.report()))
        self.rev = self.report()["revision"]
        self.assertEqual(self.run_once(self.home/"again")["added"],0)
        self.path.write_bytes(result.replace(b"not_found",b"blocked"))
        self.cli("sync-registers","--json",rc=1)
        self.assertIn("search_log_conflict",self.stderr)
        self.cli(*self.manifest(self.report()),rc=1)
        self.assertEqual(self.report()["revision"],self.rev)
        self.path.write_bytes(raw)
        self.cli(*self.manifest(self.report()),rc=1)
        self.assertIn("removed_search_receipt",self.stderr)
        self.path.write_bytes(result)
        self.run_once(self.home/"recovered")

    def test_refusals(self):
        for changes in (dict(id="S1"),dict(result="found"),dict(timestamp="invalid"),dict(people=["P9"])):
            self.request["card"] = dict(self.card,searches=[dict(self.event,**changes)])
            self.run_once(rc=1)
        self.request["card"] = self.card
        self.assertEqual(self.report()["revision"],self.rev)
        (self.work/"images").mkdir()
        (self.work/self.image).write_bytes(self.raw)
        self.flag()
        self.rev = self.report()["revision"]
        self.run_once(rc=1)
        self.assertEqual(self.report()["revision"],self.rev)

    def test_native_columns_and_late_scan_hold(self):
        raw = ("search_id,timestamp,target_person_ids,research_goal,query,language_locale,"
               "source_or_domain,filters,result_status,artifact_ids,blocker,captcha_attempts,next_step,extra\r\n"
               'S1,0,P1,Demo,,,,,negative,,,,,"история, 1"\r\n').encode("utf-8-sig")
        self.path.write_bytes(raw)
        self.cli(*self.manifest(self.report()))
        self.rev = self.report()["revision"]
        self.rev = self.run_once()["revision"]
        out = self.home/"exchange"
        self.cli("case","export",out)
        projected = (out/"search-log.csv").read_bytes()
        self.assertTrue(projected.startswith(raw))
        self.assertEqual(len(list(csv.DictReader(projected.decode("utf-8-sig").splitlines()))),2)
        (self.work/"images").mkdir()
        (self.work/self.image).write_bytes(self.raw)
        self.flag()
        self.rev = self.report()["revision"]
        target = self.home/"unsafe"
        self.run_once(target,rc=1)
        self.assertIn("human_reading_required",self.stderr)
        self.cli("case","export",target,rc=1)
        self.assertFalse(target.exists())

    def test_receipt_protection(self):
        result = self.run_once()
        key = result["records"][1]["key"][1:]
        for card in (dict(self.card,base=self.rev+1,summary="Edited"),dict(self.card,id=key,base=self.rev+2)):
            self.cli("store","record","--author","writer",data=json.dumps(card),rc=1)
        self.assertEqual(self.report()["revision"],result["revision"])
        self.cli("case","export",self.home/"still-exportable")
