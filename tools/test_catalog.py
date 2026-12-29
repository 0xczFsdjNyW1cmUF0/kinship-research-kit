"""Offline regression fixtures for storage, batching and isolated reports."""
import contextlib,hashlib,io,json,os,runpy,shutil,subprocess,sys,tempfile,unittest,zipfile
from pathlib import Path
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1]
def fixture(name):
    return runpy.run_path(str(ROOT/'tools'/('test_'+name+'.py')))
store=fixture('research')
r=store['r']
index=fixture('local_index')
m=index['m']

class Store(unittest.TestCase):
    setUp=store['Test'].setUp
    def search(self):
        r.output(self.db,SimpleNamespace(cmd='search',term='old',also=['second'],literal=False,path=None,offset=0,limit=2,full=True))
    def test_numeric_fields(self):
        for field in ('vid','num'):
            with self.subTest(field=field):
                self.db.execute(f'update lines set {field}=cast({field} as real)')
                self.db.commit()
                for fn in (lambda:r.verify(self.db),self.search,lambda:r.record(self.db,'sample',self.data),
                           lambda:r.ingest(self.db,'sample',1,[('WORKLOG.md',r.sha(self.p.read_bytes()))])):
                    with self.subTest(op=fn),self.assertRaisesRegex(ValueError,'FTS'):
                        fn()
                    self.db.rollback()
                    self.assertEqual(r.revision(self.db),1)
                self.db.execute(f'update lines set {field}=cast({field} as integer)')
                self.db.commit()
    def test_late_failure(self):
        r.add(self.db,'b.md',b'second')
        trigger=self.db.execute("select sql from sqlite_master where name='no_update'").fetchone()[0]
        self.db.execute('drop trigger no_update')
        self.db.execute("update versions set body=? where id=2",(b'second\n',))
        self.db.execute(trigger)
        self.db.commit()
        output=io.StringIO()
        with contextlib.redirect_stdout(output),self.assertRaisesRegex(ValueError,'damaged search source'):
            self.search()
        self.assertEqual(output.getvalue(),'')
    def test_secrets(self):
        for text in ('AWS_SECRET_ACCESS_KEY=EXAMPLE','token EXAMPLE','Authorization EXAMPLE','AWS_SECRET_ACCESS_KEY EXAMPLE','access_token EXAMPLE','api_token EXAMPLE','client_secret EXAMPLE','client secret EXAMPLE','api token EXAMPLE'):
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError,'credentials') as err:r.record(self.db,'sample',dict(self.data,source=text))
                self.assertNotIn('EXAMPLE',str(err.exception))
                self.assertEqual(r.revision(self.db),1)
        r.validate_payload(dict(self.data,summary='Кадр 2, л. 1 //фонд № 11',source='sources.tsv#12'))

class Catalog(unittest.TestCase):
    setUp=index['Local'].setUp
    refresh=index['Local'].refresh
    show=index['Local'].show
    def test_integrity(self):
        (m.ROOT/'new.txt').write_text('test')
        self.refresh()
        for sql in ("delete from changes where rev=2","delete from files where path='new.txt'",
                    "update revisions set at=0 where id=1","update changes set op='~' where rev=2",
                    "update files set stamp='0' where path='new.txt'"):
            with self.subTest(sql=sql):
                import sqlite3
                with contextlib.closing(sqlite3.connect(':memory:')) as db:
                    self.db.backup(db)
                    db.execute(sql)
                    db.commit()
                    self.assertFalse(m.sealed(db))
                    for cmd in ('delta','find','card'):
                        with self.assertRaises(ValueError):
                            m.display(db,SimpleNamespace(cmd=cmd,since=1,query='',limit=3,offset=0,full=True))
                        db.rollback()
                    with self.assertRaises(ValueError):m.refresh(db)
                    db.rollback()
                    self.assertEqual(m.revision(db),2)
    def test_stale_source_digest(self):
        self.file.write_text(self.file.read_text().replace('Г1','Г2'))
        self.db.execute("update sources set digest=? where kind='plan'",(m.sha(self.file.read_bytes()),))
        self.db.commit()
        with self.assertRaises(ValueError):self.show()
        self.db.rollback()
        self.refresh()
        self.assertIn('matches 0',self.show())
        self.assertIn('matches 1',self.show('card','Г2 ·'))
    def test_empty_catalog(self):
        from unittest.mock import patch
        m.private(m.CACHE)
        path=m.CACHE/'catalog.sqlite'
        def cli(*args):
            with patch.object(sys,'argv',['local_index.py','refresh',*args]),patch.object(m,'check_disk'),contextlib.redirect_stdout(io.StringIO()):
                m.main()
        path.touch(mode=0o600)
        with self.assertRaises(ValueError):cli()
        self.assertEqual(path.stat().st_size,0)
        path.unlink()
        with self.assertRaises(ValueError):cli()
        cli('--initialize')
        with self.assertRaises(ValueError):cli('--initialize')
        with contextlib.closing(m.open_private_db(path,'ro')) as db:
            self.assertTrue(m.sealed(db))
            self.assertGreater(m.history_floor(db),1)
            with self.assertRaises(ValueError):m.display(db,SimpleNamespace(cmd='delta',since=1))
        with contextlib.closing(m.open_private_db(path,'rw')) as db:
            db.execute('create table scratch(id)')
            for name, in db.execute("select name from sqlite_master where type='table'").fetchall():
                db.execute('drop table '+name)
            db.commit()
        with self.assertRaises(ValueError):cli()

    def test_seal_loss(self):
        self.db.execute('drop table history_seal')
        self.db.commit()
        with self.assertRaises(ValueError):self.refresh()
        self.db.rollback()
        with self.assertRaises(ValueError):m.refresh(self.db,adopt='bad')
        self.db.rollback()
        m.refresh(self.db,adopt=m.history_digest(self.db))
        with self.assertRaises(ValueError):self.show('delta','',since=1)
        self.db.rollback()
        self.assertIn('matches 0',self.show('delta','',since=2))



import test_drift
import test_identity


class RenamedArtifacts(unittest.TestCase):
    """Only indexed, local bytes can supply a digest match."""
    setUp = test_identity.Identity.setUp
    cli = test_identity.Identity.cli
    copy = test_identity.Identity.copy
    dispatch_plan = test_identity.Identity.dispatch_plan
    build = test_identity.Identity.build

    def prepare(self,path="images/record.png",source="",pin=None):
        self.tree.write_bytes(self.tree.read_bytes().replace(b"1 BIRT",b"1 BIRT\n2 NOTE A-0001"))
        self.table = self.work/"registers/artifact-register.csv"
        header,first = self.table.read_text().splitlines()
        self.pin = pin or hashlib.sha256(b"synthetic scan").hexdigest()
        self.table.write_bytes((header+",local_path,source_url_or_path,sha256\n"+first+",,,\n"+
            f"A-0001,Doc,X,1900,P1,ok,C1,,{path},{source},{self.pin.upper()}\n").encode())
        self.cli(*test_drift.Drift.manifest(self,test_drift.Drift.report(self)))
        self.saved = self.table.read_bytes()
        self.renamed = {}
        for file in sorted((self.work/"images").iterdir()):
            dest = file.with_name(os.urandom(12).hex()+file.suffix)
            file.rename(dest)
            self.renamed[file.name] = dest.relative_to(self.work).as_posix()
        self.build()

    def find(self,*options,rc=0,profile=False):
        raw = self.cli("catalog","find",*self.args,"I1","BIRT","--json",*options,rc=rc,profile=profile)
        if not rc:
            return json.loads(raw)

    def test_request_catalog_upgrade(self):
        from test_case import RequestJournal
        paths = ["krk-extracts/"+str(i)*64+".md" for i in range(2)]
        for key,source in zip(paths,("imported-notes/note.txt","imported-notes/requests/letter.txt")):
            path = self.work/key
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(RequestJournal.legacy_note(source))
        letter = "requests/PrivateDistrict.txt"
        (self.work/"requests").mkdir()
        (self.work/letter).write_bytes(b"PrivateDistrict I1")
        self.cli(*test_drift.Drift.manifest(self,test_drift.Drift.report(self)))
        self.build()
        snapshot = json.loads(self.catalog.read_bytes())
        self.assertIn(paths[0],snapshot["documents"])
        self.assertIn(paths[0],str(self.find()))
        for key in (letter,paths[1]):
            self.assertNotIn(key,str(snapshot))
            old = json.loads(self.catalog.read_bytes())
            old["documents"][key] = hashlib.sha256((self.work/key).read_bytes()).hexdigest()
            old["mentions"]["I1"].append([key,1])
            previous = self.home/"prior.json"
            previous.write_text(json.dumps(old))
            self.cli("catalog","find",previous,hashlib.sha256(previous.read_bytes()).hexdigest(),
                     "I1","BIRT","--json",rc=1)
            self.assertIn("refresh catalog",self.stderr)
            self.assertNotIn("PrivateDistrict",self.stderr)

    def test_hash_recovery(self):
        self.prepare(source="https://invalid.example/path.png")
        result = self.find("--brief",profile=True)
        recovered = {self.renamed["record.png"],self.renamed["copy.jpg"]}
        self.assertEqual({row["file"] for row in result["hash_matches"]},recovered)
        for row in result["hash_matches"]:
            self.assertEqual(row["sha256"],self.pin)
            self.assertEqual(row["artifact_id"],"A-0001")
            self.assertEqual(result["documents"][row["file"]],self.pin)
            self.assertFalse(row["independence_verified"])
            self.assertEqual(row["copy_count"],2)
        self.assertNotIn(b"invalid.example",self.catalog.read_bytes())
        self.assertFalse(result["verified_fact"])
        self.assertEqual(result["hash_mismatches"],[])
        self.assertEqual(self.table.read_bytes(),self.saved)
        page = self.find("--limit","1")
        self.assertEqual(len(page["hash_matches"]),1)
        self.assertEqual(page["next_offset"],1)
        (self.work/page["hash_matches"][0]["file"]).write_bytes(b"edited")
        self.find("--limit","1",rc=1)

    def test_conflicting_path(self):
        self.prepare()
        conflict = self.work/"images/record.png"
        conflict.write_bytes(b"other document")
        self.build()
        first = self.find("--limit","1")
        self.assertIn("registered_path_hash_conflict",first["hash_warnings"]["A-0001"])
        self.assertEqual(len(first["hash_matches"]),1)
        full = self.find()
        self.assertEqual(full["hash_mismatches"],[["A-0001","images/record.png"]])
        self.assertEqual(len(full["hash_matches"]),2)
        report = json.loads(self.cli("fact",*self.args,"I1","BIRT","--json",profile=True))
        self.assertEqual(report["hash_matches"],full["hash_matches"])
        self.assertEqual(report["next_step"],"verify_artifact_hash")
        self.assertIn("artifact_hash_mismatch",report["gaps"])
        self.assertFalse(report["copies"])
        self.assertEqual(self.table.read_bytes(),self.saved)

    def test_hash_without_path(self):
        self.prepare(path="")
        report = self.find()
        self.assertEqual(len(report["hash_matches"]),2)
        self.assertFalse(any(row["registered_path"] for row in report["hash_matches"]))
        self.assertEqual(report["hash_warnings"],{})
        (self.work/self.renamed["copy.jpg"]).unlink()
        (self.work/self.renamed["record.png"]).unlink()
        self.build()
        missing = self.find()
        self.assertEqual(missing["hash_matches"],[])
        self.assertIn("registered_digest_not_in_catalog",missing["hash_warnings"]["A-0001"])
        self.table.write_bytes(self.saved.replace(self.pin.upper().encode(), b"invalid"))
        self.build()
        self.assertIn("invalid_registered_digest",self.find()["hash_warnings"]["A-0001"])

    def test_basename_and_changed_register(self):
        self.prepare(path="absent/record.png",source="images/absent.png")
        (self.work/"images/record.png").write_bytes(b"wrong folder and wrong bytes")
        self.build()
        report = self.find()
        self.assertIn("basename_hash_conflict",report["hash_warnings"]["A-0001"])
        self.assertEqual(report["hash_mismatches"],[["A-0001","images/record.png"]])
        self.table.write_bytes(self.saved+b"\n")
        self.find("--limit","1",rc=1)

    def test_inconsistent_register_path_after_rename(self):
        self.prepare()
        self.table.write_bytes(self.saved+b"A-0002,Other,X,1900,P2,ok,C1,,images/record.png,,"+b"0"*64+b"\n")
        self.build()
        result = self.find("--limit","1")
        self.assertIn("conflicting_registered_digests",result["hash_warnings"]["A-0001"])
        self.assertEqual(len(result["hash_matches"]),1)
        self.assertNotIn("A-0002",result["hash_warnings"])

    def test_digest_only(self):
        path = self.work/"imported-documents/unrelated.csv"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"synthetic table")
        self.tree.write_bytes(self.tree.read_bytes().replace(b"1 BIRT",
            b"1 BIRT\n2 OBJE\n3 FILE imported-documents/unrelated.csv").replace(
            b"0 TRLR",b"0 @S999@ SOUR\n1 NOTE SHA-256: invalid\n0 TRLR"))
        self.build()
        data = json.loads(self.catalog.read_bytes())
        self.assertEqual(data["source_digests"]["ambiguous"],1)
        self.assertNotIn("imported-documents/unrelated.csv",data["documents"])
        result = self.find()
        self.assertTrue(any(row["unresolved"] for e in result["events"] for row in e["records"]))
