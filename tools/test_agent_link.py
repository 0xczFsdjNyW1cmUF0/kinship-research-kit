"""Private synthetic project link checks."""
from contextlib import redirect_stdout
import io
import json
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import agent_link
import test_case


@unittest.skipUnless(sys.platform in ("darwin", "linux"), "atomic exchange required")
class AgentLink(unittest.TestCase):
    cli = test_case.Exchange.cli
    create = test_case.Exchange.create
    inspect = test_case.Exchange.inspect

    def setUp(self):
        test_case.Exchange.setUp(self)
        self.app = SimpleNamespace(**runpy.run_path(str(test_case.CODE / "toolkit.py")))
        self.select(self.src)

    def select(self, root):
        self.r = self.app.load("research", root)
        self.path = root / "AGENTS.md"

    def link(self, *args, ok=True, recheck=lambda: None):
        with redirect_stdout(io.StringIO()) as out:
            code = agent_link.main(["--json", *args], self.r, self.app, recheck)
        self.assertEqual(code, 0 if ok else 2, out.getvalue())
        return json.loads(out.getvalue())

    def apply(self, *args):
        pin = self.link(*args)["plan_sha256"]
        self.assertIsNotNone(pin)
        return self.link(*args, "--apply", pin)

    def test_roundtrip(self):
        raw = "\ufeff# Правила\r\nСохранить".encode()
        self.path.write_bytes(raw)
        preview = self.link()
        self.assertFalse(preview["ready"])
        self.assertEqual(self.path.read_bytes(), raw)
        result = self.apply()
        self.assertEqual((self.src/result["backup"]).read_bytes(), raw)
        self.assertEqual(preview["plan_sha256"], result["plan_sha256"])
        linked = self.path.read_bytes()
        self.assertTrue(linked.startswith(raw[:3]))
        self.assertEqual(self.link()["next_action"], "unchanged")
        self.app.KIT_VERSION += ".next"
        update = self.apply()
        self.assertEqual(update["operation"], "update")
        self.apply("--restore", update["before_sha256"])
        self.assertEqual(self.path.read_bytes(), linked)
        self.apply("--remove")
        self.assertEqual(self.path.read_bytes(), raw)

    def test_missing_and_modified(self):
        self.assertFalse(self.link("--remove")["written"])
        self.assertFalse(self.path.exists())
        self.apply()
        linked = self.path.read_bytes()
        for bad in (linked * 2, linked[:-5], linked.replace(b"STOP", b"start"), b"\0"):
            self.path.write_bytes(bad)
            self.assertIsNone(self.link("--remove", ok=False)["plan_sha256"])
            self.assertEqual(self.path.read_bytes(), bad)

    def test_stale_and_backup(self):
        self.path.write_bytes(b"user")
        pin = self.link()["plan_sha256"]
        self.path.write_bytes(b"edited")
        self.assertEqual(self.link("--apply", pin, ok=False)["next_action"], "stale_plan")
        result = self.apply()
        self.path.write_bytes(self.path.read_bytes() + b"more")
        restore = ("--restore", result["before_sha256"])
        self.assertEqual(self.link(*restore, ok=False)["next_action"], "review_user_changes")
        (self.src/result["backup"]).write_bytes(b"bad")
        self.assertEqual(self.link(*restore, ok=False)["next_action"], "review_backup")

    def test_race(self):
        self.path.write_bytes(b"before")
        pin = self.link()["plan_sha256"]
        swap = agent_link.exchange
        def race(fd, stage):
            self.path.write_bytes(b"concurrent")
            swap(fd, stage)
        with patch.object(agent_link, "exchange", side_effect=lambda fd, stage:
                          race(fd, stage) if self.path.read_bytes() == b"before" else swap(fd, stage)):
            with self.assertRaises(ValueError):
                self.link("--apply", pin)
        self.assertEqual(self.path.read_bytes(), b"concurrent")

    def test_private(self):
        self.path.write_bytes(b"user")
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.link()
        self.path.unlink()
        self.path.symlink_to(self.src / "person-register.csv")
        with self.assertRaises((ValueError, OSError)):
            self.link()

    def test_cli(self):
        plan = json.loads(self.cli("project", "link", "--json", root=self.src, profile=True))
        result = json.loads(self.cli("project", "link", "--json", "--apply", plan["plan_sha256"],
                                     root=self.src))
        self.assertTrue(result["written"])

    def test_init_without_instructions(self):
        self.cli("init")
        self.select(self.w)
        for args in ((), ("--apply", "0" * 64)):
            report = self.link(*args, ok=False)
            self.assertEqual(report["next_action"], "missing_managed_instructions")
            self.assertFalse(report["ready"])
            self.assertIsNone(report["plan_sha256"])
            self.assertFalse(self.path.exists())
        self.cli("store", "verify", "--live")

    def test_managed(self):
        self.create()
        self.select(self.w)
        self.assertEqual(self.link()["next_action"],"unchanged")
        self.app.KIT_VERSION += ".next"
        result = self.apply()
        self.assertEqual(result["next_action"], "review_store_drift")
        self.assertFalse(result["ready"])
        argv = result["import_preview_argv"]
        self.assertIn("--preview", argv)
        self.assertEqual(argv[argv.index("--base")+1], str(result["store"]["revision"]))
        self.assertEqual(argv[-2:], ["AGENTS.md", result["after_sha256"]])
        preview = json.loads(self.cli(*argv, profile=True))
        self.assertFalse(preview["written"])
        self.assertEqual(preview["changed"], ["AGENTS.md"])
        self.assertEqual(result["store_after"]["counts"]["changed"], 1)
        self.assertEqual(result["store_after"]["revision"], result["store"]["revision"])
        self.assertEqual(self.link("--remove", ok=False)["next_action"], "review_store_drift")
        restore = ("--restore", result["before_sha256"])
        another = self.w / "note.md"
        another.write_bytes(b"other")
        self.assertEqual(self.link(*restore, ok=False)["next_action"], "review_store_drift")
        another.unlink()
        undo = self.apply(*restore)
        self.assertEqual(undo["store_after"]["state"], "clean")
        self.cli("store", "verify", "--live")
