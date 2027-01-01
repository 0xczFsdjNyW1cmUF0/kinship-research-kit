"""Shared guards for offline shift operations using the existing version store."""
from contextlib import closing, redirect_stdout, ExitStack
import datetime
import io
import json
import os
import sqlite3
import sys
from types import SimpleNamespace


class Refused(ValueError):
    pass


def require(ok,reason="invalid_shift_input"):
    if not ok:
        raise Refused(reason)


def moment(value):
    require(isinstance(value,str) and "T" in value,"invalid_event_time")
    try:
        dt=datetime.datetime.fromisoformat(value)
        require(dt.utcoffset() is not None,"invalid_event_time")
        return dt.astimezone(datetime.timezone.utc)
    except (ValueError,OverflowError):
        raise Refused("invalid_event_time") from None


def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)


def stdin(r,limit=4*1024*1024):
    data=sys.stdin.buffer.read(limit+1)
    require(0<len(data)<=limit,"check_shift_input_size")
    try:
        obj=json.loads(data.decode("utf-8-sig"),object_pairs_hook=r.unique_object)
        encode(obj).encode()
        return obj
    except (ValueError,RecursionError):
        raise Refused("check_shift_json") from None


def control(name,base,body,state,step):
    return dict(id=name,base=base,kind="handoff",branch="shift",status=state,
                summary=json.dumps(body,sort_keys=True,ensure_ascii=False,allow_nan=False),source="Local shift record",next=step)


def current(db,r,key):
    info=r.head(db,"@"+key)
    if not info:
        return 0,None
    row,=db.execute("select body from versions where id=?",(info[0],)).fetchone()
    require(r.sha(row)==info[1],"damaged_shift_record")
    data=json.loads(row,object_pairs_hook=r.unique_object)
    require(data["id"]==key and data["kind"]=="handoff","invalid_shift_record")
    return info[0],json.loads(data["summary"],object_pairs_hook=r.unique_object)


class Scratch:
    """A private, reader-bound scratch. Never follow a source link or replace an output."""
    def __init__(self,v):
        self.v=v
        a,r,app=v.a,v.r,v.app
        self.module=app.load("scratch",r.ROOT)
        self.args=SimpleNamespace(path=a.scratch,reader=a.reader,receipt=a.receipt,cleanup=None,
                                  inspect=True,snapshot_sha256=[])
        self.path=app.load("materials",r.ROOT).external(a.scratch,r,app)
        self.folder=self.path.lstat()
        self.verify()
        v.extra.append(self.verify)

    def verify(self):
        value,code=self.module.operate(self.args,self.v.r,self.v.app,self.v.check,directory_only=True)
        require(not code and value["state"]=="inspected" and "discard_sha256" in value
                and value["discard_sha256"] is None and os.path.samestat(self.path.lstat(),self.folder),
                "check_scratch_receipt")

    def read(self,name,digest,*,limit=128*1024*1024):
        import re
        require(isinstance(name,str) and re.fullmatch(r"[\w-][\w .-]{0,148}[\w-]",name)
                and isinstance(digest,str) and re.fullmatch("[a-f0-9]{64}",digest),"invalid_scratch_input")
        r=self.v.r
        def get(previous=None):
            with self.module.pinned(self.path,self.folder,r.boundary["windows"]) as folder:
                info=self.module.child(folder,name)
                import stat
                require(stat.S_ISREG(info.st_mode) and info.st_nlink==1
                        and info.st_dev==self.folder.st_dev,"unsafe_scratch_input")
                require(info.st_size<=limit,"split_saved_queries" if hasattr(self.v,"remaining_index_bytes")
                        else "unsafe_scratch_input")
                stamp=self.module.stamp(info)
                require(not previous or previous==stamp,"scratch_input_changed")
                with self.module.checked_file(r,folder,name,info) as stream:
                    data=stream.read(limit+1)
                require(len(data)==info.st_size and r.sha(data)==digest,"scratch_input_changed")
                return data,stamp
        raw,pin=get()
        self.v.extra.append(lambda: get(pin))
        def unchanged():
            with self.module.pinned(self.path,self.folder,r.boundary["windows"]) as folder:
                require(self.module.stamp(self.module.child(folder,name))==pin,"scratch_input_changed")
        getattr(self.v,"end_checks",self.v.extra).append(unchanged)
        return raw,pin


class Visit:
    """One verified read view. All writes still use a guarded immediate transaction."""
    def __init__(self,a,r,app,check,report,db,*,precheck=None):
        self.a,self.r,self.app,self.check,self.report,self.db=a,r,app,check,report,db
        self.workspace=r.workspace_id()
        db.execute("begin")
        if precheck:
            precheck(db)
        with redirect_stdout(io.StringIO()):
            self.files,self.retired=r.verify_snapshot(db,not (getattr(a,"resume",None) or getattr(a,"cancel",None)))
        self.rev=r.revision(db)
        report.update(revision=self.rev,written=False)
        require(a.revision is None or a.revision==self.rev,"revision_changed")
        require(a.apply is None or a.revision is not None,"revision_required")
        self.extra=[]
        self.end_checks=[]
        self.scans=[]

    def guard(self,*,writing=False):
        self.check()
        self.db.check_paths()
        require(self.workspace==self.r.workspace_id(),"workspace_changed")
        for validate in self.extra:
            validate()
        self.check()
        # The evidence inventory deliberately excludes the registers and
        # work log. Reconcile the live versions after that independent pass.
        self.r.verify_documents(self.db,self.retired)
        # Scans recovered outside the catalog and reader files can change
        # while the catalog, compatibility and source bytes are being checked.
        require(self.r.review["scans_unchanged"](self.scans),"original_changed")
        for validate in self.end_checks:
            validate()
        if not writing:
            with closing(self.r.connect(self.r.DB)) as latest:
                require(self.r.revision(latest)==self.rev,"revision_changed")
        self.db.check_paths()

    def plan(self,details):
        digest=self.r.sha(encode(["shift-v1",self.workspace,self.rev,self.report["compatibility"],
                                  self.a.author,self.a.policy,details]).encode())
        self.guard()
        if self.a.apply is not None:
            require(self.a.apply==digest,"stale_shift_plan")
        self.report["plan_sha256"]=digest
        return self.a.apply is not None

    def write(self,cards,*,search=False,exchange=None,controls=()):
        require(self.a.author and self.a.revision is not None and cards,"review_author_and_revision")
        def apply(db,check=None):
            with redirect_stdout(io.StringIO()):
                self.r.write_cards(db,self.a.author,cards,self.rev,check,shift=not search,search_once=search,controls=controls)
        with closing(sqlite3.connect(":memory:")) as preview:
            preview.execute("pragma trusted_schema=off")
            preview.execute("pragma foreign_keys=on")
            preview.execute("pragma temp_store=memory")
            self.db.backup(preview)
            apply(preview)
            export=exchange(preview) if exchange else None
        self.report["expected_revision"]=self.rev+len(cards)+len(controls)
        details=[cards,export]
        if controls:
            details.append(controls)
        if not self.plan(details):
            return "review_shift_plan_then_apply"
        self.db.rollback()
        with redirect_stdout(io.StringIO()):
            self.r.private(self.r.ARCH)
            backup,checksum=self.r.backup(self.db)
        snapshot=self.report["backup"]=dict(file=backup.name,sha256=checksum,verified=False,external_files=False)
        matches=self.app.load("shift_handoff",self.r.ROOT).backup_matches
        with ExitStack() as hold:
            def final():
                # Keep the actual standalone snapshot pinned across all live
                # checks and the commit. Hash it before the last source pass.
                checks=[]
                require(backup==self.r.ARCH/backup.name and
                        matches(self.r,self.app,backup.name,checksum,hold=hold,checks=checks),
                        "check_shift_backup")
                if exchange:
                    require(exchange(self.db)==export,"exchange_changed")
                self.guard(writing=True)
                for verify in checks:
                    verify()
            apply(self.db,final)
            self.report.update(written=True,revision=self.report["expected_revision"],delta_since=self.rev)
        snapshot["verified"]=True
        return "verify_live_and_review_delta"


def run(action,a,r,app,check,report,finish,policy):
    a.policy=policy
    root=r.ROOT.lstat()
    try:
        with closing(r.connect(r.DB,a.apply is not None or bool(getattr(a,"resume",None) or getattr(a,"cancel",None)))) as db, r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
            require(os.path.samestat(root,r.ROOT.lstat()),"workspace_changed")
            visit=Visit(a,r,app,check,report,db)
            module=app.load({"checkpoint":"checkpoints","recover":"search_recovery","readings":"readings","append":"append_log"}[action],r.ROOT)
            step=module.process(visit,SimpleNamespace(**globals()))
            if not report["written"] and not report.get("cancelled"):
                visit.guard()
            if "copy" in report:
                report.update(copy_verified=True)
                report.pop("unverified_copy",None)
            report["local_ready"]=True
    except (ValueError,OSError,sqlite3.Error,RecursionError,KeyError,TypeError) as exc:
        error=str(exc) if isinstance(exc,Refused) else "check_shift_inputs"
        if str(exc)=="revision_conflict":
            error="revision_changed"
        # A failed last guard invalidates the entire private page. Only disclose
        # fixed diagnostics and side effects which actually took place.
        for field in list(report):
            if field not in {"schema","ready","local_ready","network_authorized","kinship_verified",
                             "coverage_complete","written","backup","revision","copy_created","copy_verified",
                             "unverified_copy","operation_sha256","recovery_required"}:
                del report[field]
        report.update(error=error,ready=False,local_ready=False)
        if action=="append":
            if report.get("recovery_required"):
                return finish("review_interrupted_append_then_resume",2)
            if error=="revision_changed" and a.revision is not None:
                report["review_argv"]=["store","delta",str(a.revision),"--json"]
            else:
                report["review_argv"]=["store","drift","--json"]
            return finish("reconcile_with_current_writer",2)
        if report.get("copy_created") or error=="review_existing_extension":
            return finish("inspect_existing_extension_without_apply",2)
        return finish("review_current_revision" if error=="revision_changed" else "inspect_inputs_privately",2)
    return finish(step,0)
