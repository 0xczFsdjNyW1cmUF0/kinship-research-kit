"""Read-only relinking on synthetic migrated and captured files."""
from hashlib import sha256
import json
import shutil
import subprocess
import sys
import unittest

import test_case
import test_identity


class Relink(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli
    create = test_case.Exchange.create
    inspect = test_case.Exchange.inspect

    def start(self,*rows):
        (self.src/"artifact-register.csv").write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,local_path,sha256\n"
            +"".join(f"A{i},Synthetic,Book 25,1900,P1,ok,{name},{digest}\n"
                     for i,(name,digest) in enumerate(rows,1)),encoding="utf-8")
        self.create()

    def relink(self,*args,profile=False):
        return json.loads(self.cli("project","relink","--json",*args,profile=profile))

    def test_component_primary(self):
        a,b = [sha256(body).hexdigest() for body in (b"example",b"fragment")]
        (self.src/"artifact-register.csv").write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,local_path,sha256,source_url_or_path,access_notes\n"
            f"A1,Synthetic,Book 25,1900,P1,ok,a.jpg,{a},a.jpg + b.jpg,a.jpg [{a}] | b.jpg [{b}]\n",
            encoding="utf-8")
        self.create()
        (self.w/"a.jpg").write_bytes(b"example")
        (self.w/"b.jpg").write_bytes(b"fragment")
        row, = self.relink("--registered")["rows"]
        self.assertEqual((row["state"],row["file_review"],row["conflicts"]),("exact","verified_bytes",[]))
        (self.w/"b.jpg").write_bytes(b"different")
        self.assertEqual(self.relink("--registered")["rows"][0]["state"],"conflict")

    def test_evidence_directory_boundary(self):
        (self.src/"artifact-register.csv").write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,source_url_or_path\n"
            "A1,Synthetic,Book,1900,P1,ok,https://example.test/1\n",encoding="utf-8")
        self.create()
        side = self.w/"sibling"
        shutil.copytree(self.src,side/"registers")
        (side/"catalog.txt").write_text("See https://example.test/1 here",encoding="utf-8")
        (side/"other.txt").write_text("See https://example.test/11",encoding="utf-8")
        args = ["project","relink","--recover","--json"]
        self.cli(*args,"--evidence-dir","sibling",ok=False)
        self.cli(*args,"--evidence-group","other","sibling",ok=False)
        result = self.relink("--recover","--evidence-group","sibling/registers","sibling")
        hit, = result["recovery"]["items"][0]["file_candidates"]
        self.assertEqual(hit["file"],"sibling/catalog.txt")
        self.assertEqual(hit["basis"],["cited_url"])

    def check_conflicting_version(self,own):
        digest = sha256(b"other").hexdigest()
        (self.src/"sources").mkdir()
        (self.src/"sources/other.md").write_bytes(b"other")
        if own:
            (self.src/"sources/mine.md").write_bytes(b"mine")
        (self.src/"artifact-register.csv").write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,"
            "local_path,sha256,source_type,summary\n"
            f"A1,Synthetic,Book,1900,P1,ok,missing.txt,{digest},hypothesis,mine.md\n"
            + ("" if own else "A2-B,Synthetic,Book,1900,P1,ok,,,extract,sources/other.md\n"),encoding="utf-8")
        self.create()
        item, = self.relink("--recover","--limit","1")["recovery"]["items"]
        self.assertEqual(item["state"],"conflict")
        self.assertEqual(item["foreign_digest_conflict"],not own)
        self.assertIn("--unassigned",item["restore_preview"])
        args = ["materials","rescue","A1",self.home/"neutral","--json"]
        self.cli(*args,ok=False)
        self.assertIsNone(json.loads(self.cli(*args,"--unassigned"))["artifact_id"])

    def test_rescue_changed_image(self):
        (self.src/"sources").mkdir()
        (self.src/"sources/other.md").write_bytes(b"other")
        self.start(("mine.png",sha256(b"other").hexdigest()))
        (self.w/"mine.png").write_bytes(b"changed")
        args = ["materials","rescue","A1",self.home/"neutral","--json"]
        self.cli(*args,ok=False)
        self.assertTrue(json.loads(self.cli(*args,"--unassigned"))["digest_conflict"])
        self.assertTrue(self.relink("--recover")["recovery"]["items"][0]["digest_conflict"])

    def test_name_conflict(self):
        self.check_conflicting_version(True)

    def test_missing_own_version(self):
        self.check_conflicting_version(False)

    def test_foreign_digest_rescue(self):
        digest = sha256(b"other").hexdigest()
        (self.src/"sources").mkdir()
        (self.src/"sources/mine.md").write_bytes(b"mine")
        (self.src/"sources/other.md").write_bytes(b"other")
        (self.src/"artifact-register.csv").write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,"
            "local_path,sha256,source_type,summary\n"
            f"A1,Synthetic,Book,1900,P1,ok,missing.txt,{digest},hypothesis,mine.md and A2-B\n"
            "A2-B,Synthetic,Book,1900,P1,ok,,,extract,sources/other.md\n",encoding="utf-8")
        self.create()
        result = self.relink("--recover","--limit","1")["recovery"]
        item, = result["items"]
        self.assertEqual(item["interpretation"]["kind"],"hypothesis")
        self.assertIn("explicit_mention",item["related_records"][0]["basis"])
        self.assertTrue(item["foreign_digest_conflict"])
        self.assertEqual(item["decision"],"digest_conflict")
        self.assertEqual(result["page_counts"],{"digest_conflict":1})
        self.assertTrue(item["digest_conflict"])
        self.assertEqual(item["material_state"],"conflicting_bytes")
        self.assertNotIn("stored_rescue_argv",item)
        self.assertEqual(item["restore_preview"].count("--unassigned"),1)
        target = self.home/"copy"
        args = ["materials","rescue","A1",target,"--json"]
        self.cli(*args,ok=False)
        plan = json.loads(self.cli(*args,"--unassigned",profile=True))
        self.assertIsNone(plan["artifact_id"])
        self.assertTrue(plan["foreign_digest_conflict"])
        self.cli(*args,"--approve",plan["review_sha256"],ok=False)
        self.assertFalse(target.exists())
        restored = json.loads(self.cli(*args,"--unassigned","--approve",plan["review_sha256"]))
        self.assertIsNone(restored["artifact_id"])
        self.assertTrue(restored["restored"])
        self.assertEqual((target/restored["output"]).read_bytes(),b"other")

    def test_recovery_brief_session(self):
        digest = sha256(b"missing").hexdigest()
        self.start(("missing.txt",digest),("other.txt",digest))
        (self.w/"note.txt").write_text("Book 25, first reading",encoding="utf-8")
        args = ["--recover","--limit","1"]
        full = self.relink(*args)["recovery"]
        first = full["items"][0]
        brief = self.relink(*args,"--brief",profile=True)
        page = brief["recovery"]
        self.assertEqual(page["register_lines"],{first["decision"]:[first["line"]]})
        self.assertEqual(page["page_counts"],full["page_counts"])
        self.assertEqual(page["next_offset"],1)
        self.assertTrue(page["details_omitted"])
        for value in ("missing.txt","Synthetic",digest,first["artifact_id"]):
            self.assertNotIn(value,json.dumps(brief))
        command = [sys.executable,"-IB","-X","utf8",test_case.CODE/"toolkit.py",
                   "--workspace",self.w,"project","relink","--json",*args,"--session"]
        queries = [dict(lines=[first["line"]]),dict(refresh=True),
                   dict(artifacts=[first["artifact_id"]]),dict(lines=[first["line"]+1])]
        p = subprocess.run(command,input="".join(json.dumps(q)+"\n" for q in queries),
                           capture_output=True,encoding="utf-8",cwd=self.home)
        self.assertNotEqual(p.returncode,0)
        self.assertNotIn("Traceback",p.stderr)
        self.assertNotIn(str(self.w),p.stderr)
        ready,selected,refreshed,by_id,error = map(json.loads,p.stdout.splitlines())
        self.assertEqual(error,dict(schema=1,ready=False,error="check_private_inputs_and_permissions"))
        self.assertGreater(ready["computed"]["citations"],0)
        self.assertGreater(refreshed["reused"]["citations"],0)
        self.assertFalse(refreshed["computed"])
        for reply in (ready,refreshed):
            self.assertTrue(reply["ready"])
            self.assertEqual({k:v for k,v in reply.items()
                              if k not in ("ready","scope","reused","computed")},brief)
        self.assertEqual(selected,by_id)
        self.assertEqual(selected["items"],[first])
        self.assertFalse(selected["coverage_complete"])
        self.assertEqual(selected["next_offset"],1)

    def test_cache_review_and_invalidations(self):
        self.start(("missing.txt",sha256(b"missing").hexdigest()))
        note = self.w/"note.txt"
        note.write_text("Book 25",encoding="utf-8")
        new = self.home/"results.json"
        args = ["--recover","--brief"]
        first = self.relink(*args,"--save-cache",new)
        pin = sha256(new.read_bytes()).hexdigest()
        self.assertEqual(first["recovery"]["derived_cache"]["saved_sha256"],pin)
        use = [*args,"--reuse-cache",new,pin]
        second = self.relink(*use)
        self.assertGreater(second["recovery"]["derived_cache"]["reused"]["citations"],0)
        self.assertEqual(second["recovery"]["register_lines"],first["recovery"]["register_lines"])
        note.write_text("Another reading",encoding="utf-8")
        changed = self.relink(*use)
        self.assertGreater(changed["recovery"]["derived_cache"]["computed"]["citations"],0)
        self.cli("project","relink","--json",*args,"--save-cache",new,ok=False)
        self.cli("project","relink","--json",*args,"--save-cache",self.w/"bad.json",ok=False)
        value = json.loads(new.read_bytes())
        value["entries"] = dict.fromkeys(value["entries"],"[]")
        new.write_text(json.dumps(value),encoding="utf-8")
        self.cli("project","relink","--json",*use,ok=False)
        note.write_text("Book 25",encoding="utf-8")
        self.cli("project","relink","--json",*use[:-1],sha256(new.read_bytes()).hexdigest(),ok=False)

    def test_visual_cache_contract(self):
        import runpy
        media = runpy.run_path(str(test_case.CODE/"tools/link_media.py"))
        scan = runpy.run_path(str(test_case.CODE/"tools/link_discovery.py"))
        good = dict(pairs=[[0,1]],sizes={"0":100,"1":100},decoded=[0,1],low_signal=[],omitted=0)
        scan["validate"](good,2)
        maximum = scan["MAX_IMAGES"]
        many = {str(i):[str(i)] for i in range(maximum+1)}
        last = str(maximum)
        for k in range(3):
            block,n = scan["selection"](many,None,k)
            self.assertEqual(n,3)
            self.assertLessEqual(len(block),maximum)
        second,n = scan["selection"](many,last,1)
        self.assertEqual(n,2)
        self.assertEqual(second,[(last,last),(str(maximum-1),str(maximum-1))])
        with self.assertRaises(ValueError):
            scan["selection"](many,last,n)
        for edit in (dict(decoded=-1),dict(low_signal=3),dict(omitted=-1),
                     dict(pairs=[[0,1],[1,8]]),dict(pairs=[[0,1],[0,1]])):
            with self.assertRaises(ValueError):
                scan["validate"]({**good,**edit},2)
        pair = dict(first_size=[40,40],second_size=[60,60],relation="same_layout",full_score=1)
        self.assertTrue(media["valid_comparison"](pair))
        self.assertFalse(media["valid_comparison"](dict(pair,full_score=0)))

    def test_scan_pages_and_unreadable_focus(self):
        import runpy
        from types import SimpleNamespace
        from unittest.mock import patch
        scan = runpy.run_path(str(test_case.CODE/"tools/link_discovery.py"))
        api = runpy.run_path(str(test_case.CODE/"tools/link_session.py"))
        index = dict(pairs=[[0,1],[0,2]],sizes={str(k):30*1024**2 for k in range(3)},
                     decoded=[0,1,2],low_signal=[2],omitted=0)
        cache = SimpleNamespace(derive=lambda *args:index,visual_sha256=None)
        media = SimpleNamespace(comparison_version=lambda r:"version")
        files = {"a.jpg":"a","b.jpg":"b","c.jpg":"c","d.jpg":"d","e.jpg":"d"}
        with patch.object(scan["sys"],"platform","darwin"),patch.object(
                scan["Path"],"is_file",return_value=True),patch.object(scan["os"],"access",return_value=True):
            def select(offset,focus):
                return scan["select"](None,None,media,files,cache,offset,focus,0)
            first,pairs,duplicates = select(0,None)
            self.assertEqual((len(pairs),first["next_offset"],len(duplicates)),(1,1,1))
            self.assertEqual(select(1,None)[1],[("a.jpg","a","c.jpg","c")])
            self.assertEqual(select(0,"c")[0]["focus_state"],"low_signal")
            self.assertEqual(select(0,"c")[2],[])
            self.assertEqual(select(0,"d")[0]["focus_state"],"skipped")
        report = dict(revision=1,recovery=dict(items=[],visual_scan=first,byte_duplicates=duplicates))
        answer = api["Session"].answer(None,{"visual":0},report)
        self.assertEqual(answer["byte_duplicates"],duplicates)
        self.assertFalse(answer["coverage_complete"])
        with self.assertRaises(ValueError):
            api["Session"].answer(None,{"visual":True},report)

    def test_move_conflict_and_multiple_copies(self):
        digest = sha256(b"example").hexdigest()
        self.start(("originals/page.jpg",digest),("other.jpg",digest),("","bad"),("",digest))
        folder = self.w/"working-copies"
        folder.mkdir()
        (folder/"page.jpg").write_bytes(b"example")
        (self.w/"other.jpg").write_bytes(b"different")
        before = self.cli("case","audit","--json")
        result = self.relink()
        self.assertEqual([x["state"] for x in result["rows"]],
                         ["relocated","conflict","invalid_digest","by_hash"])
        self.assertIn("migration_path",result["rows"][0]["matches"][0]["reasons"])
        self.assertEqual(result["rows"][1]["conflicts"][0]["file"],"other.jpg")
        brief = self.relink("--brief",profile=True)
        self.assertEqual(brief["counts"],result["counts"])
        for value in ("rows","A1","page.jpg","Synthetic",digest):
            self.assertNotIn(value,json.dumps(brief))
        self.assertEqual(before,self.cli("case","audit","--json"))
        (self.w/"other.jpg").write_bytes(b"example")
        (folder/"page.jpg").rename(folder/"page.untracked")
        self.assertEqual(self.relink()["rows"][1]["state"],"exact")
        (self.w/"other.jpg").write_bytes(b"different")
        (folder/"page.untracked").rename(folder/"page.jpg")
        (self.w/"copy.jpg").write_bytes(b"example")
        page = self.relink("--limit","1")
        self.assertEqual(page["counts"]["ambiguous"],0)
        self.assertTrue(page["rows"][0]["multiple_hash_matches"])
        self.assertEqual(len(page["rows"][0]["matches"]),2)
        self.assertEqual(page["next_offset"],1)
        self.assertEqual(self.relink("--offset","1")["rows"][0]["state"],"conflict")

    def test_weak_hints_scope_and_drift(self):
        outside = self.home/"private.jpg"
        outside.write_bytes(b"outside")
        digest = sha256(b"outside").hexdigest()
        self.start(("../private.jpg",digest),("old/leaf.txt",""),("",""))
        shutil.copytree(self.src,self.w/"foreign/registers")
        (self.w/"foreign/private.jpg").write_bytes(b"outside")
        folder = self.w/"imported-documents"
        folder.mkdir()
        (folder/"leaf.txt.data").write_bytes(b"leaf")
        result = self.relink()
        self.assertEqual(result["counts"]["foreign_cases"],1)
        self.assertEqual(result["rows"][0]["state"],"unresolved")
        self.assertEqual(result["rows"][1]["hints"][0]["reasons"],["basename"])
        (self.w/"Book_25.jpg").write_bytes(b"hint")
        result = self.relink()
        self.assertEqual(result["counts"]["hints_only"],3)
        self.assertEqual(result["rows"][2]["hints"][0]["reasons"],["archival_reference"])
        self.assertFalse(result["rows"][2]["matches"])
        self.assertFalse(result["rows"][0]["hints"][0]["hash_matches"])
        self.assertTrue(result["rows"][1]["multiple_hints"])
        self.assertFalse(result["network_authorized"])
        self.cli("project","relink","--json","--limit","0",ok=False)
        (self.w/"drift.md").write_bytes(b"untracked")
        self.cli("project","relink","--json",ok=False)


class Receipt(unittest.TestCase):
    setUp = test_identity.Identity.setUp
    cli = test_identity.Identity.cli
    copy = test_identity.Identity.copy
    dispatch_plan = test_identity.Identity.dispatch_plan
    build = test_identity.Identity.build
    receipt = test_identity.Identity.receipt

    def test_capture_is_checked(self):
        saved = self.receipt()
        report = json.loads(self.cli("project","relink","--json"))
        self.assertGreater(report["counts"]["documents"],0)
        (self.work/saved["file"]).write_bytes(b"%PDF-Edited")
        self.cli("project","relink","--json",rc=1)


class StoredVersions(unittest.TestCase):
    def test_version_origins_and_conflict(self):
        import importlib
        import sqlite3
        from types import SimpleNamespace
        import research as r
        import link_archive

        app = SimpleNamespace(load=lambda name,root: importlib.import_module(name))
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript(r.SCHEMA)
        path = "notes/Дело 1.md"
        old = r.add(db,path,b"old")
        db.execute("insert into baseline values(?,?)",(path,old))
        current = r.add(db,path,b"new")
        r.add(db,"1.md",b"shorter name")
        r.add(db,"other.markdown",b"other")
        r.add(db,"AGENTS.md",b"other")
        r.add(db,"@private.md",b"other",kind="event")
        other = r.sha(b"other")
        rows = {
            "A1":dict(sha256=r.sha(b"old").upper(),extra="см. «ДЕЛО 1.md»."),
            "A2":dict(sha256=other,summary="(notes/Дело 1.md)"),
            "A3":dict(local_path="other.markdown"),
            "A4":dict(extra="prefix-Дело 1.md, other.markdown.bak"),
            "A5":dict(extra="Дело 1.md"),
        }
        items = [dict(artifact_id=key) for key in ("A1","A2","A4","A5")]
        db.execute("pragma query_only=on")
        link_archive.enrich_versions(r,app,db,items,rows)
        a,b,c,d = items
        self.assertEqual({(m["origin"],m.get("version"),m["basis"],m["hash_matches"])
                          for m in a["version_matches"]},
                         {("current",current,"name",False),("history",old,"digest",True),
                          ("markdown-initial.zip",None,"digest",True)})
        self.assertFalse(a["foreign_digest_conflict"])
        self.assertTrue(b["foreign_digest_conflict"])
        hit, = [m for m in b["version_matches"] if m["basis"]=="digest"]
        self.assertEqual(hit["path"],"other.markdown")
        self.assertTrue(hit["named_by_other_artifact"])
        self.assertEqual(c["version_matches"],[])
        self.assertEqual(len(d["version_matches"]),3)
        self.assertTrue(all(m["hash_matches"] is None for m in d["version_matches"]))
        db.execute("pragma query_only=off")
        for i in range(20):
            r.add(db,path,str(i).encode())
        link_archive.enrich_versions(r,app,db,[a],rows)
        self.assertEqual(len(a["version_matches"]),16)
        self.assertTrue(a["incomplete"])
        self.assertEqual(a["version_matches"][0]["basis"],"digest")


class Compound(unittest.TestCase):
    def test_components(self):
        import relink
        hashes = {key:sha256(key.encode()).hexdigest() for key in ["a.jpg","b.jpg","c.jpg"]}
        index = relink.indices(hashes,[])
        def check(value,expected,files):
            row = dict(artifact_id="A",source_url_or_path=value,sha256=hashes["c.jpg"])
            state,info = relink.evaluate(row,hashes,index,True)
            self.assertEqual(state,expected)
            self.assertEqual(info["local_files"],files)
        check("../a.jpg + ../b.jpg","conflict",["a.jpg","b.jpg"])
        check("../a.jpg + ../missing.jpg","ambiguous",["a.jpg","c.jpg"])
        for separator in (";../",";./",";"," + "):
            check("lost.jpg"+separator+"gone.jpg","ambiguous",["c.jpg"])
        check("https://example.invalid/a + ../b.jpg","conflict",["b.jpg"])
        self.assertNotIn("a.jpg",relink.references("../a.jpg (2).jpg"))
        self.assertNotIn("a.jpg",relink.references("../a.jpg (front) / ../b.jpg"))
        self.assertEqual(relink.references("../../secret.jpg"),[None])


class MigrationPins(unittest.TestCase):
    def test_precedence_and_conflicts(self):
        import relink
        a,b = (sha256(x).hexdigest() for x in (b'a',b'b'))
        hashes = {'actual.jpg':a,'copy.jpg':a,'other.jpg':b}
        paths = relink.aliases(hashes)
        def resolve(value,parts=(),pin=a):
            row = dict(local_path="actual.jpg",sha256=pin,source_url_or_path=value)
            return relink.binding(row,paths,hashes,parts,hashes)
        self.assertEqual(resolve("C:/archive/old.jpg")[0],"registered")
        self.assertEqual(resolve("other.jpg")[0],"digest_review")
        self.assertNotEqual(resolve("lost.jpg",pin=b)[0],"registered")
        self.assertEqual(resolve("actual.jpg + other.jpg",[("actual.jpg",a),("other.jpg",b)])[0],"components")
        self.assertEqual(resolve("actual.jpg + lost.jpg")[0],"partial")
        self.assertNotEqual(resolve("actual.jpg + lost.jpg",[("actual.jpg",a),("other.jpg",a)])[0],"components")
        self.assertNotEqual(resolve("lost.jpg",None)[0],"registered")
        self.assertEqual(relink.resolve(dict(source_url_or_path="lost.jpg",sha256=a),paths,hashes),
                         ("by_digest",["actual.jpg","copy.jpg"]))

    def test_hash_reuse_and_remote_references(self):
        import relink
        a,b = (sha256(x).hexdigest() for x in (b'a',b'b'))
        hashes = {"nested/image.png":a,"other.png":b}
        paths = relink.aliases(hashes)
        for value in ("https://example.invalid/x + scans/y.webp","agent-capture: папка/лог.tsv",
                      "agent-capture: см. фото.tif","agent-capture: screen…png"):
            self.assertNotEqual(relink.resolve(dict(source_url_or_path=value),paths,hashes)[0],"external")
        remote = dict(source_url_or_path="https://example.invalid/x (скан: viewer.example.org/doc/23?page=4)")
        self.assertEqual(relink.resolve(remote,paths,hashes)[0],"external")
        for value in ("","https://example.invalid/x"):
            self.assertEqual(relink.resolve(dict(source_url_or_path=value,sha256="0"*64),paths,hashes)[0],"missing")
        row = dict(artifact_id="A",source_url_or_path="../image.png (copy)",sha256=b)
        report = relink.digest_diagnostics([row],hashes)["A"]
        self.assertEqual(report["reason"],"different_file_has_digest")
        self.assertEqual(report["digest_files"],["other.png"])
