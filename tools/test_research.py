import importlib.util, unittest, tempfile, os, sqlite3, contextlib, io
from pathlib import Path
spec=importlib.util.spec_from_file_location('r',Path(__file__).with_name('research.py'))
r=importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)
class Test(unittest.TestCase):
    def setUp(self):
        old=os.umask(0o077)
        self.addCleanup(os.umask,old)
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        r.ROOT=Path(t.name).resolve()
        r.HOME=r.ROOT/'.research-store'
        r.ARCH=r.ROOT/'.research-archive'
        r.ZIP=r.ARCH/'markdown-initial.zip'
        r.DB=r.HOME/'research.sqlite'
        r.private(r.HOME)
        r.private(r.ARCH)
        self.p=r.ROOT/'WORKLOG.md'
        self.p.write_bytes(b'old\xff\r\n')
        # This isolated fixture starts before the project's archival migration.
        r.ARCHIVE_SIGNATURE=r.sha(b'{}')
        r.init()
        self.db=r.connect(r.DB,True)
        self.addCleanup(self.db.close)
        self.data=dict(id='test',kind='check',branch='b',summary='Проверка',source='a#1',status='open',next='test',base=0)
    def test_parent_replaced_at_open(self):
        import os
        from unittest.mock import patch
        base=r.ROOT
        good,bad=base/'allowed',base/'originals'
        good.mkdir()
        bad.mkdir()
        (good/'one.md').write_bytes(b'public')
        (bad/'one.md').write_bytes(b'private')
        real=os.open
        def switch(path,*args,**kwargs):
            if Path(path).name=='one.md' and not good.is_symlink():
                good.rename(base/'moved')
                good.symlink_to(bad,target_is_directory=True)
            return real(path,*args,**kwargs)
        with patch.object(os,'open',switch):
            with self.assertRaises((ValueError,OSError)):r.read('allowed/one.md')
    def test_hardlink_rejected(self):
        hidden=r.ROOT/'originals'
        hidden.mkdir()
        (hidden/'private.md').write_bytes(b'private')
        os.link(hidden/'private.md',r.ROOT/'report.md')
        with self.assertRaises(ValueError):r.read('report.md')
        with self.assertRaises(ValueError):r.ingest(self.db,'a',1,[('report.md',r.sha(b'private'))])
    def test_author_validation(self):
        for bad in ('', ' ', 'a\nb', 'https://example.invalid/?token=dummy','a'*81, 'token=dummy'):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):r.ingest(self.db,bad,1,[(self.p.name,r.sha(self.p.read_bytes()))])
                with self.assertRaises(ValueError):r.record(self.db,bad,self.data)
                self.assertEqual(r.revision(self.db),1)

    def test_missing_trigger(self):
        self.db.execute('drop trigger no_update')
        self.db.commit()
        with self.assertRaises(ValueError):r.verify(self.db)
        with self.assertRaises(ValueError):r.backup(self.db)
    def test_wrong_card_metadata(self):
        r.record(self.db,'a',self.data)
        for field in ('branch','kind','path'):
            with self.subTest(field=field):
                with contextlib.closing(sqlite3.connect(':memory:')) as copy:
                    self.db.backup(copy)
                    copy.execute("drop trigger no_update")
                    copy.execute("update versions set "+field+"='other' where path='@test'")
                    copy.execute("create trigger no_update before update on versions begin select raise(abort,'immutable'); end")
                    copy.commit()
                    with self.assertRaises(ValueError):r.verify(copy,True)
                    with self.assertRaises(ValueError):r.backup(copy)
    def test_revision_chain(self):
        import json
        r.record(self.db,'a',self.data)
        r.add(self.db,'@test',json.dumps(self.data).encode(),'a','check','b')
        self.db.commit()
        with self.assertRaises(ValueError):r.verify(self.db)
    def test_corrupt_context_body(self):
        from types import SimpleNamespace
        p=r.ROOT/'CHECKPOINT-DETAILS.md'
        p.write_text('## b\nOriginal')
        r.ingest(self.db,'a',1,[(p.name,r.sha(p.read_bytes()))])
        trigger=self.db.execute("select sql from sqlite_master where name='no_update'").fetchone()[0]
        self.db.execute('drop trigger no_update')
        self.db.execute('update versions set body=? where id=2',(b'## b\nAltered',))
        self.db.execute(trigger)
        self.db.commit()
        with contextlib.redirect_stdout(io.StringIO()),self.assertRaises(ValueError):
            r.output(self.db,SimpleNamespace(cmd='context',branch='b'))
    def test_corrupt_search_hits(self):
        from types import SimpleNamespace
        for literal in (True,False):
            for field,value,term in [('body','Altered','Altered'),('num',0,'old')]:
                with self.subTest(field=field,literal=literal),contextlib.closing(sqlite3.connect(':memory:')) as db:
                    self.db.backup(db)
                    db.execute('update lines set '+field+'=?',(value,))
                    db.commit()
                    a=SimpleNamespace(cmd='search',term=term,literal=literal,limit=1,offset=0,path=None,full=True)
                    with contextlib.redirect_stdout(io.StringIO()),self.assertRaises(ValueError):r.output(db,a)
    def test_stale_context(self):
        from types import SimpleNamespace
        p=r.ROOT/'CHECKPOINT-DETAILS.md'
        p.write_text('## b')
        r.ingest(self.db,'a',1,[(p.name,r.sha(p.read_bytes()))])
        r.record(self.db,'a',self.data)
        r.record(self.db,'a',dict(self.data,base=3,summary='revised'))
        self.db.execute("update current set id=3 where path='@test'")
        self.db.commit()
        with self.assertRaises(ValueError):r.output(self.db,SimpleNamespace(cmd='context',branch='b'))
    def test_record_rollback(self):
        r.record(self.db,'a',self.data)
        with self.assertRaises(ValueError):r.record(self.db,'a',self.data)
        self.assertFalse(self.db.in_transaction)
        with contextlib.closing(r.connect(r.DB,True)) as other:
            other.execute("pragma busy_timeout=100")
            r.record(other,'b',dict(self.data,id='other'))
    def test_invalid_branch(self):
        with self.assertRaises(ValueError):r.record(self.db,'a',dict(self.data,branch='b.1'))
    def test_stale_write(self):
        r.record(self.db,'a',self.data)
        r.record(self.db,'a',dict(self.data,base=2,summary='latest'))
        self.db.execute("update current set id=2 where path='@test'")
        self.db.commit()
        with self.assertRaises(ValueError):r.record(self.db,'b',dict(self.data,base=2))
        self.assertEqual(r.revision(self.db),3)
    def test_lost_pointer_import(self):
        self.db.execute('delete from current')
        self.db.commit()
        with self.assertRaises(ValueError):r.ingest(self.db,'a',1,[(self.p.name,r.sha(self.p.read_bytes()))])
    def test_bad_archive_backup(self):
        self.db.execute('create table archived_paths(path text primary key references baseline(path),digest text not null)')
        self.db.execute("insert into archived_paths values('WORKLOG.md','bad')")
        self.db.commit()
        with self.assertRaises(ValueError):r.backup(self.db)
        self.assertFalse(list(r.ARCH.glob('snapshot-*.sqlite')))
    def test_read_zero(self):
        from unittest.mock import patch
        for opt in ('--version','--start','--end'):
            with self.subTest(opt=opt),patch.object(r.sys,'argv',['research.py','read','WORKLOG.md',opt,'0']),contextlib.redirect_stderr(io.StringIO()),contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises((SystemExit,ValueError)):r.main()
    def test_conflict(self):
        with contextlib.closing(r.connect(r.DB,True)) as other:
            r.record(self.db,'a',self.data)
            with self.assertRaises(ValueError):r.record(other,'b',self.data)
            other.rollback()
            self.data.update(base=2,summary='changed')
            r.record(other,'b',self.data)
            self.assertEqual(r.head(self.db,'@test')[0],3)
            self.assertEqual(self.db.execute("select count(*) from versions where path='@test'").fetchone()[0],2)
    def test_history(self):
        self.p.write_bytes(self.p.read_bytes()+b'new')
        r.ingest(self.db,'a',1,[(self.p.name,r.sha(self.p.read_bytes()))])
        self.assertEqual(self.db.execute('select body from versions where id=1').fetchone()[0],b'old\xff\r\n')
        r.verify(self.db,True)
        with self.assertRaises(sqlite3.IntegrityError): self.db.execute('delete from versions')
    def test_no_truncate(self):
        self.p.write_bytes(b'lost')
        with self.assertRaises(ValueError):r.ingest(self.db,'a',1,[(self.p.name,r.sha(self.p.read_bytes()))])
    def test_bad_base(self):
        with self.assertRaises(ValueError):r.ingest(self.db,'a',0,[(self.p.name,r.sha(self.p.read_bytes()))])
    def test_readonly(self):
        with contextlib.closing(r.connect(r.DB)) as db:
            with self.assertRaises(sqlite3.OperationalError):db.execute("delete from current")
    def test_archive(self):
        r.ZIP.write_bytes(b'damaged')
        with self.assertRaises(r.zipfile.BadZipFile):r.verify(self.db)
    def test_leak(self):
        self.data.update(summary="https://invalid")
        with self.assertRaises(ValueError):r.record(self.db,'a',self.data)
    def test_link(self):
        (r.ROOT/'test.md').symlink_to(self.p)
        with self.assertRaises(ValueError):r.ingest(self.db,'a',1,[("test.md",r.sha(self.p.read_bytes()))])
    def test_missing_is_not_archived(self):
        self.p.unlink()
        with self.assertRaises(ValueError):r.verify(self.db,True)
    def test_archive_only(self):
        self.db.execute("create table archived_paths(path text primary key references baseline(path),digest text not null)")
        self.db.execute("insert into archived_paths select path,digest from versions")
        self.db.commit()
        r.ARCHIVE_SIGNATURE=r.sha(r.json.dumps({'WORKLOG.md':r.sha(self.p.read_bytes())},sort_keys=True).encode())
        self.p.unlink()
        r.verify(self.db,True)
        self.p.write_bytes(b"new")
        with self.assertRaises(ValueError):r.ingest(self.db,'a',1,[(self.p.name,r.sha(self.p.read_bytes()))])
        self.db.rollback()
        with self.assertRaises(ValueError):r.verify(self.db,True)
    def test_locate_cli(self):
        from unittest.mock import patch
        out=io.StringIO()
        with patch.object(r.sys,'argv',['research.py','locate','worklog']),contextlib.redirect_stdout(out):
            r.main()
        self.assertIn('WORKLOG.md',out.getvalue())
    def test_missing_fts(self):
        self.db.execute("delete from lines")
        self.db.commit()
        with self.assertRaises(ValueError):r.verify(self.db,True)
    def test_lost_current(self):
        r.record(self.db,'a',self.data)
        self.db.execute("delete from current where path='@test'")
        self.db.commit()
        with self.assertRaises(ValueError):r.verify(self.db,True)
    def test_collision(self):
        r.record(self.db,'a',dict(self.data,id='case.md'))
        with self.assertRaises(ValueError):r.add(self.db,'@case.md',b'other')
    def test_reverse_collision(self):
        with self.assertRaises(ValueError):r.add(self.db,'@one.md',b'other')
    def test_unapproved(self):
        (m:=r.ROOT/'draft.md').write_text('draft')
        with self.assertRaises(ValueError):r.ingest(self.db,'a',1)
        self.assertIsNone(r.head(self.db,m.name))
    def test_digest_and_atomicity(self):
        (r.ROOT/'new.md').write_text('new')
        self.p.write_bytes(self.p.read_bytes()+b'x')
        with self.assertRaises(ValueError):
            r.ingest(self.db,'a',1,[('new.md',r.sha(b'new')),('WORKLOG.md','0'*64)])
        self.assertEqual(r.revision(self.db),1)
    def test_temp(self):
        t=r.ROOT/'work-tmp'
        t.mkdir()
        (t/'a.md').write_text('draft')
        with self.assertRaises(ValueError):r.ingest(self.db,'a',1,[('work-tmp/a.md',r.sha(b'draft'))])
        self.assertNotIn('work-tmp/a.md',list(r.paths()))
    def test_case_alias(self):
        self.p.write_bytes(b'changed')
        (r.ROOT/'other.md').write_bytes(b'ok')
        with self.assertRaises(ValueError):
            r.ingest(self.db,'a',1,[('other.md',r.sha(b'ok')),('worklog.md',r.sha(b'changed'))])
        self.assertIsNone(r.head(self.db,'other.md'))
        self.assertIsNone(r.head(self.db,'worklog.md'))
    def test_case_temp(self):
        folder=r.ROOT/'work-tmp'
        folder.mkdir()
        (folder/'a.md').write_bytes(b'draft')
        with self.assertRaises(ValueError):
            r.ingest(self.db,'a',1,[('WORK-TMP/a.md',r.sha(b'draft'))])
    def test_selective_import(self):
        (r.ROOT/'draft.md').write_text('unreviewed')
        self.p.write_bytes(self.p.read_bytes()+b'x')
        r.ingest(self.db,'a',1,[(self.p.name,r.sha(self.p.read_bytes()))])
        self.assertIsNone(r.head(self.db,'draft.md'))
        self.assertEqual(r.revision(self.db),2)
    def test_stale_pointer(self):
        r.record(self.db,'a',self.data)
        r.record(self.db,'a',dict(self.data,base=2,summary='changed'))
        self.db.execute("update current set id=2 where path='@test'")
        self.db.commit()
        with self.assertRaises(ValueError):r.verify(self.db)
    def test_fts_backup(self):
        self.db.execute("update lines set body='different'")
        self.db.commit()
        with self.assertRaises(ValueError):r.backup(self.db)
        self.assertFalse(list(r.ARCH.glob('snapshot-*.sqlite')))
    def test_backup(self):
        r.record(self.db,'a',self.data)
        r.backup(self.db)
        with contextlib.closing(r.connect(next(r.ARCH.glob('*.sqlite')))) as db:
            self.assertEqual(r.revision(db),2)
            self.assertEqual(db.execute("select count(*) from lines where lines match 'проверка'").fetchone()[0],1)
if __name__=='__main__':unittest.main()
