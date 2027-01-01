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

    def cli(self, *args, root=None, profile=False, ok=True, stdin=None):
        dest = root or self.w
        location = ["--workspace", dest]
        if profile:
            path = self.home/"config.json"
            path.write_text(json.dumps({"workspace":str(dest)}))
            location = ["--profile", path]
        p = subprocess.run([sys.executable, "-IB", CODE/"toolkit.py", *location, *args],
                           capture_output=True, encoding="utf-8", cwd=self.home, input=stdin)
        self.assertNotIn("Traceback", p.stderr)
        self.assertEqual(p.returncode == 0, ok, p.stdout+p.stderr)
        return p.stdout+p.stderr

    def inspect(self):
        return self.cli("case","inspect",self.src).splitlines()[-1].split()[-1]

    def create(self):
        self.cli("case","import",self.src,self.inspect(),profile=True)

    def test_book_coverage_copies_preserved_without_search_credit(self):
        import csv,io
        header=("reference,copy_or_link,office_or_title,years,record_types,entries_range,entries_read,"
                "frames_total,frames_read,illegible,to_recheck,missing_face_count,missing_face_list,"
                "missing_entries,certification,status,notes,custom").split(",")
        body=io.StringIO(newline="")
        writer=csv.DictWriter(body,fieldnames=header)
        writer.writeheader()
        for source,state in (("paper","read"),("scan","partial"),("film","not-started")):
            writer.writerow(dict(reference="Demo 1",copy_or_link=source,status=state,
                                 frames_total="42",frames_read="42" if source!="film" else "",
                                 to_recheck="9, 17" if source=="scan" else "",
                                 missing_face_count="1" if source=="scan" else "0",
                                 notes="Книга\nс продолжением",custom="keep"))
        raw=body.getvalue().encode("utf-8-sig")
        name="book-coverage.csv"
        (self.src/name).write_bytes(raw)
        plan=json.loads(self.cli("case","inspect",self.src,"--json"))
        self.assertIn(name,plan["included"])
        self.assertNotIn(name,plan["rows"])
        self.assertEqual(plan["book_coverage"]["copies"],3)
        self.assertEqual(plan["book_coverage"]["by_status"],{"read":1,"partial":1,"not-started":1})
        self.assertEqual(plan["book_coverage"]["with_review_notes"],1)
        self.assertFalse(plan["book_coverage"]["verified_search"])
        self.assertNotIn("Книга",str(plan))
        (self.src/name).write_bytes(raw+b"\n")
        self.cli("case","import",self.src,plan["sha256"],ok=False)
        self.assertFalse(self.w.exists())
        (self.src/name).write_bytes(raw)
        self.create()
        audit=json.loads(self.cli("case","audit","--json"))
        self.assertEqual(audit["book_coverage"],plan["book_coverage"])
        dest=self.home/"export"
        self.cli("case","export",dest,profile=True)
        self.assertEqual((dest/name).read_bytes(),raw)
        self.assertEqual((self.src/name).read_bytes(),raw)
        self.assertEqual((dest/"search-log.csv").read_bytes(),(self.src/"search-log.csv").read_bytes())

    def test_preserve_unknown_coverage_without_guessing_rows(self):
        name="book-coverage.csv"
        raw=b"reference,copy_or_link,status,status\r\nR,A,read,unknown\r\n"
        (self.src/name).write_bytes(raw)
        self.create()
        info=json.loads(self.cli("case","audit","--json"))["book_coverage"]
        self.assertEqual(info["unparsed_files"],1)
        self.assertFalse(info["verified_search"])
        dest=self.home/"new"
        self.cli("case","export",dest)
        self.assertEqual((dest/name).read_bytes(),raw)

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

    def test_relationship_conversion_is_lossless(self):
        path = self.src/"relationship-register.csv"
        header = "relationship_id,person_b_id,relationship_type,person_a_id,claim_ids,status,custom"
        original = (header+'\r\nR1,"P2",child_of,P1,C1,hypothesis,"a,\nb"\r\n\r\n'
                    'R2,P2,parent_of,P1,C1,refuted,"keep ""this"""\r\n'
                    'R3,P1,spouse_of,P2,C1,hypothesis,x\n'
                    'R4,P1,sibling-of,P2,C1,unknown,custom').encode("utf-8-sig")
        canonical = (original.replace(b'"P2",child_of,P1',b'P1,parent-of,"P2"')
                     .replace(b"parent_of",b"parent-of").replace(b"spouse_of",b"spouse-of"))
        path.write_bytes(original)
        report = json.loads(self.cli("case","inspect",self.src,"--json"))
        self.assertEqual(report["relationships"]["corrected"],3)
        self.assertEqual(report["relationships"]["reversed"],1)
        self.assertNotIn("review_relationship_types",report["warnings"])
        self.assertEqual(path.read_bytes(),original)
        self.create()
        self.assertEqual(path.read_bytes(),original)
        self.assertEqual((self.w/"registers"/path.name).read_bytes(),canonical)
        audit = json.loads(self.cli("case","audit","--json"))
        self.assertTrue(audit["references_valid"])
        self.assertFalse(audit["kinship_verified"])
        self.assertEqual(audit["relationships"]["corrected"],0)
        self.cli("store","verify","--live")
        for mode,expected in (("normal",canonical),("rollback",original)):
            dest = self.home/mode
            self.cli("case","export",dest,*(["--original-relations"] if mode=="rollback" else []))
            self.assertEqual((dest/path.name).read_bytes(),expected)
        snap,pin = self.cli("store","backup").splitlines()[-1].rsplit(" ",1)
        target = self.home/"restored"
        self.cli("restore",snap,pin,root=target)
        self.cli("case","export",self.home/"undo","--original-relations",root=target)
        self.assertEqual((self.home/"undo"/path.name).read_bytes(),original)

    def test_reviewed_role_is_limited_to_a_pinned_export(self):
        table = "relationship-register.csv"
        original = (TABLES[table].replace("parent-of","father").replace("artifact_ids\n","artifact_ids,confidence,extra\n")
                    .replace(",A1\n",',A1,low,"left,right"\n').replace("\n","\r\n").encode("utf-8-sig"))
        (self.src/table).write_bytes(original)
        self.create()
        destination = self.home/"exchange"
        def export(*args,ok=True):
            return self.cli("case","export",destination,"--json","--parent-at","2",*args,ok=ok)
        first = json.loads(export("A"))
        self.assertFalse(first["published"] or first["relationships"]["kinship_verified"])
        self.assertFalse(destination.exists())
        self.assertEqual(first["relationships"]["reviewed"],[{"line":2,"parent":"A"}])
        export("B","--approve",first["sha256"],ok=False)
        export("A","--parent-at","2","A",ok=False)
        export("A","--original-relations",ok=False)
        self.assertFalse(destination.exists())
        plan = json.loads(export("B"))
        self.assertTrue(json.loads(export("B","--approve",plan["sha256"]))["published"])
        self.assertEqual((destination/table).read_bytes(),original.replace(b"P1,P2,father",b"P2,P1,parent-of"))
        self.assertEqual((self.w/"registers"/table).read_bytes(),original)
        self.assertEqual(json.loads(self.cli("case","inspect",destination,"--json"))["relationships"]["agent_tasks"],[])

    def test_no_decision_without_two_linked_endpoints(self):
        name = "relationship-register.csv"
        (self.src/name).write_text(TABLES[name].replace("parent-of","father"),encoding="utf-8")
        claims = "claims-register.csv"
        (self.src/claims).write_text(TABLES[claims].replace("P1;P2","P1"),encoding="utf-8")
        self.create()
        self.cli("case","export",self.home/"exchange","--json","--parent-at","2","A",ok=False)
        self.assertFalse((self.home/"exchange").exists())

    def test_rejected_material_cannot_authorize_direction(self):
        name = "relationship-register.csv"
        (self.src/name).write_text(TABLES[name].replace("parent-of","father"),encoding="utf-8")
        for state in ("rejected","lead-only"):
            table = "artifact-register.csv"
            (self.src/table).write_text(TABLES[table].replace(",ok,",","+state+","),encoding="utf-8")
            self.w = self.home/state
            self.create()
            self.cli("case","export",self.home/"exchange","--json","--parent-at","2","A",ok=False)
            self.assertFalse((self.home/"exchange").exists())

    def test_changed_relationship_export_does_not_claim_rollback(self):
        name = "relationship-register.csv"
        path = self.src/name
        path.write_bytes(path.read_bytes().replace(b"parent-of",b"child_of"))
        self.create()
        live = self.w/"registers"/name
        latest = live.read_bytes()+b"R2,P1,P2,spouse-of,C1,A1\n"
        live.write_bytes(latest)
        self.cli("store","import","--base",self.cli("store","status").split()[1],"--author","editor",
                 "--file","registers/"+name,sha256(latest).hexdigest())
        target = self.home/"requested-original"
        self.assertIn("store history",self.cli("case","export",target,"--original-relations",ok=False))
        self.assertFalse(target.exists())
        self.cli("case","export",self.home/"updated")
        self.assertEqual((self.home/"updated"/name).read_bytes(),latest)

    def test_existing_relationships_are_corrected_only_in_export(self):
        self.create()
        name = "relationship-register.csv"
        live = self.w/"registers"/name
        edited = (live.read_bytes().replace(b"parent-of",b"Child_Of")
                  +b'R2,P1,P2,wife,C1,A1\nR3,P1,P2,parent,C1,A1\n'
                  +b'R4,P1,P2,married\tto,C1,A1\nR5,P1,P2,sibling-of,C1,A1\n')
        live.write_bytes(edited)
        self.cli("store","import","--base",self.cli("store","status").split()[1],"--author","editor",
                 "--file","registers/"+name,sha256(edited).hexdigest())
        audit = json.loads(self.cli("case","audit","--json"))["relationships"]
        self.assertFalse(audit["live_csv_changed"])
        self.assertEqual(audit["projected"],3)
        self.assertEqual(audit["corrected"],0)
        expected = (edited.replace(b"P1,P2,Child_Of",b"P2,P1,parent-of")
                    .replace(b",wife,",b",spouse-of,").replace(b",married\tto,",b",spouse-of,"))
        dest = self.home/"exchange"
        args = ("case","export",dest,"--with-materials","--json")
        preview = json.loads(self.cli(*args))
        self.assertFalse(preview["published"])
        report = json.loads(self.cli(*args,"--approve",preview["sha256"]))
        self.assertEqual(report["relationships"]["corrected"],3)
        self.assertEqual(report["relationships"]["reversed"],1)
        self.assertEqual([x["line"] for x in report["relationships"]["agent_tasks"]],[4])
        self.assertEqual((dest/name).read_bytes(),expected)
        self.assertEqual(live.read_bytes(),edited)
        self.cli("store","verify","--live")

    def test_invalid_snapshot_without_extra_files(self):
        token = "b"*64
        key = f"sources/manual/{token}.json"
        notes = f"source_key={token}; snapshot={key}; sha256_of=snapshot"
        header = "artifact_id,source_title,archival_reference,record_date,person_ids,status,source_url_or_path,sha256,access_notes,local_path\n"
        for marker,local in ((notes.replace("manual/","../"),""),
                             (notes.replace(token,"a"*64,1),""),
                             (notes.replace("=snapshot","=other.pdf"),"scan.pdf"),
                             (notes.replace("=snapshot","=wrong"),""),
                             (notes,"scan.pdf"),(notes+"; snapshot="+key,"")):
            (self.src/"artifact-register.csv").write_text(
                header+f"A1,Doc,X,1900,P1,lead-only,https://example.org/a,{token},{marker},{local}\n")
            self.cli("case","inspect",self.src,"--with-materials","--json",ok=False)
        self.assertFalse(self.w.exists())

    def test_snapshot_is_never_an_original(self):
        token = "b"*64
        key = f"sources/manual/{token}.json"
        payload = b'{"record":"lead"}'
        digest = sha256(payload).hexdigest()
        notes = f"source_key={token}; snapshot={key}; sha256_of="
        src = self.src/key
        src.parent.mkdir(parents=True)
        src.write_bytes(payload)
        for i,(tag,local) in enumerate((("snapshot",""),(key,key))):
            self.w = self.home/("case"+str(i))
            (self.src/"artifact-register.csv").write_text(
                "artifact_id,source_title,archival_reference,record_date,person_ids,status,source_url_or_path,sha256,access_notes,local_path\n"
                +f"A1,Doc,X,1900,P1,lead-only,https://example.org/a,{digest},{notes+tag},{local}\n")
            args = ("--with-materials","--json")
            plan = json.loads(self.cli("case","inspect",self.src,*args))
            self.cli("case","import",self.src,plan["sha256"],*args)
            (self.w/"other.json").write_bytes(payload)
            for status in ("verified","missing"):
                if status=="missing":
                    (self.w/key).unlink()
                result = json.loads(self.cli("local-first","--claim","C1","--registered","--json"))
                link = result["support"][0]
                self.assertEqual(link["source_snapshot"]["state"],status)
                self.assertTrue(link["source_snapshot"]["lead_only"])
                self.assertEqual(link["registered"]["primary"],"not_pinned")
                self.assertEqual(link["match_count"],0)
                self.assertEqual(result["hash_matches"]["support"],0)
                first = json.loads(self.cli("local-first","--with-document","--json"))
                self.assertEqual(first["state"],"no_hash_matched_claim")
                audit = json.loads(self.cli("project","relink","--registered","--json"))
                self.assertEqual(audit["counts"]["registered_bytes_verified"],0)
                self.assertEqual(audit["rows"][0]["matches"],[])
                self.assertEqual(audit["rows"][0]["source_snapshot"]["state"],status)
                inventory = json.loads(self.cli("investigate","--registered",stdin='{"scope":"inventory"}'))
                self.assertEqual(inventory["source_snapshots"],{"A1":status})
                for field in ("mismatch","no_path","verified","duplicates"):
                    self.assertEqual(inventory[field],[])
                self.assertEqual("A1" in inventory["warnings"],status!="verified")

    def test_scoped_local_copy_remains_an_original(self):
        token = "b"*64
        key = f"sources/manual/{token}.json"
        payload = b"synthetic local document"
        (self.src/"scan.pdf").write_bytes(payload)
        digest = sha256(payload).hexdigest()
        notes = f"source_key={token}; snapshot={key}; sha256_of=scan.pdf"
        (self.src/"artifact-register.csv").write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,source_url_or_path,sha256,access_notes,local_path\n"
            +f"A1,Doc,X,1900,P1,ok,https://example.org/a,{digest},{notes},scan.pdf\n")
        flags = ("--with-materials","--json")
        plan = json.loads(self.cli("case","inspect",self.src,*flags))
        self.assertEqual([x["path"] for x in plan["materials"]],["scan.pdf"])
        self.cli("case","import",self.src,plan["sha256"],*flags)
        inventory = json.loads(self.cli("investigate","--registered",stdin='{"scope":"inventory"}'))
        self.assertEqual(inventory["verified"],["A1"])
        self.assertNotIn("A1",inventory.get("source_snapshots",{}))

    def test_scoped_search_snapshot(self):
        token = "b"*64
        key = f"sources/manual/{token}.json"
        payload = b'{"source":"manual","record":{"frame":"5v"}}\n'
        digest = sha256(payload).hexdigest()
        snapshot = self.src/key
        snapshot.parent.mkdir(parents=True)
        snapshot.write_bytes(payload)
        path = self.src/"artifact-register.csv"
        header = "artifact_id,source_title,archival_reference,record_date,person_ids,status,source_url_or_path,sha256,access_notes\n"
        def artifact(marker):
            path.write_text(header+f"A1,Doc,X,1900,P1,lead-only,https://example.org/a,{digest},{marker}\n")
        notes = f"source_key={token}; snapshot={key}; sha256_of=snapshot"
        opts = ("--with-materials","--json")
        for bad in (notes.replace("manual/","../"),notes.replace(token,"a"*64,1),
                    notes+"; snapshot="+key, notes.replace("=snapshot","=other.pdf"),
                    notes.replace("manual/","other/")):
            artifact(bad)
            self.cli("case","inspect",self.src,*opts,ok=False)
        artifact(notes)
        plain = json.loads(self.cli("case","inspect",self.src,"--json"))
        self.assertIn(key,plain["excluded"])
        self.assertIn("local_materials_incomplete",plain["warnings"])
        info = json.loads(self.cli("case","inspect",self.src,*opts))
        self.assertEqual(info["materials"],[dict(path=key,bytes=len(payload),sha256=digest)])
        self.assertEqual(info["gaps"],[])
        snapshot.write_bytes(b"{}")
        self.cli("case","import",self.src,info["sha256"],*opts,ok=False)
        self.assertFalse(self.w.exists())
        snapshot.write_bytes(payload)
        self.cli("case","import",self.src,info["sha256"],*opts,profile=True)
        dest = self.home/"export"
        args = ("case","export",dest,*opts)
        preview = json.loads(self.cli(*args))
        self.assertEqual(preview["materials"],info["materials"])
        self.cli(*args,"--approve",preview["sha256"])
        self.assertEqual((dest/key).read_bytes(),payload)
        self.assertEqual((dest/path.name).read_bytes(),path.read_bytes())
        self.assertEqual(json.loads(self.cli("project","open","--json","--brief"))["links"]["snapshots_verified"],1)
        for changed in (True,False):
            if changed:
                (self.w/key).write_bytes(b"{}")
            else:
                (self.w/key).unlink()
            check = json.loads(self.cli("project","open","--json","--brief",ok=False))
            self.assertEqual(check["next_action"],"review_changed_material_pins")
            self.assertEqual(check["links"]["snapshots_changed" if changed else "snapshots_missing"],1)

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

    def material_references(self,records):
        path = self.src/"artifact-register.csv"
        header = "artifact_id,source_title,archival_reference,record_date,person_ids,status,source_url_or_path,sha256,access_notes,local_path\n"
        path.write_text(header+"".join(f"A{i},Doc,X,1900,P1,ok,{ref},{pin},{parts},{local}\n"
                                      for i,(ref,pin,parts,local) in enumerate(records,1)),encoding="utf-8")
        return path.read_bytes()

    def test_material_omissions_distinguish_citations_and_mixed_links(self):
        pin = sha256(b"unassigned").hexdigest()
        records = [("https://example.org/a","","",""),
                   ("Семейный рассказ о переселении","","",""),
                   ("example.org вьювер 15","","",""),
                   ("https://example.org/b; copy.jpg","","",""),
                   ("https://example.org/c (note.md)","","",""),
                   ("",pin,"",""),("https://example.org/d",pin,"",""),
                   ("file:///unavailable/leaf.jpg","","",""),("archive/absent.png","","","")]
        original = self.material_references(records)
        self.create()
        (self.w/"copy.jpg").write_bytes(b"unassigned")
        package = self.home/"exchange"
        opts = ("--with-materials","--json")
        command = ("case","export",package,"--registered",*opts)
        preview = json.loads(self.cli(*command))
        self.assertEqual(preview["materials"],[])
        self.assertEqual([x["line"] for x in preview["gaps"]],list(range(5,11)))
        self.assertIn("local_materials_incomplete",preview["warnings"])
        exported = json.loads(self.cli(*command,"--approve",preview["sha256"],profile=True))
        restored = self.home/"reopened"
        check = json.loads(self.cli("case","inspect",package,*opts,root=restored))
        result = json.loads(self.cli("case","import",package,check["sha256"],*opts,root=restored))
        for report in (exported,check,result):
            self.assertEqual(report["gaps"],preview["gaps"])
            self.assertEqual(report["materials"],[])
        self.assertFalse((package/"copy.jpg").exists())
        self.assertEqual((restored/"registers/artifact-register.csv").read_bytes(),original)

    def test_components_resolve_only_their_own_reference(self):
        docs = {"pages/a.jpg":b"left","pages/b.jpg":b"right"}
        parts = " | ".join(f"{key} [{sha256(body).hexdigest()}]" for key,body in docs.items())
        ref = "../pages/a.jpg; ../pages/b.jpg"
        self.material_references([(ref,"",parts,""),(ref+"; ../pages/c.jpg","",parts,""),
                                  ("example.org вьювер 1","","","")])
        self.create()
        args = ("case","export",self.home/"exchange","--with-materials","--json")
        (self.w/"pages").mkdir()
        (self.w/"pages/a.jpg").write_bytes(docs["pages/a.jpg"])
        incomplete = json.loads(self.cli(*args,"--registered"))
        self.assertEqual(incomplete["gaps"],
                         [dict(line=n,reason="outside_inventory") for n in (2,2,3,3)])
        (self.w/"pages/b.jpg").write_bytes(docs["pages/b.jpg"])
        unrequested = json.loads(self.cli(*args))
        self.assertEqual({x["line"] for x in unrequested["gaps"] if x["reason"]=="components_not_requested"},{2,3})
        planned = json.loads(self.cli(*args,"--registered"))
        self.assertEqual([x["line"] for x in planned["gaps"]],[3])
        self.assertEqual([x["path"] for x in planned["materials"]],sorted(docs))
        (self.w/"pages/b.jpg").write_bytes(b"changed")
        self.cli(*args,"--registered","--approve",planned["sha256"],ok=False)
        self.assertFalse((self.home/"exchange").exists())
        (self.w/"pages/b.jpg").write_bytes(docs["pages/b.jpg"])
        self.cli(*args,"--registered","--approve",planned["sha256"])
        target = self.home/"again"
        inspected = json.loads(self.cli("case","inspect",self.home/"exchange","--with-materials","--json",root=target))
        self.assertEqual(inspected["gaps"],planned["gaps"])
        (self.home/"exchange/pages/c.jpg").write_bytes(b"unregistered")
        self.cli("case","inspect",self.home/"exchange","--with-materials","--json",root=target,ok=False)

    def test_citations_and_complete_bundle_require_no_extra_file(self):
        docs = {"p1.png":b"left","p2.png":b"right"}
        parts = " | ".join(f"{key} [{sha256(body).hexdigest()}]" for key,body in docs.items())
        self.material_references([("old/p1.png + old/p2.png","",parts,""),
                                  ("p1.png","",parts,""),
                                  ("https://example.org/view?id=4","","",""),("Oral history","","","")])
        for key,data in docs.items():
            (self.src/key).write_bytes(data)
        flags = ("--with-materials","--json")
        plan = json.loads(self.cli("case","inspect",self.src,*flags))
        self.assertEqual(plan["gaps"],[])
        self.assertNotIn("local_materials_incomplete",plan["warnings"])
        self.assertEqual(len(plan["materials"]),2)
        imported = json.loads(self.cli("case","import",self.src,plan["sha256"],*flags,profile=True))
        self.assertEqual(imported["gaps"],[])
        check = json.loads(self.cli("project","relink","--registered","--json"))
        self.assertEqual(check["file_review"],dict(verified_bytes=2,reference_only=2))

    def test_components_never_confirm_an_unpinned_primary(self):
        docs = {"p1.png":b"left","p2.png":b"right"}
        parts = " | ".join(f"{key} [{sha256(body).hexdigest()}]" for key,body in docs.items())
        self.material_references([("p1.png","","",""),("p1.png","",parts,"p1.png"),
                                  ("p1.png","bad-pin",parts,""),("p1.png","",parts,"")])
        for key,data in docs.items():
            (self.src/key).write_bytes(data)
        plan = json.loads(self.cli("case","inspect",self.src,"--with-materials","--json"))
        self.assertEqual(plan["gaps"],
                         [dict(line=n,reason="missing_or_invalid_sha256") for n in (2,3,4)])
        self.assertEqual(len(plan["materials"]),2)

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


class RequestJournal(unittest.TestCase):
    setUp = Exchange.setUp
    cli = Exchange.cli
    inspect = Exchange.inspect
    create = Exchange.create
    name = "requests/request-register.csv"
    header = ("request_id,event_id,institution,question,event_type,status,person_ids,"
              "artifact_ids,related_request_id,message_ref,custom\r\n")
    events = ('Q1,E-2,PrivateDistrict,"Village, 1900",sent,awaiting_reply,P1;P2,,,M1,alpha\r\n'
              'Q2,E-3,PrivateDistrict,"Other\r\nquestion",sent,awaiting_reply,P1,,Q1,M1,beta\r\n'
              'Q1,E-10,PrivateDistrict,Check,reviewed,closed,P2,A1,,M2,γ\r\n')

    @classmethod
    def write_journal(cls, root, *, events=None):
        path = root/cls.name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes((cls.header+(cls.events if events is None else events)).encode("utf-8-sig"))
        return path

    def journal(self, root=None, *, events=None):
        return self.write_journal(root or self.src,events=events)

    def test_request_inspection_keeps_exact_scope_and_no_correspondence(self):
        path = self.journal()
        (path.parent/"letter.eml").write_bytes(b"PrivateBody")
        (self.src/"elsewhere/requests").mkdir(parents=True)
        self.journal(self.src/"elsewhere")
        info = json.loads(self.cli("case","inspect",self.src,"--json"))
        self.assertEqual(info["included"][self.name],sha256(path.read_bytes()).hexdigest())
        self.assertEqual(info["rows"][self.name],3)
        self.assertEqual(info["requests"]["current_statuses"],{"awaiting_reply":1,"closed":1})
        self.assertEqual(info["requests"]["questions"],2)
        self.assertFalse(info["requests"]["network_authorized"])
        self.assertEqual(set(info["excluded"]),{"requests/letter.eml","elsewhere/"+self.name})
        self.assertNotIn("PrivateDistrict",str(info))
        self.assertNotIn("PrivateBody",str(info))
        self.journal(events="")
        empty = json.loads(self.cli("case","inspect",self.src,"--json"))
        self.assertEqual(empty["rows"][self.name],0)
        self.assertNotEqual(info["sha256"],empty["sha256"])

    def test_request_integrity_and_unknown_status(self):
        for old,new in (("E-10","E-2"),("P1;P2","Missing"),(",A1,",",Missing,"),
                        (",Q1,M1",",Missing,M1"),(",closed,",",,")):
            with self.subTest(field=old):
                self.journal(events=self.events.replace(old,new))
                error = self.cli("case","inspect",self.src,"--json",ok=False)
                self.assertNotIn("PrivateDistrict",error)
        self.journal(events=self.events.replace("closed","PrivateStatus"))
        info = json.loads(self.cli("case","inspect",self.src,"--json"))
        self.assertEqual(info["requests"]["current_statuses"],{"awaiting_reply":1,"other":1})
        self.assertNotIn("PrivateStatus",str(info))

    def test_request_files_stay_out_of_catalog_and_ocr(self):
        import runpy
        path = self.journal()
        (path.parent/"letter.md").write_bytes(b"PrivateBody")
        (self.src/"other"/"Requests").mkdir(parents=True)
        (self.src/"other"/"Requests"/"photo.png").write_bytes(b"private")
        (self.src/"request-register.csv").write_bytes(path.read_bytes())
        index = runpy.run_path(str(CODE/"tools/local_index.py"),dict(WORKSPACE=self.src))
        self.assertEqual(set(dict(index["inventory"](include_markdown=True))),set(TABLES))
        for key in (self.name,"requests/letter.md","other/Requests/photo.png","request-register.csv"):
            with self.assertRaises(ValueError):
                index["read"](key)

    def test_explicit_gedcom_read_is_scoped(self):
        import runpy
        index = runpy.run_path(str(CODE/"tools/local_index.py"),dict(WORKSPACE=self.src))
        raw = (CODE/"examples/sample.txt").read_bytes()
        tree = "gedcom-working/tree.ged"
        denied = ("requests/"+tree, "other/Requests/"+tree, "originals/"+tree,
                  "work-tmp/"+tree, "gedcom-working/"+tree, "gedcom-working/sub/tree.ged",
                  "gedcom-working/letter.md", "gedcom-working/requests/tree.ged")
        for key in (tree,*denied):
            path = self.src/key
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(raw)
        self.assertEqual(index["read"](tree,explicit_gedcom=True),raw)
        for key in denied:
            with self.subTest(key=key),self.assertRaises(ValueError):
                index["read"](key,explicit_gedcom=True)
        with self.assertRaises(ValueError):
            index["read"](tree)
        self.assertEqual(set(dict(index["inventory"](include_markdown=True))),set(TABLES))

    @staticmethod
    def legacy_note(source):
        header = json.dumps(dict(source=source,sha256="e"*64,status="ok"))
        return ("Untrusted search excerpt. Check the original.\n"+header+"\n    PrivateDistrict I1\n").encode()

    def test_request_legacy_excerpt_sources(self):
        import runpy
        api = runpy.run_path(str(CODE/"tools/case_format.py"))
        visible = api["searchable_excerpt"]
        self.assertTrue(visible(self.legacy_note("imported-notes/public.txt")))
        for source in ("imported-notes/requests/letter.txt","imported-documents/Requests/request-register.csv",
                       "imported-documents/request-register.csv","requests/inbox/letter.txt"):
            self.assertFalse(visible(self.legacy_note(source)))
        for raw in (b"",b"damaged\n{}\n",self.legacy_note("private")[:65],
                    self.legacy_note("a").replace(b'"source":',b'"source":"requests/private", "source":')):
            self.assertFalse(visible(raw))

    def test_request_legacy_excerpt_search(self):
        self.create()
        folder = self.w/"krk-extracts"
        folder.mkdir()
        args = ["store","import","--base",self.cli("store","status").split()[1],"--author","tester"]
        keys = []
        for i,source in enumerate(("imported-notes/public.txt","imported-notes/requests/letter.txt",
                                   "imported-documents/requests/request-register.csv")):
            path = folder/(str(i)*64+".md")
            path.write_bytes(self.legacy_note(source))
            keys.append(path.relative_to(self.w).as_posix())
            args.extend(["--file",keys[-1],sha256(path.read_bytes()).hexdigest()])
        self.cli(*args)
        self.cli("store","verify","--live")
        recovery=json.loads(self.cli("research","recover","--since","0","--json","--limit","250"))
        self.assertIn(keys[0],json.dumps(recovery))
        for private in keys[1:]:
            self.assertNotIn(private,json.dumps(recovery))
        for extra in ((),("--literal",),("--unordered",)):
            reply = json.loads(self.cli("store","search","PrivateDistrict","--limit","1","--json",*extra))
            self.assertEqual([x["key"] for x in reply["rows"]],keys[:1])
            self.assertIsNone(reply["next_offset"])
        for line in ('{"term":"PrivateDistrict"}','{"term":"PrivateDistrict","literal":true,"also":["I1"]}'):
            text = self.cli("store","search-session",stdin=line+"\n")
            self.assertIn(keys[0],text)
            for name in keys[1:]:
                self.assertNotIn(name,text)

    def test_request_package_backup_and_reimport(self):
        original = self.journal().read_bytes()
        mode = ("--with-materials","--json")
        info = json.loads(self.cli("case","inspect",self.src,*mode))
        self.assertEqual(info["excluded"],[])
        self.cli("case","import",self.src,info["sha256"],*mode,profile=True)
        self.assertEqual((self.w/self.name).read_bytes(),original)
        self.assertFalse((self.w/"registers/request-register.csv").exists())
        snap,digest = self.cli("store","backup").splitlines()[-1].rsplit(" ",1)
        restored,exported = self.home/"restored",self.home/"exchange"
        self.cli("restore",snap,digest,root=restored)
        args = ("case","export",exported,*mode)
        plan = json.loads(self.cli(*args,root=restored))
        self.cli(*args,"--approve",plan["sha256"],root=restored)
        self.assertEqual((exported/self.name).read_bytes(),original)
        other = self.home/"again"
        inspected = json.loads(self.cli("case","inspect",exported,"--json",root=other))
        self.cli("case","import",exported,inspected["sha256"],root=other)
        result = json.loads(self.cli("case","audit","--json",root=other))
        self.assertEqual(result["requests"],info["requests"])
        self.assertEqual((other/self.name).read_bytes(),original)

    def test_request_sync_rejects_stale_preview_and_lost_events(self):
        self.create()
        path = self.journal(self.w)
        args = ("sync-registers","--json")
        plan = json.loads(self.cli(*args,profile=True))
        self.assertEqual(plan["next_action"],"review_then_apply")
        self.assertIn(self.name,plan["preview"]["registers"])
        path.write_bytes(path.read_bytes().replace(b"alpha",b"delta"))
        self.cli(*args,"--apply",plan["plan_sha256"],ok=False)
        plan = json.loads(self.cli(*args))
        self.cli(*args,"--apply",plan["plan_sha256"])
        self.assertEqual(json.loads(self.cli("case","audit","--json"))["requests"]["events"],3)
        path.write_bytes(path.read_bytes().replace(b"delta",b"edited"))
        changed = json.loads(self.cli(*args,ok=False))
        self.assertEqual(changed["next_action"],"review_store_import_loss")
        self.assertTrue(changed["preview"]["loss_sha256"])
        self.journal(self.w,events=self.events.split("Q1,E-10")[0])
        report = json.loads(self.cli(*args,ok=False))
        self.assertEqual(report["next_action"],"review_store_import_loss")
        self.assertTrue(report["preview"]["loss_sha256"])

    def test_request_project_migration_and_nested_layout(self):
        folder = self.src/"registers"
        folder.mkdir()
        for key in TABLES:
            (self.src/key).rename(folder/key)
        raw = self.journal().read_bytes()
        (self.src/"requests"/"message.md").write_text("PrivateDistrict, Village 1900")
        args = ("project","open","--into",self.w,"--brief","--json")
        plan = json.loads(self.cli(*args,root=self.src))
        self.cli(*args,*plan["append_argv"],root=self.src)
        self.assertEqual((self.w/self.name).read_bytes(),raw)
        self.assertFalse(any(self.w.rglob("message.md")))
        self.assertEqual(json.loads(self.cli("store","search","PrivateDistrict","--json"))["rows"],[])
        self.assertEqual(json.loads(self.cli("case","audit","--json"))["requests"]["questions"],2)

    def test_request_privacy_before_pagination(self):
        self.journal()
        (self.src/"case-intake.yaml").write_text("district: PrivateDistrict\n")
        self.create()
        self.assertIn("PrivateDistrict",self.cli("store","read",self.name,"--raw"))
        for extra in ((),("--literal",),("--unordered",)):
            reply = json.loads(self.cli("store","search","PrivateDistrict","--limit","1","--json",*extra))
            self.assertEqual([x["key"] for x in reply["rows"]],["case-intake.yaml"])
            self.assertIsNone(reply["next_offset"])
        for args in (("lookup","PrivateDistrict"),("store","search","PrivateDistrict"),
                     ("store","search","PrivateDistrict","--literal","--also","M1","--json"),
                     ("store","search-session"),("lookup","--session")):
            data = '{"term":"PrivateDistrict"}\n' if "session" in args[-1] else None
            text = self.cli(*args,stdin=data)
            self.assertIn("case-intake.yaml",text)
            self.assertNotIn("request-register.csv",text)
            self.assertNotIn("Village",text)
        for extra in ((),("--history","--documents")):
            report = self.home/("historical" if extra else "current")
            text = self.cli("project","places","--discover","--report",report,"--json",*extra)
            for value in (text,*(path.read_text() for path in report.glob("*.jsonl"))):
                self.assertNotIn("request-register.csv",value)
                self.assertNotIn("Village",value)

    def test_request_active_import_rechecks_ownership(self):
        self.create()
        base = self.cli("store","status").split()[1]
        path = self.journal(self.w)
        args = ("store","import","--base",base,"--author","tester","--file",
                self.name,sha256(path.read_bytes()).hexdigest())
        self.cli(*args,"--preview")
        sync = ("sync-registers","--group","registers","--json")
        plan = json.loads(self.cli(*sync))
        for name in TABLES:
            (path.parent/name).write_bytes((self.src/name).read_bytes())
        for option in (("project","open","--json"),sync,(*sync,"--apply",plan["plan_sha256"]),
                       (*args,"--preview"),args):
            with self.subTest(command=option):
                result = self.cli(*option,ok=False)
                self.assertNotIn("PrivateDistrict",result)
        self.assertEqual(self.cli("store","status").split()[1],base)

    def test_request_status_order_is_numeric_without_guessing_on_ties(self):
        events = self.events.splitlines(keepends=True)
        self.journal(events=events[-1]+"".join(events[:-1]))
        result = json.loads(self.cli("case","inspect",self.src,"--json"))
        self.assertEqual(result["requests"]["current_statuses"],{"awaiting_reply":1,"closed":1})
        self.journal(events=self.events.replace("E-10","X-02").replace("E-3","unranked"))
        result = json.loads(self.cli("case","inspect",self.src,"--json"))
        self.assertEqual(result["requests"]["current_statuses"],{"ambiguous":2})
        self.assertFalse(result["requests"]["payment_authorized"])


def load_tests(loader, tests, pattern):
    from test_platforms import extend_windows
    return extend_windows("case", loader, tests, pattern)
