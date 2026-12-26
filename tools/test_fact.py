"""Private, read-only event briefs on fictional records."""
import json
import unittest

import test_identity


class Fact(unittest.TestCase):
    cli = test_identity.Identity.cli
    copy = test_identity.Identity.copy
    dispatch_plan = test_identity.Identity.dispatch_plan
    setUp = test_identity.Identity.setUp
    build = test_identity.Identity.build
    identity = test_identity.Identity.identity
    decide = test_identity.Identity.decide
    receipt = test_identity.Identity.receipt

    def fact(self,*args,profile=False,rc=0,event="BIRT"):
        raw = self.cli("fact",*self.args,"I1",event,"--json",*args,profile=profile,rc=rc)
        if not rc:
            return json.loads(raw)

    def test_investigate_filters(self):
        from pathlib import Path
        import runpy
        from types import SimpleNamespace
        root = Path(__file__).parent
        module = runpy.run_path(str(root/"investigate.py"))
        r = SimpleNamespace(events=runpy.run_path(str(root/"search_events.py")),
                            case_format=runpy.run_path(str(root/"case_format.py")),
                            UNSAFE_CARD=__import__("re").compile("://"))
        fields = [(0,"F","FAM","",1),(1,None,"CHIL","@I@",2),(0,"I","INDI","",3),
                  (1,None,"BIRT","",4),(2,None,"SOUR","inline",5),(2,None,"SOUR","@S@",6),
                  (3,None,"PAGE","x"*161,7),(0,"S","SOUR","",8),(1,None,"TITL","https://example.invalid",9)]
        report = module["family"](fields,"F",r)
        self.assertEqual(report["missing"],[4])
        self.assertEqual(report["partial"],[4])
        self.assertEqual(report["omitted_lines"],[5,7,9])
        self.assertNotIn("example.invalid",json.dumps(report))
        self.assertFalse(report["members"][0]["reciprocal"])
        relation = dict(person_a_id="P1",person_b_id="P2",relationship_type="child_of",
                        supporting_artifact_ids="A1;A2",claim_ids="",
                        status="https://example.invalid")
        tables = dict(relations={"R":relation},artifacts={"A1":dict(independence_group="A"),
                      "A2":dict(independence_group="A;B")})
        ids = runpy.run_path(str(root/"evidence.py"))["ids"]
        report = module["relations"](tables,ids,r)
        self.assertEqual(report["risk"],["R"])
        self.assertEqual(report["unknown_group"],["A2"])
        self.assertNotIn("example.invalid",json.dumps(report))
        self.assertEqual(report["relations"][0]["people"],["P2","P1"])
        for i,row in enumerate(tables["artifacts"].values()):
            token = str(i)*64
            row.update(independence_group=str(i),sha256=token,
                       access_notes=f"source_key={token}; snapshot=sources/manual/{token}.json; sha256_of=snapshot")
        report = module["relations"](tables,ids,r)
        self.assertEqual(report["risk"],["R"])
        self.assertEqual(report["relations"][0]["support"],["A1","A2"])
        self.assertEqual(report["relations"][0]["groups"],[])
        self.assertEqual(report["relations"][0]["lead_only"],["A1","A2"])

    def test_branch_change_during_final_catalog_check(self):
        from pathlib import Path
        import runpy
        from types import SimpleNamespace
        from hashlib import sha256
        verify = runpy.run_path(str(Path(__file__).with_name("investigate.py")))["verify_final_inputs"]
        digest = test_identity.digest(self.tree)
        r = SimpleNamespace(ROOT=self.work,sha=lambda b:sha256(b).hexdigest(),
                            read=lambda path,exact:(self.work/path).read_bytes())
        intake = SimpleNamespace(scope=lambda *args:dict(trees={"tree.ged"}))
        app = SimpleNamespace(load=lambda *args:intake)
        verify.__globals__["check_catalog"] = lambda *args:self.tree.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            verify(None,[],r,app,{"tree.ged":(digest,{})})

    def test_branch_index(self):
        from pathlib import Path
        import runpy
        from types import SimpleNamespace
        root = Path(__file__).parent
        module = runpy.run_path(str(root/"investigate.py"))
        r = SimpleNamespace(events=runpy.run_path(str(root/"search_events.py")),
                            UNSAFE_CARD=__import__("re").compile("://"))
        fields = [(0,"F","FAM","",1),(1,None,"CHIL","@I@",2),(0,"I","INDI","",3),
                  (1,None,"BIRT","",4),(2,None,"SOUR","@S@",5),(3,None,"PAGE","25",6),
                  (0,"S","SOUR","",7),(1,None,"TITL","Book",8),(0,"G","FAM","",9),
                  (1,None,"WIFE","@I@",10),(1,None,"CHIL","@J@",11),
                  (0,"J","INDI","",12),(1,None,"FAMC","@G@",13)]
        reports = module["family_batch"](fields,{"F","G"},r)
        self.assertEqual(module["cross_family"](reports),
                         dict(shared=["I"],sources=[],uncovered=["J"]))
        self.assertFalse(reports["G"]["members"][0]["reciprocal"])
        self.assertTrue(reports["G"]["members"][1]["reciprocal"])
        self.assertIs(reports["F"]["members"][0]["events"],reports["G"]["members"][0]["events"])
        fields.extend([(1,None,"DEAT","",14),(2,None,"SOUR","@S@",15)])
        reports = module["family_batch"](fields,{"F","G"},r)
        self.assertEqual(module["cross_family"](reports)["sources"],["S"])
        self.assertEqual(reports["F"]["missing"],[])
        self.assertEqual(reports["G"]["missing"],[14])

    def test_history_conditions(self):
        from pathlib import Path
        import runpy
        root = Path(__file__).parent
        history = runpy.run_path(str(root/"investigate.py"))["history"]
        ids = runpy.run_path(str(root/"evidence.py"))["ids"]
        def row(reason=None,**extra):
            scope = dict(period="1900",locator="1",variants=[],reviewed=None,
                         coverage="unknown",repeat_reason=reason,range="1-5")
            return dict(dict(query="name",source_or_domain="archive",target_person_ids="P1",
                             artifact_ids="A1",result_status="unread",
                             filters=json.dumps(scope,sort_keys=True,separators=(",",":"))),**extra)
        rows = dict(S1=row(),S2=row("new review"),S3=row(range="20-40"),
                    S4=row(target_person_ids=""),S5=row(period="1920",artifact_ids="A2"))
        status = runpy.run_path(str(root/"search_review.py"))["search_status"]
        report = history(dict(log=rows,artifacts={"A1":{}}),ids,status)
        self.assertEqual(report["repeat_candidates"],[["S1","S2"]])
        self.assertEqual(report["statuses"],{"unread":5})
        self.assertEqual(report["unassigned"],["S4"])
        self.assertEqual(report["missing_refs"],{"S5":["A2"]})

    def test_investigate(self):
        def run(q,*flags,rc=0):
            return json.loads(self.cli("investigate",*flags,data=json.dumps(q),rc=rc,profile=True))
        summary = run({"scope":"history"})
        self.assertFalse(summary["coverage_complete"] or summary["authorized"])
        self.assertEqual(summary["events"],sum(summary["statuses"].values()))
        rel = run({"scope":"relations"})
        visit = ("lookup","--session","--visit","--registered")
        self.assertEqual(rel,run({"scope":"relations"},"--catalog",*self.args))
        for extra in ((),("--catalog",*self.args)):
            out = self.cli(*visit,*extra,data=json.dumps({"scope":"relations"}))
            self.assertEqual(rel,json.loads(out))
        self.cli(*visit,"--catalog",self.catalog,"0"*64,data=json.dumps({"scope":"relations"}),rc=1)
        self.assertIn("claim_links",rel["covered_checks"])
        self.assertEqual(rel["risk"],["R1"])
        self.assertEqual(rel["relations"][0]["support"],["A1"])
        self.assertFalse(rel["automatic_proof"])
        run({"scope":"inventory"},rc=1)
        self.cli("investigate",data='{"scope":"relations","scope":"inventory"}',rc=1)
        run([{"scope":"relations"}]*101,rc=1)
        rows = run([{"scope":"inventory"},{"scope":"relations"},{"scope":"inventory"}],"--registered")
        self.assertEqual(rows["order"],[0,1,0])
        self.assertEqual(rows["results"][0]["no_path"],["A1"])
        self.assertEqual(rows["results"][1]["relations"],rel["relations"])
        run([{"scope":"relations"},{"scope":"unknown"}],rc=1)
        run({"scope":"inventory","apply":True},"--registered",rc=1)
        body = self.tree.read_bytes().replace(b"1 NAME One",b"1 NAME One\n1 FAMS @F1@").replace(
            b"0 TRLR",b"0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I2@\n0 @I2@ INDI\n1 FAMC @F1@\n1 DEAT\n0 TRLR")
        self.tree.write_bytes(body)
        self.build()
        hint = json.loads(self.cli("catalog","find",*self.args,"F1","BIRT","--json",rc=1))
        self.assertIn("investigate",hint["next_step"])
        self.assertNotIn("F1",json.dumps(hint))
        q = dict(tree="tree.ged",tree_sha256=test_identity.digest(self.tree),family="F1")
        result = run(q)
        group = run([q,q])
        self.assertEqual(group["order"],[0,0])
        self.assertEqual(group["results"],[result])
        self.assertEqual(group["cross"],dict(shared=[],sources=[],uncovered=[]))
        run([q,dict(q,tree_sha256="0"*64)],rc=1)
        run([q,dict(q,family="unknown")],rc=1)
        second = self.work/"other.ged"
        second.write_bytes(body)
        self.assertNotIn("cross",run([q,dict(q,tree="other.ged")]))
        self.assertTrue(all(x["reciprocal"] for x in result["members"]))
        self.assertEqual(len(result["missing"]),1)
        self.assertEqual(result["members"][0]["events"][0]["sources"],
                         [dict(id="S1",title="Book 1",page="Book 1 page 25")])
        run(dict(q,tree_sha256="0"*64),rc=1)
        run(dict(q,tree="../tree.ged"),rc=1)
        run(dict(q,family="unknown"),rc=1)

    def test_visit_interpreter(self):
        import runpy
        from pathlib import Path
        check = runpy.run_path(str(Path(__file__).parent.parent/"toolkit.py"))["runtime_problem"]
        for windows,minor in ((False,11),(True,13)):
            self.assertIsNone(check((3,minor),windows))
            answer = check((3,minor-1),windows)
            self.assertFalse(answer["ready"])
            self.assertEqual(answer["minimum_python"],"3."+str(minor))

    def test_visit_citation_scope(self):
        import runpy
        from pathlib import Path
        direct = runpy.run_path(str(Path(__file__).with_name("lookup_session.py")))["direct_citation"]
        def cite(fields,entry):
            return direct([(0,"I1","INDI","",0)]+fields,entry,"I1","BIRT")
        fields = [(1,None,"BIRT","",1),(2,None,"SOUR","@S@",2),(3,None,"PAGE","25",3),
                  (0,"S","SOUR","",4),(1,None,"TITL","Book",5)]
        event = dict(owner="I1",role="INDI",line=1,gedcom_source_ids=["S"],fields=[[3,3,"PAGE","25"],[5,1,"TITL","Book"]])
        self.assertEqual(cite(fields,event),("Book","25"))
        self.assertIsNone(cite(fields,dict(event,owner="I2")))
        family = dict(event,owner="F1",role="FAMS")
        for pointer,expected in (("@F2@",None),("@F1@",("Book","25"))):
            tree = [(0,"I1","INDI","",0),(1,None,"FAMS",pointer,7),(0,"F1","FAM","",8)]
            self.assertEqual(direct(tree+fields,family,"I1","BIRT"),expected)
        self.assertIsNone(cite([(1,None,"DEAT","",1)]+fields[1:],event))
        self.assertIsNone(cite(fields,dict(event,fields=event["fields"][:1])))
        self.assertIsNone(cite(fields,dict(event,fields=event["fields"][1:])))
        self.assertIsNone(cite(fields[:2]+[(2,None,"SOUR","@S@",6)]+fields[2:],event))
        self.assertIsNone(cite(fields[:2]+[(2,None,"NOTE","",6)]+fields[2:],event))

    def test_visit_inventory_drift(self):
        from pathlib import Path
        from types import SimpleNamespace
        import runpy
        import contextlib
        visit = runpy.run_path(str(Path(__file__).with_name("lookup_session.py")))["visit"]
        def collect(*args,fingerprints):
            fingerprints.append(len(fingerprints))
            return dict(claims=[dict(id="C1")],order=[0])
        visit.__globals__["batch"] = collect
        r = SimpleNamespace(ROOT=self.work,unique_object=dict,
                            _sqlite_guard={"directory_lock":lambda *args:contextlib.nullcontext()})
        with self.assertRaises(ValueError):
            visit(b'{"claims":["C1"]}',SimpleNamespace(catalog=None),r,None,None,None,{},lambda:None)

    def test_visit(self):
        q = dict(tree="tree.ged",tree_sha256=test_identity.digest(self.tree),person="P1",
                 xref="I1",event="BIRT",claims=["C1"])
        args = ("lookup","--session","--visit","--registered","--catalog",*self.args)
        out = json.loads(self.cli(*args,data=json.dumps(q),profile=True))
        self.assertEqual((out["title"],out["page"]),("Book 1","Book 1 page 25"))
        self.assertTrue(out["rechecked"])
        self.assertFalse(out["coverage_complete"])
        self.assertFalse(out["authorized"])
        self.assertEqual(out["claims"][0]["id"],"C1")
        for change in (dict(tree="../tree.ged"),dict(tree_sha256="0"*64),dict(command="edit")):
            failed = json.loads(self.cli(*args,data=json.dumps(dict(q,**change)),rc=1))
            self.assertNotIn("claims",failed)
        simple = ("lookup","--session","--visit")
        self.cli(*simple,data=json.dumps(dict(claims=["C1"])),rc=1)
        result = json.loads(self.cli(*simple,"--registered",data=json.dumps(dict(claims=["C1"]))))
        self.assertNotIn("citation",result)
        self.assertEqual(result["claims"],out["claims"])

    def test_session_pages(self):
        import runpy
        from pathlib import Path
        project = runpy.run_path(str(Path(__file__).with_name("lookup_session.py")))["projection"]
        sections = dict(support=[1,2],against=[],confirmed_searches=[3,4,5],unconfirmed_searches=[],scan_holds=[])
        item = dict(**sections,counts={k:len(v) for k,v in sections.items()},gaps=["hash_conflict"],
                    next_step="verify_artifact_hash",claim_id="C1",registered={},status="private")
        row = project(item,{"history","documents"},1,0,1)
        self.assertEqual(row["documents"]["support"],[2])
        self.assertIsNone(row["next_documents_offset"])
        self.assertEqual(row["confirmed_searches"],[3])
        self.assertEqual(row["next_history_offset"],1)
        self.assertNotIn("status",row)
        self.assertEqual(row["gaps"],item["gaps"])

    def test_session_review(self):
        review = dict(registered=True,person="P1",event=["I1","BIRT"],claims=dict(offset=0,limit=10))
        requests = [dict(review=review),dict(registered=True,claims=["C1"]*100,fields=["history"],
                    documents_offset=0,history_offset=0,limit=1)]
        out = self.cli("lookup","--session","--catalog",*self.args,
                       data="".join(json.dumps(q)+chr(10) for q in requests))
        ready,first,repeat = map(json.loads,out.splitlines())
        self.assertEqual(first["revision"],ready["revision"])
        self.assertEqual(first["citation"]["tree_sha256"],self.fact()["tree_sha256"])
        self.assertFalse(first["coverage_complete"])
        self.assertEqual(first["claims"][0]["id"],"C1")
        self.assertEqual(repeat["order"],[0]*100)
        self.assertEqual(len(repeat["claims"]),1)
        self.assertIsNone(repeat["claims"][0]["next_documents_offset"])
        self.assertEqual(json.loads(self.cli("lookup","--session","--schema"))["example"],requests[0])
        self.assertNotIn("support",repeat["claims"][0])
        self.assertEqual(first["claims"][0]["gaps"],repeat["claims"][0]["gaps"])
        self.assertIn("confirmed_searches",repeat["claims"][0])

    def test_mixed_session(self):
        requests = [{"person":"P1","detail":True},{"event":["I1","BIRT"],"detail":True},{"claim":"C1","registered":True},
                    {"term":"Demo"},{"person":"P1","logs":True}]
        raw = self.cli("lookup","--session","--catalog",*self.args,
                       data="".join(json.dumps(q)+"\n" for q in requests))
        ready,person,event,claim,search,logs = map(json.loads,raw.splitlines())
        self.assertTrue(ready["ready"])
        self.assertEqual(person,json.loads(self.cli("store","person","P1","--json","--brief")))
        self.assertEqual(event,self.fact())
        expected = json.loads(self.cli("local-first","--claim","C1","--registered","--json","--brief"))
        self.assertEqual(claim,expected)
        self.assertEqual(search["revision"],ready["revision"])
        self.assertEqual(logs["logs"],person["logs"])
        self.assertTrue(logs["details_omitted"])

    def test_session_private_person(self):
        requests = [{"person":"P1"},{"person":"One","logs":True},{"person":"unknown","detail":True}]
        out = self.cli("lookup","--session",data="".join(json.dumps(q)+chr(10) for q in requests))
        _,counts,ambiguous,unknown = map(json.loads,out.splitlines())
        self.assertEqual(counts,json.loads(self.cli("lookup","--person","P1")))
        self.assertNotIn("One",out)
        for missing in (ambiguous,unknown):
            self.assertEqual(missing["status_code"],2)
            self.assertFalse(missing["exact_id"])

    def test_session_rejects_bad_requests(self):
        for line in ('{"claims":["C1"]}','{"claims":["C1"],"registered":1}',
                     '{"claims":["C1"],"registered":true,"fields":["history"],"documents_offset":1}',
                     json.dumps({"registered":True,"claims":["C1"]*101}),'{"registered":true,"claims":[]}',
                     '{"registered":true,"claims":["C1"],"fields":["unknown"]}','{"registered":true,"claims":["C1"],"limit":true}',
                     '{"registered":true,"claims":["C1"],"history_offset":-1}','{"registered":true,"claims":["C1","missing"]}',
                     '{"person":"P1","person":"P2"}','{"claim":"C1","apply":true}',
                     '{"event":["I1","BIRT"]}', '{"person":"P1","term":null,"logs":true}'):
            out = self.cli("lookup","--session",data=line+"\n",rc=1)
            ready,failed = map(json.loads,out.splitlines())
            self.assertTrue(ready["ready"])
            self.assertFalse(failed["ready"])
            self.assertNotIn("P1",out)

    def test_brief_batch(self):
        self.decide(self.identity("queue")["head"])
        full = [self.fact(event=event) for event in ("BIRT","DEAT")]
        args = ("--also","I1","DEAT")
        self.assertEqual(self.fact(*args)["results"],full)
        brief = self.fact(*args,"--brief",profile=True)
        self.assertEqual(len(brief["results"]),2)
        lookup = json.loads(self.cli("lookup","--catalog",*self.args,"--event","I1","BIRT",
                                     "--event","I1","DEAT"))
        self.assertEqual(brief,lookup)
        self.fact(*args*32,rc=1)
        self.assertEqual(self.fact("--brief"),brief["results"][0])
        for item, expected in zip(brief["results"],full):
            self.assertTrue(item["identity_confirmed"])
            for key in ("counts","gaps","candidate_count","revision","next_step",
                        "verified_fact","authorized","coverage_complete"):
                self.assertEqual(item[key],expected[key])
            for key in ("xref","person_id","event","tree_sha256",*expected["counts"]):
                self.assertNotIn(key,item)
        self.assertNotIn("Book 1",json.dumps(brief))
        self.fact("--brief","--also","unknown","BIRT",rc=1)
        self.fact("--brief","--also","I1","invalid",rc=1)

    def test_isolation(self):
        report = self.fact()
        self.assertIsNone(report["person_id"])
        self.assertEqual(report["claims"],[])
        self.assertFalse(report["verified_fact"])
        self.assertEqual(report["next_step"],"review_identity")
        self.assertIn([8,3,"PAGE","Book 1 page 25"],report["events"][0]["fields"])
        self.decide(self.identity("queue")["head"])
        mapped = self.fact(profile=True)
        self.assertEqual(mapped["person_id"],"P1")
        self.assertEqual(mapped["claims"][0]["claim_id"],"C1")
        self.assertEqual(mapped["claims"][0]["scope"],"person_context")
        self.assertEqual(self.fact(),mapped)
        self.tree.write_bytes(self.tree.read_bytes().replace(b"NAME One",b"NAME Other"))
        self.fact(rc=1)
        self.build()
        stale = self.fact()
        self.assertIsNone(stale["person_id"])
        self.assertEqual(stale["claims"],[])

    def test_copy_and_human_hold(self):
        self.decide(self.identity("queue")["head"])
        saved = self.receipt()
        report = self.fact()
        copy = next(row for row in report["copies"] if row.get("receipt")==saved["receipt"])
        self.assertEqual(copy["locator"],"Book 1 p25")
        self.assertEqual(copy["file"],saved["file"])
        self.assertEqual(self.fact(event="DEAT")["copies"],[])
        flag = json.loads(self.cli("scan-review","flag",copy["file"],copy["sha256"],
            "--resource","demo","--locator","Book 1","--range","25",
            "--author","operator","--json",data="Unclear surname"))
        report = self.fact(profile=True)
        self.assertEqual(report["scan_reviews"][0]["key"],flag["key"])
        self.assertEqual(report["next_step"],"human_scan_review")
        self.assertFalse(report["coverage_complete"])
        self.assertFalse(report["verified_fact"])
        brief = self.fact("--brief","--also","I1","BIRT",event="DEAT")["results"]
        self.assertEqual(brief[1]["next_step"],"human_scan_review")
        self.assertEqual(brief[1]["gaps"],report["gaps"])
        (self.work/copy["file"]).write_bytes(b"%PDF-Edited")
        self.fact("--brief","--also","I1","BIRT",event="DEAT",rc=1)
        self.fact(rc=1)

    def test_pagination(self):
        self.tree.write_bytes(self.tree.read_bytes().replace(b"1 BIRT",b"1 BIRT\n2 DATE 1901\n1 BIRT"))
        self.build()
        page = self.fact("--limit","1")
        self.assertEqual(page["counts"]["events"],2)
        self.assertEqual(page["next_offset"],1)
        other = self.fact("--limit","1","--offset","1",profile=True)
        self.assertNotEqual(page["events"][0]["line"],other["events"][0]["line"])
        self.assertIsNone(other["next_offset"])
        self.fact("--limit","0",rc=1)
        self.fact("--offset","-1",rc=1)

    def test_conflicts(self):
        import test_drift
        path = self.work/"registers/search-log.csv"
        path.write_text("search_id,timestamp,target_person_ids,research_goal,result_status,artifact_ids,locator,reviewed\n"
                        "S1,0,P1,birth,not_found,,Book 1,21-30\nS2,0,P2,birth,not_found,,Book 1,21-30\n"
                        "S3,0,P1,birth,not-found,,Book 1,21-30\nS4,0,P1,birth,no_results,,Book 1,21-30\n")
        claims = self.work/"registers/claims-register.csv"
        claims.write_bytes(claims.read_bytes().replace(b"low,A1,",b"low,A1,A1"))
        self.cli(*test_drift.Drift.manifest(self,test_drift.Drift.report(self)))
        self.decide(self.identity("queue")["head"])
        result = self.fact()
        self.assertEqual(result["next_step"],"compare_original_and_counterevidence")
        self.assertEqual([x["result"] for x in result["searches"]],["not_found","not-found","no_results"])
        for key in ("S1","S3","S4"):
            self.assertIn(dict(kind="possible_negative_overlap",scope="locator_only",search=key,
                               page_line=8),result["conflicts"])
        self.assertIn(dict(kind="counterevidence",scope="person_context",claim_id="C1",
                           against=["A1"]),result["conflicts"])
        self.assertFalse(result["coverage_complete"])

    def test_hash_conflict_outside_page(self):
        import test_drift
        path = self.work/"registers/artifact-register.csv"
        header = path.read_bytes().splitlines()[0]
        path.write_bytes(header+b",local_path,sha256\n"
            b"A1,Doc,X,1900,P1,ok,C1,,,\n"
            b"A-0001,Doc,X,1900,P1,ok,C1,,images/copy.jpg,"+b"a"*64+b"\n"
            b"A-0002,Doc,X,1900,P1,ok,C1,,images/record.png,"+b"b"*64+b"\n")
        claims = self.work/"registers/claims-register.csv"
        claims.write_bytes(claims.read_bytes().replace(b"low,A1,",b"low,A-0002,"))
        self.tree.write_bytes(self.tree.read_bytes().replace(b"1 BIRT",b"1 BIRT\n2 NOTE A-0001 A-0002"))
        self.cli(*test_drift.Drift.manifest(self,test_drift.Drift.report(self)))
        self.build()
        self.decide(self.identity("queue")["head"])
        result = self.fact("--limit","1",profile=True)
        self.assertIn("artifact_hash_mismatch",result["gaps"])
        self.assertEqual(result["next_step"],"verify_artifact_hash")
        self.assertEqual(result["claims"][0]["scope"],"person_context")
        self.assertGreater(result["candidate_count"],1)
        self.assertEqual(result["counts"]["hash_mismatches"],2)
        brief = self.fact("--brief","--offset","10","--limit","1")
        self.assertEqual(brief["next_step"],"verify_artifact_hash")
        self.assertEqual(brief["counts"],result["counts"])
        other = self.fact("--limit","1","--offset","1")
        self.assertEqual(other["hash_mismatches"],[["A-0002","images/record.png"]])
        self.assertEqual(other["gaps"],result["gaps"])

    def test_blocked_search_and_source_file(self):
        import test_cards
        self.decide(self.identity("queue")["head"])
        self.event.update(result="blocked",coverage="none",reviewed=None)
        test_cards.Cards.write(self,self.card)
        result = self.fact()
        self.assertIn("no_event_copy_verified",result["gaps"])
        self.assertEqual(result["copies"],[])
        self.assertEqual(result["source_files"][0]["file"],"images/record.png")
        self.assertIn("blocked",[x["result"] for x in result["searches"]])
        self.assertIn("search_coverage_incomplete",result["gaps"])

    def test_direct_media(self):
        self.tree.write_bytes(self.tree.read_bytes().replace(b"1 BIRT",b"1 BIRT\n2 OBJE @M1@"))
        self.build()
        result = self.fact()
        self.assertEqual(result["copies"][0]["file"],"images/record.png")
        self.assertNotIn("no_event_copy_verified",result["gaps"])

    def test_stale_scan_reopens_hold(self):
        image = self.work/"images/record.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\nsynthetic")
        self.build()
        flag = json.loads(self.cli("scan-review","flag","images/record.png",test_identity.digest(image),
            "--resource","demo","--locator","Book 1","--range","25",
            "--author","operator","--json",data="Unclear surname"))
        self.cli("scan-review","resolve",flag["key"],"--version",str(flag["version"]),"--human",
                 "--original-read","--reviewer","reader","--verdict","excluded","--json",data="Other name")
        self.assertNotIn("human_scan_review",self.fact()["gaps"])
        image.write_bytes(image.read_bytes()+b"changed")
        self.build()
        result = self.fact(profile=True)
        self.assertEqual(result["scan_reviews"][0]["status"],"stale")
        self.assertEqual(result["scan_reviews"][0]["scope"],"source_context")
        self.assertEqual(result["next_step"],"human_scan_review")

    def test_receipt_conflicts_with_registered_digest(self):
        import test_drift
        path = self.work/"registers/artifact-register.csv"
        header = path.read_bytes().splitlines()[0]
        path.write_bytes(header+b",sha256\nA1,Doc,X,1900,P1,ok,C1,,\n"
                         b"A-0001,Doc,X,1900,P1,ok,C1,,"+b"a"*64+b"\n")
        claims = self.work/"registers/claims-register.csv"
        claims.write_bytes(claims.read_bytes().replace(b"low,A1,",b"low,A-0001,"))
        self.cli(*test_drift.Drift.manifest(self,test_drift.Drift.report(self)))
        self.build()
        saved = self.receipt()
        unmapped = self.fact()
        self.assertEqual(unmapped["claims"],[])
        self.assertEqual(unmapped["hash_mismatches"],[["A-0001",saved["file"]]])
        self.decide(self.identity("queue")["head"])
        report = self.fact(profile=True)
        self.assertEqual(report["claims"][0]["scope"],"person_context")
        self.assertEqual(report["hash_mismatches"],[["A-0001",saved["file"]]])
        self.assertEqual(report["next_step"],"verify_artifact_hash")
        self.assertIn("artifact_hash_mismatch",report["gaps"])
        path.write_bytes(path.read_bytes().replace(b"a"*64,test_identity.digest(self.work/saved["file"]).encode()))
        self.cli(*test_drift.Drift.manifest(self,test_drift.Drift.report(self)))
        self.build()
        result = self.fact()
        self.assertEqual(result["claims"][0]["scope"],"shared_artifact")
        self.assertEqual(result["hash_mismatches"],[])

    def test_many_candidates_behind_page(self):
        for i in range(499):
            (self.work/"images"/f"scan{i:03d}.txt").write_bytes(b"I1\n")
        self.build()
        first = self.fact("--limit","1")
        self.assertEqual(first["candidate_count"],499)
        self.assertEqual(first,self.fact("--limit","1",profile=True))
        (self.work/"images"/"scan498.txt").write_bytes(b"I2\n")
        self.fact("--limit","1",rc=1)


class SiblingChecks(unittest.TestCase):
    def setUp(self):
        import importlib.util
        import os
        from pathlib import Path
        import tempfile
        self.addCleanup(os.umask,os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        spec = importlib.util.spec_from_file_location("research",Path(__file__).with_name("research.py"))
        self.r = importlib.util.module_from_spec(spec)
        self.r.WORKSPACE = root
        spec.loader.exec_module(self.r)
        self.folder = root/"images"
        self.folder.mkdir()
        self.paths = [f"images/{i}.txt" for i in range(10)]
        for key in self.paths:
            (root/key).write_bytes(key.encode())

    def test_batch_checks_each_name_twice(self):
        import os
        from unittest.mock import patch
        expected = {key:self.r.sha(self.r.read(key,exact=True)) for key in self.paths}
        with patch.object(os,"listdir",wraps=os.listdir) as listed:
            self.assertEqual(self.r.verified_digests(self.paths),expected)
            self.assertEqual(listed.call_count,2*len(self.paths) if os.name=="nt" else 4)

    def test_replaced_after_read(self):
        import os
        from unittest.mock import patch
        if os.name=="nt":
            self.assertEqual(len(self.r.verified_digests(self.paths)),len(self.paths))
            os.link(self.r.ROOT/self.paths[-1],self.r.ROOT/"other")
            with self.assertRaises(ValueError):
                self.r.verified_digests(self.paths)
            return
        def swapped(data):
            if data==self.paths[1].encode():
                other = self.r.ROOT/"other"
                other.write_bytes(b"edited")
                other.replace(self.r.ROOT/self.paths[0])
            return digest(data)
        digest = self.r.sha
        with patch.object(self.r,"sha",swapped), self.assertRaises(ValueError):
            self.r.verified_digests(self.paths)

    def test_replaced_folder_after_read(self):
        import os
        from unittest.mock import patch
        if os.name=="nt":
            self.folder.rename(self.r.ROOT/"other")
            (self.r.ROOT/"other").rename(self.r.ROOT/"IMAGES")
            with self.assertRaises(ValueError):
                self.r.verified_digests(self.paths)
            return
        def swapped(data):
            if data==self.paths[-1].encode():
                self.folder.rename(self.r.ROOT/"old")
                self.folder.mkdir()
            return digest(data)
        digest = self.r.sha
        with patch.object(self.r,"sha",swapped), self.assertRaises(ValueError):
            self.r.verified_digests(self.paths)


class EventScope(unittest.TestCase):
    def test_batch_refuses_late_change(self):
        self.check_late_change(True)

    def test_single_refuses_late_change(self):
        self.check_late_change(False)

    def check_late_change(self, batch):
        import argparse
        import fact
        from unittest.mock import Mock, patch
        args = argparse.Namespace(also=[("I1","DEAT")] if batch else [],brief=True)
        rows = [dict(xref="I1",event=tag,next_offset=None,candidates=[],candidate_count=0)
                for tag in ("BIRT","DEAT")]
        catalog = dict(tree="tree.ged",sha256="digest")
        app,r,db = Mock(),Mock(),Mock()
        r.sha.return_value = "digest"
        r.verify_snapshot.return_value = ({},set())
        r.review = {"scan_rows":lambda db,legacy: []}
        api = app.load.return_value
        api.live_states.return_value = {}
        previous = {"results":rows} if batch else rows[0]
        changed = ({"results":[rows[0],dict(rows[1],other_captures=1)]} if batch
                   else dict(rows[0],other_captures=1))
        api.find.side_effect = [(previous,catalog),(changed,catalog)]
        with patch.object(fact,"direct_files",return_value=set()), patch.object(fact,"event_report") as report:
            with self.assertRaisesRegex(ValueError,"changed batch dependencies"):
                fact.locked(args,r,app,db)
        self.assertEqual(report.call_count,2 if batch else 1)
        r.verify_snapshot.assert_called_once_with(db,True)
        self.assertEqual(api.find.call_count,2)

    def test_unrelated_mismatch(self):
        import runpy
        from pathlib import Path
        api = runpy.run_path(str(Path(__file__).with_name("fact.py")))
        sections,gaps = {},set()
        found = dict(hash_matches=[],hash_warnings={},hash_mismatches=[["A2","copy.jpg"]])
        api["reviewed_artifacts"](found,None,{"A1"},sections,gaps)
        self.assertFalse(sections["hash_mismatches"])
        self.assertFalse(gaps)
