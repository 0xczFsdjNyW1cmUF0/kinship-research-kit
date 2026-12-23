"""Offline checks for sharing a single verified read snapshot."""
import contextlib,io,os,runpy,sqlite3,unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

fixture=runpy.run_path(str(Path(__file__).with_name('test_research.py')))
r=fixture['r']
class FTS(unittest.TestCase):
    setUp=fixture['Test'].setUp

    def test_line_read_refuses_lossy_utf8(self):
        out=io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaisesRegex(ValueError,"UTF-8"):
            r.search_session(self.db,lambda:None,['{"read":{"key":"WORKLOG.md","version":1,"line":1}}'])
        self.assertEqual(out.getvalue(),"")

    def test_exact_session_line(self):
        import json
        line = "Match"+"ß\t𐍈Я\u202e"*400
        v = r.add(self.db,"note.md",("one\n"+line+"\n").encode())
        self.db.commit()
        pos = 0
        parts = []
        where = dict(key="note.md",version=v,line=2)
        out = io.StringIO()
        def requests():
            nonlocal pos
            while pos is not None:
                yield json.dumps(dict(read=where,offset=pos,reply_bytes=1024))
                raw = out.getvalue().splitlines()[-1]
                self.assertLessEqual(len(raw.encode())+len(r.os.linesep),1024)
                obj = json.loads(raw)
                self.assertEqual(obj["read"],where)
                self.assertEqual(obj["offset"],pos)
                self.assertTrue(obj["text"])
                parts.append(obj["text"])
                pos = obj["next_offset"]
                self.assertEqual(obj["incomplete"],pos is not None)
        with contextlib.redirect_stdout(out):
            r.search_session(self.db,lambda:None,requests())
        self.assertEqual("".join(parts),line)
        for obj in [dict(read=where,term="x"),dict(read=where,offset=len(line)),dict(read=where,reply_bytes=16),
                    dict(read=where|{"line":True}),dict(read=where|{"version":v+1}),
                    dict(read=where|{"key":"../note.md"}),dict(read=where|{"line":3})]:
            out=io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(ValueError):
                r.search_session(self.db,lambda:None,[json.dumps(obj)])
            self.assertEqual(out.getvalue(),"")

    def test_session_memdb_metadata(self):
        from unittest.mock import Mock
        db = Mock()
        name = "/dev/null/krk-" + "a"*48
        def settings(filename, journal="memory", expected=name):
            db.execute.return_value.fetchall.side_effect = [
                [(0, "main", filename)], [(journal,)]]
            r.memory_settings(db, expected)
        settings("")
        settings(name)
        for actual, journal, expected in ((name, "memory", None), (name+"x", "memory", name),
                                          (name, "delete", name), ("", "wal", name)):
            with self.assertRaisesRegex(ValueError, "private memory"):
                settings(actual, journal, expected)

    @unittest.skipUnless(os.name=="posix", "requires POSIX null device")
    def test_memdb_cannot_create_disk_files(self):
        from urllib.parse import urlsplit, parse_qs
        if not r.shared_memory_supported():
            self.skipTest("requires shared memory VFS")
        connect = sqlite3.connect
        with patch.object(sqlite3,"connect",wraps=connect) as opened:
            with r.memory_pair() as (writer,reader):
                writer.execute("create table marker(value)")
                self.assertEqual(reader.execute("select * from marker").fetchall(),[])
        self.assertEqual(len(opened.call_args_list),2)
        for call in opened.call_args_list:
            uri = urlsplit(call.args[0])
            self.assertTrue(call.kwargs["uri"])
            self.assertEqual(parse_qs(uri.query),dict(vfs=["memdb"],cache=["private"],mode=["rw"]))
            self.assertRegex(uri.path,r"^/dev/null/krk-[a-f0-9]{48}$")
            for suffix in ("","-wal","-shm","-journal"):
                with self.assertRaises(NotADirectoryError):
                    os.lstat(uri.path+suffix)

    def test_session_memory_pairs_are_isolated(self):
        if not sqlite3.threadsafety or not r.shared_memory_supported():
            self.skipTest("requires shared memory VFS")
        with r.memory_pair() as first, r.memory_pair() as second:
            for value, (writer, reader) in enumerate((first, second)):
                writer.execute("create table marker(value)")
                writer.execute("insert into marker values(?)", (value,))
                writer.commit()
            for value, (_, reader) in enumerate((first, second)):
                self.assertEqual(reader.execute("select * from marker").fetchall(), [(value,)])

    @unittest.skipUnless(sqlite3.threadsafety, "requires independent SQLite connections")
    def test_session_overlaps_checks_on_one_private_snapshot(self):
        if not r.shared_memory_supported():
            self.skipTest("requires shared memory VFS")
        writers = []
        import threading
        started = threading.Event()
        validating = threading.Event()
        native, rows = r.native_fts, r.check_rows
        owner = threading.get_ident()
        def verify(scratch):
            writers.append(scratch)
            self.assertNotEqual(threading.get_ident(), owner)
            self.assertEqual(scratch.execute("pragma trusted_schema").fetchone(), (0,))
            self.assertEqual(scratch.execute("pragma temp_store").fetchone(), (2,))
            started.set()
            self.assertTrue(validating.wait(5))
            native(scratch)
        def compare(copy, verify_digests=False):
            self.assertFalse(self.db.in_transaction)
            self.assertIsNot(copy, self.db)
            self.assertEqual(copy.execute("pragma query_only").fetchone(), (1,))
            self.assertTrue(verify_digests)
            self.assertTrue(started.wait(5))
            validating.set()
            return rows(copy, verify_digests)
        def requests():
            self.assertEqual(len(writers), 1)
            with self.assertRaises(sqlite3.ProgrammingError):
                writers[0].execute("select 1")
            yield '{"term":"old"}'
        with patch.object(r, "native_fts", verify), patch.object(r, "check_rows", compare), \
                contextlib.redirect_stdout(io.StringIO()):
            r.search_session(self.db, lambda: None, requests())

    def test_session_serial_checks_under_budget_or_thread_limits(self):
        for safety, budget in [(0, 256), (sqlite3.threadsafety, 0)]:
            with patch.object(sqlite3, "threadsafety", safety), \
                    patch.object(r, "parallel_checks", side_effect=AssertionError), \
                    patch.object(r, "native_fts", wraps=r.native_fts) as native, \
                    patch.object(r, "check_rows", wraps=r.check_rows) as rows:
                r.search_session(self.db, lambda: None, [], max_scratch_mib=budget)
                native.assert_called_once()
                rows.assert_called_once()
                self.assertIs(rows.call_args.kwargs["verify_digests"], True)

    def test_session_memory_limit_with_growth(self):
        def database(mib):
            class Size:
                def execute(self, query):
                    return self
                def fetchone(self):
                    return (next(self.values),)
            db = Size()
            db.values = iter((mib * 256, 4096))
            return db
        with patch.object(sqlite3, "threadsafety", 1):
            for size in (1, 251, 256, 257, 512, 1024):
                self.assertTrue(r.session_parallel_checks(database(size), 1024))
            self.assertFalse(r.session_parallel_checks(database(1025), 4096))
            self.assertFalse(r.session_parallel_checks(database(257), 256))
            self.assertFalse(r.session_parallel_checks(database(1), 0))

    def test_session_unavailable_memdb_uses_one_serial_verification(self):
        with patch.object(r, "shared_memory_supported", return_value=False), \
                patch.object(r, "parallel_checks", side_effect=AssertionError), \
                patch.object(r, "native_fts", wraps=r.native_fts) as check:
            r.search_session(self.db, lambda: None, [])
            check.assert_called_once()

    def test_session_probe_and_journal_refusals(self):
        from unittest.mock import Mock
        for reason in ("no such vfs: memdb", "no such table: probe"):
            with patch.object(sqlite3, "connect", side_effect=sqlite3.OperationalError(reason)):
                self.assertFalse(r.shared_memory_supported())
        with patch.object(sqlite3, "connect", side_effect=sqlite3.OperationalError("locked")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                r.shared_memory_supported()
        for step in range(3):
            db = Mock()
            modes = [[(value,)] for value in ("exclusive", "memory", "normal")]
            modes[step] = []
            db.execute.return_value.fetchall.side_effect = modes
            with self.assertRaisesRegex(ValueError, "journal"):
                r.memory_journal(db)

    def test_session_rejects_copy_only_corruption(self):
        original = r.schema_contract
        for budget in (0, 1024):
            altered = False
            def damaged(db):
                nonlocal altered
                if db is not self.db and not altered:
                    db.execute("delete from current")
                    db.commit()
                    altered = True
                original(db)
            with patch.object(r, "schema_contract", damaged), \
                    self.assertRaisesRegex(ValueError, "current pointers"):
                r.search_session(self.db, lambda: None, [], max_scratch_mib=budget)
            self.assertFalse(self.db.in_transaction)
        self.assertEqual(self.db.execute("select count(*) from current").fetchone(), (1,))

    def test_session_backup_failure_releases_source(self):
        from unittest.mock import Mock
        for budget in (0, 1024):
            source = Mock(wraps=self.db)
            source.backup.side_effect = MemoryError
            with self.assertRaises(MemoryError):
                with r.session_snapshot(source, budget):
                    self.fail("served an incomplete snapshot")
            source.backup.assert_called_once()
            self.assertFalse(self.db.in_transaction)
            with self.assertRaises(sqlite3.ProgrammingError):
                source.backup.call_args.args[0].execute("select 1")

    @unittest.skipUnless(os.name=="posix","macOS read-only WAL behavior")
    def test_session_readonly_wal_counter(self):
        class Source:
            def __init__(inner,counters):
                inner.counters = iter(counters)
                inner.in_transaction = False
                inner.check_paths = self.db.check_paths
            def execute(inner,sql):
                self.assertEqual(sql,"pragma data_version")
                return SimpleNamespace(fetchone=lambda: (next(inner.counters),))
        self.db.commit()
        self.db.execute("pragma wal_checkpoint(truncate)").fetchall()
        with patch.object(r.sys,"platform","darwin"),patch.object(os,"access",return_value=False):
            with patch.object(os,"access",return_value=True):
                self.assertEqual(r.session_stamp(Source([4]))[0],4)
            with patch("subprocess.run",return_value=SimpleNamespace(returncode=1,stdout=b"")):
                with self.assertRaisesRegex(ValueError,"read-only source verification"):
                    r.session_stamp(Source([4,5,6]))
            source = Source([4,5,6,9,10,11,12,13,14])
            first = r.session_stamp(source)
            self.assertEqual(first[0][0],"readonly_bytes")
            self.assertEqual(first,r.session_stamp(source))
            with self.assertRaises(ValueError):
                r.session_stamp(Source([4,5,7]))
            self.db.execute("delete from lines")
            self.db.commit()
            self.assertEqual(r.session_stamp(source)[0],12)
            self.db.execute("pragma wal_checkpoint(truncate)").fetchall()
            self.assertNotEqual(first[0],r.session_stamp(Source([15,16,17]))[0])

    def test_session_concurrent_commit_before_first_request(self):
        rows = r.check_rows
        def compare(copy, verify_digests=False):
            self.assertFalse(self.db.in_transaction)
            with contextlib.closing(r.connect(r.DB, True)) as other, other:
                other.execute("delete from lines")
            return rows(copy, verify_digests)
        def requests():
            self.fail("consumed input after a concurrent commit")
            yield ""
        with patch.object(r, "check_rows", compare), self.assertRaisesRegex(ValueError, "source changed"):
            r.search_session(self.db, lambda: None, requests())
        self.assertFalse(self.db.in_transaction)

    def test_session_rejects_broken_index_in_both_modes(self):
        for sql, error in [("update lines_docsize set sz=x'00'", sqlite3.DatabaseError),
                           ("update lines set num=1.0", ValueError)]:
            self.db.execute(sql)
            self.db.commit()
            for budget in (0, 256):
                with self.assertRaises(error):
                    r.search_session(self.db, lambda: None, [], max_scratch_mib=budget)
            if error is sqlite3.DatabaseError:
                self.db.execute("insert into lines(lines) values('rebuild')")
                self.db.commit()

    def test_session_failure_before_reading_requests(self):
        for phase in ("native_fts", "_validate_contents", "check_rows"):
            with self.subTest(phase=phase), patch.object(r, phase, side_effect=ValueError(phase)) as fail:
                def requests():
                    self.fail("consumed input before successful checks")
                    yield ""
                with self.assertRaisesRegex(ValueError, phase):
                    r.search_session(self.db, lambda: None, requests())
                fail.assert_called_once()
                self.assertFalse(self.db.in_transaction)

    def test_session_single_check_and_concurrent_commit(self):
        requests=['{"term":"old"}\n','{"term":"absent"}\n']
        out=io.StringIO()
        def lines():
            yield from requests
            self.assertFalse(self.db.in_transaction)
            with contextlib.closing(r.connect(r.DB,True)) as other,other:
                other.execute("delete from lines")
            self.assertEqual(r.revision(self.db),1)
            yield requests[0]
        original=r.structured_search
        def inspect(copy,*args,**kw):
            self.assertIsNot(copy,self.db)
            self.assertEqual(copy.execute("pragma query_only").fetchone(),(1,))
            return original(copy,*args,**kw)
        with patch.object(r,"native_fts",wraps=r.native_fts) as native, \
                patch.object(r,"check_rows",wraps=r.check_rows) as rows, \
                patch.object(r,"structured_search",inspect),contextlib.redirect_stdout(out):
            with self.assertRaisesRegex(ValueError,"source changed"):
                r.search_session(self.db,lambda:None,lines())
        native.assert_called_once()
        rows.assert_called_once()
        self.assertEqual(len(out.getvalue().splitlines()),2)
        with self.assertRaisesRegex(ValueError,"FTS"):
            r.search_session(self.db,lambda:None,requests)

    def test_session_refuses_corrupt_index_or_changed_guard(self):
        out=io.StringIO()
        requests=['{"term":"old"}\n']
        def changed():
            raise ValueError("baseline changed")
        with contextlib.redirect_stdout(out):
            with self.assertRaisesRegex(ValueError,"baseline changed"):
                r.search_session(self.db,changed,requests)
            self.db.execute("update lines_docsize set sz=x'00'")
            self.db.commit()
            with self.assertRaises(sqlite3.DatabaseError):
                r.search_session(self.db,lambda:None,requests)
        self.assertFalse(out.getvalue())

    def test_session_invalid_filters_do_not_broaden_query(self):
        for field in ("person","path"):
            for value in ("null",'""','" "',"false","[]"):
                with self.assertRaises(ValueError):
                    r.session_query('{"term":"old","'+field+'":'+value+'}')

    def test_session_batch_rejects_malformed_terms(self):
        import json
        for value in (None, [], "abc", {}, [False], ["ok", " "], ["a\0"], ["\ud800"]):
            with self.assertRaises(ValueError):
                r.session_query(json.dumps({"term":"old","also":value}))

    def test_session_batch_failure_has_no_partial_reply(self):
        out = io.StringIO()
        with patch.object(r, "structured_search", side_effect=[{}, ValueError("late failure")]), \
                self.assertRaisesRegex(ValueError, "late failure"), contextlib.redirect_stdout(out):
            r.search_session(self.db, lambda: None, ['{"term":"old","also":["new"]}'])
        self.assertEqual(out.getvalue(), "")

    def test_session_ready_flushed_before_reading_input(self):
        import json
        out = io.StringIO()
        with patch.object(out, "flush", wraps=out.flush) as flush:
            def requests():
                flush.assert_called()
                self.assertIs(json.loads(out.getvalue())["ready"], True)
                yield '{"term":"old"}'
            with contextlib.redirect_stdout(out):
                r.search_session(self.db, lambda: None, requests(), ready=True)
        self.assertEqual(len(out.getvalue().splitlines()), 2)

    def test_session_batch_filters_and_offset(self):
        import json
        body = b"red fox\nred fox\nred fox\nblue jay\nblue jay\nblue jay\nblue jay\n"
        vid = r.add(self.db, "target.md", body)
        other = r.add(self.db, "other.md", body)
        self.db.commit()
        def participants(db, person):
            self.assertEqual(person, "P1")
            return {(v, n) for v in (vid, other) for n in (1, 3, 4, 6, 7)}
        for mode, term, extra in (("literal","ed fo","lue ja"), ("unordered","fox red","jay blue")):
            query = dict(term=term, also=[extra], path="target.md", person="P1",
                         limit=1, offset=1, **{mode:True})
            out = io.StringIO()
            with patch.dict(r.review, participant_lines=participants), contextlib.redirect_stdout(out):
                r.search_session(self.db, lambda: None, [json.dumps(query)])
            pages = json.loads(out.getvalue())["pages"]
            self.assertEqual([p["next_offset"] for p in pages], [None, 2])
            self.assertEqual([[(v["key"],v["line"]) for v in p["rows"]] for p in pages],
                             [[("target.md",3)], [("target.md",6)]])

    def test_session_ready_after_guards_only(self):
        out = io.StringIO()
        def changed():
            raise ValueError("profile changed")
        with contextlib.redirect_stdout(out), self.assertRaisesRegex(ValueError, "profile changed"):
            r.search_session(self.db, changed, [], ready=True)
        self.assertEqual(out.getvalue(), "")

    def test_session_batch_rechecks_before_output(self):
        guards = []
        def recheck():
            guards.append(True)
            if len(guards) == 2:
                raise ValueError("archive changed")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaisesRegex(ValueError, "archive changed"):
            r.search_session(self.db, recheck, ['{"term":"old","also":["old","absent"]}'])
        self.assertEqual(out.getvalue(), "")

    def test_session_long_output_escapes(self):
        import json, unicodedata
        text = ("шрифт\t\n\r\x00\x7f\x9b\u200d\u202e\ud800\U000e0001\u00a0\\n" + "я"*3000)*40
        for mode in (False, True):
            def escape(c):
                if unicodedata.category(c) not in ("Cc","Cs","Cf"):
                    return c
                if mode:
                    return json.dumps(c)[1:-1]
                return c if c in "\t\n" else ascii(c)[1:-1]
            self.assertEqual(r.boundary["safe"](text, json_output=mode),
                             "".join(map(escape,text)))

    def test_session_rechecks_before_output(self):
        guards = iter([True,False])
        def recheck():
            if not next(guards):
                raise ValueError("profile changed")
        out = io.StringIO()
        with contextlib.redirect_stdout(out),self.assertRaisesRegex(ValueError,"profile changed"):
            r.search_session(self.db,recheck,['{"term":"old"}\n'])
        self.assertFalse(out.getvalue())

    @unittest.skipUnless(sqlite3.threadsafety, "requires independent SQLite connections")
    def test_native_check_overlaps_path_validation_after_schema(self):
        import threading
        started = threading.Event()
        paths = threading.Event()
        native, documents = r.native_fts, r.check_document_paths
        def verify(copy):
            started.set()
            self.assertTrue(paths.wait(5))
            native(copy)
        def validate(db, *args, **kwargs):
            self.assertTrue(started.wait(5))
            paths.set()
            return documents(db,*args,**kwargs)
        with patch.object(r,'native_fts',verify), patch.object(r,'check_document_paths',validate):
            self.assertIn("old",self.search())

    def test_untrusted_schema_rejected_before_copy(self):
        self.db.execute("drop trigger no_update")
        self.db.commit()
        with patch.object(type(self.db),'backup',side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError,'schema'):
                self.search()

    def test_bad_pointer_blocks_single_query_on_both_paths(self):
        self.db.execute('delete from current')
        self.db.commit()
        args=SimpleNamespace(cmd='search',term='old',limit=1,offset=0,also=[],full=True,
                             literal=False,path=None)
        for safety in {0, sqlite3.threadsafety}:
            out=io.StringIO()
            with self.subTest(safety=safety), patch.object(sqlite3,'threadsafety',safety):
                with contextlib.redirect_stdout(out), self.assertRaisesRegex(ValueError,'current pointers'):
                    r.output(self.db,args)
                self.db.rollback()
                self.assertEqual(out.getvalue(),'')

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
        for budget in (0, 256):
            with self.assertRaisesRegex(ValueError, "empty.md"):
                r.search_session(self.db, lambda: None, [], max_scratch_mib=budget)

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

    def test_session_large_page_order_and_source_integrity(self):
        for i in range(70):
            r.add(self.db, f"note{i}.md", b"match\nmatch\n")
        self.db.commit()
        args = r.session_query('{"term":"match","limit":132,"offset":1}')
        page = r.structured_search(self.db, args, 71, set(), batch=True)
        self.assertEqual(len(page["rows"]), 132)
        self.assertEqual(page["next_offset"], 133)
        self.assertEqual([(v["key"],v["line"]) for v in page["rows"]],
                         [(f"note{i}.md",n) for i in reversed(range(70)) for n in (1,2)][1:133])
        self.db.execute("drop trigger no_update")
        self.db.execute("update versions set digest='bad' where path='note3.md'")
        with self.assertRaisesRegex(ValueError, "damaged search source"):
            r.structured_search(self.db, args, 71, set(), batch=True)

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
        with patch.object(type(self.db),'backup',side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError,'empty term'):
                self.search(' ')
            for limit,offset in ((0,0),(1,-1),(2**63-1,0),(8,2**63)):
                args=SimpleNamespace(cmd='search',term='old',limit=limit,offset=offset)
                with self.assertRaisesRegex(ValueError,'invalid range'):
                    r.output(self.db,args)
                self.db.rollback()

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
