"""Offline application, explicit uncertainty and recovery, synthetic cases."""
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest

import test_case


def digest(b):
    return sha256(b).hexdigest()


class Migration(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli
    create = test_case.Exchange.create
    inspect = test_case.Exchange.inspect

    def make(self,more=()):
        self.body=b"\xff\xd8\xff" + b"example scan" * 10 + b"\xff\xd9"
        self.pin=digest(self.body)
        self.doc="page-020.jpg"
        self.reg="artifact-register.csv"
        header=["artifact_id","source_title","archival_reference","record_date","person_ids","status",
                "related_claim_ids","extra","source_type","source_url_or_path","legibility",
                "access_notes","local_path","sha256","independence_group","summary"]
        with (self.src/self.reg).open("w",encoding="utf-8-sig",newline="") as out:
            writer=csv.writer(out)
            writer.writerow(header)
            writer.writerow(["A1","Report 43000251, row 9","Collection 7/8/9 sheet 20","1914","P1","ok",
                             "C1","keep\nthis","screenshot","https://example.invalid/43000251/000020.jpg","clear",
                             "Earlier note","","","Archive-7-8-9-F20","Source extract"])
            writer.writerow(["A2","Report 43000251, sheet 20","Collection 7/8/9 sheet 20","1914","P1","ok","","",
                             "scan-download","document","clear","",self.doc,self.pin,"Archive-7-8-9-F20",""])
            writer.writerow(["A3","Automated search 17 frames","Book 321","1902","P1","ok","","",
                             "search-log","agent-capture: /tmp/volume-sweep.jsonl (17 records)","clear","","","","",
                             "No OCR matches in this attempt"])
            writer.writerow(["A4","Family testimony","oral","1900","P2","ok","","",
                             "testimony","сообщение владельца","clear","","","","",""])
            writer.writerows(more)
        self.create()
        self.path=self.w/"registers"/self.reg
        self.original=self.path.read_bytes()
        (self.w/self.doc).write_bytes(self.body)

    def migration(self,*args,**kw):
        return json.loads(self.cli("project","migrate","--json",*args,**kw))

    def rows(self):
        with self.path.open(encoding="utf-8-sig",newline="") as f:
            return {r["artifact_id"]:r for r in csv.DictReader(f)}

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"atomic exchange")
    def test_batch_one_revision_repeat_rollback(self):
        self.make()
        p=self.migration(profile=True)
        self.assertEqual(self.original,self.path.read_bytes())
        self.assertEqual({i["artifact_id"] for i in p["changes"]},{"A1","A3"})
        applied=self.migration("--apply",p["plan_sha256"])
        self.assertTrue(applied["backup_verified"])
        self.assertEqual(applied["revision"],p["revision"]+1)
        rows=self.rows()
        self.assertEqual(rows["A1"]["local_path"],self.doc)
        self.assertEqual(rows["A1"]["sha256"],self.pin)
        self.assertEqual(rows["A1"]["extra"],"keep\nthis")
        self.assertIn("volume-sweep.jsonl",rows["A3"]["access_notes"])
        self.assertNotIn(".jsonl",rows["A3"]["source_url_or_path"])
        self.assertFalse(rows["A3"]["sha256"])
        self.assertEqual(self.migration()["changes"],[])
        report=json.loads(self.cli("project","open","--json"))
        self.assertEqual(report["material_status"]["requires_review"],0)
        self.assertEqual(report["material_status"]["references"],2)
        cat=self.migration("--catalog","A1")
        self.assertEqual(set(cat["catalog"][0]["artifacts"]),{"A1","A2"})
        self.assertFalse(cat["catalog"][0]["independent_copies"])
        rollback=["project","repair","--json","--rollback",applied["operation_sha256"]]
        plan=json.loads(self.cli(*rollback))
        self.cli(*rollback,"--apply",plan["plan_sha256"])
        self.assertEqual(self.original,self.path.read_bytes())

    def test_stale_material_and_scope_reject(self):
        self.make()
        p=self.migration()
        (self.w/self.doc).write_bytes(b"other")
        self.cli("project","migrate","--json","--apply",p["plan_sha256"],ok=False)
        self.assertEqual(self.original,self.path.read_bytes())

    def test_brief_and_stable_ids(self):
        self.make()
        raw=self.cli("project","migrate","--json","--brief")
        for value in ("Report","Earlier note","volume-sweep",self.doc,"https://"):
            self.assertNotIn(value,raw)
        self.assertEqual(json.loads(raw)["revision"],self.migration()["revision"])
        self.cli("project","migrate","--json","--line","2",ok=False)

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"atomic exchange")
    def test_select_image_and_preserve_verbatim(self):
        self.make([["A5","Printed register 71266611","71266611","1914","P1","ok","C1","",
                    "screenshot","https://example.invalid/?id=71266611","partial","","","","Other",
                    "Previous reading"]])
        for n in (1,2):
            (self.w/f"image-71266611-{n}.jpg").write_bytes(self.body+bytes([n]))
        query=self.migration("--next")["review"]
        self.assertEqual(query["artifact_id"],"A5")
        self.assertEqual(query["review_scope"],"reading_before_use")
        self.assertEqual(len(query["images"]),2)
        answer=dict(artifact_id="A5",review_sha256=query["review_sha256"],reviewer="owner",choice="read",
                    reading="Иван Примеров, 1914\nДеревня Примерная?")
        def submit(*options,ok=True):
            return self.cli("project","migrate","--json","--answers-stdin",*options,
                            stdin=json.dumps(dict(decisions=[answer])),ok=ok)
        submit(ok=False)
        answer["image_sha256"]=[query["images"][0]["sha256"]]
        plan=json.loads(submit())
        self.assertIn("C1",plan["claim_review"])
        self.assertNotIn("Примеров",submit("--brief"))
        submit("--apply",plan["plan_sha256"])
        review=json.loads(self.rows()["A5"]["krk_review"])
        self.assertEqual(review["reading"],answer["reading"])
        self.assertTrue(review["observations"][-1]["uncertain"])
        self.assertEqual("Previous reading",self.rows()["A5"]["summary"])
        self.assertIsNone(self.migration("--next")["review"])
        self.assertEqual(self.migration()["changes"],[])
        self.assertEqual(json.loads(self.cli("scan-review","queue","--all","--json"))
                         ["material_readings"][0]["status"],"read")
        dest=self.home/"export"
        args=("case","export",dest,"--with-materials","--registered","--json")
        ticket=json.loads(self.cli(*args))
        self.cli(*args,"--approve",ticket["sha256"])
        self.assertEqual(digest((dest/query["images"][0]["file"]).read_bytes()),query["images"][0]["sha256"])
        (self.w/query["images"][0]["file"]).write_bytes(b"edited")
        pending=self.migration("--inspect","A5")
        self.assertEqual(pending["review"]["problem"],"stale_reading")
        submit("--apply",plan["plan_sha256"],ok=False)
        state=json.loads(self.cli("project","open","--json"))
        self.assertFalse(state["material_status"]["complete"])
        self.assertEqual(state["material_status"]["stale_decisions"],1)

    def test_renamed_or_leaked(self):
        self.make([["A5","Archived rolls","Volume 121","1914","P1","ok","","","web-extract",
                    "archived.txt","clear","","",digest(b"Archived rolls 121"),"",""],
                   ["A6","Collection letter","Volume 312","1914","P1","ok","","","web-extract",
                    "letter.txt","clear","","",digest(b"Another text"),"",""]])
        (self.w/"renamed.txt").write_bytes(b"Archived rolls 121")
        (self.w/"letter.txt").write_bytes(b"Collection letter\nAuthorization: Bearer JWT abc")
        p=self.migration()
        self.assertIn("A5",{x["artifact_id"] for x in p["changes"]})
        self.assertNotIn("A6",{x["artifact_id"] for x in p["proposals"]})
        self.assertNotIn("JWT",json.dumps(p))

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"atomic exchange")
    def test_inert_citation_still_requires_review_and_same_uppercase_pin_is_preserved(self):
        explicit="https://example.invalid/item/35311587"
        upper=digest(b"Older register extract").upper()
        self.make([["A5","Register letter","Book","1907","P1","ok","","","web-extract",
                    "extract.txt "+explicit,"clear","","","","",""],
                   ["A6","Register copy","Book","1907","P1","ok","","","web-extract",
                    "older.txt","clear","","",upper,"",""]])
        (self.w/"extract.txt").write_text("Register letter\n"+explicit+"\n— Authorization Bearer JWT для описания протокола")
        (self.w/"older.txt").write_bytes(b"Older register extract")
        p=self.migration()
        self.assertEqual({i["artifact_id"] for i in p["changes"]},{"A1","A3","A6"})
        self.assertEqual(next(i["choices"] for i in p["proposals"] if i["artifact_id"]=="A5"),["reuse"])
        self.migration("--apply",p["plan_sha256"])
        self.assertEqual(self.rows()["A6"]["sha256"],upper)
        self.assertEqual(self.rows()["A6"]["local_path"],"older.txt")

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"atomic exchange")
    def test_unreadable_does_not_repeat_until_new_image(self):
        self.make([["A5","Ledger image 87142050","87142050","1914","P1","ok","","",
                    "screenshot","https://example.invalid/?id=87142050","poor","","","","",""]])
        image=self.w/"print-87142050.jpg"
        image.write_bytes(self.body+b"one")
        info=self.migration("--next")["review"]
        argv=("--answer","A5",info["review_sha256"],"unreadable","--reviewer","reader")
        plan=self.migration(*argv,stdin="Nothing legible")
        done=self.migration(*argv,"--apply",plan["plan_sha256"],stdin="Nothing legible")
        self.assertEqual(done["decision_states"],{"unreadable":1})
        self.assertEqual(done["material_status"]["better_scan_needed"],1)
        self.assertIsNone(self.migration("--next")["review"])
        (self.w/"other-87142050.jpg").write_bytes(self.body+b"two")
        new=self.migration("--next")["review"]
        self.assertEqual([x["file"] for x in new["images"]],["other-87142050.jpg"])
        self.assertNotEqual(info["review_sha256"],new["review_sha256"])
        argv=("--answer","A5",new["review_sha256"],"read","--reviewer","reader")
        p=self.migration(*argv,stdin="Printed page")
        self.migration(*argv,"--apply",p["plan_sha256"],stdin="Printed page")
        self.assertIsNone(self.migration("--next")["review"])
        original=self.rows()["A5"]
        entry=json.loads(original["krk_review"])
        entry["reading"]="Changed by another editor"
        edited=json.dumps(entry,ensure_ascii=False,sort_keys=True,separators=(",",":"))
        def encoded(t):
            return t.replace('"','""').encode()
        data=self.path.read_bytes().replace(encoded(original["krk_review"]),encoded(edited))
        self.assertNotEqual(self.path.read_bytes(),data)
        self.path.write_bytes(data)
        self.cli("store","import","--base",self.cli("store","status").split()[1],"--author","editor",
                 "--file","registers/"+self.reg,digest(data))
        self.assertEqual(self.migration("--next")["review"]["problem"],"stale_reading")

    def test_missing_and_competing_files_cannot_disappear(self):
        body=b"\xff\xd8\xffexample"
        self.make([["A5","Missing","Volume 121","1914","P1","ok","","","screenshot",
                    "absent.jpg","clear","","",digest(body),"",""],
                   ["A6","Collection letter","Volume 312","1914","P1","ok","","","screenshot",
                    "other.jpg","clear","","","","",""],
                   ["A7","Missing screenshot","Volume 313","1914","P1","ok","","","screenshot",
                    "missing.jpg","clear","","","","",""]])
        (self.w/"other.jpg").write_bytes(body)
        p=self.migration("--session")
        self.assertNotIn("A5",{i["artifact_id"] for i in p["changes"]})
        self.assertFalse(p["material_status"]["complete"])
        self.assertIn("A7",p["missing_artifacts"])
        self.assertEqual(p["verification"]["audit"][self.reg],7)
        self.assertEqual(p["history"]["group_count"],1)

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"atomic exchange")
    def test_historical_receipt_scoped_and_rechecked(self):
        import test_history_review
        self.make()
        target=self.w/"other"
        target.mkdir()
        old=test_history_review.partial("Пётр Иванов указан отцом Фёдора в записи № 23")
        old["search-log.csv"]=test_case.TABLES["search-log.csv"].replace("P1","P-0001").encode()
        for key,data in old.items():
            (target/key).write_bytes(data)
        args=("--all-groups","--history")
        group=next(i for i in self.migration(*args)["groups"] if not i["active"])
        self.assertTrue(group["references_valid"])
        relation,=group["relationships"]
        approval=(*args,"--confirm-parent",group["group"],relation["relationship_id"],"A","--reviewer","reader")
        ticket=self.migration(*approval)
        saved=self.migration(*approval,"--apply",ticket["plan_sha256"])
        self.assertEqual(saved["direction_reviews"],0)
        again=self.migration(*args)
        self.assertTrue(again["reviewed"])
        self.assertEqual(again["plan_sha256"],saved["plan_sha256"])
        self.assertEqual((target/"relationship-register.csv").read_bytes(),old["relationship-register.csv"])
        (target/"claims-register.csv").write_bytes(old["claims-register.csv"].replace(b"23",b"24"))
        current=self.migration(*args)
        self.assertFalse(current["reviewed"])
        self.assertEqual(current["direction_reviews"],1)


    def sync_notes(self):
        return json.loads(self.cli("sync-registers","--all","--brief","--json","--into",self.home/"groups"))

    def test_sync_keeps_legacy_fragment_and_value_checks(self):
        self.make()
        folder=self.w/"backup-1"
        folder.mkdir()
        name="person-register.csv"
        (folder/name).write_bytes((self.w/"registers"/name).read_bytes().replace(b"Two",b"Old label"))
        (folder/"search-log.csv").write_bytes(
            b"2020-03-01T10:12:34Z,abc,read,user,ru,https://example.invalid/,abc,GET\nunknown,record\n")
        notes=self.sync_notes()["review"]
        self.assertEqual((notes["pending_fragments"],notes["changed_ids"]),(1,1))
        self.assertEqual({e["action"] for e in notes["actions"]},
                         {"review_preserved_fragments","compare_historical_values"})

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"atomic exchange")
    def test_sync_uses_unchanged_reviewed_direction(self):
        import test_history_review
        self.make()
        folder=self.w/"other"
        folder.mkdir()
        old=test_history_review.partial("Пётр Иванов указан отцом Фёдора в записи № 23")
        old["search-log.csv"]=test_case.TABLES["search-log.csv"].replace("P1","P-0001").encode()
        for key,data in old.items():
            (folder/key).write_bytes(data)
        before=self.sync_notes()
        self.assertIn("after_direction_review_argv",before["review"])
        args=("--all-groups","--history")
        prior=next(g for g in self.migration(*args)["groups"] if not g["active"])
        args+=("--confirm-parent",prior["group"],"R1","A","--reviewer","reader")
        approved=self.migration(*args)["plan_sha256"]
        self.migration(*args,"--apply",approved)
        after=self.sync_notes()
        self.assertEqual(before["plan_sha256"],after["plan_sha256"])
        self.assertEqual(after["review"]["direction_tasks"],1)
        self.assertEqual(after["review"]["pending_directions"],0)
        self.assertNotIn("after_direction_review_argv",after["review"])
        self.assertEqual(after["review"]["actions"],[])
        self.assertNotIn("Иванов",json.dumps(after,ensure_ascii=False))
        (folder/"claims-register.csv").write_bytes(old["claims-register.csv"].replace(b"23",b"24"))
        changed=self.sync_notes()["review"]
        self.assertEqual(changed["pending_directions"],1)
        self.assertIn("after_direction_review_argv",changed)

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"atomic exchange")
    def test_sync_keeps_fragment_counts_separate_from_pending_tasks(self):
        import test_history_review
        self.make()
        folder=self.w/"older"
        folder.mkdir()
        key=folder/"search-log.csv"
        key.write_bytes(test_history_review.mixed())
        before=self.sync_notes()
        self.assertEqual(before["review"]["unparsed_rows"],7)
        self.assertEqual(before["review"]["actions"][0]["action"],"review_preserved_fragments")
        sync=("sync-registers","--all","--brief","--json","--into",self.home/"groups")
        issued=json.loads(self.cli(*sync,"--apply",before["plan_sha256"],ok=False))
        self.assertTrue(issued["preservation_verified"])
        args=("--all-groups","--history")
        approved=self.migration(*args)["plan_sha256"]
        self.migration(*args,"--apply",approved)
        after=json.loads(self.cli(*sync,"--verify",issued["receipt_sha256"],ok=False))
        self.assertEqual(issued["receipt_sha256"],after["receipt_sha256"])
        self.assertTrue(after["preservation_verified"])
        self.assertFalse(after["ready"])
        self.assertEqual(before["plan_sha256"],after["plan_sha256"])
        notes=after["review"]
        self.assertEqual((notes["unparsed_rows"],notes["session_fragments"],notes["pending_fragments"]),(7,7,0))
        self.assertFalse(notes["responses_rechecked"] or notes["coverage_inferred"])
        self.assertNotIn("review_preserved_fragments",{v["action"] for v in notes["actions"]})
        self.assertNotIn("PRIVATE",json.dumps(after))
        other=self.w/"another"
        other.mkdir()
        (other/key.name).write_bytes(key.read_bytes())
        def recheck():
            return json.loads(self.cli("sync-registers","--all","--brief","--json","--into",self.home/"again"))["review"]
        fork=recheck()
        self.assertEqual((fork["unparsed_rows"],fork["session_fragments"],fork["pending_fragments"]),(14,7,7))
        (folder/"person-register.csv").write_text(test_case.TABLES["person-register.csv"])
        changed=recheck()
        self.assertEqual(changed["pending_fragments"],14)
        (folder/"person-register.csv").unlink()
        (self.w/".research-archive"/("group-review-"+approved)/"groups.json").write_bytes(b"{}")
        invalid=recheck()
        self.assertEqual(invalid["pending_fragments"],14)
        self.assertEqual(invalid["history_context"],"unavailable")

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"atomic exchange")
    def test_batch_review_is_bound_to_result_and_group(self):
        self.make()
        other=self.w/"other"
        other.mkdir()
        old=other/"search-log.csv"
        old.write_text(test_case.TABLES["search-log.csv"])
        args=("--all-groups","--batch")
        plan=self.migration(*args)
        self.assertNotEqual(plan["operation_sha256"],plan["plan_sha256"])
        self.assertTrue(plan["history"]["projected_materials"])
        old.write_text(test_case.TABLES["search-log.csv"].replace("P1","P7"))
        self.assertEqual(self.migration(*args,"--apply",plan["plan_sha256"],ok=False)["error"],"stale_plan")
        self.assertEqual(self.original,self.path.read_bytes())
        plan=self.migration(*args)
        result=self.migration(*args,"--apply",plan["plan_sha256"])
        self.assertTrue(result["history"]["reviewed"])
        self.assertTrue(result["backup_verified"])
        self.assertTrue(result["material_status"]["complete"])
        self.assertIsNone(self.migration(*args)["plan_sha256"])
        after=self.migration("--session","--all-groups")
        self.assertTrue(after["history"]["reviewed"])
        self.assertEqual(after["history"]["plan_sha256"],plan["history"]["plan_sha256"])
        self.assertEqual(after["physical_catalog"]["reused"],1)
        self.assertEqual(result["physical_catalog"],after["physical_catalog"])
        self.assertTrue(json.loads(self.cli("project","open","--json"))["material_status"]["complete"])
        self.assertEqual(after["material_status"]["shared_source_reviews"],0)

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"atomic exchange")
    def test_cancelled_before_exchange_requires_new_pin(self):
        from contextlib import redirect_stdout
        import io
        import runpy
        from types import SimpleNamespace
        from unittest.mock import patch
        self.make()
        reviewed=self.migration()
        old=reviewed["operation_sha256"]
        app=SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        load=app.load
        r=load("research",self.w)
        repair=load("link_repair",self.w)
        app.load=lambda name,root:repair if name=="link_repair" else load(name,root)
        with patch.object(repair,"replace",side_effect=OSError("test stop")),redirect_stdout(io.StringIO()):
            result=load("migrate",self.w).main(["--json","--apply",old],r,app,lambda:None)
        self.assertEqual(result,2)
        self.assertEqual(self.original,self.path.read_bytes())
        rollback=("project","repair","--json","--rollback",old)
        plan=json.loads(self.cli(*rollback))
        self.assertEqual(plan["state"],"prepared")
        self.cli(*rollback,"--apply",plan["plan_sha256"])
        self.cli("project","repair","--json","--resume",old,ok=False)
        again=self.migration()
        self.assertEqual(again["replaces_cancelled"],old)
        self.assertNotEqual(again["operation_sha256"],old)
        self.assertEqual(self.migration("--apply",old,ok=False)["error"],"stale_plan")
        self.assertTrue(self.migration("--apply",again["plan_sha256"])["written"])
        self.cli("project","repair","--json","--resume",old,ok=False)

    def test_registered_source_and_locator_disagree(self):
        body=b"\xff\xd8\xffsynthetic"
        self.make([["A5","Page 239","Z","1914","P1","ok","","","screenshot",
                    "different.jpg","clear","","stored.jpg",digest(body),"X",""]])
        (self.w/"stored.jpg").write_bytes(body)
        (self.w/"different.jpg").write_bytes(body+b"another")
        summary=self.migration("--session")
        self.assertFalse(summary["material_status"]["complete"])
        self.assertEqual(summary["material_status"]["broken_pins"],1)
        self.assertIn("A5",summary["missing_artifacts"])
        self.assertEqual(self.migration("--inspect","A5")["review"]["problem"],"local_reference_conflict")
        self.assertFalse(self.migration("--catalog","all")["ready"])

    def test_material_status_uses_identical_units_on_entry_and_review(self):
        body=b"\xff\xd8\xff" + b"example scan" * 10 + b"\xff\xd9"
        self.make([["A5","Different source","Book 81","1914","P1","ok","","","scan-download",
                    "document","clear","","page-020.jpg",digest(body),"Other",""]])
        first=json.loads(self.cli("project","open","--json"))
        visit=self.migration("--session")
        for key in ("verified","references","requires_review","shared_source_reviews","stale_decisions"):
            self.assertEqual(first["material_status"][key],visit["material_status"][key],key)
        self.assertEqual(visit["material_status"]["shared_source_reviews"],2)
        self.assertEqual(first["claim_status"],visit["claim_status"])
        self.assertEqual(visit["claim_status"]["total"],1)
        self.assertEqual(visit["claim_status"]["labeled_hypotheses"],1)
        self.assertFalse(visit["claim_status"]["kinship_verified"])

    def test_reading_work_is_separate_from_link_approvals(self):
        self.make([["A5","Printed register 71266611","71266611","1914","P1","ok","","",
                    "screenshot","https://example.invalid/?id=71266611","partial","","","","Other",""],
                   ["A6","Register copy","Book","1907","P1","ok","","","web-extract",
                    "older.txt","clear","","",digest(b"Another text"),"",""]])
        (self.w/"image-71266611-1.jpg").write_bytes(self.body+b"image")
        (self.w/"older.txt").write_bytes(b"Register copy from 1907")
        session=self.migration("--session","--brief")
        self.assertEqual(session["review_queue"],{"link_or_correction":1,"reading_before_use":1})
        self.assertEqual(session["human_required"],2)
        self.assertEqual({i["artifact_id"]:i["review_scope"] for i in session["attention"]},
                         {"A5":"reading_before_use","A6":"link_or_correction"})

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"atomic exchange")
    def test_preexisting_registered_image_and_two_unreadable_versions(self):
        first=b"\xff\xd8\xfforiginal"
        self.make([["A5","Ledger image 87142050","87142050","1914","P1","ok","","",
                    "screenshot","https://example.invalid/?id=87142050","poor","","stored.jpg",digest(first),"",""]])
        (self.w/"stored.jpg").write_bytes(first)
        for key in ("stored.jpg","new-87142050.jpg"):
            if key!="stored.jpg":
                (self.w/key).write_bytes(first+b"new")
            q=self.migration("--next")["review"]
            self.assertEqual([x["file"] for x in q["images"]],[key])
            argv=("--answer","A5",q["review_sha256"],"unreadable","--reviewer","reader")
            plan=self.migration(*argv,stdin="Unreadable")
            self.migration(*argv,"--apply",plan["plan_sha256"],stdin="Unreadable")
            self.assertIsNone(self.migration("--next")["review"])
        self.assertEqual(len(json.loads(self.rows()["A5"]["krk_review"])["offered_sha256"]),2)

    def test_shared_detail_and_clipped_person_dependencies(self):
        self.make([["A5","Ledger image 87142050","87142050","1914","P1","ok","","",
                    "screenshot","https://example.invalid/?id=87142050","poor","","","","",""]])
        image=self.w/"print-87142050.jpg"
        image.write_bytes(self.body+b"one")
        q=self.migration("--next")["review"]
        self.assertEqual(q["image_count"],1)
        self.assertEqual(q["choices"],["read","unclear","unreadable"])
        invalid=self.migration("--answer","A5","0"*64,"unreadable","--reviewer","owner",
                               stdin="Unclear handwriting",ok=False)
        self.assertEqual(invalid["error"],"stale_decision")
        self.assertNotIn("Unclear handwriting",json.dumps(invalid))

    def test_typed_conflict_keeps_previous_alternative(self):
        other=b"Earlier source summary"
        self.make([["A5","Other record","No. 111","1914","P1","ok","","","web-extract",
                    "other.txt","clear","","",digest(other),"",""],
                   ["A6","Earlier source","No. 222","1900","P2","ok","","","web-extract",
                    "earlier.txt","clear","","",digest(other),"",""]])
        (self.w/"other.txt").write_bytes(b"Other record 1914")
        (self.w/"earlier.txt").write_bytes(other)
        p=self.migration("--inspect","A5")["review"]
        self.assertEqual(p["choices"],["correct"])
        self.assertEqual(p["detail"]["also_declared_by"],["A6"])
        self.assertEqual(p["detail"]["prior_candidates"][0]["named_by"],["A6"])
        self.assertEqual(p["detail"]["proposed"]["content"]["year_lines"],1)
        self.assertEqual(self.original,self.path.read_bytes())

    def test_cached_print_only_and_bad_media(self):
        self.make([["A5","Page 8205371","8205371","1914","P2","ok","","",
                    "screenshot","https://example.invalid/8205371","poor","","","","",""]])
        (self.w/"image-8205371.jpg").write_bytes(b"this is not an image")
        self.assertFalse(self.migration("--inspect","A5")["review"]["images"])
        if sys.platform!="darwin":
            return
        engine=digest(Path(__file__).with_name("vision_local.swift").read_bytes()+os.uname().release.encode())
        location=self.w/".local-index"/"vision"
        location.mkdir(parents=True)
        cache=location/(digest((engine+self.pin).encode())+".json")
        cache.write_bytes(json.dumps(dict(revision=1,lines=[
            dict(text="Fictional page",confidence=.7,box=[0.,0.,.5,.4])])).encode())
        report=self.migration("--catalog","A2")
        self.assertEqual(report["cached_ocr"],1)
        self.assertNotIn("Fictional page",json.dumps(report))
        self.assertEqual(report["catalog"][0]["print_ocr"]["cache_sha256"],digest(cache.read_bytes()))
        cache.write_bytes(b"{}")
        self.assertEqual(self.migration("--catalog","A2")["catalog"][0]["print_ocr"]["state"],"invalid_cache")


class CatalogRules(unittest.TestCase):
    def test_archive_and_page_identity_required(self):
        from migration_catalog import match_sheet
        a=dict(source_title="7/8/9 sheet 20 43000251",independence_group="Archive-7-8-9-F20")
        self.assertTrue(match_sheet(a,dict(a,source_title="7-8-9 13-03-1914 sheet 020 43000251")))
        for value in ("7/8/9 sheet 20 43000252","8/8/9 43000251","7/8/9 sheet 25 43000251",
                      "7/8/9 sheet 20-30 43000251","1914-10-10 43000251","43000251",
                      "7/8/9 sheet 20,21 43000251","7/8/9 sheet 20 об. 43000251",
                      "7/8/9 sheet 20a 43000251","7/8/9 sheet 20 verso 43000251"):
            self.assertFalse(match_sheet(a,dict(a,source_title=value)),value)
        self.assertFalse(match_sheet(dict(a,source_url_or_path="https://example.invalid/77123456"),
                                     dict(a,source_url_or_path="https://example.invalid/77123457")))
        for side in (".об.","-об.",", об."," - об."," (а)"," [b]"," / verso"," / 21"," оборот"," - 21"," б.",
                     " обор.",", на обороте"," на об."," (на оборотной стороне)"," on the reverse"):
            self.assertFalse(match_sheet(a,dict(a,source_title="7/8/9 sheet 20"+side+" 43000251")),side)

    def test_conflicted_sheet_cannot_be_a_donor(self):
        from types import SimpleNamespace
        import migration_catalog
        a=dict(source_title="7/8/9 sheet 20 43000251",independence_group="Archive-7-8-9-F20")
        pin=digest(b"file")
        cat=dict(rows={"A1":a,"A2":a},conflicts={"A2":"digest_review"},defects=[],invalid_media=set(),
                 registered={"page.jpg":pin},holds=set())
        r=SimpleNamespace(ROOT=None,case_format={"lead_only":lambda row:False})
        app=SimpleNamespace(load=lambda *args:SimpleNamespace(artifact_pins=lambda *_:[("page.jpg",pin)]))
        self.assertFalse(migration_catalog.sheet_candidates(r,app,cat,"A1"))
        cat["conflicts"].clear()
        self.assertEqual(len(migration_catalog.sheet_candidates(r,app,cat,"A1")),1)

    def test_extensionless_sibling_cannot_cross_a_collection_boundary(self):
        from types import SimpleNamespace
        import case_format, migration_history, re
        key="older/registers/response"
        r=SimpleNamespace(UNSAFE_CARD=re.compile("never"),case_format=vars(case_format),
                          read=lambda *a,**k:self.fail("protected response read"))
        request=dict(line=3,path=key,sha256=digest(b"data"))
        for location in ("older","older/registers"):
            files={key,location+"/.krk-collection.json","older/registers/search-log.csv"}
            result=migration_history.proof(r,None,request,set(),{},"older/registers",files,set())
            self.assertEqual(result["state"],"outside_scope")

    def test_copy_count_never_increases_with_another_label(self):
        import case_format
        x,y=digest(b"one"),digest(b"two")
        records=[dict(independence_group="A",sha256=x),dict(independence_group="B",sha256=x.upper()),
                 dict(independence_group="B",sha256=y),dict(independence_group="C",sha256=y),
                 dict(independence_group="D",krk_copy_role="lead-only",sha256=y),
                 dict(independence_group="E",sha256=digest(b"three"))]
        self.assertEqual(case_format.physical_groups(records),[["A","B","C"],["E"]])
        reviewed=[dict(artifact_id=label,independence_group=label,krk_review=json.dumps(
            dict(schema=1,choice="read",artifact_id=label,files=[["page.jpg",x]]))) for label in ("F","G")]
        self.assertEqual(case_format.physical_groups(records+reviewed),[["A","B","C","F","G"],["E"]])

    def test_optimized_address_spans_preserve_exact_results(self):
        import reconcile
        for line in ("+http://example.invalid https://example.invalid http://foo.invalid/ab.",
                     " \u0130 ABC hTTps://x.invalid\nhttp://y.invalid",
                     "http_HTTP://example.invalid hTTP://a.invalid?q=http://t.invalid",
                     "(HttpS://example.invalid/a) <https://x.invalid/a> http://x.invalid"):
            self.assertEqual([m.span() for m in reconcile.address_spans(line)],
                             [m.span() for m in reconcile.ADDRESS.finditer(line)])

    def test_archive_binding_stops_on_byte_change(self):
        from migrate import Visit
        from types import SimpleNamespace
        app=SimpleNamespace(verified_archive=lambda r: (b"marker",b"pin"),
                            archive_digest=lambda r: b"pin")
        r=SimpleNamespace(ROOT=Path("/example"))
        visit=Visit(app,r.ROOT)
        self.assertEqual(visit.manifest(r),b"marker")
        self.assertEqual(visit.manifest(r),b"marker")
        app.archive_digest=lambda r:b"changed"
        with self.assertRaisesRegex(ValueError,"source archive changed"):
            visit.manifest(r)
