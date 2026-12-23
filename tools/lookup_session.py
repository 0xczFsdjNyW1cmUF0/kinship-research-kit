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


def batch(obj,options,r,app,db,retired,header,*,fingerprints=None):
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
    local.verified_claims(params,r,app,db,retired,project=project,finish=finish,fingerprints=fingerprints)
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


def direct_citation(fields,entry,xref,event):
    """Accept just one direct source pointer with its own page and source title."""
    source = None
    pages = []
    titles = {}
    active = linked = False
    families = set()
    record = kind = None
    for depth,xid,tag,value,line in fields:
        if depth==0:
            record,kind = xid,tag
        if depth==1 and kind=="INDI" and record==xref and tag=="FAMS":
            families.add(value)
        if depth==1 and kind=="SOUR" and tag=="TITL":
            titles.setdefault(record,[]).append([line,depth,tag,value])
        if depth<=1:
            active = (depth==1 and line==entry["line"] and tag==event and record==entry["owner"]
                      and (kind=="INDI" and record==xref and entry["role"]=="INDI"
                           or kind=="FAM" and entry["role"]=="FAMS"))
        if depth<=2:
            linked = False
        if active and depth==2 and tag=="SOUR":
            if source is not None or not value.startswith("@") or not value.endswith("@"):
                return None
            source = value[1:-1]
            linked = True
        if linked and depth==3 and tag=="PAGE":
            pages.append([line,depth,tag,value])
    if entry["role"]=="FAMS" and "@"+entry["owner"]+"@" not in families:
        return None
    names = titles.get(source,[])
    if (source and entry["gedcom_source_ids"]==[source] and len(names)==len(pages)==1
            and all(row in entry["fields"] and row[3].strip() for row in (names[0],pages[0]))):
        return names[0][3],pages[0][3]


def visit(raw,options,r,app,db,retired,header,guard):
    require(len(raw)<=65536)
    q = json.loads(raw.decode("utf-8"),object_pairs_hook=r.unique_object)
    if isinstance(q,list) or isinstance(q,dict) and ("scope" in q or "family" in q):
        return app.load("investigate",r.ROOT).investigate(raw,options,r,app,db,retired,header,guard)
    event_keys = {"tree","tree_sha256","xref","event"}
    require(isinstance(q,dict) and not q.keys()-event_keys-{"person","claims","check_search"})
    params = dict(registered=True,claims=q.get("claims",{"offset":0,"limit":10}),limit=100)
    if "person" in q:
        params["person"] = token(q["person"])
    if event_keys.intersection(q):
        require(options.catalog and event_keys<=q.keys())
        params["event"] = [token(q["xref"]),token(q["event"])]
        catalog = json.loads(r.reviewed_input(*options.catalog,"catalog"),object_pairs_hook=r.unique_object)
        require(catalog["tree"]==q["tree"] and catalog["sha256"]==q["tree_sha256"])
        del catalog
    else:
        require(not options.catalog and "claims" in q)
    check = None
    if "check_search" in q:
        check = json.loads(request(json.dumps({"check_search":q["check_search"]}),options,r,app,db,retired,header))
        require(check.get("decision")!="invalid")
    combined = "person" in params or "event" in params
    root = r.ROOT.lstat()
    with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
        require(os.path.samestat(root,r.ROOT.lstat()))
        fingerprints = []
        def collect(spec):
            return batch({"review":spec} if combined else spec,options,r,app,db,retired,header,
                         fingerprints=fingerprints)
        first = collect(params)
        guard()
        rows = first["claims"]
        # Re-resolve the exact IDs and every event dependency before returning any result.
        again = collect(dict(params,claims=[row["id"] for row in rows]))
        require(len(fingerprints)==2 and fingerprints[0]==fingerprints[1])
        require(again=={k:v for k,v in first.items() if k not in ("total_claims","next_claim_offset","order")}
                       | {"order":list(range(len(rows)))})
        gaps = {gap for row in first["claims"] for gap in row["gaps"]}
        gaps.add("coverage_not_established")
        if check is not None:
            first["check_search"] = check
            if check.get("status_code"):
                first.setdefault("status_code",check["status_code"])
                gaps.add("review_search_plan")
        if "citation" in first:
            citation = first["citation"]
            gaps.update(citation["gaps"])
            tree = r.read(q["tree"],exact=True)
            require(r.sha(tree)==q["tree_sha256"]==citation["tree_sha256"])
            pair = None
            if len(citation["events"])==1 and not citation["next_offset"]:
                fields = app.load("validate_gedcom",r.ROOT).validated_fields(tree,numbered=True)
                pair = direct_citation(fields,citation["events"][0],q["xref"],q["event"])
            first["title"],first["page"] = pair or (None,None)
            if not pair:
                gaps.add("review_citation")
        for row in rows:
            if row["next_documents_offset"] is not None:
                gaps.add("more_documents")
            row["repeat_verified"] = bool(row["verified"] and row["next_documents_offset"] is None
                and set(row["verified"])==set(row["support"]+row["against"]))
        first.update(commands=1,rechecked=True,repeat_verified=all(row["repeat_verified"] for row in rows),
                     gaps=sorted(gaps),verification_scope="listed primary files only")
        if "citation" in first:
            r.reviewed_input(*options.catalog,"catalog")
            require(r.sha(r.read(q["tree"],exact=True))==q["tree_sha256"])
        return first


def investigation_request(raw,options,r,app,db,retired,header,guard):
    q = json.loads(raw.decode("utf-8"),object_pairs_hook=r.unique_object)
    api = app.load("investigate",r.ROOT)
    if getattr(options,"ids_only",False):
        require(isinstance(q,dict) and "claims" in q)
    if not isinstance(q,dict) or not ({"claim","claims"} & q.keys()):
        return api.investigate(raw,options,r,app,db,retired,header,guard)
    require(len(raw)<=65536 and options.registered and not options.catalog)
    multi = "claims" in q
    if multi:
        require(not q.keys()-{"claims","offset","limit"})
        require(isinstance(q["claims"],list) and 1<=len(q["claims"])<=100)
        ids = list(map(token,q["claims"]))
    else:
        require(not q.keys()-{"claim","check_search","offset","limit"})
        ids = [token(q["claim"])]
    params = SimpleNamespace(registered=True,claims=list(dict.fromkeys(ids)),limit=sys.maxsize)
    offset,limit = number(q,"offset",0),number(q,"limit",10,1,100)
    root = r.ROOT.lstat()
    with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
        require(os.path.samestat(root,r.ROOT.lstat()))
        r.verify_documents(db,retired,True)
        fact = app.load("fact",r.ROOT)
        scans = fact.scan_snapshot(db,r)
        params.question_scans = scans[0]
        if multi:
            tables = {k:v for k,v in r.REGISTERS.items() if v in ("log","search")}
            if getattr(options,"rollup",False):
                tables.update({k:v for k,v in r.REGISTERS.items() if v=="artifacts"})
            params.log_tables = r.review["registers"](db,r.boundary,tables)
        check = None
        if "check_search" in q:
            check = json.loads(request(json.dumps({"check_search":q["check_search"]}),options,r,app,db,retired,header))
            require(check["decision"]!="invalid")
        result = {}
        def project(item):
            if multi:
                return api.connected_item(item)
            return api.question(item,q.get("check_search"),check,scans,r,offset,limit)
        def finish(rows):
            if multi:
                result.update(api.connected(rows,params.log_tables,r,scans,offset,limit))
                result.update(header,order=[params.claims.index(key) for key in ids])
                if getattr(options,"ids_only",False):
                    api.restrict_ids(result)
                    if getattr(options,"rollup",False):
                        api.rollup(result,params.log_tables,r)
                if getattr(options,"check_close",None):
                    result["visit"] = options.check_close()
            else:
                result.update(rows[0])
            guard()
        app.load("local_first",r.ROOT).verified_claims(
            params,r,app,db,retired,project=project,finish=finish)
        r.verify_documents(db,retired,True)
        require(fact.scan_snapshot(db,r)==scans)
        return dict(result,scope=header["scope"])


def main(args,r,app,*,investigation=False):
    p = argparse.ArgumentParser(prog="lookup --session",allow_abbrev=False)
    p.add_argument("--catalog",nargs=2,metavar=("CATALOG","SHA256"))
    p.add_argument("--file",nargs=2,metavar=("FILE","SHA256"))
    p.add_argument("--visit",action="store_true")
    p.add_argument("--registered",action="store_true")
    if investigation:
        p.add_argument("--claims",nargs="+")
        p.add_argument("--ids-only",action="store_true")
        p.add_argument("--rollup",action="store_true")
        require(not any(a.split("=",1)[0]=="--file" for a in args))
    if args==["--schema"]:
        print(r.search_json(dict(schema=1,example=EXAMPLE,repeat={"registered":True,"claims":["C1"]},
              investigations=["relations","inventory","family","history"],
              visit=dict(flags=["--visit","--registered"],stdin="one JSON object or list of audits, then EOF",
                         optional=["person","claims","check_search"],event_group=["tree","tree_sha256","xref","event"]),
              fields=FIELDS,default_fields=["links"],max_claims=100,page_size="limit 1..100",
              offsets=["documents_offset","history_offset","event_offset"],catalog_required_for="event",
              order="zero-based indices into unique claims",verified="primary SHA-256 only",
              stop="status_code 2 requires human review",authorized=False)))
        return
    options = p.parse_args(args)
    if investigation and options.rollup:
        require(options.ids_only and options.registered)
    require(investigation or options.visit==options.registered)
    require(not options.file or (options.catalog and not options.visit))
    compat = app.load("skill_changes",r.ROOT)
    policy = app.load("agent_link",r.ROOT)
    skill = compat.inspect(None,r,app)
    instructions = policy.inspect_instructions(r,app)
    require(skill["mode"] in ("compatible","standalone") and not instructions["conflict"])
    workspace = r.workspace_id()
    app.check_folder(r.HOME)
    visit_summary = None
    if investigation and options.visit:
        require(options.claims and options.registered and not options.catalog)
        code,opened = app.preview("open")
        if (code or not opened["local_ready"] or opened["compatibility"]!=skill
                or opened["next_action"] not in ("prepare_research","refresh_index","review_document_links")):
            print(r.search_json(dict(schema=1,ready=False,network_authorized=False,
                                     next_action=opened["next_action"],stage="open")))
            return 2
        visit_summary = dict(self_test="passed",skill=skill["mode"],revision=opened["revision"],
                     open=opened["next_action"],index_verified=opened["index_verified"],
                     file_review=opened["file_review"],local_ready=True,
                     instruction_review=opened["instruction_review"],
                     skill_version=skill.get("version"),review_shared_sources=opened["review_shared_sources"])
        def check_close():
            code,closed = app.preview("close")
            require(not code and closed["next_action"]=="review_close" and closed["local_ready"]
                    and closed["revision"]==visit_summary["revision"] and closed["compatibility"]==skill)
            visit_summary["close"] = "review_close"
            return visit_summary
        options.check_close = check_close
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
            require(visit_summary is None or header["revision"]==visit_summary["revision"])
            guard()
            if options.visit or investigation:
                try:
                    if investigation and options.claims is not None:
                        raw = json.dumps({"claims":options.claims}).encode()
                    else:
                        raw = sys.stdin.buffer.read(65537)
                    guard()
                    with redirect_stdout(io.StringIO()) as noise:
                        run = investigation_request if investigation else visit
                        result = run(raw,options,r,app,db,retired,header,guard)
                    require(not noise.getvalue())
                    reply = r.search_json(result)
                    reply.encode("utf-8")
                except (AttributeError,IndexError,RecursionError,OverflowError) as exc:
                    raise ValueError("invalid visit") from exc
                guard()
                print(reply,flush=True)
                return result.get("status_code",0)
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
