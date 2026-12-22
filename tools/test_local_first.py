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
        for answer in (full,brief,batch,visit,investigation):
            self.assertEqual(answer["next_step"],"human_scan_review")
            self.assertEqual(answer["status_code"],2)
