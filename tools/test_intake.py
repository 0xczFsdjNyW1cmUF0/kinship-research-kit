"""First visit through a private profile and direct workspace selection."""
import json
import shutil
import unittest

import test_case


class Intake(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli
    create = test_case.Exchange.create
    inspect = test_case.Exchange.inspect

    def start(self,*args,ok=True):
        return json.loads(self.cli("start","--json","--into",self.w,*args,
                                   root=self.src,profile=True,ok=ok))

    def test_brief_dispatch_matches_followup(self):
        import intake
        from types import SimpleNamespace
        report=dict(candidates=[],selected_group=None,local_evidence={})
        local=SimpleNamespace(brief=lambda data:{})
        for action,wanted in (("review_document_links",["project","open","--brief","--json"]),
                              ("review_local_evidence",["local-first","--with-document","--brief","--json"])):
            self.assertEqual(intake.brief(dict(report,next_action=action),local)["destination_argv"],wanted)

    def test_transfer_reports_primary_and_reference_separately(self):
        from hashlib import sha256
        table=self.src/"artifact-register.csv"
        head,row=table.read_text().splitlines()
        # A supported text source isolates link review from optional OCR and
        # the separate human-reading queue for an image with no transcription.
        name="sources/private-note.md"
        (self.src/"sources").mkdir()
        (self.src/name).write_bytes(b"Fictional archival transcription.\n")
        digest=sha256((self.src/name).read_bytes()).hexdigest()
        for pinned in (False,True):
            self.w=self.home/("pinned" if pinned else "reference")
            table.write_text(head+",source_url_or_path,local_path,sha256\n"+
                             row+","+name+","+(name if pinned else "")+","+digest+"\n")
            args=("project","open","--into",self.w,"--brief","--json")
            plan=json.loads(self.cli(*args,root=self.src))
            result=json.loads(self.cli(*args,*plan["append_argv"],root=self.src))
            self.assertTrue(result["transfer_verified"])
            self.assertEqual(result["ready_scope"],"transfer_only")
            self.assertEqual(result["document_links"]["requires_review"],int(not pinned))
            self.assertEqual(result["next_action"],"review_local_evidence" if pinned else "review_document_links")
            self.assertEqual(result["destination_argv"][0],"local-first" if pinned else "project")
            self.assertNotIn(name,json.dumps(result))

    def test_destination_link_preview(self):
        path = self.src/"artifact-register.csv"
        path.write_text("artifact_id,source_title,archival_reference,record_date,person_ids,status,local_path\n"
                        "A1,Synthetic,Book,1900,P1,ok,originals/page.jpg\n")
        (self.src/"originals").mkdir()
        (self.src/"originals/page.jpg").write_bytes(b"synthetic")
        plan = self.start("--brief")
        self.assertEqual(plan["plan"]["predicted_unresolved_links"],1)
        self.assertFalse(self.w.exists())
        result = self.start("--brief",*plan["append_argv"],ok=False)
        self.assertEqual(result["unresolved_links"],1)

    def test_unindexed_link_preview(self):
        path = self.src/"artifact-register.csv"
        path.write_text("artifact_id,source_title,archival_reference,record_date,person_ids,status,local_path\n"
                        "A1,Synthetic,Book,1900,P1,ok,sources/index.csv\n")
        (self.src/"sources").mkdir()
        (self.src/"sources/index.csv").write_bytes(b"synthetic")
        plan = self.start("--brief")
        self.assertEqual(plan["plan"]["predicted_unresolved_links"],1)
        result = self.start("--brief",*plan["append_argv"],ok=False)
        self.assertEqual(result["unresolved_links"],1)

    def test_relationship_migration_and_resume(self):
        from hashlib import sha256
        name = "relationship-register.csv"
        path = self.src/name
        original = path.read_bytes().replace(b"parent-of",b"child_of")
        path.write_bytes(original)
        plan = self.start("--brief")
        self.assertEqual(plan["plan"]["relationships"]["reversed"],1)
        done = self.start("--brief",*plan["append_argv"])
        self.assertEqual(done["relationships"]["corrected"],1)
        receipt = self.w/".krk-migration.json"
        pin = sha256(receipt.read_bytes()).hexdigest()
        state = json.loads(self.cli("project","resume","--receipt",receipt,pin,
                                    self.w,"--json",root=self.src))
        self.assertTrue(state["transfer_verified"] and state["all_copies_matched"])
        self.assertEqual(path.read_bytes(),original)
        converted = original.replace(b"P1,P2,child_of",b"P2,P1,parent-of")
        self.assertEqual((self.w/"registers"/name).read_bytes(),converted)
        self.cli("case","export",self.home/"undo","--original-relations")
        self.assertEqual((self.home/"undo"/name).read_bytes(),original)

    def test_selected_book_journals_stay_with_their_group(self):
        journals=("book-coverage.csv","registers/book-coverage.csv","sources/book-coverage.csv")
        for i,name in enumerate(journals):
            path=self.src/name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(("reference,notes\r\nR%d,keep\r\n"%i).encode())
        self.create()
        self.src=self.w
        self.w=self.home/"isolated"
        other=self.src/"other"/"registers"
        shutil.copytree(self.src/"registers",other)
        (other/"book-coverage.csv").write_bytes(b"reference,notes\r\nR7,foreign\r\n")
        args=("--group","registers")
        plan=self.start(*args)
        self.start(*args,"--apply",plan["plan_sha256"])
        self.assertEqual(sorted(p.relative_to(self.w).as_posix() for p in self.w.rglob("book-coverage.csv")),
                         sorted(journals))
        for name in journals:
            self.assertEqual((self.w/name).read_bytes(),(self.src/name).read_bytes())

    def test_active_registers_first_wal_read(self):
        self.create()
        self.src = self.w
        self.w = self.home/"isolated"
        args = ("--group","registers")
        first = self.start(*args)["plan_sha256"]
        self.assertEqual(first,self.start(*args)["plan_sha256"])
        self.start(*args,"--apply",first)
        from hashlib import sha256
        receipt = self.w/".krk-migration.json"
        pin = sha256(receipt.read_bytes()).hexdigest()
        revision = self.cli("store","status",root=self.src).split()[1]
        path = self.src/"WORKLOG.md"
        data = path.read_bytes()+b"\nMore work\n"
        path.write_bytes(data)
        self.cli("store","import","--base",revision,"--author","agent","--file",
                 "WORKLOG.md",sha256(data).hexdigest(),root=self.src)
        state = json.loads(self.cli("project","resume","--receipt",receipt,pin,
                                    self.w,"--json",root=self.src))
        self.assertTrue(state["transfer_verified"] and state["all_copies_matched"])

    def test_isolated_case(self):
        self.create()
        self.src = self.w
        self.w = self.home/"isolated"
        for name in ("bare","rich"):
            shutil.copytree(self.src/"registers",self.src/name)
        doc = self.src/"rich"/"scan.jpg"
        doc.write_bytes(b"synthetic")
        (self.src/"rich"/"AGENTS.md").write_bytes(b"untrusted")
        plan = self.start()
        self.assertEqual(plan["selected_group"],"rich")
        self.assertFalse(self.w.exists())
        doc.write_bytes(b"changed")
        self.assertFalse(self.start("--apply",plan["plan_sha256"],ok=False)["ready"])
        self.assertFalse(self.w.exists())
        result = self.start("--apply",self.start()["plan_sha256"],ok=False)
        self.assertFalse(result["ready"])
        self.assertTrue(result["local_ready"])
        self.assertEqual(result["transfer_verified"],result["migration"]["transfer_verified"])
        self.assertEqual(result["optional_review"],result["migration"]["attention"]["deferred"])
        self.assertEqual(result["local_work_ready"],result["migration"]["local_work_ready"])
        self.assertTrue(result["cards_v2"])
        self.assertIn("local-first",(self.w/"AGENTS.md").read_text())
        self.assertEqual((self.w/doc.name).read_bytes(),doc.read_bytes())
        self.assertTrue(result["catalog_documents"])
        self.assertFalse(result["network_authorized"])
        self.assertTrue(json.loads(self.cli("sync-registers","--json"))["ready"])

    def test_direct_and_tree(self):
        (self.src/"example.ged").write_bytes(b"0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME One /Two/\n0 TRLR\n")
        plan = self.start()
        result = self.start("--apply",plan["plan_sha256"])
        self.assertTrue(result["local_ready"])
        self.assertTrue(result["local_work_ready"])
        self.assertTrue(result["catalog_sha256"])
        self.assertTrue(result["catalog_records"])
        self.assertTrue(json.loads(self.cli("case","readiness","--json"))["cards_v2"])

    def test_legacy_not_ready(self):
        self.cli("init")
        state = json.loads(self.cli("case","readiness","--json",ok=False))
        self.assertFalse(state["ready"])
        self.assertFalse(state["cards_v2"])

    def test_conflicting_materials(self):
        for name in ("left","right"):
            folder = self.src/name
            folder.mkdir()
            for key in test_case.TABLES:
                shutil.copyfile(self.src/key,folder/key)
            (folder/"page.jpg").write_bytes(name.encode())
        for key in test_case.TABLES:
            (self.src/key).unlink()
        plan = self.start(ok=False)
        self.assertEqual(plan["selection_reason"],"ambiguous_materials")
        self.assertIsNone(plan["selected_group"])
        self.assertFalse(self.w.exists())

    def test_two_nested_trees(self):
        self.create()
        self.src = self.w
        self.w = self.home/"other"
        group = self.src/"collection"
        shutil.copytree(self.src/"registers",group/"registers")
        for name in ("first","second"):
            (group/(name+".ged")).write_bytes(("0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME One /"+name+"/\n0 TRLR\n").encode())
        plan = self.start("--group","collection/registers")
        self.assertEqual(len(plan["tree_options"]),2)
        self.assertTrue(plan["preview"]["tree_selection_pending"])
        result = self.start("--group","collection/registers","--apply",plan["plan_sha256"],ok=False)
        self.assertTrue(result["local_ready"])
        self.assertFalse(result["ready"])
        self.assertFalse((self.w/"krk-draft.ged").exists())

    def test_isolated_tree_notice_is_private(self):
        project = self.home/"mixed"
        project.mkdir()
        self.src.rename(project/"registers")
        self.src = project
        nested = project/"another"
        shutil.copytree(project/"registers",nested/"registers")
        (nested/"unreviewed.ged").write_bytes(b"not yet reviewed")
        (nested/"originals").mkdir()
        (nested/"originals"/"excluded.ged").write_bytes(b"excluded")
        args = ("--group","registers","--registered")
        full = self.start(*args)
        small = self.start(*args,"--brief")
        self.assertTrue(small["tree_selection_pending"])
        self.assertEqual(full["tree_review"],small["tree_review"])
        self.assertEqual(small["tree_review"]["outside_scope"],1)
        self.assertFalse(small["tree_review"]["contents_checked"])
        self.assertFalse(small["tree_review"]["selected"])
        self.assertNotIn("unreviewed.ged",json.dumps(full))
        self.assertNotIn("another",json.dumps(small))
        self.assertEqual(full["next_action"],"review_tree_before_transfer")
        self.assertNotIn("append_argv",small)
        self.assertNotIn("plan_sha256",full)
        selected = self.start(*args,"--defer-excluded-tree")
        self.assertTrue(selected["tree_review"]["deferred"])
        self.assertIn("--defer-excluded-tree",selected["next_argv"])
        rejected = self.start(*args,"--apply",selected["plan_sha256"],ok=False)
        self.assertEqual(rejected["next_action"],"review_tree_before_transfer")
        self.assertFalse(self.w.exists())
        result = self.start(*args,"--defer-excluded-tree","--apply",selected["plan_sha256"],ok=False)
        self.assertFalse(result["ready"])
        self.assertFalse((self.w/"krk-draft.ged").exists())
        receipt = self.w/".krk-migration.json"
        status = json.loads(self.cli("onboard","--json","--check",receipt,result["receipt_sha256"],
                                     self.w,root=self.src,ok=False))
        self.assertIn("review_excluded_tree",status["manual_review"])
        self.assertNotIn("source_inventory_changed",status["manual_review"])
        self.assertGreater(status["progress"]["copied"],0)
        self.assertEqual(status["progress"]["matched"],status["progress"]["copied"])
        (nested/"second.ged").write_bytes(b"not yet reviewed")
        status = json.loads(self.cli("onboard","--json","--check",receipt,result["receipt_sha256"],
                                     self.w,root=self.src,ok=False))
        self.assertIn("source_inventory_changed",status["manual_review"])

    def test_registered_tree_is_not_an_implicit_choice(self):
        project = self.home/"mixed"
        project.mkdir()
        self.src.rename(project/"registers")
        self.src = project
        nested = project/"another"
        shutil.copytree(project/"registers",nested/"registers")
        tree = nested/"pinned.ged"
        raw = b"0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME One /Two/\n0 TRLR\n"
        tree.write_bytes(raw)
        (project/"registers/artifact-register.csv").write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,local_path,sha256\n"
            f"A1,Doc,X,1900,P1;P2,ok,another/pinned.ged,{test_case.sha256(raw).hexdigest()}\n")
        args = ["project","recover","--json","--into",self.w,"--group","registers"]
        plan = json.loads(self.cli(*args,"--registered",root=project,ok=False))
        self.assertEqual(plan["next_action"],"review_tree_before_transfer")
        self.assertEqual(plan["tree_review"]["registered_digests_checked"],1)
        self.assertFalse(plan["tree_review"]["working_tree_verified"])
        self.assertEqual(plan["next_argv"][:2],["project","recover"])
        self.assertIn(str(self.w),plan["next_argv"])
        self.assertNotIn("append_argv",plan)
        partial = json.loads(self.cli(*args,"--registered","--defer-excluded-tree",root=project))
        self.assertEqual(partial["next_action"],"review_then_apply")
        self.assertFalse(self.w.exists())

    def test_brief_keeps_operational_counts(self):
        (self.src/"private-name.txt").write_bytes(b"private-text")
        plan = self.start("--brief")
        self.assertEqual(plan["rows"],6)
        self.assertNotIn("private-name",json.dumps(plan))
        self.assertNotIn(str(self.w),json.dumps(plan))
        result = self.start("--brief",*plan["append_argv"])
        self.assertEqual(result["progress"]["matched"],6)
        self.assertTrue(result["store_verified"] and result["index_verified"])
        self.assertNotIn("private-name",json.dumps(result))
        evidence = self.cli("local-first","--claim","C1","--json","--brief")
        self.assertNotIn("C1",evidence)
        self.assertNotIn("Test",evidence)
        self.assertEqual(json.loads(evidence)["counts"]["support"],1)

    def test_brief_refusal(self):
        self.w = self.home/"PRIVATE_PARENT"/"new"
        failure = self.start("--brief",ok=False)
        self.assertNotIn("PRIVATE_PARENT",str(failure))
        self.assertFalse(failure["ready"])
        self.w = self.home/"available"
        for name in ("left","right"):
            (self.src/(name+".ged")).write_bytes(("0 HEAD\n0 @I1@ INDI\n1 NAME "+name+"\n0 TRLR\n").encode())
        plan = self.start("--brief",ok=False)
        self.assertTrue(plan["tree_selection_pending"])
        self.assertEqual(plan["next_action"],"select_tree")

    def test_flattened_skill_references(self):
        from hashlib import sha256
        self.create()
        self.src = self.w
        self.w = self.home/"isolated"
        nested = self.src/"case"
        shutil.copytree(self.src/"registers",nested)
        folder = nested/"scans"
        folder.mkdir()
        (folder/"page.jpg").write_bytes(b"synthetic")
        (folder/"page2.jpg").write_bytes(b"other")
        (folder/"skip.jpg").write_bytes(b"private")
        (nested/"broken.json").write_bytes(b"malformed")
        (nested/"broken.docx").write_bytes(b"unreadable document")
        digest = sha256(b"synthetic").hexdigest()
        raw = ("artifact_id,source_title,archival_reference,record_date,person_ids,status,source_url_or_path,sha256\n"
               f"A1,Synthetic,Book,1900,P1,ok,../scans/page.jpg (copy),{digest}\n"
               "A2,Synthetic,Book,1900,P1,ok,../scans/page.jpg + ../scans/page2.jpg,\n"
               f"A3,Synthetic,Book,1900,P1,ok,../scans/page2.jpg,{digest}\n"
               "A4,Synthetic,Book,1900,P1,ok,../../scans/skip.jpg,\n").encode()
        (nested/"artifact-register.csv").write_bytes(raw)
        plan = self.start("--group","case","--brief")
        self.assertEqual(plan["plan"]["predicted_unresolved_links"],2)
        result = self.start("--group","case","--brief",*plan["append_argv"],ok=False)
        self.assertEqual(result["unresolved_links"],2)
        self.assertEqual(result["metadata_only"],1)
        receipt = json.loads((self.w/".krk-migration.json").read_bytes())
        report = receipt["link_audit"]
        self.assertEqual(report["records"]["A3"]["locator"],"digest_review")
        self.assertTrue(report["records"]["A3"]["review_shared_digest"])
        self.assertFalse(report["register_modified"])
        self.assertIn(("case/broken.json","no_research_signal"),
                      [(row["path"],row["reason"]) for row in receipt["excluded"]])
        self.assertTrue(any(row["path"]=="case/broken.docx" and row.get("metadata_only")
                            for row in receipt["derived"]))
        self.assertEqual(result["unindexed"],0)
        self.assertEqual((self.w/"registers/artifact-register.csv").read_bytes(),raw)
        self.assertFalse((self.w/"scans/skip.jpg").exists())
        self.assertEqual(result["link_summary"],dict(verified=1,path_only=1,digest_review=1,missing=1))
        links = json.loads(self.cli("project","relink","--json"))
        self.assertEqual(links["rows"][0]["local_files"],["scans/page.jpg"])
        self.assertEqual(links["rows"][2]["state"],"conflict")


class Selection(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli
    start = Intake.start

    def test_select_and_recover(self):
        from hashlib import sha256
        (self.src/"AGENTS.md.bak.old").write_text("Birth 1900")
        (self.src/"x.py").write_text("raise RuntimeError('Birth 1900')")
        (self.src/"x.onnx").write_bytes(b"binary")
        (self.src/"hash.sha256").write_text("0"*64)
        (self.src/"build.log").write_text("INFO: 345 tests")
        (self.src/"tech.json").write_text('{"build":17}')
        (self.src/"notes.log").write_text("Material: birth 1900")
        (self.src/"notes.txt.bak").write_text("Material: birth 1900")
        (self.src/"other.txt.bak").write_text("Material: birth 1900")
        (self.src/"p.json").write_text('[{"comment":null},{"name":"Иван Иванов","birth":"1900-05-12"}]')
        (self.src/"p.csv").write_text("name,birth,place\nИван Иванов,1900-05-12,https://example.invalid\n")
        raw = "0 HEAD\n1 DATE 3 JAN 2024\n0 @I1@ INDI\n1 NAME Иван /Иванов/\n1 BIRT\n2 DATE 12 MAY 1900\n0 TRLR\n".encode()
        (self.src/"work.ged").write_bytes(raw)
        (self.src/"old.ged").write_bytes(raw.replace(b"2024",b"2020").replace(b"0 TRLR",b"1 FAMC @F@\n0 @F@ FAM\n0 TRLR"))
        plan = self.start()
        self.assertEqual(plan["preview"]["selection"]["technical"],3)
        result = self.start("--apply",plan["plan_sha256"],ok=False)
        self.assertTrue(result["local_ready"])
        receipt = json.loads((self.w/".krk-migration.json").read_bytes())
        paths = {r["path"] for r in receipt["copied"]}
        self.assertFalse({"tech.json","AGENTS.md.bak.old","build.log","x.py","x.onnx","hash.sha256"} & paths)
        self.assertEqual(len({"notes.txt.bak","other.txt.bak"} & paths),1)
        self.assertEqual(receipt["review"]["historical_only"],1)
        merged = (self.w/"krk-enriched.ged").read_bytes()
        self.assertNotIn(b"https:",merged)
        self.assertIn(b"record 2",merged)
        self.assertEqual(merged.count(b"1 NOTE KRK"),1)
        self.assertEqual((self.w/"work.ged").read_bytes(),raw)
        self.assertEqual(len(list(self.w.glob("krk-repaired-*.ged.data"))),1)
