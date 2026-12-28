"""Questions can wait for an actual claim. No lead becomes a search."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

import test_search_once
import test_drift
import place_cards


class Questions(unittest.TestCase):
    setUp=test_search_once.SearchOnce.setUp
    cli=test_search_once.SearchOnce.cli
    copy=test_search_once.SearchOnce.copy
    report=test_search_once.SearchOnce.report
    manifest=test_search_once.SearchOnce.manifest

    def request_data(self,kind="person",name="P1"):
        return dict(kind=kind,subject=name,plan=dict(people=[name] if kind=="person" else [],
             query="Question",resource="demo",period="1900",locator="9",range="1-20",
             variants=[],fonds="1",inventory="2",filters="birth",resource_version="edition"))

    def invoke(self,*args,body=None,write=False,rc=0,profile=False):
        cmd=["research","questions","--json",*args]
        if write:
            cmd+=["--revision",str(self.rev),"--author","writer"]
        return json.loads(self.cli(*cmd,profile=profile,rc=rc,data=json.dumps(body) if body else ""))

    def apply(self,*args,body=None):
        planned=self.invoke(*args,body=body,write=True)
        self.assertFalse(planned["written"])
        self.assertFalse(planned["network_authorized"])
        result=self.invoke(*args,"--apply",planned["plan_sha256"],body=body,write=True,profile=True)
        self.assertTrue(result["written"])
        self.assertEqual(result["revision"],self.rev+1)
        self.rev=result["revision"]
        return result

    def test_person_question_stays_pending_until_explicit_claim_link(self):
        obj=self.request_data()
        task=self.apply("--ask",body=obj)
        key=task["question_id"]
        self.assertEqual(task["status"],"pending")
        self.assertFalse(task["novelty_confirmed"])
        self.assertNotIn("prepare_argv",task)
        self.assertEqual(self.invoke("--show",key)["question"],obj)
        self.assertEqual(self.invoke("--brief")["counts"]["pending"],1)
        same=self.invoke("--ask",body=obj,write=True)
        self.assertFalse(same["written"])
        self.assertIsNone(same["plan_sha256"])
        self.assertEqual(same["question_id"],key)
        self.invoke("--link",key,"--claim","invented",write=True,rc=2)
        self.invoke("--link",key,"--claim","C1","--person","P2",write=True,rc=2)
        linked=self.apply("--link",key,"--claim","C1")
        self.assertEqual(linked["status"],"linked")
        current=self.invoke("--show",key,profile=True)
        self.assertEqual(current["next_action"],"prepare_linked_search")
        self.assertFalse(current["network_authorized"])
        pre=json.loads(self.cli(*current["prepare_argv"],data=json.dumps(current["search_plan"])))
        self.assertEqual(pre["revision"],self.rev)
        self.assertFalse(pre["network_authorized"])
        log=json.loads(self.cli("store","summary","--json"))
        self.assertEqual((log["events"],log["verified_ranges"]),(0,0))
        self.assertEqual(self.invoke("--brief")["counts"]["linked"],1)
        original=self.work/"registers/claims-register.csv"
        original.write_bytes(original.read_bytes().replace(b"Test",b"Revised"))
        self.cli(*self.manifest(self.report()))
        stale=self.invoke("--show",key)
        self.assertEqual(stale["status"],"stale")
        self.assertNotIn("prepare_argv",stale)
        self.assertEqual(self.invoke("--brief")["counts"]["stale"],1)

    def test_place_and_fonds_need_real_evidence(self):
        example=json.loads((test_drift.CODE/"examples/place-card.json").read_bytes())
        src=self.work/"sources"
        src.mkdir(exist_ok=True)
        (src/"directory.md").write_bytes((test_drift.CODE/"examples/place-source.md").read_bytes())
        (src/("place-"+example["id"]+".md")).write_bytes(place_cards.render(example))
        self.cli(*self.manifest(self.report()))
        self.rev=self.report()["revision"]
        place=self.apply("--ask",body=self.request_data("place",example["label"]))
        book=self.apply("--ask",body=self.request_data("fonds","1"))
        self.assertEqual(place["place_matches"],1)
        self.assertEqual(place["repeat_check"]["numeric_coverage"],None)
        for task in (place,book):
            failed=self.invoke("--link",task["question_id"],"--claim","C1","--person","P1",write=True,rc=2)
            self.assertEqual(failed["error"],"no_claim_basis")
        loc=self.work/"registers/artifact-register.csv"
        header,row=loc.read_text().splitlines()
        loc.write_text(header+",place_as_written,repository_or_archive\n"+
                       row.replace("Doc,X,","Doc,ф.1 оп.2 д.9,")+","+example["label"]+",demo\n")
        self.cli(*self.manifest(self.report()))
        self.rev=self.report()["revision"]
        for task in (place,book):
            args=("--link",task["question_id"],"--claim","C1")
            self.invoke(*args,write=True,rc=2)
            preview=self.invoke(*args,"--person","P1",write=True)["proposed_link"]
            self.assertEqual(preview["claim"],"C1")
            self.assertEqual(preview["people"],["P1"])
            self.assertEqual(preview["sources"][0]["artifact_id"],"A1")
            self.assertEqual(preview["sources"][0]["side"],"support")
            self.assertTrue(preview["sources"][0]["value"])
            self.assertEqual(len(preview["dependencies_sha256"]),64)
            linked=self.apply(*args,"--person","P1")
            self.assertEqual(linked["search_plan"]["people"],["P1"])
            self.assertFalse(linked["novelty_confirmed"] or linked["network_authorized"])
        self.assertEqual(self.invoke("--brief")["counts"]["linked"],2)

    def test_tokens_in_prose_or_wrong_archive_do_not_create_a_link(self):
        cases=[self.request_data("place","Озёрное"),self.request_data("fonds","1")]
        keys=[self.apply("--ask",body=obj)["question_id"] for obj in cases]
        f=self.work/"registers/artifact-register.csv"
        header,row=f.read_text().splitlines()
        row=row.replace("Doc,X,","Новое Озёрное,ф.1 оп.2 д.9,")
        claims=self.work/"registers/claims-register.csv"
        claims.write_text(claims.read_text().replace("Test","Это не Озёрное"))
        for people,loc,repository in (("P1;P2","Новое Озёрное","other"),("P2","Озёрное","demo")):
            f.write_text(header+",place_as_written,repository_or_archive\n"+
                         row.replace("P1;P2",people)+","+loc+","+repository+"\n")
            self.cli(*self.manifest(self.report()))
            self.rev=self.report()["revision"]
            for key in keys:
                stop=self.invoke("--link",key,"--claim","C1","--person","P1",write=True,rc=2)
                self.assertEqual(stop["error"],"no_claim_basis")
        self.assertEqual(self.invoke("--brief")["counts"]["pending"],2)

    def test_contrary_record_is_labeled_before_linking(self):
        task=self.apply("--ask",body=self.request_data("place","Озёрное"))
        f=self.work/"registers/artifact-register.csv"
        header,row=f.read_text().splitlines()
        f.write_text(header+",record_place\n"+row+",Озёрное\n")
        claims=self.work/"registers/claims-register.csv"
        claims.write_text(claims.read_text().replace(",low,A1,",",low,,A1"))
        self.cli(*self.manifest(self.report()))
        self.rev=self.report()["revision"]
        preview=self.invoke("--link",task["question_id"],"--claim","C1","--person","P1",write=True)
        self.assertEqual(preview["proposed_link"]["sources"][0]["side"],"against")
        self.assertFalse(preview["written"] or preview["coverage_inferred"])

    def test_question_guards_and_no_fake_coverage(self):
        q=self.request_data()
        plan=self.invoke("--ask",body=q,write=True)
        bad=deepcopy(q)
        bad["plan"]["query"]="other question"
        fail=self.invoke("--ask","--apply",plan["plan_sha256"],body=bad,write=True,rc=2)
        self.assertNotIn("other question",str(fail))
        self.assertEqual(self.report()["revision"],self.rev)
        for obj in (self.request_data("person","UNKNOWN"),self.request_data("fonds","21"),
                    dict(q,kind="bad"),dict(q,extra=1)):
            self.invoke("--ask",body=obj,write=True,rc=2)
        card=json.loads((test_drift.CODE/"examples/card.json").read_bytes())
        self.cli("store","record","--author","writer",data=json.dumps(dict(card,id=plan["question_id"])),rc=1)
        self.assertEqual(self.report()["revision"],self.rev)
        self.assertEqual(self.invoke()["questions"],[])
        self.assertFalse(self.invoke()["network_authorized"])
        self.invoke("--apply",plan["plan_sha256"],rc=2)
