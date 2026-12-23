"""Synthetic local evidence, membership, hash and search-link checks."""
from hashlib import sha256
import json
import unittest

import test_review


class LocalFirst(unittest.TestCase):
    setUp = test_review.Review.setUp
    cli = test_review.Review.cli
    report = test_review.Review.report
    manifest = test_review.Review.manifest
    copy = test_review.Review.copy
    write = test_review.Review.write

    def lookup(self,*args,profile=False,rc=0):
        raw = self.cli("local-first",*args,"--json",profile=profile,rc=rc)
        if not rc:
            return json.loads(raw)

    def test_spelling_is_not_exact_coverage(self):
        import search_review
        old = dict(self.event,query="Пётр Иванов")
        result = search_review.compare(dict(old,query="Петр Иванов"),old)
        self.assertEqual(result,("repeat_not_found","normalized_query_not_exact_coverage",[]))

    def test_investigate_claim(self):
        self.write(self.card)
        plan = {k:self.event[k] for k in ("people","resource","locator","query","variants","period","range")}
        def ask(rc=0,profile=False,**kw):
            return json.loads(self.cli("investigate","--registered",rc=rc,profile=profile,
                                       data=json.dumps(dict(claim="C1",**kw))))
        first = ask(limit=1)
        self.assertEqual(first["subjects"],["P1"])
        self.assertEqual(ask(offset=first["next_offset"],limit=1)["subjects"],["P2"])
        self.assertEqual(first["repeat_decision"],"not_checked")
        self.assertEqual(first["claim"]["text"],"Test")
        self.assertEqual(first["support"][0]["locator"],"X")
        self.assertEqual(first["unconfirmed_searches"][0]["coverage"],"unknown")
        self.assertFalse(first["coverage_complete"] or first["authorized"] or first["kinship_verified"])
        same = ask(10,True,check_search=plan)
        self.assertEqual(same["repeat_decision"],"repeat_not_found")
        self.assertEqual(same["confirmed_searches"][0]["id"],self.event["id"])
        self.assertEqual(same["next_step"],"review_search_plan")
        for bad in (dict(check_search=dict(plan,people=["P9"])),dict(check_search={}),
                    dict(limit=True),dict(offset=-1),dict(write=True)):
            self.assertNotIn("claim",ask(1,**bad))
        self.cli("investigate",data='{"claim":"C1"}',rc=1)

    def test_investigate_prioritizes_plan_scans(self):
        self.write(self.card)
        plan = {k:self.event[k] for k in ("people","resource","locator","query","variants","period","range")}
        def flag(name,resource,span):
            body = b"\x89PNG\r\n\x1a\n"+name.encode()
            (self.work/name).write_bytes(body)
            self.cli("scan-review","flag",name,sha256(body).hexdigest(),"--resource",resource,
                     "--locator","Volume 1","--range",span,"--author","writer","--json",data="unclear")
        def ask(code,**kw):
            return json.loads(self.cli("investigate","--registered",rc=code,
                              data=json.dumps(dict(claim="C1",check_search=dict(plan,range="5-6"),**kw))))
        flag("other.png","other","5")
        self.assertEqual(ask(11)["scan_queue"],[])
        flag("context.png","demo","11")
        flag("question.png","demo","5")
        result = ask(2)
        self.assertEqual(result["next_step"],"human_scan_review")
        self.assertEqual(result["repeat_decision"],"unavailable")
        self.assertEqual([(row["scope"],row["range"]) for row in result["scan_queue"]],
                         [("plan","5"),("subject_search","11")])
        self.assertEqual(result["confirmed_searches"][0]["coverage"],"unknown")
        self.assertIsNone(result["check_search"]["ranges"])
        first = ask(2,limit=1)
        self.assertEqual(first["counts"]["scan_queue"],2)
        last = ask(2,limit=1,offset=first["next_offset"])
        self.assertIsNone(last["next_offset"])
        self.assertEqual(first["scan_queue"]+last["scan_queue"],result["scan_queue"])

    def test_batch_checks_pins_after_composition(self):
        from pathlib import Path
        import runpy
        from types import SimpleNamespace
        verified = runpy.run_path(str(Path(__file__).with_name("local_first.py")))["verified_claims"]
        pin = self.work/"registered.pdf"
        pin.write_bytes(b"first")
        snapshot = SimpleNamespace(rows={"artifacts":{"A1":{"line":2,"fields":{}}}},
            claim=lambda *args,**kwargs:dict(state="present",support=["A1"],against=[]))
        evidence = SimpleNamespace(Snapshot=lambda *args:snapshot)
        app = SimpleNamespace(load=lambda *args:evidence)
        r = SimpleNamespace(ROOT=self.work,revision=lambda db:1,case_format={},boundary={})
        def inventory(r,app,pins):
            self.assertEqual(pins,[(2,{})])
            return dict(documents={},registered={"registered.pdf":sha256(pin.read_bytes()).hexdigest()},
                        redacted=0,foreign_cases=0)
        verified.__globals__.update(inventory_snapshot=inventory,claim_index=lambda *a,**kw:None,
                                    report=lambda *a,**kw:{})
        params = SimpleNamespace(registered=True,claims=["C1"],limit=1)
        with self.assertRaisesRegex(ValueError,"inventory changed"):
            verified(params,r,app,SimpleNamespace(execute=lambda sql:[]),set(),project=dict,
                     finish=lambda rows:pin.write_bytes(b"second"))

    def test_prefer_cited_match_preserve_fallback(self):
        from pathlib import Path
        import runpy
        from types import SimpleNamespace
        tools = Path(__file__).parent
        select = runpy.run_path(str(tools/"local_first.py"))["select_claim"]
        evidence = SimpleNamespace(**runpy.run_path(str(tools/"evidence.py")))
        claims = {"C1":{"fields":{"artifact_ids":"A1"}},
                  "C2":{"fields":{"artifact_ids":"A2"}}}
        sources = {"A1":{"fields":{}},"A2":{"fields":{"archival_reference":"Book 1 p25"}}}
        snapshot = SimpleNamespace(rows={"claims":claims,"artifacts":sources})
        def lookup(aid):
            return {"hash_state":"match"}
        self.assertEqual(select(snapshot,evidence,lookup),"C2")
        sources["A2"]["fields"]["archival_reference"] = " "
        self.assertEqual(select(snapshot,evidence,lookup),"C1")

    def test_links_and_limits(self):
        self.write(self.card)
        result = self.lookup("--claim","C1","--limit","1")
        self.assertEqual(result["counts"]["subjects"],2)
        self.assertEqual(result["next_offset"],1)
        self.assertEqual(result["confirmed_searches"][0]["people"],["P1"])
        self.assertEqual(result["unconfirmed_searches"][0]["id"],"S1")
        self.assertEqual(result["unconfirmed_searches"][0]["coverage"],"unknown")
        self.assertFalse(result["coverage_complete"])
        self.assertFalse(result["authorized"])
        self.assertFalse(result["kinship_verified"])
        self.assertEqual(self.lookup("--with-document")["state"],"no_hash_matched_claim")
        page = self.lookup("--claim","C1","--limit","1","--offset","1",profile=True)
        self.assertEqual(page["subjects"],["P2"])
        self.assertIsNone(page["next_offset"])
        self.lookup("--claim","C1","--limit","0",rc=1)
        self.lookup("--claim","missing",rc=1)
        self.lookup("--claim","C1","--with-document",rc=2)

    def test_hash_and_drift(self):
        data = b"fictional note"
        digest = sha256(data).hexdigest()
        outside = self.home/"outside.md"
        outside.write_bytes(b"unmanaged")
        reg = self.home/"source"
        (reg/"sources").mkdir()
        (reg/"sources/note.md").write_bytes(data)
        (reg/"artifact-register.csv").write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,local_path,sha256,independence_group\n"
            f"A1,Doc,X,1900,P1,ok,../outside.md,{digest},G1\n"
            f"A2,Copy,X,1900,P1,ok,sources/note.md,{digest},G1\n"
            f"A3,Other,Y,1900,P2,ok,sources/note.md,{'0'*64},G2\n")
        claims = reg/"claims-register.csv"
        claims.write_bytes(claims.read_bytes().replace(b"low,A1,",b"low,A1;A2,A3"))
        log = reg/"search-log.csv"
        log.write_bytes(log.read_bytes().replace(b"P1,Demo,negative,",b",Demo,negative,A1"))
        self.work = self.home/"new"
        self.profile.write_text(json.dumps({"workspace":str(self.work)}))
        inspected = json.loads(self.cli("case","inspect",reg,"--json"))
        self.cli("case","import",reg,inspected["sha256"])
        path = self.work/"sources/note.md"
        result = self.lookup("--with-document",profile=True)
        self.assertEqual(result,self.lookup("--claim","C1"))
        self.assertEqual(result["declared_support_groups"],1)
        self.assertFalse(result["independence_verified"])
        self.assertEqual(result["support"][0]["example_match"],"sources/note.md")
        self.assertEqual(result["support"][0]["named_files"],[])
        self.assertEqual(result["against"][0]["hash_state"],"conflict")
        self.assertEqual(result["next_step"],"verify_artifact_hash")
        self.assertEqual(result["unconfirmed_searches"][0]["shared_artifacts"],["A1"])
        self.assertEqual(result["unconfirmed_searches"][0]["people"],[])
        checked = self.lookup("--claim","C1","--registered",profile=True)
        pins = checked["registered"]
        self.assertEqual((pins["primary_verified"],pins["primary_changed"],pins["primary_unavailable"]),(1,1,1))
        self.assertEqual(checked["support"][0]["registered"]["primary"],"unavailable")
        self.assertNotIn("file",checked["support"][0]["registered"])
        self.assertEqual(checked["support"][1]["registered"]["primary"],"verified")
        self.assertEqual(checked["against"][0]["registered"]["primary"],"changed")
        self.assertIn("registered_changed",checked["gaps"])
        self.assertFalse(checked["kinship_verified"])
        path.write_bytes(b"changed")
        self.lookup("--claim","C1",rc=1)

    def test_isolation_and_review(self):
        import shutil
        body = b"\x89PNG\r\n\x1a\nsynthetic only"
        digest = sha256(body).hexdigest()
        source = self.home/"source"
        (source/"artifact-register.csv").write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,sha256\n"
            f"A1,Doc,X,1900,P1,ok,{digest}\n")
        self.work = self.home/"fresh"
        inspected = json.loads(self.cli("case","inspect",source,"--json"))
        self.cli("case","import",source,inspected["sha256"])
        other = self.work/"other"
        shutil.copytree(source,other/"registers")
        (other/"secret.jpg").write_bytes(body)
        (self.work/"token=fictional.jpg").write_bytes(body)
        result = self.lookup("--with-document")
        self.assertEqual(result["state"],"no_hash_matched_claim")
        self.assertEqual(result["inventory_count"],0)
        self.assertGreater(result["redacted"],0)
        (self.work/"page.png").write_bytes(body)
        self.cli("scan-review","flag","page.png",digest,"--resource","demo",
                 "--locator","Volume 1","--range","11","--author","writer","--json",data="unclear")
        result = self.lookup("--with-document")
        self.assertEqual(result["next_step"],"human_scan_review")
        self.assertEqual(result["scan_holds"][0]["status"],"pending")
        lines = "".join(json.dumps(dict(claim=result["claim_id"],detail=d))+chr(10) for d in (True,False))
        lines += json.dumps(dict(claims=[result["claim_id"]],registered=True,fields=["text"]))+chr(10)
        out = self.cli("lookup","--session",data=lines)
        ready,full,brief,batch = map(json.loads,out.splitlines())
        self.assertTrue(ready["ready"])
        visit = json.loads(self.cli("lookup","--session","--visit","--registered",rc=2,
                           data=json.dumps(dict(claims=[result["claim_id"]]))))
        investigation = json.loads(self.cli("investigate","--registered",rc=2,
                                   data=json.dumps(dict(scope="inventory"))))
        self.assertTrue(investigation["human_review_pending"])
        question = json.loads(self.cli("investigate","--registered",rc=2,
                               data=json.dumps(dict(claim=result["claim_id"]))))
        self.assertEqual(question["scan_queue"][0]["scope"],"document")
        for answer in (full,brief,batch,visit,investigation):
            self.assertEqual(answer["next_step"],"human_scan_review")
            self.assertEqual(answer["status_code"],2)
        card, = question["scan_queue"]
        self.cli("scan-review","resolve",card["key"],"--version",str(card["version"]),
                 "--reviewer","reader","--human","--original-read","--verdict","possible","--json",
                 data="Possible reading")
        self.assertEqual(self.lookup("--with-document")["scan_holds"],[])
        possible = json.loads(self.cli("investigate","--registered",rc=2,
                               data=json.dumps(dict(claim=result["claim_id"]))))
        self.assertEqual(possible["scan_queue"][0]["status"],"possible")
        self.assertIn("possible_reading_needs_verification",possible["gaps"])
