"""Drift can be simulated without installing or running the upstream package."""
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import preflight
import test_case
import skill_changes


class Changes(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli
    inspect = test_case.Exchange.inspect

    def review_fixture(self,version="1.91.0"):
        root=self.home/"visible"
        data={"SKILL.md":b'---\nmetadata:\n  version: "1.91.0"\n---\n',
              "references/research.md":b"method", "scripts/locales/ru.json":b"labels",
              "assets/notes.txt":b"form", "scripts/collector.py":b"fixture"}
        for k,raw in data.items():
            f=root/k
            f.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            f.write_bytes(raw)
        contract=dict(version="1.91.0",revision="a"*40,columns={},alternatives={},
                      files={k:hashlib.sha256(raw).hexdigest() for k,raw in data.items()})
        fake=patch.object(skill_changes,"contract",side_effect=lambda:json.loads(json.dumps(contract)))
        fake.start()
        self.addCleanup(fake.stop)
        (root/"SKILL.md").write_bytes(data["SKILL.md"].replace(b"1.91.0",version.encode()))
        r=SimpleNamespace(ROOT=self.src)
        app=SimpleNamespace(KIT_VERSION="test",load=lambda *a:preflight,RESEARCH_SKILL="fixture")
        return root,r,app,data,contract

    def test_exact_review_hashes_each_file_at_every_boundary(self):
        root,r,app,data,contract=self.review_fixture()
        digest=hashlib.sha256
        with patch.dict(os.environ,KRK_SKILL_ROOT=str(root)):
            info,check=skill_changes.reviewed(None,r,app)
            self.assertEqual(info,skill_changes.inspect(root,r,app))
            self.assertEqual(info["mode"],"compatible")
            for _ in range(2):
                reads=[]
                def count(raw=b""):
                    reads.append(raw)
                    return digest(raw)
                with patch.object(hashlib,"sha256",side_effect=count):
                    self.assertTrue(check())
                self.assertTrue(all(v in reads for v in data.values()))
            path=root/"scripts/locales/ru.json"
            old=path.stat()
            path.write_bytes(b"edited")
            os.utime(path,ns=(old.st_atime_ns,old.st_mtime_ns))
            self.assertFalse(check())
            path.write_bytes(b"labels")
            surprise=root/"scripts/new.py"
            surprise.write_bytes(b"extra")
            self.assertFalse(check())
            surprise.unlink()
            self.assertTrue(check())
            with patch.dict(os.environ,KRK_SKILL_ROOT=str(self.home/"absent")):
                self.assertFalse(check())
            contract["revision"]="f"*40
            self.assertFalse(check())

    def test_review_rejects_late_rewrite_and_directory_substitution(self):
        root,r,app,data,_=self.review_fixture()
        _,check=skill_changes.reviewed(root,r,app)
        original=hashlib.sha256
        target=root/"SKILL.md"
        if os.name!="posix":
            with patch.object(skill_changes,"inspect",wraps=skill_changes.inspect) as fallback:
                self.assertTrue(check())
                target.write_bytes(b"changed")
                self.assertFalse(check())
                self.assertEqual(fallback.call_count,2)
            return
        seen=[]
        def changed(raw=b""):
            if raw in data.values():
                seen.append(raw)
                if len(seen)==len(data):
                    target.write_bytes(b"changed")
            return original(raw)
        with patch.object(hashlib,"sha256",side_effect=changed):
            self.assertFalse(check())
        self.assertIn(b"labels",seen)
        target.write_bytes(data["SKILL.md"])
        self.assertTrue(check())
        nested=root/"scripts/locales"
        nested.rename(self.home/"moved")
        nested.symlink_to(self.home/"moved",target_is_directory=True)
        self.assertFalse(check())
        nested.unlink()
        (self.home/"moved").rename(nested)
        self.assertTrue(check())
        os.link(nested/"ru.json",self.home/"extra")
        self.assertFalse(check())
        (self.home/"extra").unlink()
        (root/"scripts/__pycache__").symlink_to(self.src,target_is_directory=True)
        self.assertFalse(check())

    def test_nonexact_review_preserves_diagnostics_and_detects_added_skill(self):
        root,r,app,_,_=self.review_fixture("1.91.1")
        info,check=skill_changes.reviewed(root,r,app)
        self.assertEqual(info["mode"],"data_compatible")
        self.assertTrue(check())
        (root/"references/research.md").write_text("different")
        self.assertFalse(check())
        with patch.dict(os.environ,KRK_SKILL_ROOT=str(root)):
            del os.environ["KRK_SKILL_ROOT"]
            with patch.object(Path,"home",return_value=self.home):
                missing,still_absent=skill_changes.reviewed(None,r,app)
                self.assertEqual(missing["mode"],"standalone")
                self.assertTrue(still_absent())
                os.environ["KRK_SKILL_ROOT"]=str(root)
                self.assertFalse(still_absent())

    def test_exact_review_requires_the_current_version_check(self):
        root,r,app,_,_=self.review_fixture()
        info,check=skill_changes.reviewed(root,r,app)
        self.assertEqual(info["mode"],"compatible")
        for change in (None,"1.91.1",OSError("cannot read version")):
            def version(raw):
                if isinstance(change,Exception):
                    raise change
                return change
            with self.subTest(change=change),patch.object(preflight,"declared_version",side_effect=version):
                self.assertFalse(check())

    def test_empty_directories_do_not_cost_one_handle_each(self):
        root,r,app,_,_=self.review_fixture()
        scripts=root/"scripts"
        for i in range(40):
            (scripts/str(i)/"empty").mkdir(parents=True)
        info,check=skill_changes.reviewed(root,r,app)
        self.assertEqual(info["mode"],"compatible")
        if os.name!="posix":
            self.assertTrue(check())
            (scripts/"35/empty/added").write_bytes(b"new")
            self.assertFalse(check())
            return
        opened=set()
        original_open,original_close=os.open,os.close
        def opening(*args,**kw):
            if len(opened)>10:
                raise OSError("no handles left")
            fd=original_open(*args,**kw)
            if args[1]&os.O_DIRECTORY:
                opened.add(fd)
            return fd
        def closing(fd):
            opened.discard(fd)
            original_close(fd)
        with patch.object(os,"open",side_effect=opening),patch.object(os,"close",side_effect=closing):
            self.assertTrue(check())
            self.assertFalse(opened)
            (scripts/"35/empty/added").write_bytes(b"new")
            self.assertFalse(check())
            self.assertFalse(opened)

    def test_skill_handle_and_path_metadata(self):
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        path = self.home/"fixture.md"
        path.write_bytes(b"first")
        fstat = os.fstat
        calls = 0
        def metadata(fd):
            nonlocal calls
            calls += 1
            info = fstat(fd)
            fields = {k:getattr(info,k) for k in ("st_dev","st_ino","st_size","st_mtime_ns","st_nlink","st_mode")}
            return SimpleNamespace(**fields,st_ctime_ns=info.st_ctime_ns+1)
        with patch.object(os,"fstat",side_effect=metadata):
            self.assertEqual(skill_changes.read(path),b"first")
        self.assertGreaterEqual(calls,2)
        def changed(fd):
            info = metadata(fd)
            info.st_ctime_ns += calls
            return info
        with patch.object(os,"fstat",side_effect=changed), self.assertRaises(ValueError):
            skill_changes.read(path)

    def test_skill_changed_after_open(self):
        from unittest.mock import patch
        path = self.home/"fixture.md"
        other = self.home/"other.md"
        path.write_bytes(b"first")
        other.write_bytes(b"other")
        samples = [path.lstat(),other.lstat()]
        with patch.object(Path,"lstat",side_effect=samples), self.assertRaises(ValueError):
            skill_changes.read(path)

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

    def test_release_file_sets(self):
        manifest = skill_changes.contract()
        self.assertEqual(manifest["version"],"1.93.0")
        self.assertEqual(manifest["revision"],"8138e80ae53f7ea5ac9427cae0b698ff4632e393")
        versions = {"1.80.0":74,"1.81.0":74,"1.82.0":74,"1.83.0":80,"1.84.0":85,
                    "1.85.0":85,"1.86.0":85,"1.87.0":85,"1.88.0":93,"1.89.0":97,
                    "1.90.0":98,"1.91.0":98,"1.92.0":102,"1.93.0":102}
        self.assertEqual(set(manifest["alternatives"])|{manifest["version"]},set(versions))
        for version,count in versions.items():
            with self.subTest(version=version):
                selected = skill_changes.select_contract(manifest,version)
                self.assertEqual(selected["version"],version)
                self.assertRegex(selected["revision"],r"^[a-f0-9]{40}$")
                self.assertEqual(len(selected["files"]),count)
                self.assertEqual("scripts/source_followups.py" in selected["files"],count>=80)
                self.assertEqual("references/vgd-places.tsv" in selected["files"],count>=85)
                self.assertEqual("assets/request-register.csv" in selected["columns"],count>=97)
                self.assertEqual("scripts/coverage_checkpoint.py" in selected["files"],count>=93)
                self.assertEqual("scripts/report_maps.py" in selected["files"],count>=98)
                self.assertTrue(selected["columns"].keys()<=selected["files"].keys())
                self.assertEqual(len(selected["columns"]),5+(count>=97)+2*(count>=102))
                for path in ("assets/claims-history.csv","assets/book-coverage.csv","scripts/register_edit.py"):
                    self.assertEqual(path in selected["files"],count>=102)
                for name,digest in selected["files"].items():
                    self.assertRegex(digest,r"^[a-f0-9]{64}$")
                    if name in manifest["columns"] or name=="scripts/build_register_db.py":
                        self.assertEqual(digest,manifest["files"][name])
        self.assertEqual(manifest,skill_changes.contract())

    def test_books_require_the_pinned_fields(self):
        root=self.fake()
        table="assets/book-coverage.csv"
        (root/table).write_bytes(b"reference,private_column\n")
        report=json.loads(self.cli("project","compat","--skill-root",root,"--json",root=self.src,ok=False))
        self.assertEqual(report["mode"],"disabled")
        self.assertIn("frames_read",report["columns"][table]["missing_required"])
        self.assertNotIn("private_column",str(report))

    def test_components_and_correspondence_schema(self):
        for name,scope in (("assets/book-coverage.csv","coverage"),("scripts/register_edit.py","registers"),
                           ("assets/request-register.csv","correspondence"),
                           ("references/correspondence.md","correspondence"),
                           ("assets/report.template.html","reporting"),
                           ("scripts/report_maps.py","reporting"),
                           ("scripts/coverage_checkpoint.py","coverage"),
                           ("scripts/chronology.py","audit"),
                           ("references/browser-and-captcha.md","policy"),
                           ("scripts/build_register_db.py","sqlite")):
            self.assertEqual(skill_changes.area(name),scope)
        root = self.fake()
        table = "assets/request-register.csv"
        (root/table).write_bytes(b"request_id,event_id,question,institution,event_type,private_field\n")
        report = json.loads(self.cli("project","compat","--skill-root",root,"--json",root=self.src,ok=False))
        self.assertEqual(report["mode"],"disabled")
        self.assertEqual(report["columns"][table]["missing_required"],["status"])
        self.assertIn("correspondence",report["affected"])
        self.assertNotIn("private_field",str(report))

    def test_future_reference_updates_only(self):
        root = self.home/"example"
        def descriptor(version):
            return f'---\nname: example\nmetadata:\n  version: "{version}"\n---\n# Local test\n'.encode()
        files = {"SKILL.md":descriptor("1.84.0"),"references/changelog.md":b"log",
                 "references/privacy-and-safety.md":b"rules","references/research-coordination.md":b"rules",
                 "references/evidence-protocol.md":b"evidence","scripts/build_register_db.py":b"pass",
                 "scripts/audit_evidence.py":b"pass","assets/research-state.template.md":b"template"}
        for key,data in files.items():
            path = root/key
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(data)
        contract = dict(version="1.84.0",revision="a"*40,columns={},alternatives={},
                        files={k:hashlib.sha256(v).hexdigest() for k,v in files.items()})
        def inspect():
            with patch.object(skill_changes,"contract",return_value=contract):
                return skill_changes.inspect(root,SimpleNamespace(ROOT=self.src),
                                             SimpleNamespace(load=lambda *args:preflight,KIT_VERSION="test"))
        self.assertEqual(inspect()["mode"],"compatible")
        descriptor_file = root/"SKILL.md"
        log = root/"references/changelog.md"
        log.write_bytes(b"edited")
        self.assertEqual(inspect()["mode"],"review")
        for version in ("1.84.1","1.85.0"):
            descriptor_file.write_bytes(descriptor(version))
            report = inspect()
            self.assertEqual(report["mode"],"data_compatible")
            self.assertTrue(skill_changes.allows_local(report))
            self.assertFalse(report["full_integration"] or report["trust_granted"] or report["integration_paused"])
            self.assertEqual(report["version_relation"],"newer")
            self.assertNotIn("temporary_downgrade",report)
            self.assertNotIn("developer_alert",report)
            self.assertEqual(report["required_tag"],"v1.84.0")
        log.write_bytes(b"more changes")
        self.assertNotEqual(inspect()["observed_sha256"],report["observed_sha256"])
        log.write_bytes(files["references/changelog.md"])
        self.assertEqual(inspect()["mode"],"data_compatible")
        for key,original in files.items():
            if key in ("SKILL.md","references/changelog.md"):
                continue
            with self.subTest(file=key):
                (root/key).write_bytes(b"changed")
                self.assertEqual(inspect()["mode"],"review")
                (root/key).write_bytes(original)
        extra = root/"scripts/another.py"
        extra.write_bytes(b"pass")
        self.assertEqual(inspect()["mode"],"review")
        extra.unlink()
        for value in (b"\x00",b"\xff",b""):
            log.write_bytes(value)
            self.assertNotEqual(inspect()["mode"],"data_compatible")
        log.unlink()
        self.assertEqual(inspect()["mode"],"review")
        log.write_bytes(b"updated")
        for value in (descriptor("2.0.0"),descriptor("1.85.0")+b"new instruction",
                      descriptor("1.70.0"),descriptor("1.085.0"),descriptor("1.84.01")):
            descriptor_file.write_bytes(value)
            self.assertFalse(skill_changes.allows_local(inspect()))
        descriptor_file.write_bytes(descriptor("1.85.0").replace(b"metadata:",b"metadata: {}"))
        self.assertEqual(inspect()["mode"],"disabled")

    def test_preserve_earlier_patch_compatibility_without_mixing_releases(self):
        import hashlib
        from types import SimpleNamespace
        from unittest.mock import patch
        import preflight
        def descriptor(version):
            return f'---\nmetadata:\n  version: "{version}"\n---\n'.encode()
        def sha(data):
            return hashlib.sha256(data).hexdigest()
        root = self.home/"prior"
        (root/"scripts").mkdir(parents=True)
        code = root/"scripts/build_register_db.py"
        code.write_bytes(b"old")
        (root/"SKILL.md").write_bytes(descriptor("1.84.1"))
        manifest = dict(version="1.91.0",revision="a"*40,columns={},
            files={"SKILL.md":sha(descriptor("1.91.0")),"scripts/build_register_db.py":sha(b"new")},
            alternatives={"1.84.0":dict(revision="b"*40,absent=[],overrides={
                "SKILL.md":sha(descriptor("1.84.0")),"scripts/build_register_db.py":sha(b"old")})})
        def inspect():
            return skill_changes.inspect(root,SimpleNamespace(ROOT=self.src),
                SimpleNamespace(load=lambda *args:preflight,KIT_VERSION="test"))
        with patch.object(skill_changes,"contract",return_value=manifest):
            report = inspect()
            self.assertEqual((report["mode"],report["baseline"]),("data_compatible","1.84.0"))
            self.assertFalse(report["full_integration"])
            code.write_bytes(b"new")
            self.assertEqual(inspect()["mode"],"review")
            code.write_bytes(b"old")
            (root/"SKILL.md").write_bytes(descriptor("1.84.1")+b"new instruction")
            self.assertFalse(skill_changes.allows_local(inspect()))

    def test_changed(self):
        root = self.fake()
        info = json.loads(self.cli("project","compat","--skill-root",root,"--json",root=self.src,ok=False))
        self.assertEqual(info["version"],"9.0.0")
        self.assertIn("sqlite",info["affected"])
        self.assertFalse(info["full_integration"])

    def test_never_write_into_installations(self):
        skill = self.fake()
        candidate = self.home/"candidate"
        candidate.mkdir()
        for folder in (skill,skill/"assets",candidate):
            issue = self.home/"issue.json"
            alert = folder/"alert.json"
            self.cli("project","compat","--json","--skill-root",skill,"--candidate",candidate,
                     "--alert-out",alert,"--issue-out",issue,root=self.src,ok=False)
            self.assertFalse(issue.exists())
            self.assertFalse(alert.exists())

    def test_export_protects_even_an_inactive_skill_location(self):
        self.cli("case","import",self.src,self.inspect())
        target = Path.home()/".codex/skills/ex-ussr-kinship-research"
        target.parent.mkdir(parents=True)
        self.cli("case","export",target,"--json",ok=False)
        self.assertFalse(target.exists())

    def test_contract_must_remain_stable(self):
        info = dict(mode="data_compatible",observed_sha256="a"*64)
        edited = dict(info,observed_sha256="b"*64)
        with patch.object(skill_changes,"inspect",return_value=edited):
            with self.assertRaisesRegex(ValueError,"skill changed"):
                skill_changes.recheck_contract(info,None,None,None)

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

    def test_candidate_must_be_separate(self):
        root = self.fake()
        info = json.loads(self.cli("project","compat","--skill-root",root,"--candidate",root,
                                   "--json",root=self.src,ok=False))
        self.assertEqual(info["candidate"]["next_action"],"stage_separate_candidate")
        self.assertFalse(info["candidate"]["active"])

    def test_ambiguous_header_blocks_newer_skill(self):
        root = self.fake()
        path = root/"assets/person-register.csv"
        path.write_text("person_id,preferred_label,source_artifact_ids,Person_ID\n")
        info = json.loads(self.cli("project","compat","--skill-root",root,"--json",
                                   root=self.src,ok=False))
        self.assertEqual(info["mode"],"disabled")
        self.assertTrue(info["integration_paused"])
        self.assertFalse(info["temporary_downgrade"]["automatic"])
        self.assertFalse(info["temporary_downgrade"]["original_case_writable"])

    def test_roundtrip_late_change(self):
        from types import SimpleNamespace
        import shutil
        migrated = shutil.copytree(self.src,self.home/"migration")
        restored = shutil.copytree(self.src,self.home/"restore")
        def scan(path,*args):
            if path==restored:
                (migrated/"person-register.csv").write_bytes(b"bad")
            return {},{},[],(path/"person-register.csv").read_bytes()
        r = SimpleNamespace(case_format={"scan":scan},boundary={})
        app = SimpleNamespace(checked_path=Path,load=None,check_folder=None)
        pin = (self.src/"person-register.csv").read_bytes()
        result = skill_changes.roundtrip([self.src,pin,migrated,restored],[],r,app)
        self.assertFalse(result["verified"])
        self.assertEqual(result["next_action"],"review_changed_exports")

    def test_roundtrip(self):
        import shutil
        skill = self.fake()
        (skill/"SKILL.md").write_text('---\nversion: "1.0.0"\n---\n')
        (self.src/"research-state.md").write_bytes(b"private story")
        before = self.inspect()
        migrated = shutil.copytree(self.src,self.home/"migration")
        restored = shutil.copytree(self.src,self.home/"restore")
        self.w.mkdir()

        def run(pin=before, rollback=restored, profile=False):
            out = self.cli("project","compat","--skill-root",skill,"--json","--roundtrip",
                           self.src,pin,migrated,rollback,profile=profile,ok=False)
            self.assertNotIn(str(self.home),out)
            self.assertNotIn("private story",out)
            report = json.loads(out)
            self.assertEqual(report["version_relation"],"older")
            self.assertFalse(report["full_integration"])
            return report["roundtrip"]["next_action"]

        register = migrated/"artifact-register.csv"
        raw = register.read_bytes()
        register.write_bytes(raw.replace(b"extra\r",b"extra,new_field\r").replace(b'"a,b"',b'"a,b",new'))
        self.assertEqual(run(profile=True),"review_verified_exports")
        self.assertEqual(run("0"*64),"review_original_pin")
        self.assertEqual(run(rollback=self.src),"use_separate_exports")
        register.write_bytes(raw.replace(b'"a,b"',b'changed'))
        self.assertEqual(run(),"review_migration_changes")
        register.write_bytes(raw.replace(b"P1;P2",b"P9"))
        self.assertEqual(run(),"review_migrated_export")
        register.write_bytes(raw)
        people = migrated/"person-register.csv"
        header, first, second = people.read_bytes().splitlines(keepends=True)
        people.write_bytes(header+second+first)
        self.assertEqual(run(),"review_migration_changes")
        people.write_bytes(header+first+second)
        (restored/"research-state.md").write_bytes(b"changed")
        self.assertEqual(run(),"review_rollback_changes")
        (restored/"extra.txt").write_bytes(b"private")
        self.assertEqual(run(),"review_excluded_files")
        self.assertEqual(before,self.inspect())
