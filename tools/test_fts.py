"""Offline checks for sharing a single verified read snapshot."""
import contextlib,io,runpy,sqlite3,unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

fixture=runpy.run_path(str(Path(__file__).with_name('test_research.py')))
r=fixture['r']
class FTS(unittest.TestCase):
    setUp=fixture['Test'].setUp

    def test_digest_check_includes_versions_without_indexed_lines(self):
        blank = r.ROOT/"empty.md"
        blank.write_bytes(b" \n")
        r.ingest(self.db,'sample',1,[(blank.name,r.sha(blank.read_bytes()))])
        r.verify(self.db)
        self.db.execute("drop trigger no_update")
        self.db.execute("update versions set digest=? where path=?", (r.sha(b"other"),blank.name))
        self.db.execute("create trigger no_update before update on versions begin select raise(abort,'immutable'); end")
        self.db.commit()
        with self.assertRaisesRegex(ValueError,'empty.md'):
            r.verify(self.db)

    def test_trailing_and_noninteger_index_rows(self):
        for sql in ("insert into lines(body,vid,num) values('trailing',1,2)",
                    "update lines set num=1.0", "update lines set vid=1.0"):
            with self.subTest(sql=sql):
                self.db.execute(sql)
                try:
                    with self.assertRaisesRegex(ValueError,"FTS"):
                        r.check_rows(self.db,verify_digests=True)
                finally:
                    self.db.rollback()

    def test_json_batch_one_checked_snapshot(self):
        import json
        args=SimpleNamespace(cmd='search',term='old',also=['absent','old'],limit=1,
                             offset=0,json=True,unordered=False,literal=False,path=None,person=None)
        out=io.StringIO()
        with patch.object(r,'check_fts',wraps=r.check_fts) as check, contextlib.redirect_stdout(out):
            r.output(self.db,args)
        check.assert_called_once()
        pages=json.loads(out.getvalue())['pages']
        self.assertEqual([len(p['rows']) for p in pages],[1,0,1])
        self.assertEqual(pages[0],pages[2])
        self.db.rollback()
        self.db.execute('delete from lines')
        self.db.commit()
        out=io.StringIO()
        with self.assertRaisesRegex(ValueError,'FTS'),contextlib.redirect_stdout(out):
            r.output(self.db,args)
        self.assertFalse(out.getvalue())

    def search(self,*extra,literal=False):
        a=SimpleNamespace(cmd='search',term='old',also=extra,limit=1,offset=0,
                          full=True,literal=literal,path='WORKLOG.md')
        out=io.StringIO()
        try:
            with contextlib.redirect_stdout(out):r.output(self.db,a)
        finally:
            self.db.rollback()
        return out.getvalue()

    def test_once_per_snapshot(self):
        with patch.object(r,'check_fts',wraps=r.check_fts) as check:
            single=self.search().split('\n',1)[1]
            self.assertTrue(single.startswith('version 1\n'))
            for literal in (False,True):
                text=self.search('absent','old',literal=literal)
                self.assertEqual(text.count(single),2)
                self.assertEqual(text.count('no indexed matches'),1)
            self.assertEqual(check.call_count,3)

    def test_reject_empty_before_output(self):
        with self.assertRaisesRegex(ValueError,'empty term'):self.search(' ')

    def test_same_revision_corruption(self):
        self.search('old')
        self.db.execute('delete from lines')
        self.db.commit()
        self.assertEqual(r.revision(self.db),1)
        with self.assertRaisesRegex(ValueError,'FTS'):self.search('absent')
        with self.assertRaisesRegex(ValueError,'FTS'):r.record(self.db,'sample',self.data)
        self.assertEqual(r.revision(self.db),1)

    def test_native_error_no_output(self):
        for cmd in ('search','verify'):
            out=io.StringIO()
            with self.subTest(cmd=cmd),patch.object(r,'native_fts',side_effect=sqlite3.DatabaseError('bad index')):
                with contextlib.redirect_stdout(out),self.assertRaisesRegex(sqlite3.DatabaseError,'bad index'):
                    if cmd=='verify':r.verify(self.db)
                    else:r.output(self.db,SimpleNamespace(cmd='search',term='old',limit=1,offset=0,also=['old']))
                self.db.rollback()
                self.assertEqual(out.getvalue(),'')

    def test_parallel_snapshot(self):
        original=r.native_fts
        def during(scratch):
            self.assertIsNot(scratch,self.db)
            with contextlib.closing(r.connect(r.DB,True)) as other,other:
                other.execute('delete from lines')
            original(scratch)
        with patch.object(r,'native_fts',during):
            self.assertEqual(self.search('old').count('version 1'),2)
        with self.assertRaisesRegex(ValueError,'FTS'):self.search()

    def test_serial_fallback(self):
        with patch.object(sqlite3,'threadsafety',0),patch.object(r,'native_fts',wraps=r.native_fts) as check:
            self.assertEqual(self.search('old').count('version 1'),2)
            check.assert_called_once()

    def test_native_corruption(self):
        self.db.execute("update lines_docsize set sz=x'00'")
        self.db.commit()
        with self.assertRaises(sqlite3.DatabaseError):self.search()
        with self.assertRaises(sqlite3.DatabaseError):r.record(self.db,'sample',self.data)
        self.assertEqual(r.revision(self.db),1)

    def test_write_never_copies(self):
        with patch.object(type(self.db),'backup',side_effect=AssertionError),patch.object(r,'native_fts',side_effect=sqlite3.DatabaseError('bad index')):
            with self.assertRaises(sqlite3.DatabaseError):r.record(self.db,'sample',self.data)
        self.assertEqual(r.revision(self.db),1)
        self.assertFalse(self.db.in_transaction)

if __name__=='__main__':unittest.main()
