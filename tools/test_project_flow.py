"""One case, two selectors, one verified lifecycle."""
import json
import unittest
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

    def test_batch_summary(self):
        path = self.src/"claims-register.csv"
        path.write_bytes(path.read_bytes()+b"C2,P1,Other,hypothesis,low,A1,\n")
        self.create()
        one = self.project_prepare("C1")
        two = self.project_prepare("C2")
        batch = self.project_prepare("C2","--also","C1")
        self.assertEqual(batch["batch"],[two["local_evidence"],one["local_evidence"]])
        self.assertNotIn("review_sha256",batch)

    def project_prepare(self,key,*args):
        return json.loads(self.cli("research","prepare","--claim",key,*args,"--brief","--json"))

    def test_resume(self):
        test_onboard_check.MigrationCheck.migrate(self)
        args = ["resume","--brief","--receipt",*self.args[2:5]]
        state = self.project(*args,root=self.src,profile=True)
        self.assertTrue(state["ready"] and state["local_ready"])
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

    def test_conflict(self):
        test_relink.Relink.start(self,("page.jpg","1"*64))
        (self.w/"page.jpg").write_bytes(b"different")
        result = self.project("open",ok=False)
        self.assertTrue(result["local_ready"])
        self.assertFalse(result["ready"])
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
