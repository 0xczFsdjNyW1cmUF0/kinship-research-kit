"""Read-only projections over a verified, case-local revision."""
from collections import Counter
from itertools import chain
import hashlib
import json
import re
import unicodedata

SCOPE = ("fonds","inventory","filters","resource_version")
PLAN = {"people","query","resource","period","locator","variants","range"}
INACTIVE = ("cancelled","withdrawn","superseded","retracted")


def search_status(value):
    """Classify a result for display only. Keep the receipt and CSV verbatim."""
    status = value.strip().casefold()
    if status in {"not-found","no_results"}:
        return "not_found"
    if status in {"found","partial","blocked","unread","negative","not_found"}:
        return status
    return "other"


def norm(s):
    return " ".join(unicodedata.normalize("NFKC",s).casefold().replace("ё","е").split())


def words(s):
    return Counter(re.findall(r"\w+",norm(s)))


def interval(value):
    match = re.fullmatch(r"([0-9]{1,12})(?:\s*[-–—]\s*([0-9]{1,12}))?",value.strip())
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


def inconsistent_blocker(event,meta):
    return bool(event.get("coverage")=="complete" and meta.get("blocker"))


def reviewed_cards(db):
    """Project historical receipt conflicts without changing a card, its CSV or its digest."""
    # cards() visits current versions newest first. A search-once receipt is
    # immutable and immediately follows its card, including before CSV export.
    receipt=None
    for key,vid,card,_ in cards(db):
        if receipt and receipt[0]==vid+1 and card.get("searches"):
            proof=receipt[1]
            if proof["source"]!=key:
                raise ValueError("invalid_search_receipt")
            payload=json.loads(proof["summary"])
            if (not isinstance(payload,dict) or not isinstance(payload.get("meta"),dict)
                    or payload.get("key")!=key or len(card["searches"])!=1
                    or payload.get("digest")!=hashlib.sha256(json.dumps(card,sort_keys=True).encode()).hexdigest()):
                raise ValueError("invalid_search_receipt")
            event,=card["searches"]
            if inconsistent_blocker(event,payload["meta"]):
                event.update(coverage_conflict="inconsistent_blocker",recorded_coverage=event["coverage"],
                             recorded_reviewed=event["reviewed"],coverage="unknown",reviewed=None)
        receipt=(vid,card) if key.startswith("@krk-search-receipt-") else None
        yield key,vid,card


def events(db):
    for key,vid,card in reviewed_cards(db):
        if active(card):
            for event in card.get("searches",[]):
                yield key,vid,event


# Match only a complete numeric reference, never a substring of a shelf mark.
# Prefix letters, suffixes, subdivisions and leading zeros remain significant.
LABELS = {"fonds": r"ф(?:онд)?", "inventory": r"оп(?:ись)?", "locator": r"д(?:ело)?"}
NUMBER = r"([0-9]{1,16})"
SEP = r"(?:\s*[,;.]\s*|\s+)"


def labelled(field):
    return LABELS[field] + r"(?:\.\s*|\s+|(?=№))(?:№\s*)?" + NUMBER


REFERENCE = re.compile(SEP.join(map(labelled, LABELS)), re.I)
SHORT_REFERENCE = re.compile(SEP.join(label + r"\.?\s*(?:№\s*)?" + NUMBER
                                      for label in LABELS.values()), re.I)


def archive(plan, *, hint=False):
    """Preserve raw identifiers outside the small unambiguous grammar."""
    result = {}
    for field in LABELS:
        if field not in plan:
            continue
        value = plan[field]
        match = re.fullmatch(labelled(field), value.strip(), re.I)
        result[field] = match[1] if match else value
    full = (SHORT_REFERENCE if hint else REFERENCE).fullmatch(plan["locator"].strip())
    if full:
        f, i, d = full.groups()
        if hint:
            result.setdefault("fonds", f)
            result.setdefault("inventory", i)
        if result.get("fonds") == f and result.get("inventory") == i:
            result["locator"] = d
        else:
            result["locator"] = f"ф.{f} оп.{i} д.{d}"
    return result


def plan_key(plan):
    """Comparable JSON scope; no authorization, archive aliases or inferred fields."""
    key = {k:plan[k] for k in PLAN.union(SCOPE) if k in plan}
    key.update(archive(plan))
    key.update(people=sorted(plan["people"]), variants=sorted(plan["variants"]))
    for label,parse in (("folio",folios),("number",interval)):
        span = parse(plan["range"])
        if span:
            key["range"] = [label,*span]
            break
    return key


def archive_hint(field, value):
    # Preserve component boundaries (1-23 is not 12-3) and letter prefixes.
    value = re.sub("^"+LABELS[field]+r"(?:[.]\s*|\s+|(?=[0-9№]))", "", value.strip(), flags=re.I)
    tokens = re.findall(r"[0-9]+|[^\W0-9_]+|[/+]", norm(value.replace("№","")))
    return [(v.lstrip("0") or "0") if v.isascii() and v.isdigit() else v for v in tokens]


def resource_names(value):
    name = norm(value)
    return {name, re.sub(r"^архив[. -]+","",name)} - {""}


def resource_scope(db, resource, incoming=()):
    """Follow all declared names, even past or ambiguous ones, for safety only."""
    graph = {}
    def connect(item):
        key = norm(item["key"])
        for value in (item["key"],item["name"],*item["aliases"]):
            for name in resource_names(value):
                graph.setdefault(key,set()).add(name)
                graph.setdefault(name,set()).add(key)
    for _,_,card,_ in cards(db,history=True):
        for item in card.get("resources",()):
            connect(item)
    row = db.execute("select v.body from versions v join current c on c.id=v.id "
                     "where v.path='sources/index.csv'").fetchone()
    if row:
        for item in resource_index(row[0]).values():
            connect(item)
    for item in incoming:
        connect(item)
    names = resource_names(resource)
    pending = list(names)
    while pending:
        for name in graph.get(pending.pop(),()):
            if name not in names:
                names.add(name)
                pending.append(name)
    return names


def access_holds(db, names):
    for k,v,event in events(db):
        if event["result"] in ("blocked","unread") and resource_names(event["resource"]) & names:
            yield dict(key=k,version=v,event=event["id"],result=event["result"])


def compare(plan, old, aliases=(), *, planned=False):
    hint = None
    if old["resource"] != plan["resource"]:
        if not resource_names(old["resource"]) & resource_names(plan["resource"]).union(aliases):
            return
        hint = "resource_alias"
    people = set(plan["people"])
    previous = set(old["people"])
    if people and previous and people.isdisjoint(previous):
        return
    missing = False
    desired_ref, prior_ref = archive(plan,hint=True), archive(old,hint=True)
    for field in (*LABELS,"period","filters","resource_version"):
        if (field in plan) != (field in old):
            missing = True
        if field in LABELS:
            if field not in desired_ref or field not in prior_ref:
                continue
            left,right = desired_ref[field],prior_ref[field]
            if left != right:
                a = archive_hint(field,left)
                if not a or a != archive_hint(field,right):
                    return
                hint = hint or "alternative_archive_notation"
        elif field in plan and field in old and plan[field] != old[field]:
            return
    if archive(plan) != archive(old) and not missing:
        hint = hint or "alternative_archive_notation"
    parse = folios if folios(plan["range"]) else interval
    desired = parse(plan["range"])
    previous_span = parse(old["range"])
    if desired and previous_span and max(desired[0],previous_span[0]) > min(desired[1],previous_span[1]):
        return
    query = norm(plan["query"])
    prior = norm(old["query"])
    variants = lambda e: sorted(map(norm,e["variants"]))
    if query != prior:
        if words(query) != words(prior) and query not in variants(old) and prior not in variants(plan):
            return
        return "candidate","word_order_or_variant",[]
    if hint:
        return "candidate",hint,[]
    if missing:
        return "candidate","incomplete_scope",[]
    if variants(plan) != variants(old):
        return "candidate","different_variants",[]
    if planned:
        # A proposed assignment conveys no result, participant link or coverage.
        if people and people==previous and ((desired and previous_span) or plan["range"]==old["range"]):
            return "overlap","overlapping_requests",[]
        return "candidate","review_scope",[]
    if old.get("coverage_conflict"):
        return "candidate",old["coverage_conflict"],[]
    if not people or people != previous or old["link"] != "confirmed" or plan.get("link","confirmed") != "confirmed":
        return "candidate","uncertain_participants",[]
    if old["result"] not in ("blocked","unread") and (old.get("method","pages")!="pages" or old.get("gaps")):
        return "candidate","limited_reading_method",[]
    covered = parse(old["range"] if old["coverage"] == "complete" else old["reviewed"] or "")
    def gap(i,j):
        if parse is folios:
            return "-".join(str(n//2)+"rv"[n%2] for n in (i,j))
        return f"{i}-{j}"
    if old["coverage"] == "complete":
        if covered and parse(old["reviewed"]) != covered:
            return "candidate","inconsistent_coverage",[]
        if not covered and old["range"] != old["reviewed"]:
            return "candidate","unparsed_range",[]
    if plan["range"] != old["range"] and not (desired and desired == previous_span):
        if not desired or not covered:
            return "candidate","unparsed_range",[]
        a,b = desired
        c,d = covered
        if b < c or a > d:
            return
        gaps = [gap(i,j) for i,j in ((a,c-1),(d+1,b)) if i <= j]
        return "overlap","overlapping_ranges",gaps
    if old["result"] in ("blocked","unread"):
        return "unavailable",old["result"],[]
    if old["coverage"] != "complete":
        gaps = []
        if desired and covered:
            a,b = desired
            c,d = covered
            gaps = [gap(i,j) for i,j in ((a,min(c-1,b)),(max(d+1,a),b)) if i <= j]
        return "overlap","incomplete_coverage",gaps
    reason = "equivalent_archive_notation" if any(plan.get(k)!=old.get(k) for k in LABELS) else "same_scope"
    if plan["query"]!=old["query"] or sorted(plan["variants"])!=sorted(old["variants"]):
        # Keep the repeat guard, but never credit normalized matches as exact page coverage.
        reason = "normalized_query_not_exact_coverage"
    return "repeat_"+old["result"],reason,[]


def matches(db, plan, correcting=None, aliases=()):
    rows = []
    for key,vid,old in events(db):
        if correcting == (key,old["id"]):
            continue
        result = compare(plan,old,aliases)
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


def scan_matches(path,digest):
    try:
        return hashlib.sha256(read_scan(path,exact=True)).hexdigest()==digest
    except (OSError,ValueError):
        return False


def scans_unchanged(observations):
    return all(scan_matches(path,digest)==matched for path,digest,matched in set(observations))


def reading_groups(db):
    for name,vid,raw in db.execute("""select v.path,v.id,v.body from versions v join current c using(id)
                                     where v.path glob '@krk-shift-frame-*' order by v.id"""):
        card=json.loads(raw)
        body=json.loads(card["summary"])
        scope={k:body[k] for k in ("resource","locator","range")}
        digest=hashlib.sha256(json.dumps(scope,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        if (name!="@krk-shift-frame-"+digest or body.get("schema")!=1 or card.get("kind")!="handoff" or
                card.get("branch")!="shift" or not body["questions"]):
            raise ValueError("invalid original request")
        yield dict(body,key=name,version=vid,status=card["status"])


def scan_rows(db,legacy=None,*,observations=None):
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
                valid = valid and item==original and writer==item["author"] and (card["base"]==0 or
                    db.execute("select 1 from versions where id=? and path=? and id<?",
                               (card["base"],key,vid)).fetchone())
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
        if status in ("excluded","possible","pending","unclear"):
            current = scan_matches(item["file"],item["sha256"])
            if observations is not None:
                # Bind both directions: loss of an original and restoration of a stale one.
                observations.append((item["file"],item["sha256"],current))
            if not current:
                item["previous_verdict"] = status
                status = "stale"
        yield dict(item,key=key,version=vid,status=status)


def scan_holds(db,plan,rows=None,*,names=None):
    missing=(item for item in reading_groups(db) if not item["task"])
    for item in chain(scan_rows(db) if rows is None else rows,missing):
        if item["status"]=="excluded":
            continue
        if names is None:
            names = resource_scope(db,plan["resource"])
        if not resource_names(item["resource"]) & names:
            continue
        # Flags have no separate fonds/inventory. A short shelf mark may
        # refer to the same file, even if a full reference cannot be proved.
        flagged = archive(dict(locator=item["locator"]),hint=True)
        desired = archive(dict(locator=plan["locator"]),hint=True)
        # A conflicting explicit field must not clear a hold on the locator.
        for field in ("fonds","inventory"):
            if field in plan:
                if field in desired and archive_hint(field,desired[field]) != archive_hint(field,plan[field]):
                    desired.pop(field)
                else:
                    desired[field] = plan[field]
        if any(archive_hint(field,flagged[field]) != archive_hint(field,desired[field])
               for field in flagged.keys() & desired.keys()):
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
        if event not in unchanged and event["result"] not in ("blocked","unread"):
            names = resource_scope(db,event["resource"],card.get("resources",()))
            if any(access_holds(db,names)) or any(
                    e["result"] in ("blocked","unread") and resource_names(e["resource"]) & names
                    for e in card["searches"]):
                raise invalid("resource_unavailable")
            if event["coverage"]=="complete":
                if any(h["status"]!="possible" or event["result"]!="found"
                       for h in scan_holds(db,event,scans,names=names)):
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


def numeric_coverage(db, plan, *, parse=interval, hits=None, event_ids=None):
    """Union of explicit complete card intervals, never inferred CSV coverage."""
    target = parse(plan["range"])
    if not target or not plan["people"] or not all(plan.get(k) for k in SCOPE):
        return None
    start, end = target
    reference = archive(plan)
    spans = []
    for key, version, event in events(db):
        if (event["link"] != "confirmed" or event["coverage"] != "complete"
                or event["result"] not in ("found","not_found")
                or set(plan["people"]) != set(event["people"])
                or sorted(plan["variants"]) != sorted(event["variants"])
                or reference != archive(event)
                or any(plan[k] != event.get(k) for k in ("resource","period","query","filters","resource_version"))):
            continue
        span = parse(event["range"])
        if not span or span != parse(event["reviewed"]):
            continue
        lo, hi = max(start, span[0]), min(end, span[1])
        if lo <= hi:
            spans.append((lo, hi))
            if event_ids is not None:
                event_ids.append(event["id"])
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
    normalized = sum(m["reason"]=="normalized_query_not_exact_coverage" for m in rows)
    if normalized:
        result["normalized_query_not_exact_coverage"] = normalized
    result["examples"] = [{k:m[k] for k in ("key","version","event","decision","reason","result","reviewed","uncovered")} for m in rows[:3]]
    result["details_omitted"] = bool(rows)
    for field in ("register_candidates","unassigned_candidates"):
        candidates = result[field]
        result[field+"_count"] = len(candidates)
        result[field] = candidates[:3]
        result["details_omitted"] |= len(candidates) > 3


def plan_field(name, value, validators, unsafe):
    if name in ("people","variants"):
        return validators["strings"](value,unsafe)
    return validators["identifier" if name=="resource" else "text"](value,unsafe)


def plan_problems(plan, validators, unsafe):
    """Report only fixed field names. Neither keys nor values from the input are safe to echo."""
    problems=dict(missing_fields=[],invalid_fields=[])
    if not isinstance(plan,dict):
        return dict(problems,reason="expected_plan_object")
    fields=PLAN.union(SCOPE)
    problems["missing_fields"]=sorted(PLAN-plan.keys())
    if plan.keys()-fields:
        problems["reason"]="unexpected_fields"
    for name in sorted(fields.intersection(plan)):
        try:
            plan_field(name,plan[name],validators,unsafe)
        except (ValueError,TypeError):
            problems["invalid_fields"].append(name)
    if "resource" in problems["invalid_fields"]:
        problems["requirements"]=dict(resource="identifier_letters_digits_underscore_dot_hyphen")
    return problems


def validate_plan(plan, validators, unsafe):
    """Validate the fixed request schema without opening any case or inventory."""
    require = validators["require"]
    require(isinstance(plan,dict) and PLAN <= plan.keys() <= PLAN.union(SCOPE),"invalid_plan")
    for field in plan.keys()-{"people"}:
        plan_field(field,plan[field],validators,unsafe)
    return plan_field("people",plan["people"],validators,unsafe)


def check(db, plan, validators, unsafe, reg, *, scans=None):
    ids = validate_plan(plan,validators,unsafe)
    names = resource_scope(db,plan["resource"])
    rows = matches(db, plan, aliases=names)
    order = ("unavailable","repeat_found","repeat_not_found","overlap","candidate")
    state = next((name for name in order if any(m["decision"] == name for m in rows)),"new")
    restrictions = list(access_holds(db,names))
    restrictions.extend(scan_holds(db,plan,scans,names=names))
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
        same_source = bool(resource_names(row.get("source_or_domain","")) & names)
        if ids.intersection(people) and (words(query) == wanted or
                                         (same_source and wanted and wanted <= words(query))):
            legacy.append(origin(path,v,n))
        elif (not people and wanted and same_source
              and wanted <= words(query)):
            # Structured skill queries can contain additional field names.
            # A lexical match without a person ID is only a lead.
            unassigned.append(origin(path,v,n))
    # Private legacy searches carry no verified page coverage. Surface their
    # row locations only, without exposing original queries or contact data.
    for path,v,n,row in reg.get("search",[]):
        query = words(row.get("query_description",""))
        if not wanted or not wanted <= query:
            continue
        people = split_ids(row,"relevant_ids")
        sources = split_ids(row,"databases")
        same = any(resource_names(s) & names for s in sources)
        if ids.intersection(people) and (wanted==query or same):
            legacy.append(origin(path,v,n))
        elif same and not people:
            unassigned.append(origin(path,v,n))
    if (legacy or unassigned) and state=="new":
        state = "candidate"
    if restrictions:
        state = "unavailable"
    return ids,dict(decision=state,authorized=False,network_authorized=False,matches=rows,restrictions=restrictions,access_checked=False,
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


def person(db,reg,term,brief,*,scan_observations=None,observed_scans=None):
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
    scans = list(scan_rows(db,observations=scan_observations)) if observed_scans is None else observed_scans
    for key,v,card in reviewed_cards(db):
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
            if event.get("coverage_conflict"):
                item=dict(item,coverage_conflict=event["coverage_conflict"],
                          recorded_coverage=event["recorded_coverage"],recorded_reviewed=event["recorded_reviewed"])
                report["gaps"].append("review conflicting coverage "+event["id"])
            resource = next(r for r in card["resources"] if r["key"]==event["resource"])
            holds = list(scan_holds(db,event,scans))
            if holds:
                item = dict(item,scan_reviews=holds,recorded_coverage=item.get("recorded_coverage",item["coverage"]),coverage="unknown")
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


def range_counts(db, searches, scans, known):
    """Count unions within one exact question, resource edition and coordinate system."""
    groups={}
    checked=0
    names={}
    for event in searches:
        if (event["link"]!="confirmed" or event["coverage"]!="complete"
                or event["result"] not in ("found","not_found") or not event["people"]
                or not set(event["people"]).issubset(known) or not all(event.get(k) for k in SCOPE)):
            continue
        parse=folios if folios(event["range"]) else interval
        span=parse(event["range"])
        if not span or parse(event["reviewed"])!=span:
            continue
        resource=event["resource"]
        if resource not in names:
            scope=resource_scope(db,resource)
            names[resource]=None if any(access_holds(db,scope)) else scope
        if names[resource] is None or any(scan_holds(db,event,scans,names=names[resource])):
            continue
        key=plan_key(event)
        unit=key.pop("range")[0]
        groups.setdefault((unit,json.dumps(key,sort_keys=True)),[]).append(span)
        checked+=1
    total=0
    for spans in groups.values():
        end=None
        for lo,hi in sorted(spans):
            if end is None or lo>end+1:
                total+=1
            end=hi if end is None else max(hi,end)
    return dict(verified_ranges=total,verified_range_events=checked,coverage_complete=False)


def summary(db, since, known, *, observed_scans=None):
    current = [card for _,vid,card in reviewed_cards(db) if vid>since and active(card)]
    rows = [card for card in current if card["kind"] in ("finding","hypothesis","check")]
    searches = [s for c in current for s in c.get("searches",[])]
    flags = scan_rows(db) if observed_scans is None else observed_scans
    scans = [x for x in flags if x["status"]!="excluded"]
    return dict(open_scan_reviews_total=len(scans),unconfirmed_events=sum(s["link"]!="confirmed" for s in searches),
                since=since,research_cards=len(rows),unlinked=sum(not c.get("people") for c in rows),
                cards_without_searches=sum("searches" not in c for c in rows),
                cards_with_events=sum(bool(c.get("searches")) for c in rows),
                all_event_cards=sum(bool(c.get("searches")) for c in current),
                cards_with_empty_searches=sum(c.get("searches")==[] for c in rows),
                events=len(searches),unknown_coverage=sum(s["coverage"]=="unknown" for s in searches),
                conflicting_coverage_events=sum("coverage_conflict" in s for s in searches),
                justified_repeats=sum(justified(db,s) for s in searches),
                resources=sorted({s["resource"] for s in searches}),
                **range_counts(db,searches,scans,known))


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
