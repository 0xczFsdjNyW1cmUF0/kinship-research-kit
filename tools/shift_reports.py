"""Checked search packets for the offline coordinator session."""

from contextlib import closing,contextmanager
import os
from types import SimpleNamespace


@contextmanager
def visit(c,raw=None,requests=None):
    """No connection state is shared by commands other than the idle change detector."""
    r,s=c.r,c.s
    a=SimpleNamespace(policy=c.visit_pin,author=c.author,reader=c.reader,scratch=str(c.path),
                      receipt=c.reader_dir["receipt"],revision=c.rev,apply=raw)
    report=dict(compatibility=c.info,checkpoint_adapter=c.skills.checkpoint_adapter(c.info))
    root=r.ROOT.lstat()
    def before(db):
        r.schema_contract(db)
        s.require(r.revision(db)==c.rev,"revision_changed")
        r.check_pending_repair(db)
        if requests:
            c.flow.check_questions(r,db,requests)
        c.check()
    try:
        with closing(r.connect(r.DB,raw is not None)) as db, r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
            s.require(os.path.samestat(root,r.ROOT.lstat()),"workspace_changed")
            v=s.Visit(a,r,c.app,c.check,report,db,precheck=before)
            v.scratch=s.Scratch(v)
            if requests:
                v.scan_view=list(r.review["scan_rows"](db,observations=v.scans))
            yield v
            if report["written"]:
                c.rev=report["revision"]
                c.epoch=c.version()
                with closing(r.connect(r.DB)) as latest:
                    s.require(r.revision(latest)==c.rev,"revision_changed")
                    latest.check_paths()
                c.selector()
            else:
                v.guard()
                if report.get("copy_created"):
                    report.pop("unverified_copy",None)
    finally:
        if report.get("written"):
            # A failed post-commit check must never solicit a duplicate write.
            c.rev=report["revision"]
        for key in ("backup","written","copy_created","unverified_copy"):
            if key in report:
                c.effects[key]=report[key]


def changes(c):
    with visit(c) as v:
        rows,more=c.r.delta_rows(v.db,c.since,250,c.offset)
        result=dict(since=c.since,offset=c.offset,rows=rows,incomplete=more)
        c.offset=c.offset+len(rows) if more else 0
    return dict(state="changes",delta=result)


def validated(c,request,*,write=False):
    mode=SimpleNamespace(batch=write,registered=c.registered,brief=False,progress=False)
    key="items" if write else "requests"
    payload={"schema":1,key:[request]}
    return c.batch.read_input(mode,c.r,c.app.load,message=payload)


def review(c,v,request):
    r,s=c.r,c.s
    session=r.sha(c.batch.encode(["research-session-v1",c.workspace,c.rev,c.policy,c.info,[request]]))
    packets,validate=c.batch.gather(v.a,r,c.app,v.db,v.retired,[request],session,c.rev,
                                    scans=v.scan_view)
    v.extra.append(validate)
    packet,=packets
    s.require(packet["ready"] and "review_sha256" in packet,packet["next_action"])
    return packet,r.sha(c.batch.encode(packet))


def prepare(c,v,msg,request,approval):
    r,s=c.r,c.s
    reg=r.review["registers"](v.db,r.boundary,r.REGISTERS)
    people=[r.review["person"](v.db,reg,person,True,observed_scans=v.scan_view)
            for person in request["plan"]["people"]]
    s.require(not any(row.get("scan_reviews") for p in people for k in ("searches","unconfirmed")
                      for row in p[k]),"human_scan_review")
    packet,pin=review(c,v,request)
    result=dict(state="review",people=people,packet=packet,packet_sha256=pin)
    if approval:
        s.require(approval[1]==pin,"packet_changed")
    saved=dict(request=request,packet_sha256=pin,scans=tuple(set(v.scans)))
    if "gwar" in msg:
        pending=start_index(c,v,msg,saved,result,approval)
        if pending:
            return pending
    c.prepared=saved
    return result


def current_packet(c,v,saved,msg):
    v.scans.extend(saved["scans"])
    packet,pin=review(c,v,saved["request"])
    c.s.require(pin==saved["packet_sha256"]==msg["packet_sha256"],"packet_changed")
    return packet,pin


def record(c,v,msg,approval):
    r,s=c.r,c.s
    saved=c.prepared
    request=saved["request"]
    packet,pin=current_packet(c,v,saved,msg)
    controls=[]
    if "gwar" in saved:
        s.require(msg.keys()=={"op","packet_sha256","seen","entry"},"check_index_report")
        incoming,controls=index_record(c,v,msg["entry"])
    else:
        s.require(msg.keys()=={"op","packet_sha256","seen","request"},"check_record_fields")
        incoming=msg["request"]
    one=dict(reader=c.reader,registered=request["registered"],claim=request["claim"],request=incoming,
             review_sha256=packet["review_sha256"],packet_sha256=pin,seen=msg["seen"])
    actual,rows=validated(c,one,write=True)
    s.require(actual==[request],"plan_changed")
    event,=incoming["card"]["searches"]
    s.require(event["operator"]==c.reader and event["shift"]==c.shift
              and incoming["card"]["branch"]==c.branch,"wrong_event_scope")
    cards,adding,receipts=c.batch.prepare_pairs(r,c.app,v.db,rows,[packet])
    once=c.app.load("search_once",r.ROOT)
    files=r.case_format["stored"](v.db)
    def exchange(db):
        if hasattr(v,"check_origin"):
            v.check_origin(db)
        data,added,_=once.project(db,r,files,new=adding,observations=v.scans)
        v.report.update(export_sha256=r.sha(data),pending_search_exports=added)
        return r.sha(data),added
    v.write(cards,search=True,exchange=exchange,controls=controls)
    result={k:v.report[k] for k in ("expected_revision","pending_search_exports","export_sha256",
            "written","backup","frames","checkpoint") if k in v.report}
    result.update(event=event["id"],receipt=receipts[0],live_csv_changed=False)
    if not approval:
        result.update(state="review_record",request=incoming)
        return c.authorize("record",msg,v.report["plan_sha256"],result)
    c.prepared=None
    return dict(result,state="recorded")


def handle(c,msg,approval):
    preparing=msg["op"]=="prepare"
    if preparing:
        c.s.require({"op","claim","plan"}<=msg.keys()<=
                    {"op","claim","plan","registered","gwar"},"check_prepare_fields")
        request=dict(reader=c.reader,registered=msg.get("registered",False),
                     claim=msg["claim"],plan=msg["plan"])
        validated(c,request)
    else:
        request=c.prepared["request"]
    raw=approval[0] if preparing and approval else approval
    with visit(c,raw,[request]) as v:
        if preparing:
            return prepare(c,v,msg,request,approval)
        return record(c,v,msg,approval)


def index_options(v,spec):
    a=v.a
    a.edition=spec["edition"]
    a.limit=spec["limit"]
    a.access="allowed"
    a.fresh_since=spec["fresh_since"]
    a.remember=None
    a.inspect_extension=False


def start_index(c,v,msg,saved,result,approval):
    """Prepare a bounded extension for a reviewed surname search. Never run the collector."""
    import re
    opt,plan=msg["gwar"],msg["plan"]
    r,s=c.r,c.s
    adapter=c.app.load("checkpoints",r.ROOT)
    s.require(type(opt) is dict and {"access"}<=opt.keys()<={"access","fresh_since"}
              and opt["access"]=="allowed","review_source_access")
    s.require(c.info["mode"]=="standalone" or v.report["checkpoint_adapter"]["collector_matches"],
              "review_checkpoint_collector")
    s.require(plan["resource"]=="gwar" and plan["locator"] in adapter.HEROES
              and plan.get("resource_version") and not plan["variants"]
              and plan.keys()<=r.review["PLAN"]|{"resource_version","filters"},"check_index_scope")
    interval=re.fullmatch(r"([1-9][0-9]{0,18})-([1-9][0-9]{0,18})",plan["range"])
    s.require(interval and int(interval[1])<=int(interval[2])<2**63,"check_index_range")
    identity=dict(source="gwar",query=dict(last_name=plan["query"]),entities=[plan["locator"]])
    spec=saved["gwar"]=dict(identity=identity,edition=plan["resource_version"],limit=int(interval[2]),
                            start=int(interval[1]),fresh_since=opt.get("fresh_since"))
    if spec["fresh_since"] is not None:
        s.moment(spec["fresh_since"])
    index_options(v,spec)
    adapter.review(v,s,identity,start=True)
    rep=v.report
    s.require(rep["state"] in ("new","extend"),"reuse_local_results")
    s.require(rep["previous"]==spec["start"]-1,"check_index_range")
    detail={k:rep[k] for k in ("previous","total","next_offset","updated_at","remaining","fingerprint",
                                "previous_file","copy","copy_sha256") if k in rep}
    result["checkpoint"]=dict(detail,identity=identity,limit=spec["limit"],state=rep["state"])
    if rep["state"]=="extend":
        if not approval:
            result["state"]="extend"
            return c.authorize("prepare",msg,(rep["plan_sha256"],saved["packet_sha256"]),result)
        s.require(rep.get("copy_created") and rep.get("copy"),"review_existing_extension")
        spec["copy"]=rep["copy"]
        result=dict(state="copy_ready",checkpoint=result["checkpoint"])
        # handle() performs the final scratch check before the result is emitted.
        c.prepared=saved
        return result
    return None


def resource(c,v):
    """Keep prior aliases and locator format. A conflicting catalog still fails card validation."""
    for _,_,card,_ in c.r.review["cards"](v.db):
        for definition in card.get("resources",()):
            if definition["key"]=="gwar":
                return definition
    return dict(key="gwar",name="GWAR",aliases=[],collection="Heroes",locator_format="Index and position")


def index_target(c,msg):
    """Fence the first collection after page review. Extension copies have their own confirmation."""
    saved,s=c.prepared,c.s
    s.require(saved and "gwar" in saved and saved["gwar"]["start"]==1
              and "copy" not in saved["gwar"] and msg.keys()=={"op","packet_sha256","seen"},
              "review_index_target")
    with visit(c,requests=[saved["request"]]) as v:
        packet,pin=current_packet(c,v,saved,msg)
        s.require(msg["seen"]==[p["page_sha256"] for p in packet["pages"]],"review_all_pages")
        name="index-"+os.urandom(16).hex()+".json"
    saved["gwar"]["copy"]=name
    return dict(state="target_checked",packet_sha256=pin,reader=c.reader,receipt=c.reader_dir["receipt"],name=name)


def inspect_index(c,msg):
    """Serve a bounded receipt. The client matches private bytes without sending hits."""
    r,s=c.r,c.s
    if c.prepared:
        saved=c.prepared
        s.require("gwar" in saved and msg.keys()=={"op","packet_sha256","file"}
                  and type(msg["file"]) is list and len(msg["file"])==2,"check_index_report")
        with visit(c,requests=[saved["request"]]) as v:
            current_packet(c,v,saved,msg)
            checkpoint,_=check_result(c,v,msg["file"])
    else:
        s.require(c.resumed and c.start==c.rev,"check_at_resumption")
        batch=msg.keys()=={"op","queries"}
        history=msg.keys()=={"op","identity","edition","scope"}
        if batch:
            requests=msg["queries"]
            s.require(type(requests) is list and 1<=len(requests)<=32,"check_saved_queries")
        else:
            s.require(history or msg.keys()=={"op","identity","edition"},"check_at_resumption")
            requests=[dict(identity=msg["identity"],edition=msg["edition"])]
        adapter=c.app.load("checkpoints",r.ROOT)
        seen=set()
        for request in requests:
            s.require(type(request) is dict and request.keys()=={"identity","edition"}
                      and type(request["edition"]) is str,"check_saved_queries")
            adapter.query(request["identity"],s)
            key=s.encode(request)
            s.require(key not in seen,"duplicate_saved_query")
            seen.add(key)
        # One read transaction. Scratch.read registers its own byte and path
        # rechecks for every result. The visit guard runs before any reply.
        with visit(c) as v:
            v.remaining_index_bytes=128*1024*1024
            items=[]
            for request in requests:
                v.a.edition=request["edition"]
                if history:
                    items=adapter.review(v,s,request["identity"],saved_only=True,
                                         history=(msg["scope"],c.saved_events))
                else:
                    items.append(adapter.review(v,s,request["identity"],saved_only=True))
        if history:
            return dict(state="index_checked",scope=msg["scope"],checkpoints=items)
        if batch:
            return dict(state="index_checked",checkpoints=items)
        checkpoint=items[0]
    return dict(state="index_checked",checkpoint=checkpoint)


def check_result(c,v,file):
    """One validation path for initial reading, preview and commit."""
    import json
    s=c.s
    spec=c.prepared["gwar"]
    s.require("copy" not in spec or spec["copy"]==file[0],"wrong_working_copy")
    index_options(v,spec)
    v.a.remember=file
    controls=[]
    adapter=c.app.load("checkpoints",c.r.ROOT)
    adapter.review(v,s,spec["identity"],collect=controls)
    s.require(len(controls)==1 and v.report["state"]=="index","check_index_record")
    checkpoint=json.loads(controls[0]["summary"])
    first,last=spec["start"],checkpoint["next_offset"]
    # The collector can finish a new query without returning a single hit.
    # An empty page before a positive total is rejected by the adapter.
    empty=first==1 and last==checkpoint["total"]==0
    s.require(checkpoint["limit"]==spec["limit"] and (first<=last or empty)
              and last-first+1==v.report["additional"],"check_reviewed_positions")
    # Bind the first checked result (including its file identity) through
    # every later inspection, preview and confirmation for this packet.
    observation=s.encode(checkpoint)
    s.require(c.prepared.setdefault("inspected",observation)==observation,"checkpoint_changed")
    return checkpoint,controls


def index_record(c,v,entry):
    """Build a partial index observation. A collector dump is never page evidence."""
    spec=c.prepared["gwar"]
    plan=c.prepared["request"]["plan"]
    s,r=c.s,c.r
    required={"id","file","timestamp","goal","summary","next","gaps","reviewed","subjects_confirmed"}
    s.require(type(entry) is dict and required<=entry.keys()<=required|{"questions","locale"}
              and entry["subjects_confirmed"] is True and type(entry["file"]) is list
              and len(entry["file"])==2 and entry["gaps"],"check_index_report")
    name,pin=entry["file"]
    checkpoint,controls=check_result(c,v,entry["file"])
    first,last=spec["start"],checkpoint["next_offset"]
    reviewed=f"{first}-{last}" if last else None
    s.require(entry["reviewed"]==reviewed,"check_reviewed_positions")
    s.require(last or "questions" not in entry,"no_index_hits_for_questions")
    v.report["checkpoint"]=dict(name=name,sha256=pin,first=first,next_offset=last,total=checkpoint["total"],
                                 external_files_backed_up=False)
    event=dict(plan,id=entry["id"],operator=c.reader,shift=c.shift,date=entry["timestamp"][:10],
               timestamp=entry["timestamp"],method="index",result="partial",
               coverage="partial" if last else "unknown",gaps=entry["gaps"],reviewed=reviewed,
               link="confirmed",repeat_reason=None,evidence=[])
    card=dict(schema=2,id="index-"+entry["id"],kind="check",branch=c.branch,base=0,status="unverified",
              summary=entry["summary"],source=f"{name} SHA-256 {pin}",next=entry["next"],
              people=plan["people"],resources=[resource(c,v)],searches=[event])
    if "questions" in entry:
        attach_questions(c,v,card,entry["questions"],controls)
    return dict(card=card,research_goal=entry["goal"],language_locale=entry.get("locale","ru"),
                blocker="",artifact_ids=[]),controls


def attach_questions(c,v,card,questions,controls):
    """The incoming immutable event is the exact origin. Verify its stored bytes before commit."""
    import json
    r,s=c.r,c.s
    s.require(type(questions) is list and 1<=len(questions)<=256,"check_reading_batch")
    for item in questions:
        s.require(type(item) is dict and item.keys()=={"question","locator","range"},"check_reading_fields")
        for value in item.values():
            r.events["text"](value,r.UNSAFE_CARD)
            s.require(value==value.strip(),"check_reading_fields")
        card["summary"]+=" | "+item["locator"]+" "+item["range"]+" "+item["question"]
    raw=json.dumps(card,ensure_ascii=False,indent=1,sort_keys=True).encode()
    line=next(i for i,row in enumerate(raw.decode().splitlines(),1) if row.startswith(' "summary":'))
    ref=dict(key="@"+card["id"],version=v.rev+1,line=line,sha256=r.sha(raw))
    origin=r.sha(s.encode(ref).encode())
    source=dict(ref,origin=origin,current=True)
    notes=[dict(x,resource="gwar",worker=c.reader,origin=origin) for x in questions]
    c.app.load("readings",r.ROOT).group(v,s,notes,{origin:(source,card["summary"])},controls=controls)
    s.require(all(row["status"]=="needs_original" for row in v.report["frames"]),
              "review_existing_original")
    def current(db):
        s.require(r.head(db,ref["key"])==(ref["version"],ref["sha256"]),"check_question_origin")
    v.check_origin=current
