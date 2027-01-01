"""End-to-end tests use private, disposable directories and synthetic inputs."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CODE = Path(__file__).resolve().parents[1]
DEMO = (CODE/"examples/card.json").read_text()


class Workspace(unittest.TestCase):
    def setUp(self):
        from test_platforms import isolate_skill_home
        isolate_skill_home(self)
        self.addCleanup(os.umask,os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.w = self.home/"new case"
        self.call("init")

    def invoke(self, *args, data="", ok=True):
        # Simulate the OS account only in the child process, never use a real journal.
        command=[sys.executable,"-IB"]
        if args[0]=="pace":
            command.extend(["-c", "import pwd,os,runpy,sys,types; "
                            "pwd.getpwuid=lambda uid:types.SimpleNamespace(pw_dir=os.getcwd()); "
                            "sys.argv.pop(0);runpy.run_path(sys.argv[0],run_name='__main__')"])
        p = subprocess.run([*command, CODE/"toolkit.py", *args],
                           env=dict(os.environ, HOME=str(self.home)), input=data,
                           cwd=self.home, text=True, capture_output=True)
        self.last_rc=p.returncode
        self.assertEqual(p.returncode == 0, ok, p.stdout + p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout + p.stderr

    def call(self, *args, root=None, **kw):
        return self.invoke("--workspace", root or self.w, *args, **kw)

    def store(self, *args, **kw):
        return self.call("store", *args, **kw)

    def test_agent_connection_guide(self):
        import runpy
        name = "AGENT-SETUP.md"
        release = runpy.run_path(str(CODE/"release.py"))
        self.assertIn(name, release["FILES"])
        pins = runpy.run_path(str(CODE/"tools/preflight.py"))["POLICY"]
        self.assertEqual(pins[name], sha256((CODE/name).read_bytes()).hexdigest())
        self.assertIn("SHIFT.md",release["FILES"])
        self.assertIn("SHIFT-API.md",release["FILES"])
        self.assertEqual(pins["SHIFT-API.md"],sha256((CODE/"SHIFT-API.md").read_bytes()).hexdigest())
        self.assertIn("tools/shift_client.py",release["FILES"])
        self.assertIn("tools/index_shift.py",release["FILES"])
        self.assertEqual(pins["SHIFT.md"],sha256((CODE/"SHIFT.md").read_bytes()).hexdigest())
        for doc in ("README.md", "README.ru.md", "AGENTS.md"):
            self.assertIn("]("+name+")", (CODE/doc).read_text(encoding="utf-8"))

    def test_agent_connection_handoff(self):
        info = json.loads(self.invoke("doctor", "--self-test"))
        self.assertEqual((info["schema"], info["problems"], info["self_test"]), (1, [], "passed"))
        self.assertFalse(info["network_authorized"])
        self.assertEqual(info["shift"]["python_caller"],"tools/shift_client.py")
        self.assertEqual(info["shift"]["index_caller"],"tools/index_shift.py")
        profile = self.home/"settings"/"profile.json"
        profile.parent.mkdir(mode=0o700)
        profile.write_text(json.dumps({"workspace": str(self.w)}))
        def reader(*args):
            return self.invoke("--profile", profile, "store", *args)
        before = reader("status")
        self.assertEqual(before, self.store("status"))
        rev = before.split()[1]
        reader("context", "sample")
        self.assertEqual(before, self.store("status"))
        self.store("record", "--author", "writer", data=DEMO)
        self.assertIn("sample-1", reader("delta", rev))
        self.assertIn("unverified", reader("context", "sample"))
        after = reader("status")
        refusal = self.invoke("--profile", profile, "store", "record", "--author", "second", data=DEMO, ok=False)
        self.assertEqual(self.last_rc, 1)
        self.assertEqual(refusal.strip(), "STOP: record conflict")
        self.assertEqual(after, self.store("status"))
        self.assertIn("verified", reader("verify", "--live"))

    def test_roundtrip(self):
        self.call("index","refresh","--initialize")
        self.call("index","card","sample")
        self.assertIn("verified",self.store("verify","--live"))
        source="registers/search-log.csv"
        p=self.w/source
        p.write_bytes(p.read_bytes()+b"X1,0,P1,demo,open,A1\n")
        rev=self.store("status").split()[1]
        self.store("backup",ok=False)
        self.store("import","--base",rev,"--author","tester","--file",source,sha256(p.read_bytes()).hexdigest())
        self.store("record","--author","tester",data=DEMO)
        self.assertIn("unverified",self.store("context","sample"))
        self.assertIn("@sample-1",self.store("search","synthetic","--also","initial"))
        snap,digest=self.store("backup").strip().splitlines()[-1].rsplit(" ",1)
        self.call("restore",snap,digest,ok=False)
        self.call("restore",snap,"0"*64,root=self.home/"bad",ok=False)
        new=self.home/"second"
        self.call("restore",snap,digest,root=new)
        self.assertEqual(p.read_bytes(),(new/source).read_bytes())
        self.store("verify","--live",root=new)
        self.assertIn("@sample-1",self.store("cards","sample",root=new))
        self.call("index","refresh","--initialize",root=new)
        self.assertIn("X1",self.call("index","card","X1",root=new))

    def test_index_truncation(self):
        plan=self.w/"RESEARCH-PLAN.md"
        plan.write_text("| A1 | Test |")
        self.call("index","refresh","--initialize")
        plan.write_bytes(b"")
        self.call("index","refresh",ok=False)

    def test_concurrent_record(self):
        def write(label):
            return subprocess.run([sys.executable,"-IB",CODE/"toolkit.py","--workspace",self.w,
                                   "store","record","--author",label],input=DEMO,text=True,
                                  capture_output=True)
        # Keep WAL sidecars present so both writers reach the record conflict
        # rather than racing a directory change during the workspace check.
        import runpy
        from contextlib import closing
        research = runpy.run_path(str(CODE/"tools/research.py"), init_globals={"WORKSPACE": self.w})
        with closing(research["connect"](research["DB"], True)) as connection:
            self.assertEqual(connection.execute("pragma journal_mode").fetchone(), ("wal",))
            with ThreadPoolExecutor(2) as pool:
                outcomes=list(pool.map(write,["a","b"]))
        self.assertEqual(sum(r.returncode==0 for r in outcomes),1)
        self.assertTrue(any("record conflict" in r.stderr for r in outcomes))
        self.store("verify","--live")

    def test_stop_shared_across_cases(self):
        self.invoke("pace","status",ok=False)
        self.invoke("pace","init")
        self.invoke("pace","begin","a","browser-use","open",ok=False)
        self.invoke("pace","supervise","a","--owner-approved")
        self.invoke("pace","begin","a","browser-use","open")
        self.invoke("pace","block","a")
        self.invoke("pace","end","a")
        self.invoke("pace","stop")
        self.invoke("pace","init",ok=False)
        self.invoke("pace","supervise","b","--owner-approved",ok=False)
        self.assertIn("blocked True",self.invoke("pace","status"))

    def test_explicit_working_gedcom(self):
        data=(CODE/"examples/sample.txt").read_bytes()
        for folder in ("gedcom-working", "originals", "work-tmp/gedcom-working"):
            path=self.w/folder/"tree.ged"
            path.parent.mkdir(parents=True)
            path.write_bytes(data)
            result=self.call("gedcom",str(path.relative_to(self.w)),ok=folder=="gedcom-working")
            if folder=="gedcom-working":
                self.assertIn(sha256(data).hexdigest(),result)
                path.chmod(0o644)
                self.call("gedcom",str(path.relative_to(self.w)),ok=False)
        self.call("index","refresh","--initialize")
        self.assertNotIn("tree.ged",self.call("index","find","tree.ged"))

    def test_gedcom(self):
        text=(CODE/"examples/sample.txt").read_bytes()
        p=self.w/"sample.ged"
        p.write_bytes(text)
        self.assertIn(sha256(text).hexdigest(),self.call("gedcom",p.name))
        self.assertEqual(p.read_bytes(),text)
        self.call("gedcom","SAMPLE.ged",ok=False)
        p.chmod(0o644)
        self.call("gedcom",p.name,ok=False)
        p.chmod(0o600)
        self.call("gedcom","../sample.ged",ok=False)
        (self.w/"alias.ged").symlink_to(p)
        self.call("gedcom","alias.ged",ok=False)

    def test_fail_closed(self):
        self.call("init",ok=False)
        self.call("init",root=self.w/"inside",ok=False)
        self.w.chmod(0o755)
        self.store("status",ok=False)
        self.w.chmod(0o700)
        self.store("record","--author","a",data=DEMO.replace("initial","token=dummy"),ok=False)
        other=self.home/"other"
        self.call("init",root=other)
        (self.w/".toolkit-v1").write_bytes((other/".toolkit-v1").read_bytes())
        self.store("status",ok=False)

    def test_preflight(self):
        import runpy
        files=runpy.run_path(str(CODE/"tools/preflight.py"))["FILES"]
        for key,markers in files.items():
            dest=self.home/key
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_text("\n".join(markers))
        args=("preflight",self.home,"--expected")
        digest=self.invoke(*args,"review",ok=False).splitlines()[0].split()[-1]
        self.invoke(*args,digest)
        aliases=self.home/"aliases"
        aliases.mkdir()
        for name in {Path(key).parts[0] for key in files}:
            (aliases/name).symlink_to(self.home/name)
        self.invoke("preflight",aliases,"--expected",digest,ok=False)
        self.invoke("preflight",self.home,aliases,"--expected",digest)
        dest.write_text(dest.read_text()+" modified")
        self.invoke(*args,digest,ok=False)

    def test_guard_before_init_and_restore(self):
        self.invoke("pace","init")
        self.call("init",root=self.home/"second")
        snap,h=self.store("backup").strip().splitlines()[-1].rsplit(" ",1)
        self.call("restore",snap,h,root=self.home/"third")
        self.call("init",root=self.home/".research-ui-guard"/"bad",ok=False)
        self.store("verify","--live",root=self.home/"third")

    def test_git_after_creation(self):
        for base in (self.w,self.home):
            marker=base/".git"
            marker.write_text("gitdir: elsewhere")
            self.store("record","--author","agent",data=DEMO,ok=False)
            marker.unlink()
            marker.mkdir()
            self.store("backup",ok=False)
            self.call("index","refresh","--initialize",ok=False)
            marker.rmdir()
        self.assertNotIn("@sample-1",self.store("cards"))

    def test_missing_ocr_exit(self):
        (self.w/"empty.tsv").write_text("")
        log=self.call("index","vision","empty.tsv","1","1",ok=False)
        self.assertIn('"missing"',log)
        self.assertEqual(self.last_rc,2)

    def test_register_rollback(self):
        rev=self.store("status").split()[1]
        plan=self.w/"RESEARCH-PLAN.md"
        plan.write_bytes(b"| A1 | Test |")
        key="registers/search-log.csv"
        p=self.w/key
        header=p.read_bytes()
        for bad in (header+b'1,2,3,bad"quote,5,6\n',b"broken",header.strip()+b",SEARCH_ID\n",header+b"bad,row\n"):
            p.write_bytes(bad)
            self.store("import","--base",rev,"--author","tester",
                       "--file",plan.name,sha256(plan.read_bytes()).hexdigest(),
                       "--file",key,sha256(bad).hexdigest(),ok=False)
            self.assertEqual(self.store("status").split()[1],rev)
        p.write_bytes(header)
        plan.write_bytes(b"")
        self.store("verify","--live")

    def test_permissions_and_control(self):
        for key in (".toolkit-v1","WORKLOG.md","registers/search-log.csv"):
            p=self.w/key
            p.chmod(0o644)
            self.store("verify","--live",ok=False)
            p.chmod(0o600)
        obj=json.loads(DEMO)
        obj["summary"]="label\x1b[31m\x9b\u202e"
        self.store("record","--author","agent",data=json.dumps(obj))
        out=self.store("context","sample")
        self.assertNotIn("\x1b",out)
        self.assertNotIn("\x9b",out)
        self.assertNotIn("\u202e",out)

    def test_same_product(self):
        profile=self.home/"config.json"
        profile.touch(mode=0o600)
        profile.write_text(json.dumps({"workspace":str(self.w)}))
        self.invoke("--profile",profile,"store","record","--author","agent",data=DEMO)
        self.assertIn("@sample-1",self.store("cards"))
        self.assertEqual(self.invoke("--profile",profile,"store","context","sample"),
                         self.store("context","sample"))
        profile.chmod(0o644)
        self.invoke("--profile",profile,"store","status",ok=False)
        profile.chmod(0o600)
        profile.write_text(json.dumps({"workspace":str(self.w),"disable_policy":True}))
        self.invoke("--profile",profile,"store","status",ok=False)

    def test_fix7_file_directory(self):
        plan=self.w/'RESEARCH-PLAN.md'
        rev=self.store('status').split()[1]
        plan.unlink()
        plan.mkdir()
        child=plan/'item.md'
        child.write_text('note')
        self.store('import','--base',rev,'--author','tester','--file',
                   'RESEARCH-PLAN.md/item.md',sha256(b'note').hexdigest(),ok=False)
        self.assertEqual(self.store('status').split()[1],rev)
        child.unlink()
        plan.rmdir()
        plan.write_bytes(b'')
        self.store('backup')
        folder=self.w/'new.md'
        folder.mkdir()
        (folder/'child.md').write_bytes(b'')
        digest=sha256(b'').hexdigest()
        self.store('import','--base',rev,'--author','tester','--file','new.md/child.md',digest)
        (folder/'child.md').unlink()
        folder.rmdir()
        folder.write_bytes(b'')
        self.store('import','--base',self.store('status').split()[1],'--author','tester',
                   '--file','new.md',digest,ok=False)

    def test_fix7_catalog_retry(self):
        f=self.w/'reports/test/index-card.tsv'
        f.parent.mkdir(parents=True)
        f.write_text('bad')
        self.call('index','refresh','--initialize',ok=False)
        target=self.w/'.local-index/catalog.sqlite'
        self.assertFalse(target.exists())
        f.write_text('a\tb\tc\td\te\n')
        self.call('index','refresh','--initialize')
        self.call('index','refresh','--initialize',ok=False)
        self.call('index','refresh')

    def test_retired_snapshot(self):
        import sqlite3
        snap,_=self.store("backup").strip().splitlines()[-1].rsplit(" ",1)
        db=sqlite3.connect(snap)
        try:
            text=b"fixture"
            for key in ("notes.txt",".agents/local.md"):
                cur=db.execute("insert into versions values(NULL,?,?,?,?,?,?,?)",
                               (key,sha256(text).hexdigest(),text,"now","example","markdown",""))
                vid=cur.lastrowid
                db.execute("insert into baseline values(?,?)",(key,vid))
                db.execute("insert into current values(?,?)",(key,vid))
                db.execute("insert into lines(body,vid,num) values('fixture',?,1)",(vid,))
            db.execute("create table archived_paths(path text primary key references baseline(path),digest text not null)")
            db.execute("insert into archived_paths select path,digest from versions where path='RESEARCH-PLAN.md'")
            db.commit()
        finally:
            db.close()
        h=sha256(Path(snap).read_bytes()).hexdigest()
        pin=sha256(json.dumps({"RESEARCH-PLAN.md":sha256(b"").hexdigest()}).encode()).hexdigest()
        profile=self.home/"config.json"
        profile.touch(mode=0o600)
        target=self.home/"restored"
        profile.write_text(json.dumps({"workspace":str(target),"archived_paths_sha256":pin}))
        self.call("restore",snap,h,root=self.home/"denied",ok=False)
        self.invoke("--profile",profile,"restore",snap,h)
        for args in (["store","drift","--json"],["investigate","--registered"]):
            error=json.loads(self.call(*args,root=target,ok=False))
            self.assertEqual(error["error"],"archived_profile_required")
            self.assertFalse(error["ready"])
            self.assertNotIn(pin,str(error))
        self.invoke("--profile",profile,"store","verify","--live")
        report=self.home/"place-leads"
        result=json.loads(self.invoke("--profile",profile,"project","places","--discover",
                                      "--report",report,"--json"))
        replay=("project","places","--from-report",report,result["report_sha256"],"--json")
        self.assertTrue(json.loads(self.invoke("--profile",profile,*replay))["snapshot_only"])
        self.call(*replay,root=target,ok=False)
        other=self.home/"wrong-pin.json"
        other.write_text(json.dumps({"workspace":str(target),"archived_paths_sha256":"0"*64}))
        self.invoke("--profile",other,*replay,ok=False)
        self.assertFalse((target/"RESEARCH-PLAN.md").exists())
        self.assertFalse((target/".agents/local.md").exists())
        self.assertIn("fixture",self.invoke("--profile",profile,"store","read",".agents/local.md"))
        self.assertIn("fixture",self.invoke("--profile",profile,"store","read","notes.txt"))
        self.store("status",root=target,ok=False)

        for name in ('notes.txt','.zcode/agents/extra.md','.zcode/agents/researcher.md'):
            p=target/name
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_text('changed')
            for cmd in (('verify','--live'),('backup',)):
                self.invoke('--profile',profile,'store',*cmd,ok=False)
            p.unlink()
        (target/'.zcode/agents').rmdir()
        (target/'.zcode/agents').symlink_to(self.home)
        self.invoke('--profile',profile,'store','verify','--live',ok=False)

    def test_reserved_and_private_dirs(self):
        for name in (".git",".GIT",".RESEARCH-UI-GUARD"):
            path=self.home/name
            self.call("init",root=path,ok=False)
            self.assertFalse(path.exists())
        folder=self.w/"registers"
        folder.chmod(0o755)
        self.store("verify","--live",ok=False)
        self.store("backup",ok=False)
        folder.chmod(0o700)
        self.store("verify","--live")

    def test_nested_repository(self):
        for name in ("nested",".research-store",".research-archive",".local-index","library/catalog","library/catalog/snapshots"):
            folder=self.w/name
            folder.mkdir(mode=0o700,parents=True,exist_ok=True)
            marker=folder/".git"
            marker.write_text("gitdir: elsewhere")
            self.store("backup",ok=False)
            marker.unlink()
            marker.mkdir()
            self.store("verify","--live",ok=False)
            self.call("index","refresh","--initialize",ok=False)
            marker.rmdir()
        source=self.w/"library/demo/txt"
        source.mkdir(mode=0o700,parents=True)
        for parent in (source,source.parent,source.parent.parent):
            parent.chmod(0o700)
        (source/"example.txt").touch(mode=0o600)
        cfg=self.home/"rules.json"
        cfg.touch(mode=0o600)
        cfg.write_text("{}")
        marker=self.w/"library/catalog/.git"
        marker.mkdir()
        self.call("library","inventory",cfg,ok=False)
        self.assertEqual(list((marker.parent/"snapshots").iterdir()),[])
        marker.rmdir()
        self.call("library","inventory",cfg)

    def test_internal_spelling(self):
        for name in (".research-store",".research-archive","registers"):
            p=self.w/name
            other=self.w/name.upper()
            p.rename(other)
            self.store("status",ok=False)
            other.rename(p)
        self.store("verify","--live")

    def test_reserved_file_spelling(self):
        self.call("index","refresh","--initialize")
        for key in (".research-archive/markdown-initial.zip",".research-store/research.sqlite",
                    ".local-index/catalog.sqlite"):
            p=self.w/key
            renamed=p.with_name(p.name.upper())
            p.rename(renamed)
            self.store("status",ok=False)
            renamed.rename(p)
        self.store("verify","--live")

    def test_fix7_parallel_initialize(self):
        def create(_):
            return subprocess.run([sys.executable,'-IB',CODE/'toolkit.py','--workspace',self.w,
                                   'index','refresh','--initialize'],capture_output=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(create,range(2)))
        self.assertEqual(sorted(r.returncode for r in results),[0,1])
        for r in results:
            self.assertNotIn(b'Traceback',r.stderr)
        self.call('index','refresh')

    @unittest.skipUnless(os.name == "posix", "POSIX directory descriptors")
    def test_workspace_directory_replaced_during_scan(self):
        import runpy
        from unittest.mock import patch
        guard = runpy.run_path(str(CODE/"tools/boundary.py"))["workspace"]
        folder = self.w/"notes"
        folder.mkdir()
        original = folder.stat()
        scan = os.scandir

        def replace(path):
            iterator = scan(path)
            if os.path.samestat(os.stat(path), original):
                folder.rename(self.home/"detached")
                folder.mkdir()
                (folder/".git").touch()
            return iterator

        with patch.object(os, "scandir", replace), self.assertRaises(ValueError):
            guard(self.w)
        self.assertTrue((folder/".git").exists())

    @unittest.skipUnless(os.name == "posix", "POSIX directory descriptors")
    def test_workspace_deep_marker_and_link(self):
        import runpy
        guard = runpy.run_path(str(CODE/"tools/boundary.py"))["workspace"]
        leaf = self.w/"library"/"Каталог 1"/".private"/"more"
        leaf.mkdir(parents=True)
        (leaf/"cycle").symlink_to(self.w, target_is_directory=True)
        guard(self.w)
        (leaf/".GiT").symlink_to(self.home/"absent")
        with self.assertRaisesRegex(ValueError, "nested repository"):
            guard(self.w)

    @unittest.skipUnless(os.name == "posix", "POSIX directory descriptors")
    def test_workspace_directory_mutated_during_scan(self):
        import runpy
        from contextlib import contextmanager
        from unittest.mock import patch
        guard = runpy.run_path(str(CODE/"tools/boundary.py"))["workspace"]
        folder = self.w/"notes"
        folder.mkdir()
        original = folder.stat()
        scan = os.scandir

        @contextmanager
        def mutate(path):
            with scan(path) as iterator:
                yield iterator
            if os.path.samestat(os.stat(path), original):
                (folder/".git").touch()
                os.utime(folder, ns=(original.st_atime_ns, original.st_mtime_ns + 2_000_000_000))

        with patch.object(os, "scandir", mutate), self.assertRaises(ValueError):
            guard(self.w)
        self.assertTrue((folder/".git").exists())
