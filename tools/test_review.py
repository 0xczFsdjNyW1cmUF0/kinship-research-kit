"""Private synthetic search planning and handoff."""
import json
import unittest
import test_case
import test_cards
import test_drift


class Review(unittest.TestCase):
    cli = test_drift.Drift.cli
    report = test_drift.Drift.report
    manifest = test_drift.Drift.manifest
    copy = test_cards.Cards.copy
    write = test_cards.Cards.write
    batch = test_cards.Cards.batch

    def setUp(self):
        test_drift.Drift.setUp(self)
        self.work = self.home/"case"
        src = self.home/"source"
        src.mkdir()
        for name, body in test_case.TABLES.items():
            body = body.replace("P2,Two", "P2,One")
            (src/name).write_bytes(body.encode())
        digest = json.loads(self.cli("case","inspect",src,"--json"))["sha256"]
        self.cli("case","import",src,digest)
        self.copy()
        self.card = test_cards.sample()
        self.card["people"] = ["P1","P2"]
        self.event = self.card["searches"][0]
        self.event.update(link="confirmed",people=["P1"],query="Пётр Иванов",result="not_found",
                          coverage="complete",reviewed="1-20")

    def get(self,*args,rc=0,data=""):
        return json.loads(self.cli("store",*args,"--json",profile=True,rc=rc,data=data))

    def check(self,code,**kw):
        plan = {k:self.event[k] for k in ("people","resource","locator","query","variants","period","range")}
        return self.get("check-search",data=json.dumps(dict(plan,**kw)),rc=code)

    def test_session_check_search(self):
        self.write(self.card)
        plan = {k:self.event[k] for k in ("people","resource","locator","query","variants","period","range")}
        expected = self.get("check-search","--brief",data=json.dumps(plan),rc=10)
        out = self.cli("lookup","--session",data=json.dumps(dict(check_search=plan))+chr(10))
        _,actual = map(json.loads,out.splitlines())
        self.assertEqual(actual,dict(expected,status_code=10))
        visit = json.loads(self.cli("lookup","--session","--visit","--registered",rc=10,
                           data=json.dumps(dict(claims=["C1"],person="P1",check_search=plan))))
        self.assertEqual(visit["check_search"],actual)
        self.assertEqual(visit["status_code"],10)

    def test_numeric_gaps_and_brief(self):
        plan = dict(people=["P1"],resource="demo",locator="Volume 1",period="1900",
                    query="Пётр Иванов",variants=["Ivan"],range="1-50",resource_version="scan1",
                    fonds="1",inventory="2",filters="birth")
        self.event.update(plan)
        spans = [("1-20","scan1"),("21-24","scan1"),("26-42","scan1"),("43-50","scan1"),
                 ("25","scan2")]
        self.card["searches"] = [dict(self.event,id=f"s{i}",range=span,reviewed=span,resource_version=v)
                                  for i,(span,v) in enumerate(spans)]
        self.write(self.card)
        def brief(**updates):
            return self.get("check-search","--brief",data=json.dumps(dict(plan,**updates)),rc=11)
        result = brief()
        self.assertEqual(result["ranges"]["reviewed"],[[1,24],[26,50]])
        self.assertEqual(result["ranges"]["gaps"],[[25,25]])
        self.assertFalse(result["coverage_complete"])
        self.assertFalse(result["authorized"])
        self.assertTrue(result["details_omitted"])
        self.assertLess(len(json.dumps(result)),len(json.dumps(self.check(11,**plan))))
        self.assertEqual(brief(resource_version="scan2")["ranges"]["reviewed"],[[25,25]])
        self.assertIsNone(brief(people=["P9"])["ranges"])
        self.assertIsNone(brief(range="pages one to fifty")["ranges"])
        self.assertEqual(brief(query="Петр Иванов")["ranges"]["reviewed"],[])
        self.assertEqual(brief(range="2-5")["ranges"]["gaps"],[])

    def test_unassigned_log_never_proves_coverage(self):
        import csv
        path = self.work/"registers/search-log.csv"
        with path.open("w",encoding="utf-8",newline="") as stream:
            out = csv.writer(stream)
            out.writerow("search_id timestamp target_person_ids research_goal result_status artifact_ids source_or_domain query filters".split())
            for i,(pid,resource) in enumerate([("","demo"),("P2","demo"),("","other")]):
                out.writerow([f"S{i}",0,pid,"test","partial","",resource,
                              json.dumps({"q":"Пётр Иванов"},ensure_ascii=False),"private metadata"])
        self.cli(*self.manifest(self.report()))
        result = self.check(11)
        self.assertEqual(result["decision"],"candidate")
        self.assertEqual([x["line"] for x in result["unassigned_candidates"]],[2])
        self.assertFalse(result["coverage_complete"])
        self.assertNotIn("private metadata",json.dumps(result))
        self.assertEqual(self.check(0,resource="other2")["decision"],"new")
        self.assertEqual(self.check(0,query="Another name")["decision"],"new")

    def dispatch_plan(self):
        from hashlib import sha256
        tree = self.work/"tree.ged"
        tree.write_bytes(b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n1 BIRT\n2 DATE 1900\n2 PLAC Town\n"
                         b"2 SOUR @S1@\n3 PAGE Book 1 page 25\n0 @S1@ SOUR\n1 TITL Book 1\n"
                         b"1 OBJE @M1@\n0 @M1@ OBJE\n1 FILE images/record.png\n0 TRLR\n")
        folder = self.work/"images"
        folder.mkdir()
        (folder/"record.png").write_bytes(b"synthetic scan")
        (folder/"copy.jpg").write_bytes(b"synthetic scan")
        (folder/"I1-screen.png").write_bytes(b"synthetic screenshot")
        search = {k:self.event[k] for k in ("people","resource","locator","query","variants","period","range")}
        search.update(resource_version="v1",fonds="1",inventory="2",filters="birth")
        return dict(schema=1,search=search,tree=dict(path="tree.ged",sha256=sha256(tree.read_bytes()).hexdigest(),
                    person="P1",xref="I1",event="BIRT"),media=["images/record.png","images/copy.jpg"])

    def dispatch_args(self, plan):
        from hashlib import sha256
        p = self.home/"dispatch.json"
        p.write_bytes(json.dumps(plan).encode())
        return ("store","dispatch",p,sha256(p.read_bytes()).hexdigest(),"--json")

    def test_assignment_pages_and_budget(self):
        from hashlib import sha256
        args = self.dispatch_args(self.dispatch_plan())
        opts = ("--scratch-mib","1","--page-size","1")
        before = json.loads(self.cli(*args,*opts))
        self.assertTrue(before["space"]["available"])
        self.assertGreater(before["pages"],1)
        extra = ("--reserve","one","--review",before["review_sha256"],"--reason","check more")
        self.cli(*args,*opts,*extra,rc=1)
        receipts = []
        for page in range(1,before["pages"]+1):
            item = json.loads(self.cli(*args,*opts,"--page",str(page)))
            receipts.extend(("--seen",item["page_sha256"]))
        self.cli(*args,*opts,*extra,*receipts[:-2],rc=1)
        self.cli(*args,"--scratch-mib","999999999","--reserve","one","--review",before["review_sha256"],
                 "--reason","disallowed",rc=1)
        assigned = json.loads(self.cli(*args,*opts,*receipts,"--reserve","one","--review",before["review_sha256"],
                                       "--reason","check more"))
        self.assertEqual(json.loads(self.cli(*args,*opts))["space"]["reserved_mib"],1)
        ticket = assigned["ticket"]
        ticket_path = self.home/"ticket.json"
        ticket_path.write_bytes(json.dumps(ticket).encode())
        verify = ("store","assignment",ticket_path,sha256(ticket_path.read_bytes()).hexdigest(),"--json")
        self.assertTrue(json.loads(self.cli(*verify,profile=True))["active"])
        self.cli(*verify,"--worker","other",rc=1)
        cancel = ("store","finish",assigned["key"],"--author","one","--version",str(assigned["revision"]),"--cancel")
        self.cli(*cancel)
        self.cli(*verify,rc=1)
        self.assertEqual(json.loads(self.cli(*args,*opts))["space"]["reserved_mib"],0)

    def test_dispatch_foreign_case(self):
        import shutil
        plan = self.dispatch_plan()
        other = self.work/"other"
        shutil.copytree(self.work/"registers",other/"registers")
        (other/"I1.jpg").write_bytes(b"other scan")
        shutil.copyfile(self.work/"tree.ged",other/"tree.ged")
        report = json.loads(self.cli(*self.dispatch_args(plan),"--page-size","100"))
        self.assertNotIn("other/I1.jpg",json.dumps(report))
        plan["media"].append("other/I1.jpg")
        self.cli(*self.dispatch_args(plan),rc=1)
        plan["media"].pop()
        plan["tree"]["path"] = "other/tree.ged"
        self.cli(*self.dispatch_args(plan),rc=1)

    def test_before_assignment(self):
        plan = self.dispatch_plan()
        args = self.dispatch_args(plan)
        report = json.loads(self.cli(*args,profile=True))
        self.assertFalse(report["authorized"])
        self.assertEqual(report["decision"],"review_local")
        self.assertIn("1900",json.dumps(report["tree"]))
        self.assertIn("Book 1 page 25",json.dumps(report["tree"]))
        self.assertEqual(len(report["media"]["groups"]),1)
        self.assertIn("images/I1-screen.png",json.dumps(report["media"]))
        self.assertIn("C1",report["claim_ids"])
        self.assertEqual(report["claims"][0]["support"],{"absent":1})
        self.assertIn("local_inventory_sha256",report["media"])
        self.assertEqual(self.report()["revision"],report["revision"])
        self.cli(*args,"--reserve","one","--review",report["review_sha256"],rc=1)
        (self.work/"images"/"record.png").write_bytes(b"changed")
        self.cli(*args,"--reserve","one","--review",report["review_sha256"],"--reason","new source",rc=1)
        (self.work/"tree.ged").write_bytes(b"changed")
        self.cli(*args,rc=1)
        self.assertEqual(self.report()["revision"],report["revision"])

    def test_dispatch_conflict(self):
        import subprocess,sys
        args = self.dispatch_args(self.dispatch_plan())
        before = json.loads(self.cli(*args))
        def reserve(who):
            return [sys.executable,"-IB","-X","utf8",test_cards.CODE/"toolkit.py","--profile",self.profile,
                    *args,"--reserve",who,"--review",before["review_sha256"],"--reason","check different evidence"]
        with subprocess.Popen(reserve("one"),stdout=subprocess.PIPE,stderr=subprocess.PIPE) as one, \
                subprocess.Popen(reserve("two"),stdout=subprocess.PIPE,stderr=subprocess.PIPE) as two:
            results = [p.communicate() for p in (one,two)]
        self.assertEqual(sorted([one.returncode,two.returncode]),[0,1],results)
        self.assertNotIn(b"Traceback",b"".join(v[1] for v in results))
        winner = json.loads(results[0 if one.returncode==0 else 1][0])
        self.assertEqual(winner["decision"],"reserved")
        pending = json.loads(self.cli(*args))
        self.assertEqual(pending["decision"],"in_progress")
        close = ("store","finish",winner["key"],"--version",str(winner["revision"]),"--cancel")
        self.cli(*close,"--author","other",rc=1)
        self.cli(*close,"--author",winner["owner"])
        self.cli(*close,"--author",winner["owner"],rc=1)
        self.assertEqual(json.loads(self.cli(*args))["decision"],"review_local")

    def test_repeat_and_correction(self):
        self.assertEqual(self.check(0)["decision"],"new")
        vid = int(self.write(self.card).split()[1])
        self.assertEqual(self.check(10,range="1 – 20")["decision"],"repeat_not_found")
        self.assertEqual(self.check(10,query=" петр  ИВАНОВ ")["decision"],"repeat_not_found")
        self.assertEqual(self.check(11,query="Иванов Пётр")["decision"],"candidate")
        self.assertEqual(self.check(0,period="1901")["decision"],"new")
        self.assertEqual(self.check(11,range="10-30")["matches"][0]["uncovered"],["21-30"])
        self.assertEqual(self.check(0,range="21-30")["decision"],"new")
        self.assertEqual(self.check(11,inventory="2")["decision"],"candidate")
        self.assertEqual(self.check(11,filters="age=10")["decision"],"candidate")
        self.assertEqual(self.check(11,resource_version="2")["decision"],"candidate")
        self.assertFalse(self.check(0,query="не Иванов Петр")["authorized"])
        other = dict(self.card,id="second",searches=[dict(self.event,id="s2")])
        self.write(other,1)
        self.assertIn("repeat_requires_reference",self.stderr)
        self.assertIn(str(vid),self.stderr)
        self.write(dict(self.card,base=vid,summary="correction"))
        other["searches"][0].update(repeat_reason="review",evidence=[dict(key="@sample-search",version=vid)])
        self.write(other,1)
        other["searches"][0]["evidence"][0]["version"] = vid+1
        self.write(other)
        self.write(dict(self.card,base=vid+1,summary="second correction"))
        self.assertEqual(self.get("summary","--since",str(vid))["justified_repeats"],1)

    def test_person_and_backfill(self):
        self.write(self.card)
        (self.work/"CHECKPOINT-DETAILS.md").write_bytes(b"stale")
        self.assertEqual(len(self.get("person","One")["candidates"]),2)
        person = self.get("person","P1","--brief")
        self.assertEqual(len(person["searches"]),1)
        self.assertTrue(person["claims"])
        self.assertEqual(self.get("person","P2")["searches"],[])
        args = ("person-backfill","--dry-run")
        a = self.get(*args)
        self.assertEqual(a,self.get(*args))
        self.assertTrue(a["rows"])
        self.assertFalse(a["gedcom_checked"])
        self.assertIn("not_found",self.cli("store","person","P1"))

    def test_pagination(self):
        self.write(self.card)
        args = ("search","Иванов Петр","--unordered","--person")
        self.assertTrue(self.get(*args,"P1")["rows"])
        self.assertFalse(self.get(*args,"P2")["rows"])
        page = self.get("search","id","--literal","--limit","1")
        self.assertEqual(page["next_offset"],1)
        self.assertIn("version",page["rows"][0])

    def test_batch_json_controls_and_page_limits(self):
        (self.work/"control.md").write_bytes(("name\x7f\u200b\n"*3).encode())
        self.cli(*self.manifest(self.report()))
        args = ("search","name","--also","missingword","--path","control.md","--limit","1")
        original = self.get(*args)
        first,second = original["pages"]
        self.assertEqual(first["rows"][0]["text"],"name\x7f\u200b")
        self.assertEqual(first["next_offset"],1)
        self.assertIsNone(second["next_offset"])
        block = self.get(*args,"--max-bytes","4096")
        self.assertIsNone(block["next_cursor"])
        self.assertTrue(block["incomplete"])
        self.assertEqual(json.loads(block["content"]),original)

    def test_summary_and_person_budget(self):
        self.write(self.card)
        for args in (("person","P1","--brief"),("summary","--since","0")):
            page=self.get(*args,"--max-bytes","16384")
            self.assertFalse(page["incomplete"])
            self.assertEqual(json.loads(page["content"]),self.get(*args))

    def test_summary_separates_notes_events_and_reviewed_ranges(self):
        note=json.loads((test_cards.CODE/"examples/card.json").read_bytes())
        self.write(dict(note,summary="Checked the whole volume, pages 1-50."))
        start=self.get("summary")
        self.assertEqual((start["research_cards"],start["cards_without_searches"],start["events"],
                          start["verified_ranges"]),(1,1,0,0))
        scope=dict(fonds="1",inventory="2",filters="birth",resource_version="edition")
        self.assertEqual(self.check(0,**scope)["ranges"],dict(reviewed=[],gaps=[[1,20]]))
        base=dict(self.event,**scope)
        searches=[dict(base,id="one",range="1-10",reviewed="1-10"),
                  dict(base,id="two",range="11-15",reviewed="11-15"),
                  dict(base,id="three",range="19-20",reviewed="19-20"),
                  dict(base,id="other",range="1-3",reviewed="1-3",resource_version="new"),
                  dict(base,id="partial",range="16-18",reviewed="16",coverage="partial",result="partial"),
                  dict(base,id="unknown",range="21-25",reviewed="21-25",link="unconfirmed"),
                  dict(self.event,id="missing-scope",range="27-30",reviewed="27-30")]
        self.write(dict(self.card,searches=searches))
        after=self.get("summary")
        self.assertEqual((after["research_cards"],after["cards_without_searches"],after["events"],
                          after["verified_ranges"]),(2,1,7,3))
        self.assertEqual(after["cards_with_events"],1)
        self.assertEqual(after["verified_range_events"],4)
        self.assertFalse(after["coverage_complete"])
        self.assertEqual(self.get("summary","--since",str(start["revision"]))["cards_without_searches"],0)

    def test_summary_does_not_drop_searches_on_other_card_kinds(self):
        for i,kind in enumerate(("handoff","blocker")):
            event=dict(self.event,id=f"search-{i}",fonds="1",inventory="2",filters="birth",
                       query=f"question {i}",resource_version="edition")
            self.write(dict(self.card,id=f"card-{i}",kind=kind,searches=[event]))
        result=self.get("summary")
        self.assertEqual((result["events"],result["verified_ranges"]),(2,2))
        self.assertEqual((result["research_cards"],result["cards_with_events"]),(0,0))
        self.assertEqual(result["all_event_cards"],2)

    def test_batch_collision(self):
        rev = self.report()["revision"]
        self.batch([self.card,dict(self.card,id="other",searches=[dict(self.event,id="s2")])],1,rev)
        self.assertIn("line=2",self.stderr)
        self.assertEqual(self.report()["revision"],rev)

    def test_scoped_search(self):
        other = dict(self.event,id="two",query="Только второй",people=["P2"])
        self.write(dict(self.card,searches=[self.event,other]))
        self.assertFalse(self.get("search","второй","--person","P1")["rows"])
        self.assertTrue(self.get("search","второй","--person","P2")["rows"])

    def test_block_and_ambiguity(self):
        self.event.update(result="blocked",coverage="none",reviewed=None)
        self.write(self.card)
        self.assertEqual(self.check(11)["decision"],"unavailable")
        self.assertEqual(self.check(11,people=["P9"])["decision"],"unavailable")
        self.assertEqual(self.check(11,query="Пётр, Иванов")["decision"],"unavailable")
        self.assertEqual(self.check(2,query="token=hidden")["decision"],"invalid")
        self.assertNotIn("hidden",self.stderr)

    def test_resource_alias_is_a_lead_not_coverage(self):
        scope = dict(fonds="1",inventory="2",filters="birth",resource_version="v1")
        self.event.update(scope,locator="д. 3")
        self.write(self.card)
        same = dict(scope,fonds="Фонд № 1",inventory="Оп. 2",locator="ф.1 оп.2 д.3")
        result = self.check(10, **same)
        self.assertEqual(result["ranges"]["reviewed"],[[1,20]])
        self.assertEqual(len(result["matches"]),1)
        for changes in (dict(resource="Sample"),dict(locator="дело 03"),dict(locator="Д3"),
                        dict(range="1r-20v"),dict(range="¹-20")):
            result = self.check(11, **dict(same,**changes))
            self.assertEqual(result["decision"],"candidate")
            if "range" in changes:
                self.assertIsNone(result["ranges"])
            else:
                self.assertEqual(result["ranges"]["reviewed"],[])
            self.assertFalse(result["authorized"])

    def test_legacy_reservation_cannot_disprove_overlap(self):
        import dispatch
        previous = dict(area="old",span=[10,20])
        areas = dict(area="current",archive_area="canonical",alias_areas=["one"])
        self.assertTrue(dispatch.overlaps(previous,areas,(20,25)))
        self.assertTrue(dispatch.overlaps(previous,areas,None))
        self.assertFalse(dispatch.overlaps(previous,areas,(21,25)))

    def test_resource_alias_restrictions_survive_renaming(self):
        self.event.update(result="blocked",coverage="none",reviewed=None)
        resource = self.card["resources"][0]
        resource["aliases"] = ["backup1"]
        revision = int(self.write(self.card).split()[1])
        resource["aliases"] = ["backup2"]
        # Rewriting a published definition is forbidden. Model a later resource
        # declaration with the old alias and a separate key.
        self.write(dict(self.card,base=revision),1)
        self.assertIn("resource_conflict",self.stderr)
        self.write(dict(self.card,id="renamed",status="superseded",
                        resources=[dict(resource,key="backup2",name="Other title",aliases=["backup1"])],
                        searches=[dict(self.event,id="historical",resource="backup2")]))
        for name in ("backup1","BACKUP2","Архив.demo"):
            result = self.check(11,resource=name,query="Another query",people=["P2"])
            self.assertEqual(result["decision"],"unavailable")
            self.assertEqual(result["restrictions"][0]["result"],"blocked")
            self.assertIsNone(result["ranges"])
        other = dict(self.event,id="alternate",resource="copy",query="Another query",
                     result="not_found",coverage="complete",reviewed="1-20")
        self.write(dict(self.card,id="new-card",searches=[other],resources=[
            dict(resource,key="copy",name="Other",aliases=["backup1"])]),1)
        self.assertIn("resource_unavailable",self.stderr)

    def test_alias_reservation_and_late_unread(self):
        plan = self.dispatch_plan()
        self.write(dict(self.card,id="declaration",searches=[
            dict(self.event,id="early",range="90",reviewed="90")]))
        args = self.dispatch_args(plan)
        report = json.loads(self.cli(*args))
        slot = json.loads(self.cli(*args,"--reserve","writer","--review",report["review_sha256"],
                                   "--reason","Read original scans"))
        self.event.update(plan["search"],operator="writer")
        plan["tree"]["event"] = "DEAT"
        plan["search"].update(resource="Sample",query="Another query")
        alternate = self.dispatch_args(plan)
        self.assertEqual(json.loads(self.cli(*alternate))["decision"],"in_progress")
        key,version = self.write(self.card).split()
        self.write(dict(self.card,id="unread",resources=[
            dict(self.card["resources"][0],key="Sample",name="Other",aliases=[])],searches=[
            dict(self.event,id="late",resource="Sample",query="Different",result="unread",
                 coverage="none",reviewed=None)]))
        self.assertEqual(json.loads(self.cli(*alternate))["decision"],"blocked")
        self.cli("store","finish",slot["key"],"--author","writer","--version",str(slot["revision"]),
                 "--result",key,version,rc=1)
        self.assertIn("resource unavailable",self.stderr)

    def test_history_and_candidates(self):
        legacy = json.loads((test_cards.CODE/"examples/card.json").read_bytes())
        version = int(self.write(dict(legacy,summary="One")).split()[1])
        self.write(dict(legacy,base=version,status="cancelled",summary="One"))
        result = self.get("person-backfill","--dry-run")
        rows = [r for r in result["rows"] if r["kind"]=="card"]
        self.assertTrue(all(r["state"]=="historical" and r["conflict"] for r in rows))
        self.assertEqual(len({r["origin_id"] for r in rows}),2)
        self.assertEqual(self.get("summary")["research_cards"],0)
        self.assertFalse(self.get("person","P1")["records"])

    def test_scope_and_case(self):
        self.event.update(fonds="1",inventory="2",filters="1900-01-02",resource_version="v1",result="found")
        self.write(self.card)
        self.assertEqual(self.check(10,fonds="1",inventory="2",filters="1900-01-02",
                                    resource_version="v1")["decision"],"repeat_found")
        self.assertEqual(self.check(11)["decision"],"candidate")
        self.assertEqual(self.check(0,fonds="1",inventory="3",filters="1900-01-02",
                                   resource_version="v1")["decision"],"new")
        self.work = self.home/"different"
        self.profile.write_text(json.dumps({"workspace":str(self.work)}))
        src = self.home/"source"
        digest = json.loads(self.cli("case","inspect",src,"--json"))["sha256"]
        self.cli("case","import",src,digest)
        self.assertFalse(self.get("person","P1")["searches"])

    def test_completed_range(self):
        self.event.update(reviewed="1-3")
        self.write(self.card,1)
        self.assertIn("invalid_coverage",self.stderr)

    def test_partial_and_resume(self):
        self.event.update(result="partial",coverage="partial",reviewed="1-3")
        self.write(self.card)
        self.assertEqual(self.check(11)["matches"][0]["uncovered"],["4-20"])
        self.assertEqual(self.check(11,range="3-21")["decision"],"overlap")
        self.assertEqual(self.check(0,range="4-21")["decision"],"new")
        before = self.get("person-backfill","--dry-run")
        self.copy(False)
        self.assertEqual(before,self.get("person-backfill","--dry-run"))
        self.assertEqual(self.get("person","P1")["searches"][0]["reviewed"],"1-3")

    def test_single_writer(self):
        import subprocess
        import sys
        from concurrent.futures import ThreadPoolExecutor
        def submit(i):
            card = dict(self.card,id=f"race-{i}",searches=[dict(self.event,id=f"event-{i}")])
            return subprocess.run([sys.executable,"-IB","-X","utf8",test_cards.CODE/"toolkit.py",
                "--workspace",self.work,"store","record","--author","writer"],cwd=self.home,
                input=json.dumps(card).encode(),capture_output=True)
        with ThreadPoolExecutor(2) as pool:
            completed = list(pool.map(submit,range(2)))
        self.assertEqual(sorted(p.returncode for p in completed),[0,1])
        self.assertFalse(any(b"Traceback" in p.stderr for p in completed))
        self.assertEqual(len(self.get("person","P1")["searches"]),1)
        self.assertEqual(self.check(10)["decision"],"repeat_not_found")

    def test_timestamp(self):
        old = int(self.write(self.card).split()[1])
        self.assertNotIn("timestamp",self.get("person","P1","--brief")["searches"][0])
        self.card["base"] = old
        self.event["timestamp"] = "2026-01-02T00:01:02.321+05:45"
        self.batch([self.card])
        item = self.get("person","P1","--brief")["searches"][0]
        self.assertEqual(item["timestamp"],self.event["timestamp"])
        match = self.check(10)["matches"][0]
        self.assertEqual(match["timestamp"],self.event["timestamp"])
        self.copy(False)
        self.assertEqual(self.get("person","P1")["searches"][0]["timestamp"],self.event["timestamp"])
        previous = json.loads(self.cli("store","read","@sample-search","--version",str(old),"--raw"))
        self.assertNotIn("timestamp",previous["searches"][0])
        self.cli("store","verify","--live")

    def test_invalid_timestamp(self):
        rev = self.report()["revision"]
        for value in (None,False,"2026-01-02T10:00:00","2026-01-02T10:00:00-00:00",
                      "2026-01-02T10:00:00+01:60","2026-01-02T25:00:00Z",
                      "2026-01-02T10:00:00+15:00","2026-01-01T22:00:00Z","sensitive-example"):
            self.event["timestamp"] = value
            self.batch([dict(self.card,id="first",searches=[],resources=[]),self.card],1,rev)
            self.assertIn("line=2 code=invalid_timestamp",self.stderr)
            self.assertNotIn("sensitive-example",self.stderr)
        self.assertEqual(self.report()["revision"],rev)
        self.event["timestamp"] = "2026-01-02T22:00:00Z"
        self.write(self.card)

    def test_local_catalog(self):
        from hashlib import sha256
        spec = self.dispatch_plan()["tree"]
        tree = self.work/"tree.ged"
        raw = tree.read_bytes().replace(b"0 @S1@",b"1 BIRT\n2 DATE 1901\n2 NOTE A-0001 secret https://invalid.example/\n0 @S1@")
        tree.write_bytes(raw)
        (self.work/"notes.md").write_text("I1 A-0001 images/record.png\nI10 only",encoding="utf-8")
        catalog = self.home/"catalog.json"
        catalog.write_bytes(self.cli("catalog","build","tree.ged",sha256(raw).hexdigest(),"--json").encode())
        self.assertNotIn(b"invalid.example",catalog.read_bytes())
        cmd = ("catalog","find",catalog,sha256(catalog.read_bytes()).hexdigest(),"I1","BIRT","--json")
        result = json.loads(self.cli(*cmd,profile=True))
        self.assertEqual(len(result["events"]),2)
        first,second = result["events"]
        self.assertIn("Book 1 page 25",str(first))
        self.assertIn("images/record.png",str(first))
        self.assertNotIn("Book 1 page 25",str(second))
        self.assertIn("notes.md",str(result["candidates"]))
        self.assertFalse(result["verified_fact"])
        self.assertEqual(tree.read_bytes(),raw)
        self.cli(*cmd[:4],"I10","BIRT","--json",rc=1)
        scan = self.work/"images/record.png"
        scan.write_bytes(b"modified")
        self.cli(*cmd,rc=1)
        scan.write_bytes(b"synthetic scan")
        tree.write_bytes(raw+b"\n")
        self.cli(*cmd,rc=1)

    def test_artifact_without_file(self):
        from hashlib import sha256
        spec = self.dispatch_plan()["tree"]
        tree = self.work/spec["path"]
        raw = (b"0 HEAD\n0 @I1@ INDI\n1 FAMC @F1@\n1 PHON omit-me\n1 _PRIVATE omit-me\n"
               b"1 BIRT\n2 NOTE @N1@\n0 @N1@ NOTE A-0001\n0 @F1@ FAM\n1 CHIL @I1@\n"
               b"1 MARR\n2 DATE 1875\n0 TRLR\n")
        tree.write_bytes(raw)
        csv = self.work/"registers/artifact-register.csv"
        csv.write_bytes(csv.read_bytes().splitlines()[0]+b",local_path,sha256\nA-0001,Doc,X,1900,P1,ok,C1,,images/copy.jpg,"+b"a"*64+b"\n")
        catalog = self.home/"evidence.json"
        catalog.write_bytes(self.cli("catalog","build","tree.ged",sha256(raw).hexdigest(),"--json").encode())
        self.assertNotIn(b"omit-me",catalog.read_bytes())
        cmd = ("catalog","find",catalog,sha256(catalog.read_bytes()).hexdigest(),"I1")
        self.assertFalse(json.loads(self.cli(*cmd,"MARR","--json"))["events"])
        batch = json.loads(self.cli(*cmd,"BIRT","--also","I1","MARR","--brief","--json"))
        self.assertEqual(len(batch["results"]),2)
        self.assertTrue(batch["results"][0]["details_omitted"])
        self.assertFalse(batch["results"][1]["events"])
        page = (*cmd,"BIRT","--json","--limit","1","--offset","0")
        result = json.loads(self.cli(*page))
        self.assertEqual(result["hash_mismatches"],[["A-0001","images/copy.jpg"]])
        csv.write_bytes(csv.read_bytes().replace(b"A-0001",b"A-0002"))
        self.cli(*page,rc=1)

    def test_dispatch_close(self):
        plan = self.dispatch_plan()
        args = self.dispatch_args(plan)
        report = json.loads(self.cli(*args))
        reserved = json.loads(self.cli(*args,"--reserve","writer","--review",report["review_sha256"],
                                       "--reason","read remaining pages"))
        close = ("store","finish",reserved["key"],"--author","writer","--version",str(reserved["revision"]))
        forged = dict(json.loads((test_cards.CODE/"examples/card.json").read_bytes()),
                      id=reserved["key"][1:],base=reserved["revision"])
        self.write(forged,1)
        self.event.update(plan["search"],operator="writer")
        key,v = self.write(self.card).split()
        self.cli(*close,"--result",key,"0",rc=1)
        self.assertEqual(json.loads(self.cli(*close,"--result",key,v))["decision"],"reported")
        self.assertEqual(json.loads(self.cli(*args))["decision"],"already_reviewed")
        plan["search"]["query"] = "Петр Иванов"
        self.assertEqual(json.loads(self.cli(*self.dispatch_args(plan)))["decision"],"review_repeat")
        plan["search"]["range"]="1-10"
        self.assertEqual(json.loads(self.cli(*self.dispatch_args(plan)))["decision"],"review_repeat")

    def test_dispatch_restored(self):
        args = self.dispatch_args(self.dispatch_plan())
        before = json.loads(self.cli(*args))
        slot = json.loads(self.cli(*args,"--reserve","one","--review",before["review_sha256"],
                                   "--reason","new source"))
        self.copy(False)
        close = ("store","finish",slot["key"],"--author","one","--version",str(slot["revision"]),"--cancel")
        self.cli(*close,rc=1)
        self.cli(*close,"--reconcile-restored")

    def test_missing_image_is_explicit_in_brief(self):
        from hashlib import sha256
        spec = self.dispatch_plan()["tree"]
        (self.work/"images/record.png").unlink()
        path = self.home/"evidence.json"
        path.write_bytes(self.cli("catalog","build",spec["path"],spec["sha256"],"--json").encode())
        result = json.loads(self.cli("catalog","find",path,sha256(path.read_bytes()).hexdigest(),
                                     "I1","BIRT","--brief","--json"))
        self.assertEqual(result["events"][0]["unresolved_files"],1)
        self.assertFalse(result["events"][0]["files"])

    def test_capture_during_research(self):
        from hashlib import sha256
        plan = self.dispatch_plan()
        spec = plan["tree"]
        raw = b"%PDF-1.4\n% synthetic only\n%%EOF\n"
        source = self.home/"download.pdf"
        path = self.home/"receipt.json"
        source.write_bytes(raw)
        item = dict(schema=1,tree=spec["path"],tree_sha256=spec["sha256"],xref="I1",
                    event="BIRT",line=4,artifact="A-0001",resource="demo",locator="Book 1 p25",
                    captured_at="2026-01-02T18:35:10+02:00",sha256=sha256(raw).hexdigest())
        def capture(rc=0):
            path.write_bytes(json.dumps(item).encode())
            return self.cli("catalog","capture",source,path,sha256(path.read_bytes()).hexdigest(),
                            "--json",profile=True,rc=rc)
        cmd=("catalog","saved","I1","BIRT","--json")
        self.assertEqual(json.loads(self.cli(*cmd))["items"],[])
        catalog = self.home/"prior.json"
        catalog.write_bytes(self.cli("catalog","build",spec["path"],spec["sha256"],"--json").encode())
        source.write_bytes(b"changed")
        capture(1)
        self.assertFalse((self.work/"evidence-v1").exists())
        source.write_bytes(raw)
        item["line"]=10
        capture(1)
        item["line"]=4
        item["locator"]="https://example.invalid"
        capture(1)
        item["locator"]="Book 1 p25"
        import shutil
        other = self.work/"other"
        shutil.copytree(self.work/"registers",other/"registers")
        shutil.copyfile(self.work/"tree.ged",other/"tree.ged")
        item["tree"]="other/tree.ged"
        capture(1)
        item["tree"]=spec["path"]
        first=json.loads(capture())
        self.assertEqual(first["state"],"saved")
        local = json.loads(self.cli("local-first","--claim","C1","--json"))
        self.assertEqual(local["inventory_count"],4)
        self.assertEqual(json.loads(capture())["state"],"existing")
        item["artifact"]="A-0002"
        second=json.loads(capture())
        self.assertEqual(second["file"],first["file"])
        self.assertEqual(source.read_bytes(),raw)
        result=json.loads(self.cli(*cmd))
        self.assertFalse(result["coverage_complete"])
        self.assertEqual(len(result["items"]),2)
        live = json.loads(self.cli("catalog","find",catalog,sha256(catalog.read_bytes()).hexdigest(),
                                   "I1","BIRT","--json"))
        self.assertEqual(live["captures"],result["items"])
        assignment=json.loads(self.cli(*self.dispatch_args(plan)))
        self.assertEqual(assignment["media"]["saved"],result["items"])
        item.update(event="DEAT",line=0,artifact="A-0003")
        capture()
        staged = json.loads(self.cli("catalog","saved","I1","DEAT","--json"))
        self.assertFalse(staged["items"][0]["event_linked"])
        self.assertEqual(json.loads(self.cli("catalog","saved","I2","BIRT","--json"))["items"],[])
        self.assertEqual(self.report()["entries"],[])
        media=self.work/first["file"]
        self.assertEqual(media.read_bytes(),raw)
        media.write_bytes(b"changed")
        self.cli(*cmd,rc=1)
        capture(1)
        self.assertEqual(media.read_bytes(),b"changed")

    def test_capture_collision_and_family(self):
        import subprocess,sys
        from hashlib import sha256
        spec = self.dispatch_plan()["tree"]
        raw = (b"0 HEAD\n0 @I1@ INDI\n1 FAMS @F1@\n1 PHON 00\n0 @F1@ FAM\n"
               b"1 HUSB @I1@\n1 MARR\n2 DATE 1901\n0 TRLR\n")
        tree = self.work/spec["path"]
        tree.write_bytes(raw)
        digest = sha256(raw).hexdigest()
        def args(n,**changes):
            path = self.home/f"request{n}.json"
            source = self.home/f"media{n}.pdf"
            source.write_bytes(b"%PDF-1.4\n"+str(n).encode()+b"\n%%EOF")
            item=dict(schema=1,tree=spec["path"],tree_sha256=digest,xref="F1",event="MARR",line=7,
                      artifact="A-0001",resource="demo",locator="p25",captured_at="2026-01-02T18:35:10Z",
                      sha256=sha256(source.read_bytes()).hexdigest())
            path.write_bytes(json.dumps(dict(item,**changes)).encode())
            return ["catalog","capture",source,path,sha256(path.read_bytes()).hexdigest(),"--json"]
        self.cli(*args(0,xref="I1",event="PHON",line=4),rc=1)
        def launch(i):
            return subprocess.Popen([sys.executable,"-IB",test_cards.CODE/"toolkit.py","--workspace",
                                     self.work,*args(i)],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        with launch(1) as first, launch(2) as second:
            results = [p.communicate() for p in (first,second)]
        self.assertEqual(sorted([first.returncode,second.returncode]),[0,1],results)
        self.assertNotIn(b"Traceback",b"".join(v[1] for v in results))
        path = self.home/"evidence.json"
        path.write_bytes(self.cli("catalog","build",spec["path"],digest,"--json").encode())
        result = json.loads(self.cli("catalog","find",path,sha256(path.read_bytes()).hexdigest(),
                                     "I1","MARR","--brief","--json"))
        self.assertEqual([x["xref"] for x in result["captures"]],["F1"])
        tree.write_bytes(raw.replace(b"1901",b"1902"))
        stale = json.loads(self.cli("catalog","saved","F1","MARR","--json"))["items"][0]
        self.assertFalse(stale["tree_current"] or stale["event_linked"])

    def test_assignment_receipts_cover_full_projection(self):
        for name,rows in (("claims-register.csv","C{0},P1,Claim {0},hypothesis,low,A1,\n"),
                          ("artifact-register.csv","A{0},Doc {0},X,1900,P1,ok,C1,\n")):
            path = self.work/"registers"/name
            path.write_bytes(path.read_bytes()+"".join(rows.format(i) for i in range(2,6)).encode())
        self.cli(*self.manifest(self.report()))
        plan = self.dispatch_plan()
        args = (*self.dispatch_args(plan),"--page-size","2")
        pages = [json.loads(self.cli(*args,"--page",str(i),profile=True)) for i in (1,2,3)]
        self.assertEqual(len({p["review_sha256"] for p in pages}),1)
        self.assertEqual([p["next_page"] for p in pages],[2,3,None])
        self.assertEqual([x["claim_id"] for p in pages for x in p["claims"]],["C1","C2","C3","C4","C5"])
        self.assertEqual([x["artifact_id"] for p in pages for x in p["artifacts"]],["A1","A2","A3","A4","A5"])
        self.cli(*args,"--page","4",rc=1)
        self.cli(*args,"--page-size","101",rc=1)
        def reserve(review,receipts):
            self.cli(*args,"--review",review,"--reserve","one","--reason","different evidence",
                     *(arg for item in receipts for arg in ("--seen",item)),rc=1)
        receipts = [p["page_sha256"] for p in pages]
        reserve(pages[0]["review_sha256"],[receipts[0],receipts[1],receipts[1]])
        (self.work/"images"/"record.png").write_bytes(b"edited")
        changed = json.loads(self.cli(*args))
        self.assertNotEqual(changed["review_sha256"],pages[0]["review_sha256"])
        reserve(changed["review_sha256"],receipts)
        self.assertEqual(self.report()["revision"],pages[0]["revision"])

    def test_assignment_parallel_budget_and_ticket_binding(self):
        from hashlib import sha256
        plan = self.dispatch_plan()
        def reserve(owner,size):
            args = (*self.dispatch_args(plan),"--scratch-mib",str(size))
            before = json.loads(self.cli(*args))
            result = json.loads(self.cli(*args,"--review",before["review_sha256"],
                                         "--reserve",owner,"--reason","independent question"))
            return result["ticket"]
        first = reserve("first",1)
        plan["tree"]["event"]="DEAT"
        plan["search"]["locator"]="Volume 2"
        second = reserve("second",2)
        args = self.dispatch_args(plan)
        self.assertEqual(json.loads(self.cli(*args))["space"]["reserved_mib"],3)
        path = self.home/"worker.json"
        def verify(ticket,rc):
            path.write_bytes(json.dumps(ticket).encode())
            self.cli("store","assignment",path,sha256(path.read_bytes()).hexdigest(),"--json",
                     "--worker","first",profile=True,rc=rc)
        verify(first,0)
        for changes in (dict(version=second["version"]),dict(scratch_mib=True),
                        dict(review_sha256=second["review_sha256"]),dict(owner="other")):
            verify(dict(first,**changes),1)
        self.cli("store","finish",second["key"],"--author","second","--cancel",
                 "--version",str(second["version"]))
        self.assertEqual(json.loads(self.cli(*args))["space"]["reserved_mib"],1)
        large = (*args,"--scratch-mib","999999999")
        report = json.loads(self.cli(*large))
        self.assertFalse(report["space"]["available"])
        self.cli(*large,"--review",report["review_sha256"],"--reserve","second",
                 "--reason","too large",rc=1)
        self.assertIn("insufficient assignment space",self.stderr)
        self.copy(False)
        verify(first,1)


def load_tests(loader, tests, pattern):
    from test_platforms import extend_windows
    return extend_windows("review", loader, tests, pattern)
