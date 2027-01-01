"""One coordinator, explicit review boundaries, no source traffic."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import test_case
import test_shift


class Stream(test_shift.ShiftCase):
    snap=test_shift.Checkpoints.snap

    def setUp(self):
        super().setUp()
        self.cli("index","refresh","--initialize")
        self.card["branch"]="P1"
        self.scratch=self.home/"Черновики r1"
        self.opening=dict(op="open",branch="P1",reader="reader",author="writer",id="shift-1",
                          since=0,scratch=str(self.scratch))
        self.start=dict(op="prepare",claim="C1",plan=self.plan)
        self.identity=dict(source="gwar",query={"last_name":"Учебная"},entities=["chelovek_donesenie"])

    def launch(self,*,profile=False,registered=False):
        selection=["--profile",self.profile] if profile else ["--workspace",self.work]
        self.proc=subprocess.Popen(
            [sys.executable,"-IB","-X","utf8",test_case.CODE/"toolkit.py",*selection,"shift","--jsonl",
             *(["--registered"] if registered else [])],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=self.home)
        def done(proc=self.proc):
            if proc.poll() is None:
                proc.stdin.close()
                proc.wait()
            for f in (proc.stdout,proc.stderr):
                f.close()
        self.addCleanup(done)
        self.steps=0

    def step(self,req,rc=0):
        raw=req if type(req) is bytes else test_shift.canonical(req)+b"\n"
        self.proc.stdin.write(raw)
        self.proc.stdin.flush()
        self.steps+=1
        line=self.proc.stdout.readline()
        if not line:
            self.fail(self.proc.stderr.read()[:512])
        out=json.loads(line)
        self.assertEqual((out["step"],out["code"]),(self.steps,rc),out)
        self.assertFalse(out["network_authorized"])
        return out

    def end(self,code=0):
        self.proc.stdin.close()
        self.assertEqual(self.proc.wait(),code)
        self.assertEqual(self.proc.stdout.read(),b"")
        self.assertEqual(self.proc.stderr.read(),b"")

    def confirm(self,preview,rc=0):
        return self.step(dict(op="confirm",plan_sha256=preview["plan_sha256"]),rc)

    def open(self,profile=False,**updates):
        self.launch(profile=profile)
        result=self.step(dict(self.opening,**updates))
        self.assertEqual(result["state"],"open")
        self.assertEqual(result["revision"],self.rev)
        self.assertTrue(result["references_valid"] and result["live_verified"])
        self.assertTrue(result["doctor_passed"])
        self.assertIn("context",result)
        self.assertFalse(result["delta"]["incomplete"])
        self.assertEqual(result["scratch"]["reader"],self.opening["reader"])
        self.assertTrue(self.scratch.is_dir())
        return result

    @staticmethod
    def review(data):
        return dict(op="record",packet_sha256=data["packet_sha256"],
                    seen=[p["page_sha256"] for p in data["packet"]["pages"]])

    def test_visit_single_process(self):
        self.open(profile=True)
        data=self.step(self.start)
        self.assertEqual(data["packet"]["plan"],self.plan)
        self.assertEqual(data["packet"]["repeat_check"]["decision"],"new")
        before=self.path.read_bytes()
        proposal=self.step(dict(self.review(data),request=self.request))
        self.assertEqual(self.report()["revision"],self.rev)
        written=self.confirm(proposal)
        self.assertEqual(written["revision"],self.rev+2)
        self.assertTrue(written["backup"]["verified"])
        self.assertEqual(written["state"],"recorded")
        export=self.home/"exchange"
        task=dict(id="Q1",reader="reader",claim="C1",events=[self.event["id"]],status="reported")
        closing=self.step(dict(op="close",tasks=[task],export=str(export)))
        self.assertFalse(export.exists())
        self.assertEqual(closing["handoff"]["tasks"][0]["receipt_state"],"recorded")
        last=self.confirm(closing,2)
        self.end(2)
        self.assertEqual(last["state"],"reconcile_export")
        self.assertEqual(last["pending_search_exports"],1)
        self.assertFalse(last["closed"])
        self.assertTrue(last["backup_verified"] and last["index_verified"])
        self.assertEqual(before,self.path.read_bytes())
        self.assertIn(self.event["id"].encode(),(export/"search-log.csv").read_bytes())

    def test_approval_not_implicit(self):
        self.open()
        packet=self.step(self.start)
        proposal=self.step(dict(self.review(packet),request=self.request))
        self.assertFalse(proposal["written"])
        self.assertIn("plan_sha256",proposal)
        self.step(dict(op="confirm",plan_sha256="0"*64),2)
        self.end(2)
        self.assertEqual(self.report()["revision"],self.rev)

    def test_bad_first_message_has_no_side_effects(self):
        self.launch()
        out=self.step(b'{"op":"open","op":"open","private":"hidden"}\n',2)
        self.assertNotIn("hidden",str(out))
        self.end(2)
        self.assertFalse(self.scratch.exists())

    def index(self,start=1,end=2):
        return dict(op="prepare",claim="C1",gwar=dict(access="allowed"),
                    plan=dict(people=["P1"],period="1900",query="Учебная",variants=[],
                              range=f"{start}-{end}",resource="gwar",resource_version="v1",
                              locator="chelovek_donesenie"))

    def note(self,pin,filename,ident="a1",interval="1-2"):
        return dict(id=ident,subjects_confirmed=True,reviewed=interval,file=[filename,pin],
                    goal="Check the unit",summary="Only the index was read",
                    timestamp="2026-01-02T03:04:05+03:00",gaps=["Original not available"],
                    next="Read original")

    def index_entry(self,packet,n=2,total=5,questions=True):
        raw=test_shift.canonical(self.snap(n,total))
        name="first.json"
        (self.scratch/name).write_bytes(raw)
        entry=self.note(test_shift.digest(raw),name)
        if questions:
            entry["questions"]=[dict(locator="Collection A",range="frame 7",question="Read unit"),
                                dict(locator="Collection A",range="frame 7",question="Read place")]
        return dict(self.review(packet),entry=entry)

    def reject_empty_index(self,interval,with_question,error):
        self.open()
        packet=self.step(self.index())
        snap=self.snap(0,0)
        snap["coverage"]["limit"]=2
        raw=test_shift.canonical(snap)
        path=self.scratch/"zero.json"
        path.write_bytes(raw)
        entry=self.note(test_shift.digest(raw),path.name,interval=interval)
        if with_question:
            entry["questions"]=[dict(locator="Collection A",range="frame 1",question="Read unit")]
        result=self.step(dict(self.review(packet),entry=entry),2)
        self.assertEqual(result["error"],error)
        self.end(2)
        self.assertEqual(self.report()["revision"],self.rev)

    def test_empty_index_cannot_invent_positions(self):
        self.reject_empty_index("1-0",False,"check_reviewed_positions")

    def test_empty_index_cannot_queue_unseen_frames(self):
        self.reject_empty_index(None,True,"no_index_hits_for_questions")

    def test_hit_type_cannot_substitute_for_checkpoint_query(self):
        self.reject_collection_change(recompute=True)

    def test_expected_fingerprint_cannot_mask_changed_collection(self):
        self.reject_collection_change(recompute=False)

    def reject_collection_change(self,*,recompute):
        self.open()
        packet=self.step(self.index())
        checkpoint=packet["checkpoint"]
        self.assertEqual(checkpoint["identity"],self.identity)
        self.assertEqual(checkpoint["fingerprint"],test_shift.digest(test_shift.canonical(self.identity)))
        misleading=self.snap(2,5)
        identity=dict(self.identity,entities=["chelovek_gospital"])
        misleading.update(identity)
        if recompute:
            misleading["fingerprint"]=test_shift.digest(test_shift.canonical(identity))
        else:
            self.assertEqual(misleading["fingerprint"],checkpoint["fingerprint"])
        for row in misleading["hits"]:
            row["_type"]=self.identity["entities"][0]
        raw=test_shift.canonical(misleading)
        path=self.scratch/"wrong-query.json"
        path.write_bytes(raw)
        entry=self.note(test_shift.digest(raw),path.name)
        out=self.step(dict(self.review(packet),entry=entry),2)
        self.assertEqual(out["error"],"checkpoint_query_changed")
        self.end(2)
        self.assertEqual(self.report()["revision"],self.rev)

    def test_two_visits_resume_and_close(self):
        opened=self.open()
        packet=self.step(self.index())
        self.assertEqual(packet["checkpoint"]["state"],"new")
        msg=self.index_entry(packet)
        saved_index=json.loads((self.scratch/"first.json").read_bytes())
        self.assertEqual(saved_index["entities"],["chelovek_donesenie"])
        self.assertEqual(saved_index["hits"][0]["_type"],"report")
        preview=self.step(msg)
        self.assertEqual(preview["frames"][0]["questions"],2)
        self.assertEqual(preview["request"]["card"]["searches"][0]["method"],"index")
        self.assertEqual(self.report()["revision"],self.rev)
        saved=self.confirm(preview)
        self.assertEqual(saved["revision"],self.rev+4)
        self.assertEqual(saved["checkpoint"]["next_offset"],2)
        self.assertEqual(saved["frames"][0]["status"],"needs_original")
        task=dict(id="Q1",reader="reader",claim="C1",events=["a1"],status="reported")
        closing=self.step(dict(op="close",tasks=[task]))
        self.assertEqual(closing["handoff"]["verified_ranges"],0)
        final=self.confirm(closing,2)
        self.end(2)
        self.rev=saved["revision"]
        prior=self.open(True,id="shift-2",since=self.rev,resume=final["resume"],
                        receipt=opened["scratch"]["receipt"])
        self.assertEqual(prior["project_open_code"],2)
        self.assertEqual(len(prior["queue"]["original_requests"]),1)
        self.assertEqual(len(prior["queue"]["original_requests"][0]["questions"]),2)
        previous=prior["previous"]["events"][0]["reuse_sha256"]
        self.assertTrue(previous)
        ext=self.step(self.index(3,10))
        self.assertEqual(ext["state"],"extend")
        self.assertEqual(ext["checkpoint"]["remaining"],3)
        copy=self.confirm(ext)
        self.assertEqual(copy["state"],"copy_ready")
        path=self.scratch/copy["checkpoint"]["copy"]
        original=(self.scratch/"first.json").read_bytes()
        self.assertEqual(path.read_bytes(),original)
        results=self.snap(5,5)
        results["coverage"]["limit"]=10
        raw=test_shift.canonical(results)
        path.write_bytes(raw)
        entry=self.note(test_shift.digest(raw),path.name,"a2","3-5")
        final=self.confirm(self.step(dict(self.review(ext),entry=entry)))
        self.assertEqual(final["revision"],self.rev+3)
        self.assertEqual((self.scratch/"first.json").read_bytes(),original)
        reuse=dict(task,id="local",events=[],reuse=[previous],status="reused",reason="Same source")
        review=self.step(dict(op="close",tasks=[reuse,dict(task,id="extend",events=["a2"])]))
        self.assertEqual([x["receipt_state"] for x in review["handoff"]["tasks"]],["reused","recorded"])
        self.assertFalse(review["handoff"]["unassigned_events"])
        result=self.confirm(review,2)
        self.assertEqual(result["pending_search_exports"],2)
        self.end(2)

    def test_expired_first_index_is_not_a_new_result(self):
        self.open()
        msg=self.index()
        msg["gwar"]["fresh_since"]="2026-02-01T10:00:00Z"
        report=self.index_entry(self.step(msg))
        report["entry"]["timestamp"]="2026-02-02T18:00:00Z"
        denied=self.step(report,2)
        self.assertEqual(denied["error"],"checkpoint_too_old")
        self.end(2)
        self.assertEqual(self.report()["revision"],self.rev)

    def test_older_backup_cannot_resume_a_later_handoff(self):
        opened=self.open()
        req=self.index_entry(self.step(self.index()))
        recorded=self.confirm(self.step(req))
        task=dict(id="Q1",reader="reader",claim="C1",events=["a1"],status="reported")
        final=self.confirm(self.step(dict(op="close",tasks=[task])),2)
        self.end(2)
        # Both backup files and digests are genuine. Only one contains this shift.
        resume=dict(final["resume"],backup_name=recorded["backup"]["file"],
                    backup_sha256=recorded["backup"]["sha256"])
        self.launch()
        out=self.step(dict(self.opening,id="shift-2",since=recorded["revision"],resume=resume,
                           receipt=opened["scratch"]["receipt"]),2)
        self.assertFalse(out.get("previous"))
        self.end(2)
        self.assertEqual(self.report()["revision"],recorded["revision"])

    def test_instruction_change_before_close_invalidates_visit(self):
        self.open()
        (self.work/"krk.sh").write_bytes(b"Local review required\n")
        denied=self.step(dict(op="close",tasks=[]),2)
        self.end(2)
        self.assertNotIn("handoff",denied)

    def test_lost_confirmation_session_never_retries(self):
        self.open()
        packet=self.step(self.start)
        proposal=self.step(dict(self.review(packet),request=self.request))
        self.assertTrue(proposal["plan_sha256"])
        self.proc.stdin.close()
        out=json.loads(self.proc.stdout.readline())
        self.assertEqual(out["error"],"interrupted_or_invalid_line")
        self.end(2)
        self.assertEqual(self.report()["revision"],self.rev)

    def test_registered_requires_visit_opt_in(self):
        self.open()
        refusal=self.step(dict(self.start,registered=True),2)
        self.assertEqual(refusal["error"],"scope_not_selected")
        self.assertNotIn("packet",refusal)
        self.end(2)

    def test_no_case_export_to_reader(self):
        other=self.home/"another"
        self.call("store","scratch",other,"--reader","other")
        self.open()
        dest=other/"package"
        result=self.step(dict(op="close",tasks=[],export=str(dest)),2)
        self.end(2)
        self.assertFalse(dest.exists())
        self.assertNotIn("plan_sha256",result)

    def test_report_origin_is_usable_when_original_arrives(self):
        self.open()
        req=self.index_entry(self.step(self.index()))
        recorded=self.confirm(self.step(req))
        self.proc.stdin.close()
        self.assertEqual(json.loads(self.proc.stdout.readline())["state"],"stopped")
        self.end(2)
        frame,=self.call("scan-review","queue")["original_requests"]
        image=self.work/"images/index.png"
        image.parent.mkdir(exist_ok=True)
        image.write_bytes(b"\x89PNG\r\n\x1a\nsynthetic only")
        media=dict(kind="original",file="images/index.png",sha256=test_shift.digest(image.read_bytes()))
        notes=[dict(resource=frame["resource"],locator=frame["locator"],range=frame["range"],
                    question=msg["text"],worker=msg["worker"],origin=msg["source"]["origin"],
                    media=media) for msg in frame["questions"]]
        args=["research","readings","--revision",str(recorded["revision"]),"--author","writer"]
        plan=self.call(*args,body=notes)
        self.assertEqual(plan["frames"][0]["questions"],2)
        self.call(*args,"--apply",plan["plan_sha256"],body=notes)
        queue=self.call("scan-review","queue")
        self.assertFalse(queue["original_requests"])
        pending,=queue["pending"]
        self.assertEqual(pending["questions"],frame["questions"])
        self.assertFalse([x for x in self.call("research","recover","--since",str(self.rev))["rows"]
                          if x["key"].startswith("@index-")])

    def test_scratch_is_private_even_if_selected_for_temp(self):
        from unittest.mock import patch
        other=self.home/"other"
        self.call("store","scratch",other,"--reader","someone")
        temp=other/"temp"
        temp.mkdir()
        dest=other/"case"
        for value in (temp,other):
            with self.subTest(temp=value),patch.dict(os.environ,TMPDIR=str(value)):
                self.cli("case","export",dest,rc=1)
                self.assertFalse(dest.exists())
        # The mandatory doctor's case round-trip itself refuses to export
        # through a reader. No working session may start in that environment.
        before=set(other.iterdir())
        with patch.dict(os.environ,TMPDIR=str(other),TEMP=str(other),TMP=str(other)):
            self.launch()
            stopped=self.step(self.opening,2)
            self.end(2)
            self.assertEqual(stopped["error"],"check_doctor")
        self.assertEqual(set(other.iterdir()),before)
        self.assertFalse(self.scratch.exists())
        self.assertFalse(dest.exists())

    def test_writer_cannot_swap_profile_between_steps(self):
        self.open(True)
        self.profile.write_text(json.dumps({"workspace":str(self.home/"Test case")}))
        stop=self.step(self.start,2)
        self.assertEqual(stop["error"],"profile_changed")
        self.assertNotIn("packet",stop)
        self.end(2)

    def test_source_change_after_proposal_keeps_all_three_records_out(self):
        self.open()
        msg=self.index_entry(self.step(self.index()))
        proposal=self.step(msg)
        path=self.scratch/"first.json"
        path.write_bytes(path.read_bytes()+b" ")
        rejected=self.confirm(proposal,2)
        self.assertEqual(rejected["error"],"scratch_input_changed")
        self.assertFalse(rejected["written"])
        self.end(2)
        self.assertEqual(self.report()["revision"],self.rev)
        self.assertFalse(self.call("scan-review","queue")["original_requests"])

    def test_concurrent_writer_between_review_and_commit(self):
        self.open()
        msg=self.index_entry(self.step(self.index()))
        proposal=self.step(msg)
        self.cli("store","record","--author","late",data=json.dumps(self.card))
        stop=self.confirm(proposal,2)
        self.end(2)
        self.assertEqual(stop["error"],"revision_changed")
        self.assertFalse(stop.get("written"))
        self.assertEqual(self.report()["revision"],self.rev+1)

    def test_missing_page_and_changed_event_block_the_entire_write(self):
        self.open()
        data=self.step(self.start)
        req=dict(self.review(data),request=self.request)
        req["seen"]=[]
        self.step(req,2)
        self.end(2)
        self.assertEqual(self.report()["revision"],self.rev)
        self.scratch=self.home/"reader2"
        self.open(scratch=str(self.scratch))
        packet=self.step(self.start)
        self.event.update(query="Unreviewed name")
        stop=self.step(dict(self.review(packet),request=self.request),2)
        self.assertEqual(stop["error"],"plan_changed")
        self.end(2)
        self.assertEqual(self.report()["revision"],self.rev)

    def interleaved_confirm(self,inject,export=None,*,mode="ordinary"):
        """Mutate an input at the publication boundary, not just between prompts."""
        from contextlib import redirect_stdout
        import io
        import runpy
        from types import SimpleNamespace
        from unittest.mock import patch
        app=SimpleNamespace(**runpy.run_path(str(test_case.CODE/"toolkit.py")))
        a=SimpleNamespace(profile=None,workspace=self.work,args=["--jsonl"])
        module=app.load("shift_session",self.work)
        current=module.Session(a,app)
        out=io.StringIO()
        def latest():
            answer=json.loads(out.getvalue().splitlines()[-1])
            self.assertEqual(answer["code"],0,answer)
            return answer
        def chat():
            if mode=="open":
                inject(current)
            yield self.opening
            if mode=="open":
                return
            latest()
            if mode=="prepare":
                inject(current)
                yield self.start
                return
            if export:
                yield dict(op="close",tasks=[],export=str(export))
            elif mode in ("index","extend"):
                yield self.index()
                yield self.index_entry(latest(),questions=mode!="extend")
                if mode=="extend":
                    yield dict(op="confirm",plan_sha256=latest()["plan_sha256"])
                    self.assertTrue(latest()["written"])
                    yield self.index(3,5)
                    ext=latest()
                    yield dict(op="confirm",plan_sha256=ext["plan_sha256"])
                    path=self.scratch/latest()["checkpoint"]["copy"]
                    raw=test_shift.canonical(self.snap(5,5))
                    path.write_bytes(raw)
                    entry=self.note(test_shift.digest(raw),path.name,"a2","3-5")
                    yield dict(self.review(ext),entry=entry)
            else:
                yield self.start
                yield dict(self.review(latest()),request=self.request)
            ask=latest()
            inject(current)
            yield dict(op="confirm",plan_sha256=ask["plan_sha256"])
        seq=chat()
        def read(n):
            item=next(seq,None)
            return test_shift.canonical(item)+b"\n" if item else b""
        with patch.object(module,"Session",return_value=current), redirect_stdout(out), \
                patch.dict(sys.modules,{app.__name__:app}), \
                patch.object(sys,"stdin",SimpleNamespace(buffer=SimpleNamespace(readline=read))):
            code=module.run(a,app)
        answer=json.loads(out.getvalue().splitlines()[-1])
        expected=3 if export else {"open":1,"prepare":2,"extend":8}.get(mode,4)
        self.assertEqual((code,answer["state"],answer["step"]),(2,"stopped",expected),answer)
        return answer

    def test_backup_gains_sidecar_before_write(self):
        def inject(current):
            r=current.r
            backup=r.backup
            def contaminated(db):
                path,pin=backup(db)
                Path(str(path)+"-wal").write_bytes(b"unexpected")
                return path,pin
            r.backup=contaminated
        answer=self.interleaved_confirm(inject)
        self.assertFalse(answer["written"])
        self.assertFalse(answer["backup"]["verified"])
        self.assertEqual(self.report()["revision"],self.rev)

    def test_backup_lost_after_commit_is_a_write(self):
        def inject(current):
            r=current.r
            write=r.write_cards
            def remove(db,*a,**kw):
                result=write(db,*a,**kw)
                if hasattr(db,"check_paths"):
                    for path in r.ARCH.glob("snapshot-*.sqlite"):
                        if os.name=="nt":
                            # The Windows handle prevents replacement. A new
                            # sidecar still invalidates a standalone snapshot.
                            Path(str(path)+"-wal").write_bytes(b"unexpected")
                        else:
                            path.unlink()
                return result
            r.write_cards=remove
        answer=self.interleaved_confirm(inject)
        self.assertTrue(answer["written"])
        self.assertFalse(answer["backup"]["verified"])
        self.assertEqual(answer["revision"],self.rev+2)
        self.assertEqual(self.report()["revision"],self.rev+2)

    def test_late_conflict_does_not_hide_published_export(self):
        export=self.home/"export"
        def inject(current):
            r=current.r
            local=r.case_format["run"].__globals__
            original=local["publish"]
            def conflict(*a,**kw):
                original(*a,**kw)
                self.cli("store","record","--author","late",data=json.dumps(self.card))
            local["publish"]=conflict
        answer=self.interleaved_confirm(inject,export)
        self.assertTrue((export/"search-log.csv").is_file())
        self.assertTrue(answer["export_created"])
        self.assertTrue(answer["recheck_export"])
        self.assertIn("backup_sha256",answer)
        self.assertFalse(answer.get("closed"))
        self.assertNotIn("close_receipt",answer)
        self.assertNotIn("resume",answer)
        self.assertEqual(self.report()["revision"],self.rev+1)

    def test_closed_resume_needs_next_shift_and_exact_revision(self):
        opened=self.open()
        final=self.confirm(self.step(dict(op="close",tasks=[])))
        self.end()
        self.assertTrue(final["closed"])
        self.assertEqual(final["resume"]["receipt_sha256"],final["close_receipt"])
        options=dict(self.opening,receipt=opened["scratch"]["receipt"],resume=final["resume"])
        for shift,since in (("shift-1",self.rev),("shift-2",0)):
            with self.subTest(shift=shift,since=since):
                self.launch()
                stopped=self.step(dict(options,id=shift,since=since),2)
                self.end(2)
                self.assertEqual(stopped["error"],"check_shift_continuity")
        prior=self.open(True,**dict(options,id="shift-2",since=self.rev))
        self.assertEqual(prior["previous"]["revision"],self.rev)
        self.assertTrue(self.confirm(self.step(dict(op="close",tasks=[])))["closed"])
        self.end()

    def test_returned_backup_name_must_belong_to_the_archive(self):
        def inject(current):
            r=current.r
            backup=r.backup
            def wrong_folder(db):
                path,pin=backup(db)
                return self.home/path.name,pin
            r.backup=wrong_folder
        answer=self.interleaved_confirm(inject)
        self.assertFalse(answer["written"])
        self.assertFalse(answer["backup"]["verified"])
        self.assertEqual(self.report()["revision"],self.rev)

    def clear_scan(self):
        import test_scan_review
        example=test_scan_review.ScanReview
        self.image="recovered-"+"a"*64+"/first.png"
        self.raw,self.reason,self.answer=example.raw,example.reason,example.answer
        image=self.work/self.image
        image.parent.mkdir()
        image.write_bytes(self.raw)
        example.resolve(self,example.flag(self))
        self.rev=self.report()["revision"]
        self.cli("index","refresh")
        return image

    def test_prepare_does_not_report_an_excluded_scan_after_replacement(self):
        path=self.clear_scan()
        def inject(current):
            inventory=current.batch.inventory
            count=0
            def change(*a,**kw):
                nonlocal count
                count+=1
                result=inventory(*a,**kw)
                if count==2:
                    path.write_bytes(b"changed")
                return result
            current.batch.inventory=change
        answer=self.interleaved_confirm(inject,mode="prepare")
        self.assertNotIn("packet",answer)
        self.assertEqual(path.read_bytes(),b"changed")
        self.assertEqual(self.report()["revision"],self.rev)

    def during_backup(self,current,change):
        load=current.app.load
        def wrapped(name,root):
            mod=load(name,root)
            if name=="shift_handoff":
                matches=mod.backup_matches
                def run(*a,**kw):
                    matched=matches(*a,**kw)
                    if matched:
                        change()
                    return matched
                mod.backup_matches=run
            return mod
        current.app.load=wrapped

    def test_scan_changed_while_checking_backup_blocks_negative_event(self):
        path=self.clear_scan()
        def inject(current):
            self.during_backup(current,lambda:path.write_bytes(b"changed"))
        answer=self.interleaved_confirm(inject)
        self.assertFalse(answer["written"])
        self.assertEqual(path.read_bytes(),b"changed")
        self.assertEqual(self.report()["revision"],self.rev)

    def test_direct_preview_pins_file_identity_even_without_inspect(self):
        self.open()
        request=self.index_entry(self.step(self.index()))
        preview=self.step(request)
        source=self.scratch/"first.json"
        replacement=self.scratch/"another.json"
        replacement.write_bytes(source.read_bytes())
        replacement.replace(source)
        refusal=self.confirm(preview,2)
        self.assertEqual(refusal["error"],"checkpoint_changed")
        self.end(2)
        self.assertEqual(self.report()["revision"],self.rev)
        self.assertFalse(self.call("scan-review","queue")["original_requests"])

    def test_changed_checkpoint_while_checking_backup_blocks_all_cards(self):
        source=self.scratch/"first.json"
        def inject(current):
            self.during_backup(current,lambda:source.write_bytes(b"changed"))
        answer=self.interleaved_confirm(inject,mode="index")
        self.assertFalse(answer["written"])
        self.assertEqual(source.read_bytes(),b"changed")
        self.assertEqual(self.report()["revision"],self.rev)
        self.assertFalse(self.call("scan-review","queue")["original_requests"])

    def test_changed_predecessor_while_confirming_extension_blocks_the_event(self):
        source=self.scratch/"first.json"
        def inject(current):
            self.during_backup(current,lambda:source.write_bytes(b"changed"))
        answer=self.interleaved_confirm(inject,mode="extend")
        self.assertFalse(answer["written"])
        self.assertEqual(source.read_bytes(),b"changed")
        self.assertEqual(self.report()["revision"],self.rev+3)

    def test_registered_scope_requires_both_flags(self):
        self.launch(registered=True,profile=True)
        self.step(self.opening)
        packet=self.step(dict(self.start,registered=True))
        self.assertTrue(packet["packet"]["registered"])
        saved=self.confirm(self.step(dict(self.review(packet),request=self.request)))
        self.assertTrue(saved["written"])
        self.step(b'{}\n',2)
        self.end(2)
        self.assertEqual(self.report()["revision"],self.rev+2)

    def test_large_delta_must_be_read_completely(self):
        import test_cards
        card=json.loads((test_case.CODE/"examples/card.json").read_bytes())
        rows=[dict(card,id=f"note-{i}") for i in range(251)]
        self.rev=json.loads(test_cards.Cards.batch(self,rows))["revision"]
        self.launch()
        first=self.step(self.opening)
        self.assertTrue(first["delta"]["incomplete"])
        result=self.step(self.start,2)
        self.assertEqual(result["error"],"read_all_changes")
        self.end(2)
        self.launch()
        reopened=self.step(dict(self.opening,receipt=first["scratch"]["receipt"]))
        self.assertEqual(first["delta"],reopened["delta"])
        second=self.step(dict(op="more"))["delta"]
        self.assertFalse(second["incomplete"])
        self.assertEqual([x["version"] for x in first["delta"]["rows"]+second["rows"]],
                         list(range(self.rev,0,-1)))
        self.assertTrue(self.confirm(self.step(dict(op="close",tasks=[])))["closed"])
        self.end()

    def test_scratch_created_after_export_preview_is_not_a_destination(self):
        from unittest.mock import patch
        other=self.home/"waiting"
        other.mkdir()
        target=other/"case"
        def inject(current):
            other.rmdir()
            self.call("store","scratch",other,"--reader","someone")
            os.environ["TMPDIR"]=str(other)
        with patch.dict(os.environ):
            answer=self.interleaved_confirm(inject,target)
        self.assertFalse(answer.get("export_created"))
        self.assertNotIn("resume",answer)
        self.assertFalse(target.exists())

    def change_claim_late(self,mode):
        path=self.work/"registers/claims-register.csv"
        initial=path.read_bytes()
        revised=initial.replace(b"C1,P1;P2,",b"C1,P2,")
        self.assertNotEqual(initial,revised)
        def inject(current):
            if mode=="open":
                create=current.scratch
                def late(receipt):
                    create(receipt)
                    path.write_bytes(revised)
                current.scratch=late
                return
            inventory=current.batch.inventory
            count=0
            def change(*a,**kw):
                nonlocal count
                count+=1
                if count==(2 if mode=="prepare" else 3):
                    path.write_bytes(revised)
                return inventory(*a,**kw)
            current.batch.inventory=change
        try:
            answer=self.interleaved_confirm(inject,mode=mode)
            self.assertEqual(path.read_bytes(),revised)
            self.assertNotIn("packet",answer)
            self.assertNotIn("live_verified",answer)
            if mode=="open":
                self.assertTrue(answer["scratch_created"])
            else:
                self.assertFalse(answer["written"])
        finally:
            path.write_bytes(initial)
        self.assertEqual(self.report()["revision"],self.rev)
        self.cli("store","verify","--live")

    def test_open_checks_the_registers_after_scratch(self):
        self.change_claim_late("open")

    def test_prepare_checks_the_registers_after_catalog(self):
        self.change_claim_late("prepare")

    def test_record_checks_the_registers_after_catalog(self):
        self.change_claim_late("record")
