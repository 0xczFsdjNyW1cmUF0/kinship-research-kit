"""Existing private folders, including projects with no Kit installation."""
import json
from hashlib import sha256
import unittest
import test_case


class Onboard(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli

    def scan(self,*args,ok=True,profile=False):
        return json.loads(self.cli("onboard",*args,"--json",root=self.src,ok=ok,profile=profile))

    def test_existing(self):
        tree = self.src/"tree.ged"
        tree.write_bytes(b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n1 BIRT\n2 OBJE\n3 FILE page.jpg\n0 TRLR\n")
        (self.src/"page.jpg").write_bytes(b"synthetic")
        (self.src/"copy.jpg").write_bytes(b"synthetic")
        (self.src/"misc.xyz").write_bytes(b"not parsed")
        (self.src/".env").write_bytes(b"do not read")
        (self.src/"old").mkdir()
        (self.src/"old/person-register.csv").write_bytes((self.src/"person-register.csv").read_bytes())
        raw = {p:p.read_bytes() for p in self.src.rglob("*") if p.is_file()}
        output = self.home/"inventory.json"
        report = self.scan("--save",output,profile=True)
        self.assertEqual(report["valid_groups"],1)
        self.assertEqual(report["duplicate_groups"],2)
        self.assertEqual(report["trees"],1)
        self.assertEqual(report["sha256"],sha256(output.read_bytes()).hexdigest())
        self.assertNotIn(".env",output.read_text())
        self.assertEqual(raw,{p:p.read_bytes() for p in self.src.rglob("*") if p.is_file()})
        args = ("--find",output,report["sha256"])
        page = self.scan(*args,"--id","P1","--limit","1")
        self.assertEqual(page["total"],2)
        self.assertEqual(page["next_offset"],1)
        self.assertNotEqual(self.scan(*args,"--id","P1","--offset","1")["rows"][0]["path"],page["rows"][0]["path"])
        self.assertIn("page.jpg",self.scan(*args,"--id","I1")["rows"][0]["local_files"])
        tree.write_bytes(b"changed")
        self.assertEqual(self.scan(*args,"--id","I1")["rows"][0]["state"],"changed")
        self.cli("onboard","--save",output,"--json",root=self.src,ok=False)
        self.cli("onboard","--save",self.src/"bad","--json",root=self.src,ok=False)

    def test_bad_input(self):
        (self.src/"tree.ged").write_bytes(b"not a tree")
        (self.src/"claims-register.csv").write_bytes(b"bad")
        report = self.scan()
        self.assertEqual(report["valid_groups"],0)
        self.assertEqual(report["invalid_trees"],1)
        self.assertFalse(report["kinship_verified"])
        self.assertFalse((self.src/".toolkit-v1").exists())

    def test_preserve_existing_stores(self):
        child = self.src/"nested"
        self.cli("init",root=child)
        self.assertIn("nested Kit",self.cli("onboard","--json",root=self.src,ok=False))
        self.assertIn("enclosing Kit",self.cli("onboard","--json",root=child/"registers",ok=False))
        self.assertEqual(json.loads(self.cli("onboard","--json",root=child))["mode"],"existing")

    def test_redact_unsafe_names(self):
        for name in ("token=fictional.txt","token=fictional.exe"):
            (self.src/name).write_bytes(b"input")
        catalog = self.home/"inventory.json"
        report = self.scan("--save",catalog)
        self.assertFalse(report["ready_to_migrate"])
        self.assertNotIn(b"fictional",catalog.read_bytes())
        self.assertEqual(report["ignored"]["redacted"],2)

    def test_start_new_case(self):
        dest = self.home/"accepted"
        args = ("--start",dest,self.scan()["plan_sha256"])
        result = self.scan(*args)
        self.assertEqual(result["self_test"],"passed")
        self.assertTrue(result["ready"])
        self.assertTrue(result["index"]["verified"])
        self.assertTrue(result["store"]["verified"])
        self.assertTrue((dest/".krk-migration.json").is_file())

    def test_incompatible_document_and_broken_message(self):
        raw = "Запись".encode("utf-16")
        (self.src/"research-state.md").write_bytes(raw)
        (self.src/"broken.eml").write_bytes(b"Content-Transfer-Encoding: \xff\n\nhello")
        plan = self.scan()
        moved = self.scan("--migrate",self.w,plan["plan_sha256"])
        self.assertIn("review_exchange_encoding",moved["pending_reasons"])
        self.assertEqual((self.w/"research-state.md").read_bytes(),raw)
        self.assertEqual([x["status"] for x in moved["derived"] if x["path"]=="broken.eml"],["invalid"])
        check = self.scan("--check",self.w/".krk-migration.json",moved["receipt_sha256"],self.w,ok=False)
        self.assertFalse(check["ready"])

    def test_nested_register_root(self):
        folder = self.src/"one"
        regs = folder/"registers"
        regs.mkdir(parents=True)
        for key in test_case.TABLES:
            (self.src/key).rename(regs/key)
        (self.src/"page.jpg").write_bytes(b"other")
        (folder/"page.jpg").write_bytes(b"correct")
        (folder/"data.ged").write_bytes(b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n1 BIRT\n2 OBJE\n3 FILE page.jpg\n0 TRLR\n")
        catalog = self.home/"inv.json"
        report = self.scan("--save",catalog)
        hit = self.scan("--find",catalog,report["inventory_sha256"],"--id","I1")["rows"][0]
        self.assertEqual(hit["local_files"],["one/page.jpg"])
        self.assertEqual(report["unresolved_links"],0)

    def test_replaced_output_folder(self):
        import runpy
        from types import SimpleNamespace
        app = SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        r = app.load("research",self.src)
        api = app.load("onboard",self.src)
        folder = self.home/"private"
        folder.mkdir()
        choice = api.checked_output(str(folder/"catalog"),r,app)
        folder.rename(self.home/"old")
        folder.mkdir()
        with self.assertRaisesRegex(ValueError,"changed catalog directory"):
            api.publish(choice,b"{}",r,app,lambda:None)
        self.assertFalse(list(folder.iterdir()))

    def test_random_names(self):
        names = {}
        for i,key in enumerate(test_case.TABLES):
            path = self.src/f"f{i}.csv"
            (self.src/key).rename(path)
            names[key]=path
        (self.src/"sheet.csv").write_bytes(b"col,field\n1,2\n")
        first = self.scan()
        self.assertIn("review_register_sets",first["blockers"])
        choice, = first["register_sets"]
        args = ("--register-set",choice["id"])
        plan = self.scan(*args)
        self.assertTrue(plan["ready_to_migrate"])
        report = self.scan(*args,"--migrate",self.w,plan["plan_sha256"])
        self.assertTrue(report["case_imported"])
        self.assertIn("verify_register_provenance",report["pending_reasons"])
        audit = json.loads(self.cli("case","audit","--json"))
        self.assertTrue(audit["references_valid"])
        self.cli("case","export",self.home/"export")
        for key,source in names.items():
            self.assertEqual(source.read_bytes(),(self.home/"export"/key).read_bytes())
        self.assertFalse(self.scan("--check",self.w/".krk-migration.json",report["receipt_sha256"],
                                   self.w,ok=False)["ready"])
        names["person-register.csv"].write_bytes(b"bad")
        self.cli("onboard",*args,"--json",root=self.src,ok=False)

    def test_isolate_alt(self):
        old = (self.src/"claims-register.csv").read_bytes().replace(b"Test",b"ObsoleteOnly")
        (self.src/"old.csv").write_bytes(old)
        (self.src/"history.csv").write_bytes(b"claim_id,seq,text\nC1,1,ObsoleteOnly\n")
        plan = self.scan()
        result = self.scan("--start",self.w,plan["plan_sha256"],ok=False)
        self.assertIn("review_unassigned_registers",result["manual_review"])
        self.assertEqual(old,(self.w/"unassigned-registers/old.csv").read_bytes())
        self.assertFalse(any(b"ObsoleteOnly" in p.read_bytes() for p in self.w.rglob("*.md")))

    def test_collection(self):
        combined = self.home/"combined"
        combined.mkdir()
        def scan(root,*args,ok=True):
            return json.loads(self.cli("onboard","--json",*args,root=root,ok=ok))
        empty = scan(combined)
        self.assertEqual(empty["next_action"],"ask_for_sources")
        self.assertTrue(empty["request"]["multiple"])
        self.assertFalse(list(combined.iterdir()))
        for i in range(2):
            folder = self.home/f"src{i}"
            folder.mkdir()
            (folder/"AGENTS.md").write_text("do not import")
            (folder/"CLAUDE.local.md").write_text("private instruction")
            original = folder/"same.txt"
            original.write_text("test"+str(i))
            pin = scan(folder)["plan_sha256"]
            target = combined/f"location{i}"
            args = ("--collect",target,pin)
            report = scan(folder,*args)
            self.assertEqual(report["copied"],1)
            self.assertEqual(original.read_bytes(),(target/"same.txt").read_bytes())
            self.assertFalse((target/"AGENTS.md").exists())
            self.cli("onboard",*args,"--json",root=folder,ok=False)
            original.write_text("changed")
            self.cli("onboard","--collect",combined/"stale",pin,"--json",root=folder,ok=False)
            self.assertFalse((combined/"stale").exists())
        self.assertEqual(scan(combined)["files"],2)

    def test_collection_boundaries(self):
        combined = self.home/"mixed"
        combined.mkdir()
        for label in ("A","B"):
            folder = self.home/label
            folder.mkdir()
            (folder/"tree.ged").write_bytes(b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n1 BIRT\n2 OBJE\n3 FILE B/page.jpg\n0 TRLR\n")
            (folder/"page.jpg").write_bytes(b"page")
            pin = json.loads(self.cli("onboard","--json",root=folder))["plan_sha256"]
            self.cli("onboard","--json","--collect",combined/label,pin,root=folder)
        marker = combined/"B/.krk-collection.json"
        raw = marker.read_bytes()
        for damaged in ("ok","lost_marker","invalid","deleted"):
            if damaged=="lost_marker":
                marker.unlink()
            if damaged=="invalid":
                marker.write_bytes(raw)
            if damaged=="deleted":
                (combined/"B/tree.ged").unlink()
            if damaged=="invalid":
                (combined/"B/tree.ged").write_bytes(b"invalid")
            args = ("onboard","--json","--tree","A/tree.ged")
            plan = json.loads(self.cli(*args,root=combined))
            self.assertEqual(plan["plan"]["copy"],2)
            self.assertEqual(plan["plan"]["excluded"],1 if damaged=="deleted" else 2)
            self.assertGreater(plan["unresolved_links"],0)
