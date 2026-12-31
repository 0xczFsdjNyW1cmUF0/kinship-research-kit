"""Independent fictional readers and one checked writer. No network or personal data."""
from contextlib import redirect_stdout,redirect_stderr
from copy import deepcopy
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import runpy
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import test_project_flow
import test_search_once
import test_drift
import research_session


class Sessions(unittest.TestCase):
    setUp=test_search_once.SearchOnce.setUp
    cli=test_search_once.SearchOnce.cli
    copy=test_search_once.SearchOnce.copy
    report=test_search_once.SearchOnce.report
    manifest=test_search_once.SearchOnce.manifest
    page_fixture=test_project_flow.Recording.page_fixture

    def request_for(self,i,**edits):
        event=dict(self.event,id=f"event-new-{i}",fonds="1",inventory="2",filters="birth",
                   resource_version="first",locator="Volume 2",query=f"Question {i}")
        event.update(edits)
        card=dict(self.card,id=f"sample-new-{i}",searches=[event])
        keys="people resource locator query variants period range fonds inventory filters resource_version"
        plan={k:event[k] for k in keys.split()}
        return dict(reader=f"user-{i}",claim="C1",registered=True,plan=plan),dict(self.request,card=card)

    def prepare(self,requests,*args,rc=0,profile=False):
        return json.loads(self.cli("research","prepare","--session","--registered","--json",*args,
                                   rc=rc,profile=profile,data=json.dumps(dict(schema=1,requests=requests))))

    def packets(self,pairs,dest="readers",rc=0):
        out=self.home/dest
        result=self.prepare([v for v,_ in pairs],"--into",out,rc=rc,profile=True)
        self.assertNotIn("packet",result)
        self.assertEqual(len(result["deliveries"]),len(pairs),result)
        values=[]
        for i,rec in enumerate(result["deliveries"]):
            self.assertEqual(rec["file"],f"reader-{i+1:04d}.json")
            raw=(out/rec["file"]).read_bytes()
            self.assertEqual(rec["sha256"],sha256(raw).hexdigest())
            payload=json.loads(raw)
            self.assertEqual(payload["reader"],pairs[i][0]["reader"])
            self.assertFalse(payload["network_authorized"])
            values.append(payload)
        return values

    def items(self,pairs,dest="readers",rc=0):
        packets=self.packets(pairs,dest,rc)
        records=[]
        for (request,row),data in zip(pairs,packets,strict=True):
            records.append(dict(reader=request["reader"],claim=request["claim"],registered=request["registered"],
                review_sha256=data["review_sha256"],packet_sha256=sha256(research_session.encode(data)).hexdigest(),
                seen=[p["page_sha256"] for p in data["pages"]],request=row))
        return records

    def record(self,items,*args,rc=0,rev=None,profile=False):
        cmd=["research","record","--batch","--registered","--revision",str(self.rev if rev is None else rev),
             "--author","writer","--json",*args]
        return json.loads(self.cli(*cmd,rc=rc,profile=profile,data=json.dumps(dict(schema=1,items=items))))

    def plans(self,plans,rc=0,profile=False):
        body=[dict(id=f"Q{i}",claim="C1",plan=plan) for i,plan in enumerate(plans,1)]
        return json.loads(self.cli("research","prepare","--plans-stdin","--json",
                                   data=json.dumps(body),rc=rc,profile=profile))

    def test_compact_plan_union_matches_documented_example_without_receipts(self):
        first=self.request_for(1,range="1-9",reviewed="1-9")
        last=self.request_for(2,query="Question 1",range="11-20",reviewed="11-20")
        items=self.items([first,last],"first")
        candidate=self.record(items)
        done=self.record(items,"--apply",candidate["plan_sha256"])
        plan=self.request_for(1)[0]["plan"]
        response=self.plans([plan,dict(plan,resource_version="other"),dict(plan,range="8-11")],profile=True,rc=2)
        self.assertEqual(response["revision"],done["revision"])
        self.assertTrue(response["details_omitted"])
        self.assertFalse(response["network_authorized"] or response["novelty_confirmed"] or response["written"])
        for field in ("page_sha256","review_sha256","packet_sha256","Question 1"):
            self.assertNotIn(field,json.dumps(response))
        main,edition,part=response["plans"]
        self.assertEqual((main["status"],main["gaps"],main["id"]),("open",[[10,10]],"Q1"))
        self.assertEqual(main["event_ids"],["event-new-1","event-new-2"])
        self.assertTrue(main["assignment_overlap"])
        self.assertEqual((edition["gaps"],edition["event_ids"]),([[1,20]],[]))
        self.assertEqual(part["gaps"],[[10,10]])
        duplicate=self.plans([dict(plan,range="2-5")],rc=2)["plans"][0]
        self.assertEqual((duplicate["status"],duplicate["gaps"],duplicate["event_ids"]),
                         ("repeat",[],["event-new-1"]))
        self.assertEqual(self.report()["revision"],done["revision"])

    def test_compact_folio_units_holds_and_no_unknown_scope_credit(self):
        pair=self.request_for(1,range="1r-2r",reviewed="1r-2r")
        items=self.items([pair])
        step=self.record(items)
        self.rev=self.record(items,"--apply",step["plan_sha256"])["revision"]
        original=pair[0]["plan"]
        plan=dict(original,range="1r-3r")
        query=self.plans([plan],rc=2)["plans"][0]
        self.assertEqual((query["status"],query["gaps"]),("open",[["2v","3r"]]))
        unknown=dict(plan)
        del unknown["inventory"]
        summary=self.plans([unknown],rc=2)["plans"][0]
        self.assertIsNone(summary["gaps"])
        self.assertEqual(summary["status"],"review")
        hold=self.request_for(2,coverage="none",reviewed=None,result="blocked")
        hold[1]["blocker"]="Access denied"
        attempt=self.items([hold],"blocked")
        self.record(attempt,"--apply",self.record(attempt)["plan_sha256"])
        blocked=self.plans([plan],rc=2)["plans"][0]
        self.assertEqual((blocked["status"],blocked["event_ids"]),("hold",["event-new-2"]))
        self.assertEqual(blocked["gaps"],[["1r","3r"]])

    def test_assignment_modes_are_discoverable_and_isolated(self):
        help_text=self.cli("research","prepare","--help")
        self.assertIn("--plans-stdin",help_text)
        self.assertIn("--session",help_text)
        self.assertIn("--batch",self.cli("research","record","--help"))
        req=self.request_for(1)[0]
        for obj in ([req],dict(schema=1,requests=[req]),[dict(id="Q1",claim="C1",plan=req["plan"],registered=True)]):
            problem=json.loads(self.cli("research","prepare","--plans-stdin","--json",data=json.dumps(obj),rc=2))
            self.assertNotIn("plans",problem)
            self.assertNotIn("packet",problem)

    def test_find_the_list_command_from_top_level_help_without_scanning(self):
        import subprocess
        for suffix in (["--help"],["research","--help"],["research","prepare","--help"],
                       ["research","prepare","--plans-stdin","--help"]):
            reply=subprocess.run([sys.executable,"-IB","-X","utf8",test_drift.CODE/"toolkit.py",*suffix],
                                 cwd=self.home,capture_output=True)
            self.assertEqual(reply.returncode,0,reply.stderr)
            self.assertIn(b"--plans-stdin",reply.stdout)
        api=runpy.run_path(str(test_drift.CODE/"toolkit.py"))
        with patch.object(sys,"argv",["toolkit.py","--profile",str(self.profile),"research","--help"]), \
                patch.dict(api["boundary"],workspace=lambda *args:self.fail("help scanned workspace")), \
                redirect_stdout(io.StringIO()) as out,self.assertRaises(SystemExit) as done:
            api["main"]()
        self.assertEqual(done.exception.code,0)
        self.assertIn("plans.json",out.getvalue())

    def test_receipts_are_ordered_complete_and_scoped(self):
        self.page_fixture()
        self.rev=self.report()["revision"]
        pairs=[self.request_for(i) for i in [1,2]]
        items=self.items(pairs)
        self.assertEqual([len(x["seen"]) for x in items],[3,3])
        self.assertNotEqual(items[0]["seen"][0],items[1]["seen"][0])
        for pins in (items[0]["seen"][1:],items[0]["seen"][::-1],items[1]["seen"],
                     [*items[0]["seen"][:2],items[0]["seen"][0]]):
            bad=[dict(items[0],seen=pins),items[1]]
            self.assertEqual(self.record(bad,rc=2)["error"],"packet_changed")
        for bad in (items[:1],items[::-1],[dict(items[0],registered=False),items[1]]):
            self.assertEqual(self.record(bad,rc=2)["error"],"packet_changed")
        self.assertEqual(self.report()["revision"],self.rev)

    def test_batch_is_single_commit_with_verifiable_search_rows(self):
        pairs=[self.request_for(1,range="1-5",reviewed="1-5"),self.request_for(2)]
        items=self.items(pairs)
        before=self.path.read_bytes()
        plan=self.record(items)
        self.assertEqual(len(plan["receipts"]),2)
        self.assertFalse(plan["written"])
        self.assertEqual(self.report()["revision"],self.rev)
        self.record(items,"--apply","f"*64,rc=2)
        self.assertEqual(self.report()["revision"],self.rev)
        final=self.record(items,"--apply",plan["plan_sha256"],profile=True)
        self.assertEqual((final["revision"],final["recorded"]),(self.rev+4,2))
        self.assertTrue(final["written"])
        self.assertFalse(final["live_verified"])
        for i,(before_row,row) in enumerate(zip(plan["receipts"],final["receipts"],strict=True)):
            self.assertEqual({k:row[k] for k in before_row},before_row)
            self.assertEqual((row["card_version"],row["receipt_version"]),(self.rev+i*2+1,self.rev+i*2+2))
            self.assertEqual(row["request_sha256"],sha256(research_session.encode(items[i]["request"])).hexdigest())
        self.cli("store","verify","--live")
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(self.record(items,"--apply",plan["plan_sha256"],rc=2)["error"],"revision_changed")
        export=self.home/"export"
        shown=json.loads(self.cli("search-once","--json","--revision",str(final["revision"]),"--export",export))
        self.assertEqual(shown["sha256"],final["export_sha256"])
        self.assertEqual(shown["added"],2)
        old=self.prepare([pairs[0][0]],rc=2)["packet"]
        self.assertTrue(old["repeat_reason_required"])
        self.assertEqual(old["repeat_check"]["decision"],"repeat_not_found")
        larger=self.request_for(1,range="1-20")[0]
        gaps=self.prepare([larger],rc=2)["packet"]["repeat_check"]["numeric_coverage"]
        self.assertEqual(gaps,{"reviewed":[[1,5]],"gaps":[[6,20]]})
        self.assertEqual(json.loads(self.cli("store","summary","--json"))["verified_ranges"],2)

    def test_single_page_still_needs_receipt_and_fresh_input(self):
        items=self.items([self.request_for(1)])
        self.assertEqual(len(items[0]["seen"]),1)
        plan=self.record(items)
        for key,value in (("seen",[]),("review_sha256","f"*64),("packet_sha256","e"*64)):
            altered=[dict(items[0],**{key:value})]
            self.record(altered,rc=2)
        changed=deepcopy(items)
        changed[0]["request"]["card"]["searches"][0]["locator"]="not reviewed"
        self.assertEqual(self.record(changed,rc=2)["error"],"packet_changed")
        changed=deepcopy(items)
        changed[0]["request"]["card"]["summary"]="edited outcome"
        self.assertEqual(self.record(changed,"--apply",plan["plan_sha256"],rc=2)["error"],"stale_batch")
        (self.work/"new.jpg").write_bytes(b"synthetic new document")
        self.assertEqual(self.record(items,"--apply",plan["plan_sha256"],rc=2)["error"],"packet_changed")
        self.assertEqual(self.report()["revision"],self.rev)

    def test_blocker_is_never_negative_and_stops_other_attempts(self):
        pair=self.request_for(1,coverage="none",reviewed=None,result="blocked")
        pair[1]["blocker"]="Access denied"
        other=self.request_for(2)
        for i,pairs in enumerate(([pair,other],[other,pair])):
            items=self.items(pairs,f"attempt{i}")
            self.assertEqual(self.record(items,rc=2)["error"],"conflicting_access_results")
        items=self.items([pair])
        plan=self.record(items)
        self.record(items,"--apply",plan["plan_sha256"])
        result=self.prepare([pair[0]],rc=2)["packet"]
        self.assertEqual(result["next_action"],"review_restrictions")
        self.assertNotIn("review_sha256",result)
        self.assertTrue(result["repeat_check"]["restrictions"])
        self.assertIsNone(result["repeat_check"]["numeric_coverage"])
        self.assertEqual(json.loads(self.cli("store","summary","--json"))["verified_ranges"],0)

    def test_external_catalog_and_modern_map_do_not_cover_originals(self):
        catalog=self.request_for(1,locator="Catalogue entry",filters="Title year volume",
                                 resource_version="catalogue",result="found",range="1-1",reviewed="1-1")
        place=self.request_for(2,locator="Current map",filters="Village label",
                               resource_version="modern",result="found",range="1-1",reviewed="1-1")
        for pair in (catalog,place):
            pair[1]["artifact_ids"]=["A1"]
        batch=self.items([catalog,place])
        receipt=self.record(batch,"--apply",self.record(batch)["plan_sha256"])
        plans=[dict(catalog[0]["plan"],locator="Volume pages",filters="Births",
                    resource_version="scan",range="1-20"),
               dict(place[0]["plan"],locator="Parish list",filters="Historical jurisdiction",
                    resource_version="dated-source",range="1-20")]
        report=self.plans(plans)
        self.assertEqual(report["revision"],receipt["revision"])
        self.assertFalse(report["network_authorized"] or report["written"])
        for item in report["plans"]:
            self.assertEqual((item["status"],item["event_ids"],item["gaps"]),("open",[],[[1,20]]))

    def test_old_complete_blocker_keeps_receipt_but_never_closes_a_page(self):
        from contextlib import closing
        import csv
        request,meta=self.request_for(1)
        card=meta.pop("card")
        meta["blocker"]="Access denied"
        # Reproduce an earlier valid pair through the versioned card writer.
        load=runpy.run_path(str(test_drift.CODE/"toolkit.py"))["load"]
        r=load("research",self.work)
        receipt=load("search_once",self.work).receipt(r,card,meta)
        with closing(r.connect(r.DB,True)) as db,redirect_stdout(io.StringIO()):
            r.write_cards(db,"writer",[card,receipt],self.rev,search_once=True)
        revision=self.report()["revision"]
        self.assertEqual(revision,self.rev+2)
        plan=request["plan"]
        def verify():
            summary=json.loads(self.cli("store","summary","--json"))
            self.assertEqual((summary["events"],summary["verified_range_events"],summary["verified_ranges"]),(1,0,0))
            self.assertEqual(summary["conflicting_coverage_events"],1)
            one=json.loads(self.cli("store","check-search","--json",data=json.dumps(plan),rc=11))
            self.assertEqual(one["matches"][0]["reason"],"inconsistent_blocker")
            self.assertEqual(one["ranges"],dict(reviewed=[],gaps=[[1,20]]))
            brief=self.plans([plan],rc=2,profile=True)["plans"][0]
            self.assertEqual((brief["status"],brief["gaps"],brief["event_ids"]),("review",[[1,20]],[]))
            self.assertEqual(brief["next_action"],"review_access_and_actual_intervals")
            self.assertNotIn(meta["blocker"],str(brief))
            packet=self.prepare([request],rc=2)["packet"]
            hit=packet["pages"][0]["local_evidence"]["confirmed_searches"][0]
            self.assertEqual(hit["coverage"],"unknown")
            self.assertEqual(packet["repeat_check"]["numeric_coverage"]["gaps"],[[1,20]])
            details=json.loads(self.cli("store","person","P1","--brief","--json"))
            self.assertEqual(details["searches"][0]["coverage"],"unknown")
            self.assertEqual(details["searches"][0]["recorded_coverage"],"complete")
        verify()
        def export(name,revision):
            target=self.home/name
            result=json.loads(self.cli("search-once","--json","--export",target,
                                       "--revision",str(revision),profile=True))
            raw=(target/"search-log.csv").read_bytes()
            self.assertEqual(sha256(raw).hexdigest(),result["sha256"])
            return raw
        raw=export("first.csv",revision)
        row=list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))[-1]
        self.assertEqual((row["result_status"],row["blocker"]),("not_found",meta["blocker"]))
        self.path.write_bytes(raw)
        self.cli(*self.manifest(self.report()))
        verify()
        self.assertEqual(export("again.csv",self.report()["revision"]),raw)
        # A conflicting receipt cannot suppress unrelated coverage on the same book.
        self.rev=self.report()["revision"]
        second=self.request_for(2,query="Question 1",range="21-30",reviewed="21-30",
                                repeat_reason="Following the earlier log on a different range")
        items=self.items([second],rc=2)
        preview=self.record(items)
        self.record(items,"--apply",preview["plan_sha256"])
        coverage=self.plans([dict(plan,range="1-30")],rc=2)["plans"][0]
        self.assertEqual((coverage["status"],coverage["gaps"],coverage["event_ids"]),
                         ("review",[[1,20]],["event-new-2"]))
        right=self.plans([second[0]["plan"]],rc=2)["plans"][0]
        self.assertEqual((right["status"],right["gaps"]),("repeat",[]))
        counts=json.loads(self.cli("store","summary","--json"))
        self.assertEqual((counts["events"],counts["conflicting_coverage_events"],counts["verified_ranges"]),(2,1,1))
        # A later clean search can close the gap without erasing the explanation.
        self.rev=counts["revision"]
        later=self.request_for(3,query="Question 1",repeat_reason="Verified new access")
        items=self.items([later],"rechecked",rc=2)
        preview=self.record(items)
        self.record(items,"--apply",preview["plan_sha256"])
        last=self.plans([plan],rc=2)["plans"][0]
        self.assertEqual((last["status"],last["gaps"],last["event_ids"]),("review",[],["event-new-3"]))
        self.assertEqual(last["next_action"],"review_access_and_actual_intervals")

    def test_batch_rejects_repeated_and_conflicting_events(self):
        pairs=[self.request_for(1),self.request_for(2,query="Question 1")]
        items=self.items(pairs,rc=2)
        self.assertEqual(self.record(items,rc=2)["error"],"overlapping_batch")
        valid=self.items([self.request_for(1),self.request_for(2)],"valid")
        valid[1]["request"]["card"]["searches"][0]["id"]="event-new-1"
        self.record(valid,rc=2)
        self.assertEqual(self.report()["revision"],self.rev)
        self.cli("store","verify","--live")

    def test_batch_hold_precedes_repeat_in_either_order(self):
        held=self.request_for(1,coverage="none",reviewed=None,result="blocked")
        held[1]["blocker"]="Access denied"
        other=self.request_for(2,query="Question 1")
        for i,pairs in enumerate(([held,other],[other,held])):
            items=self.items(pairs,f"hold-{i}",rc=2)
            self.assertEqual(self.record(items,rc=2)["error"],"conflicting_access_results")

    def test_overlap_between_new_assignments_precedes_handoff(self):
        requests=[self.request_for(1),self.request_for(2,query="Question 1",range="11-25"),
                  self.request_for(3,query="Question 1",range="26-30")]
        first,second,third=self.packets(requests,rc=2)
        for data in (first,second):
            self.assertFalse(data["ready"] or data["novelty_confirmed"])
            self.assertEqual(data["next_action"],"coordinate_overlapping_requests")
            self.assertEqual(data["repeat_check"]["numeric_coverage"]["reviewed"],[])
        self.assertTrue(third["ready"])
        self.assertNotIn("user-2",str(first))
        self.assertNotIn("11-25",str(first))

    def test_verified_repeat_needs_reason_and_reference(self):
        items=self.items([self.request_for(1)],"first")
        before=self.record(items)
        result=self.record(items,"--apply",before["plan_sha256"])
        self.rev=result["revision"]
        repeat=self.request_for(2,query="Question 1")
        records=self.items([repeat],"next",rc=2)
        self.assertEqual(self.record(records,rc=2)["error"],"repeat_reason_required")
        event=records[0]["request"]["card"]["searches"][0]
        event["repeat_reason"]="Recheck a difficult margin"
        self.assertEqual(self.record(records,rc=2)["error"],"repeat_reference_required")
        event["evidence"]=[dict(key="@sample-new-1",version=result["receipts"][0]["card_version"])]
        review=self.record(records)
        self.assertEqual(self.record(records,"--apply",review["plan_sha256"])["recorded"],1)
        self.assertEqual(json.loads(self.cli("store","summary","--json"))["verified_ranges"],1)

    def test_partial_scope_conflicts_stop_dispatch_and_batch_in_both_orders(self):
        first=self.request_for(1)
        other=self.request_for(3,query="Question 1")
        del other[0]["plan"]["inventory"]
        del other[1]["card"]["searches"][0]["inventory"]
        choices=[self.request_for(2,query="Question 1",variants=["alias"]),other,
                 self.request_for(4,query="Question 1",people=["P1","P2"])]
        for i,second in enumerate(choices):
            for j,pairs in enumerate(([first,second],[second,first])):
                items=self.items(pairs,f"overlap-{i}-{j}",rc=2)
                self.assertEqual(self.record(items,rc=2)["error"],"overlapping_batch")
        self.assertEqual(self.report()["revision"],self.rev)

    def test_batch_alias_and_contradictory_blocker(self):
        first=self.request_for(1)
        second=self.request_for(2,query="Question 1",resource="Demo2")
        second[1]["card"]["resources"]=[dict(self.card["resources"][0],key="Demo2",name="Other",aliases=["demo"])]
        for i,pairs in enumerate(([first,second],[second,first])):
            items=self.items(pairs,f"alias-{i}")
            self.assertEqual(self.record(items,rc=2)["error"],"overlapping_batch")
        first[1]["blocker"]="Access denied"
        self.assertEqual(self.record(self.items([first]),rc=2)["error"],"inconsistent_blocker")
        self.assertEqual(self.report()["revision"],self.rev)

    def pin_document(self,key):
        data=b"synthetic reviewed image"
        document=self.work/key
        document.parent.mkdir(exist_ok=True)
        document.write_bytes(data)
        table=self.work/"registers/artifact-register.csv"
        fields,row=table.read_text().splitlines()
        table.write_text(fields+",local_path,sha256\n"+row+","+key+","+sha256(data).hexdigest()+"\n")
        self.cli(*self.manifest(self.report()))
        self.rev=self.report()["revision"]
        return document

    def test_already_changed_document_gives_no_authorizing_receipt(self):
        doc=self.pin_document("page.jpg")
        req=self.request_for(1)[0]
        self.assertTrue(self.prepare([req])["packet"]["ready"])
        doc.write_bytes(b"synthetic replacement")
        result=self.prepare([req],rc=2)["packet"]
        self.assertFalse(result["ready"])
        self.assertIn("registered_changed",result["local_evidence"]["gaps"])
        self.assertEqual(result["next_action"],"verify_artifact_hash")
        self.assertNotIn("review_sha256",result)
        self.assertFalse(any("page_sha256" in page for page in result["pages"]))
        preview=json.loads(self.cli("research","prepare","--registered","--claim","C1",
                                    "--plan-stdin","--json",data=json.dumps(req["plan"]),rc=2))
        self.assertNotIn("review_sha256",preview)
        self.assertEqual(preview["next_action"],"verify_artifact_hash")

    def test_registered_source_never_expands_a_nested_case(self):
        doc=self.pin_document("other/page.jpg")
        root=doc.parent/"registers"
        root.mkdir()
        (root/"person-register.csv").write_bytes(b"synthetic other case\n")
        req=self.request_for(1)[0]
        result=self.prepare([req],rc=2)
        self.assertEqual(result["error"],"registered_outside_case")
        self.assertNotIn("other",str(result))
        self.assertNotIn("packet",result)
        single=json.loads(self.cli("research","prepare","--registered","--claim","C1",
                                   "--plan-stdin","--json",data=json.dumps(req["plan"]),rc=2))
        self.assertEqual(single["error"],"registered_outside_case")
        self.assertNotIn("other",str(single))
        self.assertNotIn("review_sha256",single)

    def test_no_publication_in_foreign_or_partial_case(self):
        req=self.request_for(1)[0]
        for i,marker in enumerate((".krk-collection.json","Claims-Register.csv","person-register.csv")):
            dest=self.home/f"other-{i}"
            dest.mkdir(mode=0o700)
            (dest/marker).write_bytes(b"synthetic")
            packet_dir=dest/"private"
            result=self.prepare([req],"--into",packet_dir,rc=2)
            self.assertEqual(result["error"],"protected_destination")
            self.assertEqual(list(dest.iterdir()),[dest/marker])

    def test_scoped_packet_destination(self):
        own,reader,foreign,clone=(self.home/x for x in ("own","reader","foreign","clone"))
        self.cli("store","scratch",own,"--json")
        self.cli("store","scratch",reader,"--reader","r1","--json")
        with patch.object(self,"work",self.home/"second"):
            self.cli("init")
            self.cli("store","scratch",foreign,"--json")
        mark,=own.iterdir()
        clone.mkdir(mode=0o700)
        (clone/mark.name).mkdir(mode=0o700)
        nested=own/"sub"
        nested.mkdir(mode=0o700)
        req=self.request_for(1)[0]
        for folder in (reader,foreign,clone,nested):
            with self.subTest(folder=folder.name):
                dest=folder/"packets"
                refused=self.prepare([req],"--into",dest,rc=2)
                self.assertEqual(refused["error"],"protected_destination")
                self.assertFalse(dest.exists())
        self.cli("store","scratch",own/"inner","--json",rc=1)
        self.cli("case","export",own/"export",rc=1)
        self.assertFalse((own/"inner").exists())
        self.assertFalse((own/"export").exists())
        info=self.prepare([req],"--into",own/"packets",profile=True)
        self.assertEqual(len(info["deliveries"]),1)

    def test_old_scratch_receipt_allows_cleanup_only_for_its_case(self):
        app=SimpleNamespace(**runpy.run_path(str(test_drift.CODE/"toolkit.py")))
        r=app.load("research",self.work)
        path=self.home/"legacy"
        path.mkdir(mode=0o700)
        mark=path/(".krk-scratch-"+"a"*32)
        mark.mkdir(mode=0o700)
        def identity(p):
            info=p.lstat()
            return [info.st_dev,info.st_ino]
        old=mark.lstat()
        plan=["remove_empty_scratch_v1",r.workspace_id(),str(path),identity(path.parent),
              identity(path),mark.name,identity(mark),old.st_ctime_ns,old.st_mtime_ns]
        receipt=sha256(json.dumps(plan).encode()).hexdigest()
        result=self.prepare([self.request_for(1)[0]],"--into",path/"packets",rc=2)
        self.assertEqual(result["error"],"protected_destination")
        self.cli("store","scratch",path,"--inspect","--receipt",receipt,"--json")
        self.cli("store","scratch",path,"--cleanup",receipt,"--json",profile=True)
        self.assertFalse(path.exists())

    def test_packet_scope_checked_before_writes_and_after_readback(self):
        app=SimpleNamespace(**runpy.run_path(str(test_drift.CODE/"toolkit.py")))
        r=app.load("research",self.work)
        packets=[dict(reader="r",pages=[{}],ready=True,next_action="review")]
        read,write=r.boundary["read_private"],r.boundary["write_child"]
        for when in ("before","after","replaced","ordinary"):
            with self.subTest(when=when):
                folder=self.home/when
                if when=="ordinary":
                    folder.mkdir(mode=0o700)
                else:
                    self.cli("store","scratch",folder,"--json")
                    mark,=folder.iterdir()
                dest=folder/"packets"
                args=SimpleNamespace(into=str(dest),skill_root=None,brief=False)
                changed=[]
                def guard():
                    if not changed and when=="before":
                        mark.rename(self.home/"moved")
                        changed.append(when)
                    elif not changed and when=="ordinary":
                        (folder/".KrK-sCrAtCh-late").mkdir(mode=0o700)
                        changed.append(when)
                def readback(path,**opts):
                    data=read(path,**opts)
                    if Path(path).name=="reader-0001.json":
                        if when=="after":
                            (mark/"unexpected").touch()
                        elif when=="replaced":
                            mark.rename(self.home/"old-marker")
                            mark.mkdir(mode=0o700)
                        changed.append(when)
                    return data
                with patch.dict(r.boundary,read_private=readback,write_child=Mock(wraps=write)):
                    with self.assertRaisesRegex(research_session.Stop,"protected_destination"):
                        research_session.publish(args,r,app,packets,guard)
                    self.assertEqual(r.boundary["write_child"].call_count,int(when in ("after","replaced")))
                self.assertEqual(changed,[when])
                self.assertFalse(dest.exists())
                self.assertFalse(list(folder.glob(".krk-reader-stage-*")))

    def test_identical_replacement_of_staged_packet_is_not_delivered_or_deleted(self):
        app=SimpleNamespace(**runpy.run_path(str(test_drift.CODE/"toolkit.py")))
        r=app.load("research",self.work)
        dest=self.home/"packets"
        args=SimpleNamespace(into=str(dest),skill_root=None,brief=False)
        read=r.boundary["read_private"]
        replaced=[]
        def readback(path,**opts):
            data=read(path,**opts)
            if path.name=="reader-0001.json":
                path.rename(self.home/"old")
                path.write_bytes(data)
                replaced.append(path)
            return data
        packets=[dict(reader="r",pages=[{}],ready=True,next_action="review")]
        with patch.dict(r.boundary,read_private=readback):
            with self.assertRaisesRegex(research_session.Stop,"private_staging_changed"):
                research_session.publish(args,r,app,packets,lambda:None)
        self.assertFalse(dest.exists())
        copy,=replaced
        self.assertEqual(copy.read_bytes(),(self.home/"old").read_bytes())

    def test_temp_ancestor_never_hides_partial_case_from_packets(self):
        for i,key in enumerate(("Claims-Register.csv","Registers/SEARCH-LOG.CSV")):
            folder=self.home/f"out-{i}"
            self.cli("store","scratch",folder,"--json")
            tmp=folder/"tmp"
            tmp.mkdir(mode=0o700)
            if i:
                (folder/"Registers").mkdir(mode=0o700)
            (folder/key).write_bytes(b"synthetic partial case")
            dest=folder/"packets"
            before=set(folder.iterdir())
            for value in (tmp,folder):
                with self.subTest(key=key,tmp=value),patch.dict(os.environ,TMPDIR=str(value)):
                    result=self.prepare([self.request_for(1)[0]],"--into",dest,rc=2)
                    self.assertEqual(result["error"],"protected_destination")
                    self.assertNotIn("deliveries",result)
                    self.assertEqual(before,set(folder.iterdir()))

    def test_extra_file_after_packet_readback_blocks_before_rename(self):
        app=SimpleNamespace(**runpy.run_path(str(test_drift.CODE/"toolkit.py")))
        r=app.load("research",self.work)
        dest=self.home/"packets"
        args=SimpleNamespace(into=str(dest),skill_root=None,brief=False)
        read=r.boundary["read_private"]
        injected=[]
        def readback(path,**opts):
            data=read(path,**opts)
            if path.name=="reader-0001.json":
                other=path.with_name("extra.json")
                other.write_bytes(b"another writer")
                injected.append(other)
            return data
        packets=[dict(reader="r",pages=[{}],ready=True,next_action="review")]
        rename=Mock(wraps=r.case_format["publish"])
        with patch.dict(r.boundary,read_private=readback),patch.dict(r.case_format,publish=rename):
            with self.assertRaisesRegex(research_session.Stop,"private_staging_changed"):
                research_session.publish(args,r,app,packets,lambda:None)
        rename.assert_not_called()
        self.assertFalse(dest.exists())
        other,=injected
        self.assertEqual(other.read_bytes(),b"another writer")
        self.assertEqual(list(other.parent.iterdir()),[other])

    def test_scope_and_output_boundary(self):
        one,two=(self.request_for(i)[0] for i in (1,2))
        self.assertEqual(self.prepare([one,two],rc=2)["error"],"separate_reader_outputs_required")
        for other in (one,dict(two,reader="../private"),dict(two,reader="USER-1")):
            err=self.prepare([one,other],"--into",self.home/"reserved",rc=2)
            self.assertNotIn("private",str(err))
            self.assertFalse((self.home/"reserved").exists())
        self.prepare([one],"--into",self.work/"packets",rc=2)
        self.assertFalse((self.work/"packets").exists())
        bad=deepcopy(one)
        del bad["plan"]["range"]
        err=self.prepare([bad],rc=2)
        self.assertEqual(err["missing_fields"],["range"])
        self.assertNotIn("Question 1",str(err))
        output=self.prepare([one],"--progress")
        self.assertFalse(json.loads(self.stderr)["novelty_confirmed"])
        self.assertFalse(output["packet"]["network_authorized"])

    def test_bad_item_stops_before_walk_without_echoing_input(self):
        api=runpy.run_path(str(test_drift.CODE/"toolkit.py"))
        row,request=self.request_for(1)
        item=dict(reader=row["reader"],claim=row["claim"],registered=True,seen=["d"*64],
                  packet_sha256="b"*64,review_sha256="a"*64,request=request)
        record=["record","--batch","--author","writer","--revision",str(self.rev)]
        invalid=deepcopy(item)
        del invalid["request"]["card"]["searches"][0]["result"]
        missing=deepcopy(item)
        del missing["request"]["artifact_ids"]
        def unexpected(*args):
            self.fail("inventory reached before checking the request")
        for cmd,body in ((record,dict(items=[missing])),(record,dict(items=[invalid])),
                         (["prepare","--session"],dict(requests=[dict(row,plan=dict(row["plan"],people=[]))])),
                         (["prepare","--claim","C1","--plan-stdin"],dict(row["plan"],people=[]))):
            argv=["toolkit.py","--profile",str(self.profile),"research",*cmd,"--registered","--json"]
            payload=dict(schema=1,**body) if "--plan-stdin" not in cmd else body
            with patch.object(sys,"argv",argv),patch.object(sys,"stdin",io.StringIO(json.dumps(payload))), \
                    patch.dict(api["boundary"],workspace=unexpected),redirect_stdout(io.StringIO()) as out:
                self.assertEqual(api["main"](),2)
            self.assertNotIn("Question 1",out.getvalue())
            self.assertFalse(json.loads(out.getvalue())["network_authorized"])

    def test_published_instructions_prepare_a_private_packet(self):
        requests=[]
        short=[]
        for name,heading in (("GUIDE.en.md","Coordinated searches"),("GUIDE.md","Совместная проверка поисков")):
            doc=(test_drift.CODE/name).read_text(encoding="utf-8").split("## "+heading+"\n",1)[1]
            body=json.loads(doc.split("```json\n",1)[1].split("\n```",1)[0])
            self.assertEqual(body["schema"],1)
            requests.append(body["requests"])
            short.append(json.loads(doc.split("```json\n",2)[2].split("\n```",1)[0]))
        self.assertEqual(requests[0],requests[1])
        self.assertEqual(short[0],short[1])
        self.assertEqual(short[0][0]["plan"],requests[0][0]["plan"])
        summary=json.loads(self.cli("research","prepare","--plans-stdin","--json",data=json.dumps(short[0])))
        self.assertEqual(summary["plans"][0]["gaps"],[[1,20]])
        scratch=self.home/"coordinator"
        self.cli("store","scratch",scratch,"--json")
        dest=scratch/"packets"
        info=json.loads(self.cli("research","prepare","--session","--progress","--into",dest,
                        "--json",profile=True,data=json.dumps(body)))
        self.assertTrue(info["ready"])
        only,=info["deliveries"]
        packet=(dest/only["file"]).read_bytes()
        self.assertEqual(only["sha256"],sha256(packet).hexdigest())
        self.assertEqual(json.loads(packet)["plan"],requests[0][0]["plan"])

    def test_independent_claim_visibility(self):
        path=self.work/"registers"
        for name,extra in (("claims-register.csv","C2,P3,Independent claim,hypothesis,low,A2,\n"),
                           ("person-register.csv","P3,Three,A2\n"),
                           ("artifact-register.csv",'A2,Only second,Secret-locator,1900,P3,ok,C2,x\n')):
            with (path/name).open("ab") as out:
                out.write(extra.encode())
        self.cli(*self.manifest(self.report()))
        first=self.request_for(1)
        second=self.request_for(2,people=["P3"])
        second[0].update(claim="C2",registered=False)
        alpha,beta=self.packets([first,second])
        self.assertEqual(alpha["plan"],first[0]["plan"])
        self.assertEqual(beta["plan"],second[0]["plan"])
        self.assertNotIn("Question 2",str(alpha))
        self.assertNotIn("Question 1",str(beta))
        self.assertNotIn("Secret-locator",json.dumps(alpha))
        self.assertIn("Secret-locator",json.dumps(beta))
        self.assertNotIn("P3",str(alpha["pages"]))
        self.assertNotIn("P1",str(beta["pages"]))
        self.assertNotIn("registered",beta["local_evidence"])
        self.assertIn("registered",alpha["local_evidence"])
        for req,packet in ((first[0],alpha),(second[0],beta)):
            cmd=["research","prepare","--claim",req["claim"],"--json","--plan-stdin"]
            single=json.loads(self.cli(*cmd,*(["--registered"] if req["registered"] else []),
                                       data=json.dumps(req["plan"])))
            self.assertEqual(single["local_evidence"]["inventory_sha256"],
                             packet["local_evidence"]["inventory_sha256"])
            self.assertEqual(single["local_evidence"]["support"],packet["pages"][0]["local_evidence"]["support"])


    def waiting_reader(self,change,expect_success=False,*,before_publication=False):
        api=runpy.run_path(str(test_drift.CODE/"toolkit.py"))
        app=SimpleNamespace(**api)
        package=app.load("research_session",self.work)
        complete=threading.Event()
        resume=threading.Event()
        original=package.gather
        def wait_for_change():
            complete.set()
            resume.wait()
        def delayed(*args,**kwargs):
            packets,revalidate=original(*args,**kwargs)
            if not before_publication:
                wait_for_change()
                return packets,revalidate
            def at_release():
                if list(self.home.glob(".krk-reader-stage-*/reader-*.json")):
                    wait_for_change()
                revalidate()
            return packets,at_release
        package.gather=delayed
        readers=[self.request_for(i)[0] for i in [3,4]]
        data=json.dumps(dict(schema=1,requests=readers))
        dest=self.home/"waiting"
        argv=["toolkit.py","--profile",str(self.profile),"research","prepare","--registered","--json",
              "--session","--into",str(dest),"--progress"]
        done=[]
        problems=[]
        def execute():
            try:
                done.append(api["main"]())
            except BaseException as exc:
                problems.append(exc)
            finally:
                complete.set()
        loader=app.load
        app.load=lambda name,root: package if name=="research_session" else loader(name,root)
        with patch.object(sys,"argv",argv),patch.object(sys,"stdin",io.StringIO(data)), \
                patch.dict(sys.modules,{api["__name__"]:app}),redirect_stdout(io.StringIO()) as out, \
                redirect_stderr(io.StringIO()) as err:
            task=threading.Thread(target=execute)
            task.start()
            try:
                complete.wait()
                self.assertFalse(problems)
                self.assertFalse(done)
                self.assertFalse(dest.exists())
                self.assertEqual(out.getvalue(),"")
                pending=json.loads(err.getvalue())
                self.assertEqual(pending["state"],"checking")
                self.assertFalse(pending["ready"] or pending["novelty_confirmed"] or pending["network_authorized"])
                change()
            finally:
                resume.set()
                task.join()
            self.assertFalse(problems,problems)
        result=json.loads(out.getvalue())
        self.assertEqual(done,[0 if expect_success else 2],result)
        self.assertFalse(result["network_authorized"])
        self.assertEqual(dest.exists(),expect_success)
        self.assertFalse(list(self.home.glob(".krk-reader-stage-*")))
        if not expect_success:
            self.assertNotIn("deliveries",result)
            self.assertNotIn("packet",result)
            self.assertNotIn("private-name",out.getvalue())
        return result

    def test_waiting_readers_never_receive_stale_evidence(self):
        stop=self.waiting_reader(lambda:(self.work/"private-name.jpg").write_bytes(b"synthetic new document"))
        self.assertEqual(stop["error"],"inventory_changed")

    def test_waiting_policy_change(self):
        stop=self.waiting_reader(lambda:(self.work/".cursorrules").write_text("Private local policy changed."))
        self.assertFalse(stop["ready"])

    def test_change_during_output_never_leaves_a_reader_packet(self):
        stop=self.waiting_reader(lambda:(self.work/"new.jpg").write_bytes(b"synthetic new document"),
                                 before_publication=True)
        self.assertEqual(stop["error"],"inventory_changed")

    def test_external_draft_does_not_change_reader_packet(self):
        scratch=self.home/"worker"
        self.cli("store","scratch",scratch,"--json")
        ok=self.waiting_reader(lambda:(scratch/"draft.md").write_bytes(b"synthetic note"),True)
        self.assertEqual(len(ok["deliveries"]),2)
        self.assertTrue(all(v["ready"] for v in ok["deliveries"]))

    def test_aborted_last_pair_does_not_leave_first_or_receipts(self):
        pairs=[self.request_for(i) for i in (1,2)]
        items=self.items(pairs)
        preview=self.record(items)
        api=runpy.run_path(str(test_drift.CODE/"toolkit.py"))
        app=SimpleNamespace(**api)
        load=app.load
        injected=[]
        def mutate(name,root):
            module=load(name,root)
            if name=="research":
                base=module.add
                def add(db,key,*args,**kwargs):
                    vid=base(db,key,*args,**kwargs)
                    if hasattr(db,"check_paths") and key.startswith("@krk-search-receipt-"):
                        injected.append(vid)
                        if len(injected)==2:
                            (self.work/"late-private.jpg").write_bytes(b"changed")
                    return vid
                module.add=add
            return module
        app.load=mutate
        argv=["toolkit.py","--workspace",str(self.work),"research","record","--registered","--json",
              "--batch","--revision",str(self.rev),"--author","writer","--apply",preview["plan_sha256"]]
        with patch.object(sys,"argv",argv),patch.object(sys,"stdin",io.StringIO(json.dumps(dict(schema=1,items=items)))), \
                patch.dict(sys.modules,{api["__name__"]:app}),patch.dict(api["main"].__globals__,load=mutate), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(api["main"](),2)
        self.assertEqual(len(injected),2)
        self.assertEqual(json.loads(out.getvalue())["error"],"inventory_changed")
        self.assertEqual(self.report()["revision"],self.rev)
        self.assertEqual(json.loads(self.cli("store","summary","--json"))["events"],0)
        self.cli("store","verify","--live")

    def test_change_in_claim_during_final_inventory_prevents_packet_and_commit(self):
        pairs=[self.request_for(1)]
        items=self.items(pairs)
        preview=self.record(items)
        path=self.work/"registers/claims-register.csv"
        original=path.read_bytes()
        changed=original.replace(b"C1,P1;P2,",b"C1,P2,")
        self.assertNotEqual(original,changed)
        for writing in (False,True):
            with self.subTest(writing=writing):
                argv=["toolkit.py","--workspace",str(self.work),"research"]
                if writing:
                    argv+=["record","--registered","--json","--batch","--revision",str(self.rev),
                           "--author","writer","--apply",preview["plan_sha256"]]
                    payload=dict(schema=1,items=items)
                else:
                    argv+=["prepare","--registered","--json","--session"]
                    payload=dict(schema=1,requests=[pairs[0][0]])
                api=runpy.run_path(str(test_drift.CODE/"toolkit.py"))
                app=SimpleNamespace(**api)
                load=app.load
                counts=[]
                def mutate(name,root):
                    mod=load(name,root)
                    if name=="research_session":
                        inventory=mod.inventory
                        def late(*args,**kw):
                            counts.append(1)
                            if len(counts)==(3 if writing else 2):
                                path.write_bytes(changed)
                            return inventory(*args,**kw)
                        mod.inventory=late
                    return mod
                app.load=mutate
                try:
                    with patch.object(sys,"argv",argv),patch.object(sys,"stdin",io.StringIO(json.dumps(payload))), \
                            patch.dict(sys.modules,{api["__name__"]:app}), \
                            patch.dict(api["main"].__globals__,load=mutate),redirect_stdout(io.StringIO()) as out:
                        code=api["main"]()
                    self.assertEqual(path.read_bytes(),changed)
                    self.assertEqual(code,2)
                    result=json.loads(out.getvalue())
                    self.assertFalse(result.get("written"))
                    self.assertNotIn("packet",result)
                finally:
                    path.write_bytes(original)
                self.assertEqual(self.report()["revision"],self.rev)
                self.cli("store","verify","--live")

    def test_temporary_return_of_scan_cannot_clear_a_live_hold(self):
        import test_scan_review
        self.cli("store","record","--author","writer",data=json.dumps(self.card))
        example=test_scan_review.ScanReview
        self.image="recovered-"+"a"*64+"/first.png"
        self.raw,self.reason,self.answer=example.raw,example.reason,example.answer
        image=self.work/self.image
        image.parent.mkdir()
        image.write_bytes(self.raw)
        example.resolve(self,example.flag(self))
        changed=self.raw+b"changed"
        image.write_bytes(changed)
        request=self.request_for(2,range="21-40",reviewed="21-40")[0]
        normal=self.prepare([request],rc=2)["packet"]
        self.assertIn("human_scan_review",normal["local_evidence"]["gaps"])
        api=runpy.run_path(str(test_drift.CODE/"toolkit.py"))
        app=SimpleNamespace(**api)
        package=app.load("research_session",self.work)
        load=app.load
        app.load=lambda name,root: package if name=="research_session" else load(name,root)
        actual=package.evidence
        calls=[]
        def temporarily_original(*args,**kwargs):
            calls.append(1)
            image.write_bytes(self.raw)
            try:
                return actual(*args,**kwargs)
            finally:
                image.write_bytes(changed)
        package.evidence=temporarily_original
        payload=dict(schema=1,requests=[request])
        argv=["toolkit.py","--workspace",str(self.work),"research","prepare","--registered","--json","--session"]
        with patch.object(sys,"argv",argv),patch.object(sys,"stdin",io.StringIO(json.dumps(payload))), \
                patch.dict(sys.modules,{api["__name__"]:app}),redirect_stdout(io.StringIO()) as out:
            code=api["main"]()
        self.assertEqual(calls,[1])
        self.assertEqual(code,2)
        report=json.loads(out.getvalue())
        self.assertFalse(report["ready"])
        self.assertEqual(report["packet"],normal)
        self.assertEqual(image.read_bytes(),changed)
