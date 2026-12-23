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
