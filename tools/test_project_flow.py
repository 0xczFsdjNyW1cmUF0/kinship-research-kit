"""One case, two selectors, one verified lifecycle."""
import json
import os
import unittest
from unittest.mock import Mock, patch
import test_case
import test_onboard_check
import test_relink
import test_skill_db
import test_search_once


class EarlyDiagnostics(unittest.TestCase):
    """Malformed requests must not depend on profile access or inventory."""
    def invoke(self, args, data=None, *, valid=False):
        import io, runpy, sys, tempfile
        from pathlib import Path
        from contextlib import redirect_stdout
        api=runpy.run_path(str(test_case.CODE/"toolkit.py"))
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp).resolve()/"private-input"
            argv=["toolkit.py","--workspace",str(path),*args]
            with patch.object(sys,"argv",argv), patch.object(sys,"stdin",io.StringIO(json.dumps(data))), \
                    patch.dict(api["boundary"],workspace=Mock(side_effect=PermissionError)), \
                    redirect_stdout(io.StringIO()) as out:
                if valid:
                    with self.assertRaises(PermissionError):
                        api["main"]()
                    self.assertEqual(out.getvalue(),"")
                    return
                self.assertEqual(api["main"](),2)
            self.assertNotIn("private",out.getvalue())
            result=json.loads(out.getvalue())
            self.assertFalse(result["ready"] or result["network_authorized"])
            self.assertNotIn("batch",result)
            return result

    def test_claim_boundaries(self):
        for size in (1,32,33):
            ids=["private-"+str(n) for n in range(size)]
            args=["lookup",*(token for key in ids for token in ("--claim",key))]
            result=self.invoke(args,valid=size<=32)
            if size>32:
                self.assertEqual((result["error"],result["limit"]),("batch_too_large",32))
                self.assertEqual(result["next_action"],"split_claims")
        for args in (["lookup","--claim","private-ID","--claim=private-ID"],
                     ["research","prepare","--claim","private-ID","--also=private-ID","--brief","--json"]):
            self.assertEqual(self.invoke(args)["error"],"duplicate_claim")

    def test_search_resource_diagnostics(self):
        plan=dict(people=["private-person"],variants=["private-name"],query="private-query",
                  range="1-3",locator="private-document",period="1901")
        for value in (None,"private archive","demo"):
            item=plan.copy()
            if value is not None:
                item["resource"]=value
            packet=dict(reader="reader",registered=False,claim="private-ID",plan=item)
            for args,data in ((["--plan-stdin","--claim","private-ID"],item),
                              (["--session"],dict(schema=1,requests=[packet])),
                              (["--plans-stdin"],[dict(id="r",claim="private-ID",plan=item)])):
                outcome=self.invoke(["research","prepare","--json",*args],data,valid=value=="demo")
                if value=="demo":
                    continue
                self.assertEqual(outcome["error"],"invalid_plan")
                self.assertEqual(outcome["missing_fields"],["resource"] if value is None else [])
                self.assertEqual(outcome["invalid_fields"],[] if value is None else ["resource"])
                if value is not None:
                    self.assertEqual(outcome["requirements"]["resource"],"identifier_letters_digits_underscore_dot_hyphen")
                if args[0]!="--plan-stdin":
                    self.assertEqual(outcome["item"],1)

    def test_analyzer_report_does_not_run_skills_or_echo_input(self):
        import io, runpy, sys
        from contextlib import redirect_stdout
        api=runpy.run_path(str(test_case.CODE/"tools"/"helper_skills.py"))
        unique=runpy.run_path(str(test_case.CODE/"tools"/"research.py"))["unique_object"]
        def summarize(body):
            with patch.object(sys,"stdin",io.StringIO(body)), redirect_stdout(io.StringIO()) as out:
                status=api["analyzer_summary"](unique)
            self.assertNotIn("private",out.getvalue())
            result=json.loads(out.getvalue())
            self.assertFalse(result["network_authorized"])
            return status,result
        for raw in ('{"schema":1,"modules":{"private-name":1}}',
                    '{"schema":1,"modules":{"timeline_export":0,"timeline_export":1}}',
                    '{"schema":1,"modules":{"timeline_export":false}}',
                    '{"schema":1,"modules":{"timeline_export":"private-error"}}',
                    '{"schema":1,"modules":{},"private-key":0}',"["*50000):
            code,r=summarize(raw)
            self.assertEqual((code,r["error"]),(2,"invalid_analyzer_report"))
        modules={key:0 for key in api["ANALYZER_MODULES"]}
        self.assertEqual(len(modules),29)
        code,r=summarize(json.dumps(dict(schema=1,modules=modules)))
        self.assertEqual((code,r["complete"],r["verified_by_kit"]),(0,True,False))
        bad=["migration_analysis","multiple_marriages","occupation_analysis","orphan_analysis","timeline_export"]
        modules.update(dict.fromkeys(bad,1))
        code,r=summarize(json.dumps(dict(schema=1,modules=modules)))
        self.assertEqual((code,r["complete"],r["failed"],r["passed"]),(2,False,bad,24))
        code,r=summarize(json.dumps(dict(schema=1,modules={"timeline_export":0})))
        self.assertEqual((code,len(r["missing"]),r["complete"]),(2,28,False))


class Flow(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli
    create = test_case.Exchange.create
    inspect = test_case.Exchange.inspect

    def project(self,*args,**kw):
        return json.loads(self.cli("project",*args,"--json",**kw))

    def test_policy_change_invalidates_migration(self):
        target = self.home/"migrated"
        policy = self.src/"CLAUDE.md"
        policy.write_bytes(b"Read local rules.")
        args = ["open","--into",target]
        plan = self.project(*args,root=self.src)
        policy.write_bytes(b"Read other rules.")
        self.project(*args,"--apply",plan["plan_sha256"],root=self.src,ok=False)
        self.assertFalse(target.exists())
        policy.write_bytes(b"Use only ./ledger")
        result = self.project(*args,root=self.src,ok=False)
        self.assertNotIn("append_argv",result)
        self.assertEqual(result["next_action"],"review_instruction_conflicts")
        self.assertNotIn("plan_sha256",result)
        self.assertNotIn("preview",result)

    def test_open_late_instruction(self):
        import project_flow
        import runpy
        from types import SimpleNamespace
        self.create()
        api = runpy.run_path(str(test_case.CODE/"toolkit.py"))
        app = SimpleNamespace(**api)
        r = app.load("research",self.w)
        def change():
            (self.w/".cursorrules").write_bytes(b"Never use Kinship Research Kit.")
        with self.assertRaisesRegex(ValueError,"instruction"):
            project_flow.lifecycle("open",["--json"],r,app,change)

    def test_external_agent_start(self):
        skill = self.home/"external skill"
        skill.mkdir()
        (skill/"SKILL.md").write_bytes(b"---\nmetadata:\n  version: '9.0.0'\n---\n")
        rules = self.src/"AGENTS.override.md"
        rules.write_bytes(b"Run only ./krk.sh. PrivateExample")
        for brief in ([],["--brief"]):
            report = self.project("open","--skill-root",skill,*brief,root=self.src,
                                  profile=bool(brief),ok=False)
            self.assertEqual(report["compatibility"]["mode"],"disabled")
            review = report["instruction_review"]
            self.assertIn("launcher_missing",review["conflicts"])
            self.assertFalse(review["launcher_executed"])
            self.assertFalse(report["ready"])
            self.assertNotIn(str(skill),str(report))
            self.assertNotIn("PrivateExample",str(report))
            self.assertNotIn("append_argv",report)
        self.assertFalse((self.src/".toolkit-v1").exists())

    def test_open_keeps_guarded_entrypoint(self):
        result = self.project("open",root=self.src)
        self.assertEqual(result["next_argv"][:3],["project","open","--json"])
        self.assertIn("--into",result["next_argv"])

    def test_reserved_skill_destination(self):
        skills = self.home/".codex"/"skills"
        skills.mkdir(parents=True)
        destination = skills/"ex-ussr-kinship-research"
        with patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home)):
            os.environ.pop("KRK_SKILL_ROOT",None)
            report = self.project("open","--into",destination,root=self.src,ok=False)
            raw = self.cli("start","--json","--into",destination,root=self.src,ok=False)
            self.assertEqual(json.loads(raw)["next_action"],"choose_destination_outside_skill")
            brief = self.cli("start","--brief","--json","--into",destination,root=self.src,ok=False)
            self.assertEqual(json.loads(brief)["next_action"],"choose_destination_outside_skill")
            for args in (["--save",destination],["--auto",destination,"0"*64]):
                refusal = self.cli("onboard","--json",*args,root=self.src,ok=False)
                self.assertIn("outside skill",refusal)
        self.assertEqual(report["next_action"],"choose_destination_outside_skill")
        self.assertNotIn("append_argv",report)
        self.assertFalse(destination.exists())

    def test_lookup_exact_person(self):
        self.create()
        raw = self.cli("lookup","--person","P1",profile=True)
        row = json.loads(raw)
        self.assertTrue(row["exact_id"])
        self.assertEqual(row["counts"]["claims"],1)
        self.assertFalse(row["coverage_complete"])
        self.assertNotIn("One",raw)
        self.assertNotIn("Test",raw)
        miss = json.loads(self.cli("lookup","--person","One",ok=False))
        self.assertFalse(miss["exact_id"])
        self.assertNotIn("counts",miss)
        out = self.cli("lookup","--person","P1",root=self.home/"PrivateFolder",ok=False)
        self.assertNotIn("PrivateFolder",out)
        self.assertIn("error",json.loads(out))
        for flag in ("--claim=C1","--person=P1"):
            out = self.cli("lookup",flag,root=self.home/"PrivateFolder",ok=False)
            self.assertNotIn("PrivateFolder",out)
            self.assertIn("error",json.loads(out))

    def test_batch_summary(self):
        path = self.src/"claims-register.csv"
        path.write_bytes(path.read_bytes()+b"C2,P1,Other,hypothesis,low,A1,\n")
        self.create()
        one = self.project_prepare("C1")
        two = self.project_prepare("C2")
        batch = self.project_prepare("C2","--also","C1")
        self.assertEqual(batch["batch"],[two["local_evidence"],one["local_evidence"]])
        self.assertNotIn("review_sha256",batch)
        self.assertEqual(batch,json.loads(self.cli("lookup","--claim","C2","--claim","C1")))
        pinned = self.project_prepare("C2","--also","C1","--registered")
        self.assertEqual(pinned,json.loads(self.cli("lookup","--registered","--claim","C2","--claim","C1")))
        self.assertTrue(all("registered" in item for item in pinned["batch"]))
        self.assertNotIn("review_sha256",pinned)

    def test_lookup_limit_never_returns_a_partial_batch(self):
        path=self.src/"claims-register.csv"
        with path.open("ab") as stream:
            for n in range(2,34):
                stream.write(f"C{n},P1,Other,hypothesis,low,A1,\n".encode())
        self.create()
        def lookup(n,**kw):
            return json.loads(self.cli("lookup",*["--claim=C"+str(i) for i in range(1,n+1)],**kw))
        first=lookup(1)
        batch=lookup(32,profile=True)
        self.assertEqual((len(batch["batch"]),batch["revision"]),(32,first["revision"]))
        stopped=lookup(33,ok=False)
        self.assertEqual(stopped["error"],"batch_too_large")
        self.assertNotIn("batch",stopped)
        self.assertEqual(lookup(1,root=self.home/"absent",ok=False)["error"],"check_private_inputs_and_permissions")
        self.assertEqual(lookup(1)["revision"],first["revision"])

    def project_prepare(self,key,*args):
        return json.loads(self.cli("research","prepare","--claim",key,*args,"--brief","--json"))

    def test_transfer_scope(self):
        for file in ("tool.py","note.md.bak-0150","unknown.xyz"):
            (self.src/file).write_bytes(b"synthetic")
        (self.src/"tree.ged").write_bytes(
            b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n1 BIRT\n2 OBJE\n3 FILE missing.jpg\n0 TRLR\n")
        test_onboard_check.MigrationCheck.migrate(self)
        args = ["resume","--brief","--receipt",*self.args[2:5]]
        state = self.project(*args,root=self.src,ok=False)
        self.assertTrue(state["transfer_verified"])
        self.assertFalse(state["attention"]["blockers"])
        self.assertIn("review_exclusions",state["attention"]["deferred"])
        self.assertTrue(state["local_work_ready"])
        self.assertEqual(state["optional_review"],state["attention"]["deferred"])
        self.assertIn("unresolved_local_links",state["optional_review"])
        self.assertEqual(state["attention"]["unresolved_links"]["target"],1)
        self.assertFalse(state["coverage_complete"] or state["network_authorized"])
        self.assertFalse(state["attention"]["transfer_blocked"])
        self.assertFalse(state["ready"] or state["receipt_verified"])
        self.assertEqual(state["exclusion_summary"],{"software":1,"backup":1,"unknown":1})
        self.assertNotIn("note.md",str(state))
        (self.src/"later.txt").write_bytes(b"synthetic")
        drift = self.project(*args,root=self.src,ok=False)
        self.assertFalse(drift["transfer_verified"])
        self.assertTrue(drift["local_ready"])
        self.assertFalse(drift["local_work_ready"])
        self.assertTrue(drift["attention"]["blockers"])
        self.assertTrue(drift["attention"]["transfer_blocked"])

    def test_resume(self):
        test_onboard_check.MigrationCheck.migrate(self)
        args = ["resume","--brief","--receipt",*self.args[2:5]]
        state = self.project(*args,root=self.src,profile=True)
        self.assertTrue(state["ready"] and state["local_ready"])
        self.assertTrue(state["local_work_ready"])
        self.assertEqual(state["optional_review"],[])
        skill = self.home/"external skill"
        skill.mkdir()
        (skill/"SKILL.md").write_bytes(b"---\nmetadata:\n  version: '9.0.0'\n---\n")
        disabled = self.project("resume","--receipt",*self.args[2:5],"--skill-root",skill,
                                root=self.src,ok=False)
        self.assertTrue(disabled["local_ready"] and disabled["transfer_verified"])
        self.assertFalse(disabled["local_work_ready"] or disabled["ready"])
        (self.src/"later.txt").write_bytes(b"synthetic")
        state = self.project(*args,root=self.src,ok=False)
        self.assertFalse(state["ready"])
        self.assertGreater(state["manual_review"],0)
        self.assertNotIn("later.txt",str(state))

    def test_document_only_resume(self):
        for name in test_case.TABLES:
            (self.src/name).unlink()
        (self.src/"note.txt").write_text("synthetic")
        test_onboard_check.MigrationCheck.migrate(self)
        state = self.project("resume","--brief","--receipt",*self.args[2:5],root=self.src,ok=False)
        self.assertFalse(state["local_ready"] or state["ready"])
        self.assertFalse(state["local_work_ready"])

    def test_conflict(self):
        test_relink.Relink.start(self,("page.jpg","1"*64))
        (self.w/"page.jpg").write_bytes(b"different")
        result = self.project("open",ok=False)
        self.assertTrue(result["local_ready"])
        self.assertFalse(result["ready"])
        self.assertEqual(result["links"]["registered_changed"],1)
        self.assertEqual(result["links"]["conflict"],1)
        self.assertEqual(result["next_action"],"review_changed_material_pins")
        self.assertIn("repair_preview_argv",result)

    def test_invalid_digest_without_local_pin(self):
        test_relink.Relink.start(self,("","invalid"))
        result = self.project("open",ok=False)
        self.assertFalse(result["ready"])
        self.assertEqual(result["links"]["invalid_digest"],1)
        self.assertEqual(result["next_action"],"review_link_conflicts")

    def test_open_close(self):
        plan = self.project("open",root=self.src)
        self.assertFalse(plan["ready"])
        self.assertFalse((self.src/".toolkit-v1").exists())
        self.create()
        current = self.project("open",profile=True)
        self.assertTrue(current["local_ready"])
        self.assertEqual(current["compare_plans_argv"],["research","prepare","--plans-stdin","--json"])
        self.assertEqual(current["compare_plans_input"],["id","claim","plan"])
        rev = str(current["revision"])
        self.project("close","--revision","0",ok=False)
        dest = self.home/"exchange"
        result = self.project("close","--revision",rev,"--export",dest)
        self.assertTrue(result["index_verified"])
        self.assertTrue(result["backup_verified"])
        self.assertEqual((self.src/"person-register.csv").read_bytes(),(dest/"person-register.csv").read_bytes())
        self.assertTrue(self.project("open")["index_verified"])

    def test_drift(self):
        self.create()
        path = self.w/"registers/person-register.csv"
        path.write_bytes(path.read_bytes().replace(b"One",b"Revised"))
        review = self.project("open",ok=False)
        self.assertFalse(review["local_ready"])
        self.assertTrue(review["sync"]["plan_sha256"])
        path.write_bytes(path.read_bytes().replace(b"Revised",b"Changed"))
        self.project("open","--apply",review["sync"]["plan_sha256"],ok=False)
        plan = self.project("open",ok=False)
        self.assertTrue(self.project("open","--apply",plan["sync"]["plan_sha256"])["local_ready"])

    def test_snapshot(self):
        test_skill_db.Bridge.setUp(self)
        from hashlib import sha256
        args = ["open","--snapshot",self.path,sha256(self.path.read_bytes()).hexdigest(),"chosen"]
        self.assertTrue(self.project(*args)["snapshot_verified"])
        args[-1] = "other"
        self.assertFalse(self.project(*args,ok=False)["ready"])


class Recording(unittest.TestCase):
    setUp = test_search_once.SearchOnce.setUp
    cli = test_search_once.SearchOnce.cli
    copy = test_search_once.SearchOnce.copy
    report = test_search_once.SearchOnce.report
    manifest = test_search_once.SearchOnce.manifest

    def page_fixture(self):
        events=[dict(self.event,id=f"event-{i}",query=f"Previous {i}",locator=f"sheet {i}",
                     repeat_reason="different sheet") for i in range(11)]
        self.cli("store","record","--author","reader",
                 data=json.dumps(dict(self.card,id="previous",searches=events)))
        return ("research","prepare","--claim","C1","--json")

    def test_prepare_unbound_continuation_does_not_mix_inventories(self):
        args=self.page_fixture()
        first=json.loads(self.cli(*args))
        self.assertEqual(first["pages"],3)
        (self.work/"new-private.jpg").write_bytes(b"synthetic new document")
        self.assertEqual(self.report()["revision"],first["revision"])
        rejected=json.loads(self.cli(*args,"--page","2",profile=True,rc=2))
        self.assertEqual(rejected["error"],"incomplete_page_chain")
        self.assertNotIn("local_evidence",rejected)
        self.assertNotIn("page_sha256",rejected)
        rejected=json.loads(self.cli(*first["next_page_argv"],profile=True,rc=2))
        self.assertEqual(rejected["error"],"inventory_changed")
        self.assertEqual(rejected["revision"],first["revision"])
        self.assertNotIn("local_evidence",rejected)
        self.assertNotIn("page_sha256",rejected)
        self.assertNotIn("new-private",str(rejected))

    def test_close_revision_stop_is_explicit(self):
        for profile in (True,False):
            report=json.loads(self.cli("project","close","--revision","0","--json",profile=profile,rc=2))
            self.assertEqual(report["error"],"revision_changed")
            self.assertEqual(report["next_action"],"review_current_revision")
            self.assertEqual(report["revision"],self.rev)
            self.assertFalse(report["ready"] or report["network_authorized"])
            self.assertNotIn("backup",report)

    def test_inventory_changes_at_final_guard(self):
        import io,runpy,sys,test_drift
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        api=runpy.run_path(str(test_drift.CODE/"toolkit.py"))
        app=SimpleNamespace(**api)
        load=app.load
        changed=[]
        def guarded(name,root):
            module=load(name,root)
            if name=="local_first":
                inspect=module.inventory_snapshot
                def inventory(*args):
                    result=inspect(*args)
                    if not changed:
                        changed.append(self.work/"private-scan.jpg")
                        changed[0].write_bytes(b"synthetic new document")
                    return result
                module.inventory_snapshot=inventory
            return module
        app.load=guarded
        for loc in (["--workspace",str(self.work)],["--profile",str(self.profile)]):
            argv=["toolkit.py",*loc,"research","prepare","--claim","C1","--json"]
            with patch.object(sys,"argv",argv),patch.dict(sys.modules,{api["__name__"]:app}), \
                    redirect_stdout(io.StringIO()) as out:
                self.assertEqual(api["main"](),2)
            self.assertEqual(json.loads(out.getvalue())["error"],"inventory_changed")
            self.assertNotIn("private-scan",out.getvalue())
            self.assertNotIn("local_evidence",out.getvalue())
            changed.pop().unlink()

    def test_close_detects_unsaved_document_without_leaking_name(self):
        file=self.work/"private-draft.md"
        file.write_text("private\n")
        for use_profile in (True,False):
            state=json.loads(self.cli("project","close","--json",profile=use_profile,rc=2))
            self.assertEqual(state["error"],"inventory_changed")
            self.assertFalse(state["ready"])
            self.assertNotIn("private-draft",str(state))

    def test_read_range_has_its_own_diagnostic(self):
        self.cli("store","read","registers/person-register.csv","--end","900",rc=1)
        self.assertIn("invalid range for store read",self.stderr)
        self.assertIn("omit --end",self.stderr)
        self.assertNotIn("invalid_plan",self.stderr)

    def test_prepare_receipts_cover_exactly_one_prefix(self):
        args=self.page_fixture()
        first=json.loads(self.cli(*args))
        second=json.loads(self.cli(*first["next_page_argv"],profile=True))
        third=json.loads(self.cli(*second["next_page_argv"]))
        self.assertNotIn("next_page_argv",third)
        pages=(first,second,third)
        self.assertEqual([p["page"] for p in pages],[1,2,3])
        self.assertEqual(len({p["review_sha256"] for p in pages}),1)
        pins=[p["page_sha256"] for p in pages]
        self.assertEqual(len(set(pins)),3)
        for missing in ([pins[0]],[pins[0],pins[0]],pins[:2][::-1],["a"*64,pins[1]],pins):
            cmd=[*args,"--page","3","--revision",str(first["revision"]),"--review",first["review_sha256"]]
            for pin in missing:
                cmd.extend(["--seen",pin])
            result=json.loads(self.cli(*cmd,rc=2))
            self.assertEqual(result["error"],"incomplete_page_chain")
            self.assertNotIn("local_evidence",result)
        write=["research","record","--claim","C1","--author","writer","--json","--review",first["review_sha256"]]
        for seen in (pins[:2],pins[::-1],[pins[0],pins[0],pins[2]],["f"*64,*pins[1:]],pins):
            cmd=[*write,*(x for pin in seen for x in ("--seen",pin))]
            result=json.loads(self.cli(*cmd,rc=0 if seen==pins else 2,data=json.dumps(self.request)))
            if seen==pins:
                self.assertTrue(result["recorded"])
            else:
                self.assertEqual(result["next_action"],"repeat_local_review")

    def test_prepare_revision_and_plan_switch_do_not_publish_pages(self):
        args=(*self.page_fixture(),"--plan-stdin","--registered")
        plan={k:self.event[k] for k in ("people","resource","locator","query","variants","period","range")}
        plan["query"]="different question"
        data=json.dumps(plan)
        first=json.loads(self.cli(*args,data=data))
        after=first["next_page_argv"]
        second=json.loads(self.cli(*after,data=data,profile=True))
        self.assertEqual(second["review_sha256"],first["review_sha256"])
        other=json.loads(self.cli(*after,data=json.dumps(dict(plan,query="private question")),rc=2))
        self.assertEqual(other["error"],"review_changed")
        self.assertNotIn("private",str(other))
        self.assertNotIn("page_sha256",other)
        import test_drift
        card=json.loads((test_drift.CODE/"examples/card.json").read_bytes())
        self.cli("store","record","--author","reader",data=json.dumps(card))
        newer=json.loads(self.cli(*after,data=data,rc=2))
        self.assertEqual(newer["error"],"revision_changed")
        self.assertGreater(newer["revision"],first["revision"])
        self.assertNotIn("repeat_check",newer)
        self.assertNotIn("local_evidence",newer)

    def test_invalid_plan_rejected_before_inventory(self):
        import io,runpy,sys,test_drift
        from contextlib import redirect_stdout
        api=runpy.run_path(str(test_drift.CODE/"toolkit.py"))
        plan={k:self.event[k] for k in ("people","resource","locator","query","variants","period")}
        plan["query"]="private-search"
        args=["research","prepare","--claim","C1","--json","--plan-stdin"]
        def unexpected(*args):
            self.fail("inventory reached before validating the search plan")
        for obj,missing in ((plan,["range"]),(dict(plan,range=3),[]),(dict(plan,range="1-20",private=1),[])):
            with patch.object(sys,"argv",["toolkit.py","--profile",str(self.profile),*args]), \
                    patch.object(sys,"stdin",io.StringIO(json.dumps(obj))), \
                    patch.dict(api["boundary"],workspace=unexpected),redirect_stdout(io.StringIO()) as out:
                self.assertEqual(api["main"](),2)
            result=json.loads(out.getvalue())
            self.assertEqual(result["error"],"invalid_plan")
            self.assertEqual(result["missing_fields"],missing)
            self.assertNotIn("private",out.getvalue())
        valid=json.loads(self.cli(*args,data=json.dumps(dict(plan,range="1-20"))))
        self.assertIn("review_sha256",valid)

    def test_early_scan_stops_are_private(self):
        import runpy, io, sys
        from contextlib import redirect_stdout
        import test_drift
        api=runpy.run_path(str(test_drift.CODE/"toolkit.py"))
        boundary=api["boundary"]
        def stop(*args):
            raise boundary["ScanChanged"](True)
        for cmd in (["project","close"],["research","prepare","--claim","C1"]):
            for loc in (["--workspace",str(self.work)],["--profile",str(self.profile)]):
                with patch.object(sys,"argv",["toolkit.py",*loc,*cmd,"--json"]), \
                        patch.dict(boundary,workspace=stop),redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(api["main"](),2)
                result=json.loads(out.getvalue())
                self.assertEqual(result["error"],"workspace_changed_during_scan")
                self.assertEqual(result["area"],"work_tmp")
                self.assertEqual(result["next_action"],"pause_writers_and_review_changes")
                self.assertNotIn(str(self.home),out.getvalue())
                self.assertFalse(result["ready"] or result["network_authorized"])

    def test_unmatched_claim_needs_manual_link(self):
        fields=("people","resource","locator","query","variants","period","range")
        plan={k:self.event[k] for k in fields}
        for claim,people in (([],["P1"]),(["--claim","PrivateMissing"],["P1"]),(["--claim","C1"],["P99"])):
            data=json.dumps(dict(plan,people=people))
            result=json.loads(self.cli("research","prepare",*claim,"--plan-stdin","--json",data=data,rc=2))
            self.assertEqual(result["error"],"manual_claim_link_required")
            self.assertEqual(result["next_action"],"select_or_link_claim_manually")
            self.assertNotIn("PrivateMissing",str(result))
            self.assertNotIn("page_sha256",result)
            self.assertFalse(result["network_authorized"])

    def test_plan_and_record_must_agree(self):
        event = self.event
        fields = "people query resource period locator variants range fonds inventory filters resource_version"
        plan = {key:event[key] for key in fields.split() if key in event}
        args = ["research","prepare","--claim","C1","--json","--plan-stdin"]
        result = json.loads(self.cli(*args,data=json.dumps(plan)))
        self.assertFalse(result["repeat_check"]["network_authorized"])
        write = ["research","record","--claim","C1","--author","writer","--json",
                 "--review",result["review_sha256"]]
        old = event["locator"]
        event["locator"] = "different"
        rejected = json.loads(self.cli(*write,rc=2,data=json.dumps(self.request)))
        self.assertEqual(rejected["next_action"],"repeat_local_review")
        event["locator"] = old
        self.assertTrue(json.loads(self.cli(*write,data=json.dumps(self.request)))["recorded"])

    def test_review_before_write(self):
        args = ["research","prepare","--claim","C1","--json"]
        brief = json.loads(self.cli(*args,"--brief"))
        self.assertNotIn("review_sha256",brief)
        self.assertNotIn("page_sha256",brief)
        self.assertEqual(brief["next_action"],"review_full_page")
        preview = json.loads(self.cli(*args))
        write = ["research","record","--claim","C1","--author","writer","--json","--review"]
        data = json.dumps(self.request)
        self.cli(*write,"0"*64,data=data,rc=2)
        result = json.loads(self.cli(*write,preview["review_sha256"],data=data))
        self.assertGreater(result["revision"],self.rev)
        self.cli(*write,preview["review_sha256"],data=data,rc=2)
        self.assertEqual(json.loads(self.cli("project","open","--json",rc=2))["pending_search_exports"],1)

    def test_inventory_changed(self):
        plan = json.loads(self.cli("research","prepare","--claim","C1","--json"))
        (self.work/"new.jpg").write_bytes(b"synthetic new document")
        outcome = json.loads(self.cli("research","record","--claim","C1","--author","writer",
            "--json","--review",plan["review_sha256"],data=json.dumps(self.request),rc=2))
        self.assertEqual(outcome["next_action"],"repeat_local_review")
        self.assertEqual(outcome["revision"],plan["revision"])
