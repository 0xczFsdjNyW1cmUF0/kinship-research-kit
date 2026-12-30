"""Synthetic, independent shifts. Never open a user's project or contact a service."""
from contextlib import redirect_stdout
from types import SimpleNamespace
import io
import runpy
import sys
import hashlib
import json
import os
import shutil
import unittest
from unittest.mock import patch

import test_case
import test_search_once


class ShiftCase(unittest.TestCase):
    cli = test_search_once.SearchOnce.cli
    copy = test_search_once.SearchOnce.copy
    report = test_search_once.SearchOnce.report
    manifest = test_search_once.SearchOnce.manifest

    def setUp(self):
        name = "person-register.csv"
        with patch.dict(test_case.TABLES, {name:test_case.TABLES[name]+"P3,Three,A1\n"}):
            test_search_once.SearchOnce.setUp(self)
        fields = "people resource locator query variants period range".split()
        self.plan = {k:self.event[k] for k in fields}

    def interleave(self,hook,args,data=None):
        app=SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        r=app.load("research",self.work)
        flow=app.load("project_flow",self.work)
        hook(app,r)
        buf=io.TextIOWrapper(io.BytesIO(json.dumps(data).encode()))
        with patch.object(sys,"stdin",buf),redirect_stdout(io.StringIO()) as out,buf:
            code=flow.main("research",[*args,"--json"],r,app,lambda:None)
        self.assertEqual(code,2,out.getvalue())
        return json.loads(out.getvalue())

    def call(self,*args,body=None,rc=0,profile=False):
        return json.loads(self.cli(*args,"--json",data=json.dumps(body) if body is not None else "",
                                   rc=rc,profile=profile))


class Preparation(ShiftCase):
    def test_bad_request_precedes_archive_but_valid_request_never_bypasses_it(self):
        archive=self.work/".research-archive"/"markdown-initial.zip"
        archive.write_bytes(b"corrupt")
        args=["research","prepare","--claim","C1","--plan-stdin"]
        result=self.call(*args,body=dict(self.plan,people=["P3"]),rc=2)
        self.assertEqual(result["reason"],"subject_mismatch")
        self.assertNotIn("review_sha256",self.cli(*args,"--json",data=json.dumps(self.plan),rc=1))

    def test_current_revision_after_mid_preparation_change(self):
        path=self.work/"registers/claims-register.csv"
        with path.open("ab") as stream:
            stream.write(b"C2,P1,new,hypothesis,low,A1,\n")
        self.cli(*self.manifest(self.report()))
        for i,extra in enumerate(([],["--also","C2","--brief"])):
            def hook(app,r):
                load=app.load
                def before_local(name,root):
                    if name=="local_first":
                        (self.work/f"late-{i}.md").write_text("late")
                        self.cli(*self.manifest(self.report()))
                    return load(name,root)
                app.load=before_local
            result=self.interleave(hook,["prepare","--claim","C1",*extra])
            self.assertEqual(result["error"],"revision_changed")
            self.assertEqual(result["revision"],self.report()["revision"])

    def test_scoped_reasons_before_archive_and_documents(self):
        # An unrelated unreadable input must not mask a bad question.
        bad = self.work/"private-scratch.tsv"
        bad.write_bytes(b"not evidence")
        if os.name=="posix":
            bad.chmod(0o644)
        for claim,people,reason in (("C1",["P1","P3"],"subject_mismatch"),
                                    ("C1",["P999"],"unknown_person"),
                                    ("private-claim",["P1"],"unknown_claim")):
            plan = dict(self.plan,people=people)
            task = dict(id="second",claim=claim,plan=plan)
            first = dict(id="first",claim="C1",plan=self.plan)
            packet = dict(reader="reader",registered=False,claim=claim,plan=plan)
            for args,data,pos in ((["--claim",claim,"--plan-stdin"],plan,1),
                                  (["--session"],dict(schema=1,requests=[packet]),1),
                                  (["--plans-stdin"],[first,task],2)):
                with self.subTest(reason=reason,mode=args[0]):
                    got = self.call("research","prepare",*args,body=data,rc=2,profile=pos==2)
                    self.assertEqual(got["error"],"manual_claim_link_required")
                    self.assertEqual((got["reason"],got["item"]),(reason,pos))
                    self.assertFalse(got["network_authorized"] or got["ready"])
                    self.assertNotIn("private",json.dumps(got))
                    self.assertNotIn("P999",json.dumps(got))
                    self.assertNotIn("packet",got)
                    if reason=="subject_mismatch":
                        self.assertEqual(got["question_argv"],["research","questions","--json"])
                        self.assertEqual(got["person_positions"],[2])

    @unittest.skipUnless(os.name=="posix","POSIX permission modes")
    def test_inventory_privacy_diagnostic_and_scratch(self):
        bad = self.work/"private-scratch.tsv"
        bad.write_text("hidden-string")
        bad.chmod(0o644)
        self.cli("store","verify","--live")
        for args in (["project","open"],["research","prepare","--claim","C1","--plan-stdin"]):
            with self.subTest(action=args[1]):
                body = self.plan if args[0]=="research" else None
                result = self.call(*args,body=body,rc=2)
                self.assertEqual(result["error"],"unsafe_inventory_entry")
                self.assertEqual((result["stage"],result["entry_type"],result["reason"]),
                                 ("inventory","file","owner_only_required"))
                self.assertNotIn(bad.name,json.dumps(result))
                self.assertNotIn("hidden-string",json.dumps(result))
                self.assertFalse(result["ready"] or result["network_authorized"])
        self.assertEqual(bad.stat().st_mode & 0o777,0o644)
        own=self.call("project","open","--private-diagnostics",rc=2)
        self.assertEqual(own["relative_path"],bad.name)
        if os.getuid()!=0:
            bad.chmod(0o200)
            denied=self.call("project","open",rc=2)
            self.assertEqual(denied["reason"],"unreadable")
            self.assertNotIn(bad.name,json.dumps(denied)+self.stderr)
        bad.unlink()
        dest=self.home/"worker"
        self.call("store","scratch",dest,profile=True)
        self.assertEqual(dest.stat().st_mode & 0o777,0o700)
        (dest/"draft.tsv").write_text("Private note")
        ok=self.call("research","prepare","--claim","C1","--plan-stdin",body=self.plan)
        self.assertIn("review_sha256",ok)

    def test_delta_pages_are_revision_bound(self):
        for i in range(3):
            (self.work/f"test-{i}.md").write_text("private-body")
        self.cli(*self.manifest(self.report()))
        a = self.call("store","delta",str(self.rev),"--limit","2")
        self.assertEqual([x["version"] for x in a["rows"]],[self.rev+3,self.rev+2])
        self.assertNotIn("private-body",json.dumps(a))
        page = a["next_page_argv"]
        b = json.loads(self.cli(*page,profile=True))
        self.assertIsNone(b["next_page_argv"])
        self.assertEqual(b["rows"][0]["version"],self.rev+1)
        other=self.home/"another"
        shutil.copytree(self.work,other)
        with patch.object(self,"work",other):
            self.assertEqual(json.loads(self.cli(*page,rc=2))["error"],"delta_scope_changed")
        (self.work/"late.md").write_text("late")
        self.cli(*self.manifest(self.report()))
        self.assertEqual(json.loads(self.cli(*page,rc=2))["error"],"revision_changed")


class QueryPages(ShiftCase):
    def test_related_terms_keep_their_own_reader_and_cursor(self):
        terms=[f"term{i:03}" for i in range(37)]
        (self.work/"batch.md").write_text(" ".join(terms)+"\n"+" ".join(terms))
        self.cli(*self.manifest(self.report()))
        pins=[]
        for start,end in ((0,13),(13,29),(29,37)):
            got=self.call("lookup",*terms[start:end],"--reader","a","--limit","1","--locators")
            self.assertEqual(got["unfinished"],list(range(end-start)))
            for p in got["pages"]:
                self.assertEqual(p["next_offset"],1)
                pins.append(p["continuation"])
        self.assertEqual(len(set(pins)),37)
        def page(reader="a",term=terms[13],offset="1",rc=1,*opts):
            return self.cli("store","search",term,"--offset",offset,"--reader",reader,"--json",
                            "--continuation",pins[13],*opts,profile=True,rc=rc)
        row=json.loads(page(rc=0))
        self.assertEqual(row["unfinished"],[])
        self.assertEqual([x["line"] for x in row["rows"]],[2])
        for bad in (dict(reader="b"),dict(term=terms[12]),dict(offset="0")):
            self.assertEqual(page(**bad),"")
        self.assertEqual(page("a",terms[13],"1",1,"--literal"),"")
        (self.work/"later.md").write_text("changed")
        self.cli(*self.manifest(self.report()))
        self.assertEqual(page(),"")
        self.assertIn("continuation",self.stderr)

    def test_budget_and_jsonl_do_not_drop_unseen_terms(self):
        (self.work/"batch.md").write_text("one two three\n"*10)
        self.cli(*self.manifest(self.report()))
        data=json.dumps(dict(term="one",also=["two","three"],reader="a",reply_bytes=1024))
        raw=self.cli("lookup","--follow",data=data+"\n")
        got=json.loads(raw)
        self.assertLessEqual(len(raw.encode()),1024)
        self.assertEqual(got["unfinished"],[0,1,2])
        self.assertTrue(all(p["continuation"] for p in got["pages"]))
        p=got["pages"][2]
        data=json.dumps(dict(term="three",reader="a",offset=p["next_offset"],continuation=p["continuation"]))
        self.assertEqual(json.loads(self.cli("lookup","--follow",data=data+"\n"))["hits"][0]["line"],p["next_offset"]+1)
        self.cli("lookup","one","--reader","a","--offset","1",rc=2)

    def test_scratch_is_scoped_to_reader(self):
        temp=self.home/"first"
        pin=self.call("store","scratch",temp,"--reader","a")["cleanup_sha256"]
        args=["store","scratch",temp,"--inspect","--receipt",pin,"--reader"]
        self.call(*args,"a")
        self.call(*args,"b",rc=1)
        self.call("store","scratch",temp,"--cleanup",pin,"--reader","a")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()


class Checkpoints(ShiftCase):
    def setUp(self):
        super().setUp()
        self.scratch=self.home/"worker"
        self.pin=self.call("store","scratch",self.scratch,"--reader","a")["cleanup_sha256"]
        self.identity=dict(source="gwar",query={"last_name":"Учебная"},entities=["chelovek_donesenie"])

    def snap(self,n,total):
        time="2026-01-02T03:04:05+03:00"
        return dict(self.identity,fingerprint=digest(canonical(self.identity)),total=total,next_offset=n,
                    hits=[dict(_id=str(i),_type="report",_index="gwar",_source={"name":str(i)}) for i in range(n)],
                    started_at=time,captured_at=time,updated_at=time,blocked=None,
                    coverage=dict(complete=n==total,retrieved_records=n,reported_total=total,limit=n,
                                  reason="limit-reached" if n<total else "",
                                  scope="returned-source-records-not-population-census"))

    def invoke(self,*args,body=None,reader="a",edition="v1",rc=0):
        return self.call("research","checkpoint","--scratch",self.scratch,"--reader",reader,"--receipt",self.pin,
                         "--edition",edition,"--revision",str(self.rev),*args,
                         body=self.identity if body is None else body,rc=rc,profile=True)

    def store(self,data,name="seed.json",rc=0):
        raw=canonical(data)
        (self.scratch/name).write_bytes(raw)
        args=["--remember",name,digest(raw),"--author","coordinator"]
        plan=self.invoke(*args,rc=rc)
        if rc:
            return plan
        self.assertFalse(plan["written"])
        done=self.invoke(*args,"--apply",plan["plan_sha256"])
        self.assertTrue(done["written"])
        self.rev=done["revision"]
        return done

    def test_scoped_extension_keeps_original_and_checks_each_prefix(self):
        self.store(self.snap(3,8))
        old=(self.scratch/"seed.json").read_bytes()
        args=["--limit","8","--access","allowed"]
        self.assertEqual(self.invoke("--limit","3")["state"],"repeat")
        self.assertEqual(self.invoke("--limit","8","--access","blocked",rc=2)["error"],"source_hold")
        for kw in (dict(reader="b"),dict(edition="v2"),dict(body=dict(self.identity,query={"last_name":"X"}))):
            self.invoke(*args,**kw,rc=2)
        self.invoke(*args,"--fresh-since","2026-02-01T10:00:00Z",rc=2)
        plan=self.invoke(*args)
        self.assertEqual((plan["next_offset"],plan["state"]),(3,"extend"))
        done=self.invoke(*args,"--apply",plan["plan_sha256"])
        name=done["copy"]
        self.assertEqual((self.scratch/name).read_bytes(),old)
        self.assertFalse(done["network_authorized"])
        self.invoke(*args,"--apply",plan["plan_sha256"],rc=2)
        self.assertTrue(self.invoke(*args,"--inspect-extension")["copy_verified"])
        wrong=self.snap(8,8)
        wrong["hits"][0]["_source"]["name"]="changed"
        self.assertEqual(self.store(wrong,name,2)["error"],"checkpoint_prefix_changed")
        extended=self.snap(8,8)
        # Native collect refreshes captured_at after every additional page.
        extended["captured_at"]=extended["updated_at"]="2026-01-02T03:04:17+03:00"
        self.assertEqual(self.store(extended,name)["additional"],5)
        self.assertEqual((self.scratch/"seed.json").read_bytes(),old)
        self.assertEqual(self.invoke("--limit","9")["state"],"complete")
        (self.scratch/name).write_bytes(b"bad")
        self.invoke(*args,rc=2)

    def test_created_copy_is_not_verified_after_late_revision_change(self):
        self.store(self.snap(3,8))
        args=["--limit","8","--access","allowed"]
        self.invoke("--limit","3","--inspect-extension",rc=2)
        self.invoke(*args,"--inspect-extension",rc=2)
        self.invoke(*args,"--fresh-since","",rc=2)
        pin=self.invoke(*args)["plan_sha256"]
        def hook(app,r):
            write=r.boundary["write_child"]
            def late(*args):
                result=write(*args)
                self.cli("store","record","--author","late",data=canonical(self.card).decode())
                return result
            r.boundary["write_child"]=late
        res=self.interleave(hook,["checkpoint","--scratch",str(self.scratch),"--reader","a","--receipt",self.pin,
              "--edition","v1","--revision",str(self.rev),*args,"--apply",pin],self.identity)
        self.assertTrue(res["copy_created"])
        self.assertFalse(res["copy_verified"])
        self.assertNotIn("copy_sha256",res)
        self.assertEqual((self.scratch/res["unverified_copy"]).read_bytes(),(self.scratch/"seed.json").read_bytes())
        self.rev=self.report()["revision"]
        self.assertTrue(self.invoke(*args,"--inspect-extension")["copy_verified"])

    def test_bad_checkpoint_does_not_authorize_reuse(self):
        for key,val in (("coverage",{}),("next_offset",True),("total",2),("blocked",{"status":429}),
                        ("fingerprint","0"*64),("builder","unknown"),("updated_at","2026-12-01")):
            with self.subTest(key=key):
                self.store(dict(self.snap(3,8),**{key:val}),rc=2)
        bad=self.snap(3,8)
        bad["hits"][2]["_id"]="0"
        self.store(bad,rc=2)
        for query,index in ((self.identity,"gwar"),(dict(source="gwar",builder="Documents",query={"fund":"1"},
                                                          entities=["document"]),"gwar_document")):
            self.identity=query
            bad=self.snap(1,1)
            bad["hits"][0].update(_id="  ",_index=index)
            self.store(bad,rc=2)
            bad["hits"][0].update(_id="1",_index="")
            self.store(bad,rc=2)
        self.assertEqual(self.report()["revision"],self.rev)

    def test_five_offline_expansions(self):
        retained=extra=0
        for n,total in ((100,217),(300,1850),(300,419),(300,531),(300,2695)):
            self.identity["query"]["last_name"]=f"Тест{total}"
            self.store(self.snap(n,total),f"test{total}.json")
            args=["--limit",str(total),"--access","allowed"]
            pin=self.invoke(*args)["plan_sha256"]
            name=self.invoke(*args,"--apply",pin)["copy"]
            checkpoint=json.loads((self.scratch/name).read_bytes())
            self.assertEqual(checkpoint["next_offset"],n)
            retained+=n
            data=self.snap(total,total)
            self.assertEqual(checkpoint["hits"],data["hits"][:n])
            extra+=self.store(data,name)["additional"]
        self.assertEqual((retained,extra),(1300,4412))
