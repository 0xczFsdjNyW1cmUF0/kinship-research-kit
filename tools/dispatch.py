"""Private checks before assigning a search. Never open a GEDCOM or CSV locator."""
from collections import defaultdict, deque
import contextlib
import io
import json
from pathlib import Path
import re
import runpy
import shutil

PREFIX = "krk-dispatch-"
MEDIA = {".png",".jpg",".jpeg",".tif",".tiff",".heic",".pdf",".webp",".jp2",".djvu"}


def require(ok, message="invalid dispatch request"):
    if not ok:
        raise ValueError(message)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",",":")).encode()


def document_reader():
    return runpy.run_path(str(Path(__file__).with_name("onboard_text.py")))["plain_document"]


def selected_file(path, extensions, index, *, tree=False):
    require(isinstance(path, str) and path and path == Path(path).as_posix()
            and not Path(path).is_absolute() and "\\" not in path and ":" not in path
            and Path(path).suffix.casefold() in extensions)
    for part in Path(path).parts:
        require(not part.startswith(".") and
                (part.casefold() not in index.INDEX_SKIP or (tree and part == "gedcom-working")))
    return path


def tree_report(raw, spec, r):
    unsafe = r.UNSAFE_CARD
    fields = runpy.run_path(str(Path(__file__).with_name("validate_gedcom.py")))["validated_fields"](raw)
    records = defaultdict(list)
    types = {}
    for depth, key, tag, value in fields:
        if depth == 0:
            owner = key
            if key:
                r.events["text"](key,unsafe)
                types[key] = tag
        elif owner:
            records[owner].append((depth,tag,value))
    target = spec["xref"]
    require(types.get(target) == "INDI", "unknown person pointer")
    for key, rows in records.items():
        for depth, tag, value in rows:
            if depth==1 and tag=="REFN" and types[key]=="INDI" and (
                    (key==target and value!=spec["person"]) or (key!=target and value==spec["person"])):
                raise ValueError("review conflicting REFN")
    refs = set()
    seen = set()
    queue = deque([target])
    facts = []
    citations = []
    files = set()
    omitted = 0
    parental = {v[1:-1] for d,t,v in records[target] if d==1 and t=="FAMC"}
    while queue:
        owner = queue.popleft()
        if owner in seen:
            continue
        seen.add(owner)
        kind = types[owner]
        for depth, tag, value in records[owner]:
            if depth == 1:
                event = tag
            if kind in ("INDI","FAM") and event not in (spec["event"],"SOUR","OBJE","NOTE","SNOTE","FAMS","FAMC"):
                continue
            if tag == "FAMC" or (tag=="FAMS" and kind != "INDI"):
                continue
            if tag in ("SOUR","NOTE","SNOTE","OBJE","REPO","FAMC","FAMS"):
                pointer = re.fullmatch(r"@([^@]+)@",value)
                if pointer and pointer[1] in types:
                    refs.add(pointer[1])
                    queue.append(pointer[1])
                    continue
            if tag == "FILE":
                files.add(value)
            if tag in ("NOTE","SNOTE","TEXT","FILE"):
                omitted += 1
                continue
            fact = kind in ("INDI","FAM") and event == spec["event"] and (
                depth == 1 or (depth == 2 and tag in ("DATE","PLAC","TYPE")))
            if fact or tag in ("SOUR","PAGE","TITL","CALN"):
                if unsafe.search(value) or len(value) > 160 or tag in ("PHON","EMAIL","ADDR","SSN") or tag.startswith("_"):
                    omitted += 1
                    continue
                (facts if fact else citations).append(dict(owner=owner,tag=tag,value=value))
    return dict(xref=target,event=spec["event"],facts=facts,citations=citations,
                parental_families_omitted=len(parental),linked_records=sorted(refs), withheld=omitted, file_references=len(files)), files


def media_report(index, paths, references, terms, sha, allowed):
    # Inventory metadata only. File contents require an explicit reviewed path.
    candidates = []
    inventory = []
    groups = defaultdict(list)
    for path in paths:
        selected_file(path, MEDIA, index)
        groups[sha(index.read(path))].append(path)
    for key, stamp in index.inventory():
        if key not in allowed or Path(key).suffix.casefold() not in MEDIA:
            continue
        inventory.append((key,stamp))
        if key in references or key in paths or any(
                re.search(r"(?<![^\W_])"+re.escape(term)+r"(?![^\W_])",key,re.I) for term in terms):
            candidates.append(dict(key=key, exact_link=key in references, hashed=key in paths))
    keys = {k for k,_ in inventory}
    require(set(paths) <= keys,"media inventory changed")
    return dict(groups=dict(groups), candidates=sorted(candidates,key=lambda x:x["key"]),
                indexed=len(inventory), unmatched_links=len(references-keys),
                inventory_sha256=sha(encode(sorted(inventory))), content_complete=False)


def inputs(r, a, db):
    from types import SimpleNamespace
    index = SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name("local_index.py")),
                                             init_globals={"WORKSPACE":r.ROOT}))
    raw = r.reviewed_input(a.plan,a.sha256,"dispatch")
    try:
        plan = json.loads(raw.decode("utf-8-sig"),object_pairs_hook=r.unique_object)
    except (ValueError,RecursionError):
        raise ValueError("invalid dispatch JSON") from None
    r.events["fields"](plan,"schema search tree media")
    require(type(plan["schema"]) is int and plan["schema"] == 1)
    spec = plan["tree"]
    r.events["fields"](spec,"path sha256 person xref event")
    for value in spec.values():
        r.events["text"](value,r.UNSAFE_CARD)
    require(re.fullmatch("[A-Z_0-9]+",spec["event"]))
    r.events["strings"](plan["media"],r.UNSAFE_CARD)
    reg = r.review["registers"](db,r.boundary,r.REGISTERS)
    search = plan["search"]
    ids,check = r.review["check"](db,search,r.events,r.UNSAFE_CARD,reg)
    pid = spec["person"]
    require(ids == {pid} and pid in r.review["persons"](reg),"unknown or ambiguous person")
    path = selected_file(spec["path"],{".ged"},index,tree=True)
    app = r.catalog_app
    scope = app.load("intake",r.ROOT).scope(r,app)
    require(path in scope["trees"] and set(plan["media"])<=scope["documents"],"outside active case")
    data = r.read(path,exact=True)
    require(r.sha(data)==spec["sha256"],"changed tree")
    tree,refs = tree_report(data,spec,r)
    media = media_report(index,plan["media"],refs,[spec["xref"],pid,search["locator"]],r.sha,scope["documents"])
    for candidate in media["candidates"]:
        r.events["text"](candidate["key"],r.UNSAFE_CARD)
    identity = app.load("identity",r.ROOT)
    journal = identity.history(r,app)
    states = identity.live_states(path,r,app,journal)
    pair = spec["xref"],pid
    require(states.get(pair,"confirm")=="confirm" and not any(
        key!=pair and (key[0]==pair[0] or key[1]==pid) and
        (status=="confirm" or (status=="stale" and states.get(pair)!="confirm"))
        for key,status in states.items()),"review identity conflict")
    tree["mapping"] = states.get(pair,"unmapped")
    api = app.load("capture",r.ROOT)
    owners = {spec["xref"]} | {f["owner"] for f in tree["facts"]}
    stored = api.selected({(x,spec["event"]) for x in owners},r,app,
                          SimpleNamespace(selected_file=selected_file),index,allowed_trees=scope["trees"])
    media["saved"] = [x for x in stored if x["tree"]==path and x["tree_current"]]
    media["other_or_stale"] = len(stored)-len(media["saved"])
    person = r.review["person"](db,reg,pid,False)
    # Bind local evidence and objections to the same review as the search plan.
    if person["claims"]:
        # Dispatch reads only reviewed media. Full hash discovery belongs to
        # local-first, not each page of a multi-agent reservation.
        inventory = {key:digest for digest,paths in media["groups"].items() for key in paths}
        inventory.update({item["file"]:item["sha256"] for item in media["saved"]})
        media["hash_scope"] = "reviewed_media_and_saved_captures"
        media["local_inventory_sha256"] = r.sha(encode(inventory))
        by_digest = defaultdict(list)
        for key in sorted(inventory):
            by_digest[inventory[key]].append(key)
        local = app.load("local_first",r.ROOT)
        artifacts = {row["artifact_id"].strip():row for _,_,_,row in reg.get("artifacts",[])}
        for claim in person["claims"]:
            claim["next_argv"] = ["local-first","--claim",claim["claim_id"],"--json"]
            for field,side in (("artifact_ids","support"),("contradicting_artifact_ids","against")):
                states = {}
                for aid in r.review["split_ids"](claim,field):
                    state = local.documents(artifacts[aid],inventory,by_digest)["hash_state"] if aid in artifacts else "missing"
                    states[state] = states.get(state,0)+1
                claim[side] = states
    coverage = r.review["numeric_coverage"](db,search) if not check["restrictions"] else None
    r.review["brief_check"](check)
    return plan,dict(tree=tree,media=media,claims=person["claims"],artifacts=person["artifacts"],
                     history=check,ranges=coverage)


def fingerprint(r, search):
    return r.sha(encode({k:search.get(k) for k in (*r.review["PLAN"],*r.review["SCOPE"])}))


def slots(db,r):
    for key,v,card,_ in r.review["cards"](db):
        if not key.startswith("@"+PREFIX) or card["status"] != "reserved":
            continue
        owner, = db.execute("select author from versions where id=?",(v,)).fetchone()
        yield dict(key=key,version=v,owner=owner),json.loads(card["source"])


def space(r,reserved,requested):
    # A logical budget in this coordinator's database, not an OS allocation.
    free = shutil.disk_usage(r.ROOT).free
    return dict(reserved_mib=reserved,requested_mib=requested,minimum_free_mib=5120,
                available=free>(5120+reserved+requested)*1024**2)


def scratch(meta):
    size = meta.get("scratch_mib",0)  # Existing assignments predate the optional budget.
    require(type(size) is int and size>=0,"invalid reservation budget")
    return size


def ticket(slot,meta):
    return dict(schema=1,**slot,workspace=meta["workspace"],plan_sha256=meta["plan_sha256"],
                review_sha256=meta["review_sha256"],scratch_mib=scratch(meta))


def assignment(db,r,a):
    raw = r.reviewed_input(a.ticket,a.sha256,"assignment",limit=65536)
    try:
        item = json.loads(raw.decode("utf-8-sig"),object_pairs_hook=r.unique_object)
    except (ValueError,RecursionError):
        raise ValueError("invalid assignment ticket") from None
    require(isinstance(item,dict) and item.get("workspace")==r.workspace_id(),"wrong coordinator workspace")
    matches = [(s,m) for s,m in slots(db,r) if s["key"]==item.get("key")]
    require(len(matches)==1,"no active assignment")
    slot,meta = matches[0]
    require("plan_sha256" in meta and "review_sha256" in meta
            and (a.worker is None or a.worker==slot["owner"])
            and encode(item)==encode(ticket(slot,meta)),"assignment conflict")
    return dict(schema=1,**slot,active=True,authorized=False,revision=r.revision(db),
                plan_sha256=meta["plan_sha256"],scratch_mib=scratch(meta),coverage_complete=False)


def report_page(report,a,r,workspace):
    require(1<=a.page_size<=100,"invalid page size")
    groups = ((report,"claims"),(report,"artifacts"),
              (report["media"],"candidates"),(report["media"],"saved"))
    counts = {key:len(group[key]) for group,key in groups}
    pages = max(1,(max(counts.values())+a.page_size-1)//a.page_size)
    require(1<=a.page<=pages,"invalid dispatch page")
    report.update(counts=counts,pages=pages,page_size=a.page_size,details_omitted=pages>1)
    review = r.sha(encode([workspace,report]))
    def page_rows(page):
        start = (page-1)*a.page_size
        return {key:group[key][start:start+a.page_size] for group,key in groups}

    def receipt(page):
        return r.sha(encode(["dispatch-page-v1",review,page,page_rows(page)]))

    if a.reserve is None:
        require(not a.seen,"page receipts only apply to reservation")
    elif pages>1 or a.seen:
        require(len(a.seen)==pages and set(a.seen)=={
            receipt(page) for page in range(1,pages+1)},"review every dispatch page")
    report.update(page=a.page,next_page=a.page+1 if a.page<pages else None,
                  review_sha256=review,page_sha256=receipt(a.page))
    selected = page_rows(a.page)
    for group,key in groups:
        group[key] = selected[key]
    report["claim_ids"] = [c["claim_id"] for c in report["claims"]]
    report["artifact_ids"] = [c["artifact_id"] for c in report["artifacts"]]


def finish(db,r,a,recheck):
    active = [(slot,meta) for slot,meta in slots(db,r) if slot["key"]==a.key]
    require(len(active)==1,"no active assignment")
    slot,meta = active[0]
    require(slot["version"]==a.version and slot["owner"]==a.author,"assignment conflict")
    restored = meta["workspace"]!=r.workspace_id()
    require(restored==a.reconcile_restored and (not restored or a.cancel),"reconcile restored assignments")
    summary = "cancelled without coverage"
    if a.result:
        key,version = a.result
        row = r.head(db,key)
        require(key.startswith("@") and row and str(row[0])==version and row[0]>a.version,"stale result")
        body,author = db.execute("select body,author from versions where id=?",(row[0],)).fetchone()
        card = json.loads(body)
        prior_ids = {e["id"] for (raw,) in db.execute(
            "select body from versions where path=? and id<=?",(key,a.version))
            for e in json.loads(raw).get("searches",[])}
        require(author==a.author and card.get("schema")==2 and r.review["active"](card) and any(
            e["id"] not in prior_ids and e["link"]=="confirmed" and e["operator"]==a.author
            and fingerprint(r,e)==meta["search"]
            for e in card.get("searches",[])),"unrelated result")
        for event in card.get("searches",[]):
            if fingerprint(r,event)!=meta["search"] or event["result"] in ("blocked","unread"):
                continue
            names = r.review["resource_scope"](db,event["resource"])
            require(not any(r.review["access_holds"](db,names)),"resource unavailable")
            if event["coverage"]=="complete":
                require(r.review["consistent_range"](event),"invalid coverage")
                require(not any(h["status"]!="possible" or event["result"]!="found"
                                for h in r.review["scan_holds"](db,event,names=names)),"human reading required")
        summary = key+" "+version
    return save(db,r,a.key,a.version,a.author,"cancelled" if a.cancel else "reported",
                summary,meta,recheck)


def save(db,r,key,base,author,state,reason,meta,recheck):
    rev = r.revision(db)
    db.rollback()
    card = dict(id=key[1:],branch="dispatch",kind="handoff",status=state,summary=reason,
                next="Review coverage before assignment",source=encode(meta).decode(),base=base)
    v = r.write_cards(db,author,[card],expected=rev,recheck=recheck,dispatch=True)
    return dict(schema=1,key=key,revision=v,decision=state,owner=author,authorized=False,
                coverage_complete=False)


def area_keys(db, r, search):
    fields = ("resource","fonds","inventory","locator")
    def digest(values):
        return r.sha(encode([r.review["norm"](values.get(k,"")) for k in fields]))
    reference = r.review["archive"](search,hint=True)
    names = r.review["resource_scope"](db,search["resource"])
    # Persist only opaque area digests. Both ends of a reservation may
    # discover new aliases between the original review and a later check.
    parts = [r.review["archive_hint"](field,reference.get(field,"")) for field in fields[1:]]
    return dict(area=digest(search), archive_area=digest(dict(search,**reference)),
                alias_areas=sorted(r.sha(encode([name,parts])) for name in names))


def overlaps(meta, areas, span):
    previous = meta.get("span")
    if span and previous and max(span[0],previous[0]) > min(span[1],previous[1]):
        return False
    # Legacy digests do not disclose the original resource. An overlap
    # cannot safely be ruled out until the reservation is reconciled.
    return ("alias_areas" not in meta or meta["area"]==areas["area"]
            or meta.get("archive_area")==areas["archive_area"]
            or not set(meta["alias_areas"]).isdisjoint(areas["alias_areas"]))


def inspect(db,r,a,recheck):
    plan,report = inputs(r,a,db)
    search,spec = plan["search"],plan["tree"]
    areas = area_keys(db,r,search)
    question = r.sha(encode([spec["person"],spec["event"]]))
    span = r.review["interval"](search["range"])
    workspace = r.workspace_id()
    binding = r.sha(encode([workspace,a.sha256,report["media"]]))
    meta = dict(**areas,question=question,span=span,workspace=workspace,binding=binding,
                search=fingerprint(r,search))
    active = []
    reserved = 0
    for slot,old in slots(db,r):
        reserved += scratch(old)
        same = old["question"]==question
        overlap = overlaps(old,areas,span)
        if same or overlap:
            active.append(dict(slot,same_question=same,overlap=overlap,
                               legacy_area_unverified="alias_areas" not in old and old["area"]!=areas["area"],
                               same_inputs=old["binding"]==binding))
    ranges = report["ranges"]
    decision = ("blocked" if report["history"]["decision"]=="unavailable" else
                "in_progress" if active else "review_required" if not ranges else
                "already_reviewed" if not ranges["gaps"] else "narrow_range" if ranges["reviewed"]
                else "review_repeat" if report["history"]["decision"] in ("repeat_found","repeat_not_found","overlap")
                else "review_required" if report["history"]["decision"]=="candidate" else "review_local")
    rev = r.revision(db)
    report.update(schema=1,revision=rev,authorized=False,network_authorized=False,coverage_complete=False,
                  decision=decision,active=active,plan_sha256=a.sha256)
    report["space"] = space(r,reserved,a.scratch_mib)
    report_page(report,a,r,workspace)
    if a.reserve is None:
        require(a.review is None and a.reason is None)
        return report
    require(r.extended_format(db),"reserve requires cards-v2")
    require(decision=="review_local" and a.review==report["review_sha256"],"assignment requires fresh review")
    require(report["space"]["available"],"insufficient assignment space")
    meta.update(plan_sha256=a.sha256,review_sha256=a.review,scratch_mib=a.scratch_mib)
    r.events["text"](a.reason,r.UNSAFE_CARD)
    key = "@"+PREFIX+r.sha(encode([workspace,rev,meta]))
    require(not r.head(db,key))
    def confirm():
        if recheck:
            recheck()
        fresh = inputs(r,a,db)[1]
        require(workspace==r.workspace_id() and fresh["tree"]==report["tree"]
                and not fresh["history"]["restrictions"] and fresh["history"]["decision"]=="new"
                and area_keys(db,r,search)==areas
                and r.sha(encode([workspace,a.sha256,fresh["media"]]))==binding,
                "changed assignment inputs")
        require(space(r,sum(scratch(old) for _,old in slots(db,r)),0)["available"],
                "insufficient assignment space")
    result = save(db,r,key,0,a.reserve,"reserved",a.reason,meta,confirm)
    result["ticket"] = ticket(dict(key=key,version=result["revision"],owner=a.reserve),meta)
    return result


def run(db,a,r,recheck):
    identity = r.ROOT.lstat()
    with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",identity):
        require(r.os.path.samestat(identity,r.ROOT.lstat()))
        db.execute("begin")
        with contextlib.redirect_stdout(io.StringIO()):
            r.verify_snapshot(db,True)
        if a.cmd=="assignment":
            result = assignment(db,r,a)
            if recheck:
                recheck()
        else:
            result = finish(db,r,a,recheck) if a.cmd=="finish" else inspect(db,r,a,recheck)
    print(json.dumps(result))
