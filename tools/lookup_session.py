"""One private, read-only snapshot for mixed JSONL lookups."""
import argparse
from contextlib import closing, redirect_stdout
import io
import json
import os
import sys
from types import SimpleNamespace


def require(ok):
    if not ok:
        raise ValueError("invalid or stale lookup session")


def token(value):
    require(isinstance(value,str) and value.strip())
    value.encode("utf-8")
    return value


FIELDS = ("links","documents","history","subjects","text")
DOCS = ("support","against")
HISTORY = ("confirmed_searches","unconfirmed_searches","scan_holds")
EXAMPLE = dict(review=dict(registered=True,person="P1",event=["I1","BIRT"],claims=dict(offset=0,limit=10)))


def number(obj,key,default,low=0,high=2**63-1):
    value = obj.get(key,default)
    require(type(value) is int and low<=value<=high)
    return value


def projection(item,fields,documents,history,limit):
    result = {k:item[k] for k in ("counts","gaps","registered","next_step")}
    result["id"] = item["claim_id"]
    for name,keys,start,selected in (
            ("documents",DOCS,documents,fields.intersection(("links","documents"))),
            ("history",HISTORY,history,"history" in fields)):
        total = max(item["counts"][key] for key in keys)
        end = start+limit if selected else 0
        result["next_"+name+"_offset"] = end if selected and end<total else None
        if selected:
            page = {k:item[k][start:end] for k in keys}
            if name=="history":
                result.update(page)
                continue
            if "documents" in fields:
                result["documents"] = page
            if "links" in fields:
                states = {}
                for side,rows in page.items():
                    result[side] = [row["artifact_id"] for row in rows]
                    for row in rows:
                        states[row["artifact_id"]] = dict(primary=row["registered"]["primary"],
                            reference=row["reference_state"],hash_state=row["hash_state"],
                            shared=row.get("shared_source_review",False))
                result["verified"] = [aid for aid,state in states.items() if state["primary"]=="verified"]
                result["states"] = states
    if "subjects" in fields:
        result["subjects"] = item["subjects"]
    if "text" in fields:
        result.update(status=item["status"],text=item["text"],truncated=item["truncated"])
    return result


def batch(obj,options,r,app,db,retired,header):
    allowed = {"registered","claims","fields","documents_offset","history_offset","limit"}
    combined = "review" in obj
    if combined:
        require(set(obj)=={"review"})
        obj = obj["review"]
        allowed.update(("person","event","event_offset"))
    require(isinstance(obj,dict) and "claims" in obj and not obj.keys()-allowed)
    require(obj.get("registered") is True)
    fields = obj.get("fields",["links"])
    require(isinstance(fields,list) and fields and all(k in FIELDS for k in fields))
    require(len(fields)==len(set(fields)))
    selected = set(fields)
    docs = number(obj,"documents_offset",0)
    history = number(obj,"history_offset",0)
    limit = number(obj,"limit",5,1,100)
    require(not docs or selected.intersection(("links","documents")))
    require(not history or "history" in selected)
    if combined:
        require("person" in obj or "event" in obj)
        require("event" in obj or "event_offset" not in obj)
        if "person" in obj:
            pid = token(obj["person"])
            reg = r.review["registers"](db,r.boundary,r.REGISTERS)
            require(pid in r.review["persons"](reg))
        if "event" in obj:
            pair = obj["event"]
            require(options.catalog and isinstance(pair,list) and len(pair)==2)
            query = SimpleNamespace(xref=token(pair[0]),event=token(pair[1]),also=[],brief=False,
                catalog=options.catalog[0],digest=options.catalog[1],offset=number(obj,"event_offset",0),limit=limit)
    result = dict(**header,authorized=False,coverage_complete=False,kinship_verified=False,
                  independence_verified=False,details_omitted=True,fields=fields)
    result["independent_queries"] = combined
    ids = obj["claims"]
    if isinstance(ids,dict):
        require(not ids.keys()-{"offset","limit"})
        start = number(ids,"offset",0)
        end = start+number(ids,"limit",10,1,100)
        rows = app.load("evidence",r.ROOT).Snapshot(db,header["revision"],r.case_format,r.boundary).rows["claims"]
        ids = sorted(rows,key=lambda key:rows[key]["line"])[start:end]
        result.update(total_claims=len(rows),next_claim_offset=end if end<len(rows) else None)
    require(isinstance(ids,list) and 1<=len(ids)<=100)
    unique = list(dict.fromkeys(map(token,ids)))
    result["order"] = [unique.index(key) for key in ids]
    params = SimpleNamespace(claims=unique,registered=True,limit=sys.maxsize)
    r.verify_documents(db,retired,True)
    local = app.load("local_first",r.ROOT)
    def project(item):
        for k in ("inventory_count","redacted","foreign_cases"):
            result[k] = item[k]
        return projection(item,selected,docs,history,limit)
    def finish(rows):
        result["claims"] = rows
        hold = any(row["next_step"]=="human_scan_review" for row in result["claims"])
        if combined:
            if "person" in obj:
                person = r.review["person"](db,reg,pid,True)
                result.update(person=pid,log_ids=[row["id"] for row in person["logs"]],
                    unassigned=sum(not r.review["split_ids"](row,"target_person_ids")
                                   for _,_,_,row in reg.get("log",[])),person_gaps=person["gaps"])
                hold |= any(row.get("scan_reviews") for k in ("searches","unconfirmed") for row in person[k])
            if "event" in obj:
                event = app.load("fact",r.ROOT).locked(query,r,app,db,snapshot_retired=retired)
                hold |= event["next_step"]=="human_scan_review"
                if query.offset+limit>=event["counts"]["events"]:
                    event["next_offset"] = None
                for entry in event["events"]:
                    entry["fields"] = [f for f in entry["fields"] if f[2] in ("SOUR","TITL","PAGE")]
                result["citation"] = {k:event[k] for k in ("events","tree_sha256","person_id","gaps",
                                      "counts","next_step","next_offset","verified_fact")}
        if hold:
            result.update(status_code=2,next_step="human_scan_review")
    local.verified_claims(params,r,app,db,retired,project=project,finish=finish)
    r.verify_documents(db,retired,True)
    return result


def request(line,options,r,app,db,retired,header):
    obj = json.loads(line,object_pairs_hook=r.unique_object)
    require(isinstance(obj,dict))
    if "term" in obj or "read" in obj:
        q = r.session_query(line,brief=True)
        if hasattr(q,"read"):
            return r.session_line(db,q,header,retired)
        return r.brief_search(db,q,header,retired)

    def flag(name):
        value = obj.get(name,False)
        require(type(value) is bool)
        return value

    if "person" in obj or "check_search" in obj:
        if "person" in obj:
            require(not obj.keys()-{"person","logs","detail"})
            logs,detail = flag("logs"),flag("detail")
            require(not (logs and detail))
            person = token(obj["person"])
            counts = not (logs or detail)
            if not counts:
                reg = r.review["registers"](db,r.boundary,r.REGISTERS)
                counts = person not in r.review["persons"](reg)
            query = SimpleNamespace(cmd="person",term=person,brief=True,
                                    biography=False,counts=counts,json=True)
        else:
            require(set(obj)=={"check_search"} and isinstance(obj["check_search"],dict))
            logs = False
            query = SimpleNamespace(cmd="check-search",brief=True,json=True)
        with redirect_stdout(io.StringIO()) as out:
            code = r.project_verified(db,query,search_plan=obj.get("check_search"))
        result = json.loads(out.getvalue())
        if code:
            result["status_code"] = code
        if logs and not code:
            result = {k:result[k] for k in ("schema","revision","live","scope","authorized",
                      "gaps","logs") if k in result}
            result.update(details_omitted=True,coverage_complete=False)
        return r.search_json(result)

    offset = obj.get("offset",0)
    require(type(offset) is int and 0<=offset<2**63)
    params = SimpleNamespace(offset=offset,limit=5,brief=not flag("detail"))
    root = r.ROOT.lstat()
    with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
        require(os.path.samestat(root,r.ROOT.lstat()))
        if "claims" in obj or "review" in obj:
            return r.search_json(batch(obj,options,r,app,db,retired,header))
        if "claim" in obj:
            require(not obj.keys()-{"claim","registered","detail","offset"})
            params.claim = token(obj["claim"])
            params.registered = flag("registered")
            local = app.load("local_first",r.ROOT)
            r.verify_documents(db,retired,True)
            result = local.verified_claims(params,r,app,db,retired)
            r.verify_documents(db,retired,True)
            if params.brief:
                result = local.brief(result)
        else:
            require(options.catalog)
            params.catalog,params.digest = options.catalog
            if "event" in obj:
                require(not obj.keys()-{"event","detail","offset"})
                pair = obj["event"]
                require(isinstance(pair,list) and len(pair)==2)
                params.xref,params.event = map(token,pair)
                params.also = []
                result = app.load("fact",r.ROOT).locked(params,r,app,db,snapshot_retired=retired)
            else:
                require(not obj.keys()-{"file","offset"} and obj.get("file") is True and options.file)
                params.download,params.sha256 = options.file
                result = app.load("duplicates",r.ROOT).lookup(params,r,app)
                del result["matches"],result["sha256"]
                result.update(details_omitted=True,revision=header["revision"])
        if result.get("next_step")=="human_scan_review":
            result["status_code"] = 2
        return r.search_json(result)


def main(args,r,app):
    p = argparse.ArgumentParser(prog="lookup --session",allow_abbrev=False)
    p.add_argument("--catalog",nargs=2,metavar=("CATALOG","SHA256"))
    p.add_argument("--file",nargs=2,metavar=("FILE","SHA256"))
    if args==["--schema"]:
        print(r.search_json(dict(schema=1,example=EXAMPLE,repeat={"registered":True,"claims":["C1"]},
              fields=FIELDS,default_fields=["links"],max_claims=100,page_size="limit 1..100",
              offsets=["documents_offset","history_offset","event_offset"],catalog_required_for="event",
              order="zero-based indices into unique claims",verified="primary SHA-256 only",
              stop="status_code 2 requires human review",authorized=False)))
        return
    options = p.parse_args(args)
    require(not options.file or options.catalog)
    compat = app.load("skill_changes",r.ROOT)
    policy = app.load("agent_link",r.ROOT)
    skill = compat.inspect(None,r,app)
    instructions = policy.inspect_instructions(r,app)
    require(skill["mode"] in ("compatible","standalone") and not instructions["conflict"])
    workspace = r.workspace_id()
    r.private(r.HOME)
    with closing(r.connect(r.DB)) as source:
        initial = r.session_stamp(source)

        def guard():
            app.recheck()
            policy.recheck_instructions(r,app,instructions["review_sha256"])
            require(compat.inspect(None,r,app)==skill and r.workspace_id()==workspace)
            require(r.session_stamp(source)==initial)

        with r.session_snapshot(source,r.SESSION_SHARED_MIB) as (db,retired):
            require(db.execute("pragma integrity_check").fetchall()==[("ok",)])
            require(not db.execute("pragma foreign_key_check").fetchall())
            header = dict(schema=1,revision=r.revision(db),scope="verified memory snapshot")
            guard()
            print(r.search_json(dict(**header,ready=True,network_authorized=False)),flush=True)
            while True:
                raw = sys.stdin.buffer.readline(65537)
                if not raw:
                    return
                require(len(raw)<=65536)
                guard()
                try:
                    line = raw.decode("utf-8")
                    with redirect_stdout(io.StringIO()) as noise:
                        reply = request(line,options,r,app,db,retired,header)
                    require(not noise.getvalue())
                    reply.encode("utf-8")
                except (AttributeError,IndexError,RecursionError,OverflowError) as exc:
                    raise ValueError("invalid lookup request") from exc
                guard()
                print(reply,flush=True)
