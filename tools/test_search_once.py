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

    def test_explicit_followup_is_linked_once_and_scoped(self):
        tag = "followup="+"a"*20
        self.request["followups"] = [tag]
        self.event.update(id="S-2",filters="birth",resource_version="one",fonds="1",inventory="1")
        self.rev = self.run_once()["revision"]
        target = self.home/"exchange"
        self.run_once(target)
        data = (target/"search-log.csv").read_bytes()
        rows = list(csv.DictReader(data.decode().splitlines()))
        self.assertNotIn("followups",rows[1])
        fields = json.loads(rows[1]["filters"])
        self.assertEqual(fields["followups"],[tag])
        self.assertEqual(fields["filters"],"birth")
        self.assertEqual(rows[1]["result_status"],"not-found")
        self.assertEqual(rows[1]["target_person_ids"],"P1")
        self.path.write_bytes(data)
        self.cli(*self.manifest(self.report()))
        self.rev = self.report()["revision"]
        self.assertEqual(self.run_once(self.home/"again")["added"],0)
        history = json.loads(self.cli("investigate",data='{"scope":"history"}'))
        connected = json.loads(self.cli("investigate","--visit","--registered","--ids-only",
                                        "--rollup","--claims","C1"))
        for result in (history,connected["log"]):
            self.assertEqual(result["by_status"]["not_found"],[rows[1]["search_id"]])
        self.assertEqual(connected["log"]["page_coverage"],"unknown")
        self.assertEqual(self.path.read_bytes(),data)
        self.path.write_bytes(data.replace(tag.encode(),("followup="+"c"*20).encode()))
        self.cli("sync-registers","--json",rc=1)
        self.assertIn("search_log_conflict",self.stderr)

    def test_followup_must_be_explicit_and_unambiguous(self):
        marker = "followup="+"a"*20
        for bad in (None,marker,[],[marker,marker],[marker.upper()],[marker+"!"],[{}],["private"]):
            self.request["followups"] = bad
            self.run_once(rc=1)
        self.request["followups"] = [marker]
        self.event["people"] = ["P1","P2"]
        self.run_once(rc=1)
        self.event.update(people=["P1"],link="unconfirmed")
        self.run_once(rc=1)
        self.assertEqual(self.report()["revision"],self.rev)

    def test_unread_stays_visible_without_negative_credit(self):
        self.event.update(result="unread",reviewed=None,coverage="unknown")
        self.rev=self.run_once()["revision"]
        target=self.home/"unread"
        self.run_once(target)
        new=list(csv.DictReader((target/"search-log.csv").read_text().splitlines()))[-1]
        self.assertEqual(new["result_status"],"partial")
        scope=json.loads(new["filters"])
        self.assertEqual(scope["coverage"],"unknown")
        self.assertEqual(scope["reading"],"unread")
        # A new owner sees only the skill files, without the original cards.
        raw=self.home/"source"
        (raw/"search-log.csv").write_bytes((target/"search-log.csv").read_bytes())
        self.work=self.home/"reimport"
        digest=json.loads(self.cli("case","inspect",raw,"--json"))["sha256"]
        self.cli("case","import",raw,digest)
        parts=self.cli("store","backup").splitlines()[-1].rsplit(" ",1)
        self.work=self.home/"new-owner"
        self.cli("restore",*parts,"--cards-v2")
        rev=json.loads(self.cli("store","drift","--json"))["revision"]
        args=["research","migrate-log","--json","--brief","--author","writer","--revision",str(rev)]
        plan=json.loads(self.cli(*args,rc=2))
        self.assertEqual(plan["historical_warnings"][0]["reason"],"history_only_review_required")
        self.assertEqual(plan["historical_warnings"][0]["original_status"],"unread")
        self.assertFalse(json.loads(self.cli(*args,"--history-only-line","3"))["conflicts"])
        check={k:self.event[k] for k in "people resource query locator period range variants".split()}
        check["query"]="Another question"
        checked=json.loads(self.cli("store","check-search","--json",data=json.dumps(check)))
        self.assertEqual(checked["historical_warnings"][0]["original_status"],"unread")
        self.assertFalse(checked["network_authorized"])

    def test_followup_with_referenced_material_uses_skill_status(self):
        self.request.update(followups=["followup="+"c"*20],artifact_ids=["A1"])
        self.rev=self.run_once()["revision"]
        target=self.home/"followup"
        self.run_once(target)
        row=list(csv.DictReader((target/"search-log.csv").read_text().splitlines()))[-1]
        self.assertEqual(row["result_status"],"not-found")
        self.assertEqual(row["artifact_ids"],"A1")
        self.assertEqual(json.loads(row["filters"])["followups"],self.request["followups"])

    def test_legacy_negative_keeps_its_exact_csv_and_receipt(self):
        from contextlib import closing, redirect_stdout
        import io, runpy
        from pathlib import Path
        load=runpy.run_path(str(Path(__file__).resolve().parents[1]/"toolkit.py"))["load"]
        r=load("research",self.work)
        meta={k:v for k,v in self.request.items() if k!="card"}
        event=load("search_once",self.work)
        receipt=event.receipt(r,self.card,meta,legacy=True)
        self.assertNotIn("csv_status",json.loads(receipt["summary"]))
        with closing(r.connect(r.DB,True)) as db,redirect_stdout(io.StringIO()):
            r.write_cards(db,"writer",[self.card,receipt],self.rev,search_once=True)
        self.rev+=2
        out=self.home/"legacy"
        self.assertEqual(self.run_once(out)["added"],1)
        result=(out/"search-log.csv").read_bytes()
        rows=list(csv.DictReader(result.decode().splitlines()))
        self.assertEqual(rows[1]["result_status"],"not_found")
        self.path.write_bytes(result)
        self.cli(*self.manifest(self.report()))
        self.rev=self.report()["revision"]
        self.assertEqual(self.run_once(self.home/"again")["added"],0)
        self.assertEqual(self.path.read_bytes(),result)
        self.path.write_bytes(result.replace(b"not_found",b"not-found"))
        self.cli("sync-registers","--json",rc=1)
        self.assertIn("search_log_conflict",self.stderr)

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
        self.assertEqual(rows[1]["result_status"],"not-found")
        self.assertEqual(rows[1]["query"],self.event["query"])
        scope = json.loads(rows[1]["filters"])
        for field in ("range","period","variants","locator","coverage","reviewed"):
            self.assertEqual(scope[field],self.event[field])
        self.path.write_bytes(result)
        self.cli(*self.manifest(self.report()))
        self.rev = self.report()["revision"]
        self.assertEqual(self.run_once(self.home/"again")["added"],0)
        self.path.write_bytes(result.replace(b"not-found",b"blocked"))
        self.cli("sync-registers","--json",rc=1)
        self.assertIn("search_log_conflict",self.stderr)
        self.cli(*self.manifest(self.report()),rc=1)
        self.assertEqual(self.report()["revision"],self.rev)
        self.path.write_bytes(raw)
        self.cli(*self.manifest(self.report()),rc=1)
        self.assertIn("removed_search_receipt",self.stderr)
        self.path.write_bytes(result)
        self.run_once(self.home/"recovered")

    def test_complete_blocker_cannot_be_submitted_even_with_a_review(self):
        self.request["blocker"]="Access denied"
        self.run_once(rc=1)
        self.assertIn("inconsistent_blocker",self.stderr)
        self.assertNotIn(self.request["blocker"],self.stderr)
        prepared=json.loads(self.cli("research","prepare","--claim","C1","--json"))
        refused=json.loads(self.cli("research","record","--claim","C1","--author","writer",
                     "--review",prepared["review_sha256"],"--json",profile=True,
                     data=json.dumps(self.request),rc=2))
        self.assertEqual(refused["error"],"inconsistent_blocker")
        self.assertFalse(refused["network_authorized"])
        self.assertEqual(self.report()["revision"],self.rev)
        self.assertEqual(json.loads(self.cli("store","summary","--json"))["events"],0)

    def test_bad_event_shape_does_not_count_as_an_access_decision(self):
        prepared=json.loads(self.cli("research","prepare","--claim","C1","--json"))
        for bad in ([{}],[None],["private text"],[],None,[dict(self.event,people=[{}])]):
            payload=dict(self.request,card=dict(self.card,searches=bad))
            refusal=json.loads(self.cli("research","record","--claim","C1","--author","writer",
                     "--review",prepared["review_sha256"],"--json",profile=True,
                     data=json.dumps(payload),rc=2))
            self.assertEqual(refusal["error"],"invalid_search_packet")
            self.assertNotIn("private text",str(refusal))
        self.assertEqual(self.report()["revision"],self.rev)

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

    def test_log_migration_review_replay_and_candidates(self):
        from hashlib import sha256
        with self.path.open("w",encoding="utf-8-sig",newline="") as stream:
            out = csv.writer(stream)
            out.writerow("search_id timestamp target_person_ids research_goal result_status artifact_ids source_or_domain query extra".split())
            for key,person in [("S1","P1"),("S2","")]:
                out.writerow([key,"0",person,"demo","negative","",self.event["resource"],
                              self.event["query"],"private metadata"])
        self.cli(*self.manifest(self.report()))
        raw = self.path.read_bytes()
        base = self.report()["revision"]
        args = ["research","migrate-log","--json","--author","writer","--revision",str(base)]
        plan = json.loads(self.cli(*args))
        self.assertEqual((plan["rows"],plan["pending"],plan["unassigned"]),(2,2,1))
        self.assertEqual(plan["log_sha256"],sha256(raw).hexdigest())
        self.assertNotIn("private metadata",json.dumps(plan))
        apply = [*args,"--apply",plan["plan_sha256"]]
        self.cli(*apply,"--skip-line","2",rc=1)
        self.path.write_bytes(raw.replace(b"private metadata",b"edited metadata"))
        self.cli(*apply,rc=1)
        self.path.write_bytes(raw)
        self.assertEqual(self.report()["revision"],base)
        result = json.loads(self.cli(*apply,profile=True))
        self.assertEqual((result["revision"],result["added"]),(base+2,2))
        self.assertEqual(self.path.read_bytes(),raw)
        self.cli(*apply,rc=1)
        args[-1] = str(base+2)
        again = json.loads(self.cli(*args))
        self.assertEqual((again["existing"],again["pending"]),(2,0))
        self.assertEqual(json.loads(self.cli(*args,"--apply",again["plan_sha256"]))["revision"],base+2)
        plan = {field:self.event[field] for field in "people query resource period locator variants range".split()}
        plan.update(fonds="1",inventory="1",filters="birth",resource_version="1")
        data = json.dumps(plan)
        report = json.loads(self.cli("store","check-search","--json",data=data,rc=11))
        self.assertEqual(report["ranges"]["reviewed"],[])
        prepare = json.loads(self.cli("research","prepare","--json","--plan-stdin","--claim","C1",data=data,rc=2))
        for check in (report,prepare["repeat_check"]):
            self.assertEqual(check["decision"],"candidate")
            self.assertFalse(check["coverage_complete"])
            for field in ("register_candidates","unassigned_candidates"):
                self.assertEqual(len(check[field]),1)
                self.assertTrue(check[field][0]["historical_card"]["key"].startswith("@krk-log-v2-"))
        self.cli("store","verify","--live")
        target = self.home/"exchange"
        self.cli("case","export",target)
        self.assertEqual((target/"search-log.csv").read_bytes(),raw)

    def test_log_migration_conflict_requires_reviewed_selection(self):
        self.event["id"] = "S1"
        self.cli("store","record","--author","writer",data=json.dumps(self.card))
        self.path.write_bytes(self.path.read_bytes()+b"S2,0,,Demo,negative,\n")
        self.cli(*self.manifest(self.report()))
        base = self.report()["revision"]
        args = ["research","migrate-log","--json","--author","writer","--revision",str(base)]
        blocked = json.loads(self.cli(*args,rc=2))
        self.assertEqual(blocked["conflicts"],1)
        self.assertEqual(blocked["details"][0]["reason"],"event_id_without_verified_row")
        self.cli(*args,"--apply",blocked["plan_sha256"],rc=2)
        self.assertEqual(self.report()["revision"],base)
        args.extend(["--skip-line","2"])
        plan = json.loads(self.cli(*args))
        self.assertEqual((plan["pending"],plan["skipped"]),(1,1))
        result = json.loads(self.cli(*args,"--apply",plan["plan_sha256"]))
        self.assertEqual(result["revision"],base+1)

    def test_log_nested_workspace_refused_before_plan_or_apply(self):
        args = ["research","migrate-log","--json","--author","writer","--revision",str(self.rev)]
        plan = json.loads(self.cli(*args))
        marker = self.work/"nested"/".research-store"
        marker.mkdir(parents=True)
        for extra in ([],["--apply",plan["plan_sha256"]]):
            self.cli(*args,*extra,rc=1)
            self.assertIn("nested workspace",self.stderr)
        marker.rmdir()
        self.assertEqual(self.report()["revision"],self.rev)
        (self.home/".toolkit-v1").write_bytes(b"enclosing workspace")
        self.cli(*args,rc=1)
        self.assertIn("nested workspace",self.stderr)

    def test_log_old_prefix_and_occupied_id_are_not_projections(self):
        from hashlib import sha256
        with self.path.open("w",encoding="utf-8",newline="") as stream:
            out = csv.writer(stream)
            out.writerow("search_id timestamp target_person_ids research_goal result_status artifact_ids source_or_domain query".split())
            out.writerow(["S1","0","P1","Demo","negative","",self.event["resource"],self.event["query"]])
        self.cli(*self.manifest(self.report()))
        with self.path.open(encoding="utf-8",newline="") as stream:
            row = next(csv.DictReader(stream))
        legacy = dict(self.card,id="krk-log-v2-note",resources=[],searches=[])
        self.cli("store","record","--author","writer",data=json.dumps(legacy))
        old = {k:legacy[k] for k in ("base","kind","branch","status","next","source")}
        old["id"] = "krk-log-v2-"+sha256(b"S1").hexdigest()
        old["summary"] = "Historical CSV row "+sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()
        self.cli("store","record","--author","writer",data=json.dumps(old))
        self.cli("store","verify","--live")
        base = self.report()["revision"]
        args = ["research","migrate-log","--json","--author","writer","--revision",str(base)]
        plan = json.loads(self.cli(*args,rc=2))
        self.assertEqual((plan["existing"],plan["conflicts"]),(0,1))
        self.assertEqual(plan["details"][0]["reason"],"occupied_card_id")
        search = {key:self.event[key] for key in "people resource query period locator range variants".split()}
        result = json.loads(self.cli("store","check-search","--json",data=json.dumps(search),rc=11))
        item, = result["register_candidates"]
        self.assertNotIn("historical_card",item)
        self.assertEqual(item["historical_card_conflict"],"occupied_card_id")

    def test_blank_export_columns(self):
        def preview(*extra,rc=0):
            return json.loads(self.cli("research","migrate-log","--json","--author","writer",
                                        "--revision",str(self.report()["revision"]),*extra,rc=rc))
        plan = preview()
        self.assertEqual(preview("--apply",plan["plan_sha256"])["added"],1)
        with self.path.open(encoding="utf-8-sig",newline="") as stream:
            reader = csv.DictReader(stream)
            rows = list(reader)
            columns = list(reader.fieldnames)
        import search_events
        extra = [key for key in search_events.LOG_COLUMNS if key not in columns]
        self.assertTrue(extra)
        for value in ("","changed"):
            rows[0][extra[-1]] = value
            with self.path.open("w",encoding="utf-8",newline="") as stream:
                writer = csv.DictWriter(stream,fieldnames=columns+extra)
                writer.writeheader()
                writer.writerows(rows)
            self.cli(*self.manifest(self.report()))
            if value:
                self.assertEqual(preview(rc=2)["conflicts"],1)
            else:
                self.assertEqual(preview()["existing"],1)

    def test_log_changed_csv_preserves_original_projection(self):
        def preview(*extra,rc=0):
            return json.loads(self.cli("research","migrate-log","--json","--author","writer",
                                        "--revision",str(self.report()["revision"]),*extra,rc=rc))
        plan = preview()
        self.assertEqual(preview("--apply",plan["plan_sha256"])["added"],1)
        self.path.write_bytes(self.path.read_bytes().replace(b"Demo",b"Revised")+b"S2,0,,Demo,negative,\n")
        self.cli(*self.manifest(self.report()))
        self.cli("store","verify","--live")
        conflict = preview(rc=2)
        self.assertEqual(conflict["details"][0]["reason"],"changed_log_row")
        self.assertEqual(conflict["pending"],1)
        selected = preview("--skip-line","2")
        self.assertEqual(preview("--skip-line","2","--apply",selected["plan_sha256"])["added"],1)
        self.cli("store","verify","--live")
        self.assertEqual(preview("--skip-line","2")["existing"],1)

    def test_log_manual_event_scope_needs_strict_match(self):
        # Keep the existing CSV row so this tests a filter mismatch, not a deletion.
        self.event["id"] = "S1"
        with self.path.open("w",encoding="utf-8",newline="") as stream:
            out = csv.writer(stream)
            out.writerow("search_id timestamp target_person_ids research_goal result_status artifact_ids source_or_domain query filters".split())
            out.writerow([self.event["id"],self.event["timestamp"],"P1","demo",self.event["result"],"",
                          self.event["resource"],self.event["query"],"different filter"])
        self.cli(*self.manifest(self.report()))
        args = ["research","migrate-log","--json","--author","writer","--revision"]
        version = json.loads(self.cli(*args,str(self.report()["revision"])))["log_version"]
        self.event.update(evidence=[dict(key="registers/search-log.csv",version=version)])
        self.cli("store","record","--author","writer",data=json.dumps(self.card))
        plan = json.loads(self.cli(*args,str(self.report()["revision"]),rc=2))
        self.assertEqual(plan["details"][0]["reason"],"event_id_without_verified_row")

    def test_log_blocked_and_unread_need_explicit_history_review(self):
        with self.path.open("w",encoding="utf-8",newline="") as stream:
            out = csv.writer(stream)
            out.writerow("search_id timestamp target_person_ids research_goal result_status artifact_ids source_or_domain query".split())
            out.writerow(["S1","0","P1","demo","negative","","other","old"])
            out.writerow(["S2","0","P1","demo"," Blocked ","",self.event["resource"],""])
            out.writerow(["S3","0","","demo","unread","",self.event["resource"],"other query"])
        self.cli(*self.manifest(self.report()))
        base = self.report()["revision"]
        args = ["research","migrate-log","--json","--brief","--author","writer","--revision",str(base)]
        plan = json.loads(self.cli(*args,rc=2))
        self.assertEqual((plan["pending"],plan["conflicts"]),(1,2))
        self.assertEqual([(w["line"],w["original_status"]) for w in plan["historical_warnings"]],
                         [(3,"blocked"),(4,"unread")])
        self.assertTrue(all(w["reason"]=="history_only_review_required" for w in plan["historical_warnings"]))
        self.cli(*args,"--apply",plan["plan_sha256"],rc=2)
        for extra in (["2"],["5"],["3","--skip-line","3"],["3","--history-only-line","3"]):
            self.cli(*args,"--history-only-line",*extra,rc=1)
        self.assertEqual(self.report()["revision"],base)
        accepted = ["--history-only-line","3","--history-only-line","4"]
        review = json.loads(self.cli(*args,*accepted))
        partial = ["--history-only-line","3","--skip-line","4"]
        self.assertEqual(json.loads(self.cli(*args,*partial))["skipped"],1)
        self.cli(*args,*partial,"--apply",review["plan_sha256"],rc=1)
        saved = json.loads(self.cli(*args,*accepted,"--apply",review["plan_sha256"],profile=True))
        self.assertEqual(saved["added"],3)
        args[-1] = str(saved["revision"])
        repeated = json.loads(self.cli(*args))
        self.assertEqual((repeated["existing"],repeated["pending"],repeated["conflicts"]),(3,0,0))
        data = json.dumps({k:self.event[k] for k in "people resource query locator period range variants".split()})
        check = json.loads(self.cli("store","check-search","--json",data=data))
        prepare = json.loads(self.cli("research","prepare","--claim","C1","--plan-stdin","--json","--brief",data=data))
        for result in (check,prepare["repeat_check"]):
            self.assertFalse(result["restrictions"])
            self.assertFalse(result["network_authorized"])
            first,second = result["historical_warnings"]
            self.assertFalse(first["query_present"])
            self.assertTrue(second["unassigned"])
        self.event.update(result="blocked",coverage="unknown",reviewed=None)
        self.cli("store","record","--author","writer",data=json.dumps(self.card))
        blocked = json.loads(self.cli("store","check-search","--json",data=data,rc=11))
        self.assertEqual(blocked["decision"],"unavailable")
        self.assertEqual([item["event"] for item in blocked["restrictions"]],[self.event["id"]])
        self.cli("store","verify","--live")

    def test_legacy_log_projection_validates_against_its_source_status(self):
        from hashlib import sha256
        from pathlib import Path
        import re
        import runpy
        from unittest.mock import Mock
        tools = Path(__file__).parent
        events = runpy.run_path(str(tools/"search_events.py"))
        boundary = runpy.run_path(str(tools/"boundary.py"))
        unsafe = re.compile(r"never-match")
        for status in ("blocked","unread"):
            raw = ("search_id,timestamp,target_person_ids,research_goal,result_status,artifact_ids\n"
                   f"S1,0,,demo,{status},\n").encode()
            digest = sha256(raw).hexdigest()
            (_,row), = boundary["register_records"]("log",raw)
            card = events["log_card"](row,2,1,unsafe)
            self.assertEqual(card["searches"][0]["result"],"historical")
            def verify():
                db = Mock()
                db.execute.return_value.fetchone.side_effect = [(1,digest,raw),None,(digest,raw)]
                events["History"]().validate(db,card,2,unsafe,boundary)
            verify()
            card["searches"][0]["result"] = status
            verify()
            card["searches"][0]["result"] = "blocked" if status=="unread" else "unread"
            with self.assertRaisesRegex(ValueError,"invalid_historical_row"):
                verify()
