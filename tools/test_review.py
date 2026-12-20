"""Private synthetic search planning and handoff."""
import json
import unittest
import test_case
import test_cards
import test_drift


class Review(unittest.TestCase):
    cli = test_drift.Drift.cli
    report = test_drift.Drift.report
    manifest = test_drift.Drift.manifest
    copy = test_cards.Cards.copy
    write = test_cards.Cards.write
    batch = test_cards.Cards.batch

    def setUp(self):
        test_drift.Drift.setUp(self)
        self.work = self.home/"case"
        src = self.home/"source"
        src.mkdir()
        for name, body in test_case.TABLES.items():
            body = body.replace("P2,Two", "P2,One")
            (src/name).write_bytes(body.encode())
        digest = json.loads(self.cli("case","inspect",src,"--json"))["sha256"]
        self.cli("case","import",src,digest)
        self.copy()
        self.card = test_cards.sample()
        self.card["people"] = ["P1","P2"]
        self.event = self.card["searches"][0]
        self.event.update(link="confirmed",people=["P1"],query="Пётр Иванов",result="not_found",
                          coverage="complete",reviewed="1-20")

    def get(self,*args,rc=0,data=""):
        return json.loads(self.cli("store",*args,"--json",profile=True,rc=rc,data=data))

    def check(self,code,**kw):
        plan = {k:self.event[k] for k in ("people","resource","locator","query","variants","period","range")}
        return self.get("check-search",data=json.dumps(dict(plan,**kw)),rc=code)

    def test_repeat_and_correction(self):
        self.assertEqual(self.check(0)["decision"],"new")
        vid = int(self.write(self.card).split()[1])
        self.assertEqual(self.check(10,range="1 – 20")["decision"],"repeat_not_found")
        self.assertEqual(self.check(10,query=" петр  ИВАНОВ ")["decision"],"repeat_not_found")
        self.assertEqual(self.check(11,query="Иванов Пётр")["decision"],"candidate")
        self.assertEqual(self.check(0,period="1901")["decision"],"new")
        self.assertEqual(self.check(11,range="10-30")["matches"][0]["uncovered"],["21-30"])
        self.assertEqual(self.check(0,range="21-30")["decision"],"new")
        self.assertEqual(self.check(11,inventory="2")["decision"],"candidate")
        self.assertEqual(self.check(11,filters="age=10")["decision"],"candidate")
        self.assertEqual(self.check(11,resource_version="2")["decision"],"candidate")
        self.assertFalse(self.check(0,query="не Иванов Петр")["authorized"])
        other = dict(self.card,id="second",searches=[dict(self.event,id="s2")])
        self.write(other,1)
        self.assertIn("repeat_requires_reference",self.stderr)
        self.assertIn(str(vid),self.stderr)
        self.write(dict(self.card,base=vid,summary="correction"))
        other["searches"][0].update(repeat_reason="review",evidence=[dict(key="@sample-search",version=vid)])
        self.write(other,1)
        other["searches"][0]["evidence"][0]["version"] = vid+1
        self.write(other)
        self.write(dict(self.card,base=vid+1,summary="second correction"))
        self.assertEqual(self.get("summary","--since",str(vid))["justified_repeats"],1)

    def test_person_and_backfill(self):
        self.write(self.card)
        (self.work/"CHECKPOINT-DETAILS.md").write_bytes(b"stale")
        self.assertEqual(len(self.get("person","One")["candidates"]),2)
        person = self.get("person","P1","--brief")
        self.assertEqual(len(person["searches"]),1)
        self.assertTrue(person["claims"])
        self.assertEqual(self.get("person","P2")["searches"],[])
        args = ("person-backfill","--dry-run")
        a = self.get(*args)
        self.assertEqual(a,self.get(*args))
        self.assertTrue(a["rows"])
        self.assertFalse(a["gedcom_checked"])
        self.assertIn("not_found",self.cli("store","person","P1"))

    def test_pagination(self):
        self.write(self.card)
        args = ("search","Иванов Петр","--unordered","--person")
        self.assertTrue(self.get(*args,"P1")["rows"])
        self.assertFalse(self.get(*args,"P2")["rows"])
        page = self.get("search","id","--literal","--limit","1")
        self.assertEqual(page["next_offset"],1)
        self.assertIn("version",page["rows"][0])

    def test_batch_json_controls_and_page_limits(self):
        (self.work/"control.md").write_bytes(("name\x7f\u200b\n"*3).encode())
        self.cli(*self.manifest(self.report()))
        args = ("search","name","--also","missingword","--path","control.md","--limit","1")
        original = self.get(*args)
        first,second = original["pages"]
        self.assertEqual(first["rows"][0]["text"],"name\x7f\u200b")
        self.assertEqual(first["next_offset"],1)
        self.assertIsNone(second["next_offset"])
        block = self.get(*args,"--max-bytes","4096")
        self.assertIsNone(block["next_cursor"])
        self.assertTrue(block["incomplete"])
        self.assertEqual(json.loads(block["content"]),original)

    def test_summary_and_person_budget(self):
        self.write(self.card)
        for args in (("person","P1","--brief"),("summary","--since","0")):
            page=self.get(*args,"--max-bytes","16384")
            self.assertFalse(page["incomplete"])
            self.assertEqual(json.loads(page["content"]),self.get(*args))

    def test_batch_collision(self):
        rev = self.report()["revision"]
        self.batch([self.card,dict(self.card,id="other",searches=[dict(self.event,id="s2")])],1,rev)
        self.assertIn("line=2",self.stderr)
        self.assertEqual(self.report()["revision"],rev)

    def test_scoped_search(self):
        other = dict(self.event,id="two",query="Только второй",people=["P2"])
        self.write(dict(self.card,searches=[self.event,other]))
        self.assertFalse(self.get("search","второй","--person","P1")["rows"])
        self.assertTrue(self.get("search","второй","--person","P2")["rows"])

    def test_block_and_ambiguity(self):
        self.event.update(result="blocked",coverage="none",reviewed=None)
        self.write(self.card)
        self.assertEqual(self.check(11)["decision"],"unavailable")
        self.assertEqual(self.check(11,people=["P9"])["decision"],"unavailable")
        self.assertEqual(self.check(11,query="Пётр, Иванов")["decision"],"unavailable")
        self.assertEqual(self.check(2,query="token=hidden")["decision"],"invalid")
        self.assertNotIn("hidden",self.stderr)

    def test_history_and_candidates(self):
        legacy = json.loads((test_cards.CODE/"examples/card.json").read_bytes())
        version = int(self.write(dict(legacy,summary="One")).split()[1])
        self.write(dict(legacy,base=version,status="cancelled",summary="One"))
        result = self.get("person-backfill","--dry-run")
        rows = [r for r in result["rows"] if r["kind"]=="card"]
        self.assertTrue(all(r["state"]=="historical" and r["conflict"] for r in rows))
        self.assertEqual(len({r["origin_id"] for r in rows}),2)
        self.assertEqual(self.get("summary")["research_cards"],0)
        self.assertFalse(self.get("person","P1")["records"])

    def test_scope_and_case(self):
        self.event.update(fonds="1",inventory="2",filters="1900-01-02",resource_version="v1",result="found")
        self.write(self.card)
        self.assertEqual(self.check(10,fonds="1",inventory="2",filters="1900-01-02",
                                    resource_version="v1")["decision"],"repeat_found")
        self.assertEqual(self.check(11)["decision"],"candidate")
        self.assertEqual(self.check(0,fonds="1",inventory="3",filters="1900-01-02",
                                   resource_version="v1")["decision"],"new")
        self.work = self.home/"different"
        self.profile.write_text(json.dumps({"workspace":str(self.work)}))
        src = self.home/"source"
        digest = json.loads(self.cli("case","inspect",src,"--json"))["sha256"]
        self.cli("case","import",src,digest)
        self.assertFalse(self.get("person","P1")["searches"])

    def test_completed_range(self):
        self.event.update(reviewed="1-3")
        self.write(self.card,1)
        self.assertIn("invalid_coverage",self.stderr)

    def test_partial_and_resume(self):
        self.event.update(result="partial",coverage="partial",reviewed="1-3")
        self.write(self.card)
        self.assertEqual(self.check(11)["matches"][0]["uncovered"],["4-20"])
        self.assertEqual(self.check(11,range="3-21")["decision"],"overlap")
        self.assertEqual(self.check(0,range="4-21")["decision"],"new")
        before = self.get("person-backfill","--dry-run")
        self.copy(False)
        self.assertEqual(before,self.get("person-backfill","--dry-run"))
        self.assertEqual(self.get("person","P1")["searches"][0]["reviewed"],"1-3")

    def test_single_writer(self):
        import subprocess
        import sys
        from concurrent.futures import ThreadPoolExecutor
        def submit(i):
            card = dict(self.card,id=f"race-{i}",searches=[dict(self.event,id=f"event-{i}")])
            return subprocess.run([sys.executable,"-IB","-X","utf8",test_cards.CODE/"toolkit.py",
                "--workspace",self.work,"store","record","--author","writer"],cwd=self.home,
                input=json.dumps(card).encode(),capture_output=True)
        with ThreadPoolExecutor(2) as pool:
            completed = list(pool.map(submit,range(2)))
        self.assertEqual(sorted(p.returncode for p in completed),[0,1])
        self.assertFalse(any(b"Traceback" in p.stderr for p in completed))
        self.assertEqual(len(self.get("person","P1")["searches"]),1)
        self.assertEqual(self.check(10)["decision"],"repeat_not_found")

    def test_timestamp(self):
        old = int(self.write(self.card).split()[1])
        self.assertNotIn("timestamp",self.get("person","P1","--brief")["searches"][0])
        self.card["base"] = old
        self.event["timestamp"] = "2026-01-02T00:01:02.321+05:45"
        self.batch([self.card])
        item = self.get("person","P1","--brief")["searches"][0]
        self.assertEqual(item["timestamp"],self.event["timestamp"])
        match = self.check(10)["matches"][0]
        self.assertEqual(match["timestamp"],self.event["timestamp"])
        self.copy(False)
        self.assertEqual(self.get("person","P1")["searches"][0]["timestamp"],self.event["timestamp"])
        previous = json.loads(self.cli("store","read","@sample-search","--version",str(old),"--raw"))
        self.assertNotIn("timestamp",previous["searches"][0])
        self.cli("store","verify","--live")

    def test_invalid_timestamp(self):
        rev = self.report()["revision"]
        for value in (None,False,"2026-01-02T10:00:00","2026-01-02T10:00:00-00:00",
                      "2026-01-02T10:00:00+01:60","2026-01-02T25:00:00Z",
                      "2026-01-02T10:00:00+15:00","2026-01-01T22:00:00Z","sensitive-example"):
            self.event["timestamp"] = value
            self.batch([dict(self.card,id="first",searches=[],resources=[]),self.card],1,rev)
            self.assertIn("line=2 code=invalid_timestamp",self.stderr)
            self.assertNotIn("sensitive-example",self.stderr)
        self.assertEqual(self.report()["revision"],rev)
        self.event["timestamp"] = "2026-01-02T22:00:00Z"
        self.write(self.card)
