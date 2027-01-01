"""Private synthetic workspaces only. Exercise both supported selectors."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CODE = Path(__file__).resolve().parents[1]


class Drift(unittest.TestCase):
    def setUp(self):
        from test_platforms import isolate_skill_home
        isolate_skill_home(self)
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.work = self.home/"Test case"
        self.profile = self.home/"profile.json"
        self.profile.write_text(json.dumps({"workspace": str(self.work)}))
        self.cli("init")

    def cli(self, *args, profile=False, data="", rc=0):
        loc = ["--profile", self.profile] if profile else ["--workspace", self.work]
        p = subprocess.run([sys.executable, "-IB", "-X", "utf8", CODE/"toolkit.py", *loc, *args],
                           cwd=self.home, input=data.encode(), capture_output=True)
        self.assertNotIn(b"Traceback", p.stderr)
        self.assertEqual(p.returncode, rc, (p.stdout, p.stderr))
        self.stderr = p.stderr.decode()
        return p.stdout.decode()

    def report(self, rc=0):
        return json.loads(self.cli("store", "drift", "--json", profile=True, rc=rc))

    def manifest(self, report):
        path = self.home/"reviewed plan.json"
        path.write_bytes(json.dumps(report["manifest"], ensure_ascii=False).encode())
        return ("store", "import", "--author", "tester", "--manifest", path,
                sha256(path.read_bytes()).hexdigest())

    def test_inventory_and_import(self):
        self.assertEqual(self.report()["state"], "clean")
        self.assertIn("unchecked", self.cli("store", "status"))
        for i in range(14):
            (self.work/f"file {i}.md").write_bytes(b"test")
        (self.work/"RESEARCH-PLAN.md").write_bytes("План\r\n".encode("utf-8-sig"))
        report = self.report()
        self.assertEqual(report["counts"]["new"], 14)
        self.assertEqual(report["counts"]["changed"], 1)
        self.assertEqual(len(report["manifest"]["files"]), 15)
        self.cli("store", "verify", "--live", rc=1)
        self.assertIn("total=15", self.stderr)
        self.assertIn("store drift", self.stderr)
        self.assertIn("changes", self.cli("store", "status", "--live", rc=1))
        args = self.manifest(report)
        self.cli(*args)
        self.cli(*args, rc=1)
        self.assertIn("clean", self.cli("store", "status", "--live", profile=True))
        self.cli("store", "verify", "--live")

    def test_adopt_untracked_book_journal_only_after_review(self):
        path=self.work/"registers/book-coverage.csv"
        raw=b"reference,notes\r\nR,unreviewed\r\n"
        path.write_bytes(raw)
        self.cli("store","verify","--live",rc=1)
        plan=self.report()
        self.assertEqual(plan["counts"]["new"],1)
        args=self.manifest(plan)
        path.write_bytes(raw+b"R2,changed\r\n")
        self.cli(*args,rc=1)
        self.assertEqual(self.report()["revision"],plan["revision"])
        self.cli(*self.manifest(self.report()))
        self.cli("store","verify","--live")
        self.assertEqual(path.read_bytes(),raw+b"R2,changed\r\n")

    def test_import_damaged_index(self):
        from contextlib import closing
        import sqlite3
        self.cli("index","refresh","--initialize")
        path = self.work/".local-index/catalog.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.execute("delete from entry_seal")
            db.commit()
        damaged = path.read_bytes()
        (self.work/"new.md").write_bytes(b"synthetic")
        args = self.manifest(self.report())
        preview = json.loads(self.cli(*args,"--preview"))
        self.assertFalse(preview["written"])
        self.assertIn("imported",self.cli(*args,profile=True,rc=2))
        error = self.stderr
        status = self.report()
        self.assertEqual(status["state"],"clean")
        self.assertGreater(status["revision"],preview["revision"])
        self.assertIn("written=true revision="+str(status["revision"]),error)
        self.assertIn("index_verified=false next_action=check_index",error)
        self.assertEqual(path.read_bytes(),damaged)

    def test_manifest_rejections(self):
        for name in ("a.md", "b.md"):
            (self.work/name).write_bytes(b"candidate")
        report = self.report()
        args = self.manifest(report)
        args[-2].write_bytes(args[-2].read_bytes()+b" ")
        self.cli(*args, rc=1)
        args = self.manifest(report)
        (self.work/"b.md").write_bytes(b"replacement")
        self.cli(*args, rc=1)
        self.assertEqual(self.report()["revision"], report["revision"])
        (self.work/"b.md").write_bytes(b"candidate")
        original = self.work
        self.work = self.home/"second"
        self.cli("init")
        for name in ("a.md", "b.md"):
            (self.work/name).write_bytes(b"candidate")
        self.cli(*args, rc=1)
        self.assertIn("workspace", self.stderr)
        self.work = original
        rows = report["manifest"]["files"]
        rows.append(rows[0])
        self.cli(*self.manifest(report), rc=1)
        rows.pop()
        rows[0]["path"] = "../outside.md"
        self.cli(*self.manifest(report), rc=1)
        self.assertEqual(self.report()["revision"], report["revision"])

    def test_stale_and_raw(self):
        self.cli("store","record","--author","agent",data=(CODE/"examples/card.json").read_text())
        key = "CHECKPOINT-DETAILS.md"
        (self.work/key).write_bytes(b"## sample\nUNTRUSTED")
        self.cli("store", "context", "sample", rc=1)
        self.assertIn(key, self.stderr)
        self.assertIn("store drift", self.stderr)
        text = self.cli("store", "context", "sample", "--no-handoff")
        self.assertIn("INCOMPLETE", text)
        self.assertIn("sample-1", text)
        self.assertNotIn("UNTRUSTED", text)
        for cmd, term in (("read",key), ("search","UNTRUSTED"), ("locate",key)):
            output = self.cli("store",cmd,term)
            self.assertIn("stored",output+self.stderr)
            self.assertIn("changed" if cmd != "search" else "unchecked",output+self.stderr)
        self.assertEqual(self.cli("store","read",key,"--raw"), "")
        (self.work/key).unlink()
        partial = self.cli("store","context","sample","--no-handoff")
        self.assertIn("INCOMPLETE",partial)
        self.assertIn("sample-1",partial)
        self.cli("store","context","sample",rc=1)
        self.assertIn("store drift",self.stderr)
        report = self.report()
        self.assertEqual(report["counts"]["missing"],1)
        self.assertIsNone(report["manifest"])

    def test_reference_and_redaction(self):
        card = json.loads((CODE/"examples/card.json").read_text())
        card["source"] = "https://example.invalid/hidden"
        self.cli("store","record","--author","agent",data=json.dumps(card),rc=1)
        self.assertIn("source",self.stderr)
        self.assertIn("unsafe_content",self.stderr)
        self.assertNotIn("hidden",self.stderr)
        card["source"] = "legacy free text"
        self.cli("store","record","--author","agent",data=json.dumps(card))
        def ref(kind, key, *opts, rc=0):
            return json.loads(self.cli("store","reference",kind,key,*opts,rc=rc))["state"]
        self.assertEqual(ref("card","@sample-1"),"card")
        self.assertEqual(ref("archive","Collection 1"),"unverified")
        self.assertEqual(ref("document","missing.md",rc=1),"missing")
        key="RESEARCH-PLAN.md"
        version=self.cli("store","read",key).split()[1]
        (self.work/key).write_bytes(b"revision")
        self.cli(*self.manifest(self.report()))
        self.assertEqual(ref("document",key),"current")
        self.assertEqual(ref("document",key,"--version",version),"historical")

    def test_unsafe(self):
        directory = self.work/"private"
        directory.mkdir(mode=0o700)
        (directory/"hidden.md").write_bytes(b"hidden")
        file = self.work/"unsafe.md"
        file.write_bytes(b"unsafe")
        self.expose(directory)
        self.expose(file)
        report = self.report(rc=2)
        self.assertEqual(report["state"],"incomplete")
        self.assertEqual(report["counts"]["unsafe"],2)
        self.assertNotIn("hidden",json.dumps(report))
        self.assertIsNone(report["manifest"])
        self.assertFalse(any("sha256" in row for row in report["entries"]))

    def test_strict_status(self):
        (self.work/"new.md").write_bytes(b"test")
        self.cli("store","status","--live","--live",rc=1)
        self.cli("store","status","--liv",rc=2)

    def test_only_approved_files(self):
        for name in ("А Б.md","second.md"):
            (self.work/name).write_bytes(b"test")
        report = self.report()
        plan = report["manifest"]
        plan["files"] = [row for row in plan["files"] if row["path"] != "second.md"]
        args = self.manifest(report)
        self.cli(*args,profile=True)
        self.assertEqual(self.report()["counts"]["new"],1)
        self.assertEqual(self.cli("store","read",plan["files"][0]["path"],"--raw"),"test")
        self.cli("store","read","second.md",rc=1)
        self.assertIn("store locate",self.stderr)
        self.cli(*args,rc=1)
        self.assertIn("revision conflict",self.stderr)

    def test_links_and_replacements(self):
        file = self.work/"a.md"
        file.write_bytes(b"test")
        plan = self.manifest(self.report())
        file.rename(self.home/"outside.md")
        file.hardlink_to(self.home/"outside.md")
        self.cli(*plan,rc=1)
        report = self.report(rc=2)
        self.assertEqual(report["counts"]["unsafe"],1)
        self.assertIsNone(report["manifest"])

    def test_obstructed_paths(self):
        nested = self.work/"notes.md"
        nested.mkdir(mode=0o700)
        (nested/"child.md").write_bytes(b"nested")
        self.cli(*self.manifest(self.report()))
        nested.rename(self.home/"old notes")
        nested.write_bytes(b"obstruction")
        (self.work/"registers").rename(self.home/"saved")
        (self.work/"registers").write_bytes(b"obstruction")
        doc = self.work/"WORKLOG.md"
        doc.rename(self.home/"previous")
        doc.mkdir(mode=0o700)
        (doc/"child.md").write_bytes(b"obstructed")
        report = self.report(rc=2)
        self.assertEqual(report["counts"]["missing"],0)
        self.assertEqual(report["entries"],[dict(path=k,state="unsafe")
                         for k in ("WORKLOG.md","notes.md","registers")])
        self.assertEqual(report["counts"]["unsafe"],3)

    @unittest.skipIf(os.name=="nt","POSIX links")
    def test_broken_symlink(self):
        (self.work/"registers").rename(self.home/"saved")
        (self.work/"registers").symlink_to(self.home/"absent")
        report = self.report(rc=2)
        self.assertEqual(report["entries"],[dict(path="registers",state="unsafe")])

    def test_unreadable(self):
        from unittest.mock import patch
        import runpy
        store = runpy.run_path(str(CODE/"tools/research.py"), init_globals={"WORKSPACE":self.work})
        (self.work/"new.md").write_bytes(b"demo")
        scan = {"files":set(),"issues":{},"directories":{}}
        store["boundary"]["workspace"](self.work,scan)
        read = store["read"]
        def deny(key, exact=False, **options):
            if key=="new.md":
                raise PermissionError
            return read(key,exact,**options)
        db = store["connect"](store["DB"])
        self.addCleanup(db.close)
        with patch.dict(store["drift"].__globals__,read=deny):
            report=store["drift"](db,scan)
        self.assertEqual(report["entries"],[dict(path="new.md",state="unreadable")])
        self.assertIsNone(report["manifest"])

    def test_numeric_version_bounds_and_card_id(self):
        for args in (("read","WORKLOG.md"),("reference","document","WORKLOG.md")):
            self.cli("store",*args,"--version",str(2**63),rc=2)
        card = json.loads((CODE/"examples/card.json").read_text())
        card["id"]="sample."
        self.cli("store","record","--author","agent",data=json.dumps(card))
        self.assertIn("sample.",self.cli("store","read","@sample."))
        self.assertIn("sample.",self.cli("store","locate","sample"))

    @staticmethod
    def expose(item):
        if os.name == "nt":
            import win32security as sec
            flags = sec.DACL_SECURITY_INFORMATION
            sd = sec.GetFileSecurity(str(item),flags)
            acl = sd.GetSecurityDescriptorDacl()
            acl.AddAccessAllowedAce(sec.ACL_REVISION,0x80,sec.ConvertStringSidToSid("S-1-1-0"))
            sd.SetSecurityDescriptorDacl(1,acl,0)
            sec.SetFileSecurity(str(item),flags,sd)
        else:
            item.chmod(0o755 if item.is_dir() else 0o644)

    def test_private_manifest(self):
        (self.work/"one.md").write_bytes(b"draft")
        args = self.manifest(self.report())
        local = self.work/"review.json"
        local.write_bytes(args[-2].read_bytes())
        alias = self.work.with_name(self.work.name.swapcase())/local.name
        for path in (local, alias):
            if path.exists():
                self.cli(*args[:-2],path,args[-1],rc=1)
                self.assertIn("outside",self.stderr)
        self.expose(args[-2])
        self.cli(*args,rc=1)
        self.assertIn("private",self.stderr)
        self.assertEqual(self.report()["counts"]["new"],1)

    def test_linked_directory(self):
        target = self.home/"external"
        target.mkdir(mode=0o700)
        (target/"hidden.md").write_bytes(b"hidden")
        link = self.work/"link"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target),str(link))
        else:
            link.symlink_to(target,target_is_directory=True)
        report = self.report(rc=2)
        self.assertEqual(report["entries"],[dict(path="link",state="unsafe")])

    def test_scan_detects_late_addition(self):
        import runpy
        store = runpy.run_path(str(CODE/"tools/research.py"), init_globals={"WORKSPACE":self.work})
        scan = {"files":set(),"issues":{},"directories":{}}
        store["boundary"]["workspace"](self.work,scan)
        (self.work/"late.md").write_bytes(b"late")
        db = store["connect"](store["DB"])
        self.addCleanup(db.close)
        with self.assertRaisesRegex(ValueError,"directory changed"):
            store["drift"](db,scan)

    def test_context_budget(self):
        text = "## sample\n" + ('Пётр "Тестов" 🗂\n' * 24)
        (self.work/"CHECKPOINT-DETAILS.md").write_text(text, encoding="utf-8")
        self.cli(*self.manifest(self.report()))
        cmd = ("store","context","sample")
        full = self.cli(*cmd).replace("\r\n","\n")
        args = (*cmd,"--max-bytes","512")
        parts = []
        cursor = None
        seen = set()
        while True:
            page = self.cli(*args,*(["--cursor",cursor] if cursor else []),profile=True)
            self.assertLessEqual(len(page.encode()),512)
            parsed = json.loads(page)
            parts.append(parsed["content"])
            cursor = parsed["next_cursor"]
            self.assertEqual(parsed["incomplete"],cursor is not None)
            if not cursor:
                break
            self.assertNotIn(cursor,seen)
            seen.add(cursor)
        self.assertTrue(seen)
        self.assertEqual("".join(parts),full)
        changed = next(iter(seen)).split(":")[0] + ":1"
        self.assertEqual(self.cli(*args,"--cursor",changed,rc=1),"")
        self.cli(*cmd,"--max-bytes","12",rc=2)
        self.cli(*cmd,"--cursor","bad",rc=2)
        other = self.cli("store","context","other","--max-bytes","512",
                         "--cursor",next(iter(seen)),rc=1)
        self.assertEqual(other,"")

    def test_lookup_routes(self):
        (self.work/"test.md").write_text("Alpha Beta\nBeta\n",encoding="utf-8")
        self.cli(*self.manifest(self.report()))
        result=json.loads(self.cli("lookup","Alpha","Beta",profile=True))
        self.assertEqual([x["hits"] for x in result["pages"]],[[0],[0,1]])
        self.assertEqual(self.cli("lookup","Alpha","--literal"),
                         self.cli("store","search","Alpha","--brief","--json","--literal"))
        events=self.cli("lookup","--follow",data='{"term":"Beta"}\n{"term":"Alpha"}\n')
        self.assertEqual([len(json.loads(s)["hits"]) for s in events.splitlines()],[2,1])
        self.assertEqual(self.cli("lookup","--follow",data='{"term":"Alpha","brief":false}\n',rc=1),"")
        for args in ([],["bad","--follow"],["--claim","C1","--literal"],["--event","I1","BIRT"],
                     ["--catalog","file","hash","test"],["--person","P1","name"]):
            self.cli("lookup",*args,rc=2)

    def test_compact_search_pages(self):
        key="Проверка.md"
        text="".join("Ю"*250+" Пётр и Мария "+chr(0x202e)+"я"*240+
                     (" Анна" if i%4==0 else "")+"\n" for i in range(1,21))
        (self.work/key).write_text(text,encoding="utf-8")
        self.cli(*self.manifest(self.report()))
        args=["store","search","Пётр","--also","Мария","--brief","--json","--limit","20"]
        raw=self.cli(*args,"--reply-bytes","1024")
        self.assertLessEqual(len(raw.encode()),1024)
        one=json.loads(raw)
        self.assertTrue(one["incomplete"])
        self.assertTrue(one["excerpts_only"])
        self.assertEqual(len(one["documents"]),1)
        self.assertEqual(one["documents"][0]["key"],key)
        self.assertEqual(one["pages"][0]["hits"],one["pages"][1]["hits"])
        self.assertTrue(one["hits"])
        self.assertNotIn(chr(0x202e),raw)
        self.assertIn("Пётр",one["hits"][0]["excerpt"])
        self.assertTrue(one["hits"][0]["clipped"])
        self.assertEqual(one["pages"][0]["next_offset"],len(one["hits"]))
        raw=self.cli(*args,"--reply-bytes","1024","--locators",profile=True)
        loc=json.loads(raw)
        self.assertLessEqual(len(raw.encode()),1024)
        self.assertTrue(loc["locators_only"])
        self.assertNotIn("excerpts_only",loc)
        self.assertEqual(loc["documents"],one["documents"])
        self.assertEqual(loc["pages"][0]["hits"],loc["pages"][1]["hits"])
        self.assertGreater(len(loc["hits"]),len(one["hits"]))
        self.assertTrue(all(set(hit)=={"doc","line"} for hit in loc["hits"]))
        self.assertEqual(loc["incomplete"],any(p["next_offset"] is not None for p in loc["pages"]))
        request=dict(term="Пётр",also=["Мария"],limit=2,locators=True,reply_bytes=1024)
        follow=json.loads(self.cli("lookup","--follow",data=json.dumps(request)+"\n"))
        self.assertEqual(follow["scope"],"verified memory snapshot")
        self.assertEqual(follow["documents"],loc["documents"])
        self.assertEqual(follow["hits"],loc["hits"][:2])
        self.assertTrue(all(page["next_offset"]==2 for page in follow["pages"]))
        for locations in (False,True):
            offsets={"Пётр":0,"Анна":0}
            actual={term:[] for term in offsets}
            while offsets:
                terms=list(offsets)
                offset=offsets[terms[0]]
                terms=[term for term in terms if offsets[term]==offset]
                request=dict(term=terms[0],brief=True,offset=offset,
                             limit=8,reply_bytes=2048,locators=locations)
                if len(terms)>1:
                    request["also"]=terms[1:]
                response=self.cli("store","search-session",profile=True,data=json.dumps(request)+"\n")
                self.assertLessEqual(len(response.encode()),2048)
                result=json.loads(response)
                self.assertEqual(result["incomplete"],any(p["next_offset"] is not None for p in result["pages"]))
                for term,page in zip(terms,result["pages"],strict=True):
                    for i in page["hits"]:
                        hit=result["hits"][i]
                        self.assertEqual(result["documents"][hit["doc"]],one["documents"][0])
                        self.assertEqual("excerpt" in hit,not locations)
                        actual[term].append(hit["line"])
                    if page["next_offset"] is None:
                        del offsets[term]
                    else:
                        self.assertGreater(page["next_offset"],offset)
                        offsets[term]=page["next_offset"]
            self.assertEqual(actual,{"Пётр":list(range(1,21)),"Анна":list(range(4,21,4))})
        self.assertEqual(self.cli(*args,"--reply-bytes","128",rc=2),"")
        for fields in [dict(brief=1),dict(locators=True),dict(brief=True,locators=1),
                       dict(reply_bytes=1024),dict(brief=True,reply_bytes=True),
                       dict(brief=True,reply_bytes=None),dict(brief=True,reply_bytes=1023)]:
            data=json.dumps(dict(term="x",**fields))+"\n"
            self.assertEqual(self.cli("store","search-session",data=data,rc=1),"")

    def test_batch_literal_matches_single_and_ignores_old_versions(self):
        key="test.md"
        (self.work/key).write_bytes("Пётр old".encode())
        self.cli(*self.manifest(self.report()))
        (self.work/key).write_bytes("петр\r\n\nПЕТР и Елена\nПётр Елена\nß".encode())
        self.cli(*self.manifest(self.report()))
        terms=["пётр","елена","old","SS","пётр"]
        for offset in (0,1,2):
            args=["--path",key,"--literal","--json","--limit","1","--offset",str(offset)]
            expected=[json.loads(self.cli("store","search",t,*args)) for t in terms]
            req=dict(term=terms[0],also=terms[1:],literal=True,path=key,offset=offset,limit=1)
            session=json.loads(self.cli("store","search-session",data=json.dumps(req)+"\n"))
            for actual,one in zip(session["pages"],expected,strict=True):
                for k,v in actual.items():
                    self.assertEqual(v,one[k])
            self.assertFalse(session["pages"][2]["rows"])

    def test_search_json_keeps_unicode_and_escapes_controls(self):
        value="Проверка"+chr(0x202e)+" \x7f "
        (self.work/"тест.md").write_text(value+"\n",encoding="utf-8")
        self.cli(*self.manifest(self.report()))
        for raw in (self.cli("store","search","Проверка","--json"),
                    self.cli("store","search-session",data=json.dumps(dict(term="Проверка"))+"\n")):
            self.assertIn("Проверка",raw)
            self.assertNotIn(chr(0x202e),raw)
            self.assertNotIn(chr(127),raw)
            self.assertEqual(json.loads(raw)["rows"][0]["text"],value)

    def test_session_change_invalidates_mixed_requests(self):
        for change in ("profile","policy","revision","archive"):
            with self.subTest(change=change):
                cmd = [sys.executable,"-IB","-X","utf8",CODE/"toolkit.py",
                       "--profile",self.profile,"lookup","--session"]
                with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) as proc:
                    try:
                        self.assertTrue(json.loads(proc.stdout.readline())["ready"])
                        if change=="revision":
                            (self.work/"new.md").write_bytes(b"changed")
                            self.cli(*self.manifest(self.report()))
                        elif change=="archive":
                            archive = self.work/".research-archive"/"markdown-initial.zip"
                            raw = bytearray(archive.read_bytes())
                            raw[10] ^= 1
                            archive.write_bytes(raw)
                        elif change=="profile":
                            original = self.profile.read_bytes()
                            self.profile.write_text("{}")
                        else:
                            (self.work/"AGENTS.md").write_bytes(b"updated policy")
                        out,err = proc.communicate(b'{"person":"P1"}\n')
                        self.assertNotIn(b"Traceback",err)
                        self.assertEqual(proc.returncode,1)
                        self.assertFalse(json.loads(out)["ready"])
                        if change=="profile":
                            self.profile.write_bytes(original)
                        if change=="policy":
                            (self.work/"AGENTS.md").unlink()
                    finally:
                        if proc.poll() is None:
                            proc.kill()

    def test_verified_search_session(self):
        key="file.md"
        (self.work/key).write_bytes("Пётр\nПётр\nМария\n".encode())
        self.cli(*self.manifest(self.report()))
        queries=[dict(term="Пётр",limit=1),dict(term="Пётр",offset=1),dict(term="Мария"),
                 dict(term="absent"),dict(term="петр",literal=True),dict(term="Мария",unordered=True)]
        data="".join(json.dumps(q)+"\n" for q in queries)
        results=self.cli("store","search-session",profile=True,data=data)
        self.assertEqual(results, self.cli("store", "search-session", "--max-scratch-mib", "0", data=data))
        self.assertEqual(self.cli("store", "search-session", "--max-scratch-mib", "-1", data=data, rc=2), "")
        pages=list(map(json.loads,results.splitlines()))
        self.assertEqual(len(pages),len(queries))
        self.assertEqual(len({p["revision"] for p in pages}),1)
        self.assertEqual([len(p["rows"]) for p in pages],[1,1,1,0,2,1])
        self.assertEqual(pages[0]["next_offset"],1)
        self.assertEqual(pages[1]["rows"][0]["line"],2)
        self.assertTrue(all(p["scope"]=="verified memory snapshot" for p in pages))
        self.assertEqual(self.cli("store","search-session",data='{"term":"a","term":"b"}\n',rc=1),"")
        self.assertEqual(self.cli("store","search-session",data='{"term":"x","limit":true}\n',rc=1),"")
        self.assertEqual(self.cli("store","search-session",data='{"term":"x","action":"record"}\n',rc=1),"")

    def test_session_prepared_batch(self):
        (self.work/"file.md").write_text("one\ntwo\none\n", encoding="utf-8")
        self.cli(*self.manifest(self.report()))
        expected = json.loads(self.cli("store","search","one","--also","two",
                                       "--also","one","--json","--limit","1"))
        data = '{"term":"one","also":["two","one"],"limit":1}\n{"term":"two","limit":1}\n'
        ready, batch, single = map(json.loads, self.cli(
            "store","search-session","--ready",profile=True,data=data).splitlines())
        self.assertEqual(ready, dict(schema=1, ready=True, revision=expected["revision"],
                                     scope="verified memory snapshot"))
        self.assertEqual(batch["pages"], expected["pages"])
        self.assertEqual(batch["revision"], ready["revision"])
        self.assertEqual(batch["scope"], ready["scope"])
        self.assertEqual(single["rows"], batch["pages"][1]["rows"])
        self.assertEqual(self.cli("store","search-session",data=data).splitlines()[0],
                         json.dumps(batch))

    def test_session_rejects_repacked_zip(self):
        # Even a change outside the logical manifest must invalidate the byte pin.
        archive = self.work / ".research-archive" / "markdown-initial.zip"
        original = archive.read_bytes()
        stamp = archive.stat()
        for options in ([], ["--max-scratch-mib", "0"]):
            archive.write_bytes(original)
            cmd = [sys.executable, "-IB", "-X", "utf8", CODE/"toolkit.py",
                   "--profile", self.profile, "store", "search-session", *options]
            with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) as proc:
                try:
                    request = b'{"term":"test"}\n'
                    proc.stdin.write(request)
                    proc.stdin.flush()
                    self.assertEqual(json.loads(proc.stdout.readline())["schema"], 1)
                    # Change the last-modified time inside a local file header only.
                    changed = bytearray(original)
                    changed[10] ^= 1
                    archive.write_bytes(changed)
                    os.utime(archive, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                    output, err = proc.communicate(request)
                    self.assertNotIn(b"Traceback", err)
                    self.assertEqual(output, b"")
                    self.assertEqual(proc.returncode, 1)
                finally:
                    if proc.poll() is None:
                        proc.kill()

    def test_session_archive_limit_and_bad_baseline(self):
        import runpy
        import zipfile
        kit = runpy.run_path(str(CODE/"toolkit.py"))
        r = kit["load"]("research", self.work)
        size = r.ZIP.stat().st_size
        baseline = (self.work/".toolkit-v1").read_bytes()
        self.assertEqual(kit["verified_archive"](r, size - 1), (baseline, None))
        self.assertEqual(kit["verified_archive"](r, size),
                         (baseline, sha256(r.ZIP.read_bytes()).digest()))
        with zipfile.ZipFile(r.ZIP, "w") as archive:
            archive.writestr("WORKLOG.md", b"changed")
        self.assertEqual(self.cli("store", "search-session",
                                  data='{"term":"test"}\n', rc=1), "")
        self.assertIn("baseline changed", self.stderr)

    def test_session_archive_pin_binds_database_and_bytes(self):
        import runpy
        kit = runpy.run_path(str(CODE/"toolkit.py"))
        r = kit["load"]("research", self.work)
        pin = kit["verified_archive"](r)
        with r.archive_reader() as z:
            baseline = {k:sha256(z.read(k)).hexdigest() for k in z.namelist()}
        r.check_search_archive(baseline, pin)
        with self.assertRaisesRegex(ValueError, "baseline mismatch"):
            r.check_search_archive({**baseline, "other.md":"0"*64}, pin)
        raw = bytearray(r.ZIP.read_bytes())
        raw[10] ^= 1
        r.ZIP.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "archive changed"):
            r.check_search_archive(baseline, pin)

    def test_session_and_search_reject_repack_during_setup(self):
        import contextlib, io, runpy
        from unittest.mock import patch
        main = runpy.run_path(str(CODE/"toolkit.py"))["main"]
        original = main.__globals__["verified_archive"]
        def repack(r):
            verified = original(r)
            data = bytearray(r.ZIP.read_bytes())
            data[10] ^= 1
            r.ZIP.write_bytes(data)
            return verified
        for args in (["search","test","--json"], ["search-session","--ready"]):
            argv = ["toolkit.py", "--workspace", str(self.work), "store", *args]
            out = io.StringIO()
            with patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), \
                    patch.dict(main.__globals__, verified_archive=repack), \
                    self.assertRaisesRegex(ValueError, "archive changed"):
                main()
            self.assertEqual(out.getvalue(), "")

    def test_session_resource_failure_is_private(self):
        # Exercise the actual CLI error boundary without exhausting host memory.
        import runpy, sqlite3
        supported = sqlite3.threadsafety and runpy.run_path(
            str(CODE/"tools/research.py"))["shared_memory_supported"]()
        code = """
import runpy, sys, sqlite3
from unittest.mock import patch
memory = sys.argv.pop(1) == 'memory'
sys.argv.pop(0)
connect = sqlite3.connect
def limited(name, *args, **kwargs):
    if name == ':memory:':
        raise MemoryError('private detail')
    return connect(name, *args, **kwargs)
if memory:
    sys.argv.extend(['--max-scratch-mib', '0'])
with (patch('sqlite3.connect', limited) if memory else
      patch('concurrent.futures.ThreadPoolExecutor.submit', side_effect=RuntimeError('private detail'))):
    runpy.run_path(sys.argv[0], run_name='__main__')
"""
        for failure in (("memory", "thread") if supported else ("memory",)):
            cmd = [sys.executable, "-IB", "-X", "utf8", "-c", code, failure,
                   CODE/"toolkit.py", "--profile", self.profile, "store", "search-session"]
            proc = subprocess.run(cmd, input=b'{"term":"test"}\n', capture_output=True)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stdout, b"")
            expected = b"insufficient memory" if failure == "memory" else b"verification worker unavailable"
            self.assertEqual(proc.stderr.strip(), b"STOP: " + expected)


def load_tests(loader, tests, pattern):
    from test_platforms import extend_windows
    return extend_windows("drift", loader, tests, pattern)
