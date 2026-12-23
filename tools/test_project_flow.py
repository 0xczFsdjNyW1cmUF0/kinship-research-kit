"""One case, two selectors, one verified lifecycle."""
import json
import os
import unittest
from unittest.mock import patch
import test_case
import test_onboard_check
import test_relink
import test_skill_db
import test_search_once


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
