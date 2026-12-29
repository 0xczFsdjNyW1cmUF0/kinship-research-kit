"""Private synthetic migration follow-up. Neither side may be updated."""
from hashlib import sha256
import json
import unittest

import test_case


class MigrationCheck(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli

    def migrate(self,*selection):
        plan = json.loads(self.cli("onboard",*selection,"--json",root=self.src))
        self.receipt = self.home/"verified.json"
        raw = self.cli("onboard",*selection,"--migrate",self.w,plan["sha256"],"--json",root=self.src)
        self.receipt.write_bytes(raw.encode())
        self.args = ("onboard","--check",self.receipt,sha256(raw.encode()).hexdigest(),self.w,"--json")
        return json.loads(raw)

    def verify(self,ok=True,profile=False):
        return json.loads(self.cli(*self.args,root=self.src,ok=ok,profile=profile))

    def test_link_reporting_is_inside_final_verification(self):
        import onboard_check,runpy
        from types import SimpleNamespace
        self.migrate()
        app=SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        load=app.load
        source=load("research",self.src)
        move=load("onboard_move",self.src)
        original=move.predict_links
        def late_change(*args,**kwargs):
            result=original(*args,**kwargs)
            if kwargs.get("resume"):
                (self.w/"late.txt").write_text("new file")
            return result
        move.predict_links=late_change
        app.load=lambda name,root:move if name=="onboard_move" else load(name,root)
        with self.assertRaisesRegex(ValueError,"migration files changed"):
            onboard_check.check(source,app,*map(str,self.args[2:5]))
        self.assertTrue((self.w/"late.txt").exists())

    def test_migration_stamp(self):
        import onboard_check
        from types import SimpleNamespace
        def scan(root,state):
            state["files"].update(path.name for path in root.iterdir() if path.is_file())
        source = SimpleNamespace(ROOT=self.src,boundary={"workspace":scan})
        stamp = lambda: onboard_check.migration_stamp(source)
        initial = stamp()
        path = self.src/"late.txt"
        path.write_bytes(b"first")
        added = stamp()
        self.assertNotEqual(initial,added)
        replacement = self.src/"replacement.txt"
        replacement.write_bytes(b"other")
        replacement.replace(path)
        self.assertNotEqual(added,stamp())

    def test_verified_and_changed(self):
        image = self.src/"page.jpg"
        image.write_bytes(b"synthetic")
        receipt = self.migrate()
        report = self.verify(profile=True)
        self.assertTrue(report["ready"])
        self.assertEqual(report["progress"]["matched"],len(receipt["copied"]))
        self.assertTrue(report["index"]["verified"] and report["store"]["verified"])
        original = (self.w/"page.jpg").read_bytes()
        image.write_bytes(b"edited")
        (self.src/"later.txt").write_bytes(b"new")
        report = self.verify(False)
        self.assertFalse(report["ready"])
        self.assertIn(dict(path="page.jpg",state="changed"),report["source_changes"])
        self.assertIn(dict(path="later.txt",state="new"),report["source_changes"])
        self.assertEqual(original,(self.w/"page.jpg").read_bytes())
        (self.w/"page.jpg").unlink()
        report = self.verify(False)
        self.assertIn(dict(path="page.jpg",state="missing"),report["destination_changes"])
        self.assertFalse((self.w/"page.jpg").exists())

    def test_changed_direct_note_reduces_text_coverage(self):
        (self.src/"reading.md").write_text("Notes",encoding="utf-8")
        receipt = self.migrate()
        note, = [x for x in receipt["copied"] if x["path"]=="reading.md"]
        before = self.verify()["text_summary"]
        (self.w/note["destination"]).unlink()
        changed = self.verify(False)
        self.assertEqual(changed["text_coverage"],"partial")
        self.assertEqual(changed["text_summary"]["searchable"],before["searchable"]-1)
        self.assertIn("changed",{g["reason"] for g in changed["text_summary"]["groups"]})

    def test_partial_and_newer_store(self):
        (self.src/"other.xyz").write_bytes(b"unsupported")
        self.migrate()
        report = self.verify(False)
        self.assertEqual(report["status"],"partial")
        self.assertTrue(report["manual_review"])
        self.assertTrue(report["transfer_verified"] and report["local_work_ready"])
        self.assertEqual(report["optional_review"],["review_exclusions"])
        self.assertFalse(report["ready"] or report["coverage_complete"])
        old = report["store"]["revision"]
        path = self.w/"WORKLOG.md"
        data = path.read_bytes()+b"\nMore work\n"
        path.write_bytes(data)
        self.cli("store","import","--base",str(old),"--author","agent","--file","WORKLOG.md",sha256(data).hexdigest())
        report = self.verify(False)
        self.assertGreater(report["store"]["revision"],old)
        self.assertIn("preserve_newer_versions",report["manual_review"])
        self.assertFalse(report["local_work_ready"])
        self.assertEqual(report["optional_review"],["review_exclusions"])
        self.assertEqual(path.read_bytes(),data)
        self.assertNotEqual(report["next_action"],"complete")

    def test_receipt_and_index(self):
        self.migrate()
        index = self.w/".local-index/catalog.sqlite"
        index.rename(self.home/"preserved.sqlite")
        report = self.verify(False)
        self.assertFalse(report["index"]["verified"])
        self.assertFalse(report["local_work_ready"])
        self.assertEqual(report["optional_review"],[])
        self.assertFalse(index.exists())
        self.receipt.write_bytes(self.receipt.read_bytes()+b" ")
        self.assertIn("STOP",self.cli(*self.args,root=self.src,ok=False))

    def test_unrelated_destination(self):
        self.migrate()
        other = self.home/"other"
        self.cli("init",root=other)
        self.assertIn("STOP",self.cli(*self.args[:-2],other,"--json",root=self.src,ok=False))

    def test_internal_receipt_and_tree_removal(self):
        tree = self.src/"tree.ged"
        tree.write_bytes(b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n0 TRLR\n")
        receipt = self.migrate()
        internal = self.w/".krk-migration.json"
        self.assertEqual(receipt["receipt_sha256"],sha256(internal.read_bytes()).hexdigest())
        self.receipt.unlink()
        self.args = ("onboard","--check",internal,receipt["receipt_sha256"],self.w,"--json")
        self.assertTrue(self.verify()["ready"])
        tree.unlink()
        (self.w/"other.ged").write_bytes(b"edited")
        report = self.verify(False,profile=True)
        self.assertIn(dict(path="tree.ged",state="missing"),report["source_changes"])
        self.assertIn(dict(path="other.ged",state="new"),report["destination_changes"])
        internal.write_bytes(internal.read_bytes()+b" ")
        self.assertIn("STOP",self.cli(*self.args,root=self.src,ok=False))

    def test_partial_selection(self):
        other = self.src/"second"
        other.mkdir()
        (other/"person-register.csv").write_bytes((self.src/"person-register.csv").read_bytes())
        self.migrate("--group",".")
        report = self.verify(False)
        self.assertEqual(report["status"],"partial")
        self.assertIn("review_exclusions",report["manual_review"])
        self.assertGreater(report["progress"]["excluded"],0)

    def test_external_receipt_detects_damaged_internal_record(self):
        self.migrate()
        internal = self.w/".krk-migration.json"
        internal.write_bytes(b"{}")
        report = self.verify(False)
        self.assertIn("verify_saved_receipt",report["manual_review"])
        self.assertEqual(internal.read_bytes(),b"{}")

    def test_partial_text_and_tampered_derivative(self):
        (self.src/"display.html").write_bytes(b"<p>One</p><script>hidden</script>")
        receipt = self.migrate()
        row, = receipt["derived"]
        output = self.w/row["destination"]
        self.assertNotIn(b"hidden",output.read_bytes())
        report = self.verify(not receipt["pending"])
        self.assertEqual(report["text_coverage"],"partial")
        self.assertEqual(report["text_summary"],receipt["text_summary"])
        self.assertEqual(report["text_summary"]["groups"][0]["reason"],"visible_html_only")
        self.assertEqual(report["destination_changes"],[])
        output.write_bytes(b"edited")
        report = self.verify(False)
        self.assertIn("verify_derived_text",report["manual_review"])
        self.assertEqual(report["text_summary"]["searchable"],0)
        self.assertIn(dict(path=row["destination"],state="changed"),report["destination_changes"])

    def test_receipt_before_text_summary(self):
        def encoded(data):
            return json.dumps(data,sort_keys=True,separators=(",",":")).encode()
        inventory = self.home/"prior.json"
        self.cli("onboard","--save",inventory,"--json",root=self.src)
        old = json.loads(inventory.read_bytes())
        old.pop("sha256")
        old["biography"]["summary"].pop("text_summary")
        receipt = self.migrate()
        receipt.pop("receipt_sha256")
        receipt.pop("text_summary")
        receipt["biography"].pop("text_summary")
        receipt["sha256"] = sha256(encoded(old)).hexdigest()
        raw = encoded(receipt)
        internal = self.w/".krk-migration.json"
        internal.write_bytes(raw)
        self.args = ("onboard","--check",internal,sha256(raw).hexdigest(),self.w,"--json")
        report = self.verify()
        self.assertTrue(report["ready"])
        self.assertEqual(report["text_summary"]["total"],0)
