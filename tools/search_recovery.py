"""Propose searches from immutable notes. A note is never an event by itself."""
from collections import Counter
import json
from pathlib import PurePosixPath
import re


WHEN=re.compile(r"(?<!\d)\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)(?![\d:])")
XREF=re.compile(r"@[\w.-]+@")
ACTIVITY=re.compile(r"\b(?:search|quer|review|attempt|negative|blocked|unavailable|not found|ocr|gwar|"
                    r"искал|искали|ищу|поиск|просмотр|провер|не найден|нет доступ|блокир|фонд|запрос)",re.I)


def bindings(db,r):
    """Provenance is additional to the original event, not another event or CSV row."""
    out={}
    for key,vid,card,_ in r.review["cards"](db):
        if not key.startswith("@krk-search-receipt-"):
            continue
        data=json.loads(card["summary"],object_pairs_hook=r.unique_object)
        out[data["key"]]=dict(receipt=key,version=vid,binding=data.get("binding"),
                              artifacts=data["meta"]["artifact_ids"],receipt_sha256=r.sha(card["summary"].encode()))
    return out


def visible(r,key,raw):
    return not r.case_format["private_request"](key) and (
            not key.casefold().startswith("krk-extracts/") or r.case_format["searchable_excerpt"](raw))


def inputs(db,r,since,retired=(),*,only=None):
    """Include new occurrences only. Compare against the actual predecessor even at the boundary."""
    sql="""select v.path,v.id,v.digest,v.body,v.kind,v.stamp,c.id
           from versions v join current c on c.path=v.path where v.id>?"""
    continuity={}
    if only is None:
        rows=db.execute(sql+" order by v.id",(since,))
    else:
        selected=sql+" and v.path=? order by v.id"
        rows=(row for name in sorted(only) for row in db.execute(selected,(since,name)))
    for key,vid,digest,raw,kind,stamp,head in rows:
        if key in retired:
            continue
        if kind!="markdown":
            if key.startswith(("@krk-shift-","@krk-dispatch-","@krk-decision-","@krk-question-",
                               "@krk-scan-","@krk-search-receipt-")):
                continue
            card=json.loads(raw)
            if card.get("searches"):
                continue
            line=next((i for i,v in enumerate(raw.decode().splitlines(),1)
                       if v.lstrip().startswith('"summary":')),1)
            yield key,vid,digest,line,card["summary"],stamp,vid==head and r.review["active"](card),"card"
            continue
        path=PurePosixPath(key)
        if path.suffix.casefold() not in (".md",".markdown",".txt",".log") or key in (
                "AGENTS.md","SECURITY.md","SKILL.md"):
            continue
        if not visible(r,key,raw):
            continue
        def lines(body):
            return body.decode("utf-8-sig","replace").splitlines()
        previous=db.execute("select body from versions where path=? and id<? order by id desc limit 1",
                            (key,vid)).fetchone()
        before=Counter(lines(previous[0])) if previous and visible(r,key,previous[0]) else Counter()
        seen=Counter()
        if vid!=head and key not in continuity:
            # Track occurrence numbers through each intervening version. A line
            # removed and then typed again is a new origin, even if byte-identical.
            minimum=None
            live=set()
            for newer,data in db.execute("select id,body from versions where path=? and id>? order by id desc",
                                         (key,since)):
                if not visible(r,key,data):
                    break
                values=Counter(lines(data))
                minimum=values if minimum is None else minimum & values
                predecessor=db.execute("select body from versions where path=? and id<? order by id desc limit 1",
                                       (key,newer)).fetchone()
                earlier=Counter(lines(predecessor[0])) if predecessor and visible(r,key,predecessor[0]) else Counter()
                for value,count in (minimum-earlier).items():
                    for i in range(earlier[value]+1,earlier[value]+count+1):
                        live.add((newer,value,i))
            continuity[key]=live
        for line,value in enumerate(lines(raw),1):
            if not value.strip():
                continue
            seen[value]+=1
            if seen[value]<=before[value]:
                continue
            current=vid==head or (vid,value,seen[value]) in continuity[key]
            yield key,vid,digest,line,value,stamp,current,"journal" if "worklog" in key.casefold() else "document"


def candidates(v,s,since,known,links):
    r=v.r
    existing={ref["origin"]:key for key,info in links.items()
              for ref in (info["binding"] or {}).get("origins",[])}
    for key,vid,digest,line,text,stamp,current,kind in inputs(v.db,r,since,v.retired):
        origin=dict(key=key,version=vid,line=line,sha256=digest)
        pin=r.sha(s.encode(origin).encode())
        when=WHEN.findall(text)
        refs=XREF.findall(text)
        people=sorted(set(re.findall(r"[\w.-]+",XREF.sub(" ",text)))&known)
        if pin in existing:
            state="already_recorded"
        elif not ACTIVITY.search(text):
            state="no_search"
        elif len(when)==1 and current and people:
            state="ready_for_review"
        else:
            state="needs_review"
        row=dict(**origin,origin=pin,state=state,kind=kind,current=current,people=people,xref=refs,
                 group=r.sha(r.review["norm"](text).encode()),event_times=when,stored_at=stamp,
                 linked_card=existing.get(pin))
        yield row,text


def sources(v,s,since):
    reg=v.r.review["registers"](v.db,v.r.boundary,v.r.REGISTERS)
    return candidates(v,s,since,set(v.r.review["persons"](reg)),bindings(v.db,v.r))


def page(v,s):
    a=v.a
    s.require(a.apply is None and 1<=a.limit<=250 and a.offset>=0,"invalid_recovery_page")
    def cursor(offset):
        return v.r.sha(s.encode(["notes-v1",v.workspace,v.rev,a.since,a.limit,a.brief,offset]).encode())
    s.require((not a.offset and a.continuation is None) or
              (a.offset and a.revision==v.rev and a.continuation==cursor(a.offset)),"stale_recovery_page")
    counts=Counter()
    rows=[]
    for i,(row,text) in enumerate(sources(v,s,a.since)):
        counts[row["state"]]+=1
        if a.offset<=i<a.offset+a.limit:
            if not a.brief:
                row.update(excerpt=text[:300],clipped=len(text)>300)
            rows.append(row)
    n=sum(counts.values())
    s.require(not a.offset or a.offset<n,"invalid_recovery_page")
    offset=a.offset+len(rows)
    argv=["research","recover","--since",str(a.since),"--revision",str(v.rev),"--limit",str(a.limit),
          "--offset",str(offset),"--continuation",cursor(offset),"--json"] if offset<n else None
    if argv and a.brief:
        argv.append("--brief")
    v.report.update(rows=rows,inputs=n,counts=dict(counts),next_page_argv=argv,incomplete=bool(argv),
                    auto_recorded=0,proposals_only=True)
    return "review_search_origins"


def link(v,s,once,row,event):
    r,db=v.r,v.db
    plan={k:event[k] for k in r.review["PLAN"].union(r.review["SCOPE"]) if k in event}
    if "claim" in row:
        v.app.load("project_flow",r.ROOT).check_questions(r,db,[dict(claim=row["claim"],plan=plan)])
        s.require(event["link"]=="confirmed","review_participants")
        return once.claim_binding(db,r,row["claim"],event["operator"])
    question=row["question"]
    current=v.app.load("research_questions",r.ROOT).current(r,db,question)
    s.require(current and current[1]["plan"]==plan,"review_question_scope")
    key="@"+question
    return dict(schema=1,question=question,key=key,version=current[0],sha256=r.head(db,key)[1],
                reader=event["operator"],origins=[])


def process(v,s):
    a,r,db=v.a,v.r,v.db
    s.require(0<=a.since<=v.rev,"invalid_shift_base")
    v.report["since"]=a.since
    if not a.decisions_stdin:
        return page(v,s)
    s.require(not a.offset and not a.continuation and r.extended_format(db),"review_recovery_mode")
    decisions=s.stdin(r)
    s.require(isinstance(decisions,list) and 1<=len(decisions)<=32,"review_recovery_batch")
    wanted=set()
    for row in decisions:
        s.require(isinstance(row,dict) and set(row) in ({"origins","claim","request"},{"origins","question","request"})
                  and isinstance(row["origins"],list) and 1<=len(row["origins"])<=64)
        for k in row["origins"]:
            s.require(isinstance(k,str) and k not in wanted,"duplicate_origin")
            wanted.add(k)
    reviewed={row["origin"]:(row,text) for row,text in sources(v,s,a.since) if row["origin"] in wanted}
    s.require(reviewed.keys()==wanted,"unknown_origin")
    once=v.app.load("search_once",r.ROOT)
    cards,incoming,events=[],set(),[]
    for row in decisions:
        request=row["request"]
        card=request["card"]
        meta={k:v for k,v in request.items() if k!="card"}
        r.validate_payload(card,True)
        once.row_for(r,card,meta)
        event,=card["searches"]
        binding=link(v,s,once,row,event)
        texts=[]
        for key in row["origins"]:
            entry,text=reviewed[key]
            s.require(entry["state"]!="already_recorded","already_recorded")
            s.require(entry["current"],"superseded_note")
            binding["origins"].append({k:entry[k] for k in ("key","version","line","sha256","origin")})
            texts.append(text)
        for text in texts:
            s.require(event.get("method") and WHEN.findall(text)==[event["timestamp"]] and ACTIVITY.search(text),
                      "review_method_and_exact_event_time")
            words=set(re.findall(r"[\w.-]+",XREF.sub(" ",text)))
            query=re.escape(event["query"])
            s.require(event["resource"] in words and re.search(r"(?<![\w-])"+query+r"(?![\w-])",text)
                      and set(event["people"])<=words,
                      "review_subjects_query_and_resource")
            if event["coverage"]=="complete":
                target=event["range"]
                s.require(target==event["reviewed"] and (r.review["interval"](target) or r.review["folios"](target))
                          and re.search(r"(?<![\w./:–—-])"+re.escape(target)+r"(?![\w./:–—-])",WHEN.sub("",text)),
                          "review_original_range")
        proof=once.receipt(r,card,meta,binding)
        cards.extend((card,proof))
        incoming.add("@"+proof["id"])
        events.append(dict(id=event["id"],covered_inputs=len(texts),method=event["method"],coverage=event["coverage"],
                           result=event["result"],receipt="@"+proof["id"],receipt_version=v.rev+len(cards)))
    s.require(len(incoming)==len(decisions),"duplicate_search")
    files=r.case_format["stored"](db)
    def exchange(conn):
        data,added,matched=once.project(conn,r,files,new=incoming)
        return r.sha(data),added,matched
    v.report.update(events=events,recorded=0,live_csv_changed=False)
    step=v.write(cards,search=True,exchange=exchange)
    if v.report["written"]:
        v.report["recorded"]=len(events)
    return step
