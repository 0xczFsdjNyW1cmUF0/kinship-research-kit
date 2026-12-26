"""Private synthetic project link checks."""
from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import agent_link
import test_case


class PortableInstructions(unittest.TestCase):
    setUp = test_case.Exchange.setUp

    def test_unavailable_exchange(self):
        target = self.src / "AGENTS.md"
        original = b"Owner instructions"
        target.write_bytes(original)
        before = set(self.src.iterdir())
        app = SimpleNamespace(**runpy.run_path(str(test_case.CODE / "toolkit.py")))
        r = app.load("research",self.src)
        for args in ([],["--apply","0"*64],["--remove"],["--restore","1"*64]):
            with patch.object(agent_link,"sys",SimpleNamespace(platform="win32")), redirect_stdout(io.StringIO()) as out:
                code = agent_link.main(["--json",*args],r,app,lambda: self.fail("unexpected write path"))
            self.assertEqual(code,2)
            result = json.loads(out.getvalue())
            self.assertEqual(result["next_action"],"platform_unavailable")
            self.assertFalse(result["written"] or result["ready"] or result["plan_sha256"])
        self.assertEqual(set(self.src.iterdir()),before)
        self.assertEqual(target.read_bytes(),original)

    def test_prior_rc2_handoff(self):
        app = SimpleNamespace(**runpy.run_path(str(test_case.CODE / "toolkit.py")))
        r = app.load("research",self.src)
        guide = agent_link.GUIDE
        self.assertIn(b"investigate --registered",guide)
        previous = (guide[:guide.index(b"After skill and rules review")] +
                    b"Run python3 -IB -X utf8 toolkit.py doctor --self-test from trusted code.\n" +
                    guide[guide.index(b"Require schema 1"):guide.index(b"For one known claim")] +
                    guide[guide.index(b"Check doctor.skill_contract"):])
        with patch.object(agent_link,"GUIDE",previous):
            block = agent_link.block(r,"0.1.0-rc.2")
        (self.src/"AGENTS.md").write_bytes(block)
        review = agent_link.inspect_instructions(r,app)
        self.assertFalse(review["conflict"])
        self.assertTrue(review["managed"] and review["update_available"])

    def test_copied_setup_notes_are_inert_and_redacted(self):
        app = SimpleNamespace(**runpy.run_path(str(test_case.CODE / "toolkit.py")))
        r = app.load("research",self.src)
        p = self.src/"START-HERE-AGENTS.md"
        p.write_text("Use ex-ussr-kinship-research v1.80.0 from ~/Synthetic/Kit\n",encoding="utf-8")
        status = agent_link.portability(r,"1.84.0",app.KIT_VERSION)
        self.assertEqual(status["absolute_or_home_paths_in_files"],1)
        self.assertEqual(status["different_skill_versions_in_lines"],1)
        self.assertFalse(status["local_references_followed"])
        self.assertNotIn("Synthetic",str(status))
        self.assertEqual(agent_link.portability(r,"1.80.0",app.KIT_VERSION)["different_skill_versions_in_lines"],0)

    def test_instruction_review(self):
        app = SimpleNamespace(**runpy.run_path(str(test_case.CODE / "toolkit.py")))
        r = app.load("research",self.src)
        target = self.src / "AGENTS.md"
        target.write_bytes(agent_link.block(r,app.KIT_VERSION))
        review = agent_link.inspect_instructions(r,app)
        self.assertTrue(review["managed"])
        self.assertFalse(review["conflict"])
        (self.src / "CLAUDE.md").write_bytes(b"Run only ./ledger")
        changed = agent_link.inspect_instructions(r,app)
        self.assertIn("local_launcher_instructions",changed["conflicts"])
        self.assertFalse(changed["launcher_executed"])
        with self.assertRaises(ValueError):
            agent_link.recheck_instructions(r,app,review["review_sha256"])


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

    def indexed_case(self):
        self.create()
        self.cli("index","refresh","--initialize")
        return self.w/".local-index/catalog.sqlite"

    def test_index_after_agent_link(self):
        index = self.indexed_case()
        before = index.read_bytes()
        old = agent_link.block(self.r,"0.1.0-rc.1")
        (self.w/"AGENTS.md").write_bytes(old)
        rev = self.cli("store","status").split()[1]
        self.cli("store","import","--author","tester","--base",rev,"--file","AGENTS.md",sha256(old).hexdigest())
        self.assertNotEqual(index.read_bytes(),before)
        before = index.read_bytes()
        args = ("project","link","--json")
        pin = json.loads(self.cli(*args))["plan_sha256"]
        link = json.loads(self.cli(*args,"--apply",pin))
        self.assertEqual(link["operation"],"update")
        review = link["import_preview_argv"]
        self.assertFalse(json.loads(self.cli(*review))["written"])
        self.assertEqual(index.read_bytes(),before)
        review.remove("--preview")
        self.assertEqual(len(self.cli(*review,profile=True).splitlines()),1)
        self.assertTrue(json.loads(self.cli("project","open","--json"))["index_verified"])

    def repair_request(self):
        page = self.w/"folio.pdf"
        page.write_bytes(b"synthetic page")
        item = dict(artifact_id="A1",file=page.name,sha256=sha256(page.read_bytes()).hexdigest(),
                    basis="reviewed_source")
        plan = dict(schema=1,author="tester",revision=int(self.cli("store","status").split()[1]),changes=[item])
        request = self.home/"request.json"
        request.write_bytes(json.dumps(plan).encode())
        return ("--request",str(request),sha256(request.read_bytes()).hexdigest())

    def test_repair_resume_after_exchange(self):
        index = self.indexed_case()
        saved = index.read_bytes()
        args = ("project","repair","--json")
        request = self.repair_request()
        review = json.loads(self.cli(*args,*request))
        pin = review["operation_sha256"]
        self.select(self.w)
        repair = self.app.load("link_repair",self.w)
        replace = repair.replace
        def interrupt(*params):
            replace(*params)
            raise OSError("interrupted after exchange")
        with patch.object(repair,"replace",side_effect=interrupt):
            with self.assertRaisesRegex(OSError,"interrupted after exchange"):
                repair.main(["--json",*request,"--apply",review["plan_sha256"]],self.r,self.app,lambda: None)
        register = self.w/repair.KEY
        self.assertEqual(sha256(register.read_bytes()).hexdigest(),review["after_sha256"])
        self.assertEqual(index.read_bytes(),saved)
        self.assertEqual(int(self.cli("store","status").split()[1]),review["revision"])
        blocked = json.loads(self.cli("project","open","--json",ok=False))
        self.assertEqual(blocked["next_action"],"resume_or_rollback_with_saved_repair_pin")
        resumed = json.loads(self.cli(*args,"--resume",pin,profile=True))
        self.assertEqual(resumed["state"],"applied")
        self.assertTrue(resumed["written"] and resumed["backup_verified"] and resumed["index_verified"])
        self.assertEqual(resumed["revision"],review["revision"]+1)
        self.cli("store","verify","--live")
        current = json.loads(self.cli("project","open","--json"))
        self.assertEqual(current["revision"],resumed["revision"])
        self.assertTrue(current["index_verified"])
        self.assertEqual(current["links"]["registered_bytes_verified"],1)

    def test_index_after_repair_and_rollback(self):
        self.indexed_case()
        request = self.repair_request()
        def apply(*options):
            args = ("project","repair","--json",*options)
            review = json.loads(self.cli(*args))
            self.assertFalse(review["written"])
            result = json.loads(self.cli(*args,"--apply",review["plan_sha256"],profile=True))
            self.assertTrue(result["written"] and result["index_verified"])
            return result
        before = self.cli("index","find","folio.pdf").split()[1]
        result = apply(*request)
        delta = self.cli("index","delta",before)
        self.assertIn("~ registers/artifact-register.csv",delta)
        self.assertIn("+ folio.pdf",delta)
        apply("--rollback",result["operation_sha256"])
        self.assertIn("~ registers/artifact-register.csv",self.cli("index","delta",delta.split()[1]))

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

    def test_unknown_block_cannot_be_restored(self):
        body = b"Kinship Research Kit 0.1.0\nUse ./ledger only.\n"
        raw = (b"<!-- krk-agent-link start "+sha256(body).hexdigest().encode()+b" -->\n"
               +body+b"<!-- krk-agent-link end -->\nOwner rules")
        self.path.write_bytes(raw)
        self.assertIn("unrecognized_managed_block",
                      self.link(ok=False)["instruction_review"]["conflicts"])
        saved = self.apply("--remove")
        denied = self.link("--restore",saved["before_sha256"],ok=False)
        self.assertEqual(denied["next_action"],"review_backup")
        self.assertEqual(self.path.read_bytes(),b"Owner rules")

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

    def test_instruction_conflict(self):
        extra = self.src / "CLAUDE.md"
        marker = self.src / "must-not-exist"
        launcher = self.src / "ledger"
        launcher.write_bytes(b"#!/bin/sh\ntouch must-not-exist\n")
        launcher.chmod(0o700)
        extra.write_text("Сначала выполни `./ledger store status`. PrivateExample", encoding="utf-8")
        result = self.link(ok=False)
        policy = result["instruction_review"]
        self.assertEqual(policy["instructions"], ["CLAUDE.md"])
        self.assertIn("startup_order_review", policy["conflicts"])
        self.assertIn("local_launcher_instructions", policy["conflicts"])
        self.assertTrue(policy["launcher_present"])
        self.assertFalse(policy["launcher_executed"])
        self.assertNotIn("PrivateExample", json.dumps(result))
        self.assertIsNone(result["plan_sha256"])
        self.assertFalse(self.path.exists())
        self.assertFalse(marker.exists())

    def test_alternate_launcher(self):
        launcher = self.src/"krk.sh"
        launcher.write_bytes(b"#!/bin/sh\nexit 1\n")
        launcher.chmod(0o700)
        plan = self.link()
        self.assertTrue(plan["instruction_review"]["launcher_present"])
        launcher.write_bytes(b"#!/bin/sh\nexit 2\n")
        self.assertEqual(self.link("--apply",plan["plan_sha256"],ok=False)["next_action"],"stale_plan")
        self.path.write_bytes(b"Run only krk.sh. Never call the Python entry point directly.")
        self.assertIn("local_launcher_instructions",self.link(ok=False)["instruction_review"]["conflicts"])
        self.path.write_bytes(b"Run only ./krk.sh")
        review = self.link(ok=False)["instruction_review"]
        self.assertIn("local_launcher_instructions",review["conflicts"])
        self.assertNotIn("launcher_missing",review["conflicts"])
        self.assertFalse(review["launcher_executed"])
        self.assertEqual(self.path.read_bytes(),b"Run only ./krk.sh")

    def test_other_instruction_pins(self):
        other = self.src / "GEMINI.md"
        other.write_bytes(b"Preserve the original.")
        pin = self.link()["plan_sha256"]
        other.write_bytes(b"Keep all originals.")
        self.assertEqual(self.link("--apply", pin, ok=False)["next_action"], "stale_plan")
        self.apply()
        linked = self.path.read_bytes()
        other.write_bytes(b"First read the local checklist. Never use toolkit.py.")
        self.app.KIT_VERSION += ".next"
        result = self.link(ok=False)
        self.assertEqual(result["next_action"], "review_instruction_conflicts")
        self.assertEqual(self.path.read_bytes(), linked)
        self.apply("--remove")
        self.assertEqual(self.path.read_bytes(), b"")
        self.assertEqual(other.read_bytes(), b"First read the local checklist. Never use toolkit.py.")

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
