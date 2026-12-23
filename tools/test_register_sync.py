"""Offline agreement of synthetic skill registers."""
import json
import shutil
import unittest

import test_case


class RegisterSync(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli
    inspect = test_case.Exchange.inspect
    create = test_case.Exchange.create

    def sync(self, *args, **kwargs):
        return json.loads(self.cli("sync-registers", "--json", *args, **kwargs))

    def test_receipt_must_differ_only_in_skill(self):
        import runpy
        api = runpy.run_path(str(test_case.CODE/"tools/register_groups.py"))
        changed,encode = api["only_skill_changed"],api["encode"]
        def receipt(skill="a"*64,folder=1):
            return encode(dict(schema=1,created={"folder":folder},plan={"skill_sha256":skill}))
        current = receipt()
        self.assertTrue(changed(receipt("b"*64),current))
        for data in (current,receipt("b"*64,2),receipt("wrong"),receipt(None),
                     b"{}",b"truncated",receipt("b"*64)+b"\n"):
            self.assertFalse(changed(data,current))

    def test_select_one(self):
        second = self.src/"Второе дело"/"registers"
        second.mkdir(parents=True)
        for name in test_case.TABLES:
            shutil.copyfile(self.src/name, second/name)
        path = second/"person-register.csv"
        path.write_bytes(path.read_bytes().replace(b"One", b"Another"))
        args = ("--into", self.w)
        report = self.sync(*args, root=self.src, ok=False)
        self.assertEqual(report["next_action"], "select_group")
        args += ("--group", "Второе дело/registers")
        pin = self.sync(*args, root=self.src, profile=True)["plan_sha256"]
        self.sync(*args, "--apply", pin, root=self.src, profile=True)
        self.assertEqual(path.read_bytes(), (self.w/"registers"/path.name).read_bytes())
        self.assertTrue(self.sync()["cards_v2"])
        self.assertTrue(self.sync()["ready"])
        self.assertFalse((self.src/".toolkit-v1").exists())

    def test_edited(self):
        self.create()
        rev = self.sync()["revision"]
        path = self.w/"registers/person-register.csv"
        path.write_bytes(path.read_bytes().replace(b"One", b"First"))
        preview = self.sync()
        self.assertFalse(preview["written"])
        self.assertEqual(preview["revision"], rev)
        path.write_bytes(path.read_bytes().replace(b"First", b"Updated"))
        self.sync("--apply", preview["plan_sha256"], ok=False)
        plan = self.sync(profile=True)
        self.assertEqual(plan["revision"], rev)
        result = self.sync("--apply", plan["plan_sha256"], profile=True)
        self.assertTrue(result["written"])
        self.assertGreater(result["revision"], rev)
        self.assertTrue(self.sync()["ready"])
        path.unlink()
        self.assertFalse(self.sync(ok=False)["ready"])

    def indexed_case(self):
        self.create()
        self.cli("index","refresh","--initialize")
        return self.w/".local-index/catalog.sqlite"

    def test_existing_index(self):
        index = self.indexed_case()
        before = index.read_bytes()
        path = self.w/"registers/person-register.csv"
        path.write_bytes(path.read_bytes().replace(b"One", b"Updated"))
        args = ("project","open","--json")
        preview = json.loads(self.cli(*args,ok=False))
        self.cli(*args,"--apply","0"*64,ok=False)
        self.assertEqual(index.read_bytes(),before)
        report = json.loads(self.cli(*args,*preview["append_argv"],profile=True))
        self.assertTrue(report["index_verified"] and report["written"])
        self.assertTrue(json.loads(self.cli(*args))["index_verified"])
        self.assertIn("Updated",self.cli("index","card","Updated"))

    def test_index_first_optional_history(self):
        index = self.indexed_case()
        args = ("project","open","--json")
        before = json.loads(self.cli(*args))
        self.assertTrue(before["index_verified"])
        saved = index.read_bytes()
        (self.w/"registers/claims-history.csv").write_bytes(b"claim_id,seq,text\nC1,1,prior\n")
        preview = json.loads(self.cli(*args,ok=False))
        self.assertEqual(index.read_bytes(),saved)
        result = json.loads(self.cli(*args,*preview["append_argv"],profile=True))
        self.assertTrue(result["written"] and result["index_verified"])
        self.assertGreater(result["revision"],before["revision"])
        self.assertTrue(json.loads(self.cli(*args))["index_verified"])
        self.assertIn("claims-history.csv",self.cli("index","find","claims-history.csv"))

    def test_index_missing_optional_source(self):
        from contextlib import closing
        import sqlite3
        index = self.indexed_case()
        with closing(sqlite3.connect(index)) as db:
            self.assertEqual(db.execute("delete from sources where kind='people'").rowcount,1)
            db.commit()
        damaged = index.read_bytes()
        (self.w/"registers/claims-history.csv").write_bytes(b"claim_id,seq,text\nC1,1,prior\n")
        args = ("project","open","--json")
        preview = json.loads(self.cli(*args,ok=False))
        result = json.loads(self.cli(*args,*preview["append_argv"],ok=False))
        self.assertTrue(result["written"])
        self.assertFalse(result["index_verified"] or result["ready"])
        self.assertEqual(result["next_action"],"check_index")
        self.assertEqual(index.read_bytes(),damaged)

    def test_index_preserves_unapproved_register(self):
        from hashlib import sha256
        index = self.indexed_case()
        saved = index.read_bytes()
        path = self.w/"registers/person-register.csv"
        path.write_bytes(path.read_bytes().replace(b"One", b"NotYetApproved"))
        note = self.w/"reviewed.md"
        note.write_bytes(b"First")
        def file_args(file):
            return ("--file",file.relative_to(self.w).as_posix(),sha256(file.read_bytes()).hexdigest())
        def command():
            return ("store","import","--author","tester","--base",self.cli("store","status").split()[1])
        message = self.cli(*command(),*file_args(note),ok=False)
        self.assertIn("written=true",message)
        self.assertIn("index_verified=false",message)
        self.assertEqual(index.read_bytes(),saved)
        self.assertIn("stale registry",self.cli("index","card","NotYetApproved",ok=False))
        note.write_bytes(b"Second")
        self.cli(*command(),*file_args(note),*file_args(path),profile=True)
        self.cli("store","verify","--live")
        self.assertIn("NotYetApproved",self.cli("index","card","NotYetApproved"))

    def test_index_late_edit_rolls_back(self):
        from contextlib import closing
        import runpy
        path = self.indexed_case()
        saved = path.read_bytes()
        idx = runpy.run_path(str(test_case.CODE/"toolkit.py"))["load"]("local_index",self.w)
        key = "registers/person-register.csv"
        person = self.w/key
        def edit_after_check(inputs):
            data = person.read_bytes()
            self.assertEqual(inputs[key],idx.sha(data))
            person.write_bytes(data.replace(b"One",b"LateEdit"))
        with closing(idx.open_private_db(path,"rw")) as db:
            with self.assertRaisesRegex(ValueError,"changed before commit"):
                idx.refresh(db,check_sources=edit_after_check)
        self.assertEqual(path.read_bytes(),saved)

    def test_partial_sync_missing_catalog(self):
        index = self.indexed_case()
        index.rename(self.home/"preserved.sqlite")
        path = self.w/"registers/person-register.csv"
        path.write_bytes(path.read_bytes().replace(b"One", b"Updated"))
        args = ("project","open","--json")
        preview = json.loads(self.cli(*args,ok=False))
        report = json.loads(self.cli(*args,*preview["append_argv"],ok=False))
        self.assertTrue(report["written"])
        self.assertFalse(report["ready"] or report["index_verified"])
        self.assertEqual(report["next_action"],"check_index")
        self.assertEqual(report["revision"],self.sync()["revision"])
        self.assertFalse(index.exists())

    def test_loss(self):
        self.create()
        path = self.w/"registers/artifact-register.csv"
        path.write_bytes(path.read_bytes().replace(b",extra", b"").replace(b',"a,b"', b""))
        report = self.sync(ok=False)
        self.assertTrue(report["preview"]["loss_sha256"])
        self.assertIsNone(report["plan_sha256"])

    def test_isolate_from_existing(self):
        self.create()
        rev = self.sync()["revision"]
        for layout in ("other/registers", "."):
            folder = self.w/layout
            folder.mkdir(parents=True, exist_ok=True)
            for name in test_case.TABLES:
                shutil.copyfile(self.src/name, folder/name)
            path = folder/"person-register.csv"
            path.write_bytes(path.read_bytes().replace(b"One", b"Another"))
            into = self.home/("flat" if layout == "." else "nested")
            args = ("--group", layout, "--into", into)
            self.assertEqual(self.sync(ok=False)["next_action"], "select_group")
            preview = self.sync(*args)
            self.assertEqual(preview["scope"],"registers_only")
            self.assertFalse(preview["other_materials_included"])
            pin = preview["plan_sha256"]
            self.sync(*args, "--apply", pin)
            self.assertEqual(path.read_bytes(), (into/"registers"/path.name).read_bytes())
            self.assertEqual(self.sync("--group", "registers")["revision"], rev)
            self.assertNotEqual(path.read_bytes(), (self.w/"registers"/path.name).read_bytes())

    def test_partial_parent(self):
        for marker in (".local-index",".research-archive"):
            parent = self.home/marker[1:]
            (parent/marker).mkdir(parents=True)
            out = parent/"new"
            report = self.sync("--into",out,root=self.src,ok=False)
            self.assertFalse(report["written"])
            self.assertFalse(out.exists())

    def test_historical_materials(self):
        from hashlib import sha256
        active = self.src/"registers"
        active.mkdir()
        for name in test_case.TABLES:
            (self.src/name).rename(active/name)
        data = b"reviewed text"
        digest = sha256(data).hexdigest()
        record = active/"artifact-register.csv"
        record.write_bytes(record.read_bytes().replace(b",extra",b",sha256").replace(b'"a,b"',digest.encode()))
        old = self.src/"history"
        shutil.copytree(active,old)
        (old/"renamed.txt").write_bytes(data)
        (old/"tool.py").write_bytes(data)
        (old/"own.ged").write_bytes(b"0 TRLR")
        for marker in (".krk-collection.json","other.ged"):
            nested = old/("nested"+marker)
            nested.mkdir()
            (nested/marker).write_bytes(b"untrusted")
            (nested/"renamed.txt").write_bytes(data)
        (self.src/"elsewhere.txt").write_bytes(data)
        args = ("--all","--into",self.w,"--recover-from","history")
        preview = self.sync(*args,root=self.src)
        self.assertFalse(preview["materials_transferred"])
        files = preview["historical_recovery"]["materials"]
        self.assertEqual([x["path"] for x in files],["history/renamed.txt"])
        with_pin = record.read_bytes()
        record.write_bytes(with_pin.replace(digest.encode(),b""))
        historical = self.sync(*args,root=self.src)["historical_recovery"]
        self.assertEqual(historical["materials"][0]["matches"]["A1"],
                         dict(basis="historical_sha256",state="review_candidate"))
        record.write_bytes(with_pin)
        claims = old/"claims-register.csv"
        original = claims.read_bytes()
        claims.write_bytes(original.replace(b"Test",b"Other"))
        self.cli("sync-registers","--json",*args,root=self.src,ok=False)
        claims.write_bytes(original)
        (old/"renamed.txt").write_bytes(b"changed")
        self.cli("sync-registers","--json",*args,"--apply",preview["plan_sha256"],root=self.src,ok=False)
        self.assertFalse(self.w.exists())
        (old/"renamed.txt").write_bytes(data)
        result = self.sync(*args,"--apply",preview["plan_sha256"],root=self.src,ok=False)
        self.assertTrue(result["materials_transferred"])
        self.assertFalse(result["ready"])
        self.assertTrue(result["registers_verified"])
        recovered = self.w/"recovery"/(digest+".data")
        self.assertEqual(recovered.read_bytes(),data)
        recovered.write_bytes(b"tamper")
        self.assertIn("STOP",self.cli("sync-registers","--json",*args,"--verify",result["receipt_sha256"],root=self.src,ok=False))
