"""Offline regression fixtures for storage, handoff and OCR comparison."""
import hashlib
import json
import os
import runpy
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
research=runpy.run_path(str(ROOT/'tools/research.py'))
idx=runpy.run_path(str(ROOT/'tools/local_index.py'))
package=runpy.run_path(str(ROOT/'tools/transfer.py'))
CARD=dict(id='sample',branch='b',kind='check',summary='local',status='open',source='file.tsv#1',next='review',base=0)

class Checks(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask,os.umask(0o077))
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()

    def test_late_sidecars(self):
        op=research['open_private_db']
        for mode in ('rw','ro'):
            for suffix in ('-wal','-shm','-journal'):
                with self.subTest(mode=mode,suffix=suffix),tempfile.TemporaryDirectory() as t:
                    folder=Path(t).resolve()
                    path=folder/'test.sqlite'
                    with closing(op(path,'rwc')) as db:
                        db.execute('pragma journal_mode=wal')
                        db.execute('create table q(id)')
                    victim=folder/'sentinel'
                    victim.write_bytes(b'fixture')
                    victim.chmod(0o600)
                    with closing(op(path,mode)) as db:
                        aux=Path(str(path)+suffix)
                        aux.unlink(missing_ok=True)
                        aux.hardlink_to(victim)
                        try:
                            if mode=='rw':
                                with self.assertRaises(ValueError):db.execute('insert into q values (1)')
                            with self.assertRaises(ValueError):db.execute('begin')
                            with self.assertRaises(ValueError):db.cursor().execute('select count(*) from q')
                        finally:
                            aux.unlink(missing_ok=True)
                    self.assertEqual(victim.read_bytes(),b'fixture')

    def test_late_rollback_journal(self):
        for begin in ('begin','begin immediate'):
            path=self.root/begin
            with self.subTest(begin=begin),closing(research['open_private_db'](path,'rwc')) as db:
                db.execute('pragma journal_mode=delete')
                db.execute('create table q(id)')
                db.execute(begin)
                db.execute('select * from q').fetchall()
                aux=Path(str(path)+'-journal')
                aux.touch()
                aux.chmod(0o644)
                with self.assertRaises(ValueError):db.execute('insert into q values (1)')
                self.assertEqual(aux.read_bytes(),b'')
                db.rollback()

    def test_archived_conflict(self):
        with closing(sqlite3.connect(':memory:')) as db:
            db.executescript(research['SCHEMA'])
            db.execute('create table archived_paths(path text primary key references baseline(path),digest text not null)')
            research['add'](db,'old.md',b'original')
            db.execute("insert into baseline values('old.md',1)")
            db.execute("insert into archived_paths values('old.md','bad')")
            db.commit()
            def snapshot():
                return [db.execute('select * from '+t).fetchall() for t in ('versions','current','lines')]
            before=snapshot()
            name='new.md'
            (self.root/name).write_bytes(b'test')
            with patch.dict(research['ingest'].__globals__,ROOT=self.root):
                with self.assertRaises(ValueError):
                    research['ingest'](db,'sample',1,[(name,research['sha'](b'test'))])
            self.assertEqual(snapshot(),before)
            with self.assertRaises(ValueError):research['record'](db,'sample',CARD)
            self.assertEqual(snapshot(),before)

    def test_card_fields(self):
        for text in ('api_key=DUMMY','Authorization: Basic DUMMY','token: DUMMY','//example.invalid/test',
                     'www.example.invalid/test','127.0.0.1:8000/test','pwd=DUMMY','//localhost/test',
                     'Cookie: DUMMY','Api-Key : DUMMY','https://example.invalid','access_token = DUMMY'):
            with self.subTest(marker=text):
                with self.assertRaises(ValueError) as err:
                    research['validate_payload'](dict(CARD,next=text))
                self.assertNotIn('DUMMY',str(err.exception))
        for citation in ('л. 2 //фонд 1','л. 2 //опись № 9','//дело №11','//фонд № 11'):
            research['validate_payload'](dict(CARD,summary=citation))
        research['validate_payload'](dict(CARD,summary='Кадр 01, л. 12 // фонд 5'))
    def test_existing_card(self):
        with closing(sqlite3.connect(':memory:')) as db:
            db.executescript(research['SCHEMA'])
            research['add'](db,'@sample',json.dumps(dict(CARD,source='token: DUMMY')).encode(),'test','check','b')
            with patch.dict(research['validate_state'].__globals__,ARCHIVE_SIGNATURE=research['sha'](b'{}')):
                with self.assertRaisesRegex(ValueError,'credentials'):research['validate_state'](db)

    def fixture(self):
        items=[]
        for key in package['REQUIRED']:
            (self.root/key).write_bytes(b'abc')
            items.append(dict(path=key,bytes=3,sha256=hashlib.sha256(b'abc').hexdigest()))
        raw=json.dumps(dict(files=items)).encode()
        (self.root/'MANIFEST.json').write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()
    def test_package_links(self):
        pin=self.fixture()
        for key in ('MANIFEST.json','HANDOFF.md'):
            with self.subTest(name=key),tempfile.TemporaryDirectory() as t:
                (Path(t)/'other').hardlink_to(self.root/key)
                with self.assertRaises(ValueError):package['verify'](self.root,pin)
    def test_package_changes(self):
        for action in ('replace','add','manifest'):
            with self.subTest(action=action):
                pin=self.fixture()
                digest=hashlib.file_digest
                calls=[]
                def change(f,kind):
                    result=digest(f,kind)
                    calls.append(True)
                    if len(calls)!=4:return result
                    if action=='add':(self.root/'extra').write_bytes(b'abc')
                    else:
                        (self.root/'temp').write_bytes(b'xyz')
                        os.replace(self.root/'temp',self.root/('HANDOFF.md' if action=='replace' else 'MANIFEST.json'))
                    return result
                with patch.object(hashlib,'file_digest',change),self.assertRaises(ValueError):
                    package['verify'](self.root,pin)
                (self.root/'extra').unlink(missing_ok=True)
    def test_overlap(self):
        compare=idx['compare_hits']
        (self.root/'b').write_text('1\t[1,2] line\n')
        with patch.dict(compare.__globals__,ROOT=self.root):
            (self.root/'a').write_text('01\tsrc\t[1,2] line\n001\tsrc\t[1,2] line\n')
            self.assertEqual(compare('a','b')['same_text_lines'],[[[1,2],[1]]])
    def test_frame_ids(self):
        compare=idx['compare_hits']
        (self.root/'b').write_text('1\t[1,2] line\n')
        with patch.dict(compare.__globals__,ROOT=self.root):
            for bad in ('0','00','١','²','-1'):
                (self.root/'a').write_text(bad+'\tsrc\t[1,2] line\n')
                with self.subTest(frame=bad),self.assertRaises(ValueError):compare('a','b')
