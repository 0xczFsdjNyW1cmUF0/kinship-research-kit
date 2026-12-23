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
