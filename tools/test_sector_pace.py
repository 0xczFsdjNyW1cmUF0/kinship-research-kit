"""Offline interlock tests. Never modify production state or start the browser."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import runpy
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
update=runpy.run_path(str(ROOT/'tools/sector_pace.py'))['update']

class Pace(unittest.TestCase):
    def setUp(self):
        import os
        self.addCleanup(os.umask,os.umask(0o077))
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.path=self.folder/'state.json'
        self.path.touch(mode=0o600)
        self.reset('SUPERVISED')

    def reset(self, mode):
        self.path.write_text(json.dumps(dict(mode=mode, session='agent' if mode=='SUPERVISED' else None, active=None, blocked=False, events=[])))

    def begin(self, actor='agent', now=1, browser='browser-use'):
        update(self.folder,'begin',actor,browser,'search',now=now)

    def test_no_tmp_outside_state(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            first,other=base/'first',base/'other'
            for root in (first,other):
                root.mkdir()
                (root/'state.json').write_bytes(self.path.read_bytes())
            real=os.open
            def swap(path,flags,*args,**kwargs):
                if flags & os.O_EXCL and not (base/'saved').exists():
                    first.rename(base/'saved')
                    first.symlink_to(other,target_is_directory=True)
                return real(path,flags,*args,**kwargs)
            with patch.object(os,'open',swap),self.assertRaises((ValueError,OSError)):
                update(first,'block','a')
            self.assertEqual(list(other.iterdir()),[other/'state.json'])
            self.assertEqual({p.name for p in (base/'saved').iterdir()},{'state.json','lock'})
    def test_concurrent_stop(self):
        import os
        from unittest.mock import patch
        real=os.open
        def stop(path,flags,*args,**kwargs):
            if flags & os.O_EXCL:self.reset('STOP')
            return real(path,flags,*args,**kwargs)
        with patch.object(os,'open',stop):
            with self.assertRaises(ValueError):self.begin()
        self.assertEqual(json.loads(self.path.read_bytes())['mode'],'STOP')
    def test_tmp_replaced(self):
        import os
        from unittest.mock import patch
        real=os.fsync
        def replace(fd):
            real(fd)
            for p in self.folder.iterdir():
                if p.stat().st_ino==os.fstat(fd).st_ino:
                    p.unlink()
                    p.write_bytes(self.path.read_bytes())
        with patch.object(os,'fsync',replace):
            with self.assertRaises(ValueError):update(self.folder,'block','a')
    def test_linked_files(self):
        for name in ('state.json','lock'):
            for hard in (True,False):
                with self.subTest(name=name,hard=hard),tempfile.TemporaryDirectory() as d:
                    directory=Path(d)
                    target=directory/'real'
                    target.write_bytes(self.path.read_bytes())
                    path=directory/name
                    if name=='lock':(directory/'state.json').write_bytes(target.read_bytes())
                    if hard:path.hardlink_to(target)
                    else:path.symlink_to(target)
                    with self.assertRaises(ValueError):update(directory,'block','a')
                    self.assertFalse(json.loads(target.read_text())['blocked'])
    def test_directory_switch(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            first,other=base/'first',base/'other'
            for root in (first,other):
                root.mkdir()
                (root/'state.json').write_bytes(self.path.read_bytes())
            real=Path.is_dir
            def swap(path):
                valid=real(path)
                if path==first and not path.is_symlink():
                    first.rename(base/'saved')
                    first.symlink_to(other,target_is_directory=True)
                return valid
            with patch.object(Path,'is_dir',swap):
                try:update(first,'block','a')
                except ValueError:pass
            self.assertFalse(json.loads((other/'state.json').read_bytes())['blocked'])
    def test_directory_replaced_after_stat(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            first,other=base/'first',base/'other'
            for root in (first,other):
                root.mkdir()
                (root/'state.json').write_bytes(self.path.read_bytes())
            real=Path.lstat
            def swap(path):
                info=real(path)
                if path==first and not (base/'saved').exists():
                    first.rename(base/'saved')
                    first.symlink_to(other,target_is_directory=True)
                return info
            with patch.object(Path,'lstat',swap),self.assertRaises((ValueError,OSError)):
                update(first,'block','a')
            self.assertFalse(json.loads((other/'state.json').read_bytes())['blocked'])
    def test_linked_folder(self):
        alias=self.folder/'alias'
        alias.symlink_to(self.folder,target_is_directory=True)
        with self.assertRaises(ValueError):update(alias,'block','a')

    def test_duplicate_keys(self):
        for keys in ['"mode":"STOP","mode":"SUPERVISED","blocked":false',
                     '"mode":"SUPERVISED","blocked":true,"blocked":false',
                     '"mode":"SUPERVISED","blocked":false,"extra":{"a":1,"a":2}']:
            raw='{'+keys+',"active":null,"events":[]}'
            with self.subTest(keys=keys):
                self.path.write_text(raw)
                with self.assertRaises(ValueError):self.begin()
                self.assertEqual(self.path.read_text(),raw)
    def test_session_binding(self):
        self.reset("STOP")
        update(self.folder,"supervise","alpha",owner_approved=True)
        self.assertRaises(ValueError,self.begin,"beta")
        self.begin("alpha")
        update(self.folder,"stop","other",now=2)
        update(self.folder,"end","alpha",now=3)
        update(self.folder,"supervise","beta",owner_approved=True)
        self.assertRaises(ValueError,self.begin,"alpha",20)
        self.begin("beta",20)

    def test_stop(self):
        self.reset('STOP')
        self.assertRaises(ValueError,self.begin)

    def test_missing_or_damaged(self):
        self.path.rename(self.folder/'old')
        self.assertRaises(FileNotFoundError,self.begin)
        self.path.write_text('broken')
        self.assertRaises(ValueError,self.begin)

    def test_bad_timeline(self):
        for pairs in [[(98,99),(50,51)],[(1,29),(25,30)],[(9,3)],[(1,float('nan'))],[(float('-inf'),3)],[(1,2),(4,5)]]:
            with self.subTest(pairs=pairs):
                events=[dict(actor='test',browser='Safari',action='open',start=a,end=b) for a,b in pairs]
                self.path.write_text(json.dumps(dict(mode='SUPERVISED',session='agent',active=None,blocked=False,events=events)))
                self.assertRaises(ValueError,self.begin,now=100)
    def test_bad_clock(self):
        self.assertRaises(ValueError,self.begin,now=float('nan'))
    def test_shared(self):
        self.begin()
        self.assertRaises(ValueError,self.begin,'zcode',100,'Safari')
        self.assertRaises(ValueError,update,self.folder,'end','zcode',now=120)
        update(self.folder,'end','agent',now=130)
        self.assertRaises(ValueError,self.begin,'agent',144,'Safari')
        self.begin('agent',145,'Safari')

    def test_block_survives_end(self):
        self.begin()
        update(self.folder,'block','zcode',now=2)
        update(self.folder,'end','agent',now=3)
        self.assertRaises(ValueError,self.begin,'agent',5000,'Safari')

    def test_sliding_window(self):
        for i in range(20):
            self.begin(now=i*16)
            update(self.folder,'end','agent',now=i*16+1)
        self.assertRaises(ValueError,self.begin,'agent',599,'Safari')
        self.begin('agent',600,'Safari')

    def test_concurrent(self):
        def attempt(i):
            try:
                self.begin()
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=5) as pool:
            self.assertEqual(sum(pool.map(attempt, range(5))),1)

    def test_invalid_channel(self):
        self.assertRaises(ValueError,self.begin,'agent',0,'curl')

