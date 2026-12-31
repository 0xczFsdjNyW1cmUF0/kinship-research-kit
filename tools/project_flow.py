"""Orchestrate one offline workspace using the same verified operations as the CLI."""
import argparse
import csv
import sqlite3
from contextlib import closing, redirect_stdout, ExitStack
import io
import json
import os
import sys
from types import SimpleNamespace
from pathlib import Path


STOP_ACTIONS={
    "batch_too_large":"split_claims",
    "duplicate_claim":"deduplicate_claims",
    "revision_changed":"review_current_revision",
    "inventory_changed":"review_inventory_and_restart",
    "review_changed":"restart_review_from_first_page",
    "incomplete_page_chain":"use_next_page_argv_or_restart",
    "invalid_plan":"correct_search_plan",
    "invalid_search_packet":"check_search_packet",
    "inconsistent_blocker":"review_access_and_actual_intervals",
    "manual_claim_link_required":"select_or_link_claim_manually",
    "unsafe_inventory_entry":"review_private_inputs_before_retry",
    "registered_outside_case":"review_or_import_material_in_its_own_case",
}


def stopped(error,revision=None,**details):
    """Only fixed diagnostics, never emit a partial page or a private path."""
    data=dict(schema=1,state="incomplete",ready=False,local_ready=False,network_authorized=False,
              coverage_complete=False,revision=revision,error=error,next_action=STOP_ACTIONS[error],**details)
    print(json.dumps(data,sort_keys=True))
    return 2


def conflict(exc,*,private=False,commit=None):
    if getattr(exc,"code",None)=="question_scope":
        return stopped("manual_claim_link_required",**exc.details)
    if getattr(exc,"code",None)=="unsafe_inventory_entry":
        fields=dict(stage=exc.stage,reason=exc.reason,entry_type=exc.entry_type,
                    scratch_argv=["store","scratch","NEW","--json"])
        if private and exc.local_path is not None:
            fields["relative_path"]=exc.local_path
        return stopped("unsafe_inventory_entry",**fields,**(commit or {}))
    if getattr(exc,"code",None)=="workspace_changed_during_scan":
        data=exc.report()
        data.update(ready=False,local_ready=False,network_authorized=False,coverage_complete=False)
        print(json.dumps(data,sort_keys=True))
        return 2
    reason=str(exc)
    if reason=="registered outside case":
        return stopped("registered_outside_case")
    if reason in {"revision changed","changed plan revision","revision conflict","revision_conflict"}:
        return stopped("revision_changed",getattr(exc,"revision",None))
    if (reason in {"reviewed inventory changed","registered inventory changed","inventory changed during batch",
                   "material changed during inventory","inventory and verified store disagree"}
            or reason.startswith("drift total=") or reason.startswith("drift in archived path ")):
        return stopped("inventory_changed")
    if reason in {"unknown claim","review search subjects"}:
        return stopped("manual_claim_link_required")
    raise exc


CLAIM_LIMIT=32


def check_claim_batch(a):
    claims=[a.claim,*a.also]
    if len(claims)>CLAIM_LIMIT:
        return stopped("batch_too_large",limit=CLAIM_LIMIT)
    if len(set(claims))!=len(claims):
        return stopped("duplicate_claim")
    if any(not (key or "").strip() for key in claims):
        return stopped("manual_claim_link_required")


def read_plan(r):
    """Parse once before the filesystem walk. Do not echo arbitrary JSON keys or values."""
    plan=None
    try:
        raw=sys.stdin.read(2**20+1)
        if len(raw)<=2**20:
            plan=json.loads(raw,object_pairs_hook=r.unique_object)
            r.review["validate_plan"](plan,r.events,r.UNSAFE_CARD)
            return plan,{}
    except (ValueError,TypeError,RecursionError):
        pass
    return None,r.review["plan_problems"](plan,r.events,r.UNSAFE_CARD)


SHIFT_ACTIONS=("checkpoint","recover","readings")
RESEARCH_ACTIONS=("prepare","record","questions","migrate-log",*SHIFT_ACTIONS)


def main(command,args,r,app,recheck,*,plan=None):
    help_text=("Compare proposed searches for one reader with research prepare --plans-stdin --json < plans.json. "
               "Each list item includes id, claim and plan. Returns merged gaps, status and event IDs. "
               "For separate reader packets use research prepare --session --into NEW --json. "
               "For a batch preview use research record --batch --help. "
               "Use research questions --json to list unlinked tasks.")
    parser = argparse.ArgumentParser(prog=command,allow_abbrev=False,epilog=help_text if command=="research" else None)
    actions = ("open","close","handoff","link","relink","repair","reconcile","migrate","places","compat","resume","recover","helpers") if command=="project" else RESEARCH_ACTIONS
    parser.add_argument("action",choices=actions)
    parser.add_argument("args",nargs=argparse.REMAINDER)
    a = parser.parse_args(args)
    if a.action=="helpers":
        return app.load("helper_skills",r.ROOT).main(a.args,r,app,recheck)
    if command=="project" and a.action=="recover":
        return app.load("migration_recovery",r.ROOT).main(a.args,r,app,recheck)
    if a.action in ("reconcile","places","migrate"):
        return app.load(a.action,r.ROOT).main(a.args,r,app,recheck)
    if a.action in ("link","relink","repair","compat"):
        module = {"link":"agent_link","relink":"relink","repair":"link_repair","compat":"skill_changes"}[a.action]
        return app.load(module,r.ROOT).main(a.args,r,app,recheck)
    try:
        return lifecycle(a.action,a.args,r,app,recheck,plan=plan)
    except ValueError as exc:
        if a.action=="open" and getattr(exc,"code",None)=="unsafe_inventory_entry" and "--json" in a.args:
            return conflict(exc,private="--private-diagnostics" in a.args)
        if a.action not in ("prepare","questions","close") and not (a.action=="record" and "--batch" in a.args) or "--json" not in a.args:
            raise
        return conflict(exc)


def capture(fn,*args):
    with redirect_stdout(io.StringIO()) as out:
        code = fn(*args)
    return code or 0,json.loads(out.getvalue())


def options(action,args,app):
    modes={"prepare":"Compare a list of {id, claim, plan} questions with --plans-stdin --json. "
                     "Use --session --into NEW --json for separate reader packets. "
                     "Use --session --help or --plans-stdin --help for the respective options.",
           "record":"Use --batch --help to preview or confirm an entire session."}
    p = argparse.ArgumentParser(prog=action,allow_abbrev=False,epilog=modes.get(action))
    p.add_argument("--json",required=True,action="store_true")
    p.add_argument("--brief",action="store_true")
    p.add_argument("--skill-root")
    if action=="prepare" and "--plans-stdin" in args:
        p.add_argument("--plans-stdin",required=True,action="store_true",
                       help="local only, one reader, JSON list of up to 32 {id, claim, plan} objects. "
                            "Returns merged gaps and event IDs without page or write receipts")
        p.add_argument("--progress",action="store_true",help="emit a pending status to stderr before checks")
    elif action=="prepare" and "--session" in args or action=="record" and "--batch" in args:
        p.add_argument("--registered",action="store_true",help="allow registered files for explicitly selected requests only")
        if action=="prepare":
            p.add_argument("--session",required=True,action="store_true")
            p.add_argument("--progress",action="store_true",help="emit a pending status to stderr before checks")
            p.add_argument("--into",metavar="NEW")
        else:
            p.add_argument("--batch",required=True,action="store_true")
            p.add_argument("--author",required=True)
            p.add_argument("--revision",type=int,required=True)
            p.add_argument("--apply",metavar="PLAN_SHA256")
    elif action in (*SHIFT_ACTIONS,"append"):
        p.add_argument("--author",required=action=="append")
        p.add_argument("--revision",type=int)
        p.add_argument("--apply",metavar="PLAN_SHA256")
        if action=="append":
            recovery=p.add_mutually_exclusive_group()
            recovery.add_argument("--resume",metavar="OPERATION_SHA256")
            recovery.add_argument("--cancel",metavar="OPERATION_SHA256",help="cancel an unpublished stage only")
            p.add_argument("--reader")
            p.add_argument("--scratch")
            p.add_argument("--receipt")
            p.add_argument("--report",nargs=2,metavar=("NAME","SHA256"),
                           help="copy one checked private Markdown report instead of appending stdin")
        if action=="recover":
            p.add_argument("--since",required=True,type=int,help="exclusive base revision")
            p.add_argument("--limit",type=int,default=50)
            p.add_argument("--offset",type=int,default=0)
            p.add_argument("--continuation")
            p.add_argument("--decisions-stdin",action="store_true",help="review selected origins before committing event pairs")
        if action=="checkpoint":
            p.add_argument("--scratch",required=True)
            p.add_argument("--receipt",required=True,help="receipt of this reader's store scratch")
            p.add_argument("--reader",required=True)
            p.add_argument("--edition",required=True,help="reviewed external source version")
            mode=p.add_mutually_exclusive_group(required=True)
            mode.add_argument("--remember",nargs=2,metavar=("NAME","SHA256"))
            mode.add_argument("--limit",type=int)
            p.add_argument("--access",choices=("allowed","blocked","unknown"),default="unknown")
            p.add_argument("--fresh-since")
            p.add_argument("--inspect-extension",action="store_true",help="verify a previously created, unmodified working copy")
    elif action=="questions":
        mode=p.add_mutually_exclusive_group()
        mode.add_argument("--ask",action="store_true")
        mode.add_argument("--show",metavar="QUESTION")
        mode.add_argument("--link",metavar="QUESTION")
        p.add_argument("--claim")
        p.add_argument("--person",action="append",default=[])
        p.add_argument("--author")
        p.add_argument("--revision",type=int)
        p.add_argument("--apply",metavar="PLAN_SHA256")
    elif action=="open":
        p.add_argument("--private-diagnostics",action="store_true",
                       help="owner only, include the relative path of a refused in-case inventory input")
        p.add_argument("--apply")
        p.add_argument("--into",type=app.checked_path)
        p.add_argument("--group")
        p.add_argument("--tree")
        p.add_argument("--registered",action="store_true")
        p.add_argument("--defer-excluded-tree",action="store_true")
        p.add_argument("--snapshot-dir",type=app.checked_path)
        p.add_argument("--snapshot",nargs=3,metavar=("SQLITE","SHA256","CASE"))
        p.add_argument("--catalog",nargs=3,metavar=("OLD","SHA256","NEW"))
    elif action=="migrate-log":
        p.add_argument("--revision",type=int,required=True)
        p.add_argument("--author",required=True)
        p.add_argument("--skip-line",type=int,action="append",default=[])
        p.add_argument("--history-only-line",type=int,action="append",default=[],metavar="N",
                       help="review a blocked or unread CSV row as history only, without creating an access hold")
        p.add_argument("--apply",metavar="PLAN_SHA256")
    elif action in ("close","handoff"):
        p.add_argument("--since",type=int,help="exclusive shift base revision")
        p.add_argument("--shift-stdin",action="store_true",help="review tasks, pages and scratch from a private JSON manifest")
        if action=="close":
            p.add_argument("--revision",type=int)
            p.add_argument("--export",type=app.checked_path)
            p.add_argument("--review-shift",metavar="SHA256")
        else:
            p.add_argument("--closed-with",metavar="RECEIPT_SHA256")
    elif action=="resume":
        p.add_argument("--receipt",nargs=3,required=True,metavar=("FILE","SHA256","DESTINATION"))
    else:
        p.add_argument("--claim",required=action=="record")
        p.add_argument("--registered",action="store_true",help="also verify explicitly pinned claim materials")
        if action=="prepare":
            p.add_argument("--page",type=int,default=1)
            p.add_argument("--revision",type=int,help="revision of page one")
            p.add_argument("--review",help="review_sha256 of page one")
            p.add_argument("--inventory-sha256",help="inventory digest of page one")
            p.add_argument("--seen",action="append",default=[],help="one receipt per previous page, in order")
            p.add_argument("--plan-stdin",action="store_true")
            p.add_argument("--also",action="append",default=[])
        if action=="record":
            p.add_argument("--seen",action="append",default=[])
            p.add_argument("--author",required=True)
            p.add_argument("--review",required=True)
    opt = p.parse_args(args)
    if action in ("close","handoff") and opt.since is None and (opt.shift_stdin or getattr(opt,"review_shift",None)):
        p.error("specify --since when reviewing a shift")
    if action=="open" and ((opt.group or opt.tree or opt.registered or opt.defer_excluded_tree) and not opt.into or
            opt.into and (opt.snapshot or opt.snapshot_dir or opt.catalog)):
        p.error("use group/tree only with --into and snapshots only for an active case")
    return opt


def refresh_index(r,app,*,check_sources=None):
    idx = app.load("local_index",r.ROOT)
    idx.check_disk()
    path = idx.CACHE/"catalog.sqlite"
    with redirect_stdout(io.StringIO()):
        if check_sources is None and not os.path.lexists(idx.CACHE):
            idx.private(idx.CACHE)
            idx.initialize_catalog(path,None)
        else:
            app.check_folder(idx.CACHE)
            if not path.is_file() or path.is_symlink() or path.stat().st_nlink!=1:
                raise ValueError("review missing or unsafe index")
            with closing(idx.open_private_db(path,"rw")) as db:
                idx.refresh(db,check_sources=check_sources)


def verified_index(r,app,guards=None):
    return app.load("onboard_check",r.ROOT).index_status(r,app,guards=guards)["verified"]


def after_write(r,app,recheck,report):
    """The primary write is committed. Never create or repair a missing catalog here."""
    if not os.path.lexists(r.ROOT/".local-index"):
        return True
    def stable(db):
        recheck()
        if r.revision(db)!=report["revision"]:
            raise ValueError("revision changed after write")
    try:
        with closing(r.connect(r.DB,write=True)) as db:
            # Keep the primary revision fixed through the secondary commit.
            db.execute("begin immediate")
            stable(db)
            def check_sources(inputs):
                stable(db)
                current = r.verify_documents(db,set(),live=False)
                if (any(current.get(key)!=digest for key,digest in inputs.items())
                        or (current.keys() & r.REGISTERS.keys()) - inputs.keys()):
                    raise ValueError("unapproved index source")
            refresh_index(r,app,check_sources=check_sources)
            verified = verified_index(r,app)
            stable(db)
    except (OSError,ValueError,sqlite3.Error,csv.Error,KeyError,TypeError):
        verified = False
    report["index_verified"] = verified
    if not verified:
        report.update(ready=False,next_action="check_index")
    return verified


class QuestionScope(ValueError):
    code="question_scope"

    def __init__(self,reason,item,positions=()):
        super().__init__("review search subjects")
        self.details=dict(reason=reason,item=item,person_positions=list(positions),
                          question_argv=["research","questions","--json"])


def check_questions(r,db,requests):
    """Negative precheck only. Verify the two active register heads before any archive read."""
    reg={}
    for key,kind in r.REGISTERS.items():
        if kind not in ("people","claims"):
            continue
        head=r.head(db,key)
        if not head:
            continue
        version,digest=head
        body,=db.execute("select body from versions where id=?",(version,)).fetchone()
        if r.sha(body)!=digest or r.read(key,exact=True)!=body:
            raise ValueError("inventory and verified store disagree")
        reg[kind]=[(key,version,n,row) for n,row in r.boundary["register_records"](kind,body)]
    people=r.review["persons"](reg)
    claims={row["claim_id"].strip():set(r.review["split_ids"](row,"subject_person_ids"))
            for *_,row in reg.get("claims",())}
    for item,req in enumerate(requests,1):
        subjects=claims.get(req["claim"])
        if subjects is None:
            raise QuestionScope("unknown_claim",item)
        if req.get("plan") is None:
            continue
        selected=req["plan"]["people"]
        for known,reason in ((people,"unknown_person"),(subjects,"subject_mismatch")):
            positions=[i for i,k in enumerate(selected,1) if k not in known]
            if positions or not selected:
                raise QuestionScope(reason,item,positions)


def reviewed_question(r,db,reg,claim,plan,*,compact=False,scans=None):
    rows=[v for _,_,_,v in reg.get("claims",[]) if v["claim_id"].strip()==claim]
    if len(rows)!=1:
        raise ValueError("unknown claim")
    ids,result=r.review["check"](db,plan,r.events,r.UNSAFE_CARD,reg,scans=scans)
    r.events["bind_log_candidates"](db,reg,result,r.review,plan["resource"])
    if not ids or not ids<=set(r.review["split_ids"](rows[0],"subject_person_ids")):
        raise ValueError("review search subjects")
    if compact:
        # Defer the exact scope calculation until all local holds are known.
        return result
    coverage=None if result["restrictions"] else r.review["numeric_coverage"](db,plan)
    result.update(numeric_coverage=coverage,access_checked=False,network_authorized=False)
    return result


def review_plan(r,claim,revision,brief,plan):
    with closing(r.connect(r.DB)) as db:
        db.execute("begin")
        if r.revision(db)!=revision:
            raise ValueError("changed plan revision")
        reg = r.review["registers"](db,r.boundary,r.REGISTERS)
        result=reviewed_question(r,db,reg,claim,plan)
        coverage=result["numeric_coverage"]
    if brief:
        result = dict(decision=result["decision"],matches=len(result["matches"]),
            restrictions=len(result["restrictions"]),register_candidates=len(result["register_candidates"]),
            unassigned_candidates=len(result["unassigned_candidates"]),
            historical_warnings=result["historical_warnings"])
        if coverage is not None:
            coverage = {key:len(value) for key,value in coverage.items()}
    result.update(numeric_coverage=coverage,access_checked=False,network_authorized=False)
    return plan,result


def research(a,action,r,app,guard,report,finish,policy_sha256):
    workspace = r.workspace_id()
    def check():
        guard()
        if r.workspace_id()!=workspace:
            raise ValueError("reviewed workspace changed")
    if action=="migrate-log":
        migration = app.load("search_once",r.ROOT)
        result,step,code = migration.migrate_log(a,r,check,workspace,report["compatibility"],policy_sha256)
        report.update(result)
        return finish(step,code)
    local = app.load("local_first",r.ROOT)
    scoped = SimpleNamespace(load=app.load,recheck=check,check_folder=app.check_folder)
    page = getattr(a,"page",1)
    if action=="prepare":
        if (page<1 or page==1 and (a.seen or a.review is not None or a.inventory_sha256 is not None)
                or page>1 and (a.brief or a.revision is None or not a.review or len(a.seen)!=page-1
                               or len(set(a.seen))!=len(a.seen))):
            return stopped("incomplete_page_chain")
    if action=="prepare":
        scoped.scope_revision=a.scope_revision
    if getattr(a,"also",None):
        claims = [a.claim,*a.also]
        invalid=check_claim_batch(a)
        if invalid:
            return invalid
        if page!=1 or a.plan_stdin or not a.brief:
            raise ValueError("use --brief and up to 32 distinct claims without a search plan")
        batch = local.run(SimpleNamespace(claims=claims,limit=5,offset=0,registered=a.registered),r,scoped)
        if a.revision is not None and batch[0]["revision"]!=a.revision:
            return stopped("revision_changed",batch[0]["revision"])
        report.update(batch=batch,revision=batch[0]["revision"],details_omitted=True)
        if any("human_scan_review" in row["gaps"] for row in batch):
            return finish("human_scan_review",2)
        if any(row["next_step"]=="verify_artifact_hash" for row in batch):
            return finish("verify_artifact_hash",2)
        return finish("review_individual_claims",0)
    pins = [] if a.registered else None
    probe = local.run(SimpleNamespace(claim=a.claim,limit=5,offset=5*(page-1),bind_inventory=True,
                                      registered=a.registered),r,scoped,pin_selection=pins)
    page_digests = probe.pop("page_digests")
    revision = probe["revision"]
    if action=="prepare":
        if a.revision is not None and a.revision!=revision:
            return stopped("revision_changed",revision)
        if a.inventory_sha256 is not None and probe["inventory_sha256"]!=a.inventory_sha256:
            return stopped("inventory_changed",revision)
    report.update(revision=revision,local_evidence=local.brief(probe) if a.brief else probe)
    def revalidate():
        check()
        inventory = local.inventory_snapshot(r,scoped,pins)
        if r.sha(json.dumps(inventory,sort_keys=True).encode())!=probe["inventory_sha256"]:
            raise ValueError("reviewed inventory changed")
        if r.workspace_id()!=workspace:
            raise ValueError("reviewed workspace changed")
    binding = [workspace,revision,a.claim,probe["inventory_sha256"],probe["evidence_sha256"],report["compatibility"],policy_sha256]
    review = r.sha(json.dumps(binding,sort_keys=True).encode())
    pages = max(1,(max(probe["counts"].values())+4)//5)
    def receipt(number):
        return r.sha(json.dumps([review,number,page_digests[number-1]]).encode())
    report.update(pages=pages,page=page)
    if action=="prepare":
        if a.plan_stdin:
            review = r.sha(json.dumps(binding+[a.plan],sort_keys=True).encode())
        if page>1 and review!=a.review:
            return stopped("review_changed",revision)
        if page>pages or a.seen!=[receipt(n) for n in range(1,page)]:
            return stopped("incomplete_page_chain",revision)
        if a.plan_stdin:
            _,plan = review_plan(r,a.claim,revision,a.brief,a.plan)
            report["repeat_check"] = plan
        # Reporting a page is a new trust boundary even without --plan-stdin.
        # Registered reads without a plan were already rechecked by local_first.
        if a.plan_stdin or not a.registered:
            revalidate()
        with closing(r.connect(r.DB)) as latest:
            current=r.revision(latest)
            if current!=revision:
                return stopped("revision_changed",current)
        def bind_page():
            pin=receipt(page)
            report.update(review_sha256=review,page_sha256=pin)
            if page<pages:
                cmd=["research","prepare","--claim",a.claim,"--json","--page",str(page+1),
                     "--revision",str(revision),"--review",review,"--inventory-sha256",probe["inventory_sha256"]]
                if a.registered:
                    cmd.append("--registered")
                if a.plan_stdin:
                    cmd.append("--plan-stdin")
                for seen in [*a.seen,pin]:
                    cmd.extend(["--seen",seen])
                report["next_page_argv"]=cmd
                if a.skill_root is not None:
                    report["reuse_skill_root"]=True
        if a.plan_stdin and (plan["restrictions"] or plan["decision"]=="unavailable"):
            return finish("review_restrictions",2)
        if "human_scan_review" in probe["gaps"]:
            return finish("human_scan_review",2)
        if probe["next_step"]=="verify_artifact_hash":
            return finish("verify_artifact_hash",2)
        if a.plan_stdin:
            if plan["decision"]!="new" or (plan["numeric_coverage"] or {}).get("reviewed"):
                if not a.brief:
                    bind_page()
                    report["repeat_reason_required"]=True
                return finish("review_possible_repeat",2)
        if not a.brief:
            bind_page()
        if a.brief:
            return finish("review_full_page",0)
        return finish("review_all_pages" if pages>1 else probe["next_step"],0)
    if "human_scan_review" in probe["gaps"]:
        return finish("human_scan_review",2)
    if probe["next_step"]=="verify_artifact_hash":
        return finish("verify_artifact_hash",2)
    raw = sys.stdin.read(2**20+1)
    check()
    if len(raw)>2**20:
        raise ValueError("event too large")
    try:
        request = json.loads(raw,object_pairs_hook=r.unique_object)
        card = request["card"]
        r.validate_payload(card,True)
        r.events["History"]().validate(None,card,2**63,r.UNSAFE_CARD,r.boundary,structure_only=True)
        event, = card["searches"]
    except (ValueError,TypeError,KeyError,RecursionError,OverflowError):
        return stopped("invalid_search_packet",revision)
    if r.review["inconsistent_blocker"](event,request):
        return stopped("inconsistent_blocker",revision)
    plan = {key:event[key] for key in r.review["PLAN"].union(r.review["SCOPE"]) if key in event}
    if a.review!=review:
        review = r.sha(json.dumps(binding+[plan],sort_keys=True).encode())
    if a.review!=review or (pages>1 or a.seen) and a.seen!=[receipt(n) for n in range(1,pages+1)]:
        return finish("repeat_local_review",2)
    with closing(r.connect(r.DB)) as db:
        db.execute("begin")
        if r.revision(db)!=revision:
            return finish("revision_changed",2)
        reg = r.review["registers"](db,r.boundary,r.REGISTERS)
        claim, = [row for _,_,_,row in reg["claims"] if row["claim_id"].strip()==a.claim]
        subjects = set(r.review["split_ids"](claim,"subject_person_ids"))
        if not event["people"] or not set(event["people"])<=subjects:
            return finish("review_search_subjects",2)
        _,history = r.review["check"](db,plan,r.events,r.UNSAFE_CARD,reg)
        if history["restrictions"] or history["decision"]=="unavailable":
            return finish("review_restrictions",2)
        covered = r.review["numeric_coverage"](db,plan)
        if (history["decision"]!="new" or (covered or {}).get("reviewed")) and not event.get("repeat_reason"):
            return finish("justify_repeat",2)
    check()
    _,written = capture(app.load("search_once",r.ROOT).main,
        ["--json","--revision",str(revision),"--author",a.author],r,app,revalidate,request,a.claim)
    report.update(revision=written["revision"],recorded=True,live_csv_changed=False)
    return finish("export_and_reconcile",0)


def close_project(a,r,app,report,rev,pending,check,finish):
    handoff=app.load("shift_handoff",r.ROOT)
    guards=app.load("shift",r.ROOT)
    details=digest=last_check=None
    if a.since is not None:
        try:
            details,digest,last_check=handoff.collect(a,r,app,check,a.shift_policy,expected=rev,guards=guards)
        except (ValueError,OSError,sqlite3.Error,RecursionError,KeyError,TypeError):
            return finish("review_shift_inputs",2)
        if details.get("reading_holds"):
            report.update(blocked_searches=details["blocked_searches"],closed=False,
                          reading_queue_argv=details["reading_queue_argv"])
            return finish("human_reading_required",2)
        if a.revision is not None and digest!=a.review_shift:
            return finish("review_changed_handoff",2)
        report.update(handoff=details,handoff_sha256=digest,research_complete=False)
    def stable():
        check()
        with closing(r.connect(r.DB)) as db:
            if r.revision(db)!=rev:
                raise ValueError("revision changed")
    if a.export and not report["active_case"]:
        return finish("standalone_documents_use_store_backup",2)
    if a.revision is None:
        report["append_argv"] = ["--revision",str(rev)]
        if digest:
            report["append_argv"].extend(["--review-shift",digest])
        return finish("review_close",0)
    if a.revision!=rev:
        return stopped("revision_changed",rev)
    if a.export:
        app.load("onboard",r.ROOT).checked_output(str(a.export),r,app)
    stable()
    r.private(r.ARCH)
    workspace=r.workspace_id()
    with closing(r.connect(r.DB)) as db, redirect_stdout(io.StringIO()):
        if details is None:
            dbpin=handoff.database(db,r,guards)
            retired=set(r.checked_retired_paths(db)) | r.check_document_paths(db,check_eligibility=True)
        path,backup_digest = r.backup(db)
    report.update(backup_verified=handoff.backup_matches(r,app,path.name,backup_digest),backup_sha256=backup_digest,
                  external_materials_included=False)
    if not a.brief:
        report["backup"] = str(path)
    if getattr(a,"effects",None) is not None:
        a.effects.update(backup_created=True,backup_sha256=backup_digest)
    stable()
    if not report["backup_verified"]:
        return finish("check_backup",2)
    refresh_index(r,app)
    stable()
    if a.export:
        report["index_verified"] = verified_index(r,app)
        if not report["index_verified"]:
            return finish("check_index",2)
        def published(log_digest):
            report["export_created"]=True
            report["export_sha256"]=log_digest
            if getattr(a,"effects",None) is not None:
                a.effects.update(export_created=True,recheck_export=True)
        with redirect_stdout(io.StringIO()):
            r.case_format["run"](["export",str(a.export)],r,app,recheck=stable,on_publish=published)
        stable()
    try:
        with ExitStack() as hold:
            report["backup_verified"]=handoff.backup_matches(r,app,path.name,backup_digest,hold=hold)
            if not report["backup_verified"]:
                raise ValueError("snapshot unavailable")
            # Inventory may change while hashing the backup, without a new revision.
            index_guards=[]
            report["index_verified"] = verified_index(r,app,index_guards)
            if details is None:
                check()
                handoff.final_store(r,guards,workspace,rev,dbpin,retired,index_guards,
                                    getattr(a,"scan_observations",()))
            elif pending:
                last_check(index_guards)
    except (OSError,ValueError,sqlite3.Error) as exc:
        report.pop("handoff",None)
        report.update(closed=False,ready=False,backup_verified=False,index_verified=False)
        if isinstance(exc,guards.Refused) or str(exc).startswith("drift total="):
            return finish("review_changed_handoff",2)
        return finish("check_backup",2)
    if not report["index_verified"]:
        report.pop("handoff",None)
        return finish("check_index",2)
    if pending:
        report["export_steps"] = ["verify_new_export_against_skill_registers" if a.export else
                                  "export_to_new_directory","review_and_reconcile_csv",
                                  "rebuild_skill_snapshot","reopen_with_verified_snapshot"]
    report.update(ready=not pending,closed=not pending)
    if details and (not pending or hasattr(a,"shift_manifest")):
        try:
            handoff.publish(a,r,app,report,path,details,digest,last_check)
        except (OSError,ValueError,sqlite3.Error):
            report.pop("handoff",None)
            report.update(ready=False,closed=False,backup_verified=False,index_verified=False)
            return finish("review_changed_handoff",2)
    return finish("reconcile_export" if pending else "closed",2 if pending else 0)


def lifecycle(action,args,r,app,recheck,*,plan=None,shift_manifest=None,on_open=None,expected_visit_pin=None,
              shift_id=None,effects=None,index_checks=None):
    a = options(action,args,app)
    if shift_manifest is not None:
        if action!="close" or not a.shift_stdin:
            raise ValueError("unexpected shift manifest")
        a.shift_manifest=shift_manifest
        a.shift_id=shift_id
        a.effects=effects
    shifted=getattr(a,"session",False) or getattr(a,"batch",False) or getattr(a,"plans_stdin",False)
    if action=="prepare" and not shifted and not (a.claim or "").strip():
        return stopped("manual_claim_link_required")
    if action=="prepare" and not shifted and a.plan_stdin:
        if plan is None:
            plan,problems=read_plan(r)
            if plan is None:
                return stopped("invalid_plan",**problems)
        a.plan=plan
    def isolated_log():
        _,existing,groups = app.load("register_sync",r.ROOT).discover(r,app)
        if not existing or not r.case_format["REQUIRED"].issubset(groups.get("registers",())):
            raise ValueError("complete active case required")
    if action=="migrate-log":
        isolated_log()
    compat = app.load("skill_changes",r.ROOT)
    info,same_skill = compat.reviewed(a.skill_root,r,app)
    report = dict(schema=1,ready=False,local_ready=False,network_authorized=False,
                  kinship_verified=False,coverage_complete=False,compatibility=info)
    def finish(step,code):
        recheck()
        if action=="resume":
            compat.recheck_contract(info,a.skill_root,r,app)
        report["next_action"] = step
        print(r.search_json(report,sort_keys=True))
        return code
    def recheck_policy():
        if action in ("record","prepare","questions","migrate-log","close","open","handoff","append",*SHIFT_ACTIONS):
            app.load("agent_link",r.ROOT).recheck_instructions(r,app,policy["review_sha256"])
    def check(*,expected_archive=None):
        recheck()
        if action=="migrate-log":
            isolated_log()
        recheck_policy()
        if not same_skill():
            raise ValueError("skill changed during operation")
        actual=app.manifest(r)
        if expected_archive is not None and actual!=expected_archive:
            raise ValueError("reviewed inventory changed")
        if r.read(app.MARK,exact=True)!=actual:
            raise ValueError("baseline changed")
    if action=="resume":
        state = app.load("onboard_check",r.ROOT).check(r,app,*a.receipt)
        compatible = compat.allows_local(info)
        report.update(text_summary=state["text_summary"],text_coverage=state["text_coverage"])
        report.update(document_links=state["document_links"],ready_scope=state["ready_scope"])
        if not a.brief:
            report["relocated_references"] = state["relocated_references"]
        report.update(status=state["status"],progress=state["progress"],manual_review=len(state["manual_review"]) if a.brief else state["manual_review"],
                      ready=state["ready"] and compatible,local_ready=state["local_ready"],
                      local_work_ready=state["local_work_ready"] and compatible,
                      place_work_ready=state["place_work_ready"] and compatible,
                      optional_review=state["optional_review"],
                      attention=state["attention"],transfer_verified=state["transfer_verified"],
                      exclusion_summary=state["exclusion_summary"],
                      recovery_plan=state["plan"],receipt_verified=state["ready"],
                      receipt_digest_verified=True,all_copies_matched=(
                          state["progress"]["matched"]==state["progress"]["copied"]
                          and not state["destination_changes"] and not state["source_changes"]))
        if state["ready"] and not report["ready"]:
            return finish(info["next_action"],2)
        return finish(state["next_action"],0 if state["ready"] else 2)
    policy = app.load("agent_link",r.ROOT).inspect_instructions(r,app)
    visit_pin = r.sha(json.dumps([policy["review_sha256"],info],sort_keys=True).encode())
    if expected_visit_pin is not None and visit_pin!=expected_visit_pin:
        return finish("review_instruction_or_skill_change",2)
    if action in ("open","checkpoint"):
        report["checkpoint_adapter"]=compat.checkpoint_adapter(info)
    if action=="open":
        report["environment_review"] = app.load("agent_link",r.ROOT).portability(r,info.get("version"),app.KIT_VERSION)
        report["instruction_review"] = policy if not a.brief else {
            k:policy[k] for k in ("managed","conflict","conflicts","launcher_present","launcher_executed",
                                   "next_action","update_available")}
    if not compat.allows_local(info):
        return finish(info["next_action"],2)
    if policy["conflict"]:
        if action!="open":
            report["instruction_conflicts"] = policy["conflicts"]
        return finish("review_instruction_conflicts",2)
    if action in ("open","close"):
        destination = a.export if action=="close" else a.into or (app.checked_path(a.catalog[2]) if a.catalog else None)
        if destination and compat.protected_output(destination,app,a.skill_root):
            return finish("choose_destination_outside_skill",2)
    if action=="open":
        report["optional_skills_argv"] = ["project","helpers","--json"]
    if action=="open" and (a.into or not os.path.lexists(r.ROOT/app.MARK)):
        if not a.into and (a.apply or a.catalog or a.snapshot or a.snapshot_dir):
            return finish("choose_new_destination",2)
        options_in = ["--json"]+(["--brief"] if a.brief else [])
        if a.registered:
            options_in.append("--registered")
        if a.defer_excluded_tree:
            options_in.append("--defer-excluded-tree")
        for name in ("into","apply","group","tree"):
            value = getattr(a,name)
            if value is not None:
                options_in.extend(["--"+name,str(value)])
        def guard():
            recheck()
            recheck_policy()
            if not same_skill():
                raise ValueError("skill changed during migration")
        code,result = capture(app.load("intake",r.ROOT).main,options_in,r,app,guard,visit_pin)
        report.update(result)
        if result.get("place_work_ready"):
            report["destination_places_argv"] = ["project","places","--discover","--documents","--brief","--json"]
        if a.brief:
            report.pop("optional_skills_argv",None)
            report["optional_skills_after_full_preview"] = True
        elif result.get("selected_group") is not None:
            report["optional_skills_argv"].extend(["--group",result["selected_group"]])
        # Keep follow-up previews under the same instruction and skill checks.
        def guarded_preview(argv):
            if not argv or argv[0]!="start":
                return argv
            options = argv[1:]
            if "--into" not in options:
                options = ["--into","NEW_DIRECTORY",*options]
            if a.skill_root is not None:
                options += ["--skill-root",a.skill_root]
            return ["project","open",*options]
        if result["next_action"]=="review_then_apply":
            report.pop("next_argv",None)
            report["append_argv"] = ["--apply",result["plan_sha256"]]
        elif report.get("next_argv"):
            report["next_argv"] = guarded_preview(report["next_argv"])
        if report.get("tree_options"):
            report["tree_options"] = [guarded_preview(argv) for argv in report["tree_options"]]
        if report.get("local_ready") and report.get("cards_v2") and report.get("revision") is not None:
            report["destination_history_argv"] = ["research","migrate-log","--revision",str(report["revision"]),
                                                  "--author","LOCAL","--json","--brief"]
        return finish(result["next_action"],code)
    if action=="prepare" or shifted:
        # Reject malformed scopes cheaply. No authorization or packet follows
        # from this precheck. Valid requests still run the full verified path.
        if shifted and plan is None:
            plan=app.load("research_session",r.ROOT).read_input(a,r,app.load)
            if plan is None:
                return 2
        requests=plan[0] if shifted else [
            dict(claim=key,plan=getattr(a,"plan",None)) for key in [a.claim,*a.also]]
        recheck()
        with closing(r.connect(r.DB)) as db:
            db.execute("begin")
            r.schema_contract(db)
            a.scope_revision=r.revision(db)
            if getattr(a,"revision",None) is not None and a.revision!=a.scope_revision:
                return stopped("revision_changed",a.scope_revision)
            check_questions(r,db,requests)
            db.check_paths()
    check()
    if action=="handoff":
        return app.load("shift_handoff",r.ROOT).run(a,r,app,check,visit_pin,report,finish)
    if action=="close":
        a.shift_policy=visit_pin
    if action in (*SHIFT_ACTIONS,"append"):
        return app.load("shift",r.ROOT).run(action,a,r,app,check,report,finish,visit_pin)
    if shifted or action=="questions":
        module=app.load("research_session" if shifted else "research_questions",r.ROOT)
        return module.run(a,r,app,check,report,finish,policy["review_sha256"],plan)
    if action in ("prepare","record","migrate-log"):
        return research(a,action,r,app,check,report,finish,policy["review_sha256"])
    sync = app.load("register_sync",r.ROOT)
    scan,existing,groups = sync.discover(r,app)
    report.update(register_sets=len(groups),active_case="registers" in groups)
    if action=="open":
        report["register_inventory"] = sync.overview(scan,groups)
        report["places_argv"] = ["project","places","--discover","--brief","--json"]
    if not r.case_format["REQUIRED"].issubset(groups.get("registers",())):
        report["active_case"] = False
        if (existing and not getattr(a,"apply",None) and not (set(groups)-{"registers"})
                and not scan["excluded_groups"]):
            with closing(r.connect(r.DB)) as db:
                db.execute("begin")
                with redirect_stdout(io.StringIO()):
                    r.verify_snapshot(db,True)
                places,invalid = app.load("place_cards",r.ROOT).cards(db,r,scan)
                if not r.validate_case(db) and (r.extended_format(db) or places):
                    report.update(mode="documents_only",place_work_ready=True,revision=r.revision(db),
                                  historical_places=dict(cards=len(places),invalid=invalid,person_required=False),
                                  places_argv=["project","places","--discover","--documents","--brief","--json"])
                    db.check_paths()
                    check()
                    if action=="close":
                        db.rollback()
                        return close_project(a,r,app,report,report["revision"],False,check,finish)
                    return finish("review_place_sources",0)
        report["next_argv"] = ["project","open","--json","--into","NEW_DIRECTORY"]
        return finish("select_complete_case",2)
    sync_args = ["--group","registers","--json"]
    if action=="open" and a.apply:
        sync_args.extend(["--apply",a.apply])
    def verified_case(db,files,rev,observations):
        a.scan_observations=observations
        # The drift check verified SQLite, FTS and the archive in this exact
        # transaction. Independently enumerate and hash live documents again.
        r.check_pending_repair(db)
        baseline=sorted(db.execute("select b.path,v.digest from baseline b join versions v using(id)"))
        check(expected_archive=r.sha(json.dumps(baseline).encode()).encode())
        retired=set(r.checked_retired_paths(db)) | r.check_document_paths(db,check_eligibility=True)
        r.verify_documents(db,retired)
        if action=="open":
            if on_open is not None:
                on_open(db,files,rev,retired)
            place_cards = app.load("place_cards",r.ROOT)
            places,invalid = place_cards.cards(db,r,scan)
            report["historical_places"] = dict(cards=len(places),invalid=invalid,person_required=False)
            fmt = r.case_format
            _,conversion = fmt["relationships"](files[fmt["RELATIONS"]],r.boundary)
            if conversion["corrected"] or conversion["agent_tasks"]:
                report["relationships"] = dict(projected=conversion["corrected"],reversed=conversion["reversed"],
                    live_csv_changed=False,normalized_on_export=True,
                    agent_tasks=len(conversion["agent_tasks"]) if a.brief else conversion["agent_tasks"])
            history = list(r.boundary["register_records"]("log",files["search-log.csv"]))
            if history:
                report["history_rows"] = len(history)
                report["history_preview_argv"] = ["research","migrate-log","--json","--brief",
                                                  "--revision",str(rev),"--author","LOCAL"]
    discovery = None if action=="open" and a.apply else (scan,existing,groups)
    code,state = capture(sync.main,sync_args,r,app,check,visit_pin if action=="open" else None,discovery,verified_case)
    def reading_stop():
        report.update(revision=state["revision"],closed=False,blocked_searches=state["blocked_searches"],
                      reading_queue_argv=state["reading_queue_argv"],
                      pending_search_exports=state["pending_search_exports"])
        return finish("human_reading_required",2)
    if state["next_action"]=="human_reading_required":
        return reading_stop()
    if state["written"]:
        report.update(written=True,revision=state["revision"])
        if "index_verified" in state:
            report["index_verified"] = state["index_verified"]
    if code or not state["ready"]:
        if state["next_action"]=="revision_changed":
            if action=="close":
                return stopped("revision_changed",state["revision"])
            report.update(revision=state["revision"])
            return finish("revision_changed",2)
        if action=="close" and state["next_action"] in {
                "review_store_drift","review_then_apply","review_store_import_loss"}:
            return stopped("inventory_changed",state.get("revision"),sync_next_action=state["next_action"],
                           drift=state.get("drift",{}))
        report["sync"] = {k:state[k] for k in ("next_action","plan_sha256","revision","drift") if k in state}
        if state["plan_sha256"] and not code:
            report["append_argv"] = ["--apply",state["plan_sha256"]]
        return finish(state["next_action"],2)
    if state["written"]:
        code,state = capture(sync.main,["--group","registers","--json"],r,app,check,None,None,verified_case)
        if state["next_action"]=="human_reading_required":
            return reading_stop()
        if code or not state["ready"]:
            if state["next_action"]=="revision_changed":
                report.update(current_revision=state["revision"])
                return finish("revision_changed",2)
            return finish("check_reconciliation",2)
    rev = state["revision"]
    pending = state["pending_search_exports"]
    report.update(revision=rev,pending_search_exports=pending,cards_v2=state["cards_v2"])
    if action=="close":
        report.update(local_ready=True)
        return close_project(a,r,app,report,rev,pending,check,finish)
    def stable():
        check()
        with closing(r.connect(r.DB)) as db:
            if r.revision(db)!=rev:
                raise ValueError("revision changed")
    report.update(local_ready=True)
    report["index_verified"] = verified_index(r,app,index_checks)
    if a.snapshot_dir:
        app.check_folder(a.snapshot_dir)
        r.boundary["location"](a.snapshot_dir)
        if (a.snapshot_dir.is_relative_to(r.ROOT) or
                any(os.path.lexists(p/key) for p in (a.snapshot_dir,*a.snapshot_dir.parents)
                    for key in (app.MARK,".research-store",".local-index",".research-archive")) or
                (a.snapshot and Path(a.snapshot[0]).parent!=a.snapshot_dir)):
            raise ValueError("select an external snapshot folder")
        choices = sorted(x.name for x in a.snapshot_dir.iterdir()
                         if x.suffix==".sqlite" and not x.is_symlink() and x.is_file())
        report["snapshot_candidates"] = len(choices)
        if not a.snapshot:
            return finish("select_snapshot_and_review_sha256",2)
    if a.snapshot:
        path,pin,case = a.snapshot
        try:
            _,result = capture(app.load("skill_db",r.ROOT).main,[path,pin,"--case",case,"--json"],r,app,stable)
        except (ValueError,OSError):
            report["snapshot_verified"] = False
            return finish("check_snapshot_pin_schema_and_rebuild_from_csv",2)
        report["snapshot_verified"] = result["revision"]==rev
    if a.catalog:
        old,pin,new = a.catalog
        scoped = SimpleNamespace(**vars(app))
        scoped.recheck = stable
        _,result = capture(app.load("catalog",r.ROOT).main,["refresh",old,pin,new,"--json"],r,scoped)
        report["catalog"] = result
    try:
        links = app.load("relink",r.ROOT).inspect(r,app,registered=True)
    except r.InventoryRefusal as exc:
        commit=dict(written=True,revision=rev) if report.get("written") else {}
        return conflict(exc,private=a.private_diagnostics,commit=commit)
    if not r.review["scans_unchanged"](getattr(a,"scan_observations",())):
        return finish("inventory_changed",2)
    stable()
    counts = links["counts"]
    report["links"] = dict(counts)
    report["claim_status"] = links["claim_status"]
    review = links["file_review"]
    readings = links["reading_states"]
    stale = readings.get("stale_reading",0)+readings.get("invalid_review_record",0)
    requires = review.get("review_local_reference",0) + review.get("broken_pin_or_conflict",0)
    report["material_status"] = dict(verified=review.get("verified_bytes",0),
        references=review.get("reference_only",0), requires_review=requires,
        shared_source_reviews=links["review_shared_sources"], integrity_checked=True,
        complete=not (requires or links["review_shared_sources"] or stale), research_coverage="not_assessed",
        human_readings=readings,stale_decisions=stale,
        reviewed_scans_needing_replacement=readings.get("unclear",0)+readings.get("unreadable",0),
        kinship="not_assessed")
    report["migration_argv"] = ["project","migrate","--session","--json","--brief"]
    report["byte_coverage"] = links["byte_coverage"]
    report["file_review"] = links["file_review"]
    report["review_shared_sources"] = links["review_shared_sources"]
    report["migration_receipt_present"] = os.path.lexists(r.ROOT/".krk-migration.json")
    report.update(snapshot_status="verified" if report.get("snapshot_verified") else "not_selected",
                  catalog_refreshed=bool(a.catalog),
                  compare_plans_argv=["research","prepare","--plans-stdin","--json"],
                  compare_plans_input=["id","claim","plan"],
                  before_search_argv=["research","prepare","--claim","CLAIM_ID","--plan-stdin","--json"],
                  close_argv=["project","close","--json"])
    if counts["registered_bytes_verified"] or counts["component_sets"]:
        report["registered_claim_argv"] = ["lookup","--claim","CLAIM_ID","--registered"]
    if pending and on_open is None:
        return finish("reconcile_export",2)
    changed = any(counts[key] for key in ("registered_missing","registered_changed","snapshots_missing",
                                         "snapshots_changed","snapshots_invalid","components_missing",
                                         "components_conflicting","malformed_component_sets"))
    need_review = links["review_shared_sources"] or requires or stale
    if changed or need_review or counts["conflict"] or counts["invalid_digest"]:
        report["recovery_argv"] = ["project","relink","--recover","--json"]+(["--brief"] if a.brief else [])
        report["review_argv"] = ["project","relink","--investigate","--brief","--json"]
        report["repair_preview_argv"] = ["project","repair","--request","FILE","SHA256","--json"]
    if requires:
        report["match_preview_argv"] = ["project","reconcile","--json","--brief"]
    if changed:
        return finish("review_changed_material_pins",2)
    if counts["conflict"] or counts["invalid_digest"]:
        return finish("review_link_conflicts",2)
    if not report["index_verified"]:
        return finish("refresh_index",0)
    if need_review:
        return finish("review_document_links",0)
    if pending:
        return finish("reconcile_export",2)
    report["ready"] = True
    return finish("prepare_research",0)
