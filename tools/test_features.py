"""Parity checks for optional local features with fictional inputs."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import tempfile
import time
import unittest

TOOLS=Path(__file__).parent.resolve()
lib=runpy.run_path(str(TOOLS/"library.py"))
disk=runpy.run_path(str(TOOLS/"disk.py"))


class Reports(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask,os.umask(0o077))
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.txt=self.root/"A/txt/1900_sample_id.txt"
        self.txt.parent.mkdir(parents=True)
        self.txt.write_text("demo DEMO")
        (self.root/"catalog").mkdir()
        (self.root/"catalog/archive-org-index.jsonl").write_text(json.dumps(dict(identifier="record",title="demo")))
        self.cfg={"places":{"demo":"demo"},"stems":["demo"],"own":{"A":["demo"]},
                  "regions":{"A":"demo"},"scope":"demo","file":str(self.txt.relative_to(self.root)),
                  "pattern":"demo","tree":"sample.ged","start":"I2"}

    def report(self,action):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            lib["run"](self.root,action,self.cfg)
        result=Path(out.getvalue().splitlines()[-1])
        self.assertEqual(result.parent,self.root/"catalog/snapshots")
        self.assertEqual(result.stat().st_mode&0o777,0o700)
        return result

    def test_fix7_direct(self):
        tree=(TOOLS.parent/'examples/sample.txt').read_text().replace(
            '1 FAMC @F1@','1  FAMC  @F1@\n2  PEDI adopted\n2 STAT challenged\n1 NOTE demo\n2 CONT hypo\n2 CONC thesis')
        p=self.root/'sample.ged'
        p.write_text(tree)
        out=(self.report('direct')/'direct-line-places.txt').read_text()
        self.assertIn('I2 → F1 → I1 [adopted, challenged]',out)
        self.assertIn('ГИПОТЕЗА',out)
        p.write_text(tree.replace('1  FAMC','bad FAMC'))
        with self.assertRaises(ValueError):self.report('direct')

    def test_fix7_adoption(self):
        tree=(TOOLS.parent/'examples/sample.txt').read_text().replace(
            '0 @F1@ FAM','0 @I3@ INDI\n1 FAMS @F1@\n0 @F1@ FAM\n1 WIFE @I3@')
        for role in ('HUSB','WIFE','BOTH',''):
            for first in (True,False):
                event='1 ADOP\n2 FAMC @F1@'+ ('\n3 ADOP '+role if role else '')
                link='1 FAMC @F1@'
                data=tree.replace(link,'\n'.join([event,link] if first else [link,event]))
                (self.root/'sample.ged').write_text(data)
                out=(self.report('direct')/'direct-line-places.txt').read_text()
                for key,tag in [('I1','HUSB'),('I3','WIFE')]:
                    edge=next(x for x in out.splitlines() if '→ '+key+' [' in x)
                    self.assertEqual('adopted' in edge,role in ('BOTH',tag))
                    if not role:self.assertIn('ADOP',edge)

    def test_fix7_adoption_family_scope(self):
        tree=(TOOLS.parent/'examples/sample.txt').read_text().replace(
            '0 @F1@ FAM','0 @I3@ INDI\n1 FAMS @F1@\n0 @F1@ FAM\n1 WIFE @I3@').replace(
            '1 FAMC @F1@','1 FAMC @F1@\n2 PEDI adopted\n2 STAT challenged\n1 ADOP\n2 FAMC @F1@\n3 ADOP HUSB')
        (self.root/'sample.ged').write_text(tree)
        out=(self.report('direct')/'direct-line-places.txt').read_text()
        self.assertIn('I2 → F1 [PEDI adopted, STAT challenged]',out)
        self.assertIn('I2 → F1 → I1 [adopted (ADOP HUSB)]',out)
        self.assertNotIn('adopted',next(x for x in out.splitlines() if '→ I3 [' in x))
        parser=runpy.run_path(str(TOOLS/'validate_gedcom.py'))
        for value in ('invalid','HUSB\n3 ADOP WIFE','HUSB\n4 CONC bad'):
            data=tree.replace('3 ADOP HUSB','3 ADOP '+value).encode()
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(parser['validate'](data),1)
            with self.assertRaises(ValueError):parser['validated_fields'](data)

    def test_fix7_relationship_continuation(self):
        parser=runpy.run_path(str(TOOLS/'validate_gedcom.py'))
        for tag in ('CONT','CONC'):
            tree=(TOOLS.parent/'examples/sample.txt').read_text().replace(
                '1 FAMC @F1@','1 FAMC @F1@\n2 '+tag+' garbage')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(parser['validate'](tree.encode()),1)
            with self.assertRaises(ValueError):parser['validated_fields'](tree.encode())

    def test_fix7_overlapping(self):
        import csv
        for items in ([('short','dem'),('long','demo')],[('long','demo'),('short','dem')]):
            self.cfg['places']=dict(items)
            with (self.report('extract')/'places-_summary.csv').open() as f:
                self.assertEqual({r['pattern']:r['hits'] for r in csv.DictReader(f)},{'short':'2','long':'2'})

    def test_fix7_tsv(self):
        import csv
        title='demo\tbook\r\n"continued"'
        (self.root/'catalog/archive-org-index.jsonl').write_text(json.dumps(dict(identifier='record',title=title)))
        inv=self.report('inventory')/'library-inventory.csv'
        self.cfg.update(books='books.jsonl',categories='categories.jsonl',inventory_file=str(inv.relative_to(self.root)))
        (self.root/'books.jsonl').write_text(json.dumps(dict(cat=1,title=title,url='fixture')))
        (self.root/'categories.jsonl').write_text(json.dumps(dict(id=1,name='demo')))
        for action,name,column in [('select','selection-direct.tsv',3),('compare','site-missing.tsv',1)]:
            with self.subTest(action=action), (self.report(action)/name).open(newline='') as f:
                rows=list(csv.reader(f,delimiter='\t'))
                self.assertEqual([len(r) for r in rows],[4])
                self.assertEqual(rows[0][column],title)

    def test_reports(self):
        inv=self.report("inventory")/"library-inventory.csv"
        self.assertIn("sample",inv.read_text())
        self.assertNotEqual(inv.parent,self.report("inventory"))
        self.assertTrue((self.report("content")/"content-check.csv").is_file())
        self.assertIn("record",(self.report("select")/"selection-direct.json").read_text())
        self.assertIn("demo,2,2",(self.report("extract")/"places-_summary.csv").read_text())
        self.assertIn("demo",(self.report("context")/"context.txt").read_text())
        self.cfg.update(books="books.jsonl",categories="categories.jsonl",inventory_file=str(inv.relative_to(self.root)))
        (self.root/"books.jsonl").write_text(json.dumps(dict(cat=1,title="Missing work",url="fixture")))
        (self.root/"categories.jsonl").write_text(json.dumps(dict(id=1,name="demo")))
        self.assertIn("Missing work",(self.report("compare")/"site-missing.tsv").read_text())
        (self.root/"sample.ged").write_bytes((TOOLS.parent/"examples/sample.txt").read_bytes())
        self.assertIn("Alpha",(self.report("direct")/"direct-line-places.txt").read_text())

    def test_isolation(self):
        self.cfg["places"]={"../bad":"demo"}
        with self.assertRaises(ValueError):self.report("extract")
        self.txt.unlink()
        self.txt.symlink_to(self.root/"catalog/archive-org-index.jsonl")
        with self.assertRaises(ValueError):self.report("inventory")
        self.assertFalse(list((self.root/"catalog/snapshots").iterdir()))

    def test_private_restrictions(self):
        import hashlib
        load = runpy.run_path(str(TOOLS/"preflight.py"))["read_restrictions"]
        project = self.root/"project"
        project.mkdir()
        path = self.root/"policy.json"
        def save(data):
            path.write_bytes(data)
            return hashlib.sha256(data).hexdigest()
        valid = {key:["Example restriction"] for key in
                 ("AGENTS.md", "AUTONOMOUS-RESEARCH.md", "NETWORK-CONTROL.md", "roles")}
        pin = save(json.dumps(valid).encode())
        self.assertEqual(load(project, path, pin), valid)
        with self.assertRaises(ValueError):
            load(project, path, "0"*64)
        with self.assertRaises(ValueError):
            load(self.root, path, pin)
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            load(project, path, pin)
        path.chmod(0o600)
        for data in ({}, dict(valid, roles=[]), dict(valid, roles=[" "]),
                     dict(valid, allow=True), dict(valid, roles=[False])):
            with self.assertRaises(ValueError):
                load(project, path, save(json.dumps(data).encode()))

    def test_policy_refusal(self):
        check=runpy.run_path(str(TOOLS/"preflight.py"))["check_agent_policy"]
        (self.root/"AGENTS.md").write_text("empty policy")
        with self.assertRaises(ValueError):
            check(self.root)

    def test_discard(self):
        folder=self.root/"discard"
        folder.mkdir()
        target=folder/"x.ready"
        target.touch()
        (folder/"keep").touch()
        (folder/"link.ready").symlink_to(self.txt)
        self.assertFalse(list(disk["candidates"](self.root,time.time())))
        self.assertEqual([x for x,_ in disk["candidates"](self.root,time.time()+3700)],[target])
        self.assertTrue(target.exists())

    def test_pedigree(self):
        tree=(TOOLS.parent/"examples/sample.txt").read_text().replace(
            "1 FAMC @F1@","1 FAMC @F1@\n2 PEDI adopted").replace(
            "0 @F1@ FAM","0 @F1@ FAM\n1 NOTE Сильная гипотеза")
        (self.root/"sample.ged").write_text(tree)
        out=(self.report("direct")/"direct-line-places.txt").read_text()
        self.assertIn("I2 → F1 → I1 [adopted, ГИПОТЕЗА СЕМЬИ]",out)
        self.cfg["tree"]="SAMPLE.ged"
        with self.assertRaises((ValueError,OSError)):
            self.report("direct")
