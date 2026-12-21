"""Portable synthetic tests for search events and atomic card writes."""
from hashlib import sha256
import json
import unittest
import test_drift

CODE = test_drift.CODE


def sample():
    return json.loads((CODE/"examples/search-card.json").read_bytes())


class Cards(unittest.TestCase):
    setUp = test_drift.Drift.setUp
    cli = test_drift.Drift.cli
    report = test_drift.Drift.report
    manifest = test_drift.Drift.manifest

    def write(self, obj, rc=0):
        return self.cli("store","record","--author","writer",data=json.dumps(obj),rc=rc)

    def batch(self, rows, rc=0, revision=None, change=False):
        if revision is None:
            revision = self.report()["revision"]
        path = self.home/"Пакет 1.jsonl"
        raw = "\r\n".join(r if isinstance(r,str) else json.dumps(r,ensure_ascii=False)
                          for r in rows).encode("utf-8-sig") + b"\r\n"
        path.write_bytes(raw + (b" " if change else b""))
        return self.cli("store","record","--author","writer","--revision",str(revision),
                        "--jsonl",path,sha256(raw).hexdigest(),profile=True,rc=rc)

    def copy(self, upgrade=True):
        args = self.cli("store","backup").splitlines()[-1].rsplit(" ",1)
        self.work = self.home/("upgraded" if upgrade else "restored")
        self.profile.write_text(json.dumps({"workspace":str(self.work)}))
        self.cli("restore",*args,*(["--cards-v2"] if upgrade else []))

    def test_versioned_restore(self):
        old = json.loads((CODE/"examples/card.json").read_bytes())
        self.write(old)
        self.write(sample(),1)
        self.assertIn("cards-v2",self.stderr)
        self.copy()
        card = sample()
        first = int(self.write(card).split()[1])
        card["base"] = first
        card["searches"][0]["repeat_reason"] = "additional pages"
        self.write(card)
        self.copy(False)
        self.cli("store","verify","--live")
        def read(key,*args):
            return json.loads(self.cli("store","read",key,*args,"--raw"))
        self.assertEqual(read("@sample-1"),old)
        self.assertEqual(read("@sample-search"),card)
        self.assertEqual(read("@sample-search","--version",str(first)),sample())

    def test_batch(self):
        rev = self.report()["revision"]
        old = json.loads((CODE/"examples/card.json").read_bytes())
        rows = [dict(old,id="fixture-"+str(i)) for i in range(26)]
        for bad in (rows[0],dict(rows[-1],base=3),'{"x":0,"x":1}',"",'{',dict(old,source="token=hidden")):
            out = self.batch(rows[:-1]+[bad],1,rev)
            self.assertEqual(out,"")
            self.assertIn("line=26",self.stderr)
            self.assertNotIn("hidden",self.stderr)
        self.batch(rows,1,rev,change=True)
        self.assertEqual(self.report()["revision"],rev)
        result = json.loads(self.batch(rows,revision=rev))
        self.assertEqual([r["version"] for r in result["records"]],list(range(rev+1,rev+27)))
        self.batch([old],1,rev)
        self.assertIn("revision_conflict",self.stderr)
        self.cli("store","verify","--live")

    def test_search_guards(self):
        self.copy()
        obj = sample()
        rev = self.report()["revision"]
        for change in (dict(result="negative"),dict(result="blocked",coverage="complete"),
                       dict(link="confirmed"),dict(resource="unknown"),dict(variants=["token=hidden"]),
                       dict(people=["P1"]),dict(date="2026-02-31"),dict(evidence=[{"key":"absent.md","version":1}])):
            event = dict(obj["searches"][0],**change)
            self.batch([dict(obj,searches=[event])],1,rev)
            self.assertIn("line=1",self.stderr)
            self.assertNotIn("hidden",self.stderr)
        self.assertEqual(self.report()["revision"],rev)
        self.batch([obj,dict(obj,id="other")],1,rev)
        self.assertIn("line=2 code=event_conflict",self.stderr)
        self.assertEqual(self.report()["revision"],rev)
        self.batch([obj])
        self.batch([dict(obj,id="other")],1)
        self.assertIn("event_conflict",self.stderr)

    def test_people_resources_and_history(self):
        import test_case
        src = self.home/"fixture"
        src.mkdir()
        for name, body in test_case.TABLES.items():
            (src/name).write_bytes(body.encode())
        (src/"sources").mkdir()
        index = "key,name,aliases,collection,locator_format\ndemo,Demo ledger,Sample,Volume 1,page\n"
        (src/"sources/index.csv").write_bytes(index.encode())
        self.work = self.home/"imported"
        digest = json.loads(self.cli("case","inspect",src,"--json"))["sha256"]
        self.cli("case","import",src,digest)
        self.copy()
        card = sample()
        card["people"] = ["P1","P2"]
        path = "registers/person-register.csv"
        vid = int(self.cli("store","read",path).split()[1])
        event = card["searches"][0]
        event.update(link="confirmed",people=["P1"],evidence=[dict(key=path,version=vid)])
        self.batch([dict(card,people=["P1","unknown"])],1)
        self.assertIn("unknown_person",self.stderr)
        self.batch([dict(card,resources=[dict(card["resources"][0], name="wrong")])],1)
        self.assertIn("resource_conflict",self.stderr)
        self.batch([card])
        current = json.loads(self.cli("store","read","@sample-search","--raw"))
        self.assertEqual(current,card)
        self.assertEqual(current["searches"][0]["people"],["P1"])
        source = self.work/"sources/index.csv"
        self.assertEqual(source.read_bytes(),index.encode())
        source.write_bytes(index.replace("Demo ledger","Revised").encode())
        self.cli(*self.manifest(self.report()))
        self.cli("store","verify","--live")
        card["base"] = int(self.cli("store","read","@sample-search").split()[1])
        self.batch([card],1)
        self.assertIn("resource_conflict",self.stderr)
        card["resources"][0]["name"] = "Revised"
        self.batch([card])
        self.cli("store","verify","--live")

    def test_results_and_downgrade(self):
        self.work = self.home/"empty case"
        self.cli("init","--cards-v2")
        card = sample()
        event = card["searches"][0]
        for i,(result,coverage,reviewed) in enumerate((
            ("found","partial","1-3"),("not_found","complete","1-20"),
            ("blocked","none",None),("unread","unknown",None))):
            item = dict(event,id=f"s{i}",result=result,coverage=coverage,reviewed=reviewed)
            version = int(self.write(dict(card,id=f"c{i}",searches=[item])).split()[1])
        self.write(dict(json.loads((CODE/"examples/card.json").read_bytes()),id="c3",base=version),1)
        self.assertIn("card_downgrade",self.stderr)
        self.cli("store","verify","--live")

    def test_mid_batch_abort(self):
        import runpy
        from contextlib import closing, redirect_stdout
        import io
        store = runpy.run_path(str(CODE/"tools/research.py"), init_globals={"WORKSPACE":self.work})
        rows = [dict(json.loads((CODE/"examples/card.json").read_bytes()),id=f"x{i}") for i in range(26)]
        rev = self.report()["revision"]
        self.batch(rows[:12]+[dict(rows[12],base=9)]+rows[13:],1,rev)
        self.assertIn("line=13",self.stderr)
        path = self.home/"pending.jsonl"
        raw = "\n".join(map(json.dumps,rows)).encode()
        path.write_bytes(raw)
        from unittest.mock import patch
        check = store["check_fts"]
        def replace(*args, **kw):
            check(*args, **kw)
            path.write_bytes(b"changed")
        out = io.StringIO()
        with closing(store["connect"](store["DB"],True)) as db, redirect_stdout(out):
            with patch.dict(store["record_batch"].__globals__,check_fts=replace):
                with self.assertRaisesRegex(ValueError,"digest"):
                    store["record_batch"](db,"writer",rev,path,sha256(raw).hexdigest())
            def interrupt():
                raise KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                store["write_cards"](db,"writer",rows,rev,interrupt)
        self.assertEqual(out.getvalue(),"")
        self.assertEqual(self.report()["revision"],rev)

    def test_strict_catalog_and_text(self):
        import runpy
        store = runpy.run_path(str(CODE/"tools/research.py"), init_globals={"WORKSPACE":self.work})
        parse = store["events"]["index_rows"]
        quotes = store["boundary"]["check_quotes"]
        columns = "key,name,aliases,collection,locator_format"
        row = "demo,Name,A;B,Volume,page"
        for csv in (columns+"\n "+row, columns+",NAME\n"+row+",other",
                    columns+"\n"+row+'"', columns+"\n"+row+"\x00"):
            with self.assertRaisesRegex(ValueError,"invalid_index"):
                parse(csv.encode(),quotes)
        self.assertEqual(parse(b"unrelated\nlegacy",quotes),{})
        for source in ("file:dummy","data:text/plain,abc","hidden\u202e"):
            with self.assertRaisesRegex(ValueError,"field=source"):
                store["validate_payload"](dict(sample(),source=source),True)

    def test_batch_requires_private_external_file(self):
        rev = self.report()["revision"]
        data = (CODE/"examples/card.json").read_bytes()
        for path in (self.work/"pending.jsonl", self.home/"public.jsonl"):
            path.write_bytes(data)
            if path.parent == self.home:
                test_drift.Drift.expose(path)
            output = self.cli("store","record","--author","writer","--revision",str(rev),
                              "--jsonl",path,sha256(data).hexdigest(),rc=1)
            self.assertEqual(output,"")
        self.assertEqual(self.report()["revision"],rev)


def load_tests(loader, tests, pattern):
    from test_platforms import extend_windows
    return extend_windows("cards", loader, tests, pattern)
