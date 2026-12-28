"""Private cross-register and family audits over a verified read-only session."""
from collections import Counter, defaultdict
import json
import os
import re


# These checks are scoped to one request with unchanged inputs. Methodological
# review, permissions and source reading remain with the operator and skill.
COVERED = {
    "history": ("search_log","artifact_references","same_recorded_conditions"),
    "relations": ("claim_links","opposition","declared_groups","shared_support"),
    "family": ("tree_digest","reciprocal_links","birth_death_citations"),
    "inventory": ("primary_hashes","duplicate_digests","log_links","claim_backlinks"),
}


def require(ok):
    if not ok:
        raise ValueError("invalid or stale investigation")


def route(q,registered):
    require(isinstance(q,dict))
    if set(q)=={"tree","tree_sha256","family"}:
        require(all(isinstance(x,str) and x.strip() for x in q.values()))
        require(re.fullmatch("[0-9a-f]{64}",q["tree_sha256"]))
        return "family"
    require(set(q)=={"scope"} and q["scope"] in ("relations","inventory","history"))
    require(q["scope"]!="inventory" or registered)
    return q["scope"]


def safe(r,value):
    if len(value)<=160 and value.strip():
        try:
            return r.events["text"](value,r.UNSAFE_CARD)
        except ValueError:
            pass
    return ""


def question(item,plan,check,scans,r,offset,limit):
    """Keep the plan, claim evidence and person-level search context distinct."""
    queue = {}
    gaps = set(item["gaps"])
    result = dict(schema=1,scenario="claim",revision=item["revision"],authorized=False,network_authorized=False,
                  kinship_verified=False,independence_verified=False,coverage_complete=False,
                  claim=dict(id=item["claim_id"],text=safe(r,item["text"]),status=safe(r,item["status"]),
                             truncated=item["truncated"]),repeat_decision="not_checked",
                  next_step=item["next_step"],search_scope=item["search_scope"],
                  verification_scope="registered file bytes only",registered=item["registered"],
                  redacted=item["redacted"],foreign_cases=item["foreign_cases"])
    if item["truncated"] or item["text"] and not result["claim"]["text"]:
        gaps.add("claim_text_omitted")
    if check is not None:
        require(plan["people"] and set(plan["people"])<=set(item["subjects"]))
        result.update(check_search=check,repeat_decision=check["decision"])
        if check.get("status_code"):
            result.update(status_code=check["status_code"],next_step="review_search_plan")
            gaps.add("review_search_plan")
        for hold in check["restrictions"]:
            if hold.get("result")=="human_reading":
                queue[hold["key"]] = "plan"
    else:
        gaps.add("search_plan_not_checked")
    for hold in item["scan_holds"]:
        queue.setdefault(hold["key"],"document")
    # A previous search for a subject is context. Its scans do not establish
    # that the proposed search covered any page or that it concerns this claim.
    for name in ("confirmed_searches","unconfirmed_searches"):
        for row in item[name]:
            for key in row.pop("scan_keys",[]):
                queue.setdefault(key,"subject_search")
    by_key = {row["key"]:row for row in scans[0]}
    if any(by_key[key]["status"]=="possible" for key in queue):
        gaps.add("possible_reading_needs_verification")
    item["scan_queue"] = [dict(scope=scope,key=key,version=by_key[key]["version"],
                               status=by_key[key]["status"],**{k:safe(r,by_key[key][k]) for k in
                               ("resource","locator","range","reason")}) for key,scope in queue.items()]
    result["invalid_scan_cards"] = len(scans[1])
    if scans[1]:
        gaps.add("invalid_scan_cards")
    if queue or scans[1] or "human_scan_review" in gaps:
        result.update(status_code=2,next_step="human_scan_review")
        gaps.add("human_scan_review")
    end = offset+limit
    counts = {}
    for name in ("subjects","support","against","confirmed_searches","unconfirmed_searches","scan_queue"):
        counts[name] = len(item[name])
        result[name] = item[name][offset:end]
    for name in ("confirmed_searches","unconfirmed_searches"):
        for row in result[name]:
            for key in ("result","locator","reviewed","resource"):
                if row.get(key):
                    row[key] = safe(r,row[key])
                    if not row[key]:
                        gaps.add("search_details_omitted")
    for side in ("support","against"):
        docs = []
        for row in result[side]:
            locator = safe(r,row["locator"])
            if not locator:
                gaps.add("review_locator")
            docs.append(dict(artifact_id=row["artifact_id"],version=row["version"],line=row["line"],
                             locator=locator,primary=row["registered"]["primary"],hash_state=row["hash_state"],
                             reference_state=row["reference_state"],shared=row.get("shared_source_review",False)))
        result[side] = docs
    result.update(counts=counts,next_offset=end if end<max(counts.values()) else None,
                  gaps=sorted(gaps),details_omitted=True)
    return result


def restrict_ids(report):
    """For private local triage. No source excerpts, free-form status or arbitrary IDs."""
    def check(value):
        require(isinstance(value,str) and re.fullmatch(r"[A-Z]{1,4}-?[0-9]{1,12}(?:-?[A-Za-z])?",value))
    statuses = {"hypothesis","contradicted","rejected","confirmed","supported","disputed",
                "unverified","verified","probable","possible","single-source","unknown","open","unresolved"}
    for claim in report["claims"]:
        check(claim["id"])
        for field in ("subjects","support","against"):
            for value in claim[field]:
                check(value)
        if claim["status"] not in statuses:
            claim["status"] = "other"
    log = report["log"]
    for pid,ids in log["by_person"].items():
        check(pid)
        for sid in ids:
            check(sid)
    if "last_by_row" in log:
        check(log["last_by_row"])
    report["ids_only"] = True


def rollup(report,reg,r):
    """Group identical checks without dropping exceptions, order or review gates."""
    require(report["ids_only"])
    claims = report.pop("claims")
    documents = report.pop("documents")
    report["people_count"] = len(report["log"]["by_person"])
    report["document_count"] = len(documents)
    report["claim_count"] = len(claims)
    report["contradicted_without_opposition"] = [
        c["id"] for c in claims if c["status"]=="contradicted" and not c["against"]]
    report["claim_columns"] = ["id","subjects","support","against"]
    report["rows"] = [[c[key] for key in report["claim_columns"]] for c in claims]
    def group(entries):
        groups = {}
        for identifier,state in entries:
            key = json.dumps(state,sort_keys=True)
            groups.setdefault(key,dict(state=state,ids=[]))["ids"].append(identifier)
        return list(groups.values())
    report["claim_checks"] = group((c["id"],{k:v for k,v in c.items()
                                      if k not in report["claim_columns"]}) for c in claims)
    report["file_checks"] = group(documents.items())
    # Only IDs already checked by restrict_ids may cross from auxiliary tables.
    split = r.review["split_ids"]
    direct = defaultdict(set)
    selected = {c["id"] for c in claims}
    for c in claims:
        for aid in c["support"]+c["against"]:
            direct[aid].add(c["id"])
    discrepancies = {}
    outside = Counter()
    for _,_,_,row in reg["artifacts"]:
        aid = row["artifact_id"].strip()
        if "related_claim_ids" not in row:
            continue
        reverse = selected.intersection(split(row,"related_claim_ids"))
        if aid not in documents:
            outside.update(reverse)
            continue
        if direct[aid]!=reverse:
            discrepancies[aid] = dict(forward_only=sorted(direct[aid]-reverse),
                                      reverse_only=sorted(reverse-direct[aid]))
    report["selected_backlink_gaps"] = discrepancies
    report["backlinks_available"] = any("related_claim_ids" in row for _,_,_,row in reg["artifacts"])
    report["unlisted_sources_per_claim"] = dict(outside) if report["backlinks_available"] else None
    # Count distinct claim/document pairs, including reverse-only references
    # whose documents are outside the authorized file selection.
    report["backlink_pairs"] = None
    if report["backlinks_available"]:
        reverse_only = outside.copy()
        for gap in discrepancies.values():
            reverse_only.update(gap["reverse_only"])
        report["backlink_pairs"] = dict(
            forward_only=sum(len(gap["forward_only"]) for gap in discrepancies.values()),
            reverse_only=sum(reverse_only.values()),reverse_only_by_claim=dict(reverse_only))
    mentions = Counter()
    for _,_,_,row in reg["log"]:
        if not split(row,"target_person_ids"):
            mentions.update(set(split(row,"artifact_ids")).intersection(documents))
    report["unassigned_mentions"] = dict(mentions)
    report["rollup"] = True


def connected_item(item):
    # Discard potentially long, repeated search bodies before the next claim.
    keys = {h["key"] for h in item.pop("scan_holds")}
    for section in ("confirmed_searches","unconfirmed_searches"):
        for event in item.pop(section):
            keys.update(event.get("scan_keys",[]))
    item["hold_keys"] = keys
    return item


def connected(items,reg,r,scans,offset,limit):
    """Project verified claims once, keeping log associations separate from proof."""
    people, used, states, claims = set(), defaultdict(set), {}, []
    holds = set()
    for item in items:
        cid = item["claim_id"]
        people.update(item["subjects"])
        claim = dict(id=cid,status=safe(r,item["status"]),subjects=item["subjects"],
                     gaps=item["gaps"],next_step=item["next_step"],
                     confirmed_searches=item["counts"]["confirmed_searches"],
                     unconfirmed_searches=item["counts"]["unconfirmed_searches"])
        holds.update(item["hold_keys"])
        for side in ("support","against"):
            claim[side] = []
            for doc in item[side]:
                aid = doc["artifact_id"]
                used[aid].add(cid)
                claim[side].append(aid)
                states[aid] = dict(primary=doc["registered"]["primary"],reference=doc["reference_state"],
                                   hash_state=doc["hash_state"],shared=doc.get("shared_source_review",False))
        claims.append(claim)
    require("log" in reg)
    matched,unassigned,seen = [],0,set()
    by_person = {pid:[] for pid in sorted(people)}
    for _,_,line,row in reg["log"]:
        sid = row["search_id"].strip()
        require(sid and sid not in seen)
        seen.add(sid)
        targets = set(r.review["split_ids"](row,"target_person_ids"))
        unassigned += not targets
        if targets & people:
            matched.append((sid,line,row,targets & people))
    end = offset+limit
    statuses = defaultdict(list)
    for sid,line,row,targets in matched[offset:end]:
        for pid in targets:
            by_person[pid].append(sid)
        statuses[r.review["search_status"](row.get("result_status",""))].append(sid)
    log = dict(total=len(seen),unique=len(matched),unassigned=unassigned,by_person=by_person,by_status=dict(statuses),
               next_offset=end if end<len(matched) else None,page_coverage="unknown")
    if matched:
        sid,line,row,_ = matched[-1]
        stamp = row.get("timestamp","").strip()
        log.update(last_by_row=sid,last_line=line,chronology_verified=False,
                   same_timestamp=sum(t[2].get("timestamp","").strip()==stamp for t in matched) if stamp else None)
    held = bool(holds or scans[1] or any("human_scan_review" in c["gaps"] for c in claims))
    return dict(scenario="connected_claims",claims=claims,log=log,documents=states,
                reused={k:sorted(v) for k,v in used.items() if len(v)>1},
                redacted=items[0]["redacted"],foreign_cases=items[0]["foreign_cases"],
                scan_holds=len(holds),invalid_scan_cards=len(scans[1]),status_code=2 if held else 0,
                next_step="human_scan_review" if held else "review_originals_before_repeat",
                repeat_decision="not_checked",coverage_complete=False,kinship_verified=False,
                independence_verified=False,details_omitted=True,authorized=False,network_authorized=False)


def relations(tables,ids,r):
    output = []
    uses = Counter()
    risk,ambiguous,redacted = [],set(),[]
    for key,row in tables["relations"].items():
        row = r.case_format["relationship"](row)
        claims = ids(row,"claim_ids")
        direct = set(ids(row,"supporting_artifact_ids"))
        support = direct.copy()
        against = set(ids(row,"contradicting_artifact_ids"))
        for cid in claims:
            claim = tables["claims"][cid]
            support.update(ids(claim,"artifact_ids"))
            against.update(ids(claim,"contradicting_artifact_ids"))
        uses.update(sorted(support))
        groups = set()
        leads = {aid for aid in support if r.case_format["lead_only"](tables["artifacts"][aid])}
        for aid in support-leads:
            group = safe(r,tables["artifacts"][aid].get("independence_group","").strip())
            if not group or re.search("[;,]",group):
                ambiguous.add(aid)
            else:
                groups.add(group)
        status = safe(r,row.get("status",""))
        if row.get("status") and not status:
            redacted.append(key)
        sources=r.case_format["physical_groups"](tables["artifacts"][aid] for aid in support-leads
            if tables["artifacts"][aid].get("independence_group","").strip() in groups)
        if len(sources)<2 or against:
            risk.append(key)
        output.append(dict(id=key,people=[row["person_a_id"],row["person_b_id"]],claims=claims,
            support=sorted(support),against=sorted(against),groups=sorted(groups),
            only_claim=sorted(support-direct),lead_only=sorted(leads),status=status,
            distinct_source_sets=len(sources),overlapping_groups=[origin for origin in sources if len(origin)>1]))
    return dict(relations=output,shared=sorted(k for k,n in uses.items() if n>1),risk=risk,
                automatic_proof=False,independence_verified=False,
                unknown_group=sorted(ambiguous),redacted_status=redacted,
                next="Review opposition and fewer than two declared groups first. Check common origins.")


def conditions_key(row):
    # Only decode the canonical event_scope representation produced by Kit.
    raw = row.get("filters","")
    required = {"period","locator","range","variants","reviewed","coverage","repeat_reason"}
    try:
        scope = json.loads(raw)
        if (isinstance(scope,dict) and required <= scope.keys()
                and scope.keys() <= required | {"filters","fonds","inventory","resource_version","followups"}
                and json.dumps(scope,ensure_ascii=False,sort_keys=True,separators=(",",":"))==raw):
            for field in ("repeat_reason","reviewed","coverage"):
                del scope[field]
            markers = scope.get("followups")
            if isinstance(markers,list) and markers and all(
                    isinstance(m,str) and re.fullmatch("followup=[0-9a-f]{20}",m) for m in markers):
                del scope["followups"]
            raw = json.dumps(scope,sort_keys=True)
    except (ValueError,RecursionError):
        pass
    return (raw, *(row.get(field,"") for field in (
        "research_goal","query","language_locale","locator","period","resource_version",
        "fonds","inventory","range","variants")))


def history(tables,ids,search_status):
    """Group recorded conditions without treating identical requests as proof of coverage."""
    statuses, people, sources, same = defaultdict(list), defaultdict(list), set(), defaultdict(list)
    unassigned, linked, missing, blockers = [], {}, {}, []
    for key,row in tables["log"].items():
        statuses[search_status(row.get("result_status",""))].append(key)
        targets = sorted(ids(row,"target_person_ids"))
        if not targets:
            unassigned.append(key)
        for person in targets:
            people[person].append(key)
        if row.get("blocker","").strip():
            blockers.append(key)
        refs = ids(row,"artifact_ids")
        if refs:
            linked[key] = refs
            absent = [aid for aid in refs if aid not in tables["artifacts"]]
            if absent:
                missing[key] = absent
        source = row.get("source_or_domain","").strip()
        if source:
            sources.add(source)
        if targets and source and row.get("query","").strip():
            same[tuple(targets),source,conditions_key(row)].append(key)
    return dict(events=len(tables["log"]),resources=len(sources),
                statuses={k:len(v) for k,v in statuses.items()},by_status=dict(statuses),
                people=dict(people),unassigned=unassigned,with_blocker=blockers,
                artifact_refs=linked,missing_refs=missing,
                repeat_candidates=[group for group in same.values() if len(group)>1],
                next="Review original rows, blockers, local files and changed scope before research prepare. "
                     "Unassigned events are context only. No page coverage inferred.")


def inventory(tables,ids,catalog,lookup):
    verified,no_path,mismatch,counter,unassigned = [],[],[],[],[]
    snapshots = {}
    logs,forward,digests = defaultdict(set),defaultdict(set),defaultdict(list)
    warnings = {}
    for key,row in tables["artifacts"].items():
        info = lookup(key)
        registered = info["registered"]
        digest = info["registered_sha256"]
        if digest:
            digests[digest].append(key)
        state = registered["primary"]
        if "source_snapshot" in info:
            snapshots[key] = info["source_snapshot"]["state"]
        elif not row.get("local_path"):
            no_path.append(key)
        elif state=="verified":
            verified.append(key)
        else:
            mismatch.append(key)
        issues = []
        if key in snapshots:
            if snapshots[key]!="verified":
                issues.append("source_snapshot_"+snapshots[key])
        elif state!="verified":
            issues.append(state)
        if info["hash_state"] in ("invalid","conflict"):
            issues.append(info["hash_state"])
        if registered["malformed_components"] or any(
                p["state"]!="verified" for p in registered["components"]):
            issues.append("review_components")
        if issues:
            warnings[key] = issues
    for key,row in tables["log"].items():
        if not ids(row,"target_person_ids"):
            unassigned.append(key)
        for aid in ids(row,"artifact_ids"):
            logs[aid].add(key)
    for key,row in tables["claims"].items():
        opposition = ids(row,"contradicting_artifact_ids")
        if opposition:
            counter.append(key)
        for aid in ids(row,"artifact_ids")+opposition:
            forward[aid].add(key)
    duplicates = sorted(sorted(group) for group in digests.values() if len(group)>1)
    focus = set(logs).union(*duplicates)
    links = []
    discrepancies = {}
    for key,row in tables["artifacts"].items():
        reverse = set(ids(row,"related_claim_ids"))
        extra = sorted(reverse-forward[key])
        if extra or forward[key]-reverse:
            discrepancies[key] = dict(reverse_only=extra,forward_only=sorted(forward[key]-reverse))
        if key in focus:
            links.append(dict(id=key,logs=sorted(logs[key]),claims=sorted(forward[key]),reverse_only=extra))
    return dict(verified=verified,no_path=no_path,mismatch=mismatch,duplicates=duplicates,
                source_snapshots=snapshots,
                unassigned=unassigned,links=links,counter=counter,discrepancies=discrepancies,
                warnings=warnings,verification_scope="primary file bytes only",
                foreign_cases=catalog["foreign_cases"],redacted=catalog["redacted"],
                next="Review mismatches, one-way links and unassigned searches before repeating a search.")


def pointer(value):
    match = re.fullmatch(r"@([^@]+)@",value)
    return match[1] if match else None


def family(fields,fid,r):
    return family_batch(fields,{fid},r)[fid]


def family_batch(fields,requested,r):
    """Two passes per verified tree, with no reuse across trees or visits."""
    families = {}
    wanted = set()
    active = None
    for depth,xid,tag,value,line in fields:
        if depth==0:
            active = xid if tag=="FAM" and xid in requested else None
            if active:
                families[active] = []
        elif depth==1 and active and tag in ("HUSB","WIFE","CHIL"):
            key = pointer(value)
            require(key and safe(r,key))
            families[active].append((key,tag))
            wanted.add(key)
    require(families.keys()==requested)
    links,events,titles = defaultdict(set),defaultdict(list),defaultdict(list)
    omissions,partial,missing = defaultdict(set),defaultdict(set),defaultdict(set)
    event = source = None
    def put(row,key,value):
        require(key not in row)
        row[key] = safe(r,value)
        if value and not row[key]:
            omissions[owner].add(line)
    for depth,xid,tag,value,line in fields:
        if depth<=2:
            source = None
        if depth<=1:
            event = None
        if depth==0:
            owner,kind = xid,tag
        elif depth==1 and kind=="SOUR" and tag=="TITL":
            titles[owner].append((line,value))
        elif kind=="INDI" and owner in wanted:
            if depth==1 and tag in ("FAMC","FAMS"):
                links[owner].add((tag,pointer(value)))
            elif depth==1 and tag in ("BIRT","DEAT"):
                event = dict(event=tag,line=line,sources=[])
                events[owner].append(event)
            elif depth==2 and event and tag in ("DATE","PLAC"):
                put(event,"date" if tag=="DATE" else "place",value)
            elif depth==2 and event and tag=="SOUR":
                key = pointer(value)
                if not key or not safe(r,key):
                    omissions[owner].add(line)
                    continue
                source = dict(id=key)
                event["sources"].append(source)
            elif depth==3 and source and tag=="PAGE":
                put(source,"page",value)
    labels = {}
    for key,items in events.items():
        for event in items:
            event.setdefault("date","")
            event.setdefault("place","")
            for ref in event["sources"]:
                sid = ref["id"]
                if sid not in labels:
                    names = titles[sid]
                    labels[sid] = safe(r,names[0][1]) if len(names)==1 else ""
                ref["title"] = labels[sid]
                if not ref["title"]:
                    omissions[key].update(n for n,_ in titles[sid])
                ref.setdefault("page","")
                if not ref["page"] or not ref["title"]:
                    partial[key].add(event["line"])
            if not any(s["title"].strip() and s["page"].strip() for s in event["sources"]):
                missing[key].add(event["line"])
    reports = {}
    for fid,rows in families.items():
        members = [dict(id=k,role=role,events=events[k],
                        reciprocal=("FAMC" if role=="CHIL" else "FAMS",fid) in links[k])
                   for k,role in rows]
        people = {k for k,_ in rows}
        used = Counter(s["id"] for k in people for e in events[k] for s in e["sources"])
        def lines(index):
            return sorted({n for k in people for n in index[k]})
        reports[fid] = dict(members=members,reused=sorted(k for k,n in used.items() if n>1),
            missing=lines(missing),original_read=False,partial=lines(partial),omitted_lines=lines(omissions),
            next="Review missing reciprocal links and incomplete citations against original records.")
    return reports


def cross_family(reports):
    """Repeated citations by one person never count as two people's sources."""
    people,owners = {},defaultdict(set)
    for report in reports.values():
        for member in report["members"]:
            key = member["id"]
            if key in people:
                continue
            people[key] = member["events"]
            for event in member["events"]:
                for ref in event["sources"]:
                    owners[ref["id"]].add(key)
    counts = Counter(k for report in reports.values() for k in {m["id"] for m in report["members"]})
    return dict(shared=sorted(k for k,n in counts.items() if n>1),
                sources=sorted(k for k,v in owners.items() if len(v)>1),
                uncovered=sorted(k for k,v in people.items() if not v))


def check_catalog(options,specs,r,app):
    """Validate an optional visit pin. Audit data always comes from live inputs."""
    if options.catalog is None:
        return
    data = r.reviewed_input(*options.catalog,"catalog")
    cat = json.loads(data,object_pairs_hook=r.unique_object)
    require(type(cat["schema"]) is int and cat["schema"]==1 and cat["workspace"]==r.workspace_id())
    api = app.load("catalog",r.ROOT)
    index = app.load("local_index",r.ROOT)
    api.check_scope(cat,r,index)
    api.check_policy_origins(cat,r)
    key = app.load("dispatch",r.ROOT).selected_file(cat["tree"],{".ged"},index,tree=True)
    # Family audits check this exact tree against live scope and bytes at
    # both boundaries. Other audits still need an independent tree check.
    if not any(name=="family" for name,_ in specs):
        require(key in app.load("intake",r.ROOT).scope(r,app)["trees"])
        require(r.sha(r.read(key,exact=True))==cat["sha256"])
    for name,q in specs:
        if name=="family":
            require(key==q["tree"] and cat["sha256"]==q["tree_sha256"])


def investigate(raw,options,r,app,db,retired,header,guard):
    require(len(raw)<=65536)
    obj = json.loads(raw.decode("utf-8"),object_pairs_hook=r.unique_object)
    requests = obj if isinstance(obj,list) else [obj]
    require(1<=len(requests)<=100)
    specs,order = [],[]
    for q in requests:
        spec = (route(q,options.registered),q)
        if spec not in specs:
            specs.append(spec)
        order.append(specs.index(spec))
    root = r.ROOT.lstat()
    with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
        require(os.path.samestat(root,r.ROOT.lstat()))
        r.verify_documents(db,retired,True)
        check_catalog(options,specs,r,app)
        api = app.load("evidence",r.ROOT)
        snap = api.Snapshot(db,header["revision"],r.case_format,r.boundary)
        tables = {name:{k:item["fields"] for k,item in snap.rows[name].items()}
                  for name in ("relations","artifacts","claims","log")}
        scopes = {name for name,_ in specs}
        trees = {}
        if "inventory" in scopes:
            local = app.load("local_first",r.ROOT)
            pins = [(item["line"],item["fields"]) for item in snap.rows["artifacts"].values()]
            catalog = local.inventory_snapshot(r,app,pins)
            hashes = {k:v for k,v in catalog["documents"].items() if k not in retired and k not in r.REGISTERS}
            pinned = {k:v for k,v in catalog["registered"].items() if k not in retired}
            for key,digest in db.execute(
                    "select v.path,v.digest from versions v join current c using(id) where v.kind='markdown'"):
                if key in hashes:
                    require(hashes[key]==digest)
            lookup = local.claim_index(r,app,db,hashes,snapshot=snap,pinned=pinned)[3]
        if "family" in scopes:
            intake = app.load("intake",r.ROOT)
            allowed = intake.scope(r,app)["trees"]
            validator = app.load("validate_gedcom",r.ROOT)
            groups = defaultdict(set)
            for name,q in specs:
                if name=="family":
                    groups[q["tree"]].add(q["family"])
        fact = app.load("fact",r.ROOT)
        scans = fact.scan_snapshot(db,r)
        holds = sum(row["status"] in ("pending","unclear","stale") for row in scans[0])
        possible = sum(row["status"]=="possible" for row in scans[0])
        results = []
        for name,q in specs:
            if name=="relations":
                report = relations(tables,api.ids,r)
            elif name=="history":
                report = history(tables,api.ids,r.review["search_status"])
            elif name=="inventory":
                report = inventory(tables,api.ids,catalog,lookup)
            else:
                key = q["tree"]
                require(key in allowed)
                if key not in trees:
                    data = r.read(key,exact=True)
                    require(r.sha(data)==q["tree_sha256"])
                    fields = validator.validated_fields(data,numbered=True)
                    trees[key] = (q["tree_sha256"],family_batch(fields,groups[key],r))
                    del data,fields
                digest,reports = trees[key]
                require(digest==q["tree_sha256"])
                report = reports[q["family"]]
                report["tree_sha256"] = digest
            report.update(**header,scenario=name,covered_checks=COVERED[name],authorized=False,coverage_complete=False,
                          human_review_pending=holds,invalid_scan_cards=len(scans[1]),possible_readings=possible)
            results.append(report)
        guard()
        if "inventory" in scopes:
            require(local.inventory_snapshot(r,app,pins)==catalog)
        r.verify_documents(db,retired,True)
        result = (dict(**header,results=results,order=order,authorized=False,coverage_complete=False)
                  if isinstance(obj,list) else results[0])
        if isinstance(obj,list) and len(trees)==1:
            result["cross"] = cross_family(next(iter(trees.values()))[1])
        require(fact.scan_snapshot(db,r)==scans)
        if holds or scans[1]:
            result.update(status_code=2,next_step="human_scan_review")
        verify_final_inputs(options,specs,r,app,trees)
        return result


def verify_final_inputs(options,specs,r,app,trees):
    check_catalog(options,specs,r,app)
    if trees:
        intake = app.load("intake",r.ROOT)
        require(set(trees)<=intake.scope(r,app)["trees"])
        for key,(digest,_) in trees.items():
            require(r.sha(r.read(key,exact=True))==digest)
