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

