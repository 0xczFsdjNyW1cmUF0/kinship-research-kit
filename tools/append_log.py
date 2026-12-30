"""Reviewed journal appends and one-way transfer of private Markdown reports."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
import re
import secrets
import sys


LOG="WORKLOG.md"
LIMIT=16*1024**2
HASH=r"[a-f0-9]{64}"


def identity(info):
    return [info.st_dev,info.st_ino]


def sync(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def snapshot(r,s,record):
    name=record["file"]
    s.require(re.fullmatch(r"snapshot-[0-9T+.-]+\.sqlite",name),"check_journal_backup")
    path=r.ARCH/name
    before=path.lstat()
    r.boundary["restricted"](before)
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as stream:
        s.require(os.path.samestat(before,os.fstat(stream.fileno()))
                  and hashlib.file_digest(stream,"sha256").hexdigest()==record["sha256"]
                  and os.path.samestat(before,path.lstat()),"check_journal_backup")


def prepare(v,s):
    r,a,db=v.r,v.a,v.db
    stamp=v.app.load("scratch",r.ROOT).stamp
    origin=None
    if a.report:
        s.require(a.scratch and a.reader and a.receipt and a.report[0].endswith(".md"),"check_private_report")
        src=s.Scratch(v)
        raw,pin=src.read(*a.report,limit=LIMIT)
        target="report-"+r.sha(raw)+".md"
        origin=[a.reader,a.receipt,a.report,list(pin)]
    else:
        s.require(not (a.scratch or a.reader or a.receipt),"check_private_report")
        target=LOG
        raw=sys.stdin.buffer.read(LIMIT+1)
    s.require(0<len(raw)<=LIMIT and b"\0" not in raw,"invalid_journal_size_or_encoding")
    note=raw.decode("utf-8-sig")
    s.require(note.strip() and not r.UNSAFE_CREDENTIAL.search(note) and not note.startswith("#!"),
              "review_journal_content")
    if target==LOG:
        s.require(not raw.startswith(b"\xef\xbb\xbf"),"append_utf8_without_bom")
    current=r.head(db,target)
    before=b""
    previous=None
    if current:
        previous=list(stamp((r.ROOT/target).lstat()))
        before=r.read(target,exact=True)
        s.require(current[1]==r.sha(before) and target not in v.retired,"review_journal_drift")
        if target!=LOG:
            s.require(raw==before and not a.apply,"report_conflict")
            v.report.update(state="already_imported",key=target,after_sha256=current[1])
            return None
    else:
        s.require(target!=LOG and not os.path.lexists(r.ROOT/target),"missing_or_unreviewed_target")
    data=before+(b"\n" if before and not before.endswith((b"\n",b"\r")) else b"")+raw
    record=dict(schema=1,workspace=v.workspace,policy=a.policy,revision=v.rev,author=a.author,
                key=target,previous=previous,before=current[1] if current else None,
                version=current[0] if current else 0,after=r.sha(data),origin=origin)
    v.report.update(state="review",key=target,prior_version=record["version"],before_sha256=record["before"],
                    after_sha256=record["after"],added_bytes=len(data)-len(before),added_lines=len(note.splitlines()),
                    preview=note[:400] if not a.brief else None,clipped=a.brief or len(note)>400)
    return record,data


def pending(v,s,pin):
    r=v.r
    s.require(re.fullmatch(HASH,pin),"invalid_journal_receipt")
    active=r.ARCH/("append-pending-"+pin+".json")
    done=r.ARCH/("append-done-"+pin+".json")
    return active,done,".krk-append-"+pin+"-"


def matches(r,key,pin,digest):
    info=(r.ROOT/key).lstat()
    return (identity(info)==pin and r.sha(r.read(key,exact=True))==digest
            and identity((r.ROOT/key).lstat())==pin)


def finish(v,s,journal,pin):
    r,db,a=v.r,v.db,v.a
    active,done,prefix=pending(v,s,pin)
    stage=journal["stage"]
    s.require(re.fullmatch(re.escape(prefix)+r"[a-f0-9]{32}\.pending",stage),"invalid_journal_stage")
    plan=journal["plan"]
    key=plan["key"]
    s.require(plan["schema"]==1 and plan["workspace"]==v.workspace and plan["policy"]==a.policy
              and plan["author"]==a.author and key in (LOG,"report-"+plan["after"]+".md")
              and re.fullmatch(HASH,plan["after"]) and r.eligible(key) and key not in v.retired,
              "check_journal_scope")
    def check_file():
        s.require(matches(r,key,journal["new"],plan["after"]),"journal_target_changed")
    def check_log():
        s.require(r.boundary["read_private"](active,limit=65536)==s.encode(journal).encode(),
                  "journal_receipt_changed")
    rev=plan["revision"]
    ack=db.execute("select digest,author,path from versions where id=?",(rev+1,)).fetchone()
    committed=ack==(plan["after"],plan["author"],key)
    if os.path.lexists(done):
        s.require(not a.cancel and committed and not os.path.lexists(active),"uncommitted_journal")
        v.report.update(state="already_committed",committed_revision=rev+1,
                        current=r.head(db,key)[0]==rev+1)
        return "use_previous_receipt"
    check_log()
    snapshot(r,s,journal["backup"])
    v.report.update(operation_sha256=pin,recovery_required=True)
    if a.cancel:
        # Only the unpublished, byte-verified stage can be cancelled. A file
        # already exchanged with the original must go through resume.
        db.rollback()
        with db:
            db.execute("begin immediate")
            s.require(not committed and r.revision(db)==rev and matches(r,stage,journal["new"],plan["after"])
                      and (not os.path.lexists(r.ROOT/key) or identity((r.ROOT/key).lstat())!=journal["new"]),
                      "cannot_cancel_published_append")
            check_log()
            v.check()
            db.check_paths()
            s.require(v.workspace==r.workspace_id(),"workspace_changed")
            # Leave any other writer's live document exactly where it is.
            r.case_format["publish"](active,r.ARCH/("append-cancelled-"+pin+"-"+secrets.token_hex(8)+".json"),
                                     parent=r.ARCH.lstat(),expected=active.lstat())
            sync(r.ARCH)
            if matches(r,stage,journal["new"],plan["after"]):
                os.unlink(r.ROOT/stage)
                sync(r.ROOT)
        v.report.update(state="cancelled_before_publication",recovery_required=False,cancelled=True)
        return "review_store_drift"
    if not committed:
        s.require(v.rev==rev,"revision_changed")
        db.rollback()
        with db:
            db.execute("begin immediate")
            retired=r.validate_state(db,writing=True)
            s.require(r.revision(db)==rev and v.retired==retired and not r.ARCH.joinpath(
                      "append-done-"+pin+".json").exists(),"revision_changed")
            expected=(plan["version"],plan["before"]) if plan["version"] else None
            s.require(r.head(db,key)==expected,"journal_target_changed")
            r.check_document_paths(db,[key])
            v.check()
            db.check_paths()
            s.require(v.workspace==r.workspace_id(),"workspace_changed")
            for validate in v.extra:
                validate()
            if os.path.lexists(r.ROOT/stage) and identity((r.ROOT/stage).lstat())==journal["new"]:
                if a.resume and plan["origin"]:
                    s.require(a.scratch,"original_report_scratch_required")
                    a.reader,a.receipt,a.report,source_stamp=plan["origin"]
                    _,observed=s.Scratch(v).read(*a.report,limit=LIMIT)
                    s.require(list(observed)==source_stamp,"original_report_changed")
                r.verify_documents(db,retired)
                s.require(matches(r,stage,journal["new"],plan["after"]),"journal_stage_changed")
                check_log()
                if key==LOG:
                    stamp=v.app.load("scratch",r.ROOT).stamp
                    fd=os.open(r.ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                    try:
                        s.require(os.path.samestat(os.fstat(fd),r.ROOT.lstat()) and
                                  list(stamp(os.stat(key,dir_fd=fd,follow_symlinks=False)))==plan["previous"]
                                  and matches(r,key,plan["previous"][:2],plan["before"]),"journal_target_changed")
                        swap=v.app.load("agent_link",r.ROOT).exchange
                        swap(fd,stage,key)
                        try:
                            check_file()
                            s.require(matches(r,stage,plan["previous"][:2],plan["before"]),"check_displaced_journal")
                        except (OSError,ValueError):
                            if matches(r,key,journal["new"],plan["after"]):
                                swap(fd,stage,key)
                                os.fsync(fd)
                            raise
                    finally:
                        os.close(fd)
                else:
                    r.case_format["publish"](r.ROOT/stage,r.ROOT/key,parent=r.ROOT.lstat(),
                                             expected=(r.ROOT/stage).lstat())
                sync(r.ROOT)
            check_file()
            if key==LOG:
                s.require(matches(r,stage,plan["previous"][:2],plan["before"]),"check_displaced_journal")
            data=r.read(key,exact=True)
            s.require(r.sha(data)==plan["after"],"journal_target_changed")
            if expected:
                original=db.execute("select body from versions where id=?",(expected[0],)).fetchone()[0]
                s.require(data.startswith(original) and len(data)>len(original),"journal_prefix_changed")
            s.require(r.add(db,key,data,a.author)==rev+1,"revision_changed")
            r.check_fts(db,writing=True,verify_digests=True)
            r.verify_documents(db,retired)
            for validate in v.extra:
                validate()
            v.check()
            db.check_paths()
            check_file()
            check_log()
        v.report.update(written=True,revision=rev+1)
    else:
        s.require(v.rev==rev+1,"revision_changed")
        v.guard()
    check_file()
    check_log()
    if key==LOG and os.path.lexists(r.ROOT/stage):
        # The displaced bytes remain in both the primary history and the verified backup.
        s.require(matches(r,stage,plan["previous"][:2],plan["before"]),"check_displaced_journal")
        os.unlink(r.ROOT/stage)
        sync(r.ROOT)
    r.case_format["publish"](active,done,parent=r.ARCH.lstat(),expected=active.lstat())
    sync(r.ARCH)
    v.report.update(key=key,operation_sha256=pin,after_sha256=plan["after"],committed_revision=rev+1,
                    recovery_required=False,state="already_committed" if committed else "appended",
                    backup=journal["backup"],index_refreshed=False)
    return "refresh_index_at_close"


def process(v,s):
    r,db,a=v.r,v.db,v.a
    s.require(sys.platform in ("darwin","linux"),"atomic_append_unavailable")
    r.check_author(a.author)
    if a.resume or a.cancel:
        s.require(not any((a.report,a.reader,a.receipt,a.apply)),"check_resume_arguments")
        pin=a.resume or a.cancel
        active,done,_=pending(v,s,pin)
        raw=r.boundary["read_private"](done if os.path.lexists(done) else active,limit=65536)
        journal=json.loads(raw,object_pairs_hook=r.unique_object)
        s.require(r.sha(s.encode(journal["plan"]).encode())==pin,"invalid_journal_receipt")
        return finish(v,s,journal,pin)
    r.check_pending_repair(db)
    prepared=prepare(v,s)
    if prepared is None:
        return "use_existing_report"
    plan,data=prepared
    pin=r.sha(s.encode(plan).encode())
    v.guard()
    if a.apply is None:
        v.report.update(plan_sha256=pin,confirm_argv=["--revision",str(v.rev),"--apply",pin])
        return "review_journal_append"
    s.require(a.apply==pin,"review_changed_journal_or_report")
    active,done,prefix=pending(v,s,pin)
    nonce=secrets.token_hex(16)
    stage=prefix+nonce+".pending"
    db.rollback()
    with redirect_stdout(io.StringIO()):
        r.private(r.ARCH)
        path,checksum=r.backup(db)
    backup=dict(file=path.name,sha256=checksum,verified=True,external_files=False)
    v.report["backup"]=backup
    db.execute("begin immediate")
    try:
        r.check_pending_repair(db)
        s.require(r.revision(db)==v.rev,"revision_changed")
        v.guard(writing=True)
        created=r.boundary["write_child"](r.ROOT,r.ROOT.lstat(),stage,data)
        sync(r.ROOT)
        journal=dict(plan=plan,new=identity(created),backup=backup,stage=stage)
        tmp=r.ARCH/(prefix+nonce+".preparing")
        try:
            temp_info=r.boundary["write_child"](r.ARCH,r.ARCH.lstat(),tmp.name,s.encode(journal).encode())
            r.case_format["publish"](tmp,active,parent=r.ARCH.lstat(),expected=temp_info)
        except (ValueError,OSError):
            if not os.path.lexists(active) and matches(r,stage,journal["new"],plan["after"]):
                os.unlink(r.ROOT/stage)
                sync(r.ROOT)
            raise
        v.report.update(operation_sha256=pin,recovery_required=True)
        sync(r.ARCH)
    finally:
        db.rollback()
    return finish(v,s,journal,pin)
