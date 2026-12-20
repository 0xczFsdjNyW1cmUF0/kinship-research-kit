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
