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

    def interleave(self,hook,args,data=None,command="research",*,rc=2):
        app=SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        r=app.load("research",self.work)
        flow=app.load("project_flow",self.work)
        hook(app,r)
        buf=io.TextIOWrapper(io.BytesIO(json.dumps(data).encode()))
        with patch.object(sys,"stdin",buf),redirect_stdout(io.StringIO()) as out,buf:
            code=flow.main(command,[*args,"--json"],r,app,lambda:None)
        self.assertEqual(code,rc,out.getvalue())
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
        bad=self.snap(0,8)
        bad["coverage"].update(limit=2,reason="empty-or-repeated-page-before-total")
        self.store(bad,rc=2)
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


class Recovery(ShiftCase):
    def note(self,i):
        return f"Поиск demo P1 Пётр Иванов 1-20 {self.event['timestamp']} страниц проверено без результата, журнал {i}"

    def seed(self,count=2):
        cards=[dict(id=f"old-{i}",kind="check",branch="journal",base=0,status="active",
                    summary=self.note(i) if i%2==0 else f"Искал P1 @I{i}@ по фонду, время неизвестно",
                    source="Archive",next="Review") for i in range(count)]
        test_search_once.test_review.Review.batch(self,cards)
        self.since=self.rev
        self.rev=self.report()["revision"]
        self.event.update(method="pages",gaps=[])
        self.args=["research","recover","--since",str(self.since)]

    def confirm(self,origins,request=None,claim="C1",rc=0,apply=None):
        data=[dict(origins=origins,claim=claim,request=self.request if request is None else request)]
        return self.call(*self.args,"--revision",str(self.rev),"--author","writer","--decisions-stdin",
                         *(["--apply",apply] if apply else []),body=data,rc=rc,profile=True)

    def test_account_for_cards_and_only_new_log_lines(self):
        self.seed(20)
        path=self.work/"WORKLOG.md"
        for i in range(13):
            with path.open("ab") as stream:
                stream.write(((self.note(i) if not i%2 else f"Organized folders {i}")+"\n").encode())
            self.cli(*self.manifest(self.report()))
        self.rev=self.report()["revision"]
        report=self.call(*self.args,"--limit","17")
        self.assertEqual(report["inputs"],33)
        next_page=report["next_page_argv"]
        other=json.loads(self.cli(*next_page))
        rows=report["rows"]+other["rows"]
        self.assertEqual(len({entry["origin"] for entry in rows}),33)
        self.assertEqual(report["counts"],dict(ready_for_review=17,needs_review=10,no_search=6))
        self.assertEqual(rows[1]["xref"],["@I1@"])
        self.assertEqual(rows[1]["people"],["P1"])
        ids=[x["origin"] for x in rows if x["group"]==rows[0]["group"]]
        self.assertEqual(len(ids),2)
        old=path.read_bytes()
        plan=self.confirm(ids)
        self.assertEqual(plan["events"][0]["id"],self.event["id"])
        self.assertEqual(plan["events"][0]["covered_inputs"],2)
        self.assertFalse(plan["written"])
        done=self.confirm(ids,apply=plan["plan_sha256"])
        self.assertTrue(done["backup"]["verified"])
        self.assertEqual(done["revision"],self.rev+2)
        self.assertEqual(done["recorded"],1)
        self.assertEqual(self.call(*self.args)["counts"]["already_recorded"],2)
        self.assertEqual(path.read_bytes(),old)
        self.assertEqual(self.confirm(ids,apply=plan["plan_sha256"],rc=2)["error"],"revision_changed")
        self.assertEqual(json.loads(self.cli(*next_page,rc=2))["error"],"revision_changed")
        self.rev=done["revision"]
        self.assertEqual(self.confirm(ids,rc=2)["error"],"already_recorded")
        self.assertEqual(self.report()["revision"],self.rev)
        self.cli("store","verify","--live")
        out=self.home/"export"
        self.call("search-once","--revision",str(self.rev),"--export",out)
        self.assertIn(b'pages',(out/"search-log.csv").read_bytes())

    def test_no_invented_times_people_or_page_coverage(self):
        self.seed()
        rows=self.call(*self.args)["rows"]
        ids=[x["origin"] for x in rows]
        self.confirm(ids[:1],claim="missing",rc=2)
        self.confirm(ids[1:],rc=2)
        self.event["people"]=["P3"]
        self.confirm(ids[:1],rc=2)
        self.event["people"]=["P1"]
        for unsafe in (dict(method="sample",sampling_step=2),dict(method="index"),dict(method="ocr"),
                       dict(method="pages",gaps=["5-7"])):
            self.event.update(unsafe)
            self.confirm(ids[:1],rc=2)
            self.event.pop("sampling_step",None)
        self.event.update(method="sample",sampling_step=3,coverage="partial",reviewed="1,4,7",
                          result="partial",gaps=["2-3","5-6","8-20"])
        plan=self.confirm(ids[:1])
        self.assertEqual(plan["events"][0]["method"],"sample")
        completed=self.confirm(ids[:1],apply=plan["plan_sha256"])
        self.assertEqual(completed["recorded"],1)
        self.assertEqual(self.call(*self.args)["counts"]["needs_review"],1)

    def test_no_borrowed_timestamp_or_subrange(self):
        self.seed()
        bad=[self.note(1).replace("1-20","11-20"), self.note(2).replace(self.event["timestamp"],""),
             "Organized folders "+self.event["timestamp"],self.note(3).replace("Иванов","Иванович")]
        (self.work/"notes.md").write_text("\n".join(bad))
        self.cli(*self.manifest(self.report()))
        report=self.call(*self.args)
        self.rev=report["revision"]
        pins=[x["origin"] for x in report["rows"] if x["key"]=="notes.md"]
        for selected in (pins[:1],pins[1:3],pins[3:],[report["rows"][0]["origin"],pins[2]]):
            self.confirm(selected,rc=2)
        self.assertEqual(self.call(*self.args)["counts"],report["counts"])

    def test_reappearing_lines_do_not_reactivate_removed_origins(self):
        self.seed()
        path=self.work/"notes.md"
        for lines in (["A","A"],["A","B"],["A","A"],["B"],["A","A"]):
            path.write_text("\n".join(lines))
            self.cli(*self.manifest(self.report()))
        report=self.call(*self.args)
        values=[x["current"] for x in report["rows"] if x["key"]=="notes.md" and x["excerpt"]=="A"]
        self.assertEqual(values,[False,False,False,True,True])

    def test_changed_revision_does_not_expose_unchecked_page(self):
        self.seed()
        def hook(app,r):
            load=app.load
            def race(name,root):
                mod=load(name,root)
                if name=="search_recovery":
                    process=mod.process
                    def late(v,s):
                        step=process(v,s)
                        self.cli("store","record","--author","late",data=canonical(self.card).decode())
                        return step
                    mod.process=late
                return mod
            app.load=race
        out=self.interleave(hook,[*self.args[1:],"--limit","1"])
        self.assertEqual(out["error"],"revision_changed")
        self.assertFalse({"rows","counts","next_page_argv","events"}&out.keys())

    def test_batch_is_atomic_and_blockers_remain_visible(self):
        self.seed(3)
        rows=self.call(*self.args)["rows"]
        ids=[x["origin"] for x in rows]
        self.event.update(method="index",coverage="none",reviewed=None,result="blocked",gaps=[])
        self.request.update(blocker="source unavailable")
        plan=self.confirm(ids[:1])
        args=[*self.args,"--revision",str(self.rev),"--author","writer","--decisions-stdin"]
        payload=[dict(origins=[item],claim="C1",request=self.request) for item in ids[::2]]
        self.call(*args,body=payload,rc=2)
        self.confirm(ids[:1],apply="0"*64,rc=2)
        self.assertEqual(self.rev,self.report()["revision"])
        done=self.confirm(ids[:1],apply=plan["plan_sha256"])
        self.assertEqual(done["recorded"],1)
        result=self.call("research","prepare","--claim","C1","--plan-stdin",body=self.plan,rc=2)
        self.assertEqual(result["next_action"],"review_restrictions")


class Readings(ShiftCase):
    def setUp(self):
        super().setUp()
        (self.work/"images").mkdir(exist_ok=True)
        self.image="images/first.png"
        self.raw=b"\x89PNG\r\n\x1a\noriginal"
        (self.work/self.image).write_bytes(self.raw)
        lines=[f"Question {i} about this person" for i in range(8)]
        (self.work/"notes.md").write_text("\n".join(lines))
        self.cli(*self.manifest(self.report()))
        report=self.call("research","recover","--since",str(self.rev))
        self.rev=report["revision"]
        self.photo=dict(kind="original",file=self.image,sha256=digest(self.raw))
        self.items=[dict(worker="reporter",resource="demo",locator="Volume 1",range=str(i//4+1),
                         question=line,origin=report["rows"][i]["origin"]) for i,line in enumerate(lines)]
        self.items[0].update(media=self.photo)
        self.items[2].update(media=self.photo)
        self.items[5].update(media=dict(self.photo,kind="screenshot"))

    def collect(self,items=None,apply=None,rc=0):
        return self.call("research","readings","--revision",str(self.rev),"--author","coordinator",
                         *(["--apply",apply] if apply else []),body=self.items if items is None else items,
                         profile=bool(apply),rc=rc)

    def commit_items(self):
        plan=self.collect()
        self.assertFalse(plan["written"])
        done=self.collect(apply=plan["plan_sha256"])
        self.assertTrue(done["written"])
        self.rev=done["revision"]
        return done

    def record_before_question(self,*,sync=False):
        self.base=self.rev
        scope=dict(fonds="1",inventory="1",filters="birth",resource_version="one")
        self.event.update(scope)
        self.plan.update(scope)
        plan=self.call("research","prepare","--claim","C1","--plan-stdin",body=self.plan)
        done=self.call("research","record","--claim","C1","--review",plan["review_sha256"],
                       "--author","writer",body=self.request)
        self.rev=done["revision"]
        if sync:
            target=self.home/"export"
            self.cli("search-once","--revision",str(self.rev),"--export",target,"--json")
            self.path.write_bytes((target/"search-log.csv").read_bytes())
            self.cli(*self.manifest(self.report()))
            self.rev=self.report()["revision"]
        info=self.call("project","handoff","--since",str(self.base))["handoff"]
        self.assertEqual(info["verified_ranges"],1)
        self.ref=info["events"][0]["reuse_sha256"]
        self.assertTrue(self.ref)
        self.recorded=self.rev

    def test_late_missing_original_keeps_handoff_and_revokes_prior_credit(self):
        self.record_before_question()
        self.items=[self.items[4]]
        self.commit_items()
        task=dict(id="t",reader="reader",claim="C1",status="reported",events=[self.event["id"]])
        def summary(since):
            return self.call("project","handoff","--since",str(since),"--shift-stdin",
                             body=dict(schema=1,tasks=[task]),profile=True)["handoff"]
        data=summary(self.base)
        self.assertEqual((data["pending_search_exports"],data["queues"]["missing_originals"]),(1,1))
        self.assertEqual((data["verified_ranges"],data["task_gaps"]),(0,1))
        self.assertEqual(data["tasks"][0]["receipt_state"],"held")
        event,=data["events"]
        self.assertTrue(event["receipt"])
        self.assertIsNone(event["reuse_sha256"])
        self.assertEqual((event["recorded_coverage"],event["coverage"],event["reviewed"]),("complete","unknown",None))
        self.assertEqual(event["coverage_conflict"],"human_reading_required")
        task.update(status="reused",reason="earlier check",reuse=[self.ref],events=[])
        later=summary(self.recorded)
        self.assertEqual(later["events"],[])
        self.assertEqual(later["tasks"][0]["receipt_state"],"unmatched")
        self.assertEqual(later["reading_holds"][self.event["id"]][0]["status"],"needs_original")
        self.assertEqual(later["reading_holds"][self.event["id"]][0]["range"],"2")
        self.assertEqual(self.report()["revision"],self.rev)

    def test_late_scan_blocks_close_even_after_csv_reconciliation(self):
        self.record_before_question(sync=True)
        self.items=[self.items[0]]
        self.commit_items()
        raw=self.path.read_bytes()
        destination=self.home/"held"
        for args in (["open","--brief"],["close"],["close","--revision",str(self.rev),"--export",destination]):
            result=self.call("project",*args,rc=2)
            self.assertEqual(result["next_action"],"human_reading_required")
            self.assertEqual((result["pending_search_exports"],result["blocked_searches"]),(0,1))
            self.assertEqual(result["reading_queue_argv"],["scan-review","queue","--json"])
            self.assertFalse(result.get("closed") or result.get("ready") or result.get("append_argv"))
            self.assertNotIn(self.image,json.dumps(result))
        self.cli("case","export",destination,rc=1)
        self.assertFalse(destination.exists())
        self.assertEqual(self.path.read_bytes(),raw)
        self.assertEqual(self.report()["revision"],self.rev)
        handoff=self.call("project","handoff","--since",str(self.recorded))["handoff"]
        self.assertEqual(handoff["queues"]["pending_readings"],1)
        self.assertEqual(handoff["reading_holds"][self.event["id"]][0]["status"],"pending")
        pending,=self.call("scan-review","queue")["pending"]
        self.cli("scan-review","resolve",pending["key"],"--version",str(pending["version"]),
                 "--verdict","excluded","--human","--original-read","--reviewer","owner","--json",
                 data="Checked the original. This is another person.")
        reviewed=self.call("project","handoff","--since",str(self.base))["handoff"]
        self.assertFalse(reviewed.get("reading_holds"))
        self.assertEqual(reviewed["verified_ranges"],1)
        self.assertTrue(reviewed["events"][0]["reuse_sha256"])
        self.assertTrue(self.call("project","close")["append_argv"])
        (self.work/self.image).write_bytes(self.raw+b"changed")
        stale=self.call("project","handoff","--since",str(self.base))["handoff"]
        self.assertEqual(stale["reading_holds"][self.event["id"]][0]["status"],"stale")
        self.assertIsNone(stale["events"][0]["reuse_sha256"])

    def prepare_excluded_scan(self,*,sync=False):
        self.record_before_question(sync=sync)
        self.items=[self.items[0]]
        self.commit_items()
        pending,=self.call("scan-review","queue")["pending"]
        self.cli("scan-review","resolve",pending["key"],"--version",str(pending["version"]),
                 "--verdict","excluded","--human","--original-read","--reviewer","owner","--json",
                 data="Checked the original. This is another person.")

    def test_temporary_restoration_cannot_clear_a_stale_page_in_the_summary(self):
        self.prepare_excluded_scan()
        file=self.work/self.image
        changed=self.raw+b"changed"
        file.write_bytes(changed)
        def hook(app,r):
            summary=r.review["summary"]
            def temporary(*args,**kwargs):
                file.write_bytes(self.raw)
                try:
                    return summary(*args,**kwargs)
                finally:
                    file.write_bytes(changed)
            r.review["summary"]=temporary
        result=self.interleave(hook,["handoff","--since",str(self.base)],command="project",rc=0)
        data=result["handoff"]
        self.assertEqual(data["reading_holds"][self.event["id"]][0]["status"],"stale")
        self.assertEqual(data["verified_ranges"],0)
        self.assertIsNone(data["events"][0]["reuse_sha256"])

    def test_replaced_scan_during_handoff_cannot_restore_an_old_verdict(self):
        self.prepare_excluded_scan()
        def hook(app,r):
            load=app.load
            def wrapped(name,root):
                value=load(name,root)
                if name=="intake":
                    catalog=value.catalog
                    def changed(*args,**kwargs):
                        (self.work/self.image).write_bytes(self.raw+b"changed")
                        return catalog(*args,**kwargs)
                    value.catalog=changed
                return value
            app.load=wrapped
        result=self.interleave(hook,["handoff","--since",str(self.base)],command="project")
        self.assertNotIn("handoff",result)
        self.assertEqual(result["error"],"inventory_changed")

    def closed_with_recovered_scan(self):
        self.image="recovered-"+"a"*64+"/first.png"
        (self.work/self.image).parent.mkdir()
        (self.work/self.image).write_bytes(self.raw)
        self.items[0].update(media=dict(self.photo,file=self.image))
        self.prepare_excluded_scan(sync=True)
        args=["project","close","--since",str(self.base)]
        preview=self.call(*args)
        closed=self.call(*args,*preview["append_argv"])
        self.assertTrue(closed["closed"])
        pin=closed["close_receipt"]
        self.assertTrue(self.call("project","handoff","--closed-with",pin)["current"])
        return pin

    def test_closed_receipt_needs_the_original_outside_the_index(self):
        pin=self.closed_with_recovered_scan()
        (self.work/self.image).write_bytes(self.raw+b"changed")
        live=self.call("project","handoff","--since",str(self.base))["handoff"]
        self.assertEqual(live["reading_holds"][self.event["id"]][0]["status"],"stale")
        old=self.call("project","handoff","--closed-with",pin,profile=True,rc=2)
        self.assertTrue(old["historical_close"])
        self.assertFalse(old["current"] or old.get("closed"))
        self.assertNotIn("handoff",old)

    def test_closed_receipt_rechecks_the_scan_after_the_index(self):
        pin=self.closed_with_recovered_scan()
        def hook(app,r):
            load=app.load
            def wrapped(name,root):
                value=load(name,root)
                if name=="onboard_check":
                    check=value.index_status
                    def changed(*args,**kwargs):
                        result=check(*args,**kwargs)
                        (self.work/self.image).write_bytes(self.raw+b"changed")
                        return result
                    value.index_status=changed
                return value
            app.load=wrapped
        result=self.interleave(hook,["handoff","--closed-with",pin],command="project")
        self.assertFalse(result["current"] or result.get("closed"))
        self.assertNotIn("handoff",result)

    def export_during(self,mode,change):
        dest=self.home/("out-"+mode)
        app=SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        r=app.load("research",self.work)
        write=app.write_new
        changed=[]
        def stage(path,data):
            write(path,data)
            if path.name=="search-log.csv":
                change()
                changed.append(True)
        app.write_new=stage
        rev=str(self.report()["revision"])
        error=None
        with redirect_stdout(io.StringIO()):
            try:
                if mode=="case":
                    r.case_format["run"](["export",str(dest)],r,app,recheck=lambda:None)
                elif mode=="log":
                    app.load("search_once",self.work).main(["--export",str(dest),"--revision",rev,"--json"],
                                                           r,app,lambda:None)
                else:
                    status=app.load("project_flow",self.work).main("project",["close","--revision",rev,
                            "--export",str(dest),"--json"],r,app,lambda:None)
                    if status:
                        error="refused"
            except ValueError as exc:
                error=str(exc)
        self.assertEqual(changed,[True],error)
        self.assertFalse(dest.exists(),mode)
        self.assertTrue(error)

    def test_staged_csv_rechecks_the_original_before_publish(self):
        self.prepare_excluded_scan()
        for mode in ("case","log","close"):
            with self.subTest(mode=mode):
                path=self.work/self.image
                path.write_bytes(self.raw)
                self.export_during(mode,lambda:path.write_bytes(self.raw+b"changed"))

    def publish_during_new_question(self,mode):
        self.record_before_question()
        self.items=[self.items[4]]
        self.export_during(mode,self.commit_items)

    def test_staged_case_rechecks_new_questions_before_publish(self):
        self.publish_during_new_question("case")

    def test_staged_log_rechecks_new_questions_before_publish(self):
        self.publish_during_new_question("log")

    def test_close_rechecks_new_questions_before_publish(self):
        self.publish_during_new_question("close")

    def test_group_questions_then_attach_original(self):
        result=self.commit_items()
        self.assertEqual(len(result["mapping"]),8)
        self.assertEqual(len({x["frame"] for x in result["mapping"]}),2)
        queue=self.call("scan-review","queue")
        pending,=queue["pending"]
        missing,=queue["original_requests"]
        self.assertEqual(len(pending["questions"]),4)
        self.assertEqual(len(missing["questions"]),4)
        self.assertNotIn("file",missing)
        self.assertEqual(missing["media"][0]["kind"],"screenshot")
        self.assertEqual(self.collect()["changes"],0)
        self.assertEqual(self.rev,self.report()["revision"])
        plan=dict(self.plan,range="2")
        held=self.call("research","prepare","--claim","C1","--plan-stdin",body=plan,rc=2)
        self.assertIn("needs_original",json.dumps(held))
        args=["scan-review","resolve",pending["key"],"--version",str(pending["version"]),
              "--verdict","unclear","--human","--original-read","--json","--reviewer"]
        self.cli(*args,"reporter",data="unclear",rc=1)
        self.rev=json.loads(self.cli(*args,"owner",data="still unclear"))["version"]
        current,=self.call("scan-review","queue")["pending"]
        self.assertEqual((current["status"],len(current["questions"])),("unclear",4))
        second="images/second.png"
        (self.work/second).write_bytes(self.raw+b"-two")
        self.items[7]["media"]=dict(kind="original",file=second,sha256=digest(self.raw+b"-two"))
        self.commit_items()
        queue=self.call("scan-review","queue")
        self.assertEqual(queue["original_requests"],[])
        self.assertEqual(sorted(len(v["questions"]) for v in queue["pending"]),[4,4])
        self.assertEqual(self.collect()["changes"],0)
        (self.work/second).write_bytes(self.raw+b"changed")
        self.collect(rc=2)
        self.assertIn("stale",[v["status"] for v in self.call("scan-review","queue")["pending"]])

    def test_renaming_a_screenshot_does_not_make_an_original(self):
        self.items=self.items[4:]
        self.commit_items()
        derivative=self.items[1]["media"]
        fake=dict(derivative,kind="original")
        for path in (self.image,"images/renamed.png"):
            (self.work/path).write_bytes(self.raw)
            self.collect([dict(self.items[-1],media=dict(fake,file=path))],rc=2)
        self.assertEqual(self.report()["revision"],self.rev)
        self.assertEqual(len(self.call("scan-review","queue")["original_requests"]),1)

    def test_lost_derivative_can_be_retired_only_with_a_verified_original(self):
        self.items=self.items[4:]
        self.commit_items()
        prior=self.items[1]["media"]
        (self.work/self.image).unlink()
        alt="images/new.png"
        (self.work/alt).write_bytes(self.raw+b"-new")
        original=dict(kind="original",file=alt,sha256=digest(self.raw+b"-new"))
        question=dict(self.items[-1],media=original)
        self.collect([question],rc=2)
        self.collect([dict(question,supersedes=dict(prior,kind="original"))],rc=2)
        self.collect([dict(question,supersedes=prior,media=dict(original,kind="copy"))],rc=2)
        self.items=[dict(question,supersedes=prior)]
        self.commit_items()
        info,=self.call("scan-review","queue")["pending"]
        self.assertEqual(len(info["questions"]),4)
        self.assertEqual(info["related_media"],[original])
        self.assertEqual(info["superseded_media"],[prior])
        self.assertEqual(self.collect()["changes"],0)

    def test_reject_stale_reports_invented_questions_and_lost_original(self):
        plan=self.collect()
        self.collect([dict(self.items[0],question="Never asked")],rc=2)
        self.collect([dict(self.items[0],origin="0"*64)],rc=2)
        (self.work/self.image).unlink()
        self.collect(apply=plan["plan_sha256"],rc=2)
        self.assertFalse(self.call("scan-review","queue")["pending"])
        self.assertEqual(self.rev,self.report()["revision"])


@unittest.skipUnless(sys.platform in ("darwin","linux"),"atomic exchange on macOS and Linux")
class Journal(ShiftCase):
    def preview(self,text="note\n",*args,rc=0):
        return json.loads(self.cli("store","append","--json","--author","writer",*args,data=text,rc=rc))

    def test_append_two_writers_and_previous_receipt(self):
        path=self.work/"WORKLOG.md"
        old=path.read_bytes()
        first="Строка 1\r\nСтрока 2\n"
        second="Later work\n"
        one=self.preview(first)
        two=self.preview(second)
        self.assertEqual(one["before_sha256"],digest(old))
        self.assertEqual(one["revision"],self.rev)
        self.assertEqual(path.read_bytes(),old)
        self.assertEqual(one["added_lines"],2)
        out=self.preview(first,*one["confirm_argv"])
        self.assertTrue(out["written"])
        self.assertTrue(out["backup"]["verified"])
        self.assertEqual(out["revision"],self.rev+1)
        self.assertEqual(path.read_bytes(),old+first.encode())
        conflict=self.preview(second,*two["confirm_argv"],rc=2)
        self.assertEqual(conflict["error"],"revision_changed")
        self.assertEqual(conflict["revision"],out["revision"])
        self.assertIn("delta",conflict["review_argv"])
        self.assertEqual(self.preview("","--resume",out["operation_sha256"])["state"],"already_committed")
        self.assertEqual(self.report()["revision"],out["revision"])
        plan=self.preview(second,"--revision",str(out["revision"]))
        self.preview(second,*plan["confirm_argv"])
        self.assertEqual(path.read_bytes(),old+(first+second).encode())
        self.cli("store","verify","--live")

    def test_replacement_during_review_and_incorrect_content(self):
        path=self.work/"WORKLOG.md"
        old=path.read_bytes()
        plan=self.preview()
        args=plan["confirm_argv"]
        self.preview("other",*args,rc=2)
        path.rename(self.home/"old")
        path.write_bytes(old)
        self.preview("note\n",*args,rc=2)
        self.assertEqual(self.report()["revision"],self.rev)
        self.assertEqual(path.read_bytes(),old)
        path.write_bytes(old+b"outside\n")
        drift=self.preview("note\n",*args,rc=2)
        self.assertIn("drift",drift["review_argv"])

    def test_reviewed_report_from_one_scratch_only(self):
        root=self.home/"first"
        pin=self.call("store","scratch",root,"--reader","a")["cleanup_sha256"]
        raw="Отчёт, 1–3\n".encode()
        src=root/"page.md"
        src.write_bytes(raw)
        args=["--scratch",root,"--receipt",pin,"--report",src.name,digest(raw),"--reader"]
        self.preview("",*args,"b",rc=2)
        src.chmod(0o644)
        self.preview("",*args,"a",rc=2)
        src.chmod(0o600)
        plan=self.preview("",*args,"a")
        src.rename(self.home/"stale")
        src.write_bytes(raw)
        self.preview("",*args,"a",*plan["confirm_argv"],rc=2)
        plan=self.preview("",*args,"a")
        done=self.preview("",*args,"a",*plan["confirm_argv"])
        self.assertEqual((self.work/done["key"]).read_bytes(),raw)
        self.assertEqual(done["after_sha256"],digest(raw))
        self.assertEqual(src.read_bytes(),raw)
        self.assertEqual(self.preview("",*args,"a")["state"],"already_imported")
        self.assertEqual(self.report()["revision"],self.rev+1)

    def test_interrupt_between_exchange_and_db_commit(self):
        plan=self.preview()
        old=(self.work/"WORKLOG.md").read_bytes()
        app=SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        r=app.load("research",self.work)
        flow=app.load("project_flow",self.work)
        add=r.add
        def fail(*args,**kwargs):
            self.assertEqual((self.work/"WORKLOG.md").read_bytes(),old+b"note\n")
            raise OSError("interrupted")
        data=io.TextIOWrapper(io.BytesIO(b"note\n"))
        with patch.object(r,"add",fail),patch.object(sys,"stdin",data),redirect_stdout(io.StringIO()) as out,data:
            rc=flow.lifecycle("append",["--author","writer","--json",*plan["confirm_argv"]],r,app,lambda:None)
        self.assertEqual(rc,2)
        res=json.loads(out.getvalue())
        self.assertTrue(res["recovery_required"])
        self.assertEqual(res["operation_sha256"],plan["plan_sha256"])
        self.cli("store","record","--author","other",data=canonical(self.card).decode(),rc=1)
        restored=self.preview("","--resume",plan["plan_sha256"])
        self.assertTrue(restored["written"])
        self.assertEqual(restored["revision"],self.rev+1)
        self.assertEqual((self.work/"WORKLOG.md").read_bytes(),old+b"note\n")
        self.cli("store","verify","--live")

    def inject(self,stage,plan,*args,text="note\n"):
        app=SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        r=app.load("research",self.work)
        flow=app.load("project_flow",self.work)
        write=r.boundary["write_child"]
        publish=r.case_format["publish"]
        loader=app.load
        def fail(parent,info,name,data):
            if stage=="receipt" and parent==r.ARCH:
                write(parent,info,name,data[:10])
                raise OSError("interrupted")
            return write(parent,info,name,data)
        def late(src,dst,**kw):
            if stage=="commit" and dst.name.startswith("append-done-"):
                raise OSError("late")
            if stage=="report" and dst.name.startswith("report-"):
                raise OSError("early")
            return publish(src,dst,**kw)
        def load(name,root):
            mod=loader(name,root)
            if stage=="swap" and name=="agent_link":
                swap=mod.exchange
                def before(fd,path,key):
                    mod.exchange=swap
                    if not (self.home/"displaced").exists():
                        (self.work/key).rename(self.home/"displaced")
                        (self.work/key).write_bytes(b"Concurrent user")
                    return swap(fd,path,key)
                mod.exchange=before
            return mod
        r.boundary["write_child"]=fail
        r.case_format["publish"]=late
        app.load=load
        buf=io.TextIOWrapper(io.BytesIO(text.encode()))
        with patch.object(sys,"stdin",buf),redirect_stdout(io.StringIO()) as out,buf:
            rc=flow.lifecycle("append",["--author","writer","--json",*map(str,args),*plan["confirm_argv"]],
                              r,app,lambda:None)
        self.assertEqual(rc,2,out.getvalue())
        return json.loads(out.getvalue())

    def test_interrupted_receipt_and_finalization(self):
        plan=self.preview()
        old=(self.work/"WORKLOG.md").read_bytes()
        self.inject("receipt",plan)
        self.assertFalse(list((self.work/".research-archive").glob("append-pending-*")))
        self.assertEqual((self.work/"WORKLOG.md").read_bytes(),old)
        self.assertEqual(self.preview()["plan_sha256"],plan["plan_sha256"])
        result=self.inject("commit",plan)
        self.assertTrue(result["written"])
        self.assertTrue(result["recovery_required"])
        done=self.preview("","--resume",plan["plan_sha256"])
        self.assertEqual(done["state"],"already_committed")
        self.assertFalse(done["written"])
        self.assertEqual((self.work/"WORKLOG.md").read_bytes(),old+b"note\n")
        self.assertEqual(self.report()["revision"],self.rev+1)

    def test_swap_race_preserves_a_concurrent_writer(self):
        plan=self.preview()
        self.inject("swap",plan)
        self.assertEqual((self.work/"WORKLOG.md").read_bytes(),b"Concurrent user")
        self.assertEqual(self.report()["revision"],self.rev)
        cancelled=self.preview("","--cancel",plan["plan_sha256"])
        self.assertEqual(cancelled["state"],"cancelled_before_publication")
        self.assertEqual((self.work/"WORKLOG.md").read_bytes(),b"Concurrent user")

    def test_resume_before_publish_requires_original_report(self):
        root=self.home/"first"
        pin=self.call("store","scratch",root,"--reader","a")["cleanup_sha256"]
        raw=b"private note\n"
        src=root/"page.md"
        src.write_bytes(raw)
        args=["--scratch",root,"--receipt",pin,"--report",src.name,digest(raw),"--reader","a"]
        plan=self.preview("",*args)
        self.inject("report",plan,*args,text="")
        src.rename(self.home/"stale")
        src.write_bytes(raw)
        self.preview("","--resume",plan["plan_sha256"],"--scratch",root,rc=2)
        self.assertFalse((self.work/plan["key"]).exists())
        self.preview("","--cancel",plan["plan_sha256"])
        self.assertEqual(self.report()["revision"],self.rev)


class Handoff(ShiftCase):
    def setUp(self):
        super().setUp()
        self.since=self.rev
        self.task=dict(id="task1",reader="reader",claim="C1",status="quota",reason="reader limit",
                       events=[],planned_at="2025-01-02T00:00:00+02:00")
        self.request_set=dict(schema=1,tasks=[self.task],pages=[],scratch=[],planned_end="2025-02-01T00:00:00Z")

    def shift(self,*args,action="handoff",rc=0):
        return self.call("project",action,"--since",str(self.since),"--shift-stdin",*args,
                         body=self.request_set,rc=rc,profile=True)

    def test_interrupted_tasks_pages_and_late_record(self):
        with (self.work/"WORKLOG.md").open("a") as out:
            out.write("Поиск demo P1 без подтверждения\n"*2)
        self.cli(*self.manifest(self.report()))
        page=self.call("lookup","demo","--reader","reader","--limit","1")["pages"][0]
        self.request_set["pages"]=[dict(reader="reader",term="demo",offset=1,continuation=page["continuation"])]
        state=self.shift()
        details=state["handoff"]
        self.assertFalse(details["complete"])
        self.assertEqual(details["journal_only"],2)
        self.assertEqual(details["tasks"][0]["status"],"quota")
        self.assertEqual(details["events"],[])
        self.assertEqual(details["pages"][0]["state"],"pending")
        self.assertEqual(details["pending_search_exports"],0)
        self.assertFalse(state.get("backup_verified",False))
        self.assertIsNone(state.get("close_receipt"))
        preview=self.shift(action="close")
        self.assertFalse(preview.get("closed",False))
        self.assertEqual(preview["handoff_sha256"],state["handoff_sha256"])
        self.request_set["tasks"][0]["reason"]="corrected"
        self.shift(*preview["append_argv"],action="close",rc=2)
        self.request_set["tasks"][0]["reason"]="reader limit"
        closed=self.shift(*preview["append_argv"],action="close")
        self.assertTrue(closed["backup_verified"] and closed["index_verified"] and closed["closed"])
        pin=closed["close_receipt"]
        original=self.call("project","handoff","--closed-with",pin)
        self.assertTrue(original["current"])
        self.assertFalse(original["research_complete"])
        self.assertEqual(original["handoff"]["tasks"],details["tasks"])
        self.assertEqual(preview["handoff_sha256"],closed["handoff_sha256"])
        self.assertEqual(original["handoff_sha256"],preview["handoff_sha256"])
        self.assertEqual(self.call("project","handoff","--closed-with",pin),original)
        note=dict(id="later",branch="journal",base=0,kind="check",status="active",summary="late report",
                  source="demo",next="review")
        self.cli("store","record","--author","late",data=canonical(note).decode())
        changed=self.call("project","handoff","--closed-with",pin,rc=2)
        self.assertFalse(changed["current"])
        self.assertTrue(changed["historical_close"])
        self.assertEqual(changed["error"],"stale_close")
        self.assertNotIn("handoff",changed)
        latest=self.shift()["handoff"]
        self.assertEqual(latest["pages"][0]["state"],"restart")
        self.assertEqual(latest["unique_cards"],1)
        self.assertEqual(latest["versions"],2)
        self.assertEqual(latest["late_versions"],2)

    def test_receipt_is_not_an_assertion_of_complete_research(self):
        plan=self.call("research","prepare","--claim","C1","--plan-stdin",body=self.plan)
        done=self.call("research","record","--claim","C1","--review",plan["review_sha256"],
                       "--author","writer",body=self.request)
        self.task.update(status="reported",events=[self.event["id"]])
        info=self.shift()["handoff"]
        self.assertEqual(info["tasks"][0]["receipt_state"],"recorded")
        self.assertEqual(info["events"][0]["occurred_at"],self.event["timestamp"])
        self.assertIn("+00:00",info["events"][0]["stored_at"])
        self.assertEqual(info["pending_search_exports"],1)
        self.assertFalse(info["complete"])
        self.assertEqual(self.report()["revision"],done["revision"])
        pending=self.shift(action="close")
        attempt=self.shift(*pending["append_argv"],action="close",rc=2)
        self.assertFalse(attempt["closed"])
        self.assertNotIn("close_receipt",attempt)
        self.request_set["tasks"].append(dict(self.task,id="task2"))
        duplicate=self.shift()["handoff"]
        self.assertEqual(duplicate["task_gaps"],2)
        self.assertEqual([x["receipt_state"] for x in duplicate["tasks"]],["ambiguous"]*2)
        self.assertEqual(duplicate["unassigned_events"],[self.event["id"]])
        self.request_set["tasks"].pop()
        self.task["claim"]="C99"
        self.assertEqual(self.shift()["handoff"]["tasks"][0]["receipt_state"],"unmatched")
        self.task["claim"]="C1"
        self.task["reader"]="other"
        self.assertEqual(self.shift()["handoff"]["tasks"][0]["receipt_state"],"unmatched")

    def test_policy_applies_to_page_metadata_even_for_restart(self):
        for key in ("term","person","path"):
            item=dict(reader="reader",term="test",offset=1,continuation="0"*64)
            item[key]="token=synthetic"
            self.request_set["pages"]=[item]
            self.assertNotIn("synthetic",json.dumps(self.shift(rc=2)))
            self.assertNotIn("handoff",self.shift(action="close",rc=2))

    def cite_prior(self,recorded):
        event,=self.shift()["handoff"]["events"]
        ref=event["reuse_sha256"]
        self.assertRegex(ref or "",r"^[a-f0-9]{64}$")
        self.since=recorded["revision"]
        self.task.update(status="reused",reason="reviewed a retained local result",reuse=[ref],
                         reader=event["reader"])
        self.assert_citation(True)

    def assert_citation(self,current):
        handoff=self.shift()["handoff"]
        self.assertEqual(handoff["events"],[])
        self.assertEqual(handoff["task_gaps"],0 if current else 1)
        self.assertEqual(handoff["tasks"][0]["receipt_state"],"reused" if current else "unmatched")
        self.assertFalse(handoff["complete"] or handoff["coverage_complete"])

    def change_file(self,relative,old,new):
        path=self.work/relative
        original=path.read_bytes()
        self.assertIn(old,original)
        path.write_bytes(original.replace(old,new,1))
        self.cli(*self.manifest(self.report()))

    def before_next_visit(self):
        plan=self.call("research","prepare","--claim","C1","--plan-stdin",body=self.plan)
        done=self.call("research","record","--claim","C1","--review",plan["review_sha256"],
                       "--author","writer",body=self.request)
        self.cite_prior(done)

    def test_local_reuse_does_not_promote_a_partial_index(self):
        self.event.update(method="index",coverage="partial",result="partial",gaps=["originals"])
        self.before_next_visit()
        self.assertEqual(self.shift()["handoff"]["verified_ranges"],0)

    def test_changed_person_requires_review_but_an_unrelated_person_does_not(self):
        self.before_next_visit()
        self.change_file("registers/person-register.csv",b"P3,Three",b"P3,Unrelated")
        self.assert_citation(True)
        self.change_file("registers/person-register.csv",b"P1,One",b"P1,Changed")
        self.assert_citation(False)
        self.change_file("registers/person-register.csv",b"P1,Changed",b"P1,One")
        self.assert_citation(False)

    def test_changed_source_requires_review(self):
        self.before_next_visit()
        self.change_file("registers/artifact-register.csv",b"A1,Doc",b"A1,Correction")
        self.assert_citation(False)

    def create_note(self,text):
        (self.work/"notes.md").write_text(text+"\n",encoding="utf-8")
        self.cli(*self.manifest(self.report()))
        self.rev=self.report()["revision"]

    def test_changed_event_evidence_requires_review(self):
        self.create_note("Original")
        self.event.update(evidence=[dict(key="notes.md",version=self.rev)])
        self.before_next_visit()
        self.change_file("notes.md",b"Original",b"New")
        self.assert_citation(False)

    def test_restored_search_requires_a_continuously_present_origin(self):
        self.create_note(Recovery.note(self,12))
        self.args=["research","recover","--since",str(self.since)]
        row,=self.call(*self.args)["rows"]
        self.event.update(method="pages",gaps=[])
        plan=Recovery.confirm(self,[row["origin"]])
        self.cite_prior(Recovery.confirm(self,[row["origin"]],apply=plan["plan_sha256"]))
        self.change_file("notes.md",b"\n",b"\nUnrelated update\n")
        self.assert_citation(True)
        self.change_file("notes.md",b"demo P1",b"demo P2")
        self.assert_citation(False)
        self.change_file("notes.md",b"demo P2",b"demo P1")
        self.assert_citation(False)

    def test_local_reuse_matches_a_prior_receipt_without_new_events(self):
        plan=self.call("research","prepare","--claim","C1","--plan-stdin",body=self.plan)
        done=self.call("research","record","--claim","C1","--review",plan["review_sha256"],
                       "--author","writer",body=self.request)
        original=self.shift()["handoff"]["events"][0]
        ref=original["reuse_sha256"]
        self.assertRegex(ref,r"^[a-f0-9]{64}$")
        self.task.update(status="reused",reason="local review of the original report",reuse=[ref])
        # A current event cannot also count as an earlier result.
        self.assertEqual(self.shift()["handoff"]["tasks"][0]["receipt_state"],"unmatched")
        self.since=done["revision"]
        review=self.shift()["handoff"]
        self.assertEqual(review["task_gaps"],0)
        self.assertEqual(review["tasks"][0]["receipt_state"],"reused")
        self.assertEqual(review["tasks"][0]["matched"],[self.event["id"]])
        self.assertEqual((review["events"],review["versions"],review["pending_search_exports"]),([],0,1))
        self.assertFalse(review["coverage_complete"])
        for update in (dict(reader="other"),dict(claim="C2"),dict(reuse=["0"*64])):
            with self.subTest(update=update),patch.dict(self.task,update):
                rejected=self.shift()["handoff"]
                self.assertEqual((rejected["task_gaps"],rejected["tasks"][0]["matched"]),(1,[]))
        for update in (dict(events=["fresh"]),dict(reuse=[]),dict(reuse=[ref,ref]),dict(reuse=["bad"]),
                       dict(status="reported"),dict(reason="")):
            with self.subTest(update=update),patch.dict(self.task,update):
                self.assertNotIn("handoff",self.shift(rc=2))
        source=self.work/"registers/claims-register.csv"
        source.write_bytes(source.read_bytes().replace(b"Test",b"Revised"))
        self.cli(*self.manifest(self.report()))
        self.assertEqual(self.shift()["handoff"]["tasks"][0]["receipt_state"],"unmatched")

    def test_stale_question_remains_visible(self):
        import test_research_questions
        helpers=test_research_questions.Questions
        self.invoke=helpers.invoke.__get__(self)
        query=helpers.request_data(self)
        key=helpers.apply(self,"--ask",body=query)["question_id"]
        self.assertEqual(self.shift()["handoff"]["unlinked_questions"][0]["status"],"pending")
        helpers.apply(self,"--link",key,"--claim","C1")
        self.assertFalse(self.shift()["handoff"]["unlinked_questions"])
        source=self.work/"registers/claims-register.csv"
        source.write_bytes(source.read_bytes().replace(b"Test",b"Revised"))
        self.cli(*self.manifest(self.report()))
        row,=self.shift()["handoff"]["unlinked_questions"]
        self.assertEqual((row["key"],row["status"]),("@"+key,"stale"))

    def test_card_arriving_during_last_inventory_invalidates_snapshot(self):
        def hook(app,r):
            load=app.load
            def race(name,root):
                mod=load(name,root)
                if name=="shift_handoff":
                    original=mod.scratch_state
                    calls=0
                    def late(*args):
                        nonlocal calls
                        result=original(*args)
                        calls+=1
                        if calls==2:
                            self.cli("store","record","--author","late",data=canonical(self.card).decode())
                        return result
                    mod.collect.__globals__["scratch_state"]=late
                return mod
            app.load=race
        result=self.interleave(hook,["handoff","--since",str(self.rev)],command="project")
        self.assertNotIn("handoff",result)
        self.assertEqual(result["error"],"revision_changed")

    def test_live_documents_are_rechecked_after_scratch_and_index(self):
        def changed():
            (self.work/"WORKLOG.md").write_bytes(b"changed")
        def late_hook(module,method,after):
            def hook(app,r):
                load=app.load
                def race(name,root):
                    mod=load(name,root)
                    if name==module:
                        fn=getattr(mod,method)
                        calls=0
                        def late(*args,**kw):
                            nonlocal calls
                            result=fn(*args,**kw)
                            calls+=1
                            if calls==after:
                                changed()
                            return result
                        fn.__globals__[method]=late
                        setattr(mod,method,late)
                    return mod
                app.load=race
            return hook
        path=self.work/"WORKLOG.md"
        data=path.read_bytes()
        reply=self.interleave(late_hook("shift_handoff","scratch_state",2),
                              ["handoff","--since",str(self.rev)],command="project")
        self.assertNotIn("handoff",reply)
        path.write_bytes(data)
        preview=self.shift(action="close")
        closed=self.shift(*preview["append_argv"],action="close")
        reply=self.interleave(late_hook("onboard_check","index_status",1),
                              ["handoff","--closed-with",closed["close_receipt"]],command="project")
        self.assertFalse(reply.get("current",False))
        self.assertNotIn("handoff",reply)

    def after_call(self,method,position,write):
        def hook(app,r):
            load=app.load
            calls=0
            def race(name,root):
                mod=load(name,root)
                if name==("shift_handoff" if method=="backup_matches" else "onboard_check"):
                    original=getattr(mod,method)
                    def late(*args,**kw):
                        nonlocal calls
                        result=original(*args,**kw)
                        calls+=1
                        if calls==position:
                            write()
                        return result
                    original.__globals__[method]=late
                    setattr(mod,method,late)
                return mod
            app.load=race
        return hook

    def interrupt_close(self,shift,write,after=None,method="backup_matches"):
        args=["close"]
        if shift:
            args.extend(["--since",str(self.rev)])
        preview=self.call("project",*args)
        hook=self.after_call(method,after or (3 if shift else 2),write)
        state=self.interleave(hook,[*args,*preview["append_argv"]],command="project")
        self.assertFalse(state.get("closed",False))
        self.assertNotIn("handoff",state)
        self.assertNotIn("close_receipt",state)
        return state

    def test_final_pin_excludes_sidecars_arriving_after_hash(self):
        root=self.work/".research-archive"
        before=set(root.glob("snapshot-*.sqlite"))
        def create_journal():
            current,=set(root.glob("snapshot-*.sqlite"))-before
            (root/(current.name+"-journal")).write_bytes(b"unexpected")
        self.interrupt_close(False,create_journal)

    def test_final_index_includes_unmanaged_arrivals(self):
        path=self.work/"new-record.txt"
        state=self.interrupt_close(False,lambda:path.write_bytes(b"late"))
        self.assertFalse(state.get("index_verified",False))
        self.assertEqual(path.read_bytes(),b"late")

    def test_ordinary_close_refuses_late_revision(self):
        def write():
            self.cli("store","record","--author","late",data=canonical(self.card).decode())
        self.interrupt_close(False,write)
        self.assertGreater(self.report()["revision"],self.rev)

    def test_shift_close_refuses_late_revision(self):
        def write():
            self.cli("store","record","--author","late",data=canonical(self.card).decode())
        self.interrupt_close(True,write)
        self.assertGreater(self.report()["revision"],self.rev)

    def test_ordinary_close_rechecks_changed_worklog(self):
        path=self.work/"WORKLOG.md"
        self.interrupt_close(False,lambda:path.write_bytes(b"late"))
        self.assertEqual(path.read_bytes(),b"late")

    def test_receipt_rechecks_index_after_backup_hash(self):
        preview=self.shift(action="close")
        closed=self.shift(*preview["append_argv"],action="close")
        path=self.work/"new-record.txt"
        for method in ("backup_matches","index_status"):
            with self.subTest(method=method):
                hook=self.after_call(method,1,lambda:path.write_bytes(b"arrived during verification"))
                try:
                    state=self.interleave(hook,["handoff","--closed-with",closed["close_receipt"]],command="project")
                    self.assertTrue(path.exists())
                    self.assertFalse(state.get("current",False))
                    self.assertNotIn("handoff",state)
                finally:
                    path.unlink(missing_ok=True)

    def test_ordinary_close_refuses_late_change_after_index(self):
        path=self.work/"new-record.txt"
        path.write_bytes(b"start")
        for change in (lambda:path.write_bytes(b"other"),path.unlink):
            with self.subTest(change=change):
                state=self.interrupt_close(False,change,1,"index_status")
                self.assertFalse(state.get("index_verified",False))
                self.assertEqual(state["next_action"],"review_changed_handoff")

    def test_pending_close_identifies_changed_handoff(self):
        plan=self.call("research","prepare","--claim","C1","--plan-stdin",body=self.plan)
        self.call("research","record","--claim","C1","--review",plan["review_sha256"],
                  "--author","writer",body=self.request)
        def write():
            note=dict(id="late-after-record",branch="journal",base=0,kind="check",status="active",
                      summary="new report",source="demo",next="review")
            self.cli("store","record","--author","late",data=canonical(note).decode())
        state=self.interrupt_close(True,write,2)
        self.assertEqual(state["next_action"],"review_changed_handoff")
        self.assertGreater(self.report()["revision"],state["revision"])

    def test_receipt_requires_one_standalone_snapshot(self):
        preview=self.shift(action="close")
        closed=self.shift(*preview["append_argv"],action="close")
        pin=closed["close_receipt"]
        root=self.work/".research-archive"
        target=json.loads((root/("shift-"+pin+".json")).read_bytes())["backup"]["file"]
        inspect=["project","handoff","--closed-with",pin]
        for extra in ("-wal","-shm","-journal"):
            with self.subTest(extra=extra):
                path=root/(target+extra)
                path.write_bytes(b"")
                try:
                    state=self.call(*inspect,rc=2)
                    self.assertFalse(state.get("current",False) or state.get("backup_verified",False))
                    self.assertNotIn("handoff",state)
                finally:
                    path.unlink()
        (root/"snapshot-0000.sqlite-shm").write_bytes(b"")
        self.assertTrue(self.call(*inspect)["current"])

    def test_lost_backup_while_refreshing_does_not_close(self):
        preview=self.shift(action="close")
        app=SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        r=app.load("research",self.work)
        flow=app.load("project_flow",self.work)
        original=flow.refresh_index
        prior=set(r.ARCH.glob("snapshot-*.sqlite"))
        def lose(*args,**kw):
            ok=original(*args,**kw)
            recent,=set(r.ARCH.glob("snapshot-*.sqlite"))-prior
            recent.unlink()
            return ok
        buf=io.TextIOWrapper(io.BytesIO(json.dumps(self.request_set).encode()))
        args=["close","--since",str(self.since),"--shift-stdin","--json",*preview["append_argv"]]
        with patch.object(sys,"stdin",buf),redirect_stdout(io.StringIO()) as out,buf, \
                patch.object(flow,"refresh_index",lose):
            code=flow.main("project",args,r,app,lambda:None)
        state=json.loads(out.getvalue())
        self.assertEqual(code,2)
        self.assertFalse(state.get("closed",False) or state.get("backup_verified",False))
        self.assertNotIn("close_receipt",state)

    def test_wrong_scratch_or_replaced_unclassified_file_changes_handoff(self):
        def entry(root):
            pin=self.call("store","scratch",root,"--reader","reader")["cleanup_sha256"]
            (root/"unnamed.bin").write_bytes(b"first")
            return dict(reader="reader",path=str(root),receipt=pin)
        a,b=[entry(self.home/name) for name in ("alpha","beta")]
        self.request_set["scratch"]=[a]
        preview=self.shift(action="close")
        self.request_set["scratch"]=[b]
        self.shift(*preview["append_argv"],action="close",rc=2)
        self.request_set["scratch"]=[a]
        (self.home/"alpha"/"unnamed.bin").write_bytes(b"other entry")
        self.shift(*preview["append_argv"],action="close",rc=2)

    def test_scratch_preserves_unregistered_materials(self):
        root=self.home/"first"
        pin=self.call("store","scratch",root,"--reader","reader")["cleanup_sha256"]
        self.request_set["scratch"]=[dict(reader="reader",path=str(root),receipt=pin)]
        raw=b"\x89PNG\r\n\x1a\noriginal"
        (root/"unregistered.png").write_bytes(raw)
        (self.work/"source.png").write_bytes(raw+b"2")
        (root/"copy.png").write_bytes((self.work/"source.png").read_bytes())
        result=self.call("store","scratch",root,"--reader","reader","--receipt",pin,"--inspect","--review-media")
        self.assertEqual((result["media"]["unregistered"],result["media"]["matching_bytes"]),(1,1))
        state=self.shift()
        self.assertNotIn(str(root),json.dumps(state))
        self.assertEqual(state["handoff"]["scratch"][0]["unregistered"],1)
        self.assertFalse(state["handoff"]["complete"])
        preview=self.shift(action="close")
        (root/"second.png").write_bytes(raw)
        self.shift(*preview["append_argv"],action="close",rc=2)
        self.assertEqual((root/"unregistered.png").read_bytes(),raw)

    def test_damaged_close_receipt_and_backup_never_pass(self):
        state=self.shift(action="close")
        closed=self.shift(*state["append_argv"],action="close")
        pin=closed["close_receipt"]
        self.call("project","handoff","--closed-with","0"*64,rc=2)
        path=self.work/".research-archive"/("shift-"+pin+".json")
        data=path.read_bytes()
        path.write_bytes(data+b" ")
        self.call("project","handoff","--closed-with",pin,rc=2)
        path.write_bytes(data)
        (self.work/".research-archive"/json.loads(data)["backup"]["file"]).write_bytes(b"bad")
        self.call("project","handoff","--closed-with",pin,rc=2)


class Contracts(ShiftCase):
    def test_available_checkpoint_contract_never_credits_an_unknown_collector(self):
        import skill_changes
        def compatible(version,mode="compatible"):
            return skill_changes.checkpoint_adapter(dict(mode=mode,baseline=version))
        for v in ("1.91.0","1.92.0","1.93.0"):
            self.assertTrue(compatible(v)["collector_matches"])
        self.assertTrue(compatible("1.89.0","data_compatible")["collector_matches"])
        self.assertFalse(compatible("1.84.0")["collector_matches"])
        self.assertFalse(compatible("1.99.0")["collector_matches"])
        self.assertFalse(compatible("1.91.0","disabled")["collector_matches"])
        actual=self.call("project","open")["checkpoint_adapter"]
        self.assertEqual(actual["schema"],1)
        self.assertFalse(actual["collector_matches"])
        self.assertTrue(actual["local_validation"])
        self.assertFalse(actual["network_authorized"])

    def test_exact_tree_review_bindings_only(self):
        import helper_skills
        root=self.home/"analysis"
        pin=self.call("store","scratch",root,"--reader","auditor")["cleanup_sha256"]
        path="gedcom-working/a.ged"
        raw=b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n1 BIRT\n0 TRLR\n"
        (self.work/path).parent.mkdir(exist_ok=True)
        (self.work/path).write_bytes(raw)
        artifact=b"synthetic stdout\n"
        (root/"result.txt").write_bytes(artifact)
        outcomes=dict(schema=2,tree_sha256=digest(raw),method_sha256="b"*64,conditions_sha256="c"*64,
                      modules={name:0 for name in helper_skills.ANALYZER_MODULES},
                      report=dict(name="result.txt",sha256=digest(artifact)))
        base=["project","helpers","--tree-check",path,digest(raw),"--scratch",root,
              "--receipt",pin,"--reader","auditor","--method-sha256","b"*64,"--conditions-sha256","c"*64]
        def run(*extra,body=None,rc=0,profile=False):
            return self.call(*base,*extra,body=outcomes if body is None else body,rc=rc,profile=profile)
        snap=run()
        self.assertFalse(snap["reused"] or snap["executed_by_kit"] or snap["verified_by_kit"])
        check=["--reuse-check",snap["check_sha256"]]
        self.assertTrue(run(*check,profile=True)["reused"])
        for field in ("method_sha256","conditions_sha256","tree_sha256"):
            self.assertFalse(run(*check,body=dict(outcomes,**{field:"d"*64}),rc=2)["reused"])
        for m in ({},dict(outcomes["modules"],births=0),dict(outcomes["modules"],validate_dates=1)):
            self.assertFalse(run(*check,body=dict(outcomes,modules=m),rc=2)["reused"])
        base[-1]="e"*64
        self.assertFalse(run(*check,body=dict(outcomes,conditions_sha256=base[-1]),rc=2)["reused"])
        base[-1]="c"*64
        (root/"result.txt").write_bytes(artifact+b"changed")
        self.assertFalse(run(*check,rc=2)["reused"])
        (root/"result.txt").write_bytes(artifact)
        (self.work/path).write_bytes(raw.replace(b"One",b"Two"))
        state=run(*check,rc=2)
        self.assertFalse(state["reused"])
        self.assertNotIn(path,json.dumps(state))


class SameVisit(ShiftCase):
    def preview(self,after_drift=None,action="close"):
        app=SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        r=app.load("research",self.work)
        flow=app.load("project_flow",self.work)
        original=r.drift
        def drift(*args):
            result=original(*args)
            if after_drift:
                after_drift()
            return result
        r.drift=drift
        with patch.object(r,"verify_snapshot",wraps=r.verify_snapshot) as verified, \
                redirect_stdout(io.StringIO()) as out:
            code=flow.main("project",[action,"--json"],r,app,lambda:None)
        return code,json.loads(out.getvalue()),verified.call_count

    def test_share_only_one_clean_sqlite_transaction_for_close_preview(self):
        code,state,count=self.preview()
        self.assertEqual((code,state["revision"],count),(0,self.rev,1))
        self.assertFalse(state.get("closed",False))

    def test_close_rechecks_bytes_membership_and_other_writer_in_same_visit(self):
        def changed(path):
            def write():
                path.write_bytes(b"edited")
            return write
        worklog=self.work/"WORKLOG.md"
        archive=self.work/".research-archive"/"markdown-initial.zip"
        import zipfile
        for path in (worklog,self.work/"new.md",archive):
            raw=path.read_bytes() if path.exists() else None
            try:
                code,state,_=self.preview(changed(path))
                self.assertNotEqual(code,0)
                self.assertNotIn("append_argv",state)
            except zipfile.BadZipFile:
                self.assertEqual(path,archive)
            finally:
                path.unlink() if raw is None else path.write_bytes(raw)
        for action in ("close","open"):
            def record():
                note=dict(id="late-"+action,branch="journal",base=0,kind="check",status="active",
                          summary="late report",source="demo",next="review")
                self.cli("store","record","--author","late",data=canonical(note).decode())
            code,state,_=self.preview(record,action)
            self.assertEqual((code,state["revision"]),(2,self.report()["revision"]))
            self.assertEqual(state["error" if action=="close" else "next_action"],"revision_changed")
            self.assertNotIn("append_argv",state)

    def test_catalog_keeps_exact_path_filters_and_full_walks(self):
        app=SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        idx=app.load("local_index",self.work)
        folder=self.work/"source files"
        folder.mkdir()
        names=[".hidden.txt","one.bak-123.txt","note.TXT","a..md","Отчёт.MARKDOWN","other.exe"]
        for name in names:
            (folder/name).write_bytes(b"good")
        def see(**kw):
            return {k for k,_ in idx.inventory(start=folder,**kw) if k.startswith("source files/")}
        self.assertEqual(see(),{"source files/note.TXT","source files/a..md"})
        self.assertEqual(see(include_markdown=True),see()|{"source files/Отчёт.MARKDOWN"})
        (folder/"note.TXT").unlink()
        self.assertEqual(see(),{"source files/a..md"})

    def test_changed_archive_and_marker_cannot_replace_the_database_baseline(self):
        import zipfile
        def change():
            app=SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
            r=app.load("research",self.work)
            with zipfile.ZipFile(r.ZIP,"w") as archive:
                archive.writestr("WORKLOG.md",b"different baseline")
            (self.work/app.MARK).write_bytes(app.manifest(r))
        code,state,_=self.preview(change)
        self.assertEqual((code,state["error"]),(2,"inventory_changed"))
        self.assertNotIn("append_argv",state)

    def test_only_exact_source_bytes_can_share_compilation(self):
        app=SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        first=app.load("local_index",self.work)
        first.DOCS["private"]="private"
        second=app.load("local_index",self.home)
        self.assertNotIn("private",second.DOCS)
        self.assertEqual(second.ROOT,self.home)
        self.assertIsNot(first,second)
        self.assertIs(first.inventory.__code__,second.inventory.__code__)
        self.assertIsNot(app._program("source.py",b"x=1"),app._program("source.py",b"x=2"))
        with self.assertRaises(ValueError):
            app.load("../outside",self.work)


class ExitCodes(unittest.TestCase):
    def test_published_example_preserves_each_exit_and_both_streams(self):
        import subprocess
        import tempfile
        from pathlib import Path
        def program(guide):
            raw=(test_case.CODE/guide).read_text(encoding="utf-8").split("<!-- checked-json -->\n"+"\x60"*3+"python\n")
            self.assertEqual(len(raw),2)
            return raw[1].split("\n"+"\x60"*3,1)[0]
        snippet=program("GUIDE.en.md")
        self.assertEqual(snippet,program("GUIDE.md"))
        self.assertEqual(digest(snippet.encode()),"265112469373c093f0f845ba94b3a3c202922e08e05ef9a90f2a631754ae74de")
        ns={}
        exec(compile(snippet,"checked-json example","exec"),ns)
        ok=b'{"schema":1,"ready":true,"local_ready":true}'
        def request(root,rc,out,err):
            def run(args,**kw):
                self.assertIs(kw["shell"],False)
                self.assertEqual(args[:5],[sys.executable,"-IB","-X","utf8","trusted.py"])
                kw["stdout"].write(out)
                kw["stderr"].write(err)
                return subprocess.CompletedProcess(args,rc)
            with patch.object(subprocess,"run",run):
                return ns["checked_json"]("trusted.py",["project","open","--json"],root,
                                          lambda r:r["ready"] is True and r["local_ready"] is True)
        for rc,out,err in ((2,ok,b"hold"),(1,ok,b""),(0,ok,b"STOP: busy\n"),
                           (0,b"STOP: incomplete",b""),(0,ok,b"progress\n STOP\n"),
                           (0,b'{"schema":1,"ready":true,"state":"STOP"}',b""),
                           (0,b'{"schema":1,"ready":true,"error":"unknown"}',b""),
                           (0,b'{"schema":1,"ready":false,"ready":true}',b""),
                           (0,b'{"schema":1,"ready":false}',b""),(0,ok[:-2],b""),
                           (0,b'{"schema":1,"ready":"false","local_ready":true}',b""),
                           (0,b'{"schema":1,"ready":true,"local_ready":1}',b""),
                           (0,b'{"ready":true}',b""),(0,b"",b""),(0,b'[]',b"")):
            with self.subTest(rc=rc,out=out),tempfile.TemporaryDirectory() as root:
                with self.assertRaises(SystemExit) as exc:
                    request(root,rc,out,err)
                self.assertEqual(exc.exception.code,rc or 1)
                target,=Path(root).iterdir()
                self.assertEqual((target/"stderr").read_bytes(),err)
                self.assertEqual((target/"stdout").read_bytes(),out)
                self.assertEqual((target/"exit-code").read_text(),str(rc))
                if os.name=="posix":
                    self.assertTrue(all(not path.stat().st_mode & 0o077 for path in (target,*target.iterdir())))
        with tempfile.TemporaryDirectory() as root:
            self.assertTrue(request(root,0,ok,b"")["ready"])
