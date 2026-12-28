"""Reviewed candidate sources. Synthetic, entirely local."""
import csv
import hashlib
import json
import os
import sys
import unittest

import test_case


class ReconcileFixture:
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli
    create = test_case.Exchange.create
    inspect = test_case.Exchange.inspect

    def fixture(self, *, status="lead-only"):
        names = ("artifact_id,source_title,archival_reference,record_date,person_ids,status,"
                 "local_path,sha256,source_url_or_path,summary,captured_at,legibility")
        base = ["A1","Городские вести 1912","Книга 231","1912","P1",status,"","",
                "https://example.invalid/page/231","Выписка из книги города","2024-01-03","good"]
        with (self.src/"artifact-register.csv").open("w",newline="",encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(names.split(","))
            writer.writerow(base)
            writer.writerow(["A2","Новая запись 481","Книга 481","1901","P1","lead-only","","",
                             "https://example.invalid/post/481 (copy)","Подлинная выписка","2024-01-03","good"])
            writer.writerow(["A3","Старая выписка","Книга 33","1901","P1","ok","","",
                             "https://example.invalid/post/33","","","poor"])
            writer.writerow(["A4","Подборка 234","Книга 14","1911","P1","ok","","",
                             "local: volume-check.jsonl (3 записи)","Подборка строк","2024-01-03","good"])
        self.create()
        h = self.w / "PrivateGroup"
        h.mkdir()
        (h/"search-log.csv").write_bytes((self.src/"search-log.csv").read_bytes())
        (h/"new.txt").write_text("https://example.invalid/page/231\nГородские вести 1912, Книга 231\n",encoding="utf-8")
        (h/"poor.txt").write_text("https://example.invalid/post/33 Старая выписка Книга 33",encoding="utf-8")
        (h/"different.txt").write_text("https://example.invalid/page/2310 Городские вести 1912",encoding="utf-8")
        (h/"volume-check-20240103.jsonl").write_text('{"n":234}\n{"n":238}\n{"n":239}\n',encoding="utf-8")
        (self.w/"page.html").write_bytes('<meta charset="windows-1251"><title>Новая запись 481</title>'
            '<p>https://example.invalid/post/481 Книга 481</p>'.encode("cp1251"))
        return h

    def run_match(self,*args,**kw):
        raw = self.cli("project","reconcile","--json","--brief",*args,**kw)
        for word in ("PrivateGroup","https://","page.html","new.txt","Traceback","volume-check","Город"):
            self.assertNotIn(word,raw)
        return json.loads(raw)

    def previous_media(self,body=b"\x89PNG\r\n\x1a\noriginal",*,legibility="good",duplicate=False,ref="Книга 1",
                       scoped=False,other_locator=None):
        digest = hashlib.sha256(body).hexdigest()
        names = ("artifact_id,source_title,archival_reference,record_date,person_ids,status,"
                 "local_path,sha256,source_url_or_path,legibility")
        with (self.src/"artifact-register.csv").open("w",newline="",encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            if scoped:
                token = "1"*64
                writer.writerow(names.replace("local_path,","").split(",")+["access_notes"])
                writer.writerow(["A1","Город",ref,"1912","P1","lead-only",digest,"lost.png",legibility,
                                 f"source_key={token}; snapshot=sources/manual/{token}.json; sha256_of=lost.png"])
            else:
                writer.writerow(names.split(","))
                writer.writerow(["A1","Город",ref,"1912","P1","lead-only","",digest,"lost.png",legibility])
            if duplicate:
                writer.writerow(["A2","Новая","Книга 2","1912","P1","ok","",digest,"second.png","good"])
            elif other_locator:
                writer.writerow(["A2","Новая","Книга 2","1912","P1","ok","","",other_locator,"good"])
        self.create()
        old = self.w/"PrivateGroup"
        image = old/"saved"/"file.png"
        image.parent.mkdir(parents=True)
        for key in test_case.TABLES:
            (old/key).write_bytes((self.w/"registers"/key).read_bytes())
        image.write_bytes(body)
        return old,image,["--pinned-copy",image.relative_to(self.w).as_posix(),digest]


class Reconcile(ReconcileFixture, unittest.TestCase):
    def test_scoped_local_digest_cannot_be_moved_to_another_path(self):
        _,image,args = self.previous_media(scoped=True)
        register = self.w/"registers/artifact-register.csv"
        before = register.read_bytes()
        self.assertNotIn(b"local_path",before)
        self.run_match(*args,ok=False)
        self.run_match(*args,"--line","2",ok=False)
        dest = self.w/"renamed.png"
        dest.write_bytes(image.read_bytes())
        def direct(path,ok):
            change = dict(artifact_id="A1",file=path,sha256=args[-1],basis="same_digest")
            request = dict(schema=1,author="tester",revision=int(self.cli("store","status").split()[1]),changes=[change])
            file = self.home/"pin.json"
            file.write_bytes(json.dumps(request).encode())
            self.cli("project","repair","--request",file,hashlib.sha256(file.read_bytes()).hexdigest(),"--json",ok=ok)
        direct(dest.name,False)
        dest.rename(self.w/"lost.png")
        direct("lost.png",True)
        self.assertEqual(register.read_bytes(),before)
        self.assertFalse(list(self.w.glob("recovered-*")))
        self.assertFalse(list((self.w/".research-archive").glob("repair-*")))

    def test_pinned_copy_rejects_drift_foreign_and_unreviewed_bytes(self):
        old,image,args = self.previous_media()
        args += ["--line","2"]
        plan = self.run_match(*args)
        before = image.read_bytes()
        image.write_bytes(b"changed")
        self.run_match(*args,"--apply",plan["plan_sha256"],ok=False)
        image.write_bytes(before)
        history = old/"search-log.csv"
        history.write_bytes(history.read_bytes().replace(b"Demo",b"Old goal"))
        self.run_match(*args,"--apply",plan["plan_sha256"],ok=False)
        self.assertFalse(list(self.w.glob("recovered-*")))
        for key in ("person-register.csv","claims-register.csv","relationship-register.csv","artifact-register.csv"):
            index = old/key
            orig = index.read_bytes()
            index.write_bytes(orig.replace(args[2].encode(),b"f"*64) if key=="artifact-register.csv" else orig+b"\n")
            self.run_match(*args,ok=False)
            index.write_bytes(orig)
        self.run_match(*args[:2],"0"*64,ok=False)
        self.run_match(*args,"--from-group","g-0000000000000000",ok=False)
        for marker in (old/".krk-collection.json",image.parent/"other.ged",old/"registers"/"person-register.csv"):
            marker.parent.mkdir(exist_ok=True)
            marker.write_bytes(b"")
            self.run_match(*args,ok=False)
            marker.unlink()

    def test_pinned_copy_rejects_suspect_hash(self):
        _,_,args = self.previous_media(duplicate=True)
        self.run_match(*args,ok=False)

    def rejected_media(self,args,expected,*,profile=False):
        result = self.run_match(*args,ok=False,profile=profile)
        self.assertEqual(result["error"],"pinned_copy_locator_conflict")
        self.assertEqual(result["line"],2)
        if expected==["selected_name_cited_elsewhere"]:
            self.assertEqual(result["next_action"],"compare_records_and_verify_file_origin")
        self.assertEqual(result["locator_conflicts"],expected)
        self.assertFalse(result["written"] or result["proposals"] or result["plan_sha256"])
        self.assertFalse(result["network_authorized"])
        self.assertNotIn("lost.png",str(result))
        self.assertFalse(list(self.w.glob("recovered-*")))
        self.assertFalse(list((self.w/".research-archive").glob("repair-*")))

    def test_pinned_locator_conflict_during_review(self):
        old,image,args = self.previous_media()
        register = self.w/"registers/artifact-register.csv"
        original = register.read_bytes()
        args += ["--line","2"]
        other = old/"elsewhere"
        other.mkdir()
        (other/"person-register.csv").write_bytes(b"nested case")
        (other/"lost.png").write_bytes(b"unrelated")
        plan = self.run_match(*args)
        self.assertTrue(plan["plan_sha256"])
        for folder in (old,self.w):
            contender = folder/"LOST.PNG"
            contender.write_bytes(b"unreviewed namesake")
            self.rejected_media(args+["--apply",plan["plan_sha256"]],["named_copy_present"])
            self.assertEqual(register.read_bytes(),original)
            self.assertEqual(contender.read_bytes(),b"unreviewed namesake")
            contender.unlink()
        self.assertEqual(self.run_match(*args)["plan_sha256"],plan["plan_sha256"])

    def test_pinned_locator_shortened_name_and_other_digest(self):
        old,image,args = self.previous_media(other_locator="../old/снимок…png + фрагмент...jpg")
        moving = image.with_name("СНИМОК-12.png")
        image.rename(moving)
        args[1] = moving.relative_to(self.w).as_posix()
        self.rejected_media(args,["selected_name_cited_elsewhere"],profile=True)
        (old/"lost.png").write_bytes(b"\x89PNG\r\n\x1a\nnot the hashed file")
        self.rejected_media(args+["--line","2"],["named_copy_present","selected_name_cited_elsewhere"])
        history = json.loads(self.cli("sync-registers","--all","--into",self.home/"groups",
                                      "--recover-from",old.name,"--json"))
        matched = {m["path"]:m["matches"] for m in history["historical_recovery"]["materials"]}
        self.assertEqual(matched[args[1]]["A1"]["state"],"review_conflict")
        self.assertEqual(matched[args[1]]["A2"]["state"],"review_candidate")

    def test_pinned_locator_other_artifact_named_in_old_only(self):
        old,_,args = self.previous_media(other_locator="other.png")
        backup = old/"artifact-register.csv"
        backup.write_bytes(backup.read_bytes().replace(b"other.png",b"../elsewhere/file.png (copy)"))
        self.rejected_media(args,["selected_name_cited_elsewhere"])
        history = json.loads(self.cli("sync-registers","--all","--into",self.home/"groups",
                                      "--recover-from",old.name,"--json"))
        material, = history["historical_recovery"]["materials"]
        self.assertEqual(material["matches"]["A1"]["state"],"review_conflict")

    def test_pinned_locator_two_named_files_in_one_older_case(self):
        old,image,args = self.previous_media()
        named = image.with_name("lost.png")
        image.rename(named)
        args[1] = named.relative_to(self.w).as_posix()
        self.assertEqual(self.run_match(*args)["proposals"][0]["line"],2)
        (old/"lost.png").write_bytes(b"\x89PNG\r\n\x1a\nnamed original")
        self.rejected_media(args,["named_copy_present"])
        history = json.loads(self.cli("sync-registers","--all","--into",self.home/"groups",
                                      "--recover-from",old.name,"--json"))
        matched = {m["path"]:m["matches"] for m in history["historical_recovery"]["materials"]}
        self.assertEqual(matched[args[1]]["A1"]["state"],"review_conflict")

    def test_pinned_locator_spaces_in_other_record(self):
        _,image,args = self.previous_media(other_locator="../old/Снимок экрана 1911…png")
        competing = image.with_name("Снимок экрана 1911-08.png")
        image.rename(competing)
        args[1] = competing.relative_to(self.w).as_posix()
        self.rejected_media(args,["selected_name_cited_elsewhere"])
        different = image.with_name("1911-08.png")
        competing.rename(different)
        args[1] = different.relative_to(self.w).as_posix()
        self.assertEqual(self.run_match(*args)["proposals"][0]["line"],2)

    def test_pinned_locator_list_inside_annotation(self):
        old,image,args = self.previous_media(other_locator="folder (print-01…png, case-009...png, print-03…png)")
        selected = image.with_name("case-009A.png")
        image.rename(selected)
        args[1] = selected.relative_to(self.w).as_posix()
        self.rejected_media(args,["selected_name_cited_elsewhere"])
        (old/"lost.png").write_bytes(b"named page")
        self.rejected_media(args,["named_copy_present","selected_name_cited_elsewhere"])

    def test_pinned_locator_direct_repair_must_not_relabel_media(self):
        _,image,args = self.previous_media(other_locator="scan.png")
        change = dict(artifact_id="A1",file="scan.png",sha256=args[-1],basis="same_digest")
        found = self.w/change["file"]
        found.write_bytes(image.read_bytes())
        request = dict(schema=1,author="tester",revision=int(self.cli("store","status").split()[1]),changes=[change])
        def direct(ok):
            file = self.home/"pin.json"
            file.write_bytes(json.dumps(request).encode())
            self.cli("project","repair","--request",file,hashlib.sha256(file.read_bytes()).hexdigest(),"--json",ok=ok)
        direct(False)
        change["file"] = "renamed.png"
        found.rename(self.w/change["file"])
        direct(True)
        (self.w/"lost.png").write_bytes(b"different original")
        direct(False)
        change.update(basis="human_correction",reviewer="curator",reason="images compared",
                      previous_sha256=args[-1])
        direct(True)

    def test_pinned_copy_rejects_scan_hold(self):
        _,_,args = self.previous_media(legibility="unreadable")
        self.run_match(*args,ok=False)

    def test_pinned_copy_checks_media_signature(self):
        _,_,args = self.previous_media(b"Not a scanned document")
        self.run_match(*args,ok=False)

    def test_pinned_copy_excludes_reserved_media_folder(self):
        old,image,args = self.previous_media()
        folder = old/"GEDCOM-WORKING"
        image.parent.rename(folder)
        self.run_match(args[0],(folder/image.name).relative_to(self.w).as_posix(),args[2],ok=False)

    def test_pinned_copy_respects_unresolved_frame(self):
        _,_,args = self.previous_media(ref="Ф. 71 оп. 2 д. 25 кадр 8")
        name = "71-2-25-frame008.png"
        body = b"\x89PNG\r\n\x1a\nanother image"
        (self.w/name).write_bytes(body)
        self.cli("scan-review","flag",name,hashlib.sha256(body).hexdigest(),
                 "--resource","demo","--locator","Volume 25","--range","8","--author","writer","--json",
                 stdin="Unclear line on the original. Check the original spelling.")
        self.run_match(*args,"--line","2",ok=False)
        self.assertFalse(list(self.w.glob("recovered-*")))

    def test_review_authorized_text_together_before_choosing_a_copy(self):
        first = self.fixture()
        second = self.w/"Notes"
        second.mkdir()
        (second/"search-log.csv").write_bytes((first/"search-log.csv").read_bytes())
        preferred = second/"letter.txt"
        preferred.write_bytes(b"URL: "+(first/"new.txt").read_bytes())
        other = self.w/"Dry"
        other.mkdir()
        (other/"search-log.csv").write_bytes((first/"search-log.csv").read_bytes())
        held = self.w/"before"/"Old"
        held.mkdir(parents=True)
        (held/"search-log.csv").write_bytes((first/"search-log.csv").read_bytes())
        (held/"note.txt").write_bytes(preferred.read_bytes()+b" restricted")
        raw = self.cli("project","reconcile","--json",profile=True)
        initial = json.loads(raw)
        self.assertEqual([x["line"] for x in initial["proposals"]],[3])
        self.assertNotIn("Old",raw)
        scope = initial["text_scope"]
        self.assertEqual(scope["eligible_groups"],2)
        self.assertEqual(scope["selected_groups"],0)
        self.assertEqual(scope["unselected_files"],5)
        self.assertEqual(scope["groups_without_eligible_text"],1)
        self.assertEqual(scope["excluded_register_groups"],1)
        self.assertFalse(scope["same_case_required"])
        self.assertTrue(scope["cross_group_leads_only"])
        self.assertEqual(initial["next_action"],"review_authorized_text_groups_together")
        offers = {item["group"]:item for item in initial["sources"]}
        self.assertEqual(set(offers),{"PrivateGroup","Notes"})
        self.assertEqual(offers["Notes"]["register_names"],"partial")
        args = ("--from-group",offers["PrivateGroup"]["id"])
        partial = self.run_match(*args)
        self.assertEqual(partial["text_scope"]["unselected_groups"],1)
        self.assertEqual(partial["text_scope"]["unselected_files"],1)
        self.assertNotIn("if_all_authorized_preview_argv",partial["text_scope"])
        self.assertFalse(partial["written"])
        self.assertEqual(partial["proposals"][0]["sha256"],hashlib.sha256((first/"new.txt").read_bytes()).hexdigest())
        partial_plan = self.run_match(*args,"--line","2")
        preview = scope["if_all_authorized_preview_argv"]
        self.assertEqual(preview,["project","reconcile","--json"]+
                         [a for item in initial["sources"] for a in ("--from-group",item["id"])])
        together = json.loads(self.cli(*preview))
        self.assertEqual(together["text_scope"]["unselected_groups"],0)
        self.assertNotIn("if_all_authorized_preview_argv",together["text_scope"])
        self.assertFalse(together["coverage_inferred"] or together["written"])
        self.assertEqual(together["proposals"][0]["sha256"],hashlib.sha256(preferred.read_bytes()).hexdigest())
        self.assertEqual(together["proposals"][0]["other_candidates"],1)
        self.assertTrue(together["proposals"][0]["lead_only"])
        self.cli(*preview,"--line","2","--apply",partial_plan["plan_sha256"],ok=False)
        self.assertFalse(list(self.w.glob("recovered-*")))

    def test_text_selection_respects_collections_at_and_above_registers(self):
        first = self.fixture()
        second = self.w/"Separate"/"Sub"
        second.mkdir(parents=True)
        third = self.w/"Untouched"/"registers"
        third.mkdir(parents=True)
        for folder in (second,third):
            (folder/"search-log.csv").write_bytes((first/"search-log.csv").read_bytes())
        (second/"note.txt").write_bytes((first/"new.txt").read_bytes())
        (third.parent/"sibling.txt").write_bytes((first/"new.txt").read_bytes())
        initial = self.run_match()
        self.assertEqual(len(initial["sources"]),3)
        for folder in (first,second.parent,third):
            (folder/".KrK-collection.json").write_bytes(b"{}")
        excluded = json.loads(self.cli("project","reconcile","--json"))
        self.assertFalse(excluded["sources"])
        self.assertNotIn("if_all_authorized_preview_argv",excluded["text_scope"])
        self.assertEqual(excluded["text_scope"]["protected_groups"],3)
        self.assertEqual(excluded["text_scope"]["groups_without_eligible_text"],0)
        self.assertEqual([x["line"] for x in excluded["proposals"]],[3])
        for source in initial["sources"]:
            self.run_match("--from-group",source["id"],ok=False)

    def test_selected_text_root_and_byte_coverage(self):
        first = self.fixture()
        registers = first/"registers"
        registers.mkdir()
        (first/"search-log.csv").rename(registers/"search-log.csv")
        (first/"too-large.txt").touch()
        with (first/"too-large.txt").open("wb") as stream:
            stream.truncate(8*1024**2+1)
        start = json.loads(self.cli("project","reconcile","--json"))
        item, = start["sources"]
        self.assertEqual((item["group"],item["text_root"]),("PrivateGroup/registers","PrivateGroup"))
        self.assertEqual(item["hashed_files"],0)
        self.assertEqual(start["text_scope"]["unselected_files"],5)
        result = self.run_match("--from-group",item["id"],profile=True)
        scope = result["text_scope"]
        self.assertEqual((scope["selected_files"],scope["selected_hashed_files"]),(5,4))
        self.assertEqual(result["scanned"],scope["active_hashed_files"]+scope["selected_hashed_files"])
        self.assertEqual(result["sources"][0]["hashed_files"],4)
        self.assertEqual(result["skipped"]["oversize"],1)
        self.assertFalse(result["coverage_inferred"])

    def test_foreign_text_does_not_inherit_documented_status(self):
        self.fixture(status="ok")
        group = self.run_match()["sources"][0]["id"]
        args = ("--from-group",group,"--line","2")
        preview = self.run_match(*args,profile=True)
        self.assertTrue(preview["proposals"][0]["lead_only"])
        self.assertEqual(preview["text_scope"]["selected_groups"],1)
        if sys.platform in ("darwin","linux"):
            result = self.run_match(*args,"--apply",preview["plan_sha256"])
            self.assertTrue(result["backup_verified"])
            with (self.w/"registers/artifact-register.csv").open(encoding="utf-8-sig") as src:
                row = next(csv.DictReader(src))
            self.assertEqual((row["status"],row["krk_copy_role"]),("ok","lead-only"))

    def test_pinned_media_never_offer_text_expansion(self):
        folder,_,opts = self.previous_media()
        (folder/"text.txt").write_text("Local notes",encoding="utf-8")
        screen = json.loads(self.cli("project","reconcile","--json"))
        self.assertEqual(screen["sources"][0]["register_names"],"complete")
        self.assertIn("if_all_authorized_preview_argv",screen["text_scope"])
        result = json.loads(self.cli("project","reconcile","--json",*opts))
        self.assertNotIn("text_scope",result)
        self.assertEqual(result["proposals"][0]["basis"],"same_digest")

    def test_scope_and_conflicts(self):
        h = self.fixture()
        local = self.run_match(profile=True)
        self.assertEqual([x["line"] for x in local["proposals"]],[3])
        self.assertFalse(local["written"])
        self.assertIsNone(local["plan_sha256"])
        selector = local["sources"][0]["id"]
        opts = ("--from-group",selector)
        scoped = self.run_match(*opts)
        self.assertEqual([x["line"] for x in scoped["proposals"]],[2,3,5])
        self.assertEqual(scoped["scan_holds"],1)
        self.assertFalse(scoped["coverage_inferred"])
        self.assertEqual(scoped["proposals"][-1]["basis"],"log_identity")
        self.run_match("--from-group","g-0000000000000000",ok=False)
        self.run_match(*opts,"--line","4",ok=False)
        self.run_match(*opts,"--apply","0"*64,ok=False)
        selected = self.run_match(*opts,"--line","2")
        before = (self.w/"registers/artifact-register.csv").read_bytes()
        (h/"new.txt").write_bytes(b"changed")
        self.run_match(*opts,"--line","2","--apply",selected["plan_sha256"],ok=False)
        self.assertEqual(before,(self.w/"registers/artifact-register.csv").read_bytes())
        self.assertFalse(list(self.w.glob("recovered-*")))

    def test_apply_and_rollback(self):
        h = self.fixture()
        (h/"new.txt").write_bytes((h/"new.txt").read_bytes()+"Село Чужое, волость 1842\n".encode())
        before = (self.w/"registers/artifact-register.csv").read_bytes()
        local = self.run_match()
        args = ("--from-group",local["sources"][0]["id"],"--line","2","--line","3","--line","5")
        plan = self.run_match(*args)
        if sys.platform not in ("darwin","linux"):
            self.run_match(*args,"--apply",plan["plan_sha256"],profile=True,ok=False)
            self.assertEqual((self.w/"registers/artifact-register.csv").read_bytes(),before)
            self.assertFalse(list(self.w.glob("recovered-*")))
            return
        result = self.run_match(*args,"--apply",plan["plan_sha256"],profile=True)
        self.assertTrue(result["backup_verified"] and result["written"])
        self.assertEqual(result["changed"],3)
        self.assertEqual(result["operation_sha256"],plan["operation_sha256"])
        with (self.w/"registers/artifact-register.csv").open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[3]["krk_copy_role"],"lead-only")
        self.assertEqual(rows[3]["status"],"ok")
        for index in (0,1,3):
            loc = self.w/rows[index]["local_path"]
            self.assertEqual(hashlib.sha256(loc.read_bytes()).hexdigest(),rows[index]["sha256"])
            self.assertNotIn(h,loc.parents)
        self.assertEqual(rows[1]["local_path"],"page.html")
        self.assertEqual(rows[2]["local_path"],"")
        self.assertEqual(rows[0]["status"],"lead-only")
        self.assertFalse(self.run_match()["proposals"])
        self.run_match(*args,"--apply",plan["plan_sha256"],ok=False)
        back = ["project","repair","--json","--rollback",result["operation_sha256"]]
        pin = json.loads(self.cli(*back))["plan_sha256"]
        self.cli(*back,"--apply",pin)
        self.assertEqual((self.w/"registers/artifact-register.csv").read_bytes(),before)
        self.assertTrue((h/"new.txt").is_file())
        self.assertNotIn("Чужое",self.cli("project","places","--discover","--documents","--json"))

    def test_exact_urls_conservative_boundaries_and_secrets(self):
        h = self.fixture()
        for i,name in enumerate(("Person-register.csv","Registers/CLAIMS-REGISTER.csv",
                                 ".krk-collection.json","test.ged")):
            path = self.w / ("other"+str(i))
            (path/name).parent.mkdir(parents=True)
            (path/name).write_bytes(b"")
            (path/"copy.txt").write_bytes((h/"new.txt").read_bytes())
        def lines():
            return [x["line"] for x in self.run_match()["proposals"]]
        self.assertNotIn(2,lines())
        index = self.w/"index.html"
        for suffix in (";version=234",")",".",""):
            index.write_text('<a href="https://example.invalid/page/231'+suffix+'">Городские вести</a>',
                             encoding="utf-8")
            self.assertNotIn(2,lines())
        index.unlink()
        for marker in ("client_secret","refresh_token","pwd","session"):
            (self.w/"copy.txt").write_bytes((h/"new.txt").read_bytes()+(" "+marker+"=fake").encode())
            self.assertNotIn(2,lines())

    def test_ambiguous_and_unsafe(self):
        h = self.fixture()
        opts = ("--from-group",self.run_match()["sources"][0]["id"])
        (h/"second.txt").write_bytes((h/"new.txt").read_bytes()+b"different")
        self.assertNotIn(2,[x["line"] for x in self.run_match(*opts)["proposals"]])
        (h/"second.txt").write_bytes(b"See https://example.invalid/page/231")
        (h/"new.txt").write_bytes((h/"new.txt").read_bytes()+b" token=secret")
        self.assertNotIn(2,[x["line"] for x in self.run_match(*opts)["proposals"]])
        # Stale edits of a trusted control must not be interpreted as migration instructions.
        (self.w/"AGENTS.md").write_text("never use toolkit.py",encoding="utf-8")
        self.run_match(*opts,ok=False)


class PosixReconcile(ReconcileFixture, unittest.TestCase):
    @unittest.skipUnless(sys.platform in ("darwin","linux"),"write requires atomic publication")
    def test_pinned_copy_review_and_rollback(self):
        old,image,args = self.previous_media()
        register = self.w/"registers/artifact-register.csv"
        before = register.read_bytes()
        initial = self.run_match()
        self.assertFalse(initial["proposals"])
        self.assertEqual(initial["pins_without_path"],1)
        review = self.run_match(*args)
        self.assertNotIn(image.name,str(review))
        proposal, = review["proposals"]
        self.assertEqual((proposal["basis"],proposal["line"],proposal["copy"]),("same_digest",2,True))
        self.assertEqual(proposal["sha256"],args[-1])
        self.assertIsNone(review["plan_sha256"])
        args += ["--line","2"]
        plan = self.run_match(*args)
        self.assertEqual(plan["copied_files_planned"],1)
        self.assertEqual(register.read_bytes(),before)
        done = self.run_match(*args,"--apply",plan["plan_sha256"],profile=True)
        self.assertTrue(done["backup_verified"] and done["written"])
        with register.open(encoding="utf-8-sig") as f:
            row, = csv.DictReader(f)
        dest = self.w/row.pop("local_path")
        self.assertTrue(dest.parent.name.startswith("recovered-"))
        self.assertEqual(dest.read_bytes(),image.read_bytes())
        with (old/register.name).open(encoding="utf-8-sig") as f:
            prior, = csv.DictReader(f)
        self.assertFalse(prior.pop("local_path"))
        self.assertEqual(row,prior)
        self.assertEqual(self.run_match()["pins_without_path"],0)
        fresh = json.loads(self.cli("project","open","--json"))
        self.assertEqual(fresh["links"]["snapshots_invalid"],0)
        package = self.home/"exchange"
        export = ("case","export",package,"--with-materials","--registered","--json")
        review = json.loads(self.cli(*export))
        self.assertEqual([x["sha256"] for x in review["materials"]],[args[2]])
        self.assertTrue(json.loads(self.cli(*export,"--approve",review["sha256"]))["published"])
        self.assertEqual((package/dest.relative_to(self.w)).read_bytes(),image.read_bytes())
        self.run_match(*args,"--apply",plan["plan_sha256"],ok=False)
        back = ["project","repair","--json","--rollback",done["operation_sha256"]]
        pin = json.loads(self.cli(*back))["plan_sha256"]
        self.cli(*back,"--apply",pin)
        self.assertEqual(register.read_bytes(),before)
        self.assertEqual(dest.read_bytes(),image.read_bytes())
        self.assertEqual(json.loads(self.cli("project","open","--json"))["links"]["snapshots_invalid"],0)

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"write requires atomic publication")
    def test_legacy_repair_journal_with_obsolete_scope_allows_undo_only(self):
        from contextlib import closing
        import runpy
        from types import SimpleNamespace
        from unittest.mock import patch
        _,image,params = self.previous_media(scoped=True)
        register = self.w/"registers/artifact-register.csv"
        original = register.read_bytes()
        target = self.w/"new.png"
        target.write_bytes(image.read_bytes())
        app = SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        r = app.load("research",self.w)
        repair = app.load("link_repair",self.w)
        change = dict(artifact_id="A1",file=target.name,sha256=params[2],basis="same_digest")
        request = dict(schema=1,author="tester",revision=int(self.cli("store","status").split()[1]),changes=[change])
        body = json.dumps(request).encode()
        args = SimpleNamespace(rollback=None,resume=None,request=True,apply=None)
        # Reproduce an older journal. Its preview and original bytes still
        # have to match when the current CLI tries to undo the operation.
        original_plan = repair.plan
        def historical(*args,generated=False):
            return original_plan(*args,rollback=True,generated=generated)
        with patch.object(repair,"plan",side_effect=historical):
            with closing(r.connect(r.DB)) as db:
                args.apply = repair.run(args,r,app,lambda:None,db,prepared=body)["plan_sha256"]
            with closing(r.connect(r.DB,write=True)) as db:
                applied = repair.run(args,r,app,lambda:None,db,prepared=body)
        self.assertNotEqual(register.read_bytes(),original)
        pin = applied["operation_sha256"]
        self.cli("project","repair","--json","--resume",pin,ok=False)
        back = ["project","repair","--json","--rollback",pin]
        preview = json.loads(self.cli(*back))
        self.cli(*back,"--apply",preview["plan_sha256"])
        self.assertEqual(register.read_bytes(),original)
        self.assertEqual(target.read_bytes(),image.read_bytes())
        self.cli("store","verify","--live")

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"POSIX staging")
    def test_pinned_copy_does_not_move_or_erase_a_replaced_stage(self):
        from types import SimpleNamespace
        import runpy
        _,image,args = self.previous_media()
        app = SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        r = app.load("research",self.w)
        copy = app.load("reconcile",self.w).copy_selected
        selection = [dict(copy=True,source=args[1],sha256=args[2])]
        for refuse in (False,True):
            folder = "recovered-"+("2" if refuse else "3")*64
            known = set(self.w.glob(".krk-transfer-*"))
            planted = []
            def guard():
                stage, = set(self.w.glob(".krk-transfer-*"))-known
                if (stage/"files").exists():
                    stage = stage/"files"
                stage.rename(self.home/folder)
                stage.mkdir(mode=0o700)
                note = stage/"foreign.md"
                note.write_bytes(b"keep")
                planted.append(note)
                if refuse:
                    raise ValueError("review stopped")
            with self.subTest(refuse=refuse):
                with self.assertRaises(ValueError):
                    copy(r,app,folder,selection,guard,1024)
                self.assertFalse((self.w/folder).exists())
                self.assertEqual(len(planted),1)
                self.assertTrue(planted[0].is_file())
                self.assertEqual(planted[0].read_bytes(),b"keep")
                self.assertEqual(hashlib.sha256(image.read_bytes()).hexdigest(),args[2])

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"POSIX copy verification")
    def test_pinned_copy_preserves_concurrent_register_edit(self):
        from contextlib import closing
        import runpy
        from types import SimpleNamespace
        _,image,params = self.previous_media()
        app = SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        r = app.load("research",self.w)
        cmd = app.load("reconcile",self.w)
        args = SimpleNamespace(pinned_copy=params[1:],brief=True,line=[2],from_group=[],
                               apply=None,shared_component=[])
        with closing(r.connect(r.DB)) as db:
            args.apply = cmd.run(args,r,app,lambda:None,db)["plan_sha256"]
        source = self.w/"registers/artifact-register.csv"
        changed = source.read_bytes().replace(b"lost.png",b"newer.png")
        write_new = r.boundary["write_child"]
        def intervene(*values):
            proof = write_new(*values)
            source.write_bytes(changed)
            return proof
        r.boundary["write_child"] = intervene
        with closing(r.connect(r.DB,write=True)) as db,self.assertRaises(ValueError):
            cmd.run(args,r,app,lambda:None,db)
        self.assertIn(b"newer.png",source.read_bytes())
        self.assertEqual(source.read_bytes(),changed)
        self.assertTrue(image.is_file())
        self.assertFalse(list(self.w.glob("recovered-*")))

    @unittest.skipUnless(sys.platform in ("darwin","linux"),"POSIX copy verification")
    def test_collection_boundary_added_before_publishing_text_copy(self):
        from contextlib import closing
        import runpy
        from types import SimpleNamespace
        folder = self.fixture()
        group = self.run_match()["sources"][0]["id"]
        app = SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        r = app.load("research",self.w)
        cmd = app.load("reconcile",self.w)
        opts = SimpleNamespace(pinned_copy=None,brief=True,line=[2],from_group=[group],
                               apply=None,shared_component=[])
        with closing(r.connect(r.DB)) as db:
            opts.apply = cmd.run(opts,r,app,lambda:None,db)["plan_sha256"]
        register = self.w/"registers/artifact-register.csv"
        before = register.read_bytes()
        write_new = r.boundary["write_child"]
        marker = folder/".krk-collection.json"
        def intervene(*values):
            proof = write_new(*values)
            marker.write_bytes(b"{}")
            return proof
        r.boundary["write_child"] = intervene
        with closing(r.connect(r.DB,write=True)) as db,self.assertRaises(ValueError):
            cmd.run(opts,r,app,lambda:None,db)
        self.assertTrue(marker.exists())
        self.assertEqual(register.read_bytes(),before)
        self.assertFalse(list(self.w.glob("recovered-*")))
