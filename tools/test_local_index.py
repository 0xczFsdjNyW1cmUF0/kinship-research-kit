"""Offline regression tests on isolated copies."""
import contextlib, io, sqlite3, tempfile, unittest, importlib.util
from pathlib import Path
from types import SimpleNamespace
spec=importlib.util.spec_from_file_location('idx',Path(__file__).with_name('local_index.py'))
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class Local(unittest.TestCase):
    def setUp(self):
        import os
        self.addCleanup(os.umask,os.umask(0o077))
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        m.ROOT=Path(tmp.name).resolve()
        m.CACHE=m.ROOT/'.local-index'
        m.DOCS={'plan':'plan.md'}
        self.file=m.ROOT/'plan.md'
        self.file.write_text('| Г1 · Ёжик | test | next |\n| Г10 · other | 2 | 3 |')
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.refresh()
    def refresh(self):
        with contextlib.redirect_stdout(io.StringIO()):
            m.refresh(self.db)
    def show(self,cmd='card',query='Г1',**kw):
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            m.display(self.db,SimpleNamespace(cmd=cmd,query=query,full=True,limit=10,offset=0,**kw))
        self.db.rollback()
        return out.getvalue()
    def test_legacy_request_names_remain_sealed_but_private(self):
        from unittest.mock import patch
        before = m.revision(self.db)
        path = m.ROOT/"requests"/"PrivateDistrict.txt"
        path.parent.mkdir()
        path.write_text("test")
        with patch.object(m,"INDEX_SKIP",m.SKIP):
            self.refresh()
        prior = m.revision(self.db)
        self.refresh()
        self.assertTrue(m.sealed(self.db))
        self.assertEqual(self.db.execute("select count(*) from changes where path=?",
                                        ("requests/PrivateDistrict.txt",)).fetchone()[0],2)
        for rev in (before,prior):
            self.assertIn("matches 0",self.show("delta","PrivateDistrict",since=rev))
        self.assertIn("matches 0",self.show("find","PrivateDistrict"))

    def test_parent_replaced_at_open(self):
        import os
        from unittest.mock import patch
        base=m.ROOT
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
            with self.assertRaises((ValueError,OSError)):m.read('allowed/one.md')
    def test_rebuild_sources(self):
        self.db.execute("insert into sources values('unexpected','')")
        self.db.commit()
        self.refresh()
        self.assertIn('matches 1',self.show())
    def test_hardlink(self):
        hidden=m.ROOT/'originals'
        hidden.mkdir()
        secret=hidden/'test.md'
        secret.write_text('private')
        (m.ROOT/'alias.md').hardlink_to(secret)
        with self.assertRaises(ValueError):m.read('alias.md')
        self.assertNotIn('alias.md',dict(m.inventory()))
    def test_missing_source(self):
        self.db.execute('delete from sources')
        self.db.commit()
        self.file.write_text('changed')
        with self.assertRaises(ValueError):self.show()
    def test_changed_engine(self):
        self.db.execute("update files set stamp='stale' where path='tools/local_index.py'")
        self.db.commit()
        with self.assertRaises(ValueError):self.show()

    def test_case_exclusions(self):
        for name in ['ORIGINALS','Work-Tmp','Gedcom-Working']:
            p=m.ROOT/name
            p.mkdir()
            (p/'test.txt').write_text('private')
            with self.assertRaises(ValueError):m.read(name+'/test.txt')
        self.assertFalse(any(k.endswith('/test.txt') for k,_ in m.inventory()))
    def test_duplicate_header(self):
        data=b'search_id,performed_at,topic,relevant_ids,result_summary,search_id\nS1,d,t,I7,n,S9\n'
        with self.assertRaises(ValueError):list(m.rows('search',data))
    def test_zero_manifest(self):
        (m.ROOT/'m.tsv').write_text('0\tx.png\tprint\n1\ty.png\tprint\n')
        from unittest.mock import patch
        with patch.object(m,'vision',side_effect=AssertionError('unexpected OCR')):
            with self.assertRaises(ValueError):m.batch(SimpleNamespace(manifest='m.tsv',first=1,last=1,word=None))
    def test_priority_reference(self):
        self.file.write_text("| 2 · Другие | see Г1 | text |\n| Г1 · Ёжик | test | next |")
        self.refresh()
        self.assertIn("matches 2",self.show())
    def test_exact(self):
        self.assertIn("matches 1",self.show())
        self.assertIn("Ёжик",self.show(query="ежик"))
    def test_delta(self):
        self.refresh()
        self.assertEqual(m.revision(self.db),1)
        p=m.ROOT/'new.txt'
        p.write_text("a")
        self.refresh()
        p.write_text("more")
        self.refresh()
        p.unlink()
        self.refresh()
        self.assertIn("2 + new.txt\n3 ~ new.txt\n4 - new.txt",self.show("delta","",since=1))
    def test_invalid_revision(self):
        with self.assertRaises(ValueError):
            self.show("delta","",since=7)
    def test_stale(self):
        self.file.write_text("changed")
        with self.assertRaises(ValueError):
            self.show()
    def test_rollback(self):
        self.file.write_text("invalid")
        with self.assertRaises(ValueError):
            self.refresh()
        self.db.rollback()
        self.assertEqual(m.revision(self.db),1)
        self.assertEqual(self.db.execute("select count(*) from entries").fetchone()[0],2)
    def test_paths(self):
        (m.ROOT/'x.txt').symlink_to(self.file)
        (m.ROOT/'originals').mkdir()
        (m.ROOT/'originals/x.txt').write_text("no")
        for path in ('../outside','x.txt','/etc/passwd','originals/x.txt','.secret'):
            with self.assertRaises(ValueError):
                m.read(path)
        self.refresh()
        self.assertIn("matches 0",self.show("find","x.txt"))
    def test_unindexed_report(self):
        d=m.ROOT/'reports/1/example'
        d.mkdir(parents=True)
        (d/'README.md').write_text('# new')
        with self.assertRaisesRegex(ValueError,'stale'):self.show()
    def test_new_card(self):
        d=m.ROOT/'reports/1/example'
        d.mkdir(parents=True)
        (d/'index-card.tsv').write_text("X1\ttest\tnegative\tresult.md#2\tverify\n")
        self.refresh()
        self.assertIn("negative",self.show(query="X1"))
    def test_audit(self):
        r=m.audit(b'1\ts\t\n3\ts\t123\n2\ts\tName\n2\ts\tName\n5\ts\n7\ts\tX\n',1,5)
        self.assertEqual(r['issues'],dict(missing=[4],duplicate=[2],malformed=['5@L5'],blank=[1],suspect=[3],outside=[7],reordered=[2]))
        self.assertEqual(r["visual"],"unverified")
    def test_bad_text(self):
        with self.assertRaises(UnicodeError):
            m.audit(b'\xff',1,3)
    def test_overlap(self):
        (m.ROOT/'a.tsv').write_text("1\tref\t[1,2] line\n1\tref\t[1,2] variant\n")
        (m.ROOT/'b.tsv').write_text("2\t[1,2] line\n1\t[1,2] line\n")
        self.assertEqual(m.compare_hits('a.tsv','b.tsv')['same_text_lines'],[[[1],[2]]])
    def test_nonprint(self):
        for label in ("", "\thandwriting", "\tmixed", "\tunknown"):
            (m.ROOT/'m.tsv').write_text("1\tx.png\tprint\n2\ty.png"+label+"\n")
            with self.assertRaisesRegex(ValueError,"print-only OCR"):
                m.batch(SimpleNamespace(manifest='m.tsv',first=1,last=2))
    def test_manifest(self):
        (m.ROOT/'m.tsv').write_text("1\tx.png\tprint\n1\ty.png\tprint\n")
        with self.assertRaises(ValueError):
            m.batch(SimpleNamespace(manifest='m.tsv',first=1,last=2))
    def test_private(self):
        m.CACHE.symlink_to(m.ROOT)
        with self.assertRaises(ValueError):
            m.private(m.CACHE)
    def test_layout(self):
        header="search_id,performed_at,topic,relevant_ids,result_summary\n"
        with self.assertRaises(ValueError):list(m.rows("search",(header+"S,1,test\n").encode()))

class BoundaryTests(unittest.TestCase):
    def test_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            p=root/"source.md"
            p.write_text("demo")
            p.chmod(0o644)
            with self.assertRaises(ValueError):
                m.boundary["restricted"](p.stat())
            p.chmod(0o600)
            m.boundary["restricted"](p.stat())

    def test_all_registers(self):
        for kind,names in m.FIELDS.items():
            header=",".join(names.split())
            self.assertEqual(list(m.rows(kind,(header+"\n").encode())),[])
            width = len(names.split())
            malformed = ["broken", header + "," + names.split()[0].upper()]
            for size in (width - 1, width + 1):
                malformed.append(header + "\n" + ",".join(["value"] * size))
            for bad in malformed:
                with self.subTest(kind=kind, row=bad), self.assertRaises(ValueError):
                    list(m.rows(kind, (bad + "\n").encode()))

    def test_guard_inside_home(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            journal=root/".research-ui-guard"
            journal.mkdir()
            (journal/"state.json").touch()
            check=m.boundary["location"]
            check(root/"demo")
            with self.assertRaises(ValueError):check(journal/"child")
            (root/".git").write_text("gitdir: elsewhere")
            with self.assertRaises(ValueError):check(root/"demo")

    def test_terminal(self):
        out=io.StringIO()
        m.boundary["Terminal"](out).write("abc\x1b\u009b\u202e\r")
        self.assertEqual(out.getvalue(),r"abc\x1b\x9b\u202e\r")

    def test_ocr_incomplete(self):
        from unittest.mock import patch
        a=SimpleNamespace(manifest="test.tsv",first=1,last=2,word=None)
        for data,lines in ((b"",[1]),(b"1\ta.png\tprint\n2\tb.png\tprint\n",[]),
                           (b"1\ta.png\tprint\n2\tb.png\tprint\n",[1])):
            with patch.object(m.sys,"platform","linux"),patch.dict(m.ocr,setup=lambda: ("t","m","d")),patch.object(m,"read",return_value=data),patch.object(m,"vision",return_value={"cache":"same","lines":lines}),contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(m.batch(a),2)

if __name__=='__main__':
    unittest.main()
