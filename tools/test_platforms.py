"""Portable document keys and core Windows/POSIX acceptance scenarios."""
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
