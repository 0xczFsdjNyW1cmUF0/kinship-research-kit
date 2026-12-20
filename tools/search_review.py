"""Read-only projections over a verified, case-local revision."""
from collections import Counter
import hashlib
import json
import re
import unicodedata

SCOPE = ("fonds","inventory","filters","resource_version")
PLAN = {"people","query","resource","period","locator","variants","range"}
INACTIVE = ("cancelled","withdrawn","superseded","retracted")


def norm(s):
    return " ".join(unicodedata.normalize("NFKC",s).casefold().replace("ё","е").split())


def words(s):
    return Counter(re.findall(r"\w+",norm(s)))


def interval(value):
    match = re.fullmatch(r"([0-9]{1,12})(?:\s*[-–—]\s*([0-9]{1,12}))?",norm(value))
    if match:
        lo,hi = int(match[1]),int(match[2] or match[1])
        if lo <= hi:
            return lo,hi


def active(card):
    return norm(card["status"]) not in INACTIVE


def cards(db, history=False):
    sql = "select v.path,v.id,v.body,c.id from versions v join current c on c.path=v.path where v.kind!='markdown'"
    if not history:
        sql += " and v.id=c.id"
    for key,vid,body,head in db.execute(sql+" order by v.id desc"):
        yield key,vid,json.loads(body),vid == head


def events(db):
    for key,vid,card,_ in cards(db):
        if active(card):
            for event in card.get("searches",[]):
                yield key,vid,event


def compare(plan, old):
    if old["resource"] != plan["resource"]:
        return
    people = set(plan["people"])
    previous = set(old["people"])
    if people and previous and people.isdisjoint(previous):
        return
    missing = False
    for field in ("locator","period",*SCOPE):
        if (field in plan) != (field in old):
            missing = True
        elif plan.get(field,"") != old.get(field,""):
            return
    query = norm(plan["query"])
    prior = norm(old["query"])
    variants = lambda e: sorted(map(norm,e["variants"]))
    if query != prior:
        if words(query) != words(prior) and query not in variants(old) and prior not in variants(plan):
            return
        return "candidate","word_order_or_variant",[]
    if missing:
        return "candidate","incomplete_scope",[]
    if variants(plan) != variants(old):
        return "candidate","different_variants",[]
    if not people or people != previous or old["link"] != "confirmed" or plan.get("link","confirmed") != "confirmed":
        return "candidate","uncertain_participants",[]
    desired = interval(plan["range"])
    covered = interval(old["range"] if old["coverage"] == "complete" else old["reviewed"] or "")
    if old["coverage"] == "complete" and covered and interval(old["reviewed"]) != covered:
        return "candidate","inconsistent_coverage",[]
    if norm(plan["range"]) != norm(old["range"]) and not (desired and desired == interval(old["range"])):
        if not desired or not covered:
            return "candidate","unparsed_range",[]
        a,b = desired
        c,d = covered
        if b < c or a > d:
            return
        gaps = [f"{i}-{j}" for i,j in ((a,c-1),(d+1,b)) if i <= j]
        return "overlap","overlapping_ranges",gaps
    if old["result"] in ("blocked","unread"):
        return "unavailable",old["result"],[]
    if old["coverage"] != "complete":
        gaps = []
        if desired and covered:
            a,b = desired
            c,d = covered
            gaps = [f"{i}-{j}" for i,j in ((a,min(c-1,b)),(max(d+1,a),b)) if i <= j]
        return "overlap","incomplete_coverage",gaps
    return "repeat_"+old["result"],"same_scope",[]


def matches(db, plan, correcting=None):
    rows = []
    for key,vid,old in events(db):
        if correcting == (key,old["id"]):
            continue
        result = compare(plan,old)
        if result:
            state,reason,gaps = result
            rows.append(dict(key=key,version=vid,event=old["id"],decision=state,reason=reason,
                             date=old["date"],timestamp=old.get("timestamp"),
                             result=old["result"],range=old["range"],reviewed=old["reviewed"],uncovered=gaps))
    return rows


def folios(value):
    match = re.fullmatch(r"([1-9][0-9]{0,11})(r|v|л|об)(?:\s*[-–—]\s*([1-9][0-9]{0,11})(r|v|л|об))?",value.strip().lower())
    if match:
        lo = 2*int(match[1]) + (match[2] in ("v","об"))
        hi = 2*int(match[3]) + (match[4] in ("v","об")) if match[3] else lo
        if lo<=hi:
            return lo,hi


def scan_rows(db,legacy=None):
    for key,vid,card,_ in cards(db):
        if not key.startswith("@krk-scan-"):
            continue
        try:
            item = json.loads(card["source"])
            original = {k:item[k] for k in ("schema","file","sha256","resource","locator","range","reason","author")}
            expected = "@krk-scan-"+hashlib.sha256(json.dumps(original,sort_keys=True).encode()).hexdigest()
            status = card["status"]
            valid = (card["branch"]=="scan-review" and card["kind"]=="handoff" and key==expected
                     and type(item["schema"]) is int and item["schema"]==1
                     and all(isinstance(v,str) and v.strip() for k,v in original.items() if k!="schema")
                     and re.fullmatch("[0-9a-f]{64}",item["sha256"]))
            writer, = db.execute("select author from versions where id=?",(vid,)).fetchone()
            if status=="pending":
                valid = valid and item==original and writer==item["author"] and card["base"]==0
            else:
                valid = (valid and status in ("possible","unclear","excluded")
                         and set(item)==set(original)|{"human","original_read","reading","reviewer"}
                         and item["human"] is True and item["original_read"] is True
                         and writer==item["reviewer"] and writer.casefold()!=item["author"].casefold()
                         and isinstance(item["reading"],str) and item["reading"].strip()
                         and card["base"]>0)
        except (ValueError,TypeError,KeyError,RecursionError):
            valid = False
        if not valid:
            if legacy is not None:
                legacy.append(dict(key=key,version=vid))
            continue
        if status in ("excluded","possible"):
            try:
                current = hashlib.sha256(read_scan(item["file"],exact=True)).hexdigest()==item["sha256"]
            except (OSError,ValueError):
                current = False
            if not current:
                item["previous_verdict"] = status
                status = "stale"
        yield dict(item,key=key,version=vid,status=status)


def scan_holds(db,plan,rows=None):
    for item in (scan_rows(db) if rows is None else rows):
        if item["status"]=="excluded" or any(norm(item[k])!=norm(plan[k]) for k in ("resource","locator")):
            continue
        a,b = interval(item["range"]),interval(plan["range"])
        if not a and not b:
            a,b = folios(item["range"]),folios(plan["range"])
        if a and b and max(a[0],b[0])>min(a[1],b[1]):
            parse = folios if folios(item["range"]) else interval
            if plan.get("coverage")!="complete" or parse(plan["reviewed"])==b:
                continue
        yield dict(key=item["key"],version=item["version"],result="human_reading",
                   status=item["status"],range=item["range"])


def consistent_range(event):
    parse = folios if folios(event["range"]) else interval
    requested = parse(event["range"])
    return not requested or requested==parse(event["reviewed"])


def guard(db, key, card, invalid):
    if not active(card):
        return
    prior = db.execute("select body from versions where path=? order by id desc limit 1",(key,)).fetchone()
    previous = json.loads(prior[0]) if prior else {}
    unchanged = previous.get("searches",[]) if previous and active(previous) else []
    pending = []
    scans = list(scan_rows(db)) if card.get("searches") else []
    for event in card.get("searches",[]):
        if event["coverage"] == "complete" and event not in unchanged:
            if any(h["status"]!="possible" or event["result"]!="found" for h in scan_holds(db,event,scans)):
                raise invalid("human_reading_required")
            if not consistent_range(event):
                raise invalid("invalid_coverage")
        if event in unchanged:
            pending.append(event)
            continue
        for other in pending:
            result = compare(event,other)
            if result and result[0].startswith("repeat_"):
                raise invalid("duplicate_search_in_card")
        pending.append(event)
        repeats = [m for m in matches(db,event,(key,event["id"])) if m["decision"].startswith("repeat_")]
        if repeats and not (event["repeat_reason"] and any(
                dict(key=m["key"],version=m["version"]) in event["evidence"] for m in repeats)):
            raise invalid("repeat_requires_reference "+repeats[0]["key"]+" "+str(repeats[0]["version"]))


def numeric_coverage(db, plan, *, parse=interval, hits=None):
    """Union of explicit complete card intervals, never inferred CSV coverage."""
    target = parse(plan["range"])
    if not target or not plan["people"] or not all(plan.get(k) for k in SCOPE):
        return None
    start, end = target
    spans = []
    for key, version, event in events(db):
        if (event["link"] != "confirmed" or event["coverage"] != "complete"
                or event["result"] not in ("found","not_found")
                or set(plan["people"]) != set(event["people"])
                or sorted(plan["variants"]) != sorted(event["variants"])
                or any(plan[k] != event.get(k) for k in ("resource","locator","period","query",*SCOPE))):
            continue
        span = parse(event["range"])
        if not span or span != parse(event["reviewed"]):
            continue
        lo, hi = max(start, span[0]), min(end, span[1])
        if lo <= hi:
            spans.append((lo, hi))
            if hits is not None:
                hits.append(event["result"])
    reviewed = []
    gaps = []
    cursor = start
    for lo, hi in sorted(spans):
        if lo > cursor:
            gaps.append([cursor, lo-1])
        if reviewed and lo <= cursor:
            reviewed[-1][1] = max(reviewed[-1][1], hi)
        else:
            reviewed.append([lo, hi])
        cursor = max(cursor, hi+1)
    if cursor <= end:
        gaps.append([cursor,end])
    return dict(reviewed=reviewed, gaps=gaps)


def brief_check(result):
    rows = result.pop("matches")
    result["counts"] = dict(Counter(m["decision"] for m in rows))
    result["examples"] = [{k:m[k] for k in ("key","version","event","decision","result","reviewed","uncovered")} for m in rows[:3]]
    result["details_omitted"] = bool(rows)
    for field in ("register_candidates","unassigned_candidates"):
        candidates = result[field]
        result[field+"_count"] = len(candidates)
        result[field] = candidates[:3]
        result["details_omitted"] |= len(candidates) > 3


def check(db, plan, validators, unsafe, reg):
    require = validators["require"]
    require(isinstance(plan,dict) and PLAN <= plan.keys() <= PLAN.union(SCOPE),"invalid_plan")
    for field in plan.keys()-{"people","variants"}:
        validators["text"](plan[field],unsafe)
    validators["identifier"](plan["resource"],unsafe)
    validators["strings"](plan["variants"],unsafe)
    ids = validators["strings"](plan["people"],unsafe)
    rows = matches(db, plan)
    order = ("unavailable","repeat_found","repeat_not_found","overlap","candidate")
    state = next((name for name in order if any(m["decision"] == name for m in rows)),"new")
    restrictions = [dict(key=k,version=v,event=e["id"],result=e["result"]) for k,v,e in events(db)
                    if e["resource"] == plan["resource"] and e["result"] in ("blocked","unread")]
    restrictions.extend(scan_holds(db,plan))
    legacy = []
    unassigned = []
    wanted = words(plan["query"])
    for path,v,n,row in reg.get("log",[]):
        people = split_ids(row,"target_person_ids")
        query = row.get("query","")
        if not query:
            continue
        if query.lstrip().startswith(("{","[")):
            try:
                query = json.dumps(json.loads(query),ensure_ascii=False)
            except (ValueError, RecursionError):
                pass
        same_source = norm(row.get("source_or_domain","")) == norm(plan["resource"])
        if ids.intersection(people) and (words(query) == wanted or
                                         (same_source and wanted and wanted <= words(query))):
            legacy.append(origin(path,v,n))
        elif (not people and wanted and norm(row.get("source_or_domain","")) == norm(plan["resource"])
              and wanted <= words(query)):
            # Structured skill queries can contain additional field names.
            # A lexical match without a person ID is only a lead.
            unassigned.append(origin(path,v,n))
    if (legacy or unassigned) and state=="new":
        state = "candidate"
    if restrictions:
        state = "unavailable"
    return ids,dict(decision=state,matches=rows,restrictions=restrictions,access_checked=False,
                    register_candidates=legacy,unassigned_candidates=unassigned,coverage_complete=False)


def registers(db, boundary, tables):
    result = {}
    for path,kind in tables.items():
        row = db.execute("select v.id,v.body from versions v join current c using(id) where v.path=?", (path,)).fetchone()
        if row:
            result[kind] = [(path,row[0],n,r) for n,r in boundary["register_records"](kind,row[1])]
    return result


def split_ids(row, field):
    return [s.strip() for s in re.split("[;,]",row.get(field,"")) if s.strip()]


def origin(path,version,line):
    return dict(key=path,version=version,line=line)


def persons(reg):
    return {r["person_id"].strip():r["preferred_label"] for _,_,_,r in reg.get("people",[])}


def person(db,reg,term,brief):
    names = persons(reg)
    selected = [term] if term in names else [pid for pid,name in names.items() if norm(name)==norm(term)]
    report = dict(candidates=[dict(id=p,name=names[p]) for p in selected],claims=[],searches=[],
                  records=[],unconfirmed=[],logs=[],gaps=["GEDCOM not mapped","stored revision only"])
    if len(selected)!=1:
        report["gaps"].append("ambiguous person" if selected else "unknown person")
        return report
    pid = selected[0]
    report["artifacts"] = []
    for path,v,n,row in reg.get("artifacts",[]):
        if pid in split_ids(row,"person_ids"):
            report["artifacts"].append(dict(origin=origin(path,v,n),**{k:row.get(k,"") for k in
                ("artifact_id","status","independence_group","record_date","archival_reference")}))
    for path,v,n,row in reg.get("search",[]):
        if pid in split_ids(row,"relevant_ids"):
            report["unconfirmed"].append(dict(origin=origin(path,v,n),id=row["search_id"],coverage="unknown"))

    for path,v,n,row in reg.get("claims",[]):
        if pid in split_ids(row,"subject_person_ids"):
            report["claims"].append(dict(origin=origin(path,v,n),**{k:row.get(k,"") for k in
                ("claim_id","claim_text","status","artifact_ids","contradicting_artifact_ids","next_action")}))
    for path,v,n,row in reg.get("log",[]):
        if pid in split_ids(row,"target_person_ids"):
            report["logs"].append(dict(origin=origin(path,v,n),id=row["search_id"],result=row["result_status"],
                                       coverage="unknown",next=row.get("next_step","")))
    scans = list(scan_rows(db))
    for key,v,card,_ in cards(db):
        if not active(card):
            continue
        linked = False
        for event in card.get("searches",[]):
            if pid not in event["people"]:
                continue
            confirmed = event["link"] == "confirmed"
            linked |= confirmed
            target = report["searches"] if confirmed else report["unconfirmed"]
            fields = ("id","date","timestamp","resource","locator","period","range","reviewed","result","coverage","link",*SCOPE)
            item = {k:event[k] for k in fields if k in event} if brief else event
            resource = next(r for r in card["resources"] if r["key"]==event["resource"])
            holds = list(scan_holds(db,event,scans))
            if holds:
                item = dict(item,scan_reviews=holds,recorded_coverage=item["coverage"],coverage="unknown")
                report["gaps"].append("human scan review "+event["id"])
            target.append(dict(key=key,version=v,collection=resource["collection"],**item))
            if event["coverage"] != "complete":
                report["gaps"].append(event["id"]+" "+event["coverage"])
        if pid in card.get("people",[]):
            report["records"].append(dict(key=key,version=v,status=card["status"],next=card["next"],
                summary=card["summary"],confirmed_event=linked))
    if not report["searches"]:
        report["gaps"].append("no confirmed event in stored cards")
    return report


def justified(db, event):
    if not event["repeat_reason"]:
        return False
    for ref in event["evidence"]:
        if ref["key"].startswith("@"):
            row = db.execute("select body from versions where id=? and path=?",
                             (ref["version"],ref["key"])).fetchone()
            for old in json.loads(row[0]).get("searches",[]):
                result = compare(event,old)
                if old["id"] != event["id"] and result and result[0].startswith("repeat_"):
                    return True
    return False


def summary(db, since):
    rows = [card for _,vid,card,_ in cards(db) if vid>since and active(card)
            and card["kind"] in ("finding","hypothesis","check")]
    searches = [s for c in rows for s in c.get("searches",[])]
    scans = [x for x in scan_rows(db) if x["status"]!="excluded"]
    return dict(open_scan_reviews_total=len(scans),unconfirmed_events=sum(s["link"]!="confirmed" for s in searches),
                since=since,research_cards=len(rows),unlinked=sum(not c.get("people") for c in rows),
                events=len(searches),unknown_coverage=sum(s["coverage"]=="unknown" for s in searches),
                justified_repeats=sum(justified(db,s) for s in searches),
                resources=sorted({s["resource"] for s in searches}))


def backfill(db,reg):
    rows = []
    baseline = db.execute("select digest from versions join baseline using(id) where versions.path='WORKLOG.md'").fetchone()
    names = persons(reg)
    def append(ref, kind, people, proposed, state, **extra):
        stable = hashlib.sha256(json.dumps([baseline,ref],sort_keys=True).encode()).hexdigest()
        rows.append(dict(origin=ref,origin_id=stable,kind=kind,state=state,people=people,
                         candidates=proposed,conflict=len(proposed)>1,**extra))
    for key,v,card,current in cards(db,True):
        people = card.get("people",[])
        text = norm(card["summary"])
        proposed = [pid for pid,name in names.items() if not people and norm(name)
                    and re.search(r"(?<!\w)"+re.escape(norm(name))+r"(?!\w)",text)]
        append(origin(key,v,0),"card",people,proposed,"active" if current and active(card) else "historical",
               status=card["status"],unresolved=[p for p in people if p not in names])
    for kind,field in (("log","target_person_ids"),("search","relevant_ids"),("claims","subject_person_ids"),
                       ("artifacts","person_ids"),("relations","person_a_id")):
        for path,v,n,row in reg.get(kind,[]):
            people = split_ids(row,field)
            if kind=="relations":
                people += split_ids(row,"person_b_id")
            append(origin(path,v,n),kind,people if kind!="search" else [],
                   [i for i in people if i in names] if kind=="search" else [],"register",
                   unresolved=[i for i in people if i not in names])
    return dict(dry_run=True,rows=rows,unlinked=sum(not r["people"] for r in rows),
                conflicts=sum(r["conflict"] for r in rows),gedcom_checked=False,worklog_checked=False)


def participant_lines(db, pid):
    """Match only the event's own lines. Fail closed on unfamiliar serialization."""
    if not pid.strip():
        raise ValueError("empty person")
    allowed = set()
    for _,vid,card,_ in cards(db):
        if not active(card) or not card.get("searches"):
            continue
        raw = db.execute("select body from versions where id=?", (vid,)).fetchone()[0]
        if raw != json.dumps(card,ensure_ascii=False,indent=1,sort_keys=True).encode():
            raise ValueError("unknown card layout")
        lines = raw.decode().splitlines()
        start = lines.index(' "searches": [')+2
        for event in card["searches"]:
            size = len(json.dumps(event,ensure_ascii=False,indent=1,sort_keys=True).splitlines())
            if event["link"]=="confirmed" and pid in event["people"]:
                allowed.update((vid,n) for n in range(start,start+size))
            start += size
    return allowed
