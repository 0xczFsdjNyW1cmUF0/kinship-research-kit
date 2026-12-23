"""Portable case exchange tests. Only fictional records, no external skills."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CODE = Path(__file__).resolve().parents[1]
TABLES = {
    "person-register.csv": "person_id,preferred_label,source_artifact_ids\nP1,One,A1\nP2,Two,A1\n",
    "artifact-register.csv": "artifact_id,source_title,archival_reference,record_date,person_ids,status,related_claim_ids,extra\nA1,Doc,X,1900,P1;P2,ok,C1,\"a,b\"\n",
    "claims-register.csv": "claim_id,subject_person_ids,claim_text,status,confidence,artifact_ids,contradicting_artifact_ids\nC1,P1;P2,Test,hypothesis,low,A1,\n",
    "relationship-register.csv": "relationship_id,person_a_id,person_b_id,relationship_type,claim_ids,supporting_artifact_ids\nR1,P1,P2,parent-of,C1,A1\n",
    "search-log.csv": "search_id,timestamp,target_person_ids,research_goal,result_status,artifact_ids\nS1,0,P1,Demo,negative,\n",
}


class Exchange(unittest.TestCase):
    def setUp(self):
        from test_platforms import isolate_skill_home
        isolate_skill_home(self)
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.src, self.w = self.home/"input", self.home/"new case"
        self.src.mkdir()
        for name, text in TABLES.items():
            (self.src/name).write_bytes(text.replace("\n","\r\n").encode("utf-8-sig"))

    def cli(self, *args, root=None, profile=False, ok=True):
        dest = root or self.w
        location = ["--workspace", dest]
        if profile:
            path = self.home/"config.json"
            path.write_text(json.dumps({"workspace":str(dest)}))
            location = ["--profile", path]
        p = subprocess.run([sys.executable, "-IB", CODE/"toolkit.py", *location, *args],
                           capture_output=True, encoding="utf-8", cwd=self.home)
        self.assertNotIn("Traceback", p.stderr)
        self.assertEqual(p.returncode == 0, ok, p.stdout+p.stderr)
        return p.stdout+p.stderr

    def inspect(self):
        return self.cli("case","inspect",self.src).splitlines()[-1].split()[-1]

    def create(self):
        self.cli("case","import",self.src,self.inspect(),profile=True)

    def test_claim_utf8_report(self):
        name = "claims-register.csv"
        text = "Сведения о рождении"
        (self.src/name).write_bytes(TABLES[name].replace("Test",text).encode())
        self.create()
        for args in (("store","claim","C1"),("store","claim","C1","--brief"),
                     ("local-first","--claim","C1")):
            raw = self.cli(*args,"--json")
            self.assertIn(text,raw)
            self.assertEqual(len(raw.splitlines()),1)
            report = json.loads(raw)
            if args==("store","claim","C1"):
                self.assertEqual(report["claim"]["fields"]["claim_text"],text)
            else:
                self.assertEqual(report["text"],text)

    def test_readiness(self):
        self.create()
        before = json.loads(self.cli("case","audit","--json"))
        self.assertTrue(json.loads(self.cli("case","readiness","--json"))["ready"])
        for group in ("first","second"):
            folder = self.w/group/"registers"
            folder.mkdir(parents=True)
            for path in self.src.iterdir():
                (folder/path.name).write_bytes(path.read_bytes())
        (self.w/"second/registers/person-register.csv").unlink()
        report = json.loads(self.cli("case","readiness","--discover","--id","P1","--json",profile=True))
        self.assertEqual(report["revision"],before["revision"])
        self.assertTrue(report["ready"])
        groups = {item["directory"]:item for item in report["groups"]}
        self.assertEqual(groups["registers"]["matches"],["people"])
        self.assertEqual(groups["first/registers"]["matches"],["people"])
        self.assertEqual(groups["second/registers"]["missing"],["person-register.csv"])
        self.assertIsNone(groups["second/registers"]["references_valid"])
        self.assertFalse(groups["first/registers"]["active"])
        self.assertEqual(before,json.loads(self.cli("case","audit","--json")))

        (self.w/"note.md").write_bytes(b"new")
        dirty = json.loads(self.cli("case","readiness","--json",ok=False))
        self.assertFalse(dirty["ready"])
        self.assertEqual(dirty["next_action"],"review_store_drift")
        self.assertEqual(dirty["drift"]["new"],1)

    def test_readiness_legacy(self):
        self.cli("init")
        report = json.loads(self.cli("case","readiness","--json",ok=False))
        self.assertFalse(report["ready"])
        self.assertIn("person-register.csv",report["groups"][0]["missing"])
        self.assertFalse(report["kinship_verified"])

    def test_schema_report_and_missing_column(self):
        path = self.src/"artifact-register.csv"
        report = json.loads(self.cli("case","inspect",self.src,"--json"))
        self.assertIn("extra",report["columns"][path.name]["additional"])
        self.assertEqual(report["columns"][path.name]["missing"],[])
        path.write_bytes(path.read_bytes().replace(b"source_title",b"unknown"))
        error = json.loads(self.cli("case","inspect",self.src,"--json",ok=False))
        self.assertEqual(error["columns"][path.name]["missing"],["source_title"])
        self.assertNotIn("sha256",error)
        self.assertFalse(self.w.exists())

    def test_future_additions_are_explicit(self):
        new = self.src/"future-register.csv"
        new.write_bytes(b"future_id,custom\nF1,new\n")
        people = self.src/"person-register.csv"
        raw = people.read_bytes().replace(b"source_artifact_ids",b"source_artifact_ids,new_field").replace(b",A1\r",b",A1,keep\r")
        people.write_bytes(raw)
        report = json.loads(self.cli("case","inspect",self.src,"--json"))
        self.assertTrue(report["importable"] and report["review_exclusions"])
        self.assertEqual(report["excluded"],[new.name])
        self.assertIn("new_field",report["columns"][people.name]["additional"])
        self.cli("case","import",self.src,report["sha256"])
        target = self.home/"exchange"
        self.cli("case","export",target,profile=True)
        self.assertEqual((target/people.name).read_bytes(),raw)
        self.assertFalse((target/new.name).exists())
        self.assertTrue(new.exists())

    def test_preview_removal_and_confirmation(self):
        self.create()
        key = "registers/person-register.csv"
        p = self.w/key
        rev = self.cli("store","status").split()[1]
        first = p.read_bytes()
        p.write_bytes(first+b"P3,Three,A1\n")
        args = ["store","import","--author","tester","--base",rev,"--file",key,sha256(p.read_bytes()).hexdigest()]
        self.cli(*args)
        args[5] = self.cli("store","status").split()[1]
        p.write_bytes(first)
        args[-1] = sha256(first).hexdigest()
        preview = json.loads(self.cli(*args,"--preview",profile=True))
        self.assertEqual(preview["registers"][key]["removed_ids"],["P3"])
        self.cli(*args,ok=False)
        self.cli(*args,"--confirm-loss","0"*64,ok=False)
        self.assertEqual(self.cli("store","status").split()[1],args[5])
        self.cli(*args,"--confirm-loss",preview["loss_sha256"])
        self.cli("store","verify","--live")

    def test_claim_and_impact(self):
        people = self.src/"person-register.csv"
        people.write_bytes(people.read_bytes()+b"P3,One,A1\n")
        claims = self.src/"claims-register.csv"
        claims.write_bytes(claims.read_bytes().replace(b"P1;P2",b"P1;P2;P3").replace(
            b"low,A1,",b"low,A1;A2,A3")+b"C2,P1;P2;P3,Other,hypothesis,low,A4,\n")
        name = "artifact-register.csv"
        (self.src/name).write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,independence_group,source_url_or_path\n"
            "A1,Book,X,1900,P1,ok,G1,sources/folio.md\nA2,Copy,Y,1900,P2,ok,G1,\n"
            "A3,Other,Z,1901,P2,ok,,\nA4,Later,L,1903,P2,ok,,\n",encoding="utf-8")
        (self.src/"sources").mkdir()
        (self.src/"sources/folio.md").write_bytes(b"first")
        (self.src/"claims-history.csv").write_bytes(b"claim_id,seq,text\nC1,1,prior\n")
        rel = self.src/"relationship-register.csv"
        rel.write_bytes(rel.read_bytes()+b"R2,P2,P3,parent-of,C1,A2\nR3,P1,P3,parent-of,C1,A2\nR4,P3,P2,parent-of,C1,A1\n")
        self.create()
        def view(*a):
            return json.loads(self.cli("store",*a,"--json",profile=True))
        one = view("claim","C1")
        brief = view("claim","C1","--brief")
        self.assertEqual(brief["against"],["A3"])
        self.assertEqual(brief["groups"],one["groups"])
        self.assertTrue(brief["detail_omitted"])
        self.assertEqual(brief["gaps"],one["gaps"])
        rev = str(one["revision"])
        self.assertEqual(len(one["subjects"]),3)
        self.assertEqual(len(one["relationships"]),4)
        self.assertEqual(one["groups"],{"G1":["A1","A2"]})
        self.assertEqual(one["against"][0]["fields"]["artifact_id"],"A3")
        self.assertEqual(one["history"][0]["fields"]["text"],"prior")
        self.assertFalse(one["kinship_verified"])
        self.assertIn("Book",self.cli("store","claim","C1"))
        self.assertEqual(view("claim","absent")["state"],"missing")
        self.assertEqual(view("impact","--since",rev)["affected"],[])
        self.cli("store","impact","--since","99999","--json",ok=False)
        def change(base,key,data):
            (self.w/key).write_bytes(data)
            self.cli("store","import","--author","test","--base",base,"--file",key,sha256(data).hexdigest())
        key = "registers/"+name
        change(rev,key,(self.w/key).read_bytes().replace(b"Later",b"Corrected"))
        result = view("impact","--since",rev)
        self.assertEqual([x["claim_id"] for x in result["affected"]],["C2"])
        base = str(result["revision"])
        change(base,"sources/folio.md",b"second")
        result = view("impact","--since",base)
        self.assertEqual([x["claim_id"] for x in result["affected"]],["C1"])
        self.assertEqual(result["affected"][0]["changes"][0]["kind"],"document")
        self.assertEqual(view("claim","C1","--at",rev),one | {"revision":result["revision"]})
        self.assertEqual(self.cli("store","status").split()[1],str(result["revision"]))
        out = self.home/"exchange"
        self.cli("case","export",out)
        self.assertEqual((out/rel.name).read_bytes(),rel.read_bytes())

    def test_changed_fields_and_unresolved_source(self):
        path = self.src/"artifact-register.csv"
        path.write_text(TABLES[path.name].replace("extra","source_url_or_path").replace(
            '"a,b"', "sources/new.md"), encoding="utf-8")
        self.create()
        rev = self.cli("store","status").split()[1]
        key = "registers/"+path.name
        data = (self.w/key).read_bytes().replace(b"Doc,X,",b"Book,,")
        (self.w/key).write_bytes(data)
        args = ("store","import","--author","agent","--base",rev,"--file",key,sha256(data).hexdigest())
        preview = json.loads(self.cli(*args,"--preview"))
        self.assertEqual(preview["registers"][key]["changed_rows"],
                         [dict(id="A1",fields=["archival_reference","source_title"],cleared=["archival_reference"])])
        self.cli(*args)
        folder = self.w/"sources"
        folder.mkdir(exist_ok=True)
        (folder/"new.md").write_bytes(b"record")
        base = self.cli("store","status").split()[1]
        self.cli("store","import","--author","agent","--base",base,"--file",
                 "sources/new.md",sha256(b"record").hexdigest())
        impact = json.loads(self.cli("store","impact","--since",rev,"--json"))
        self.assertEqual(impact["unmatched_artifacts"],{"before":["A1"],"after":[]})
        changes = impact["affected"][0]["changes"]
        self.assertEqual([x["kind"] for x in changes],["artifact","document"])
        self.assertEqual(changes[0]["fields"]["source_title"],{"before":"Doc","after":"Book"})

    def test_loss_manifest_keys_and_columns(self):
        self.create()
        key = "registers/search-log.csv"
        p = self.w/key
        manifest = self.home/"review.json"
        def request():
            report = json.loads(self.cli("store","drift","--json"))
            manifest.write_bytes(json.dumps(report["manifest"]).encode())
            return ("store","import","--author","agent","--manifest",manifest,
                    sha256(manifest.read_bytes()).hexdigest())
        first = p.read_bytes()
        p.write_bytes(first.replace(b"artifact_ids",b"artifact_ids,notes").replace(
            b"negative,",b"negative,,comment"))
        self.cli(*request())
        p.write_bytes(first.replace(b"S1",b"S2"))
        args = request()
        plan = json.loads(self.cli(*args,"--preview"))
        self.assertTrue(plan["references_checked"])
        self.assertEqual(plan["registers"][key]["removed_columns"],["notes"])
        self.assertEqual(plan["registers"][key]["removed_ids"],["S1"])
        self.assertEqual(plan["registers"][key]["added_ids"],["S2"])
        self.cli(*args,ok=False)
        p.write_bytes(first.replace(b"S1",b"S3"))
        changed = request()
        self.cli(*changed,"--confirm-loss",plan["loss_sha256"],ok=False)
        self.assertEqual(int(self.cli("store","status").split()[1]),plan["revision"])
        p.write_bytes(first.replace(b"S1",b"S2"))
        args = request()
        self.cli(*args,"--confirm-loss",plan["loss_sha256"],profile=True)
        self.cli("store","verify","--live")

    def test_invalid_cutoffs_sequences_and_refs(self):
        self.create()
        for cutoff in ("1", "-1", "9223372036854775808"):
            self.cli("store","claim","C1","--at",cutoff,ok=False)
        rev = self.cli("store","status").split()[1]
        key = "registers/claims-history.csv"
        for seq in ("sensitive-text","+1","1_0"):
            data = f"claim_id,seq,text\nC1,{seq},old\n".encode()
            (self.w/key).write_bytes(data)
            msg = self.cli("store","import","--author","agent","--preview","--base",rev,
                           "--file",key,sha256(data).hexdigest(),ok=False)
            self.assertNotIn(seq,msg)
        key = "registers/claims-register.csv"
        data = (self.w/key).read_bytes().replace(b"A1",b"A-999999")
        (self.w/key).write_bytes(data)
        self.cli("store","import","--author","agent","--preview","--base",rev,
                 "--file",key,sha256(data).hexdigest(),ok=False)
        self.assertEqual(self.cli("store","status").split()[1],rev)

    def test_claim_pagination_and_changed_dependencies(self):
        self.create()
        def get(*args):
            return json.loads(self.cli("store",*args,"--json"))
        before = get("claim","C1")
        rev = str(before["revision"])
        first = get("claim","C1","--max-bytes","512")
        self.assertTrue(first["incomplete"])
        cursor = first["next_cursor"]
        chunks = [first["content"]]
        page = first
        while page["next_cursor"]:
            page = get("claim","C1","--max-bytes","1024","--cursor",page["next_cursor"])
            chunks.append(page["content"])
        self.assertEqual(json.loads("".join(chunks)),before)
        key = "registers/claims-register.csv"
        old = (self.w/key).read_bytes()
        data = old+b"C2,P1,new,hypothesis,low,A1,\n"
        (self.w/key).write_bytes(data)
        self.cli("store","import","--author","agent","--base",rev,"--file",key,sha256(data).hexdigest())
        self.cli("store","claim","C1","--max-bytes","512","--cursor",cursor,"--json",ok=False)
        added = get("impact","--since",rev)
        self.assertEqual([(i["claim_id"],i["state"]) for i in added["affected"]],[("C2","added")])
        rev = str(added["revision"])
        (self.w/key).write_bytes(old)
        args = ("import","--author","agent","--base",rev,"--file",key,sha256(old).hexdigest())
        loss = json.loads(self.cli("store",*args,"--preview"))["loss_sha256"]
        self.cli("store",*args,"--confirm-loss",loss)
        removed = get("impact","--since",rev)
        self.assertEqual([(i["claim_id"],i["state"]) for i in removed["affected"]],[("C2","removed")])
        snap, digest = self.cli("store","backup").splitlines()[-1].rsplit(" ",1)
        restored = self.home/"restored"
        self.cli("restore",snap,digest,root=restored)
        self.assertEqual(json.loads(self.cli("store","impact","--since",rev,"--json",
                                             root=restored,profile=True)),removed)

    def test_two_readers_and_stale_writer(self):
        self.create()
        rev = self.cli("store","status").split()[1]
        args = [sys.executable,"-IB","-X","utf8",CODE/"toolkit.py","--workspace",self.w,
                "store","search-session","--ready"]
        with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as a, \
                subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as b:
            try:
                for reader in (a,b):
                    ready = json.loads(reader.stdout.readline())
                    self.assertTrue(ready["ready"])
                    self.assertEqual(ready["revision"],int(rev))
                key = "registers/claims-register.csv"
                data = (self.w/key).read_bytes().replace(b"Test",b"Revised")
                (self.w/key).write_bytes(data)
                options = ("--base",rev,"--file",key,sha256(data).hexdigest())
                self.cli("store","import","--author","writer1",*options)
                self.cli("store","import","--author","writer2",*options,ok=False)
                for reader in (a,b):
                    out,err = reader.communicate(b'{"term":"Test"}\n')
                    self.assertNotEqual(reader.returncode,0)
                    self.assertEqual(out,b"")
                    self.assertNotIn(b"Traceback",err)
            finally:
                for reader in (a,b):
                    if reader.poll() is None:
                        reader.kill()
        self.cli("store","verify","--live")

    def test_roundtrip(self):
        (self.src/"claims-history.csv").write_text("claim_id,seq,text\nC1,1,old\nC1,2,new\n")
        (self.src/"case-intake.yaml").write_text("purpose: demo\n")
        (self.src/"photos").mkdir()
        (self.src/"photos/README.md").write_text("Demo")
        (self.src/"photos/private.jpg").write_bytes(b"demo")
        inspection = json.loads(self.cli("case","inspect",self.src,"--json"))
        self.assertEqual(inspection["sha256"], self.inspect())
        self.assertEqual(inspection["excluded"], ["photos/private.jpg"])
        self.create()
        audit = json.loads(self.cli("case","audit","--json"))
        self.assertEqual(audit["rows"]["person-register.csv"],2)
        self.assertFalse(audit["kinship_verified"])
        self.cli("index","refresh","--initialize")
        self.assertIn("P1",self.cli("store","search","One","--literal"))
        self.cli("case","audit")
        report = self.cli("store","backup")
        self.assertIn("person-register.csv", report)
        snap, digest = report.splitlines()[-1].rsplit(" ",1)
        restored = self.home/"recovered"
        self.cli("restore",snap,digest,root=restored)
        target = self.home/"output"
        self.cli("case","export",target,root=restored)
        self.cli("case","export",target,ok=False)
        for p in self.src.rglob("*"):
            if p.is_file() and p.suffix != ".jpg":
                self.assertEqual(p.read_bytes(),(target/p.relative_to(self.src)).read_bytes())
        self.assertFalse((target/"photos/private.jpg").exists())
        self.assertFalse((target/"search-register.csv").exists())

    def test_registered_materials_roundtrip(self):
        files = {"листы/лист 1.jpg":b"synthetic\x00\xff", "листы/лист 2.png":b"second\r\n"}
        expected = [dict(path=key,sha256=sha256(body).hexdigest(),bytes=len(body))
                    for key,body in sorted(files.items())]
        parts = " | ".join(f"{row['path']} [{row['sha256']}]" for row in expected)
        register = self.src/"artifact-register.csv"
        register.write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,local_path,sha256,access_notes\n"
            f"A1,Doc,X,1900,P1;P2,ok,{expected[0]['path']},{expected[0]['sha256']},{parts}\n",
            encoding="utf-8")
        self.create()
        (self.w/"листы").mkdir()
        for key,body in files.items():
            (self.w/key).write_bytes(body)
        (self.w/"листы/extra.jpg").write_bytes(b"unregistered")
        package = self.home/"package"
        args = ("case","export",package,"--with-materials","--registered","--json")
        plan = json.loads(self.cli(*args))
        self.assertFalse(plan["published"] or package.exists())
        self.assertEqual(plan["materials"],expected)
        self.assertEqual(plan["gaps"],[])
        self.assertIn("digest not approved",self.cli(*args,"--approve","0"*64,ok=False))
        self.assertFalse(package.exists())
        published = json.loads(self.cli(*args,"--approve",plan["sha256"],profile=True))
        self.assertTrue(published["published"])
        restored = self.home/"restored"
        inspect = json.loads(self.cli("case","inspect",package,"--with-materials","--json",root=restored))
        self.assertEqual(inspect["materials"],expected)
        result = json.loads(self.cli("case","import",package,inspect["sha256"],"--with-materials","--json",
                                     root=restored,profile=True))
        self.assertTrue(result["published"])
        for folder in (package,restored):
            self.assertFalse((folder/"листы/extra.jpg").exists())
            for key,body in files.items():
                self.assertEqual((folder/key).read_bytes(),body)
        self.assertEqual((restored/"registers/artifact-register.csv").read_bytes(),register.read_bytes())
        self.cli("case","audit","--json",root=restored)
        self.cli("store","verify","--live",root=restored)

    def test_empty_templates_and_extra_columns(self):
        for p in self.src.iterdir():
            p.write_bytes(p.read_bytes().splitlines(keepends=True)[0])
        self.create()
        self.cli("index","refresh","--initialize")
        self.cli("store","verify","--live")

    def test_invalid_inputs(self):
        for name, text in (("person-register.csv","P1,again,A1\n"),
                           ("claims-history.csv","claim_id,seq,text\nC1,1,a\nC1,01,b\n"),
                           ("search-log.csv","S2,0,P9,test,ok,\n"),
                           ("relationship-register.csv","R2,P1,P2,parent-of,C9,A1\n"),
                           ("claims-register.csv","C2,P1,test,hypothesis,low,A9,\n")):
            p = self.src/name
            old = p.read_bytes() if p.exists() else None
            p.write_bytes((old or b"")+text.encode())
            self.cli("case","inspect",self.src,ok=False)
            if old is None:
                p.unlink()
            else:
                p.write_bytes(old)
        self.assertFalse(self.w.exists())

    def test_changed_source_and_links(self):
        pin = self.inspect()
        p = self.src/"person-register.csv"
        p.write_bytes(p.read_bytes()+b"P3,Three,A1\n")
        self.cli("case","import",self.src,pin,ok=False)
        self.assertFalse(self.w.exists())
        p.rename(self.home/"copy")
        if os.name == "nt":
            p.hardlink_to(self.home/"copy")
        else:
            p.symlink_to(self.home/"copy")
        self.cli("case","inspect",self.src,ok=False)

    def test_update_rolls_back(self):
        self.create()
        key = "registers/claims-register.csv"
        p = self.w/key
        old = p.read_bytes()
        rev = self.cli("store","status").split()[1]
        for data in (old.splitlines(keepends=True)[0],old.replace(b"A1",b"A9")):
            p.write_bytes(data)
            self.cli("store","import","--author","tester","--base",rev,
                     "--file",key,sha256(data).hexdigest(),ok=False)
            self.assertEqual(self.cli("store","status").split()[1],rev)
        p.write_bytes(old)
        self.cli("case","audit")

    def test_nested_and_ambiguous_layouts(self):
        nested = self.src/"registers"
        nested.mkdir()
        for name in TABLES:
            (self.src/name).rename(nested/name)
        other = self.src/"claims-register.csv"
        other.write_text(TABLES[other.name])
        self.assertIn("ambiguous", self.cli("case","inspect",self.src,ok=False))
        other.unlink()
        (nested/"search-register.csv").write_text("private")
        report = self.cli("case","inspect",self.src)
        self.assertIn("exclude registers/search-register.csv",report)
        self.create()
        self.assertNotEqual((self.w/"registers/search-register.csv").read_text(),"private")
        self.cli("case","import",self.src,self.inspect(),ok=False)

    def test_missing_and_private_files(self):
        path = self.src/"claims-register.csv"
        if os.name == "nt":
            (self.home/"extra").hardlink_to(path)
            self.cli("case","inspect",self.src,ok=False)
        else:
            path.chmod(0o644)
            self.assertIn("private",self.cli("case","inspect",self.src,ok=False))
        path.unlink()
        self.assertIn("missing",self.cli("case","inspect",self.src,ok=False))

    def test_legacy_and_transaction(self):
        self.cli("init")
        (self.w/"extra.csv").write_text("not tracked")
        report = self.cli("store","backup")
        self.assertIn("Excluded CSV: extra.csv",report)
        self.assertIn("Incomplete upstream case",report)
        self.cli("case","audit",ok=False)
        rev = self.cli("store","status").split()[1]
        args = ["store","import","--base",rev,"--author","tester"]
        for name in TABLES:
            key = "registers/"+name
            data = (self.src/name).read_bytes()
            (self.w/key).write_bytes(data)
            args.extend(["--file",key,sha256(data).hexdigest()])
        self.cli("store","backup",ok=False)
        self.cli(*args)
        self.cli("case","audit")
        self.cli("store","verify","--live")


def load_tests(loader, tests, pattern):
    from test_platforms import extend_windows
    return extend_windows("case", loader, tests, pattern)
