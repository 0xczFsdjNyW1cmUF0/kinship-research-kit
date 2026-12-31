"""One checked read snapshot, independent reader packets and atomic search receipts."""
from contextlib import closing, contextmanager, redirect_stdout
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
from types import SimpleNamespace


# These are bounded coordination messages, never a document upload API.
LIMIT=16*1024**2
READER=re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")
DIGEST=re.compile("[a-f0-9]{64}")


class Stop(ValueError):
    def __init__(self,reason,step,**fields):
        self.result=dict(schema=1,state="incomplete",ready=False,network_authorized=False,
                         novelty_confirmed=False,error=reason,next_action=step,**fields)
        super().__init__(reason)


def require(ok,reason="invalid_search_packet",step="check_search_packet",**fields):
    if not ok:
        raise Stop(reason,step,**fields)


def encode(value):
    return json.dumps(value,ensure_ascii=True,allow_nan=False,sort_keys=True,separators=(",",":")).encode()


def fail(error):
    print(json.dumps(error.result,sort_keys=True))
    return 2


def reject_constant(_):
    raise ValueError("invalid JSON value")


def read_input(a,r,load,*,message=None):
    """Called before workspace inventory. Report only fixed schema fields and ordinals."""
    recording=getattr(a,"batch",False)
    compact=getattr(a,"plans_stdin",False)
    field="items" if recording else "requests"
    index=0
    try:
        raw=sys.stdin.read(LIMIT+1) if message is None else encode(message).decode("ascii")
        require(len(raw)<=LIMIT)
        payload=json.loads(raw,object_pairs_hook=r.unique_object,parse_constant=reject_constant)
        if compact:
            require(type(payload) is list and 1<=len(payload)<=32)
            items=[]
            for index,task in enumerate(payload,1):
                require(type(task) is dict and set(task)=={"id","claim","plan"},item=index)
                items.append(dict(reader=task["id"],registered=False,claim=task["claim"],plan=task["plan"]))
            payload=dict(schema=1,requests=items)
        require(type(payload) is dict and set(payload)=={"schema",field}
                and type(payload["schema"]) is int and payload["schema"]==1)
        rows=payload[field]
        require(type(rows) is list and 1<=len(rows)<=32)
        requests=[]
        names=set()
        if recording:
            history=r.events["History"]()
            once=load("search_once",r.ROOT)
        if not recording and not compact and (len(rows)>1 or a.brief):
            require(a.into is not None,"separate_reader_outputs_required","select_new_private_directory")
        for index,row in enumerate(rows,1):
            required={"reader","registered","claim"}
            required.update(("seen","review_sha256","packet_sha256","request") if recording else ("plan",))
            require(type(row) is dict and set(row)==required,item=index)
            reader=row["reader"]
            require(isinstance(reader,str) and READER.fullmatch(reader) and reader.casefold() not in names,item=index)
            names.add(reader.casefold())
            require(type(row["registered"]) is bool and (not row["registered"] or a.registered),
                    "scope_not_selected","check_authorized_registered_scope",item=index)
            require(isinstance(row["claim"],str) and row["claim"].strip(),
                    "manual_claim_link_required","select_or_link_claim_manually",item=index)
            r.events["text"](row["claim"],r.UNSAFE_CARD)
            if recording:
                require(isinstance(row["seen"],list) and row["seen"] and all(
                    isinstance(v,str) and DIGEST.fullmatch(v)
                    for v in [row["review_sha256"],row["packet_sha256"],*row["seen"]]),
                    "invalid_receipts","review_every_page",item=index)
                meta=row["request"]
                require(type(meta) is dict and type(meta.get("card")) is dict,item=index)
                card=meta["card"]
                r.validate_payload(card,True)
                require(card.get("schema")==2 and card["base"]==0 and type(card["searches"]) is list
                        and len(card["searches"])==1 and type(card["searches"][0]) is dict,item=index)
                event=card["searches"][0]
                history.validate(None,card,2**63,r.UNSAFE_CARD,r.boundary,structure_only=True)
                require(not r.review["inconsistent_blocker"](event,meta),
                        "inconsistent_blocker","review_access_and_actual_intervals",item=index)
                once.row_for(r,card,{k:v for k,v in meta.items() if k!="card"})
                require(event.get("link")=="confirmed" and event.get("people"),"missing_subject_link",
                        "review_search_subjects",item=index)
                plan={k:event[k] for k in r.review["PLAN"].union(r.review["SCOPE"]) if k in event}
            else:
                plan=row["plan"]
            try:
                r.review["validate_plan"](plan,r.events,r.UNSAFE_CARD)
            except (TypeError,ValueError):
                problems=r.review["plan_problems"](plan,r.events,r.UNSAFE_CARD)
                raise Stop("invalid_plan","correct_search_plan",item=index,**problems) from None
            require(plan["people"],"manual_claim_link_required","select_or_link_claim_manually",item=index)
            requests.append(dict(reader=reader,claim=row["claim"],registered=row["registered"],plan=plan))
        if not recording and a.progress:
            print(json.dumps(dict(schema=1,state="checking",ready=False,novelty_confirmed=False,
                                  network_authorized=False,next_action="wait_for_verified_packets")),
                  file=sys.stderr,flush=True)
        return requests,rows if recording else None
    except Stop as exc:
        if message is not None:
            raise
        fail(exc)
    except (ValueError,TypeError,KeyError,RecursionError,OverflowError):
        exc=Stop("invalid_search_packet","check_search_packet",item=index)
        if message is not None:
            raise exc from None
        fail(exc)
    return None


def inventory(r,app,pins,retired):
    """Hash the union once. Never expose a union of separately granted registered files."""
    intake=app.load("intake",r.ROOT)
    scan=intake._scan(r)
    union=[row for values in pins.values() for row in values]
    allowed=intake.catalog_filter(r,app)
    base,verified=intake.catalog_and_pins(r,app,union,scan=scan,case_only=True,allowed=allowed)
    app.load("local_first",r.ROOT).include_captures(r,app,base)
    pinned={}
    for claim,rows in pins.items():
        wanted=intake._pinned(r,app,scan,rows,None,None,allowed=allowed)
        pinned[claim]={k:verified[k] for k in wanted if k not in retired}
    return base,pinned


def evidence(r,app,db,req,snapshot,base,hashes,pinned,*,scans):
    local=app.load("local_first",r.ROOT)
    selected=pinned[req["claim"]] if req["registered"] else None
    index=local.claim_index(r,app,db,hashes,snapshot=snapshot,pinned=selected)
    args=SimpleNamespace(claim=req["claim"],registered=req["registered"],limit=5,
                         offset=0,bind_inventory=True)
    sections={}
    probe=local.report(args,r,app,db,hashes,index=index,collect=sections,observed_scans=scans)
    for name in sections:
        probe.pop(name)
    digests=probe.pop("page_digests")
    probe.pop("next_offset")
    catalog=base if selected is None else dict(base,registered=selected)
    probe.update(inventory_sha256=r.sha(json.dumps(catalog,sort_keys=True).encode()),
                 redacted=base["redacted"],foreign_cases=base["foreign_cases"])
    return probe,sections,digests


def overlapping_requests(r,db,requests):
    """Flag collisions before dispatch without exposing another reader's query."""
    affected=set()
    plans=[req["plan"] for req in requests]
    resources={}
    for i,plan in enumerate(plans):
        for j in range(i):
            previous=plans[j]
            source=plan["resource"]
            if source!=previous["resource"] and source not in resources:
                resources[source]=r.review["resource_scope"](db,source)
            match=r.review["compare"](plan,previous,aliases=resources.get(source,()),planned=True)
            # A different variant, a shared subject or a missing field still
            # needs coordination. None of these supplies page credit.
            if match:
                affected.update((i+1,j+1))
    return affected


def packet(r,request,index,session,revision,check,view,overlap):
    probe,sections,digests=view
    review=r.sha(encode(["reader-v1",session,index,request,probe,check,digests]))
    held=bool(check["restrictions"]) or check["decision"]=="unavailable" or "human_scan_review" in probe["gaps"]
    conflict=probe["next_step"]=="verify_artifact_hash"
    restricted=held or conflict
    repeat=check["decision"]!="new" or bool((check["numeric_coverage"] or {}).get("reviewed"))
    reason=("review_restrictions" if held else "verify_artifact_hash" if conflict
            else "coordinate_overlapping_requests" if overlap
            else "review_possible_repeat" if repeat else "review_all_pages")
    result=dict(schema=1,reader=request["reader"],claim=request["claim"],registered=request["registered"],
                plan=request["plan"],
                revision=revision,session_sha256=session,network_authorized=False,kinship_verified=False,
                ready=not (restricted or repeat or overlap),next_action=reason,repeat_reason_required=repeat,
                novelty_confirmed=False,assignment_overlap=overlap,
                repeat_check=check,local_evidence=probe,pages=[])
    if not restricted:
        result["review_sha256"]=review
    for i,digest in enumerate(digests):
        start=i*5
        page=dict(page=i+1,pages=len(digests),revision=revision,network_authorized=False,
                  repeat_check={"decision":check["decision"]},
                  local_evidence={k:rows[start:start+5] for k,rows in sections.items()})
        if not restricted:
            page.update(review_sha256=review,page_sha256=r.sha(encode([review,i+1,digest])))
        result["pages"].append(page)
    return result


def range_summary(r,db,request,check,probe,overlap):
    """Local triage for one reader. Never issue page receipts or infer permissions."""
    plan=request["plan"]
    folios=r.review["folios"](plan["range"])
    parse=r.review["folios"] if folios else r.review["interval"]
    def show(spans):
        if spans is None or not folios:
            return spans
        return [[str(point//2)+"rv"[point%2] for point in span] for span in spans]
    ids=[]
    restrictions=check["restrictions"]
    if restrictions or check["decision"]=="unavailable" or "human_scan_review" in probe["gaps"]:
        status="hold"
        desired=parse(plan["range"])
        gaps=[list(desired)] if desired else None
        ids=[hold["event"] for hold in restrictions if "event" in hold]
    elif probe["next_step"]=="verify_artifact_hash" or check["historical_warnings"]:
        status="review"
        gaps=None
    else:
        numeric=r.review["numeric_coverage"](db,plan,parse=parse,event_ids=ids)
        gaps=numeric["gaps"] if numeric is not None else None
        status="review" if gaps is None else "open" if gaps else "repeat"
    out=dict(id=request["reader"],status=status,gaps=show(gaps),event_ids=sorted(set(ids)))
    if overlap:
        out["assignment_overlap"]=True
    if status=="hold":
        out["holds"]=sorted({entry["result"] for entry in restrictions} or {"human_reading"})
    elif status!="review" and any(m["reason"]=="inconsistent_blocker" for m in check["matches"]):
        out.update(status="review",next_action="review_access_and_actual_intervals")
    elif status=="review":
        out["next_action"]=("verify_artifact_hash" if probe["next_step"]=="verify_artifact_hash"
                            else "review_access_history" if check["historical_warnings"] else "check_exact_scope")
    elif status=="open" and check["decision"]!="new":
        out["review_matches"]=True
    return out


def gather(a,r,app,db,retired,requests,session,rev,*,scans):
    snapshot=app.load("evidence",r.ROOT).Snapshot(db,rev,r.case_format,r.boundary)
    reg=r.review["registers"](db,r.boundary,r.REGISTERS)
    flow=app.load("project_flow",r.ROOT)
    pins={}
    checks=[]
    compact=getattr(a,"plans_stdin",False)
    for req in requests:
        claim=snapshot.claim(req["claim"],brief=True)
        require(claim["state"]=="present","manual_claim_link_required","select_or_link_claim_manually")
        checks.append(flow.reviewed_question(r,db,reg,req["claim"],req["plan"],compact=compact,scans=scans))
        if req["registered"]:
            ids=set(claim["support"]+claim["against"])
            pins[req["claim"]]=[(item["line"],item["fields"]) for aid in sorted(ids)
                                for item in (snapshot.rows["artifacts"][aid],)]
    base,pinned=inventory(r,app,pins,retired)
    stored=dict(db.execute("select v.path,v.digest from versions v join current c using(id) where v.kind='markdown'"))
    hashes={k:v for k,v in base["documents"].items() if k not in retired and k not in r.REGISTERS}
    require(all(stored.get(k,h)==h for k,h in hashes.items()),"inventory_changed","review_inventory_and_restart")
    views={}
    packets=[]
    overlaps=overlapping_requests(r,db,requests)
    for slot,(req,check) in enumerate(zip(requests,checks,strict=True),1):
        key=(req["claim"],req["registered"])
        if key not in views:
            views[key]=evidence(r,app,db,req,snapshot,base,hashes,pinned,scans=scans)
        if compact:
            packets.append(range_summary(r,db,req,check,views[key][0],slot in overlaps))
        else:
            packets.append(packet(r,req,slot,session,rev,check,views[key],slot in overlaps))
    def revalidate():
        if inventory(r,app,pins,retired)!=(base,pinned):
            raise ValueError("reviewed inventory changed")
    return packets,revalidate


@contextmanager
def temporary_packets(target,r,scratch,parent):
    """Undo only our still-identical, unpublished packet files on a failed check."""
    windows=r.boundary["windows"]
    with scratch.pinned(target.parent,parent,windows) as root:
        stage=target.parent/(".krk-reader-stage-"+secrets.token_hex(16))
        created=scratch.create(root,stage.name)
        written={}
        try:
            require(os.path.samestat(created,stage.lstat()))
            yield stage,created,written
        except BaseException:
            try:
                if written:
                    with scratch.pinned(stage,created,windows) as directory:
                        for name,(identity,digest) in written.items():
                            with scratch.checked_file(r,directory,name,identity) as stream:
                                scratch.require(r.sha(stream.read(LIMIT+1))==digest)
                            scratch.require(scratch.stamp(scratch.child(directory,name))==scratch.stamp(identity))
                            if windows:
                                (directory/name).unlink()
                            else:
                                os.unlink(name,dir_fd=directory)
                scratch.remove_empty(root,stage.name,created)
            except (OSError,ValueError):
                raise Stop("private_staging_changed","review_unpublished_private_directory") from None
            raise


def publish(a,r,app,packets,guard):
    target=app.load("materials",r.ROOT).external(a.into,r,app,new=True)
    scratch=app.load("scratch",r.ROOT)
    def protected():
        require(not app.load("skill_changes",r.ROOT).protected_output(target,app,a.skill_root),
                "protected_destination","choose_destination_outside_skill")
        try:
            scope=scratch.outside_cases(target,r,for_packets=True)
        except (OSError,ValueError):
            raise Stop("protected_destination","select_new_private_directory") from None
        require(not any(os.path.lexists(p/"registers") for p in target.parents),
                "protected_destination","select_new_private_directory")
        return scope
    parent=target.parent.lstat()
    scope=protected()
    def verify_destination():
        require(app.load("materials",r.ROOT).external(a.into,r,app,new=True)==target
                and os.path.samestat(parent,target.parent.lstat()) and protected()==scope,
                "protected_destination","select_new_private_directory")
    records=[]
    # No unpublished output, even in a staging folder, while the review is
    # delayed. Check again at publication to cover changes during the writes.
    guard()
    verify_destination()
    with temporary_packets(target,r,scratch,parent) as (stage,created,written):
        app.check_folder(stage)
        verify_destination()
        for i,packet_data in enumerate(packets,1):
            name=f"reader-{i:04d}.json"
            data=encode(packet_data)
            require(len(data)<=LIMIT and shutil.disk_usage(stage).free>5*1024**3+len(data),
                    "packet_too_large_or_space_low","review_space_or_split_selection")
            digest=r.sha(data)
            written[name]=(r.boundary["write_child"](stage,created,name,data),digest)
            item=dict(slot=i,file=name,sha256=digest,pages=len(packet_data["pages"]),
                      ready=packet_data["ready"],next_action=packet_data["next_action"])
            if not a.brief:
                item["reader"]=packet_data["reader"]
            records.append(item)
        guard()
        verify_destination()
        sealed=stage.lstat()
        require(os.path.samestat(sealed,created) and set(os.listdir(stage))=={rec["file"] for rec in records})
        for item in records:
            require(r.sha(r.boundary["read_private"](stage/item["file"],limit=LIMIT))==item["sha256"])
        verify_destination()
        require(os.path.samestat(sealed,stage.lstat()) and set(os.listdir(stage))==set(written),
                "private_staging_changed","review_unpublished_private_directory")
        for name,(identity,_) in written.items():
            require(scratch.stamp((stage/name).lstat())==scratch.stamp(identity),
                    "private_staging_changed","review_unpublished_private_directory")
        r.case_format["publish"](stage,target,parent=parent,expected=sealed)
    return records


def conflicts(r,db,events):
    """Check all directions, including a late hold on an earlier source alias."""
    scope={}
    resources=[v for card,event in events for v in card["resources"]]
    for i,(_,event) in enumerate(events):
        name=event["resource"]
        if name not in scope:
            scope[name]=r.review["resource_scope"](db,name,resources)
        names=scope[name]
        require(not any(r.review["access_holds"](db,names)) and
                not any(r.review["scan_holds"](db,event,names=names)),
                "search_on_hold","review_restrictions",item=i+1)
    pairs=[(i,event,other,scope[event["resource"]]) for i,(_,event) in enumerate(events)
           for j,(_,other) in enumerate(events) if i!=j
           and r.review["resource_names"](other["resource"]) & scope[event["resource"]]]
    for i,_,other,_ in pairs:
        require(other["result"] not in ("blocked","unread"),
                "conflicting_access_results","review_restrictions",item=i+1)
    for i,event,other,names in pairs:
        match=r.review["compare"](event,other,aliases=names)
        require(not match,"overlapping_batch","review_repetitions_together",item=i+1)


def prepare_pairs(r,app,db,rows,packets):
    once=app.load("search_once",r.ROOT)
    cards=[]
    incoming=set()
    receipts=[]
    events=[]
    for i,(row,payload) in enumerate(zip(rows,packets,strict=True),1):
        require("review_sha256" in payload,"search_on_hold","review_restrictions",item=i)
        require(row["review_sha256"]==payload["review_sha256"] and row["packet_sha256"]==r.sha(encode(payload))
                and row["seen"]==[p["page_sha256"] for p in payload["pages"]],
                "packet_changed","repeat_local_review",item=i)
        raw=row["request"]
        card=raw["card"]
        meta={k:v for k,v in raw.items() if k!="card"}
        event,=card["searches"]
        require(not payload["repeat_reason_required"] or event.get("repeat_reason"),
                "repeat_reason_required","justify_repeat",item=i)
        previous=[dict(key=m["key"],version=m["version"]) for m in payload["repeat_check"]["matches"]
                  if m["decision"].startswith("repeat_")]
        require(not previous or any(ref in event.get("evidence",[]) for ref in previous),
                "repeat_reference_required","reference_a_reviewed_event_version",item=i)
        proof=once.receipt(r,card,meta,once.claim_binding(db,r,payload["claim"],payload["reader"]))
        cards.extend((card,proof))
        incoming.add("@"+proof["id"])
        events.append((card,event))
        receipts.append(dict(item=i,packet_sha256=row["packet_sha256"],request_sha256=r.sha(encode(raw)),
                             card_sha256=r.sha(encode(card)),receipt_sha256=r.sha(encode(proof))))
    require(len(incoming)==len(rows),"duplicate_card","prepare_distinct_events")
    conflicts(r,db,events)
    require(not any(p["assignment_overlap"] for p in packets),
            "overlapping_batch","review_repetitions_together")
    return cards,incoming,receipts


def record(a,r,app,db,packets,rows,session,retired,guard,report,observations):
    once=app.load("search_once",r.ROOT)
    require(r.extended_format(db),"cards_v2_required","upgrade_on_a_copy")
    r.check_author(a.author)
    cards,incoming,receipts=prepare_pairs(r,app,db,rows,packets)
    files=r.case_format["stored"](db)
    def exchange(connection):
        raw,added,_=once.project(connection,r,files,new=incoming,observations=observations)
        return r.sha(raw),added
    # Exercise the actual card validator, transaction and CSV projection on a
    # verified in-memory copy. A preview never opens the source for writing.
    with closing(sqlite3.connect(":memory:")) as preview:
        preview.execute("pragma trusted_schema=off")
        preview.execute("pragma foreign_keys=on")
        preview.execute("pragma temp_store=memory")
        db.backup(preview)
        with redirect_stdout(io.StringIO()):
            r.write_cards(preview,a.author,cards,a.revision,search_once=True)
        export=exchange(preview)
    approval=r.sha(encode(["search-batch-v1",session,a.author,rows,export,receipts]))
    report.update(plan_sha256=approval,receipts=receipts,live_csv_changed=False,
                  pending_search_exports=export[1],export_sha256=export[0],
                  expected_revision=a.revision+len(cards),recorded=0)
    if a.apply is None:
        guard()
        return "review_search_batch_then_apply",0
    require(approval==a.apply,"stale_batch","review_search_batch_again")
    guard()
    db.rollback()
    def before_commit():
        require(exchange(db)==export,"exchange_changed","review_search_batch_again")
        guard(writing=True)
    with redirect_stdout(io.StringIO()) as output:
        r.write_cards(db,a.author,cards,a.revision,before_commit,search_once=True)
    data=json.loads(output.getvalue())
    for i,receipt in enumerate(receipts):
        receipt.update(card_version=data["records"][2*i]["version"],
                       receipt_version=data["records"][2*i+1]["version"])
    report.update(revision=data["revision"],recorded=len(receipts),written=True,
                  live_verified=False,delta_since=a.revision)
    return "verify_live_delta_and_reconcile_export",0


def process(a,r,app,check,report,policy,requests,rows):
    workspace=r.workspace_id()
    writing=rows is not None and a.apply is not None
    root=r.ROOT.lstat()
    with closing(r.connect(r.DB,writing)) as db, r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
        require(os.path.samestat(root,r.ROOT.lstat()),"workspace_changed","reopen_project")
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            _,retired=r.verify_snapshot(db,True)
        rev=r.revision(db)
        require(getattr(a,"scope_revision",rev)==rev,"revision_changed","review_current_revision",revision=rev)
        if rows is not None:
            require(a.revision==rev,"revision_changed","review_current_revision",revision=rev)
        report.update(revision=rev,written=False)
        session=r.sha(encode(["research-session-v1",workspace,rev,policy,report["compatibility"],requests]))
        # One view for every claim and local report in this batch.
        # Check the original bytes again before delivery or commit.
        observations=[]
        scans=list(r.review["scan_rows"](db,observations=observations))
        packets,revalidate=gather(a,r,app,db,retired,requests,session,rev,scans=scans)
        def guard(*,writing=False):
            check()
            db.check_paths()
            require(os.path.samestat(root,r.ROOT.lstat()) and workspace==r.workspace_id(),
                    "workspace_changed","reopen_project")
            revalidate()
            check()
            r.verify_documents(db,retired)
            require(r.review["scans_unchanged"](observations),"inventory_changed","review_inventory_and_restart")
            if not writing:
                with closing(r.connect(r.DB)) as latest:
                    current=r.revision(latest)
                require(current==rev,"revision_changed","review_current_revision",revision=current)
            db.check_paths()
        if getattr(a,"plans_stdin",False):
            guard()
            review=any(p["status"]!="open" or p.get("assignment_overlap") or p.get("review_matches")
                       for p in packets)
            report.update(plans=packets,ready=False,local_ready=True,details_omitted=True,
                          registered_checked=False,novelty_confirmed=False,write_receipts=False)
            return ("review_holds_repeats_and_gaps",2) if review else ("prepare_full_scope",0)
        report.update(session_sha256=session,readers=len(requests),novelty_confirmed=False)
        if rows is not None:
            return record(a,r,app,db,packets,rows,session,retired,guard,report,observations)
        complete=all(p["ready"] for p in packets)
        if a.into:
            report["deliveries"]=publish(a,r,app,packets,guard)
            report["written"]=True
        else:
            require(len(packets)==1)
            guard()
            report.update(packet=packets[0],packet_sha256=r.sha(encode(packets[0])))
        report.update(ready=complete,local_ready=True)
        if complete:
            return "review_all_pages",0
        for step in ("review_restrictions","verify_artifact_hash","coordinate_overlapping_requests"):
            if any(p["next_action"]==step for p in packets):
                return step,2
        return "review_holds_and_repeats",2


def run(a,r,app,check,report,finish,policy,parsed):
    try:
        if parsed is None:
            parsed=read_input(a,r,app.load)
            if parsed is None:
                return 2
        step,code=process(a,r,app,check,report,policy,*parsed)
    except Stop as exc:
        return fail(exc)
    except ValueError as exc:
        if getattr(exc,"archived_profile_required",False):
            raise
        flow=app.load("project_flow",r.ROOT)
        try:
            return flow.conflict(exc)
        except ValueError:
            return fail(Stop("verification_failed","verify_sources_and_search_inputs"))
    except (OSError,sqlite3.Error,TypeError,KeyError,AttributeError,RecursionError,OverflowError):
        return fail(Stop("verification_failed","verify_sources_and_search_inputs"))
    return finish(step,code)
