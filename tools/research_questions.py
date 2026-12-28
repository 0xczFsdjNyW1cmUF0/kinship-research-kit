"""A local queue for questions that cannot yet be prepared against a claim."""
from collections import Counter
from contextlib import closing, redirect_stdout
import io
import json
import os
import re
import sqlite3
import sys
import unicodedata


PREFIX="krk-question-"
KEY=re.compile(PREFIX+"[a-f0-9]{64}")


class Refusal(ValueError):
    pass


def require(ok,reason="invalid_question"):
    if not ok:
        raise Refusal(reason)


def encode(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":"))


def key(r,question):
    return PREFIX+r.sha(encode(question).encode())


def validate(r,obj):
    require(type(obj) is dict and set(obj)=={"kind","subject","plan"})
    kind,subject,plan=obj["kind"],obj["subject"],obj["plan"]
    require(kind in ("person","place","fonds"))
    r.events["text"](subject,r.UNSAFE_CARD)
    require(subject==subject.strip() and len(subject)<=256)
    r.review["validate_plan"](plan,r.events,r.UNSAFE_CARD)
    if kind=="person":
        require(plan["people"]==[subject])
    if kind=="fonds":
        require(r.review["archive"](plan).get("fonds")==subject)
    return obj


def card(r,obj,base,binding):
    body=dict(schema=1,question=obj,binding=binding)
    return dict(id=key(r,obj),base=base,kind="handoff",branch="questions",status="linked" if binding else "pending",
                summary=encode(body),source="Local research question",
                next="Prepare search after claim review" if binding else "Link a reviewed claim")


def decode(r,name,raw):
    body=json.loads(raw["summary"],object_pairs_hook=r.unique_object)
    obj=validate(r,body["question"])
    binding=body["binding"]
    require(name=="@"+key(r,obj) and card(r,obj,raw["base"],binding)==raw)
    if binding is not None:
        require(type(binding) is dict and set(binding)=={"claim","people","basis","dependencies_sha256","sources"}
                and type(binding["claim"]) is str and type(binding["people"]) is list and raw["base"]>0)
    else:
        require(raw["base"]==0)
    return obj,binding


def current(r,db,name):
    require(KEY.fullmatch(name),"unknown_question")
    row=db.execute("select v.id,v.body from versions v join current c using(id) where v.path=?",("@"+name,)).fetchone()
    if not row:
        return None
    return row[0],*decode(r,"@"+name,json.loads(row[1],object_pairs_hook=r.unique_object))


def words(text):
    return " ".join(unicodedata.normalize("NFC",text).casefold().split())


def basis(r,reg,obj,claim_id,people):
    """Do not link by initials, approximate place, bare numbers or a person's mere existence."""
    split=r.review["split_ids"]
    rows=[row for _,_,_,row in reg.get("claims",[]) if row["claim_id"].strip()==claim_id]
    require(len(rows)==1,"no_claim_basis")
    claim=rows[0]
    target=obj["subject"]
    subjects=set(split(claim,"subject_person_ids"))
    selected=people or obj["plan"]["people"]
    require(selected and len(set(selected))==len(selected) and set(selected)<=subjects and
            set(selected).issubset(r.review["persons"](reg)) and
            (not obj["plan"]["people"] or set(selected)==set(obj["plan"]["people"])),"no_claim_basis")
    sides={"support":set(split(claim,"artifact_ids")),"against":set(split(claim,"contradicting_artifact_ids"))}
    ids=sides["support"]|sides["against"]
    artifacts={row["artifact_id"].strip():row for _,_,_,row in reg.get("artifacts",[])
               if row["artifact_id"].strip() in ids}
    sources=[]
    if obj["kind"]=="person" and selected==[target]:
        why="claim_subject"
    else:
        # A mention in prose may be a negation or part of a different name.
        # Only structured place values or an exact archive and shelf mark qualify.
        why=obj["kind"]+"_in_cited_record"
        expected=r.review["archive"](obj["plan"])
        for aid,row in sorted(artifacts.items()):
            if not set(selected).issubset(split(row,"person_ids")):
                continue
            if obj["kind"]=="place":
                require(any(c.isalpha() for c in target),"no_claim_basis")
                field=next((k for k in ("place_as_written","record_place","place")
                            if words(row.get(k,""))==words(target)),None)
                if not field:
                    continue
            else:
                field="archival_reference"
                if words(row.get("repository_or_archive",""))!=words(obj["plan"]["resource"]):
                    continue
                ref=r.review["archive"]({"locator":row.get(field,"")},hint=True)
                if ref.get("fonds")!=target or any(expected[k]!=ref.get(k) for k in ("inventory","locator") if k in expected):
                    continue
            for side,listed in sides.items():
                if aid in listed:
                    sources.append(dict(artifact_id=aid,side=side,field=field))
        require(sources,"no_claim_basis")
    persons={row["person_id"].strip():row for _,_,_,row in reg.get("people",[]) if row["person_id"].strip() in selected}
    return dict(claim=claim_id,people=sorted(selected),basis=why,sources=sources,
                dependencies_sha256=r.sha(encode([claim,artifacts,persons]).encode()))


def describe(reg,link):
    rows={row["artifact_id"].strip():row for _,_,_,row in reg.get("artifacts",[])}
    details=[]
    for source in link["sources"]:
        row=rows[source["artifact_id"]]
        details.append(dict(source,value=row[source["field"]],repository=row.get("repository_or_archive","")))
    return dict(link,sources=details,kinship_verified=False)


def state(r,reg,obj,link):
    if not link:
        return "pending"
    try:
        if link==basis(r,reg,obj,link["claim"],link["people"]):
            return "linked"
    except Refusal:
        pass
    return "stale"


def local_check(r,app,db,reg,obj,plan,brief):
    ids,check=r.review["check"](db,plan,r.events,r.UNSAFE_CARD,reg)
    r.events["bind_log_candidates"](db,reg,check,r.review,plan["resource"])
    coverage=None
    if not check["restrictions"] and ids and ids.issubset(r.review["persons"](reg)):
        coverage=r.review["numeric_coverage"](db,plan)
    if brief:
        r.review["brief_check"](check)
    check.update(numeric_coverage=coverage,network_authorized=False,access_checked=False)
    matches=[]
    invalid=0
    if obj["kind"]=="place":
        geography=app.load("place_cards",r.ROOT)
        found,invalid=geography.cards(db,r)
        for label,item in found.items():
            if geography.fold(obj["subject"]) in geography.names(item["card"]):
                matches.append(dict(id=label,version=item["version"],sha256=item["sha256"]))
    return check,matches,invalid


def operate(a,r,app,check,report,policy,db,retired):
    workspace=r.workspace_id()
    rev=r.revision(db)
    reg=r.review["registers"](db,r.boundary,r.REGISTERS)
    report.update(revision=rev,written=False,plan_sha256=None,novelty_confirmed=False,
                  search_recorded=False,coverage_inferred=False)
    def guard(writing=False):
        check()
        db.check_paths()
        require(workspace==r.workspace_id(),"workspace_changed")
        r.verify_documents(db,retired)
        check()
        if not writing:
            with closing(r.connect(r.DB)) as latest:
                require(r.revision(latest)==rev,"revision_changed")
    changing=a.ask or a.link is not None
    require((changing or all(v is None for v in (a.revision,a.author,a.apply))) and
            (a.link is not None or not a.person and a.claim is None))
    if changing:
        require(a.revision==rev,"revision_changed")
        require(bool(a.author))
        r.check_author(a.author)
    if not changing and a.show is None:
        counts=Counter(pending=0,stale=0,linked=0)
        rows=[]
        for name,vid,raw,_ in r.review["cards"](db):
            if name.startswith("@"+PREFIX):
                obj,link=decode(r,name,raw)
                status=state(r,reg,obj,link)
                counts[status]+=1
                rows.append(dict(question_id=name[1:],version=vid,status=status,kind=obj["kind"]))
        report.update(counts=dict(counts))
        if not a.brief:
            report["questions"]=rows
        guard()
        return "review_questions",0
    if a.ask:
        raw=sys.stdin.read(2**20+1)
        require(len(raw)<=2**20)
        obj=validate(r,json.loads(raw,object_pairs_hook=r.unique_object))
        require(set(obj["plan"]["people"]).issubset(r.review["persons"](reg)),"unknown_subject")
        name=key(r,obj)
        existing=current(r,db,name)
        if existing:
            require(existing[1]==obj)
    else:
        name=a.link if a.link is not None else a.show
        existing=current(r,db,name)
        require(existing,"unknown_question")
        obj=existing[1]
    version,_,prior=existing or (0,obj,None)
    linked=prior
    if a.link is not None:
        require(bool(a.claim),"no_claim_basis")
        require(not a.brief,"full_review_required")
        linked=basis(r,reg,obj,a.claim,a.person)
        report["proposed_link"]=describe(reg,linked)
    status=state(r,reg,obj,linked)
    plan=obj["plan"] if status!="linked" else dict(obj["plan"],people=linked["people"])
    review,places,invalid=local_check(r,app,db,reg,obj,plan,a.brief)
    report.update(question_id=name,question_version=version,kind=obj["kind"],status=status,
                  repeat_check=review,place_matches=len(places),invalid_place_cards=invalid,
                  place_matches_are_leads=True)
    if not a.brief:
        report.update(question=obj,place_cards=places)
    change=changing and (not existing or prior!=linked)
    if change:
        payload=card(r,obj,version,linked)
        r.validate_payload(payload,r.extended_format(db))
        pin=r.sha(encode(["question-v1",workspace,policy,report["compatibility"],rev,a.author,
                          payload,review,places,invalid]).encode())
        report.update(plan_sha256=pin,proposed_status=status,status=state(r,reg,obj,prior) if existing else "new")
        guard()
        if a.apply is None:
            return "review_question_plan",0
        require(a.apply==pin,"stale_question_plan")
        db.rollback()
        vid=r.write_cards(db,a.author,[payload],rev,lambda: guard(True),question=True)
        report.update(written=True,status=status,question_version=vid,revision=vid,live_verified=False)
    else:
        require(a.apply is None,"stale_question_plan")
        guard()
    if status=="linked" and not a.brief:
        report.update(claim=linked["claim"],basis=linked["basis"],search_plan=plan,
                      prepare_argv=["research","prepare","--claim",linked["claim"],"--json","--plan-stdin"])
    if review["restrictions"] or review["decision"]=="unavailable":
        return "review_restrictions",2
    return ("prepare_linked_search",0) if status=="linked" else ("select_or_link_claim_manually",0)


def run(a,r,app,check,report,finish,policy,_):
    try:
        with closing(r.connect(r.DB,a.apply is not None)) as db:
            db.execute("begin")
            with redirect_stdout(io.StringIO()):
                _,retired=r.verify_snapshot(db,True)
            step,code=operate(a,r,app,check,report,policy,db,retired)
    except Refusal as exc:
        action={"revision_changed":"review_current_revision","no_claim_basis":"select_or_link_claim_manually",
                "stale_question_plan":"repeat_question_preview","unknown_subject":"verify_person_id"}
        print(json.dumps(dict(schema=1,error=str(exc),ready=False,network_authorized=False,
                              novelty_confirmed=False,next_action=action.get(str(exc),"review_question"))))
        return 2
    except (ValueError,TypeError,KeyError,RecursionError,OverflowError,sqlite3.Error,OSError) as exc:
        if getattr(exc,"archived_profile_required",False):
            raise
        if isinstance(exc,ValueError):
            try:
                return app.load("project_flow",r.ROOT).conflict(exc)
            except ValueError:
                pass
        print(json.dumps(dict(schema=1,error="question_check_failed",ready=False,
                              network_authorized=False,next_action="check_question_and_workspace")))
        return 2
    return finish(step,code)
