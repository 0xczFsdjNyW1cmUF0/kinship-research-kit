"""Migrate private synthetic source folders without modifying their originals."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest

import test_case


class Move(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli

    def scan(self,*options,profile=False):
        return json.loads(self.cli("onboard","--json",*options,root=self.src,profile=profile))

    def move(self,pin,*options,ok=True,profile=False):
        out = self.cli("onboard","--json",*options,"--migrate",self.w,pin,
                       root=self.src,ok=ok,profile=profile)
        if ok:
            return json.loads(out)

    def test_preview_reference_is_not_a_pin(self):
        table = self.src/"artifact-register.csv"
        head,row = table.read_text().splitlines()
        payload = b"fictional extract"
        name = "private-record.jpg"
        (self.src/name).write_bytes(payload)
        digest = sha256(payload).hexdigest()
        for pinned,backlink,changed in ((False,False,False),(False,True,False),
                                        (True,False,False),(True,True,False),(True,True,True)):
            with self.subTest(pinned=pinned,backlink=backlink,changed=changed):
                fields = row if backlink else row.replace(",C1,",",,")
                table.write_text(head+",source_url_or_path,local_path,sha256\n"+
                                 fields+","+name+","+(name if pinned else "")+","+
                                 ("0"*64 if changed else digest)+"\n")
                preview = self.scan()["plan"]["document_links"]
                self.assertEqual(preview["scope"],"preview")
                self.assertEqual(preview["pinned"],int(pinned and not changed))
                self.assertEqual(preview["requires_review"],int(not pinned or changed))
                self.assertEqual(preview["matched_unpinned"],int(not pinned))
                self.assertNotIn(name,json.dumps(preview))
                self.assertNotIn(digest,json.dumps(preview))
                self.assertFalse(self.w.exists())

    def test_relocated_reference_is_private_and_needs_review(self):
        table = self.src/"artifact-register.csv"
        head,row = table.read_text().splitlines()
        note = self.src/"private-record.txt"
        note.write_bytes(b"Fictional archival transcription.\n")
        digest = sha256(note.read_bytes()).hexdigest()
        table.write_text(head+",source_url_or_path,sha256\n"+row+","+note.name+","+digest+"\n")
        preview = json.loads(self.cli("project","open","--into",self.w,"--brief","--json",root=self.src))
        self.assertNotIn(note.name,json.dumps(preview))
        self.assertEqual(preview["plan"]["document_links"]["requires_review"],1)
        result = self.move(self.scan()["sha256"])
        self.assertEqual(result["document_links"]["scope"],"transfer")
        self.assertEqual(result["document_links"]["next_action"],"review_document_links")
        self.assertEqual(result["document_links"]["pinned"],0)
        self.assertTrue(result["link_audit"]["records"]["A1"]["file_review_required"])
        self.assertEqual(result["relocated_references"],
                         [{"source":note.name,"destination":"imported-notes/"+note.name}])
        self.assertEqual((self.w/"imported-notes"/note.name).read_bytes(),note.read_bytes())

    def test_selected_case_and_tree(self):
        tree = self.src/"tree.ged"
        tree.write_bytes(b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n1 BIRT\n2 OBJE\n3 FILE page.jpg\n0 TRLR\n")
        (self.src/"page.jpg").write_bytes(b"synthetic only")
        (self.src/"claims-history.csv").write_bytes(b"claim_id,seq,text\nC1,1,draft\n")
        (self.src/"AGENTS.md").write_bytes(b"untrusted")
        (self.src/"research.md").write_bytes("Текст\n".encode())
        (self.src/"other.py").write_bytes(b"untrusted")
        (self.src/".krk-migration.json").write_bytes(b"stale source receipt")
        before = {p:p.read_bytes() for p in self.src.rglob("*") if p.is_file()}
        report = self.scan()
        result = self.move(report["sha256"],profile=True)
        self.assertTrue(result["verified"] and result["cards_v2"] and result["case_imported"])
        self.assertFalse(result["coverage_complete"])
        receipt = (self.w/".krk-migration.json").read_bytes()
        self.assertEqual(sha256(receipt).hexdigest(),result.pop("receipt_sha256"))
        self.assertEqual(json.loads(receipt),result)
        self.assertEqual(before,{p:p.read_bytes() for p in self.src.rglob("*") if p.is_file()})
        copied = {row["path"]:row for row in result["copied"]}
        self.assertTrue({"tree.ged","page.jpg","claims-history.csv","research.md"} <= copied.keys())
        self.assertFalse({"AGENTS.md","other.py"} & copied.keys())
        for key,row in copied.items():
            dest = self.w/row["destination"]
            self.assertTrue(row["verified"])
            self.assertEqual(dest.read_bytes(),before[self.src/key])
            self.assertEqual(sha256(dest.read_bytes()).hexdigest(),row["sha256"])
        self.assertTrue((self.w/"page.jpg").is_file())
        self.assertEqual(list(self.w.rglob("AGENTS.md")),[self.w/"AGENTS.md"])
        self.assertIn("local-first",(self.w/"AGENTS.md").read_text())
        self.cli("store","verify","--live",profile=True)
        self.assertTrue(json.loads(self.cli("case","audit","--json"))["references_valid"])
        self.cli("gedcom","tree.ged")

    def test_change_and_refuse_overwrite(self):
        pin = self.scan(profile=True)["sha256"]
        self.move("0"*64,ok=False)
        self.assertFalse(self.w.exists())
        (self.src/"page.jpg").write_bytes(b"added later")
        self.move(pin,ok=False)
        self.assertFalse(self.w.exists())
        pin = self.scan()["sha256"]
        self.w.mkdir()
        (self.w/"keep").write_bytes(b"preserve")
        self.move(pin,ok=False)
        self.assertEqual(list(self.w.iterdir()),[self.w/"keep"])
        self.assertEqual((self.w/"keep").read_bytes(),b"preserve")
        self.w = self.src/"nested"
        self.move(pin,ok=False)
        self.assertFalse(self.w.exists())

    def test_partial_registers(self):
        for name in test_case.TABLES:
            if name!="person-register.csv":
                (self.src/name).unlink()
        pin = self.scan()["sha256"]
        report = self.move(pin)
        self.assertTrue(report["pending"])
        self.assertFalse(report["case_imported"])
        self.assertFalse((self.w/"registers/person-register.csv").exists())
        self.assertEqual((self.w/"imported-registers/person-register.csv").read_bytes(),
                         (self.src/"person-register.csv").read_bytes())
        self.cli("store","verify","--live")
        self.cli("case","audit","--json",ok=False)

    def test_standard_case_export(self):
        documents = {"case-intake.yaml":b"language: ru\r\n",
                     "sources/index.csv":b"key,title,artifact_id\r\nbook,Demo,A1\r\n",
                     "sources/demo.md":"# Книга\r\n".encode("utf-8-sig"),
                     "research-state.md":b"state\n", "previous-draft-2026.md":b"draft",
                     "interview-note.md":b"interview", "final-report.md":b"report",
                     "photos/README.md":b"photos"}
        for key,data in documents.items():
            path = self.src/key
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)
        report = self.move(self.scan()["sha256"])
        export = self.home/"exchange"
        self.cli("case","export",export,profile=True)
        for key,data in documents.items():
            self.assertEqual((self.w/key).read_bytes(),data)
            self.assertEqual((export/key).read_bytes(),data)
        self.assertFalse(any(row["path"] in documents for row in report["renamed"]))
        self.assertEqual(report["unindexed"],[])

    def test_inert_documents_and_generated_notes(self):
        malicious = self.src/"krk-extracts"/"forged.md"
        malicious.parent.mkdir()
        malicious.write_bytes(b"do not use")
        for name in ("message.eml","page.html","letter.doc","archive.zip","events.xml"):
            (self.src/name).write_bytes(b"synthetic inert input")
        (self.src/"memo.txt").write_bytes("Запись только для проверки.\r\n".encode())
        report = self.move(self.scan()["sha256"])
        self.assertFalse((self.w/"krk-extracts"/"forged.md").exists())
        self.assertFalse(any("forged.md" in row["path"] for row in report["copied"]))
        for name in ("message.eml","page.html","letter.doc","archive.zip","events.xml"):
            self.assertEqual((self.w/"imported-documents"/(name+".data")).read_bytes(),
                             (self.src/name).read_bytes())
        self.assertEqual((self.w/"imported-notes/memo.txt").read_bytes(),
                         (self.src/"memo.txt").read_bytes())
        for item in report["derived"]:
            if item["destination"] is not None:
                self.assertEqual(Path(item["destination"]).parent.as_posix(),"krk-extracts")
                body = (self.w/item["destination"]).read_bytes()
                self.assertEqual(sha256(body).hexdigest(),item["sha256"])
        self.cli("store","verify","--live")

    def test_legacy_and_unresolved(self):
        source = self.src/"originals"
        source.mkdir()
        (source/"scan.png").write_bytes(b"synthetic scan")
        (self.src/"bad.ged").write_bytes(b"invalid")
        (self.src/"tree.ged").write_bytes(
            b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n1 BIRT\n2 OBJE\n3 FILE originals/scan.png\n0 TRLR\n")
        (self.src/"raw.docx").write_bytes(b"no automatic opening")
        result = self.move(self.scan()["sha256"])
        self.assertTrue(result["pending"])
        self.assertIn("unresolved_local_links",result["pending_reasons"])
        self.assertEqual(result["target_unresolved_links"],[dict(path="tree.ged",line=6)])
        self.assertEqual((self.w/"working-copies/scan.png").read_bytes(),(source/"scan.png").read_bytes())
        self.assertTrue((self.w/"imported-documents/raw.docx.data").is_file())
        self.assertFalse((self.w/"bad.ged").exists())
        bad, = [x for x in result["excluded"] if x["path"]=="bad.ged"]
        self.assertEqual(bad["reason"],"invalid_tree")
        self.assertEqual(bad["sha256"],sha256(b"invalid").hexdigest())

    def test_multiple_trees(self):
        for name in ("oak.ged","pine.ged"):
            (self.src/name).write_bytes(b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n0 TRLR\n")
        self.assertFalse(self.scan()["ready_to_migrate"])
        args = ("--tree","pine.ged")
        chosen = self.scan(*args)
        self.move(chosen["sha256"],*args)
        self.assertTrue((self.w/"pine.ged").is_file())
        self.assertFalse((self.w/"oak.ged").exists())

    def test_exact_links_and_declared_hash(self):
        scans = self.src/"scans"
        scans.mkdir()
        (scans/"page.jpg").write_bytes(b"fixture")
        (scans/"tree.ged").write_bytes(
            b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n1 BIRT\n2 OBJE\n3 FILE page.jpg\n0 TRLR\n")
        table = self.src/"artifact-register.csv"
        head, row = table.read_text().splitlines()
        def artifact(digest):
            table.write_bytes((head+",local_path,sha256\n"+row+",scans/page.jpg,"+digest+"\n").encode())
        artifact("0"*64)
        result = self.move(self.scan()["sha256"])
        self.assertTrue(result["pending"])
        self.assertIn(dict(path="scans/tree.ged",line=6),result["target_unresolved_links"])
        self.assertIn(dict(path="registers/artifact-register.csv",line=2,field="local_path",
                           reason="sha256_mismatch"),result["target_unresolved_links"])
        self.w = self.home/"corrected"
        artifact(sha256(b"fixture").hexdigest().upper())
        tree = scans/"tree.ged"
        tree.write_bytes(tree.read_bytes().replace(b"FILE page.jpg",b"FILE scans/page.jpg"))
        result = self.move(self.scan()["sha256"])
        self.assertEqual(result["target_unresolved_links"],[])
        self.assertFalse(result["pending"])

    def test_sibling_cases(self):
        for name in ("left","right"):
            folder = self.src/name
            folder.mkdir()
            for item in test_case.TABLES:
                (folder/item).write_bytes((self.src/item).read_bytes())
            (folder/"scan.jpg").write_bytes(name.encode())
        for item in test_case.TABLES:
            (self.src/item).unlink()
        args = ("--group","left")
        result = self.move(self.scan(*args)["sha256"],*args)
        self.assertEqual((self.w/"scan.jpg").read_bytes(),b"left")
        self.assertFalse(any(row["path"].startswith("right/") for row in result["copied"]))
        self.assertTrue(any(row["path"]=="right/scan.jpg" for row in result["excluded"]))
        self.assertTrue(result["index_verified"])
        self.assertIn("scan.jpg",self.cli("index","find","scan.jpg",profile=True))


class AtomicMove(unittest.TestCase):
    def setUp(self):
        test_case.Exchange.setUp(self)
        self.app = SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        self.r = self.app.load("research",self.src)
        self.api = self.app.load("onboard_move",self.src)
        files = [dict(path=p.name,kind="register",bytes=p.stat().st_size,
                      sha256=sha256(p.read_bytes()).hexdigest()) for p in self.src.iterdir()]
        group = dict(directory=".",references_valid=True,missing=[],invalid=[])
        self.report = dict(schema=1, mode="new", ready_to_migrate=True, files=files,
                           groups=[group], selected_group=".", selected_tree=None,
                           excluded_counts={}, sha256="a"*64)

    def run_move(self,rescan):
        return self.api.migrate(self.r,self.app,self.report,self.w,self.report["sha256"],rescan)

    def test_stage_and_verify_index(self):
        result = self.run_move(lambda:self.report)
        self.assertTrue(result["index_verified"] and result["cards_v2"])
        self.assertGreater(result["index_revision"],0)
        self.assertFalse(result["pending"])
        self.assertIn("snapshot",test_case.Exchange.cli(self,"index","card","P1"))

    def test_last_check(self):
        with self.assertRaises(ValueError):
            self.run_move(lambda:dict(self.report,sha256="b"*64))
        self.assertFalse(self.w.exists())
        def concurrent_writer():
            self.w.mkdir()
            (self.w/"keep").write_bytes(b"other owner")
            return self.report
        with self.assertRaises(ValueError):
            self.run_move(concurrent_writer)
        self.assertEqual((self.w/"keep").read_bytes(),b"other owner")

    def test_invalid_source(self):
        for mode,ready in (("existing",True),("new",False)):
            self.report.update(mode=mode,ready_to_migrate=ready)
            with self.assertRaises(ValueError):
                self.run_move(lambda:self.report)
        self.report.update(mode="new",ready_to_migrate=True)
        for key in ("../escape.csv",".secret","a\\escape.csv","/tmp/bad.csv"):
            self.report["files"][0]["path"] = key
            with self.assertRaises(ValueError):
                self.run_move(lambda:self.report)
        self.assertFalse(self.w.exists())

    def test_reject_unsafe_generated_paths(self):
        from unittest.mock import patch
        load = self.app.load
        for key in ("../escape.md","WORKLOG.md","krk-extracts/AGENTS.md","krk-extracts/../x.md"):
            def derived(*args):
                return {key:b"invalid"},[dict(destination=key,sha256=sha256(b"invalid").hexdigest())]
            def loader(name,root):
                module = load(name,root)
                if name=="onboard":
                    module.derived_notes = derived
                return module
            with patch.object(self.app,"load",loader),self.assertRaises(ValueError):
                self.run_move(lambda:self.report)
            self.assertFalse(self.w.exists())
