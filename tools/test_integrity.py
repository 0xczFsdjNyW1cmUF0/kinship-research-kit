"""Offline regression fixtures. Never run archived code or use real collections."""
import contextlib,hashlib,io,json,os,runpy,sqlite3,sys,tempfile,unittest,zipfile
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1]
def fixture(name):
    return runpy.run_path(str(ROOT/'tools'/('test_'+name+'.py')))
store=fixture('research')
r=store['r']
index=fixture('local_index')
m=index['m']
ged=fixture('gedcom_safety')
class Storage(unittest.TestCase):
    setUp=store['Test'].setUp
    def test_incomplete_fts(self):
        self.db.execute('delete from lines')
        self.db.commit()
        for op in [lambda:r.record(self.db,'sample',self.data),
                   lambda:r.ingest(self.db,'sample',1,[('WORKLOG.md',r.sha(self.p.read_bytes()))]),
                   lambda:r.output(self.db,SimpleNamespace(cmd='search',term='old',literal=True,path=None,offset=0,limit=1,full=True))]:
            with self.subTest(op=op),self.assertRaisesRegex(ValueError,'FTS'):op()
            self.db.rollback()
            self.assertEqual(r.revision(self.db),1)
    def test_lost_archive_row(self):
        self.db.execute('create table archived_paths(path text primary key references baseline(path),digest text not null)')
        self.db.execute('insert into archived_paths select path,digest from versions')
        self.db.commit()
        with patch.object(r,'ARCHIVE_SIGNATURE',r.sha(json.dumps({'WORKLOG.md':r.sha(self.p.read_bytes())},sort_keys=True).encode()),create=True):
            r.verify(self.db)
            self.db.execute('delete from archived_paths')
            self.db.commit()
            self.p.write_bytes(self.p.read_bytes()+b'new')
            with self.assertRaises(ValueError):r.ingest(self.db,'sample',1,[('WORKLOG.md',r.sha(self.p.read_bytes()))])
            with self.assertRaises(ValueError):r.verify(self.db)
            self.db.execute('drop table archived_paths')
            with self.assertRaises(ValueError):r.record(self.db,'sample',self.data)
    def test_zip_replaced_while_reading(self):
        with self.assertRaisesRegex(ValueError,'archive changed|unsafe archive'):
            with r.archive_reader():
                replacement=r.ARCH/'other'
                replacement.write_bytes(r.ZIP.read_bytes())
                replacement.replace(r.ZIP)
    def test_zip_permissions(self):
        r.ZIP.chmod(0o644)
        with self.assertRaises(ValueError):r.verify(self.db)
    def test_zip_alias(self):
        (r.ROOT/'alias').hardlink_to(r.ZIP)
        with self.assertRaises(ValueError):r.verify(self.db)
    def test_credentials(self):
        for v in ['sessionid=EXAMPLE','session=EXAMPLE','ApiKey EXAMPLE','username:EXAMPLE'+'@'+'example.invalid','session_id: EXAMPLE','API key EXAMPLE','session id: EXAMPLE','session ID EXAMPLE']:
            with self.subTest(v=v), self.assertRaisesRegex(ValueError,'credentials'):
                r.validate_payload(dict(self.data,source=v))

class Index(unittest.TestCase):
    setUp=index['Local'].setUp
    refresh=index['Local'].refresh
    show=index['Local'].show
    def test_tamper(self):
        for sql in ['update entries set line=712,body="bogus"','delete from entries']:
            with self.subTest(sql=sql):
                rev=m.revision(self.db)
                self.db.execute(sql)
                self.db.commit()
                with self.assertRaises(ValueError):self.show()
                self.db.rollback()
                self.refresh()
                self.assertGreater(m.revision(self.db),rev)
                self.assertIn('Г1',self.show())
    def test_cache(self):
        (m.ROOT/'a.jpg').write_bytes(b'\xff\xd8\xfftest')
        (m.ROOT/'tools').mkdir()
        (m.ROOT/'tools/vision_local.swift').write_bytes(b'mock')
        m.private(m.CACHE)
        valid=dict(text='test',confidence=1,box=[0,0,1,1])
        with patch.object(m,'check_disk',return_value=10**10),patch.object(m.subprocess,'run') as worker:
            worker.return_value.stdout=json.dumps(dict(revision=1,lines=[valid]))
            p=m.ROOT/m.vision('a.jpg')['cache']
            record=json.loads(p.read_bytes())
            for line in [dict(confidence=1),dict(valid,text=' '),dict(valid,confidence=float('nan')),dict(valid,box=[0,0,2,1]),dict(valid,confidence=True)]:
                p.write_text(json.dumps(dict(record,lines=[line])))
                with self.subTest(line=line),self.assertRaises(ValueError):m.vision('a.jpg')
            worker.assert_called_once()
            p.write_text(json.dumps(record))
            p.chmod(0o644)
            with self.assertRaises(ValueError):m.vision('a.jpg')
            p.chmod(0o600)
            alias=m.ROOT/'alias'
            alias.hardlink_to(p)
            with self.assertRaises(ValueError):m.vision('a.jpg')
            alias.unlink()
            p.unlink()
            worker.return_value.stdout='{"lines":[{}],"revision":1}'
            with self.assertRaises(ValueError):m.vision('a.jpg')
            self.assertFalse(p.exists())

class Other(unittest.TestCase):
    validate=ged['Safety'].validate
    def test_delimiters(self):
        for sep in ('\u2028','\v','\x1c','\x85'):
            with self.subTest(sep=sep):
                self.assertEqual(self.validate('0 HEAD\n0 @I1@ INDI\n1 NOTE A'+sep+'1 FAMS @F@\n0 @F@ FAM\n1 HUSB @I1@\n0 TRLR\n'),1)
    def test_invalid_pointers(self):
        for suffix in (' @I3@','\n1 FAMX @F99@'):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.validate('0 HEAD\n0 @I2@ INDI'+suffix+'\n0 TRLR\n'),1)
        self.assertEqual(self.validate('0 HEAD\r\n0 @I2@ INDI\r\n1 NOTE literal @@I3@@\r\n0 TRLR\r\n'),0)
