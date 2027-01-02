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


def isolate_skill_home(test):
    """Keep automatic skill discovery inside a disposable user profile."""
    from unittest.mock import patch
    home = str(Path(test.enterContext(tempfile.TemporaryDirectory())).resolve())
    test.enterContext(patch.dict(os.environ, HOME=home, USERPROFILE=home))
    os.environ.pop("KRK_SKILL_ROOT", None)


def grant_read_attributes(item):
    import win32security as security
    # Add only FILE_READ_ATTRIBUTES to the disposable test object.
    flags = security.DACL_SECURITY_INFORMATION
    sd = security.GetFileSecurity(str(item), flags)
    acl = sd.GetSecurityDescriptorDacl()
    everyone = security.ConvertStringSidToSid("S-1-1-0")
    acl.AddAccessAllowedAce(security.ACL_REVISION, 0x80, everyone)
    sd.SetSecurityDescriptorDacl(1, acl, 0)
    security.SetFileSecurity(str(item), flags, sd)


# The native Windows runner reports completed groups, never raw logs.
# Keep the platform smoke tests separate from extended integration suites.
WINDOWS_GROUPS = {
    "platforms": ("agent_link.PortableInstructions",),
    "drift": ("skill_changes", "skill_db", "register_sync", "search_once", "local_mcp"),
    "cards": ("local_first", "branch_plan", "decisions", "draft", "pilot"),
    "review": ("duplicates", "fact", "identity", "scan_review", "relink", "catalog_refresh"),
    "case": ("case_choice", "intake", "project_flow", "onboard", "onboard_move",
             "onboard_check", "onboard_sets", "onboard_overlap", "onboard_union",
             "onboard_trees", "onboard_dedup", "onboard_people", "onboard_ged",
             "onboard_graph", "onboard_text","places.Places","reconcile.Reconcile"),
    "print_ocr": ("catalog.RenamedArtifacts", "materials", "mixed_archive"),
}


def extend_windows(group, loader, tests, pattern):
    # General discovery includes all modules already. Keep filtered doctor
    # probes independent from the full integration selection.
    if os.name == "nt" and pattern == f"test_{group}.py" and not loader.testNamePatterns:
        for module in WINDOWS_GROUPS[group]:
            tests.addTests(loader.loadTestsFromName("test_" + module))
    return tests


def load_tests(loader, tests, pattern):
    return extend_windows("platforms", loader, tests, pattern)


class Platforms(unittest.TestCase):
    setUp = isolate_skill_home

    def test_self_check_rejects_skipped_ambiguous_or_wrong_test(self):
        check=runpy.run_path(str(CODE/"toolkit.py"))["probe_passed"]
        ok=b"test_core (test_platforms.Platforms.test_core) ... ok\n\n------\nRan 1 test in 1.022s\n\nOK\n"
        self.assertTrue(check(ok,0,"test_core","test_platforms.Platforms"))
        self.assertTrue(check(ok.replace(b"\n",b"\r\n"),0,"test_core","test_platforms.Platforms"))
        self.assertFalse(check(ok,1,"test_core","test_platforms.Platforms"))
        for raw in (ok+ok,ok.replace(b"OK",b"OK (skipped=1)"),
                    ok.replace(b"OK",b"OK (expected failures=1)"),
                    ok.replace(b" ... ok",b" ... skipped"),
                    ok.replace(b"Ran 1 test",b"Ran 11 tests"),ok.replace(b"test_core",b"test_other")):
            self.assertFalse(check(raw,0,"test_core","test_platforms.Platforms"))

    def test_self_checks_are_independent_and_reap_failed_launch(self):
        from unittest.mock import patch
        api=runpy.run_path(str(CODE/"toolkit.py"))
        execute=api["probe_installation"]
        parent=dict(os.environ)
        def run(break_second):
            children=[]
            class Probe:
                def __init__(self,argv,**options):
                    self.options=options
                    self.home=Path(options["env"]["HOME"])
                    self.running=True
                    self.test=argv[-1]
                    self.terminated=False
                    if break_second and children:
                        raise OSError("probe unavailable")
                    children.append(self)
                def wait(self):
                    if len(children)!=2 and not self.terminated:
                        raise AssertionError("an earlier child must not delay the other")
                    self.running=False
                    return 0
                def poll(self):
                    return None if self.running else 0
                def kill(self):
                    self.terminated=True
            with patch.object(subprocess,"Popen",Probe):
                if break_second:
                    with self.assertRaises(OSError):
                        execute()
                else:
                    # No valid result was emitted by either process.
                    self.assertEqual(execute(),["test_core","test_roundtrip"])
            self.assertEqual(len(children),1 if break_second else 2)
            self.assertEqual(len({p.home for p in children}),len(children))
            for child in children:
                self.assertFalse(child.running)
                self.assertFalse(child.home.exists())
                env=child.options["env"]
                self.assertNotIn("KRK_SKILL_ROOT",env)
                self.assertEqual(env["USERPROFILE"],str(child.home))
                self.assertEqual(env.get("TMPDIR"),parent.get("TMPDIR"))
            self.assertEqual(os.environ,parent)
        run(False)
        run(True)

    def test_worker_modules_release_prior_state_and_keep_network_denied(self):
        # The audit hooks of an isolated CLI must stay active without holding
        # a copy of every workspace and old module for the rest of the shift.
        exercise=r"""
import gc,runpy,sys,weakref
from pathlib import Path
attempts=[]
def observe(event,args):
    if event=="sys.addaudithook":
        attempts.append(event)
sys.addaudithook(observe)
app=runpy.run_path(sys.argv[1])
load=app['load']
before=len(attempts)
refs=[]
for name,attr in [('local_index','inventory'),('research','read')]*3:
    fresh=load(name,Path.cwd())
    refs.append(weakref.ref(getattr(fresh,attr)))
    del fresh
    gc.collect()
    for event in ('socket.__new__','socket.getaddrinfo','socket.connect'):
        try:
            sys.audit(event)
        except PermissionError:
            continue
        raise AssertionError('missing offline guard')
assert not any(f() for f in refs), 'previous visit state retained'
assert len(attempts)==before, 'accumulating duplicate network guards'
# Simulate a missing response to the private guard challenge only.
real=sys.audit
def missing(event,*args):
    if event!='krk.offline_guard':
        real(event,*args)
sys.audit=missing
try:
    load('research',Path.cwd())
except PermissionError:
    pass
else:
    raise AssertionError('missing hook response did not stop the loader')
"""
        proc=subprocess.run([sys.executable,"-IB","-X","utf8","-c",exercise,CODE/"toolkit.py"],
                            capture_output=True)
        self.assertEqual(proc.returncode,0,proc.stderr)

    def test_isolated_skill_home(self):
        from unittest.mock import patch
        outer = dict(HOME="outside", USERPROFILE="outside", KRK_SKILL_ROOT="outside")
        with patch.dict(os.environ, outer):
            case = unittest.TestCase()
            try:
                isolate_skill_home(case)
                self.assertNotIn("KRK_SKILL_ROOT", os.environ)
                self.assertEqual(os.environ["HOME"], os.environ["USERPROFILE"])
                home = Path.home()
                self.assertTrue(home.is_absolute() and home.is_dir())
                self.assertFalse(any(home.iterdir()))
            finally:
                case.doCleanups()
            self.assertFalse(home.exists())
            self.assertEqual({k: os.environ.get(k) for k in outer}, outer)

    def test_windows_suite_contract(self):
        # The signed Windows runner rejects any skipped platform tests.
        # Inspect the selection without executing Windows calls on POSIX.
        from unittest.mock import patch
        from types import SimpleNamespace
        def cases(suite):
            for item in suite:
                if isinstance(item, unittest.TestSuite):
                    yield from cases(item)
                else:
                    yield item
        import importlib
        selected = []
        for group, modules in WINDOWS_GROUPS.items():
            hook = importlib.import_module("test_" + group).load_tests
            loader = unittest.TestLoader()
            pattern = f"test_{group}.py"
            with patch.dict(extend_windows.__globals__, os=SimpleNamespace(name="nt")):
                batch = list(cases(hook(loader, unittest.TestSuite(), pattern)))
                self.assertEqual(hook(loader, unittest.TestSuite(), "test*.py").countTestCases(), 0)
                loader.testNamePatterns = ["*test_core*"]
                self.assertEqual(hook(loader, unittest.TestSuite(), pattern).countTestCases(), 0)
            for module in modules:
                self.assertTrue(any(t.id().startswith("test_" + module + ".") for t in batch), module)
            selected.extend(batch)
        names = {case.id() for case in selected}
        self.assertEqual(len(names), len(selected))
        self.assertIn("test_case_choice.Choice.test_unsafe_copy_blocks_selection", names)
        self.assertIn("test_agent_link.PortableInstructions.test_unavailable_exchange", names)
        for case in selected:
            self.assertNotEqual(type(case).__name__, "_FailedTest",case.id())
            self.assertFalse(getattr(case, "__unittest_skip__", False), case.id())
            self.assertFalse(getattr(getattr(case,case._testMethodName), "__unittest_skip__", False),case.id())

    def test_scratch_compares_windows_creation_and_change_times_separately(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        import scratch
        # Windows 3.13 exposes creation time as path ctime and ChangeTime
        # as descriptor ctime. They can differ after an ordinary write.
        path = dict(st_dev=1,st_ino=2,st_mode=0o100666,st_nlink=1,st_size=5,
                    st_birthtime_ns=10,st_ctime_ns=10,st_mtime_ns=20)
        opened = dict(path,st_ctime_ns=30)
        windows = runpy.run_path(str(CODE/"tools/windows_fs.py"))
        windows["locked_file"] = lambda _:nullcontext(Mock())
        r = SimpleNamespace(boundary=dict(windows=windows))
        def check(first=opened,last=opened,current=path):
            with patch.object(scratch,"child",return_value=SimpleNamespace(**current)), \
                 patch.object(scratch.os,"fstat",side_effect=[SimpleNamespace(**first),SimpleNamespace(**last)]):
                with scratch.checked_file(r,Path("reader"),"data.json",SimpleNamespace(**path)):
                    pass
        check()
        for field in path:
            with self.subTest(field=field):
                if field!="st_ctime_ns":
                    with self.assertRaises(scratch.Refused):
                        check(first=dict(opened,**{field:opened[field]+1}))
                with self.assertRaises(scratch.Refused):
                    check(last=dict(opened,**{field:opened[field]+1}))
                with self.assertRaises(scratch.Refused):
                    check(current=dict(path,**{field:path[field]+1}))

    def test_scratch_checks_published_file_and_refuses_same_bytes_replacement(self):
        from types import SimpleNamespace
        import scratch
        boundary = runpy.run_path(str(CODE/"tools/boundary.py"))
        r = SimpleNamespace(boundary=boundary)
        folder = Path.home()/"reader"
        folder.mkdir(mode=0o700)
        name = "reader-0001.json"
        path = folder/name
        data = b'{"ok":true}'
        def publish():
            tmp = folder/"saved.tmp"
            with os.fdopen(os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"wb") as file:
                file.write(data)
            os.replace(tmp,path)
        publish()
        with scratch.pinned(folder,folder.lstat(),boundary["windows"]) as parent:
            original = scratch.child(parent,name)
            with scratch.checked_file(r,parent,name,original) as source:
                self.assertEqual(source.read(),data)
            publish()
            with self.assertRaises(scratch.Refused):
                with scratch.checked_file(r,parent,name,original):
                    self.fail("replaced file was exposed")

    def test_document_key_equivalence(self):
        from itertools import product
        store = runpy.run_path(str(CODE/"tools/research.py"))
        eligible = store["eligible"]
        win = store["boundary"]["windows"]
        # Compare with the previous path rules, including native Windows refusals.
        def previous(key):
            if key.startswith("@"):
                return False
            if win:
                win["check_key"](key)
            path = Path(key)
            return (bool(path.parts) and not path.is_absolute() and ".." not in path.parts
                    and path.as_posix()==key
                    and not any(p.casefold() in ("work-tmp","discard","originals","gedcom-working","__pycache__")
                                or p.startswith(".") for p in path.parts)
                    and (path.suffix.lower() in (".md",".markdown") or key in store["REGISTERS"]
                         or key in store["case_format"]["EXTRA"]))
        def result(fn, key):
            try:
                return fn(key)
            except ValueError:
                return "rejected"
        prefixes = ("", "/", "./", "../", "a//", "a/../", "a/./", "тест/Путь 1/", "@card/",
                    "a/WORK-tmp/", "d/discard/", "Originals/", "gedcom-working/", "a/__pycache__/",
                    ".git/", "CON/", "a\\", "C:/", "a.md/", "registers/")
        names = ("", ".md", "a.MD", "a.markdown", "a.md/", "a.txt", "a.md.", "x..md", "Моя запись.md",
                 "NUL.md", "search-log.csv", "case-intake.yaml", "a.md:stream", "e\u0301.md", "@x.md")
        for prefix, name in product(prefixes,names):
            key = prefix + name
            self.assertEqual(result(eligible,key), result(previous,key), key)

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
        self.assertIn("--max-scratch-mib", result["search_session_options"])
        self.assertIn("--ready", result["search_session_options"])
        self.assertIn("--brief", result["search_session_options"])
        self.assertIn("lookup",result["commands"])
        self.assertEqual(result["first_run_argv"],["project","open","--json"])
        self.assertEqual(result["before_external_search"],
                         ["research","prepare","--claim","CLAIM_ID","--plan-stdin","--json"])
        self.assertIs(result["search_session_batch"], True)
        cooperative=result["research_session"]
        self.assertEqual(cooperative["max_readers"],32)
        self.assertIn("--session",cooperative["prepare"])
        self.assertIn("--batch",cooperative["preview"])
        self.assertEqual(cooperative["questions"],["research","questions","--json"])
        self.assertFalse(cooperative["network_authorized"])
        self.assertFalse(result["network_authorized"])
        self.assertIn("case",result["commands"])
        self.assertNotIn(str(Path.home()),p.stdout)


class Recovery(unittest.TestCase):
    def setUp(self):
        isolate_skill_home(self)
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


class Versions(unittest.TestCase):
    setUp = isolate_skill_home

    def versions(self,*args,ok=True):
        proc = subprocess.run([sys.executable,"-IB","-X","utf8",CODE/"toolkit.py",
                               "versions","--offline","--json",*args],
                              capture_output=True,encoding="utf-8")
        self.assertEqual(proc.returncode==0,ok,proc.stderr)
        self.assertNotIn(str(Path.home()),proc.stdout+proc.stderr)
        self.assertNotIn("sensitive-example",proc.stdout+proc.stderr)
        return json.loads(proc.stdout)

    def test_kit_only(self):
        info = self.versions()
        self.assertEqual(info["kit_version"],"0.1.0-rc.6")
        self.assertEqual(info["remote_freshness"],"unknown")
        self.assertEqual(info["trust"],"unchecked")
        self.assertEqual(info["skills"],{})
        self.assertFalse(info["network_authorized"])
        self.assertRegex(info["payload_sha256"],"^[a-f0-9]{64}$")
        self.assertIn("1.80.0",info["tested_case_formats"])
        self.assertIn("1.84.0",info["tested_case_formats"])
        # The 1.79 CSV exchange predates per-release skill manifests.
        contract = json.loads((CODE/"tools/skill_contract.json").read_bytes())
        prior = sorted(contract["alternatives"],key=lambda v:tuple(map(int,v.split("."))))
        self.assertEqual(info["tested_case_formats"],["1.79.0",*prior,contract["version"]])
        isolated = subprocess.run([sys.executable,"-IBS","-X","utf8",CODE/"toolkit.py",
                                   "versions","--offline"],capture_output=True,check=True)
        self.assertEqual(json.loads(isolated.stdout),info)

    def test_skill_versions(self):
        files = runpy.run_path(str(CODE/"tools/preflight.py"))["FILES"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.assertEqual(self.versions(root,ok=False)["trust"],"unavailable")
            for key,markers in files.items():
                dest = root/key
                dest.parent.mkdir(parents=True,exist_ok=True)
                version = 'metadata:\n  version: "1.80.0"\n' if key.startswith("ex-") else ""
                dest.write_text("---\n"+markers[0]+"\n"+version+"---\n"+"\n".join(markers)+"\nversion: 9.9.9")
            name = "ex-ussr-kinship-research"
            result = self.versions(root)
            self.assertEqual(result["skills"][name]["version"],"1.80.0")
            self.assertIsNone(result["skills"]["genealogy-analyzer"]["version"])
            pin = result["skill_set_sha256"]
            self.assertEqual(self.versions(root,"--expected",pin)["trust"],"matched")
            doc = root/name/"SKILL.md"
            original = doc.read_text()
            def declare(version):
                text = original.replace('version: "1.80.0"',f'version: "{version}"')
                self.assertNotEqual(text,original)
                doc.write_text(text)
            for version in ("1.84.0","1.85.0","1.91.0","1.92.0","1.93.0"):
                declare(version)
                self.assertEqual(self.versions(root)["case_compatibility"]["status"],"tested")
            declare("1.94.0")
            untested = self.versions(root)["case_compatibility"]
            self.assertEqual(untested["status"],"unverified")
            self.assertTrue(untested["inspect_required"])
            self.assertFalse(untested["automatic_migration"])
            changed = self.versions(root,"--expected",pin,ok=False)
            self.assertEqual(changed["trust"],"mismatch")
            self.assertFalse(changed["skills"][name]["tested_case_format"])
            declare("sensitive-example")
            self.assertIsNone(self.versions(root)["skills"][name]["version"])
            self.assertEqual(self.versions(root,"--expected",pin,root,ok=False)["trust"],"mismatch")
            self.assertEqual(self.versions("--sensitive-example",ok=False)["problems"],["invalid_arguments"])
            directory = root/name/"references"
            target = root/"outside"
            directory.rename(target)
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(target),str(directory))
            else:
                directory.symlink_to(target,target_is_directory=True)
            self.assertEqual(self.versions(root,ok=False)["trust"],"unavailable")

    def test_ambiguous_metadata(self):
        parse = runpy.run_path(str(CODE/"tools/preflight.py"))["declared_version"]
        for value in ("version:1.80.0", "version: 1.80.0\nmetadata:\n    version: 1.99.0",
                      'version: 1.80.0\nmetadata: {version: 1.81.0}',
                      'version: 1.80.0\nmetadata:\n  "version": 1.99.0',
                      'version: "1.80.0"\nversion: "1.79.0"', "metadata:\n  version: 1.80.0-beta"):
            self.assertIsNone(parse(("---\n"+value+"\n---\n").encode()))

    def test_main_only(self):
        workflow = (CODE/".github/workflows/check.yml").read_text()
        self.assertIn("on:\n  push:\n    branches: [main]\nconcurrency:",workflow)
        self.assertNotIn("pull_request:",workflow)
        self.assertNotIn("verify-promotion",workflow)
        self.assertNotIn("github.ref !=",workflow)
        for os_name in ("macos-latest","ubuntu-latest","windows-latest"):
            self.assertIn(os_name,workflow)
