"""Synthetic, independent shifts. Never open a user's project or contact a service."""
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
