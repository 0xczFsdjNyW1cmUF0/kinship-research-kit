"""Drift can be simulated without installing or running the upstream package."""
import json
from pathlib import Path
import unittest
import test_case
import skill_changes


class Changes(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli

    def fake(self):
        folder = self.home/"fixture"
        folder.mkdir()
        (folder/"assets").mkdir()
        (folder/"SKILL.md").write_text('---\nmetadata:\n  version: "9.0.0"\n---\n')
        for name,text in test_case.TABLES.items():
            (folder/"assets"/name).write_text(text)
        return folder

    def test_incompatible(self):
        root = self.fake()
        path = root/"assets/person-register.csv"
        path.write_text("obsolete,private_token\n")
        result = json.loads(self.cli("project","compat","--skill-root",root,"--json",root=self.src,ok=False))
        self.assertEqual(result["mode"],"disabled")
        self.assertTrue(result["developer_alert"]["urgent"])
        self.assertNotIn("private_token",str(result["developer_alert"]))
        self.assertNotIn(str(root),str(result))
        self.assertFalse((self.src/".toolkit-v1").exists())

    def test_changed(self):
        root = self.fake()
        info = json.loads(self.cli("project","compat","--skill-root",root,"--json",root=self.src,ok=False))
        self.assertEqual(info["version"],"9.0.0")
        self.assertIn("sqlite",info["affected"])
        self.assertFalse(info["full_integration"])

    def test_removed_header(self):
        root = self.fake()
        (root/"assets/claims-register.csv").unlink()
        report = json.loads(self.cli("project","open","--skill-root",root,"--json",root=self.src,ok=False))
        self.assertFalse(report["ready"])
        self.assertEqual(report["compatibility"]["mode"],"disabled")

    def test_nested_additions(self):
        root = self.fake()
        folder = root/"scripts/nested"
        folder.mkdir(parents=True)
        for name in ("probe.py","extra.json"):
            (folder/name).write_text("private")
        report = json.loads(self.cli("project","compat","--skill-root",root,"--json",root=self.src,ok=False))
        self.assertEqual(report["added_files"],2)
        self.assertNotIn("probe.py",str(report))

    def test_stop_exchange(self):
        from unittest.mock import patch
        import os
        root = self.fake()
        (root/"assets/claims-register.csv").unlink()
        alert = self.home/"alert.json"
        with patch.dict(os.environ,KRK_SKILL_ROOT=str(root)):
            for operation in (("start","--json"),("case","import",self.src,"a"*64),
                              ("onboard","--auto",self.w,"a"*64,"--json")):
                report = json.loads(self.cli(*operation,root=self.src,ok=False))
                self.assertEqual(report["next_action"],"stop_integration_notify_owner")
            self.cli("project","compat","--json","--alert-out",alert,root=self.src,ok=False)
            self.assertFalse(json.loads(alert.read_text())["sent"])
            self.assertNotIn(str(self.home),alert.read_text())
            self.assertFalse(self.w.exists())
