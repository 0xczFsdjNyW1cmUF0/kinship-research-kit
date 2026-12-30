"""A coordinator's handoff is a verified point in time. It never certifies research coverage."""
from collections import Counter
from contextlib import closing, redirect_stdout, ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
from types import SimpleNamespace


def database(db,r,s):
    h=hashlib.sha256()
    for row in db.execute("select id,path,digest,stamp,author,kind,branch from versions order by id"):
        h.update(s.encode(row).encode()+b"\n")
    return h.hexdigest()


def read_tasks(a,r,s):
    if not a.shift_stdin:
        return None
    data=s.stdin(r)
    s.require(type(data) is dict and type(data.get("schema")) is int and data["schema"]==1
              and {"schema","tasks"}<=data.keys()<={"schema","tasks","pages","scratch","planned_end"},
              "invalid_shift_manifest")
    for field in ("tasks","pages","scratch"):
        values=data.get(field,[])
        s.require(type(values) is list and all(type(x) is dict for x in values),"invalid_shift_manifest")
    if "planned_end" in data:
        s.moment(data["planned_end"])
    return data


def tasks(data,r,s,events):
    seen=set()
    used=set()
    rows=[]
    claimed=Counter()
    for item in data.get("tasks",[]):
        required={"id","reader","events","status"}
        s.require(required<=item.keys()<=required|{"claim","question","reason","planned_at"}
                  and (("claim" in item)!=("question" in item)),"invalid_task")
        for field in ("id","reader","claim","question"):
            if field in item:
                r.events["identifier"](item[field],r.UNSAFE_CARD)
        s.require(item["id"] not in seen and item["status"] in
                  ("reported","quota","partial","blocked","assigned","cancelled","interrupted"),"invalid_task")
        seen.add(item["id"])
        if item["status"]!="reported" or "reason" in item:
            r.events["text"](item.get("reason"),r.UNSAFE_CARD)
        if "planned_at" in item:
            s.moment(item["planned_at"])
        claimed.update(r.events["strings"](item["events"],r.UNSAFE_CARD))
    for item in data.get("tasks",[]):
        ids=set(item["events"])
        name="claim" if "claim" in item else "question"
        matched=[]
        for eid in item["events"]:
            record=events.get(eid)
            if (claimed[eid]==1 and record and record.get("receipt") and record.get("binding_current")
                    and record.get(name)==item[name] and record["reader"]==item["reader"]):
                matched.append(eid)
                used.add(eid)
        state="missing" if not ids else "recorded" if ids==set(matched) else "unmatched"
        if any(claimed[eid]>1 for eid in ids):
            state="ambiguous"
        gap=None if state=="recorded" and item["status"]=="reported" else item.get("reason") or state
        rows.append(dict(item,matched=matched,receipt_state=state,gap=gap))
    return rows,sorted(events.keys()-used)


def pages(data,r,s,db,rev):
    out=[]
    seen=set()
    for item in data.get("pages",[]):
        s.require({"term","reader","offset","continuation"}<=item.keys()<=
                  {"term","reader","offset","continuation","path","person","literal","unordered"}
                  and isinstance(item["continuation"],str) and re.fullmatch("[a-f0-9]{64}",item["continuation"])
                  and item["continuation"] not in seen,"invalid_page_reference")
        for key in ("term","reader","path","person"):
            if key in item:
                r.events["text"](item[key],r.UNSAFE_CARD)
        q=r.session_query(s.encode(item),brief=True)
        seen.add(item["continuation"])
        try:
            r.page_cursors(db,q,rev)
            status="pending"
        except ValueError:
            status="restart"
        out.append(dict(item,state=status))
    return out


def scratch_state(data,r,app,s,catalog,check):
    rows=[]
    readers=set()
    for item in data.get("scratch",[]):
        s.require(item.keys()=={"reader","path","receipt"} and item["reader"] not in readers,
                  "check_reader_scratch")
        r.events["identifier"](item["reader"],r.UNSAFE_CARD)
        readers.add(item["reader"])
        a=SimpleNamespace(**item,cleanup=None,inspect=True,snapshot_sha256=[],review_media=True)
        entry,code=app.load("scratch",r.ROOT).operate(a,r,app,check,directory_only=True,catalog=catalog)
        s.require(code==0,"check_reader_scratch")
        media=entry["media"]
        rows.append(dict(reader=a.reader,files=entry["files"],matching_bytes=media["matching_bytes"],
                         unregistered=media["unregistered"],unclassified=entry["files"]-len(media["items"]),
                         inventory_sha256=r.sha(s.encode([a.receipt,media["inventory_sha256"]]).encode()),
                         included_in_backup=False))
    return rows


def event_rows(db,r,proofs,since,stale):
    records={}
    previous=set()
    for key,vid,card,is_current in r.review["cards"](db,history=True):
        if vid<=since:
            previous.update(x["id"] for x in card.get("searches",[]))
    for key,vid,e in r.review["events"](db):
        if vid<=since:
            continue
        proof=proofs.get(key,{})
        binding=proof.get("binding") or {}
        current=bool(binding and binding["key"] not in stale and r.head(db,binding["key"])==(binding["version"],binding["sha256"]))
        stamp,=db.execute("select stamp from versions where id=?",(vid,)).fetchone()
        records[e["id"]]=dict(id=e["id"],card=key,version=vid,corrected=e["id"] in previous,
            claim=binding.get("claim"),question=binding.get("question"),people=e["people"],link=e["link"],
            reader=binding.get("reader") or e["operator"],operator=e["operator"],shift=e["shift"],
            binding_current=current,receipt=proof.get("receipt"),receipt_version=proof.get("version"),
            stored_at=stamp,occurred_at=e.get("timestamp"),resource=e["resource"],locator=e["locator"],
            coverage=e["coverage"],result=e["result"],reviewed=e["reviewed"],gaps=e.get("gaps",[]),
            method=e.get("method"),repeat_reason=e.get("repeat_reason"))
    return records


def final_store(r,s,workspace,rev,dbpin,retired):
    # The catalog deliberately omits WORKLOG, registers and retired files.
    # Check those against the active heads after slow, independent I/O.
    s.require(r.workspace_id()==workspace,"workspace_changed")
    with closing(r.connect(r.DB)) as db:
        initial=r.session_stamp(db)
        db.execute("begin")
        r.check_pending_repair(db)
        s.require(r.revision(db)==rev and database(db,r,s)==dbpin,"revision_changed")
        r.verify_documents(db,retired)
        db.check_paths()
        db.rollback()
        s.require(r.session_stamp(db)==initial,"revision_changed")


def backup_matches(r,app,name,expected,*,hold=None):
    """Check a standalone restore input. Keep its identity pinned across the last live checks."""
    scratch=app.load("scratch",r.ROOT)
    try:
        if not re.fullmatch(r"snapshot-[0-9T+.-]+\.sqlite",name):
            return False
        with ExitStack() as stack:
            folder=stack.enter_context(scratch.pinned(r.ARCH,r.ARCH.lstat(),r.boundary["windows"]))
            sidecars={name.casefold()+ext for ext in ("-wal","-shm","-journal")}
            def standalone():
                if any(n.casefold() in sidecars for n in os.listdir(folder)):
                    raise ValueError("standalone snapshot required")
            standalone()
            stack.callback(standalone)
            info=scratch.child(folder,name)
            if info.st_dev!=r.ROOT.lstat().st_dev:
                return False
            stream=stack.enter_context(scratch.checked_file(r,folder,name,info))
            if hashlib.file_digest(stream,"sha256").hexdigest()!=expected:
                return False
            if hold is not None:
                hold.enter_context(stack.pop_all())
        return True
    except (OSError,ValueError):
        return False


def collect(a,r,app,check,policy,*,expected=None,guards=None):
    s=guards or app.load("shift",r.ROOT)
    data=read_tasks(a,r,s) or {}
    intake=app.load("intake",r.ROOT)
    recovery=app.load("search_recovery",r.ROOT)
    workspace=r.workspace_id()
    with closing(r.connect(r.DB)) as db:
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            _,retired=r.verify_snapshot(db,True)
        r.check_pending_repair(db)
        rev=r.revision(db)
        s.require(expected is None or rev==expected,"revision_changed")
        s.require(0<=a.since<=rev,"invalid_shift_base")
        dbpin=database(db,r,s)
        files=r.case_format["stored"](db)
        pending=None
        if r.case_format["REQUIRED"].issubset(files):
            _,pending,_=app.load("search_once",r.ROOT).project(db,r,files)
        sources=recovery.bindings(db,r)
        reg=r.review["registers"](db,r.boundary,r.REGISTERS)
        summary=r.review["summary"](db,a.since,set(r.review["persons"](reg)))
        page_rows=pages(data,r,s,db,rev)
        deadline=s.moment(data["planned_end"]) if "planned_end" in data else None
        delta=list(db.execute("select path,id,stamp,kind from versions where id>? order by id",(a.since,)))
        cards={p for p,_,_,kind in delta if kind!="markdown" and not p.startswith("@krk-")}
        late=sum(s.moment(row[2])>deadline for row in delta) if deadline else None
        notes=Counter()
        journal=0
        for row,_ in recovery.sources(SimpleNamespace(r=r,db=db,retired=retired),s,a.since):
            notes[row["state"]]+=1
            if row["kind"]=="journal" and row["state"] in ("ready_for_review","needs_review"):
                journal+=1
        flags=list(r.review["scan_rows"](db))
        originals=[x for x in r.review["reading_groups"](db) if not x["task"]]
        readings=app.load("material_reading",r.ROOT).queue(db,r,app,retired=retired)
        queue=dict(missing_originals=len(originals),
                   pending_readings=sum(x["status"] in ("pending","unclear","stale") for x in flags),
                   material_readings=dict(Counter(x["status"] for x in readings)))
        assignments=[]
        questions=[]
        research=app.load("research_questions",r.ROOT)
        stale=set()
        checkpoints=[]
        for key,vid,card,_ in r.review["cards"](db):
            if key.startswith("@krk-dispatch-") and (vid>a.since or card["status"]=="reserved"):
                owner,=db.execute("select author from versions where id=?",(vid,)).fetchone()
                result=card["summary"].rsplit(" ",1)[0] if card["status"]=="reported" else None
                assignments.append(dict(key=key,version=vid,status=card["status"],reader=owner,
                                        receipt=sources.get(result,{}).get("receipt")))
            if key.startswith("@"+research.PREFIX):
                state=research.state(r,reg,*research.decode(r,key,card))
                if state=="stale":
                    stale.add(key)
                if state!="linked":
                    questions.append(dict(key=key,version=vid,status=state))
            if key.startswith("@krk-shift-gwar-") and card["status"]=="partial":
                meta=json.loads(card["summary"])
                checkpoints.append(dict(key=key,version=vid,reader=meta["reader"],
                                        next_offset=meta["next_offset"],total=meta["total"],verified_now=False))
        events=event_rows(db,r,sources,a.since,stale)
        jobs,unassigned=tasks(data,r,s,events)
        catalog=intake.catalog(r,app)
        scope=r.sha(s.encode(catalog).encode())
        extensions=app.load("dispatch",r.ROOT).MEDIA
        registered={k:h for *_,row in reg.get("artifacts",[]) for k,h in intake.artifact_pins(r,row) if k and h}
        loose=sum(Path(k).suffix.casefold() in extensions and registered.get(k)!=h for k,h in catalog["documents"].items())
        scratch=scratch_state(data,r,app,s,catalog,check)
        r.verify_documents(db,retired)
        db.check_paths()
    def current_store():
        s.require(r.workspace_id()==workspace,"workspace_changed")
        with closing(r.connect(r.DB)) as latest:
            latest.execute("begin")
            r.check_pending_repair(latest)
            s.require(r.revision(latest)==rev and database(latest,r,s)==dbpin,"revision_changed")
            latest.check_paths()
    def stable():
        check()
        current_store()
        s.require(intake.catalog(r,app)==catalog,"inventory_changed")
        s.require(scratch_state(data,r,app,s,catalog,check)==scratch,"reader_files_changed")
        check()
        final_store(r,s,workspace,rev,dbpin,retired)
    stable()
    result=dict(schema=1,since=a.since,revision=rev,unique_cards=len(cards),versions=len(delta),
                current_research_cards=summary["research_cards"],late_versions=late,
                planned_end=data.get("planned_end"),elapsed_time_inferred=False,
                tasks_supplied=bool(data),tasks=jobs,assignments=assignments,pages=page_rows,
                unlinked_questions=questions,checkpoints=checkpoints,events=list(events.values()),
                unassigned_events=unassigned,unlinked_events=sum(not x["binding_current"] for x in events.values()),
                verified_ranges=summary["verified_ranges"],event_corrections=sum(x["corrected"] for x in events.values()),
                journal_only=journal,notes=dict(notes),queues=queue,scratch=scratch,unregistered_media=loose,
                pending_search_exports=pending,external_files_included=False,complete=False,coverage_complete=False,
                task_gaps=sum(bool(x["gap"]) for x in jobs),catalog_sha256=scope,store_sha256=dbpin)
    digest=r.sha(s.encode(["handoff-v1",workspace,policy,result]).encode())
    return result,digest,stable


def publish(a,r,app,report,path,summary,pin,stable):
    s=app.load("shift",r.ROOT)
    with ExitStack() as hold:
        report["backup_verified"]=backup_matches(r,app,path.name,report["backup_sha256"],hold=hold)
        s.require(report["backup_verified"],"check_close_backup")
        index=app.load("onboard_check",r.ROOT).index_status(r,app)
        s.require(index["verified"],"index_changed")
        with closing(r.connect(r.DB)) as db:
            db.execute("begin")
            s.require(r.revision(db)==report["revision"],"revision_changed")
            stamp=database(db,r,s)
            db.check_paths()
        item=dict(schema=1,workspace=r.workspace_id(),policy=a.shift_policy,revision=report["revision"],
                  store_sha256=stamp,verified_at=r.now(),index=index,closed=report["closed"],
                  backup=dict(file=path.name,sha256=report["backup_sha256"],external_files=False),
                  external_files_included=False,research_complete=False,handoff=summary,handoff_sha256=pin)
        raw=s.encode(item).encode()
        receipt=r.sha(raw)
        stable()
        r.boundary["write_child"](r.ARCH,r.ARCH.lstat(),"shift-"+receipt+".json",raw)
        stable()
    report.update(close_receipt=receipt,research_complete=False,
                  check_close_argv=["project","handoff","--closed-with",receipt,"--json"])


def read_receipt(a,r,app,check,policy,report,s):
    pin=a.closed_with
    s.require(re.fullmatch("[a-f0-9]{64}",pin) and a.since is None and not a.shift_stdin,"check_close_receipt")
    path=r.ARCH/("shift-"+pin+".json")
    raw=r.boundary["read_private"](path)
    s.require(r.sha(raw)==pin,"check_close_receipt")
    item=json.loads(raw,object_pairs_hook=r.unique_object)
    s.require(item["schema"]==1 and item["workspace"]==r.workspace_id(),"wrong_close_scope")
    summary=item["handoff"]
    s.require(item["closed"] is True and summary["revision"]==item["revision"]
              and summary["store_sha256"]==item["store_sha256"]
              and item["handoff_sha256"]==r.sha(s.encode(
                  ["handoff-v1",item["workspace"],item["policy"],summary]).encode()),"check_close_receipt")
    backup=item["backup"]
    with closing(r.connect(r.DB)) as db:
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            _,retired=r.verify_snapshot(db,True)
        rev=r.revision(db)
        current=item["revision"]==rev and item["policy"]==policy and item["store_sha256"]==database(db,r,s)
        db.check_paths()
    with ExitStack() as hold:
        s.require(backup_matches(r,app,backup["file"],backup["sha256"],hold=hold),"check_close_backup")
        if current:
            catalog=app.load("intake",r.ROOT).catalog(r,app)
            current=r.sha(s.encode(catalog).encode())==summary["catalog_sha256"]
        index=app.load("onboard_check",r.ROOT).index_status(r,app)
        check()
        current=bool(current and index["verified"] and index==item["index"])
        if current:
            final_store(r,s,item["workspace"],rev,item["store_sha256"],retired)
    report.update(historical_close=True,closed_revision=item["revision"],revision=rev,
                  backup_verified=True,index_verified=index["verified"],current=current,
                  closed=bool(current and item["closed"]),research_complete=False,external_materials_included=False)
    if not current:
        report["error"]="stale_close"
        return "review_delta_and_open_tasks",2
    report.update(handoff=summary,handoff_sha256=item["handoff_sha256"],scratch_rechecked=False)
    return "review_open_tasks",0


def run(a,r,app,check,policy,report,finish):
    s=app.load("shift",r.ROOT)
    try:
        if a.closed_with is not None:
            step,code=read_receipt(a,r,app,check,policy,report,s)
        else:
            s.require(a.since is not None,"specify_shift_base")
            details,pin,_=collect(a,r,app,check,policy,guards=s)
            report.update(handoff=details,handoff_sha256=pin,revision=details["revision"],
                          local_ready=True,research_complete=False,closed=False)
            step,code="review_handoff_then_close",0
    except (ValueError,OSError,sqlite3.Error,RecursionError,KeyError,TypeError) as exc:
        report.pop("handoff",None)
        report.update(error=str(exc) if isinstance(exc,s.Refused) else "review_shift_inputs",current=False)
        return finish("review_shift_inputs",2)
    return finish(step,code)
