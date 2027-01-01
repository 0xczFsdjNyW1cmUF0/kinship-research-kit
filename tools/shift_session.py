"""A single-writer, offline JSONL visit. No locks or write transactions across prompts."""
from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
from types import SimpleNamespace


LIMIT=4*1024**2


class Stop(ValueError):
    """Only fixed messages may leave a failed request."""


def need(ok,error="check_shift_request"):
    if not ok:
        raise Stop(error)


def fields(row,required,allowed=()):
    need(type(row) is dict and set(required)<=row.keys()<=set(required)|set(allowed))


def delta(r,db,since,offset):
    rows,more=r.delta_rows(db,since,250,offset)
    return dict(since=since,offset=offset,rows=rows,incomplete=more)


class Session:
    def __init__(self,a,app):
        self.a,self.app=a,app
        self.flow=app.load("project_flow",app.CODE)
        self.idle=None
        self.rev=None
        self.step=0
        self.pending=None
        self.prepared=None
        self.reader_view=None
        self.offset=0
        self.done=False
        self.effects={}
        self.nonce=secrets.token_hex(32)

    def shutdown(self):
        if self.idle is not None:
            self.idle.close()
            self.idle=None

    def initialize(self):
        app,a=self.app,self.a
        code,health=self.flow.capture(app.doctor,["--self-test"])
        need(not code and health["schema"]==1 and not health["problems"]
             and health["self_test"]=="passed" and health["network_authorized"] is False
             and {"project","store","research","shift","case","scan-review"}<=set(health["commands"]),
             "check_doctor")
        self.root,self.pin=app.profile(a.profile) if a.profile else (a.workspace,None)
        app.boundary["workspace"](self.root)
        app.check_folder(self.root)
        r=self.r=app.load("research",self.root)
        r.ARCHIVE_SIGNATURE=self.pin or r.ARCHIVE_SIGNATURE
        self.workspace=r.workspace_id()
        self.s=app.load("shift",self.root)
        self.batch=app.load("research_session",self.root)
        self.handoff=app.load("shift_handoff",self.root)
        self.reports=app.load("shift_reports",self.root)
        self.links=app.load("agent_link",self.root)
        self.skills=app.load("skill_changes",self.root)
        self.info,self.same_skill=self.skills.reviewed(None,r,app)
        need(self.skills.allows_local(self.info),"review_skill_compatibility")
        instructions=self.links.inspect_instructions(r,app)
        need(not instructions["conflict"],"review_instruction_conflicts")
        self.policy=instructions["review_sha256"]
        self.visit_pin=r.sha(json.dumps([self.policy,self.info],sort_keys=True).encode())
        self.archive=app.manifest(r)
        self.idle=r.connect(r.DB)
        self.epoch=self.version()
        self.registered="--registered" in a.args
        self.check()

    def version(self):
        self.idle.check_paths()
        need(not self.idle.in_transaction,"unexpected_transaction")
        return self.idle.execute("pragma data_version").fetchone()[0]

    def selector(self):
        if self.a.profile:
            path=self.app.checked_path(str(self.a.profile))
            need(self.app.profile(path)==(self.root,self.pin),"profile_changed")
        self.app.check_folder(self.app.checked_path(str(self.root)))
        need(self.r.workspace_id()==self.workspace,"workspace_changed")
        need(self.version()==self.epoch,"revision_changed")

    def check(self):
        self.selector()
        self.links.recheck_instructions(self.r,self.app,self.policy)
        need(self.same_skill(),"skill_changed")
        need(self.r.read(self.app.MARK,exact=True)==self.archive==self.app.manifest(self.r),
             "archive_changed")

    def lifecycle(self,mode,args,**kw):
        return self.flow.capture(lambda:self.flow.lifecycle(
            mode,["--json",*args],self.r,self.app,self.selector,expected_visit_pin=self.visit_pin,**kw))

    def observe_open(self,db,files,rev,retired):
        """Use project open's live, verified transaction. Never trust a second, unfenced view."""
        r=self.r
        need(0<=self.since<=rev,"invalid_shift_base")
        counts=r.case_format["audit"](files,r.boundary)
        with redirect_stdout(io.StringIO()) as out:
            r.branch_context(db,self.branch,retired)
        legacy=[]
        observations=[]
        scans={x["key"]:x for x in r.review["scan_rows"](db,legacy,observations=observations)}
        self.observations=observations
        self.retired=retired
        groups=list(r.review["reading_groups"](db))
        queue=self.app.load("scan_review",r.ROOT).queue(db,r,self.app,retired,scans,groups,legacy)
        self.initial=dict(revision=rev,context=out.getvalue(),queue=queue,
                          references_valid=True,registers=counts,delta=delta(r,db,self.since,0))

    def scratch(self,receipt):
        a=SimpleNamespace(reader=self.reader,path=self.path,receipt=receipt,cleanup=None,
                          inspect=receipt is not None,snapshot_sha256=[])
        mod=self.app.load("scratch",self.root)
        result,code=mod.operate(a,self.r,self.app,self.selector,directory_only=True)
        need(not code and result["state"]==("created" if receipt is None else "inspected"),
             "review_scratch_receipt")
        self.reader_dir=dict(reader=self.reader,path=str(self.path),
                             receipt=receipt or result["cleanup_sha256"])
        if receipt is None:
            self.effects["scratch_created"]=True

    def resume(self,previous,count):
        """Only this workflow's published receipt can carry an unfinished CSV handoff."""
        fields(previous,{"receipt_sha256","backup_name","backup_sha256"})
        pin=previous["receipt_sha256"]
        need(self.batch.DIGEST.fullmatch(pin),"check_previous_receipt")
        r,s=self.r,self.s
        path=r.ARCH/("shift-"+pin+".json")
        raw=r.boundary["read_private"](path)
        need(r.sha(raw)==pin,"check_previous_receipt")
        item=json.loads(raw,object_pairs_hook=r.unique_object)
        backup=dict(file=previous["backup_name"],sha256=previous["backup_sha256"],external_files=False)
        need(item["schema"]==1 and item["workspace"]==self.workspace and item["policy"]==self.visit_pin
             and item["revision"]==self.rev and item["handoff"]["pending_search_exports"]==count
             and item["closed"] is (not count) and item["backup"]==backup,"changed_handoff")
        need(item["shift_id"]!=self.shift and self.since==self.rev,"check_shift_continuity")
        manifest=dict(item["shift_tasks"],scratch=[self.reader_dir])
        a=SimpleNamespace(since=item["handoff"]["since"],shift_stdin=True,shift_manifest=manifest)
        with ExitStack() as hold:
            need(self.handoff.backup_matches(r,self.app,backup["file"],backup["sha256"],hold=hold),
                 "check_previous_backup")
            self.saved_events={}
            report,digest,stable=self.handoff.collect(a,r,self.app,self.check,self.visit_pin,
                                                     expected=self.rev,guards=s,indexes=self.saved_events)
            need(digest==item["handoff_sha256"] and report==item["handoff"]
                 and item["store_sha256"]==report["store_sha256"]
                 and not report.get("reading_holds"),"changed_handoff")
            index_guards=[]
            index=self.app.load("onboard_check",self.root).index_status(r,self.app,guards=index_guards)
            need(index["verified"] and index==item["index"],"index_changed")
            stable(index_guards)
            need(r.boundary["read_private"](path)==raw,"check_previous_receipt")
        return report

    def open(self,msg):
        fields(msg,{"op","branch","id","author","reader","since","scratch"},{"receipt","resume"})
        need(msg["op"]=="open" and type(msg["since"]) is int and msg["since"]>=0)
        self.initialize()
        r=self.r
        self.reader,self.author,self.branch,self.shift=(msg[k] for k in ("reader","author","branch","id"))
        self.since=msg["since"]
        r.check_author(self.author)
        r.check_branch(self.branch)
        r.events["identifier"](self.shift,r.UNSAFE_CARD)
        need(self.batch.READER.fullmatch(self.reader),"check_reader")
        need(isinstance(msg["scratch"],str) and Path(msg["scratch"]).is_absolute(),"absolute_scratch_required")
        self.path=self.app.checked_path(msg["scratch"])
        if "receipt" in msg:
            need(self.batch.DIGEST.fullmatch(msg["receipt"]),"review_scratch_receipt")
        index_checks=[]
        code,opened=self.lifecycle("open",[],on_open=self.observe_open,index_checks=index_checks)
        pending=opened.get("pending_search_exports",0)
        next_step=opened["next_action"]
        if code or not opened["ready"]:
            need(code==2 and next_step=="reconcile_export" and pending and "resume" in msg
                 and "receipt" in msg,"review_project_open")
        need(opened["local_ready"] and opened["cards_v2"] and opened["active_case"]
             and opened["index_verified"] and self.info==opened["compatibility"]
             and opened["revision"]==self.initial["revision"],"check_case_or_index")
        self.rev=self.start=opened["revision"]
        need("resume" not in msg or "receipt" in msg,"review_scratch_receipt")
        self.scratch(msg.get("receipt"))
        self.resumed="resume" in msg
        if self.resumed:
            self.initial["previous"]=self.resume(msg["resume"],pending)
        self.check()
        # Creating or checking private scratch can take time. Do not hand
        # the caller a stale context even when SQLite itself is unchanged.
        need(index_checks and all(valid() for valid in index_checks),"index_changed")
        r.verify_documents(self.idle,self.retired)
        need(r.review["scans_unchanged"](self.observations),"original_changed")
        self.selector()
        if self.initial["delta"]["incomplete"]:
            self.offset=len(self.initial["delta"]["rows"])
        opening,self.initial=self.initial,None
        if self.resumed:
            self.reader_view=self.retired,self.observations
        del self.observations,self.retired
        return dict(opening,state="open",scratch=self.reader_dir,doctor_passed=True,
                    live_verified=True,compatibility=self.info,material_status=opened["material_status"],
                    cards_v2=True,index_verified=True,checkpoint_adapter=opened["checkpoint_adapter"],
                    project_open_code=code,pending_search_exports=pending,next_action=next_step)

    def authorize(self,action,msg,raw,preview):
        # The public confirmation binds a single reviewed step. The native
        # operation independently recomputes its own digest during confirmation.
        pin=self.r.sha(self.s.encode(["shift-session-v1",self.workspace,self.nonce,self.rev,self.step,
                                      self.visit_pin,self.reader_dir,self.shift,action,msg,raw]).encode())
        self.pending=(pin,action,msg,raw)
        return dict(preview,plan_sha256=pin)

    def close(self,msg,approval=None):
        fields(msg,{"op","tasks"},{"export","pages","planned_end"})
        manifest={k:v for k,v in msg.items() if k in {"tasks","pages","planned_end"}}
        manifest.update(schema=1,scratch=[self.reader_dir])
        self.check()
        args=["--since",str(self.start),"--shift-stdin"]
        if "export" in msg:
            need(isinstance(msg["export"],str) and Path(msg["export"]).is_absolute(),"absolute_export_required")
            target,_=self.app.load("onboard",self.root).checked_output(msg["export"],self.r,self.app)
            self.app.load("scratch",self.root).outside_cases(target,self.r)
            args+=["--export",msg["export"]]
        if approval:
            args+=["--revision",str(self.rev),"--review-shift",approval]
        code,report=self.lifecycle("close",args,shift_manifest=manifest,shift_id=self.shift,
                                   effects=self.effects)
        for key in ("backup_sha256","backup_verified","index_verified","export_created","export_sha256","close_receipt"):
            if key in report:
                self.effects[key]=report[key]
        step=report["next_action"]
        need(report.get("revision")==self.rev and report.get("local_ready")
             and "handoff_sha256" in report and not report.get("reading_holds"),
             "review_handoff_or_originals")
        pin=report["handoff_sha256"]
        if not approval:
            need(not code and step=="review_close","check_close")
            return self.authorize("close",msg,pin,dict(state="review_close",handoff=report["handoff"],
                                       handoff_sha256=pin,pending_search_exports=report["pending_search_exports"]))
        need(pin==approval and report.get("backup_verified") and report.get("index_verified")
             and bool(report.get("export_created"))==("export" in msg)
             and ((not code and report["closed"] and step=="closed") or
                  (code==2 and step=="reconcile_export" and not report["closed"]
                   and report["pending_search_exports"])),"check_close")
        self.done=True
        resume=dict(receipt_sha256=report["resume_sha256"],
                    backup_name=Path(report["backup"]).name,backup_sha256=report["backup_sha256"])
        result=dict(self.effects,state=step,closed=report["closed"],code=code,resume=resume,
                    pending_search_exports=report["pending_search_exports"],handoff_sha256=pin)
        result.pop("recheck_export",None)
        return result

    def next(self,msg):
        need(type(msg) is dict)
        op=msg.get("op")
        if self.step==1:
            return self.open(msg)
        self.selector()
        if self.offset:
            need(msg=={"op":"more"},"read_all_changes")
            return self.reports.changes(self)
        if op not in ("inspect_index","verify_reader"):
            self.reader_view=None
            self.saved_events=None
        raw=None
        if self.pending:
            pin,op,msg0,raw=self.pending
            need(msg==dict(op="confirm",plan_sha256=pin),"review_exact_plan")
            msg=msg0
            self.pending=None
        elif op=="index_target":
            return self.reports.index_target(self,msg)
        elif op=="inspect_index":
            return self.reports.inspect_index(self,msg)
        elif op=="verify_reader":
            # The caller has now finished reading the pinned files. Recheck
            # its live scope without reopening the search or reissuing a write.
            need(self.reader_view is not None and not self.prepared and self.start==self.rev and
                 msg==dict(op=op,reader=self.reader,receipt=self.reader_dir["receipt"]),
                 "check_at_resumption")
            self.check()
            self.scratch(msg["receipt"])
            # Data version is unchanged even if the live CSV or an external
            # original changed during decoding. Reconcile both before release.
            retired,observations=self.reader_view
            self.r.verify_documents(self.idle,retired)
            need(self.r.review["scans_unchanged"](observations),"original_changed")
            return dict(state="reader_checked",reader=self.reader,receipt=msg["receipt"])
        if op=="close":
            need(not self.prepared,"finish_prepared_search")
            return self.close(msg,raw)
        need(op==("record" if self.prepared else "prepare"),"check_shift_sequence")
        return self.reports.handle(self,msg,raw)


def run(a,app):
    if a.args not in (["--jsonl"],["--jsonl","--registered"]):
        print(json.dumps(dict(schema=1,network_authorized=False,usage="shift --jsonl",guide="SHIFT.md",
                              python_caller="tools/shift_client.py",index_caller="tools/index_shift.py")))
        return 0 if a.args in (["--help"],["--schema"],["-h"]) else 2
    session=Session(a,app)
    stream=sys.stdin.buffer
    try:
        while not session.done:
            raw=stream.readline(LIMIT+1)
            session.step+=1
            session.effects={}
            try:
                need(raw and raw.endswith(b"\n") and len(raw)<=LIMIT,"interrupted_or_invalid_line")
                def unique(pairs):
                    data=dict(pairs)
                    need(len(data)==len(pairs))
                    return data
                msg=json.loads(raw.decode("utf-8"),object_pairs_hook=unique)
                json.dumps(msg,allow_nan=False,ensure_ascii=False).encode()
                with redirect_stdout(io.StringIO()):
                    result=session.next(msg)
                    session.selector()
            except Exception as exc:
                error="check_shift_inputs_or_integrity"
                if isinstance(exc,Stop) or (hasattr(session,"s") and isinstance(exc,session.s.Refused)):
                    error=str(exc)
                elif hasattr(session,"batch") and isinstance(exc,session.batch.Stop):
                    error=exc.result["error"]
                elif isinstance(exc,session.flow.QuestionScope):
                    error=exc.details["reason"]
                session.effects.pop("close_receipt",None)
                result=dict(session.effects,code=2,state="stopped",error=error)
            code=result.get("code",0)
            result.update(schema=1,code=code,step=session.step,network_authorized=False,
                          kinship_verified=False,coverage_complete=False)
            if session.rev is not None:
                result["revision"]=session.rev
            print(session.r.search_json(result) if hasattr(session,"r") else json.dumps(result),flush=True)
            if code:
                return code
            del result,msg,raw
        return 0
    finally:
        session.shutdown()
