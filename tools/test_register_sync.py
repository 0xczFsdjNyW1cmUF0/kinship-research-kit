"""Offline agreement of synthetic skill registers."""
import json
import shutil
import unittest

import test_case


class RegisterSync(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli
    inspect = test_case.Exchange.inspect
    create = test_case.Exchange.create

    def sync(self, *args, **kwargs):
        return json.loads(self.cli("sync-registers", "--json", *args, **kwargs))

    def test_request_journals_are_scoped_pinned_and_sealed(self):
        second = self.src/"another"
        (second/"registers").mkdir(parents=True)
        for name in test_case.TABLES:
            shutil.copyfile(self.src/name,second/"registers"/name)
        fixture = test_case.RequestJournal
        one = fixture.write_journal(self.src)
        two = fixture.write_journal(second,events=fixture.events.replace("PrivateDistrict","OtherDistrict"))
        args = ("--all","--into",self.w)
        preview = self.sync(*args,root=self.src)
        self.assertEqual(preview["inventory"]["files"],12)
        self.assertNotIn("PrivateDistrict",str(preview))
        before = two.read_bytes()
        two.write_bytes(before.replace(b"alpha",b"delta"))
        self.cli("sync-registers","--json",*args,"--apply",preview["plan_sha256"],root=self.src,ok=False)
        self.assertFalse(self.w.exists())
        two.write_bytes(before)
        result = self.sync(*args,"--apply",preview["plan_sha256"],root=self.src,profile=True)
        sealed = (*args,"--verify",result["receipt_sha256"])
        self.assertTrue(self.sync(*sealed,root=self.src)["preservation_verified"])
        for i,path in enumerate((one,two),1):
            root = self.w/f"group-{i:04d}"
            self.assertEqual((root/fixture.name).read_bytes(),path.read_bytes())
            self.assertEqual(json.loads(self.cli("case","audit","--json",root=root))["requests"]["events"],3)
        (self.w/"group-0001"/fixture.name).write_bytes(two.read_bytes())
        self.cli("sync-registers","--json",*sealed,root=self.src,ok=False)

    def test_conflicting_roots_never_share_a_request_journal(self):
        (self.src/"registers").mkdir()
        for name in test_case.TABLES:
            shutil.copyfile(self.src/name,self.src/"registers"/name)
        fixture = test_case.RequestJournal
        fixture.write_journal(self.src)
        self.cli("sync-registers","--json","--all","--into",self.w,root=self.src,ok=False)
        self.assertFalse(self.w.exists())

    def test_scoped_archive_inventory_and_preservation(self):
        self.create()
        table = "person-register.csv"
        for label in ("before", "skills/example", "originals", "work-tmp", "node_modules"):
            directory = self.w / "PrivateLocation" / label
            directory.mkdir(parents=True)
            shutil.copyfile(self.w / "registers" / table, directory / table)
        summary = json.loads(self.cli("project", "open", "--brief", "--json"))
        detail = summary["register_inventory"]
        self.assertEqual(detail["eligible_archives"], 2)
        self.assertNotIn("PrivateLocation", str(summary))
        target = self.home / "all"
        args = ("--all", "--include-archives", "--into", target, "--brief")
        preview = self.sync(*args, profile=True)
        self.assertNotIn("PrivateLocation", str(preview))
        self.assertEqual(preview["inventory"]["files"], 7)
        self.assertEqual(preview["inventory"]["included_archives"], 2)
        self.assertFalse(preview["preservation_verified"])
        held = self.w/"PrivateLocation"/"before"/table
        original = held.read_bytes()
        held.write_bytes(original.replace(b"One", b"PrivateOther"))
        refusal = self.sync(*args, "--apply", preview["plan_sha256"], ok=False)
        self.assertFalse(target.exists())
        self.assertNotIn("Private", str(refusal))
        held.write_bytes(original)
        result = self.sync(*args, "--apply", preview["plan_sha256"], ok=False)
        self.assertTrue(result["preservation_verified"])
        self.assertFalse(result["ready"])
        self.assertEqual(result["review_groups"], 2)
        verified = self.sync(*args, "--verify", result["receipt_sha256"], ok=False)
        self.assertEqual(result["inventory"],verified["inventory"])
        self.assertTrue(verified["preservation_verified"])
        self.assertNotIn("PrivateLocation", str(verified))
        self.assertNotIn("groups", verified)
        self.assertIn("review", verified)

    def test_archive_review_triage(self):
        self.create()
        backup = self.w / "backup-1"
        backup.mkdir()
        name = "person-register.csv"
        data = (self.w/"registers"/name).read_bytes()
        (backup/name).write_bytes(data.replace(b"Two", b"Other")+b"P3,Third,A1\r\n")
        folder = self.w / "Legacy"
        folder.mkdir()
        (folder/"search-log.csv").write_bytes(b"timestamp,action_id,action,operator,lang,url,query,method\n"
            b"2020-03-01T10:12:34Z,abc,read,user,ru,https://example.invalid/,abc,GET\n"
            b"not,a,search\n2020-03-02T10:12:34Z,abc,read,user\n")
        plan = self.sync("--all","--into",self.home/"groups","--brief")
        self.assertFalse(plan["preservation_verified"])
        review = plan["review"]
        self.assertEqual((review["changed_ids"],review["other_rows"]), (1,1))
        self.assertEqual((review["converted_rows"],review["unparsed_rows"]), (1,2))
        self.assertEqual(review["dated_fragments"],1)
        self.assertEqual(review["other_fragments"],1)
        self.assertFalse(review["coverage_inferred"])

    def test_receipt_must_differ_only_in_skill(self):
        import runpy
        api = runpy.run_path(str(test_case.CODE/"tools/register_groups.py"))
        changed,encode = api["only_skill_changed"],api["encode"]
        def receipt(skill="a"*64,folder=1):
            return encode(dict(schema=1,created={"folder":folder},plan={"skill_sha256":skill}))
        current = receipt()
        self.assertTrue(changed(receipt("b"*64),current))
        for data in (current,receipt("b"*64,2),receipt("wrong"),receipt(None),
                     b"{}",b"truncated",receipt("b"*64)+b"\n"):
            self.assertFalse(changed(data,current))

    def test_select_one(self):
        second = self.src/"Второе дело"/"registers"
        second.mkdir(parents=True)
        for name in test_case.TABLES:
            shutil.copyfile(self.src/name, second/name)
        path = second/"person-register.csv"
        path.write_bytes(path.read_bytes().replace(b"One", b"Another"))
        args = ("--into", self.w)
        report = self.sync(*args, root=self.src, ok=False)
        self.assertEqual(report["next_action"], "select_group")
        args += ("--group", "Второе дело/registers")
        pin = self.sync(*args, root=self.src, profile=True)["plan_sha256"]
        self.sync(*args, "--apply", pin, root=self.src, profile=True)
        self.assertEqual(path.read_bytes(), (self.w/"registers"/path.name).read_bytes())
        self.assertTrue(self.sync()["cards_v2"])
        self.assertTrue(self.sync()["ready"])
        self.assertFalse((self.src/".toolkit-v1").exists())

    def test_edited(self):
        self.create()
        rev = self.sync()["revision"]
        path = self.w/"registers/person-register.csv"
        path.write_bytes(path.read_bytes().replace(b"One", b"First"))
        preview = self.sync()
        self.assertFalse(preview["written"])
        self.assertEqual(preview["revision"], rev)
        path.write_bytes(path.read_bytes().replace(b"First", b"Updated"))
        self.sync("--apply", preview["plan_sha256"], ok=False)
        plan = self.sync(profile=True)
        self.assertEqual(plan["revision"], rev)
        result = self.sync("--apply", plan["plan_sha256"], profile=True)
        self.assertTrue(result["written"])
        self.assertGreater(result["revision"], rev)
        self.assertTrue(self.sync()["ready"])
        path.unlink()
        self.assertFalse(self.sync(ok=False)["ready"])

    def indexed_case(self):
        self.create()
        self.cli("index","refresh","--initialize")
        return self.w/".local-index/catalog.sqlite"

    def test_existing_index(self):
        index = self.indexed_case()
        before = index.read_bytes()
        path = self.w/"registers/person-register.csv"
        path.write_bytes(path.read_bytes().replace(b"One", b"Updated"))
        args = ("project","open","--json")
        preview = json.loads(self.cli(*args,ok=False))
        self.cli(*args,"--apply","0"*64,ok=False)
        self.assertEqual(index.read_bytes(),before)
        report = json.loads(self.cli(*args,*preview["append_argv"],profile=True))
        self.assertTrue(report["index_verified"] and report["written"])
        self.assertTrue(json.loads(self.cli(*args))["index_verified"])
        self.assertIn("Updated",self.cli("index","card","Updated"))

    def test_index_first_optional_history(self):
        index = self.indexed_case()
        args = ("project","open","--json")
        before = json.loads(self.cli(*args))
        self.assertTrue(before["index_verified"])
        saved = index.read_bytes()
        (self.w/"registers/claims-history.csv").write_bytes(b"claim_id,seq,text\nC1,1,prior\n")
        preview = json.loads(self.cli(*args,ok=False))
        self.assertEqual(index.read_bytes(),saved)
        result = json.loads(self.cli(*args,*preview["append_argv"],profile=True))
        self.assertTrue(result["written"] and result["index_verified"])
        self.assertGreater(result["revision"],before["revision"])
        self.assertTrue(json.loads(self.cli(*args))["index_verified"])
        self.assertIn("claims-history.csv",self.cli("index","find","claims-history.csv"))

    def test_index_missing_optional_source(self):
        from contextlib import closing
        import sqlite3
        index = self.indexed_case()
        with closing(sqlite3.connect(index)) as db:
            self.assertEqual(db.execute("delete from sources where kind='people'").rowcount,1)
            db.commit()
        damaged = index.read_bytes()
        (self.w/"registers/claims-history.csv").write_bytes(b"claim_id,seq,text\nC1,1,prior\n")
        args = ("project","open","--json")
        preview = json.loads(self.cli(*args,ok=False))
        result = json.loads(self.cli(*args,*preview["append_argv"],ok=False))
        self.assertTrue(result["written"])
        self.assertFalse(result["index_verified"] or result["ready"])
        self.assertEqual(result["next_action"],"check_index")
        self.assertEqual(index.read_bytes(),damaged)

    def test_index_preserves_unapproved_register(self):
        from hashlib import sha256
        index = self.indexed_case()
        saved = index.read_bytes()
        path = self.w/"registers/person-register.csv"
        path.write_bytes(path.read_bytes().replace(b"One", b"NotYetApproved"))
        note = self.w/"reviewed.md"
        note.write_bytes(b"First")
        def file_args(file):
            return ("--file",file.relative_to(self.w).as_posix(),sha256(file.read_bytes()).hexdigest())
        def command():
            return ("store","import","--author","tester","--base",self.cli("store","status").split()[1])
        message = self.cli(*command(),*file_args(note),ok=False)
        self.assertIn("written=true",message)
        self.assertIn("index_verified=false",message)
        self.assertEqual(index.read_bytes(),saved)
        self.assertIn("stale registry",self.cli("index","card","NotYetApproved",ok=False))
        note.write_bytes(b"Second")
        self.cli(*command(),*file_args(note),*file_args(path),profile=True)
        self.cli("store","verify","--live")
        self.assertIn("NotYetApproved",self.cli("index","card","NotYetApproved"))

    def test_index_late_edit_rolls_back(self):
        from contextlib import closing
        import runpy
        path = self.indexed_case()
        saved = path.read_bytes()
        idx = runpy.run_path(str(test_case.CODE/"toolkit.py"))["load"]("local_index",self.w)
        key = "registers/person-register.csv"
        person = self.w/key
        def edit_after_check(inputs):
            data = person.read_bytes()
            self.assertEqual(inputs[key],idx.sha(data))
            person.write_bytes(data.replace(b"One",b"LateEdit"))
        with closing(idx.open_private_db(path,"rw")) as db:
            with self.assertRaisesRegex(ValueError,"changed before commit"):
                idx.refresh(db,check_sources=edit_after_check)
        self.assertEqual(path.read_bytes(),saved)

    def test_partial_sync_missing_catalog(self):
        index = self.indexed_case()
        index.rename(self.home/"preserved.sqlite")
        path = self.w/"registers/person-register.csv"
        path.write_bytes(path.read_bytes().replace(b"One", b"Updated"))
        args = ("project","open","--json")
        preview = json.loads(self.cli(*args,ok=False))
        report = json.loads(self.cli(*args,*preview["append_argv"],ok=False))
        self.assertTrue(report["written"])
        self.assertFalse(report["ready"] or report["index_verified"])
        self.assertEqual(report["next_action"],"check_index")
        self.assertEqual(report["revision"],self.sync()["revision"])
        self.assertFalse(index.exists())

    def test_loss(self):
        self.create()
        path = self.w/"registers/artifact-register.csv"
        path.write_bytes(path.read_bytes().replace(b",extra", b"").replace(b',"a,b"', b""))
        report = self.sync(ok=False)
        self.assertTrue(report["preview"]["loss_sha256"])
        self.assertIsNone(report["plan_sha256"])

    def test_isolate_from_existing(self):
        self.create()
        rev = self.sync()["revision"]
        for layout in ("other/registers", "."):
            folder = self.w/layout
            folder.mkdir(parents=True, exist_ok=True)
            for name in test_case.TABLES:
                shutil.copyfile(self.src/name, folder/name)
            path = folder/"person-register.csv"
            path.write_bytes(path.read_bytes().replace(b"One", b"Another"))
            into = self.home/("flat" if layout == "." else "nested")
            args = ("--group", layout, "--into", into)
            self.assertEqual(self.sync(ok=False)["next_action"], "select_group")
            preview = self.sync(*args)
            self.assertEqual(preview["scope"],"registers_only")
            self.assertFalse(preview["other_materials_included"])
            pin = preview["plan_sha256"]
            self.sync(*args, "--apply", pin)
            self.assertEqual(path.read_bytes(), (into/"registers"/path.name).read_bytes())
            self.assertEqual(self.sync("--group", "registers")["revision"], rev)
            self.assertNotEqual(path.read_bytes(), (self.w/"registers"/path.name).read_bytes())

    def test_partial_parent(self):
        for marker in (".local-index",".research-archive"):
            parent = self.home/marker[1:]
            (parent/marker).mkdir(parents=True)
            out = parent/"new"
            report = self.sync("--into",out,root=self.src,ok=False)
            self.assertFalse(report["written"])
            self.assertFalse(out.exists())

    def test_historical_materials_require_an_unmarked_source_root(self):
        active = self.src/"registers"
        active.mkdir()
        for name in test_case.TABLES:
            (self.src/name).rename(active/name)
        prior = self.src/"older"/"collection"/"registers"
        shutil.copytree(active,prior)
        (prior.parent/"text.txt").write_bytes(b"local note")
        args = ("--all","--into",self.w,"--recover-from","older/collection/registers")
        self.assertIn("historical_recovery",self.sync(*args,root=self.src))
        for root in (prior,prior.parent,prior.parent.parent):
            marker = root/".krk-collection.json"
            marker.write_bytes(b"{}")
            self.cli("sync-registers","--json",*args,root=self.src,ok=False)
            self.assertFalse(self.w.exists())
            marker.unlink()

    def test_historical_materials(self):
        from hashlib import sha256
        active = self.src/"registers"
        active.mkdir()
        for name in test_case.TABLES:
            (self.src/name).rename(active/name)
        data = b"reviewed text"
        digest = sha256(data).hexdigest()
        record = active/"artifact-register.csv"
        record.write_bytes(record.read_bytes().replace(b",extra",b",sha256").replace(b'"a,b"',digest.encode()))
        old = self.src/"history"
        shutil.copytree(active,old)
        (old/"renamed.txt").write_bytes(data)
        (old/"tool.py").write_bytes(data)
        (old/"own.ged").write_bytes(b"0 TRLR")
        for marker in (".krk-collection.json","other.ged"):
            nested = old/("nested"+marker)
            nested.mkdir()
            (nested/marker).write_bytes(b"untrusted")
            (nested/"renamed.txt").write_bytes(data)
        (self.src/"elsewhere.txt").write_bytes(data)
        args = ("--all","--into",self.w,"--recover-from","history")
        preview = self.sync(*args,root=self.src)
        self.assertFalse(preview["materials_transferred"])
        files = preview["historical_recovery"]["materials"]
        self.assertEqual([x["path"] for x in files],["history/renamed.txt"])
        with_pin = record.read_bytes()
        record.write_bytes(with_pin.replace(digest.encode(),b""))
        historical = self.sync(*args,root=self.src)["historical_recovery"]
        self.assertEqual(historical["materials"][0]["matches"]["A1"],
                         dict(basis="historical_sha256",state="review_candidate"))
        record.write_bytes(with_pin)
        claims = old/"claims-register.csv"
        original = claims.read_bytes()
        claims.write_bytes(original.replace(b"Test",b"Other"))
        self.cli("sync-registers","--json",*args,root=self.src,ok=False)
        claims.write_bytes(original)
        (old/"renamed.txt").write_bytes(b"changed")
        self.cli("sync-registers","--json",*args,"--apply",preview["plan_sha256"],root=self.src,ok=False)
        self.assertFalse(self.w.exists())
        (old/"renamed.txt").write_bytes(data)
        result = self.sync(*args,"--apply",preview["plan_sha256"],root=self.src,ok=False)
        self.assertTrue(result["materials_transferred"])
        self.assertFalse(result["ready"])
        self.assertTrue(result["registers_verified"])
        recovered = self.w/"recovery"/(digest+".data")
        self.assertEqual(recovered.read_bytes(),data)
        recovered.write_bytes(b"tamper")
        self.assertIn("STOP",self.cli("sync-registers","--json",*args,"--verify",result["receipt_sha256"],root=self.src,ok=False))

    def test_legacy_search_conversion(self):
        import csv
        fixture = test_case.RequestJournal
        journal = fixture.write_journal(self.src)
        original = journal.read_bytes()
        log = self.src/"search-log.csv"
        raw = ('search_id,date,query,result_status,artifact_ids,notes\r\n'
               'L1,1900,"Иван, Пётр",negative,A1,"first\r\nsecond"\r\n'
               'query,returned_count,urls,assessment\r\n'
               'Пётр,0,,uncertain\r\n'
               '2024-01-02T03:04:05Z,ru,https://example.invalid/,a.txt\r\n'
               'opaque,row\r\n').encode("utf-8-sig")
        log.write_bytes(raw)
        args = ("--all","--into",self.w)
        preview = self.sync(*args,root=self.src)
        group, = preview["groups"]
        conversion = group["search_conversion"]
        self.assertEqual((conversion["converted"],conversion["unparsed"]), (3,1))
        self.assertFalse(conversion["coverage_complete"])
        self.assertTrue(conversion["importable"])
        self.assertIn("converted/"+fixture.name,group["derived"])
        journal.write_bytes(original.replace(b",A1,",b",A9,"))
        issue = self.sync(*args,root=self.src)["groups"][0]
        self.assertFalse(issue["search_conversion"]["importable"])
        self.assertNotIn("converted/"+fixture.name,issue["derived"])
        journal.write_bytes(original)
        log.write_bytes(raw.replace(b",A1,",b",A9,"))
        self.assertFalse(self.sync(*args,root=self.src)["groups"][0]["search_conversion"]["importable"])
        self.cli("sync-registers","--json",*args,"--apply",preview["plan_sha256"],root=self.src,ok=False)
        self.assertFalse(self.w.exists())
        log.write_bytes(raw)
        report = self.sync(*args,"--apply",preview["plan_sha256"],root=self.src,profile=True,ok=False)
        verify = (*args,"--verify",report["receipt_sha256"])
        self.assertTrue(self.sync(*verify,root=self.src,ok=False)["registers_verified"])
        folder = self.w/group["destination"]
        self.assertEqual((folder/"search-log.csv.data").read_bytes(),raw)
        self.assertEqual(json.loads((folder/"search-log.unparsed.jsonl").read_bytes())["raw"],"opaque,row\r\n")
        converted = folder/"converted"/log.name
        with converted.open(encoding="utf-8",newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(rows[0]["notes"],"first\r\nsecond")
        self.assertEqual(rows[0]["research_goal"],"Иван, Пётр")
        self.assertEqual(rows[1]["result_status"],"")
        self.assertEqual(rows[2]["file"],"a.txt")
        report = json.loads(self.cli("case","inspect",converted.parent,"--json",root=self.src))
        self.assertEqual(report["requests"]["events"],3)
        preserved = converted.parent/fixture.name
        self.assertEqual(preserved.read_bytes(),original)
        preserved.write_bytes(original.replace(b"alpha",b"delta"))
        self.assertIn("STOP",self.cli("sync-registers","--json",*verify,root=self.src,ok=False))
        preserved.write_bytes(original)
        extra = preserved.parent/"unreviewed.txt"
        extra.write_text("extra")
        self.assertIn("STOP",self.cli("sync-registers","--json",*verify,root=self.src,ok=False))
        extra.unlink()
        converted.write_bytes(raw)
        self.assertIn("STOP",self.cli("sync-registers","--json",*verify,root=self.src,ok=False))

    def test_partial_history_keeps_malformed_journal_inert(self):
        root = self.src/"backup-1"
        journal = test_case.RequestJournal.write_journal(root)
        journal.write_bytes(b"bad header\nPrivateDistrict\n")
        name = "person-register.csv"
        shutil.copyfile(self.src/name,root/name)
        args = ("--all","--into",self.w)
        preview = self.sync(*args,root=self.src)
        group = next(g for g in preview["groups"] if g["directory"]=="backup-1")
        self.assertEqual(group["historical"]["classification"],"partial")
        self.assertNotIn("PrivateDistrict",str(preview))
        result = self.sync(*args,"--apply",preview["plan_sha256"],root=self.src,ok=False)
        self.assertTrue(self.sync(*args,"--verify",result["receipt_sha256"],root=self.src,
                                  ok=False)["preservation_verified"])
        kept = self.w/group["destination"]/"request-register.csv.data"
        self.assertEqual(kept.read_bytes(),journal.read_bytes())

    def test_historical_rows(self):
        name = "person-register.csv"
        active = self.src/"other"/"registers"
        active.mkdir(parents=True)
        for table in test_case.TABLES:
            shutil.copyfile(self.src/table,active/table)
        data = (active/name).read_bytes().replace(b"One",b"Local")
        (active/name).write_bytes(data)
        for leaf,source in (("before",data),("backup-1",data.splitlines(True)[0]),
                            ("backups/v2",data.replace(b"Two",b"Prior")+b"P3,Three,A1\r\nP3,Three,A1\r\n")):
            folder = active.parent/leaf
            folder.mkdir(parents=True)
            (folder/name).write_bytes(source)
        args = ("--all","--into",self.w,"--include-group","other/before")
        preview = self.sync(*args,root=self.src)
        groups = {g["directory"]:g for g in preview["groups"]}
        self.assertEqual(groups["other/before"]["historical"]["classification"],"predecessor")
        self.assertEqual(groups["other/backup-1"]["historical"]["classification"],"empty")
        group = groups["other/backups/v2"]
        self.assertEqual(group["historical"]["baseline"],"other/registers")
        self.assertEqual(group["historical"]["unique"],2)
        report = self.sync(*args,"--apply",preview["plan_sha256"],root=self.src,ok=False)
        path = self.w/group["destination"]/"historical-unique.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        self.assertEqual([x["row"]["preferred_label"] for x in rows],["Prior","Three"])
        self.assertEqual(rows[1]["lines"],[4,5])
        verify = (*args,"--verify",report["receipt_sha256"])
        self.assertTrue(self.sync(*verify,root=self.src,ok=False)["registers_verified"])
        path.write_bytes(b"")
        self.assertIn("STOP",self.cli("sync-registers","--json",*verify,root=self.src,ok=False))

    def test_isolated_legacy_and_ambiguous_baseline(self):
        # A flat and a nested active layout at the same boundary are ambiguous.
        active = self.src/"registers"
        active.mkdir()
        for table in test_case.TABLES:
            shutil.copyfile(self.src/table,active/table)
        old = self.src/"backup"
        old.mkdir()
        (old/"person-register.csv").write_bytes(b"person_id,preferred_label\nP1,Old\n")
        log = old/"search-log.csv"
        log.write_bytes(b"2024-01-02T03:04:05Z,ru,https://example.invalid/,a.txt\n"
                        b"unknown,shape,here,too\n" b'"unclosed\n')
        args = ("--all","--into",self.w)
        preview = self.sync(*args,root=self.src)
        group = next(g for g in preview["groups"] if g["directory"]=="backup")
        self.assertIsNone(group["historical"]["baseline"])
        self.assertIsNone(group["historical"]["unique"])
        self.assertEqual(group["historical"]["classification"],"partial")
        self.assertEqual(group["search_conversion"]["formats"],{"download":1})
        self.assertEqual(group["search_conversion"]["unparsed"],2)
        self.assertEqual(set(group["derived"]),{"search-log.converted.csv","search-log.unparsed.jsonl"})

    def test_action_history_without_header(self):
        import csv
        log = self.src/"search-log.csv"
        action = '2026-12-17T01:32:11+02:00,R2-0131,open,Codex,ru,https://example.test/abc/,"query, x",GET\n'
        unknown = 'fragment,of,unknown,size\n'
        log.write_bytes((action+unknown+action).encode())
        args = ("--all","--into",self.w)
        preview = self.sync(*args,root=self.src)
        group, = preview["groups"]
        conversion = group["search_conversion"]
        self.assertEqual(conversion["formats"],{"action":2})
        self.assertFalse(conversion["coverage_complete"] or conversion["importable"])
        self.assertEqual(conversion["unparsed"],1)
        self.sync(*args,"--apply",preview["plan_sha256"],root=self.src,ok=False)
        folder = self.w/group["destination"]
        with (folder/"search-log.converted.csv").open(newline="",encoding="utf-8") as stream:
            first,second = csv.DictReader(stream)
        self.assertEqual(first["action_id"],"R2-0131")
        self.assertEqual(first["query"],"query, x")
        self.assertEqual(first["result_status"],"")
        self.assertNotEqual(first["search_id"],second["search_id"])
        self.assertEqual(json.loads((folder/"search-log.unparsed.jsonl").read_bytes())["raw"],unknown)
        log.write_bytes(unknown.encode())
        self.assertEqual(self.sync(*args[:-1],self.home/"other",root=self.src)["groups"][0]
                         ["search_conversion"]["unparsed"],1)

    def test_nearest_archived_case(self):
        name = "person-register.csv"
        local = self.src/"backup/family2"
        active = local/"registers"
        active.mkdir(parents=True)
        for table in test_case.TABLES:
            shutil.copyfile(self.src/table,active/table)
        (active/name).write_bytes((active/name).read_bytes().replace(b"One",b"Local"))
        for path in (local/"snapshot", self.src/"coordination/before"):
            path.mkdir(parents=True)
            shutil.copyfile(active/name,path/name)
        args = ("--all","--into",self.w,"--include-group","coordination/before")
        def plan():
            return {g["directory"]:g.get("historical") for g in self.sync(*args,root=self.src)["groups"]}
        groups = plan()
        self.assertEqual(groups["backup/family2/snapshot"]["baseline"],"backup/family2/registers")
        self.assertEqual(groups["backup/family2/snapshot"]["classification"],"predecessor")
        self.assertEqual(groups["coordination/before"]["baseline"],".")
        staging = self.src/"coordination/stage"
        shutil.copytree(active,staging)
        self.assertEqual(plan()["coordination/before"]["baseline"],"coordination/stage")
        shutil.copyfile(active/name,local/name)
        self.assertEqual(plan()["backup/family2/snapshot"]["classification"],"uncompared")

    def test_unknown_search_layout_resets_header(self):
        log = self.src/"search-log.csv"
        header = "search_id,date,query,result_status,artifact_ids,notes\n"
        unknown = ("item_id,name,country,target,,comment\r\n"
                   "X1,Bob,UK,London,,unknown\n"
                   "X2,2024-01-01,UK,London,,unknown\r\n")
        log.write_bytes((header+"L1,2024-01-01,One,negative,,ok\n"+unknown+header+
                       "L2,2024-02-30,Two,negative,,invalid\n"+header+"L3,1900,Three,negative,,ok\n").encode("utf-8"))
        args = ("--all","--into",self.w)
        preview = self.sync(*args,root=self.src)
        group, = preview["groups"]
        conversion = group["search_conversion"]
        self.assertEqual((conversion["converted"],conversion["unparsed"]), (2,4))
        self.sync(*args,"--apply",preview["plan_sha256"],root=self.src,ok=False)
        path = self.w/group["destination"]/"search-log.unparsed.jsonl"
        rows = [json.loads(line)["raw"] for line in path.read_bytes().splitlines()]
        self.assertEqual("".join(rows[:3]),unknown)

    def test_excluded_case_still_bounds_history(self):
        name = "person-register.csv"
        local = self.src/"before/family2"
        active = local/"registers"
        active.mkdir(parents=True)
        for table in test_case.TABLES:
            shutil.copyfile(self.src/table,active/table)
        args = ["--all","--into",self.w]
        for path in (local/"snapshot", self.src/"unidentified/coordination/before"):
            path.mkdir(parents=True)
            shutil.copyfile(self.src/name,path/name)
            args.extend(["--include-group",path.relative_to(self.src).as_posix()])
        plan = self.sync(*args,root=self.src)
        self.assertEqual(plan["excluded_groups"],1)
        states = [g["historical"]["classification"] for g in plan["groups"] if "historical" in g]
        self.assertEqual(states,["uncompared","uncompared"])
