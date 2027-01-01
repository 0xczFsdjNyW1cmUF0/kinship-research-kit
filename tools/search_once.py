"""One checked search and a version-bound receipt for offline CSV exchange."""
import argparse
from contextlib import closing, redirect_stdout
import csv
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile


LOG = "search-log.csv"
PREFIX = "krk-search-receipt-"


def require(ok, code="invalid_search_receipt"):
    if not ok:
        raise ValueError(code)


def event_scope(event):
    return {k:event[k] for k in ("filters","fonds","inventory","locator","period","variants",
            "range","reviewed","coverage","resource_version","repeat_reason","method","gaps","sampling_step") if k in event}


def csv_outcome(event,meta):
    """Keep the original event, declare only a necessary exchange spelling in new receipts."""
    if event["result"]=="not_found" and not meta.get("blocker") and (
            "followups" not in meta or meta.get("artifact_ids")):
        return "not-found"
    if event["result"]=="unread":
        return "blocked" if meta.get("blocker") else "partial"


def row_for(r, card, meta, *, historical=False, legacy=False):
    fields = {"research_goal","language_locale","artifact_ids","blocker"}
    require(isinstance(meta,dict) and set(meta) in (fields,fields|{"followups"}))
    require(card.get("schema")==2 and card["base"]==0 and len(card["searches"])==1
            and not card["id"].startswith(PREFIX) and r.review["active"](card))
    event, = card["searches"]
    require("timestamp" in event, "search_timestamp_required")
    for field in ("research_goal","language_locale","blocker"):
        if field!="blocker" or meta[field]!="":
            r.events["text"](meta[field],r.UNSAFE_CARD)
    require(event["result"]!="blocked" or meta["blocker"], "blocker_required")
    # Keep old receipts exportable verbatim. Never accept a new contradictory pair.
    require(historical or not r.review["inconsistent_blocker"](event,meta),"inconsistent_blocker")
    artifacts = meta["artifact_ids"]
    r.events["strings"](artifacts,r.UNSAFE_CARD)
    for item in artifacts:
        r.events["identifier"](item,r.UNSAFE_CARD)
    require(event["result"]!="found" or artifacts, "artifact_required")
    people = event["people"] if event["link"]=="confirmed" else []
    scope = event_scope(event)
    status = event["result"]
    if "followups" in meta:
        # Bind the reviewed upstream question to this exact event. A marker
        # records an attempt only. It never gives page credit or changes a card.
        markers = meta["followups"]
        require(len(people)==1 and isinstance(markers,list) and markers
                and all(isinstance(m,str) and re.fullmatch("followup=[0-9a-f]{20}",m) for m in markers)
                and len(set(markers))==len(markers),"invalid_followup_scope")
        scope["followups"] = markers
        if status=="not_found" and not artifacts and not meta["blocker"]:
            require(event["coverage"]=="complete","invalid_followup_scope")
            status = "not-found"
    if not legacy:
        status=csv_outcome(event,meta) or status
        if event["result"]=="unread":
            scope["reading"]="unread"
    return dict({k:meta[k] for k in fields},search_id=event["id"],timestamp=event["timestamp"],
                target_person_ids=";".join(people),query=event["query"],
                source_or_domain=event["resource"],filters=json.dumps(scope,ensure_ascii=False,sort_keys=True,separators=(",",":")),
                result_status=status,artifact_ids=";".join(artifacts),
                captcha_attempts="",next_step=card["next"])


def claim_binding(db,r,claim,reader=None):
    if claim is None:
        return None
    key="registers/claims-register.csv"
    vid,digest=r.head(db,key)
    return dict(schema=1,claim=claim,key=key,version=vid,sha256=digest,reader=reader,origins=[])


def receipt(r, card, meta,binding=None,*,legacy=False):
    payload = dict(key="@"+card["id"],digest=r.sha(json.dumps(card,sort_keys=True).encode()),meta=meta)
    if binding is not None:
        payload["binding"]=binding
    if not legacy and (status:=csv_outcome(card["searches"][0],meta)):
        payload["csv_status"]=status
    return dict(id=PREFIX+r.sha(card["id"].encode()),branch=card["branch"],kind="handoff",
                base=0,status="recorded",source=payload["key"],next="Review CSV exchange",
                summary=json.dumps(payload,ensure_ascii=False,sort_keys=True))


def watch_export(db,r):
    """Keep the original reader idle during staging. Check scans and later commits at publication."""
    identity=r.workspace_id()
    baseline=r.session_stamp(db)
    observations=[]
    def unchanged():
        require(r.review["scans_unchanged"](observations),"human_reading_required")
        require(r.workspace_id()==identity and r.session_stamp(db)==baseline,"revision_conflict")
    return observations,unchanged


def project(db,r,files,*,new=None,prior=None,observations=None):
    """Only the strict projection can produce CSV for export or a write."""
    return _project(db,r,files,new=new,prior=prior,holds=None,scans=None,observations=observations)


def read_status(db,r,files,scans):
    """Preserve historical receipts when a later reading blocks their export."""
    holds={}
    _,pending,_=_project(db,r,files,new=None,prior=None,holds=holds,scans=scans)
    return pending,holds


def _project(db,r,files,*,new,prior,holds,scans,observations=None):
    incoming=({new} if isinstance(new,str) else set(new or ()))
    r.case_format["audit"](files,r.boundary)
    data = files[LOG]
    old = {row["search_id"].strip():row for _,row in r.boundary["register_records"]("log",data)}
    recorded = {row["search_id"].strip() for _,row in r.boundary["register_records"]("log",prior)} if prior else set()
    pending = []
    matched = 0
    if holds is None:
        # Export and write paths always check the live originals themselves.
        scans = list(r.review["scan_rows"](db,observations=observations))
    for key,vid,body in db.execute("select path,id,body from versions where path glob ? order by id",
                                   ("@"+PREFIX+"*",)):
        require(r.head(db,key)[0]==vid,"changed_search_receipt")
        doc = json.loads(body)
        payload = json.loads(doc["summary"],object_pairs_hook=r.unique_object)
        require(isinstance(payload,dict) and isinstance(payload.get("key"),str) and "meta" in payload)
        head = r.head(db,payload["key"])
        require(head and head[0]==vid-1,"stale_search_receipt")
        card = json.loads(db.execute("select body from versions where id=?",(vid-1,)).fetchone()[0])
        binding=payload.get("binding")
        if binding is not None:
            require(isinstance(binding,dict) and binding.get("schema")==1,"invalid_search_binding")
            for ref in (binding,*binding["origins"]):
                saved=db.execute("select digest from versions where id=? and path=? and id<?",
                                 (ref["version"],ref["key"],vid-1)).fetchone()
                require(saved and saved[0]==ref["sha256"],"invalid_search_binding")
        # An earlier receipt without the projection marker must still reproduce
        # its original CSV bytes. Never accept a spelling change on an existing row.
        legacy=key not in incoming and "csv_status" not in payload
        require(doc==receipt(r,card,payload["meta"],binding,legacy=legacy))
        row = row_for(r,card,payload["meta"],historical=key not in incoming,legacy=legacy)
        event, = card["searches"]
        if event["coverage"]=="complete":
            for hold in r.review["scan_holds"](db,event,scans):
                if hold["status"]!="possible" or event["result"]!="found":
                    require(holds is not None,"human_reading_required")
                    holds.setdefault(event["id"],[]).append(hold)
        prior = old.get(row["search_id"])
        if prior is None:
            require(row["search_id"] not in recorded,"removed_search_receipt")
            pending.append(row)
        else:
            require(key not in incoming and all(prior.get(k)==v for k,v in row.items()),"search_log_conflict")
            matched += 1
        incoming.discard(key)
    require(not incoming,"missing_new_search_receipt")
    if not pending:
        return (data if holds is None else None),0,matched
    headers = r.case_format["headers"](data)
    columns = headers+[k for k in r.events["LOG_COLUMNS"] if k not in headers]
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream,fieldnames=columns)
    if columns!=headers:
        writer.writeheader()
        writer.writerows(old.values())
        data = b"\xef\xbb\xbf" if data.startswith(b"\xef\xbb\xbf") else b""
    elif not data.endswith((b"\r",b"\n")):
        data += b"\r\n"
    writer.writerows(pending)
    result = data+stream.getvalue().encode()
    r.case_format["audit"]({**files,LOG:result},r.boundary)
    return (result if holds is None else None),len(pending),matched


def export(target,data,r,app,recheck):
    r.boundary["location"](target)
    scratch=app.load("scratch",r.ROOT)
    scratch.outside_cases(target,r)
    require(not app.load("skill_changes",r.ROOT).protected_output(target,app),"destination_inside_skill")
    require(not os.path.lexists(target) and not any(
        os.path.lexists(p/name) for p in target.parents for name in (".toolkit-v1",".research-store",".local-index",".research-archive")),
        "new_destination_required")
    require(shutil.disk_usage(target.parent).free>3*1024**3+len(data),"insufficient_free_disk")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp)/"data"
        stage.mkdir(mode=0o700)
        app.check_folder(stage)
        app.write_new(stage/LOG,data)
        require(r.boundary["read_private"](stage/LOG)==data,"export_verification_failed")
        recheck()
        scratch.outside_cases(target,r)
        r.case_format["publish"](stage,target)


def main(args,r,app,recheck,request=None,claim=None):
    parser = argparse.ArgumentParser(prog="search-once",allow_abbrev=False)
    parser.add_argument("--json",required=True,action="store_true")
    parser.add_argument("--revision",type=int,required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--author")
    mode.add_argument("--export",type=app.checked_path)
    a = parser.parse_args(args)
    writing = a.export is None
    if writing:
        meta = json.load(sys.stdin,object_pairs_hook=r.unique_object) if request is None else request
        require(isinstance(meta,dict) and isinstance(meta.get("card"),dict))
        card = meta.pop("card")
        r.validate_payload(card,True)
        require(card.get("schema")==2 and card["base"]==0 and not card["id"].startswith(PREFIX))
    with closing(r.connect(r.DB,writing)) as db:
        if not writing:
            observations,unchanged=watch_export(db,r)
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            _,retired = r.verify_snapshot(db,True)
        require(r.extended_format(db),"cards-v2 required")
        require(r.revision(db)==a.revision,"revision_conflict")
        files = r.case_format["stored"](db)
        if writing:
            proof = receipt(r,card,meta,claim_binding(db,r,claim))
            db.rollback()
            def validate():
                r.verify_documents(db,retired)
                project(db,r,files,new="@"+proof["id"])
                recheck()
            output = io.StringIO()
            with redirect_stdout(output):
                r.write_cards(db,a.author,[card,proof],a.revision,validate,search_once=True)
            result = json.loads(output.getvalue())
            result.update(next_step="export_and_reconcile")
        else:
            data,added,matched = project(db,r,files,observations=observations)
            db.rollback()
            def guard():
                recheck()
                unchanged()
            export(a.export,data,r,app,guard)
            result = dict(schema=1,revision=a.revision,added=added,matched=matched,
                          sha256=r.sha(data),next_step="review_and_reconcile")
        print(json.dumps(dict(result,live_csv_changed=False)))


def manual_match(r, row, people, version, event, next_step):
    # A shared ID or a reference to the whole CSV alone does not identify a row.
    if not (event.get("timestamp") and event["timestamp"]==row["timestamp"]
            and event["id"]==row["search_id"] and event["resource"]==row.get("source_or_domain")
            and event["query"]==row.get("query") and event["result"]==row["result_status"]
            and sorted(event["people"])==people
            and dict(key=r.events["LOG_PATH"],version=version) in event["evidence"]):
        return False
    if row.get("next_step") and row["next_step"]!=next_step:
        return False
    scope = event_scope(event)
    if row.get("filters"):
        if row["filters"]!=event.get("filters"):
            try:
                filters = json.loads(row["filters"],object_pairs_hook=r.unique_object)
            except (ValueError,RecursionError):
                return False
            if filters!=scope:
                return False
    for field in ("locator","period","resource_version","fonds","inventory","range","reviewed","coverage"):
        if row.get(field) and row[field]!=event.get(field):
            return False
    return True


def log_batch(db, r, a):
    """Plan against the full live log, including columns not used by the projection."""
    require(r.extended_format(db),"cards-v2 required")
    require(r.revision(db)==a.revision,"revision_conflict")
    r.check_author(a.author)
    files = r.case_format["stored"](db)
    project(db,r,files)  # Reject stale receipts and collisions with native events.
    path = r.events["LOG_PATH"]
    version,digest = r.head(db,path)
    require(r.sha(files[LOG])==digest and r.sha(r.read(path,exact=True))==digest,"log_changed")
    skipped = set(a.skip_line)
    require(len(skipped)==len(a.skip_line),"duplicate_skip_line")
    history_only = set(a.history_only_line)
    require(len(history_only)==len(a.history_only_line),"duplicate_history_only_line")
    require(not skipped.intersection(history_only),"conflicting_log_line_decisions")
    warnings = []
    events = {}
    manual = set()
    for key,vid,card,current in r.review["cards"](db,history=True):
        if r.events["log_projection"](card):
            continue
        for event in card.get("searches",[]):
            eid = event["id"]
            events.setdefault(eid,[]).append((key,card["next"],current and r.review["active"](card),event))
            if current:
                manual.add((event["resource"],event["query"],tuple(sorted(event["people"]))))
    pending,details = [],[]
    totals = dict(existing=0,unassigned=0,conflicts=0,skipped=0)
    headers = {}
    for line,row in r.boundary["register_records"]("log",files[LOG]):
        card = r.events["log_card"](row,line,version,r.UNSAFE_CARD)
        identifier = row["search_id"].strip()
        key = "@"+card["id"]
        head = r.head(db,key)
        state,reason = "pending",None
        people = card["people"]
        totals["unassigned"] += not people
        if head:
            prior = json.loads(db.execute("select body from versions where id=?",(head[0],)).fetchone()[0])
            reason = r.events["log_state"](prior,row,db,headers)
            state = "existing" if reason=="verified_log_row" else "conflicts"
        elif identifier in events:
            matches = events[identifier]
            owner,next_step,active,event = matches[0]
            key = owner
            if len(matches)==1 and active and r.head(db,"@"+PREFIX+r.sha(owner[1:].encode())):
                state,reason = "existing","verified_search_receipt"
            elif len(matches)==1 and active and manual_match(r,row,people,version,event,next_step):
                state,reason = "existing","verified_manual_event"
            else:
                state,reason = "conflicts","event_id_without_verified_row"
        elif card["id"] in events:
            state,reason = "conflicts","historical_event_id_collision"
        elif (row.get("source_or_domain"),row.get("query"),tuple(people)) in manual:
            state,reason = "conflicts","possible_manual_event"
        if line in skipped:
            skipped.remove(line)
            state = "skipped"
        warning = r.events["log_warning"](row,line)
        if line in history_only:
            require(warning,"history_only_requires_blocked_or_unread")
            history_only.remove(line)
            if state=="pending":
                reason = "reviewed_history_only"
        elif warning and state=="pending":
            state,reason = "conflicts","history_only_review_required"
        if warning:
            warnings.append(dict(warning,state=state,reason=reason))
        if state=="pending":
            r.validate_payload(card,True)
            pending.append(card)
        else:
            totals[state] += 1
        details.append(dict(line=line,key=key,state=state,reason=reason,unassigned=not people,
                            row_sha256=r.events["log_digest"](row)))
    require(not skipped,"unknown_skip_line")
    require(not history_only,"unknown_history_only_line")
    if pending:
        history = r.events["History"]()
        for card in pending:
            history.validate(db,card,a.revision+1,r.UNSAFE_CARD,r.boundary)
    plan = dict(schema=1,revision=a.revision,log_version=version,log_sha256=digest,rows=len(details),
                pending=len(pending),details=details,author=a.author,historical_warnings=warnings,
                history_only_lines=sorted(a.history_only_line),**totals)
    return plan,pending


def migrate_log(a,r,recheck,workspace,compatibility,policy_sha256):
    applying = a.apply is not None
    with closing(r.connect(r.DB,applying)) as db:
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            _,retired = r.verify_snapshot(db,True)
        plan,cards = log_batch(db,r,a)
        binding = ["search-log-v1",workspace,compatibility,policy_sha256,plan,cards]
        pin = r.sha(json.dumps(binding,sort_keys=True).encode())
        plan.update(plan_sha256=pin,applied=False,added=0,live_csv_changed=False,
                    coverage_complete=False,links_confirmed=False)
        if a.brief:
            plan["details"] = [row for row in plan["details"] if row["state"] in ("conflicts","skipped")]
            plan["details_omitted"] = len(plan["details"])!=plan["rows"]
        recheck()
        if plan["conflicts"]:
            return plan,"review_conflicting_log_rows",2
        if not applying:
            return plan,"review_log_plan" if cards else "no_pending_log_rows",0
        require(a.apply==pin,"log_plan_changed")
        if cards:
            db.rollback()
            def validate():
                r.verify_documents(db,retired)
                require(r.sha(r.read(r.events["LOG_PATH"],exact=True))==plan["log_sha256"],"log_changed")
                recheck()
            with redirect_stdout(io.StringIO()) as output:
                r.write_cards(db,a.author,cards,a.revision,validate,migrate_log=True)
            plan.update(base=a.revision,revision=json.loads(output.getvalue())["revision"])
        plan.update(applied=True,added=len(cards))
        return plan,"review_unconfirmed_searches",0
