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

    def legacy(self):
        state = dict(mode="STOP", blocked=True, active=None, events=[
            dict(actor="lead", browser="browser-use", action="open", start=1, end=2)])
        self.path.write_bytes(json.dumps(state).encode() + b"\r\n")
        return state

    def correction(self, **kw):
        return json.loads(update(self.folder, "correct-legacy-block", "-", now=10,
                                 outside_scope=True, **kw))

    def test_correct_legacy_block_retains_evidence_and_stays_idle(self):
        import hashlib
        state = self.legacy()
        original = self.path.read_bytes()
        plan = self.correction()
        self.assertFalse(plan["written"])
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(set(p.name for p in self.folder.iterdir()), {"state.json", "lock"})
        result = self.correction(owner_approved=True, apply=plan["plan_sha256"])
        self.assertTrue(result["written"])
        self.assertFalse(result["network_authorized"])
        self.assertEqual(json.loads(self.path.read_bytes()), dict(state, blocked=False, legacy_unknown=False))
        record = self.folder / "legacy-correction.json"
        self.assertEqual(record.stat().st_mode & 0o777, 0o600)
        self.assertEqual(hashlib.sha256(record.read_bytes()).hexdigest(), result["receipt_sha256"])
        review = json.loads(record.read_bytes())
        self.assertEqual(review["journal"].encode(), original)
        self.assertEqual(review["decision"], "outside_scope")
        self.assertEqual(review["plan_sha256"], plan["plan_sha256"])
        public = json.loads(update(self.folder, "incidents", "-"))
        self.assertEqual(public["legacy_review"]["receipt_sha256"], result["receipt_sha256"])
        self.assertNotIn("journal", public["legacy_review"])
        self.assertEqual(update(self.folder, "status", "-"), "Mode STOP blocked False active False")
        with self.assertRaises(ValueError):
            self.begin("lead", 3)
        with self.assertRaises(ValueError):
            self.correction(owner_approved=True, apply=plan["plan_sha256"])
        update(self.folder,"supervise","lead",now=11,owner_approved=True)
        with self.assertRaises(ValueError):
            self.begin("lead",12)
        self.begin("lead",17)
        update(self.folder,"block","lead",now=18)
        update(self.folder,"end","lead",now=19)
        with self.assertRaises(ValueError):
            self.correction()
        self.assertTrue(json.loads(self.path.read_bytes())["blocked"])

    def test_correct_legacy_block_requires_exact_idle_review(self):
        import os
        state = self.legacy()
        pin = self.correction()["plan_sha256"]
        original = self.path.read_bytes()
        for kwargs in (dict(owner_approved=True), dict(apply=pin),
                       dict(owner_approved=True,apply="0"*64)):
            with self.assertRaises(ValueError):
                self.correction(**kwargs)
            self.assertEqual(self.path.read_bytes(), original)
        with self.assertRaises(ValueError):
            update(self.folder, "correct-legacy-block", "-", owner_approved=True, apply=pin)
        # An identical replacement between preview and approval is a new review.
        other = self.folder / "new"
        other.write_bytes(original)
        os.replace(other, self.path)
        with self.assertRaises(ValueError):
            self.correction(owner_approved=True, apply=pin)
        for edit in (dict(active=dict(actor="a",browser="Safari",action="open",start=1),events=[]),
                     dict(blocked=False), dict(mode="SUPERVISED"), dict(session="lead"),
                     dict(legacy_unknown=False), dict(legacy_unknown=True), dict(incidents=[]),
                     dict(events=[{"start":-1}])):
            self.path.write_text(json.dumps(dict(state, **edit)))
            before = self.path.read_bytes()
            with self.assertRaises(ValueError):
                self.correction()
            self.assertEqual(self.path.read_bytes(), before)
        self.legacy()
        update(self.folder, "block", "-", now=6)
        with self.assertRaises(ValueError):
            self.correction()

    def test_correct_legacy_block_fails_closed_on_receipt_conflict(self):
        self.legacy()
        original = self.path.read_bytes()
        pin = self.correction()["plan_sha256"]
        record = self.folder / "legacy-correction.json"
        record.write_bytes(b"prior")
        with self.assertRaises((ValueError, OSError)):
            self.correction(owner_approved=True,apply=pin)
        self.assertEqual(record.read_bytes(),b"prior")
        self.assertEqual(self.path.read_bytes(),original)
        record.unlink()
        record.symlink_to(self.path)
        with self.assertRaises((ValueError, OSError)):
            self.correction(owner_approved=True,apply=pin)
        self.assertEqual(self.path.read_bytes(),original)

    def test_correct_legacy_block_damaged_receipt_rolls_back(self):
        from unittest.mock import patch
        self.legacy()
        original = self.path.read_bytes()
        pin = self.correction()["plan_sha256"]
        record = self.folder / "legacy-correction.json"
        real_exchange = update.__globals__["exchange"]
        def interrupt(*args):
            real_exchange(*args)
            if not json.loads(self.path.read_bytes())["blocked"]:
                record.write_bytes(b"damaged")
        with patch.dict(update.__globals__, exchange=interrupt), self.assertRaises(ValueError):
            self.correction(owner_approved=True, apply=pin)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(record.read_bytes(), b"damaged")
        with self.assertRaises(ValueError):
            self.correction()

    def test_correct_legacy_block_interrupted_before_publish(self):
        from unittest.mock import patch
        self.legacy()
        original = self.path.read_bytes()
        pin = self.correction()["plan_sha256"]
        with patch("os.fsync", side_effect=OSError), self.assertRaises(OSError):
            self.correction(owner_approved=True, apply=pin)
        self.assertEqual(self.path.read_bytes(), original)
        with self.assertRaises(ValueError):
            self.correction()

    def test_correct_legacy_block_changed_directory(self):
        from unittest.mock import patch
        self.legacy()
        original = self.path.read_bytes()
        pin = self.correction()["plan_sha256"]
        save = update.__globals__["save_review"]
        def changed(*args):
            receipt = save(*args)
            self.folder.chmod(0o755)
            return receipt
        try:
            with patch.dict(update.__globals__, save_review=changed), self.assertRaises(ValueError):
                self.correction(owner_approved=True,apply=pin)
            self.assertEqual(self.path.read_bytes(),original)
        finally:
            self.folder.chmod(0o700)

    def test_correct_legacy_block_new_incident_wins(self):
        self.legacy()
        pin = self.correction()["plan_sha256"]
        update(self.folder,"block","lead",now=9)
        blocked = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.correction(owner_approved=True, apply=pin)
        self.assertEqual(self.path.read_bytes(),blocked)
        self.assertFalse((self.folder/"legacy-correction.json").exists())

    def test_correct_legacy_block_preserves_window(self):
        state = self.legacy()
        state["events"] = [dict(state["events"][0],start=16*i,end=16*i+1) for i in range(20)]
        self.path.write_text(json.dumps(state))
        def correct(**kw):
            return json.loads(update(self.folder,"correct-legacy-block","-",now=350,
                                     outside_scope=True,**kw))
        correct(owner_approved=True, apply=correct()["plan_sha256"])
        update(self.folder,"supervise","lead",now=351,owner_approved=True)
        with self.assertRaisesRegex(ValueError,"window"):
            self.begin("lead",352)
        self.begin("lead",600)

    def test_correct_legacy_block_missing_or_damaged_proof(self):
        self.legacy()
        self.correction(owner_approved=True,apply=self.correction()["plan_sha256"])
        record = self.folder/"legacy-correction.json"
        original = record.read_bytes()
        record.write_bytes(original.replace(b'outside_scope', b'other_decision'))
        with self.assertRaises(ValueError):
            update(self.folder,"supervise","lead",owner_approved=True)
        record.write_bytes(original)
        update(self.folder,"supervise","lead",owner_approved=True)
        record.unlink()
        with self.assertRaises((ValueError,OSError)):
            self.begin("lead",20)
        update(self.folder,"stop","lead")
        with self.assertRaises((ValueError,OSError)):
            update(self.folder,"supervise","lead",owner_approved=True)
        update(self.folder,"block","lead")
        self.assertTrue(json.loads(self.path.read_bytes())["blocked"])
        record.write_bytes(b"damaged")
        report = json.loads(update(self.folder,"incidents","-"))
        self.assertTrue(report["blocked"])
        self.assertFalse(report["legacy_review"]["verified"])
        self.assertEqual(len(report["incidents"]),1)

    def test_correct_legacy_block_cli(self):
        import contextlib, io, sys
        from unittest.mock import patch
        self.legacy()
        home = self.folder
        self.folder = home / ".research-ui-guard"
        self.folder.mkdir(mode=0o700)
        self.path = self.path.rename(self.folder / "state.json")
        def invoke(*args):
            buf = io.StringIO()
            with patch.object(sys, "argv", ["pace", *args]), contextlib.redirect_stdout(buf), \
                    contextlib.redirect_stderr(io.StringIO()):
                runpy.run_path(str(ROOT / "tools/sector_pace.py"),
                               init_globals={"WORKSPACE": home}, run_name="__main__")
            return buf.getvalue()
        command = ("correct-legacy-block", "--outside-scope")
        pin = json.loads(invoke(*command))["plan_sha256"]
        for args in (("stop", "--outside-scope"), ("status", "--apply", pin),
                     (*command,"--owner-approved"), (*command,"--apply",pin),
                     (*command, "--incident", "1"), ("correct-legacy-block", "lead", "--outside-scope")):
            with self.assertRaises(SystemExit) as exc:
                invoke(*args)
            self.assertNotEqual(exc.exception.code, 0)
            self.assertTrue(json.loads(self.path.read_bytes())["blocked"])
        self.assertTrue(json.loads(invoke(*command, "--apply",pin,"--owner-approved"))["written"])
        self.assertEqual(invoke("status").strip(), "Mode STOP blocked False active False")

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

