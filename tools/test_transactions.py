"""Offline regression fixtures. All mutable paths are temporary."""
import os, json, sqlite3, tempfile, unittest, runpy, hashlib, zipfile
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from threading import Event

ROOT=Path(__file__).resolve().parents[1]
def tool(name):
    return runpy.run_path(str(ROOT/'tools'/(name+'.py')))

class Isolated(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask,os.umask(0o077))
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.state=self.root/'state.json'
        self.state.write_text(json.dumps(dict(mode='STOP',active=None,events=[],blocked=False)))
        self.update=tool('sector_pace')['update']
    def op(self,operation,**kw):
        return self.update(self.root,operation,'agent',now=20,**kw)
    def begin(self):
        self.op('begin',browser='browser-use',action='open')
    def data(self):
        return json.loads(self.state.read_bytes())
    def test_mode(self):
        with self.assertRaises(ValueError):self.op('supervise')
        self.op('supervise',owner_approved=True)
        self.begin()
        self.op('stop')
        self.assertEqual(self.data()['active']['actor'],'agent')
        with self.assertRaises(ValueError):self.op('supervise',owner_approved=True)
        self.op('end')
        self.op('block')
        self.op('stop')
        with self.assertRaises(ValueError):self.op('supervise',owner_approved=True)
        self.assertTrue(self.data()['blocked'])
        self.assertEqual(len(self.data()['events']),1)
    def test_stop_at_publish(self):
        self.state.write_text(json.dumps(dict(self.data(),mode='SUPERVISED',session='agent')))
        original=self.update.__globals__['exchange']
        def race(*args,**kw):
            if not self.data()['blocked'] and not self.data()['active']:
                self.state.write_text(json.dumps(dict(self.data(),mode='STOP',blocked=True)))
            original(*args,**kw)
        with patch.dict(self.update.__globals__,exchange=race),self.assertRaises(ValueError):self.begin()
        self.assertEqual(self.data()['mode'],'STOP')
        self.assertTrue(self.data()['blocked'])
    def test_external_rename(self):
        self.op('supervise',owner_approved=True)
        other=self.root/'next.json'
        other.write_text(json.dumps(dict(self.data(),mode='STOP',blocked=True)))
        original=self.update.__globals__['exchange']
        def race(*args):
            if other.exists():os.replace(other,self.state)
            original(*args)
        with patch.dict(self.update.__globals__,exchange=race),self.assertRaises(ValueError):self.begin()
        self.assertEqual(self.data()['mode'],'STOP')
        self.assertTrue(self.data()['blocked'])
        self.assertFalse(list(self.root.glob('.state-*')))
    def test_stop_after_exchange(self):
        for rename in (False,True):
            with self.subTest(rename=rename):
                self.state.write_text(json.dumps(dict(self.data(),mode='SUPERVISED',session='agent',blocked=False,active=None)))
                original=self.update.__globals__['exchange']
                def race(*args):
                    original(*args)
                    if self.data()['active'] is None:return
                    target=self.root/'next.json' if rename else self.state
                    target.write_text(json.dumps(dict(self.data(),mode='STOP',blocked=True)))
                    if rename:os.replace(target,self.state)
                with patch.dict(self.update.__globals__,exchange=race),self.assertRaises(ValueError):self.begin()
                self.assertEqual(self.data()['mode'],'STOP')
                self.assertTrue(self.data()['blocked'])
                self.assertFalse(list(self.root.glob('.state-*')))
    def test_concurrent_lock_creation(self):
        real=os.open
        def competing(path,flags,*args,**kwargs):
            if path=='lock' and flags & os.O_CREAT:
                (self.root/'lock').touch(mode=0o600)
                raise FileNotFoundError('lock')
            return real(path,flags,*args,**kwargs)
        with patch.object(os,'open',competing):
            self.op('stop')
        self.assertEqual(self.data()['mode'],'STOP')
    def test_serialized(self):
        self.op('supervise',owner_approved=True)
        ready=Event()
        original=self.update.__globals__['exchange']
        def stop():
            ready.set()
            self.op('stop')
        with ThreadPoolExecutor(1) as pool:
            def publish(*args,**kw):
                if not ready.is_set():
                    self.future=pool.submit(stop)
                    self.assertTrue(ready.wait(5))
                original(*args,**kw)
            with patch.dict(self.update.__globals__,exchange=publish):self.begin()
            self.future.result(timeout=5)
        self.assertEqual(self.data()['mode'],'STOP')
        with self.assertRaises(ValueError):self.begin()
    def test_auxiliary_files(self):
        db=self.root/'sample.sqlite'
        db.touch(mode=0o600)
        victim=self.root/'victim'
        victim.write_bytes(b'unchanged')
        victim.chmod(0o600)
        for suffix in ('-wal','-shm','-journal'):
            aux=Path(str(db)+suffix)
            for form in ('hard','sym','public','directory'):
                if form=='hard':aux.hardlink_to(victim)
                elif form=='sym':aux.symlink_to(victim)
                elif form=='public':aux.touch();aux.chmod(0o644)
                else:aux.mkdir()
                for name in ('research','local_index'):
                    for mode in ('ro','rw','rwc'):
                        with self.subTest(suffix=suffix,form=form,name=name,mode=mode):
                            mod=tool(name)
                            with patch.object(sqlite3,'connect',side_effect=AssertionError('opened')):
                                with self.assertRaises(ValueError):mod['open_private_db'](db,mode)
                if form=='directory':aux.rmdir()
                else:aux.unlink()
                self.assertEqual(victim.read_bytes(),b'unchanged')
    def test_real_wal(self):
        op=tool('research')['open_private_db']
        db=self.root/'real.sqlite'
        with closing(op(db,'rwc')) as writer:
            self.assertEqual(writer.execute('pragma journal_mode=wal').fetchone()[0],'wal')
            writer.execute('create table sample(id)')
            writer.execute('insert into sample values(1)')
            writer.commit()
            with closing(op(db,'ro')) as reader:
                self.assertEqual(reader.execute('select * from sample').fetchall(),[(1,)])
    def test_private_dir(self):
        db=self.root/'x.sqlite'
        op=tool('research')['open_private_db']
        self.root.chmod(0o755)
        with self.assertRaises(ValueError):op(db,'rwc')
        self.root.chmod(0o700)
        alias=self.root/'alias'
        alias.symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(ValueError):op(alias/db.name,'rwc')
        self.assertFalse(db.exists())
    def test_damaged_markdown(self):
        mod=tool('research')
        g=mod['ingest'].__globals__
        g.update(ROOT=self.root)
        log=self.root/'WORKLOG.md'
        log.write_bytes(b'X plus')
        with closing(sqlite3.connect(':memory:')) as db:
            db.executescript(g['SCHEMA'])
            g['add'](db,'WORKLOG.md',b'A')
            trigger=db.execute("select sql from sqlite_master where name='no_update'").fetchone()[0]
            db.execute('drop trigger no_update')
            db.execute('update versions set body=?',(b'X',))
            db.execute(trigger)
            db.commit()
            def snapshot():
                return [db.execute('select * from '+name).fetchall() for name in ('versions','current','lines')]
            before=snapshot()
            for data in (b'X plus',b'A'):
                log.write_bytes(data)
                with self.assertRaises(ValueError):g['ingest'](db,'a',1,[(log.name,g['sha'](data))])
                self.assertEqual(before,snapshot())
            card=dict(id='test',kind='check',branch='b',summary='test',source='local',status='open',next='test',base=0)
            with self.assertRaises(ValueError):g['record'](db,'a',card)
            self.assertEqual(before,snapshot())

class BlockReview(unittest.TestCase):
    setUp = Isolated.setUp
    data = Isolated.data
    op = Isolated.op

    def test_block_review(self):
        self.op("supervise",owner_approved=True)
        self.op("begin",browser="browser-use",action="open")
        self.op("block")
        entry = json.loads(self.op("incidents"))["incidents"][0]
        self.assertEqual(entry["source_class"],"unknown")
        self.assertEqual(self.data()["mode"],"STOP")
        self.op("end")
        args = dict(incident=1,reason="captcha",source_class="public")
        with self.assertRaises(ValueError):
            self.op("review-block",**args)
        self.op("review-block",owner_approved=True,**args)
        self.assertTrue(self.data()["blocked"])
        self.assertEqual(self.data()["incidents"][0]["reason"],"captcha")
        with self.assertRaises(ValueError):
            self.op("supervise",owner_approved=True)

    def test_legacy_and_conflict(self):
        self.state.write_text(json.dumps(dict(self.data(),blocked=True)))
        self.assertTrue(json.loads(self.op("incidents"))["legacy_unknown"])
        self.op("block")
        self.op("block")
        report = json.loads(self.op("incidents"))
        self.assertEqual(len(report["incidents"]),2)
        self.assertTrue(report["legacy_unknown"])
        with self.assertRaises(ValueError):
            self.op("review-block",incident=3,reason="captcha",source_class="unknown",owner_approved=True)

    def test_incident_chronology(self):
        self.op("supervise",owner_approved=True)
        self.op("begin",browser="browser-use",action="open")
        self.op("block")
        self.op("block")
        args = dict(incident=1,reason="channel_refusal",source_class="unknown",owner_approved=True)
        with self.assertRaises(ValueError):
            self.op("review-block",**args)
        self.op("end")
        self.op("review-block",**args)
        previous = self.data()
        self.assertEqual([x["action_id"] for x in previous["incidents"]],["action-1"]*2)
        with self.assertRaises(ValueError):
            self.op("review-block",**args)
        with self.assertRaises(ValueError):
            self.update(self.root,"incidents","agent",now=19)
        self.assertEqual(self.data(),previous)
        previous["incidents"][0]["review"].update(tool("sector_pace")["stamps"](10))
        self.state.write_text(json.dumps(previous))
        with self.assertRaises(ValueError):
            self.op("incidents")

    def test_incomplete_block(self):
        self.state.write_text(json.dumps(dict(self.data(),incidents={})))
        with self.assertRaisesRegex(ValueError,"STOP retained"):
            self.op("block")
        self.assertTrue(self.data()["blocked"])
