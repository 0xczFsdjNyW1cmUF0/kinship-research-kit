"""Portable document keys and core Windows/POSIX acceptance scenarios."""
from hashlib import sha256
from pathlib import Path
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest

CODE = Path(__file__).resolve().parents[1]


class Platforms(unittest.TestCase):
    def test_windows_keys(self):
        check = runpy.run_path(str(CODE/"tools/windows_fs.py"))["check_key"]
        self.assertEqual(check("reports/Дело 1.md"), ("reports", "Дело 1.md"))
        for name in ("../x","a//b","a/./b","/x","c:/x","a\\b","file:stream","CON.txt",
                     "LPT2.md","nul","name. ","a./b","a/b.","COM¹.txt","folder/aux.log"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                check(name)

    def test_core(self):
        self.addCleanup(os.umask,os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        work = home/"Семейное дело 1"

        def run(*args, root=work, data="", ok=True):
            proc = subprocess.run([sys.executable,"-IB","-X","utf8",CODE/"toolkit.py",
                                   "--workspace",root,*args],input=data,cwd=home,
                                  capture_output=True,encoding="utf-8")
            self.assertEqual(proc.returncode==0,ok,proc.stdout+proc.stderr)
            self.assertNotIn("Traceback",proc.stderr)
            return proc.stdout

        run("init")
        card = json.loads((CODE/"examples/card.json").read_text())
        card["summary"] = "Проверка Ёлки"
        run("store","record","--author","agent",data=json.dumps(card))
        run("store","record","--author","second",data=json.dumps(card),ok=False)
        self.assertIn("Ёлки",run("store","search","елки","--literal"))
        run("index","refresh","--initialize")
        (work/"пример.ged").write_bytes((CODE/"examples/sample.txt").read_bytes())
        run("gedcom","пример.ged")
        snap, digest = run("store","backup").splitlines()[-1].rsplit(" ",1)
        other = home/"Восстановлено"
        run("restore",snap,digest,root=other)
        run("store","verify","--live",root=other)
        self.assertIn("Ёлки",run("store","context","sample",root=other))
        self.assertFalse((other/"пример.ged").exists())

    def test_doctor(self):
        p = subprocess.run([sys.executable,"-IB",CODE/"toolkit.py","doctor"],
                           cwd=CODE, text=True, capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)
        result = json.loads(p.stdout)
        self.assertEqual(result["schema"],1)
        self.assertTrue(result["fts5"])
        self.assertFalse(result["network_authorized"])
        self.assertIn("case",result["commands"])
        self.assertNotIn(str(Path.home()),p.stdout)


class Recovery(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.work = self.home/"Исходное дело"
        self.cli(self.work, "init")
        self.profile = self.home/"профиль.json"
        self.profile.write_text(json.dumps({"workspace": str(self.work)}))

    def cli(self, root, *args, error=None):
        option = "--profile" if root.suffix == ".json" else "--workspace"
        p = subprocess.run([sys.executable, "-IB", "-X", "utf8", CODE/"toolkit.py",
                            option, root, *args], cwd=self.home, capture_output=True, encoding="utf-8")
        self.assertNotIn("Traceback", p.stderr)
        self.assertEqual(p.returncode, 0 if error is None else 1, p.stdout+p.stderr)
        if error is not None:
            self.assertIn("STOP: "+error, p.stderr)
        return p.stdout

    def snapshot(self):
        output = self.cli(self.profile, "store", "backup")
        source, digest = output.splitlines()[-1].rsplit(" ", 1)
        self.assertEqual(sha256(Path(source).read_bytes()).hexdigest(), digest)
        return Path(source), digest

    def test_restore_with_profile(self):
        plan = self.work/"RESEARCH-PLAN.md"
        data = "Проверка восстановления\r\n".encode("utf-8-sig")
        revision = self.cli(self.work, "store", "status").split()[1]
        plan.write_bytes(data)
        self.cli(self.work, "store", "import", "--base", revision, "--author", "agent",
                 "--file", plan.name, sha256(data).hexdigest())
        status = self.cli(self.work, "store", "status")
        source, digest = self.snapshot()
        target = self.home/"Новое дело"
        profile = self.home/"restore.json"
        profile.write_text(json.dumps({"workspace": str(target)}))
        self.cli(profile, "restore", source, digest)
        self.assertEqual((target/plan.name).read_bytes(), data)
        self.assertEqual(self.cli(target, "store", "status"), status)
        self.assertIn("verified", self.cli(profile, "store", "verify", "--live"))
        self.assertEqual(sha256(source.read_bytes()).hexdigest(), digest)
        if os.name == "nt":
            private = runpy.run_path(str(CODE/"tools/windows_fs.py"))["private"]
            for item in (target, *target.rglob("*")):
                private(item, directory=item.is_dir())

    def test_reject_incomplete_or_changed_snapshot(self):
        source, digest = self.snapshot()
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                copy = self.home/("copy"+suffix+".sqlite")
                copy.write_bytes(source.read_bytes())
                Path(str(copy)+suffix).touch()
                target = self.home/("restore"+suffix)
                self.cli(target, "restore", copy, digest, error="expected a standalone snapshot")
                self.assertFalse(target.exists())
        damaged = self.home/"damaged.sqlite"
        damaged.write_bytes(source.read_bytes()[:-1])
        target = self.home/"Неполное дело"
        self.cli(target, "restore", damaged, digest, error="snapshot digest mismatch")
        self.assertFalse((target/".toolkit-v1").exists())
        self.assertFalse((target/"WORKLOG.md").exists())
        self.assertEqual(sha256(source.read_bytes()).hexdigest(), digest)

    @unittest.skipUnless(os.name == "nt", "requires Windows DACLs")
    def test_windows_acl_refusal(self):
        import win32security as security

        def grant_read_attributes(item):
            # Add only FILE_READ_ATTRIBUTES to the disposable test object.
            flags = security.DACL_SECURITY_INFORMATION
            sd = security.GetFileSecurity(str(item), flags)
            acl = sd.GetSecurityDescriptorDacl()
            everyone = security.ConvertStringSidToSid("S-1-1-0")
            acl.AddAccessAllowedAce(security.ACL_REVISION, 0x80, everyone)
            sd.SetSecurityDescriptorDacl(1, acl, 0)
            security.SetFileSecurity(str(item), flags, sd)

        source, digest = self.snapshot()
        for kind in ("file", "directory"):
            with self.subTest(kind=kind):
                folder = self.home/kind
                folder.mkdir(mode=0o700)
                copy = folder/"snapshot.sqlite"
                copy.write_bytes(source.read_bytes())
                grant_read_attributes(copy if kind == "file" else folder)
                target = self.home/("restore-"+kind)
                self.cli(target, "restore", copy, digest, error="private Windows ACL required")
                self.assertFalse(target.exists())
                self.assertEqual(sha256(copy.read_bytes()).hexdigest(), digest)
        grant_read_attributes(self.profile)
        self.cli(self.profile, "store", "status", error="private Windows ACL required")
        self.cli(self.work, "store", "verify", "--live")
        grant_read_attributes(self.work)
        self.cli(self.work, "store", "status", error="private Windows ACL required")

    @unittest.skipUnless(os.name == "nt", "requires Windows sharing semantics")
    def test_windows_snapshot_pinned(self):
        source, digest = self.snapshot()
        replacement = self.home/"replacement.sqlite"
        replacement.write_bytes(b"synthetic replacement")
        locked_file = runpy.run_path(str(CODE/"tools/windows_fs.py"))["locked_file"]
        with locked_file(source) as stream:
            with self.assertRaises(PermissionError) as denied:
                os.replace(replacement, source)
            self.assertIn(denied.exception.winerror, (5, 32))
            self.assertEqual(sha256(stream.read()).hexdigest(), digest)
        self.assertEqual(sha256(source.read_bytes()).hexdigest(), digest)
