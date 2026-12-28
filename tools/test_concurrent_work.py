"""Synthetic concurrent writers, private scratch space and card redaction."""
from contextlib import closing, contextmanager, redirect_stdout
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_drift


class ConcurrentWork(unittest.TestCase):
    setUp = test_drift.Drift.setUp
    cli = test_drift.Drift.cli
    report = test_drift.Drift.report

    def store(self):
        return runpy.run_path(str(test_drift.CODE/"tools/research.py"),
                              init_globals={"WORKSPACE": self.work})

    def scan(self, r):
        scan = dict(files=set(), issues={}, directories={})
        r["boundary"]["workspace"](self.work, scan)
        return scan

    def scratch(self, path, *args, profile=False, rc=0):
        raw = self.cli("store","scratch",path,*args,"--json",profile=profile,rc=rc)
        self.assertNotIn(str(path), raw+self.stderr)
        self.assertNotIn(path.name, raw+self.stderr)
        return json.loads(raw) if raw else {}

    def test_isolated_writes_and_reviewed_cleanup(self):
        path = self.home/"Черновики 1"
        result = self.scratch(path)
        self.assertEqual(result["state"],"created")
        self.assertFalse(result["network_authorized"])
        pin = result["cleanup_sha256"]
        self.assertRegex(pin, r"^[0-9a-f]{64}$")
        if os.name == "posix":
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)
        self.scratch(path,rc=1)
        r = self.store()
        scan = self.scan(r)
        child = path/"branches-sample"
        child.mkdir()
        (child/"keep.md").write_bytes(b"synthetic")
        (path/"draft").write_bytes(b"123")
        with closing(r["connect"](r["DB"])) as db:
            self.assertEqual(r["drift"](db,scan)["state"],"clean")
        self.cli("store","verify","--live",profile=True)
        held = self.scratch(path,"--cleanup",pin,profile=True,rc=2)
        self.assertEqual((held["state"],held["files"],held["bytes"]),("not_empty",2,12))
        self.assertEqual((child/"keep.md").read_bytes(),b"synthetic")
        self.assertEqual((path/"draft").read_bytes(),b"123")
        child.rename(self.home/"retained")
        (path/"draft").rename(self.home/"retained draft")
        self.scratch(path,"--cleanup","0"*64,rc=1)
        self.assertTrue(path.is_dir())
        self.assertEqual(self.scratch(path,"--cleanup",pin,profile=True)["state"],"removed")
        self.assertFalse(path.exists())
        self.scratch(path,"--cleanup",pin,rc=1)

    def test_no_in_place_or_foreign_scratch(self):
        other = self.home/"other"
        other.mkdir()
        (other/".toolkit-v1").touch()
        git = self.home/"repository"
        git.mkdir()
        (git/".git").mkdir()
        for path in (self.work/"work-tmp",self.work/"registers"/"job",other/"job",
                     git/"job",Path("relative-target")):
            with self.subTest(path=path):
                self.scratch(path,profile=True,rc=1)
                self.assertFalse((self.home/path).exists())
        path = self.home/"private-job"
        pin = self.scratch(path)["cleanup_sha256"]
        original = self.work
        self.work = self.home/"second"
        self.cli("init")
        self.scratch(path,"--cleanup",pin,rc=1)
        self.work = original
        saved = self.home/"kept"
        path.rename(saved)
        path.mkdir()
        self.scratch(path,"--cleanup",pin,rc=1)
        self.assertTrue(path.is_dir())
        self.scratch(saved,"--cleanup",pin,rc=1)
        self.assertTrue(saved.is_dir())

    def test_partial_foreign_cases_are_not_scratch_parents(self):
        for i, marker in enumerate(("person-register.csv","registers/artifact-register.csv",
                                    ".krk-collection.json","case-intake.yaml",".krk-migration.json",
                                    "Registers/SEARCH-LOG.CSV","CLAIMS-HISTORY.CSV")):
            owner = self.home/f"foreign-{i}"
            dest = owner/"several"/"levels"/"temporary work"
            dest.parent.mkdir(parents=True)
            entry = owner/marker
            entry.parent.mkdir(exist_ok=True)
            entry.write_bytes(b"synthetic")
            with self.subTest(marker=marker):
                result = self.scratch(dest,profile=bool(i%2),rc=1)
                self.assertEqual(result["error"],"scratch_inside_case")
                self.assertFalse(dest.exists())
                self.assertEqual(entry.read_bytes(),b"synthetic")

    @unittest.skipUnless(os.name=="posix","POSIX links")
    def test_registers_link_is_never_traversed(self):
        owner = self.home/"foreign"
        owner.mkdir()
        (owner/"registers").symlink_to(self.home/"absent",target_is_directory=True)
        dest = owner/"temporary work"
        self.assertEqual(self.scratch(dest,rc=1)["error"],"scratch_inside_case")
        self.assertFalse(dest.exists())
        self.assertTrue((owner/"registers").is_symlink())

    def test_case_marker_appearing_at_cleanup_guard(self):
        owner = self.home/"foreign"
        owner.mkdir()
        path = owner/"temporary work"
        pin = self.scratch(path)["cleanup_sha256"]
        app = SimpleNamespace(**runpy.run_path(str(test_drift.CODE/"toolkit.py")))
        r = app.load("research",self.work)
        scratch = app.load("scratch",self.work)
        args = SimpleNamespace(path=str(path),cleanup=pin)
        calls = []

        def recheck():
            calls.append(None)
            if len(calls)==2:
                (owner/".krk-collection.json").touch()

        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(scratch.run(args,r,app,recheck),1)
        self.assertEqual(json.loads(out.getvalue())["error"],"scratch_inside_case")
        self.assertEqual(len(list(path.iterdir())),1)
        self.scratch(path,"--inspect","--receipt",pin,profile=True,rc=1)
        self.scratch(path,"--cleanup",pin,rc=1)
        self.assertTrue(path.is_dir())

    @unittest.skipUnless(os.name == "posix","POSIX permissions and links")
    def test_unsafe_parent_marker_and_link(self):
        parent = self.home/"parent"
        parent.mkdir()
        alias = self.home/"alias"
        alias.symlink_to(parent, target_is_directory=True)
        self.scratch(alias/"temp",rc=1)
        parent.chmod(0o755)
        self.scratch(parent/"temp",rc=1)
        self.assertFalse((parent/"temp").exists())
        path = self.home/"private-job"
        pin = self.scratch(path)["cleanup_sha256"]
        marker, = path.iterdir()
        link = path/"outside"
        link.symlink_to(self.work, target_is_directory=True)
        self.scratch(path,"--cleanup",pin,rc=1)
        self.assertTrue(link.is_symlink())
        link.rename(self.home/"retained link")
        marker.rename(self.home/"old marker")
        marker.mkdir()
        self.scratch(path,"--cleanup",pin,rc=1)
        self.assertTrue(marker.exists())
        self.cli("store","verify","--live")

    def test_writer_at_cleanup_guard(self):
        path = self.home/"worker"
        pin = self.scratch(path)["cleanup_sha256"]
        marker, = path.iterdir()
        app = SimpleNamespace(**runpy.run_path(str(test_drift.CODE/"toolkit.py")))
        r = app.load("research",self.work)
        scratch = app.load("scratch",self.work)
        args = SimpleNamespace(path=str(path),cleanup=pin)
        calls = []

        def recheck():
            calls.append(None)
            if len(calls)==2:
                (path/"keep.csv").write_bytes(b"synthetic")

        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(scratch.run(args,r,app,recheck),1)
        self.assertEqual(json.loads(out.getvalue())["error"],"scratch_changed")
        self.assertEqual((path/"keep.csv").read_bytes(),b"synthetic")
        self.assertTrue(marker.is_dir())

    def test_mutation_never_ignored(self):
        r = self.store()
        for directory,area in ((self.work/"work-tmp"/"branches-private","work_tmp"),
                               (self.work/"registers","workspace"),(self.work,"workspace")):
            directory.mkdir(parents=True,exist_ok=True)
            scan = self.scan(r)
            (directory/"private-original.md").write_bytes(b"retain")
            with closing(r["connect"](r["DB"])) as db, self.assertRaisesRegex(
                    ValueError,"workspace_changed_during_scan") as error:
                r["drift"](db,scan)
            self.assertIn("area="+area,str(error.exception))
            self.assertNotIn("private",str(error.exception))
            output = io.StringIO()
            with closing(r["connect"](r["DB"])) as db, redirect_stdout(output):
                self.assertEqual(r["report_live"](db,scan,SimpleNamespace(cmd="drift",json=True)),2)
            failure = json.loads(output.getvalue())
            self.assertEqual(failure["state"],"incomplete")
            self.assertEqual(failure["error"],"workspace_changed_during_scan")
            self.assertEqual(failure["area"],area)
            self.assertIsNone(failure["manifest"])
            self.assertNotIn("private",output.getvalue())
        self.assertEqual(self.report()["counts"]["new"],2)
        self.cli("store","verify","--live",rc=1)

    def test_writer_during_cli_scan(self):
        outside = self.home/"worker"
        self.scratch(outside)
        inside = self.work/"work-tmp"/"branches-private"
        inside.mkdir(parents=True)
        walk = os.walk
        toolkit = runpy.run_path(str(test_drift.CODE/"toolkit.py"))

        def during(path, *args, remove=False):
            def mutate(root,**options):
                for entry in walk(root,**options):
                    if Path(entry[0])==(inside.parent if remove else inside):
                        if remove:
                            inside.rename(self.home/"retained")
                        else:
                            # The writer runs after enumeration and before the live recheck.
                            subprocess.run([sys.executable,"-IB","-X","utf8","-c",
                                            "from pathlib import Path; import sys; "
                                            "Path(sys.argv[1]).write_bytes(b'demo')",path],check=True)
                    yield entry
            argv = ["toolkit.py","--profile",str(self.profile),"store",*args]
            with patch.object(sys,"argv",argv), patch.object(os,"walk",mutate), redirect_stdout(io.StringIO()) as out:
                status = toolkit["main"]()
            return status,out.getvalue()

        code, result = during(outside/"draft","verify","--live")
        self.assertEqual(code,0)
        self.assertIn("verified revision",result)
        self.assertEqual((outside/"draft").read_bytes(),b"demo")
        code, result = during(inside/"draft","drift","--json")
        self.assertEqual(code,2)
        self.assertEqual(json.loads(result)["area"],"work_tmp")
        self.assertNotIn("branches-private",result)
        code, result = during(None,"drift","--json",remove=True)
        self.assertEqual(code,2)
        self.assertEqual(json.loads(result)["scratch_argv"],["store","scratch","NEW","--json"])
        self.assertNotIn("branches-private",result)
        self.assertEqual((self.home/"retained"/"draft").read_bytes(),b"demo")
        boundary = toolkit["boundary"]
        def interrupted(*args):
            raise boundary["ScanChanged"](True)
        with patch.dict(boundary,workspace=interrupted), self.assertRaises(boundary["ScanChanged"]):
            during(None,"search","drift","--json")

    def test_same_name_replaced_while_scanning(self):
        folder = self.work/"work-tmp"/"branches-private"
        folder.mkdir(parents=True)
        source = folder/"original.md"
        source.write_bytes(b"retain")
        r = self.store()
        scan = self.scan(r)
        source.rename(self.home/"saved")
        source.write_bytes(b"changed")
        when = scan["directories"][folder].st_mtime_ns+2_000_000_000
        os.utime(folder,ns=(when,when))
        with closing(r["connect"](r["DB"])) as db, self.assertRaisesRegex(
                ValueError,"area=work_tmp"):
            r["drift"](db,scan)
        self.assertEqual((self.home/"saved").read_bytes(),b"retain")

    @unittest.skipUnless(os.name == "posix","POSIX pinned traversal")
    def test_early_change_and_disappearance(self):
        r = self.store()
        folder = self.work/"work-tmp"/"branches-private"
        folder.mkdir(parents=True)
        original = folder.stat()
        scan = os.scandir

        @contextmanager
        def mutate(path):
            with scan(path) as iterator:
                yield iterator
            if os.path.samestat(os.stat(path), original):
                (folder/"out").touch()
                os.utime(folder, ns=(original.st_atime_ns, original.st_mtime_ns+2_000_000_000))

        with patch.object(os,"scandir",mutate), self.assertRaisesRegex(
                ValueError,"area=work_tmp") as error:
            r["boundary"]["workspace"](self.work)
        self.assertIn("store scratch",str(error.exception))
        self.assertNotIn("private",str(error.exception))
        inventory = self.scan(r)
        folder.rename(self.home/"retained")
        with closing(r["connect"](r["DB"])) as db, self.assertRaisesRegex(
                ValueError,"area=work_tmp"):
            r["drift"](db,inventory)

    def test_digest_prose_and_credentials(self):
        r = self.store()
        card = json.loads((test_drift.CODE/"examples/card.json").read_text())
        card["summary"] = "Source copied with original digest retained."
        self.cli("store","record","--author","agent",data=json.dumps(card),profile=True)
        self.cli("store","verify","--live")
        for text in ('Basic retained', 'Digest ABCDEFGH', 'Digest username="SAMPLE"',
                     'Digest realm="SAMPLE"', 'Digest nonce = "SAMPLE"', 'Digest qop=auth',
                     'Digest username*=SAMPLE', 'with original digest retained=',
                     'with original digest retainedMORE','with original digest retained/SAMPLE',
                     'with original digest retained.SAMPLE','with original digest retained = SAMPLE',
                     'with original digest retained. Authorization: Digest realm="SAMPLE"',
                     'with original digest retained, token=SAMPLE'):
            with self.subTest(text=text):
                self.assertTrue(r["UNSAFE_CREDENTIAL"].search(text))
                with self.assertRaisesRegex(ValueError,"credentials") as error:
                    r["validate_payload"](dict(card,summary=text))
                self.assertNotIn("SAMPLE",str(error.exception))


class ScratchCopies(unittest.TestCase):
    cli = test_drift.Drift.cli
    scratch = ConcurrentWork.scratch

    def setUp(self):
        test_drift.Drift.setUp(self)
        self.path = self.home/"temporary worker"
        self.pin = self.scratch(self.path)["cleanup_sha256"]
        self.raw = b"Synthetic print only.\n"*4096
        self.digest = sha256(self.raw).hexdigest()
        self.key = "notes/Документ 1.txt"
        self.original = self.work/self.key
        self.original.parent.mkdir()
        self.original.write_bytes(self.raw)

    def stage(self, **kw):
        result = self.scratch(self.path,"--stage-copy",self.key,self.digest,"--receipt",self.pin,**kw)
        self.assertNotIn(self.key,json.dumps(result,ensure_ascii=False))
        self.copy = self.path/result["copy"]
        self.assertEqual(self.copy.read_bytes(),self.raw)
        self.assertFalse(self.original.samefile(self.copy))
        self.receipt = result["copy_receipt_sha256"]
        return result

    def inspect(self, *args, **kw):
        return self.scratch(self.path,"--inspect","--receipt",self.receipt,*args,**kw)

    def discard(self, plan, **kw):
        return self.scratch(self.path,"--discard",plan,"--receipt",self.receipt,**kw)

    def test_usage_and_duplicate_snapshots_are_read_only(self):
        self.receipt = self.pin
        (self.path/"outside.txt").write_bytes(b"keep")
        first,pin = self.cli("store","backup").splitlines()[-1].rsplit(" ",1)
        first = Path(first)
        second = first.with_name("snapshot-second.sqlite")
        second.write_bytes(first.read_bytes())
        before = {p.name:p.read_bytes() for p in first.parent.iterdir()}
        review = self.inspect(profile=True)
        self.assertEqual((review["files"],review["bytes"]),(1,4))
        self.assertIsNone(review["discard_sha256"])
        self.assertEqual(review["snapshots"]["verified_duplicate_bytes"],0)
        self.assertEqual(review["snapshots"]["unverified_duplicate_groups"],1)
        report = self.inspect("--snapshot-sha256",pin)["snapshots"]
        self.assertEqual(report["verified_duplicate_bytes"],first.stat().st_size)
        self.assertEqual(report["verified_duplicate_groups"],1)
        self.assertFalse(report["deletion_allowed"])
        self.discard(pin,rc=1)
        self.assertEqual((self.path/"outside.txt").read_bytes(),b"keep")
        self.assertEqual({p.name:p.read_bytes() for p in first.parent.iterdir()},before)
        (first.parent/(first.name+"-wal")).touch()
        self.inspect("--snapshot-sha256",pin,rc=1)

    def test_stage_review_discard(self):
        if os.name!="posix":
            result = self.scratch(self.path,"--stage-copy",self.key,self.digest,"--receipt",self.pin,rc=1)
            self.assertEqual(result["error"],"scratch_copy_platform_unavailable")
            return
        result = self.stage(profile=True)
        self.assertEqual(result["state"],"staged")
        self.assertFalse(result["independent_backup"])
        self.assertIn(result["method"],("copy","clone"))
        self.assertNotEqual(self.receipt,self.pin)
        before = self.inspect()
        self.assertEqual((before["files"],before["bytes"]),(1,len(self.raw)))
        self.assertEqual(self.inspect(profile=True),before)
        plan = before["discard_sha256"]
        self.assertRegex(plan,r"^[0-9a-f]{64}$")
        self.assertNotEqual(plan,self.receipt)
        self.discard(self.receipt,rc=1)
        self.scratch(self.path,"--discard",plan,"--receipt",self.pin,rc=1)
        self.assertEqual(self.copy.read_bytes(),self.raw)
        self.assertEqual(self.discard(plan,profile=True)["state"],"discarded")
        self.assertFalse(self.copy.exists())
        self.assertEqual(self.original.read_bytes(),self.raw)
        self.discard(plan,rc=1)
        self.scratch(self.path,"--cleanup",self.pin)
        self.assertFalse(self.path.exists())

    def test_scope_and_unmanaged_files(self):
        for key in ("../outside.txt",".private.txt","originals/media.jpg","backups/notes.txt",
                    "work-tmp/old.txt","notes/unsafe.py","notes/tree.ged","notes/backup.zip",
                    "notes/snapshot-old.sqlite","notes/secret.sh","notes/script.txt",
                    "other/person-register.csv","other/source.txt"):
            item = self.work/key
            item.parent.mkdir(parents=True,exist_ok=True)
            item.write_bytes(self.raw)
            if key=="notes/script.txt":
                item.chmod(0o700)
            with self.subTest(key=key):
                self.scratch(self.path,"--stage-copy",key,self.digest,"--receipt",self.pin,rc=1)
        self.scratch(self.path,"--stage-copy",self.key,"0"*64,"--receipt",self.pin,rc=1)
        self.scratch(self.path,"--stage-copy",self.key,self.digest,rc=1)
        disguised = self.work/"notes"/"record.txt"
        for raw in (b"0 HEAD\n0 TRLR\n",b"SQLite format 3\x00EXAMPLE",b"#! /invalid"):
            disguised.write_bytes(raw)
            self.scratch(self.path,"--stage-copy","notes/record.txt",sha256(raw).hexdigest(),
                         "--receipt",self.pin,rc=1)
        self.assertEqual(len(list(self.path.iterdir())),1)
        (self.path/"user.txt").write_bytes(b"keep")
        self.scratch(self.path,"--stage-copy",self.key,self.digest,"--receipt",self.pin,rc=1)
        self.assertEqual((self.path/"user.txt").read_bytes(),b"keep")

    @unittest.skipUnless(os.name=="posix","POSIX scratch copies")
    def test_original_and_extra_file_stop_discard(self):
        self.stage()
        plan = self.inspect()["discard_sha256"]
        (self.path/"retained.md").write_bytes(b"keep")
        self.discard(plan,rc=1)
        self.assertEqual((self.path/"retained.md").read_bytes(),b"keep")
        (self.path/"retained.md").rename(self.home/"retained")
        self.original.rename(self.home/"old")
        self.discard(plan,rc=1)
        self.original.write_bytes(self.raw)
        self.discard(plan,rc=1)
        self.assertEqual(self.copy.read_bytes(),self.raw)
        self.assertEqual((self.home/"old").read_bytes(),self.raw)

    @unittest.skipUnless(os.name=="posix","POSIX scratch copies")
    def test_foreign_register_blocks_staging_review_and_disposal(self):
        owner = self.home/"foreign"
        owner.mkdir()
        self.path = owner/"temporary work"
        self.pin = self.scratch(self.path)["cleanup_sha256"]
        marker = owner/"registers"/"artifact-register.csv"
        marker.parent.mkdir()
        marker.write_bytes(b"synthetic")
        result = self.scratch(self.path,"--stage-copy",self.key,self.digest,"--receipt",self.pin,rc=1)
        self.assertEqual(result["error"],"scratch_inside_case")
        self.assertEqual(len(list(self.path.iterdir())),1)
        marker.rename(self.home/"retained")
        self.stage()
        plan = self.inspect()["discard_sha256"]
        (self.home/"retained").rename(marker)
        self.assertEqual(self.inspect(profile=True,rc=1)["error"],"scratch_inside_case")
        self.assertEqual(self.discard(plan,rc=1)["error"],"scratch_inside_case")
        self.assertEqual(self.copy.read_bytes(),self.raw)
        self.assertEqual(self.original.read_bytes(),self.raw)
        self.assertEqual(marker.read_bytes(),b"synthetic")

    @unittest.skipUnless(os.name=="posix","POSIX scratch copies")
    def test_copy_replacement_and_mutation(self):
        self.stage()
        plan = self.inspect()["discard_sha256"]
        self.copy.rename(self.home/"moved")
        self.copy.write_bytes(self.raw)
        self.discard(plan,rc=1)
        self.assertEqual(self.copy.read_bytes(),self.raw)
        self.copy.write_bytes(b"personal note")
        self.discard(plan,rc=1)
        self.assertEqual(self.copy.read_bytes(),b"personal note")
        self.assertEqual(self.original.read_bytes(),self.raw)

    @unittest.skipUnless(os.name=="posix","POSIX scratch copies")
    def test_replacement_during_disposal_keeps_both_files(self):
        self.stage()
        plan = self.inspect()["discard_sha256"]
        app = SimpleNamespace(**runpy.run_path(str(test_drift.CODE/"toolkit.py")))
        r = app.load("research",self.work)
        scratch = app.load("scratch",self.work)
        publish = r.case_format["publish"]
        held = []

        def intervene(source,target,**options):
            publish(source,target,**options)
            payload = target/scratch.PAYLOAD
            payload.rename(self.home/"kept")
            payload.write_bytes(b"personal note")
            held.append(payload)

        args = SimpleNamespace(path=str(self.path),cleanup=None,discard=plan,receipt=self.receipt,inspect=False)
        with patch.dict(r.case_format,publish=intervene), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(scratch.run(args,r,app,lambda: None),1)
        self.assertEqual(json.loads(out.getvalue())["error"],"inspect_interrupted_copy_disposal")
        self.assertEqual(held[0].read_bytes(),b"personal note")
        self.assertEqual((self.home/"kept").read_bytes(),self.raw)
        self.assertEqual(self.original.read_bytes(),self.raw)

    @unittest.skipUnless(os.name=="posix","POSIX scratch copies")
    def test_identical_replacement_cannot_be_registered(self):
        app = SimpleNamespace(**runpy.run_path(str(test_drift.CODE/"toolkit.py")))
        r = app.load("research",self.work)
        scratch = app.load("scratch",self.work)
        write = scratch.write_copy
        replacements = []

        def intervene(*args):
            receipt = write(*args)
            path, = self.path.glob("copy-*/document.tmp")
            path.rename(self.home/"kept")
            path.write_bytes(self.raw)
            replacements.append(path)
            return receipt

        args = SimpleNamespace(path=str(self.path),cleanup=None,stage_copy=(self.key,self.digest),
                               receipt=self.pin,inspect=False)
        with patch.object(scratch,"write_copy",intervene), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(scratch.run(args,r,app,lambda: None),1)
        self.assertNotIn("copy_receipt_sha256",json.loads(out.getvalue()))
        self.assertEqual(replacements[0].read_bytes(),self.raw)
        self.assertEqual((self.home/"kept").read_bytes(),self.raw)

    @unittest.skipUnless(os.name=="posix","POSIX scratch copies")
    def test_lock_small_copy_and_links(self):
        import fcntl
        fd = os.open(self.path,os.O_DIRECTORY|os.O_RDONLY)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            result = self.scratch(self.path,"--stage-copy",self.key,self.digest,"--receipt",self.pin,rc=1)
            self.assertEqual(result["error"],"scratch_busy")
        finally:
            os.close(fd)
        self.raw = b"small"
        self.digest = sha256(self.raw).hexdigest()
        self.original.write_bytes(self.raw)
        self.assertEqual(self.stage()["method"],"copy")
        plan = self.inspect()["discard_sha256"]
        alias = self.home/"alias"
        alias.hardlink_to(self.copy)
        self.discard(plan,rc=1)
        self.assertEqual(self.copy.read_bytes(),self.raw)
        self.copy.rename(self.home/"held")
        self.copy.symlink_to(self.original)
        self.discard(plan,rc=1)
        self.assertTrue(self.copy.is_symlink())
        self.assertEqual(alias.read_bytes(),self.raw)
        self.assertEqual(self.original.read_bytes(),self.raw)
