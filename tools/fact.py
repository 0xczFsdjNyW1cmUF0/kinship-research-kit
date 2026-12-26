"""Read-only event brief. A citation, a saved image and a claim are distinct."""
import argparse
from contextlib import closing, redirect_stdout
import io
import os
import re
import sys


def select(item,keys):
    return {k:item[k] for k in keys.split() if k in item}


def direct_files(tree,r,app):
    # The catalog flattens nested citation pointers. Only media immediately
    # under the event can be linked without inheriting a shared source.
    direct = set()
    for depth,xid,tag,value,line in app.load("validate_gedcom",r.ROOT).validated_fields(tree,numbered=True):
        if depth==0:
            owner = xid
        elif depth==1:
            event = line
        elif depth==2:
            media = tag=="OBJE"
            if media and re.fullmatch(r"@[^@]+@",value):
                direct.add((event,value[1:-1],None))
        elif depth==3 and media and tag=="FILE":
            direct.add((event,owner,value))
    return direct


def event_data(found,sections,gaps,direct):
    artifacts = set(found.get("event_digest_artifacts",[]))
    if found.get("source_id_collisions"):
        gaps.add("gedcom_source_id_collision")
    for entry in found["events"]:
        rows = entry["records"]
        fields = [f for row in rows for f in row["fields"]]
        ids = sorted({aid for row in rows for aid in row["artifacts"]})
        artifacts.update(ids)
        refs = [[row["owner"],row["line"],tag,x] for row in rows for tag,x in row["refs"]
                if tag in ("SOUR","OBJE")]
        anchor = select(entry,"owner role line")
        sections["events"].append(dict(anchor,fields=fields,refs=refs,artifact_ids=ids,
            gedcom_source_ids=sorted({ref[3] for ref in refs if ref[2]=="SOUR"})))
        if not any(f[2]=="PAGE" for f in fields):
            gaps.add("missing_page")
        if not any(ref[2]=="SOUR" for ref in refs) and not any(f[2]=="SOUR" for f in fields):
            gaps.add("missing_source")
        if entry["unresolved"] or any(row["unresolved"] for row in rows):
            gaps.add("unresolved_reference")
        for row in rows:
            for path in row.get("digest_files",[]):
                sections["source_files"].append(dict(anchor,file=path,sha256=found["documents"][path],
                    origin="gedcom_source_digest",record_owner=row["owner"],record_line=row["line"]))
            for path in row["files"]:
                linked = not path.lower().endswith((".csv",".tsv",".markdown")) and ((entry["line"],row["owner"],path) in direct or
                          (entry["line"],row["owner"],None) in direct and row["tag"]=="FILE")
                key = "copies" if linked else "source_files"
                sections[key].append(dict(anchor,file=path,sha256=found["documents"][path],
                    origin="gedcom_file",record_owner=row["owner"],record_line=row["line"]))
    for capture in found.get("captures",[]):
        artifacts.add(capture["artifact"])
        sections["copies"].append(dict(select(capture,"xref line receipt artifact file sha256 resource locator"),
                                       origin="receipt"))
    if found.get("other_captures"):
        gaps.add("other_or_stale_receipts")
    if not sections["events"]:
        gaps.add("event_not_linked")
    if not sections["copies"]:
        gaps.add("no_event_copy_verified")
    return artifacts


def reviewed_artifacts(found,snapshot,artifacts,sections,gaps):
    # A registered digest can recover renamed bytes without establishing
    # which event the page depicts. Keep these out of direct event copies.
    sections["hash_matches"] = [row for row in found["hash_matches"] if row["artifact_id"] in artifacts]
    sections["hash_warnings"] = [dict(artifact_id=aid,warnings=warnings)
                                 for aid,warnings in found["hash_warnings"].items() if aid in artifacts]
    if sections["hash_warnings"]:
        gaps.add("review_artifact_locations")
    mismatches = [row for row in found["hash_mismatches"] if row[0] in artifacts]
    # A shared source may cover many events. Only a direct event file or
    # a current receipt can move a claim beyond general person context.
    direct_hashes = {row["sha256"] for row in sections.get("copies",[]) if row["origin"]=="gedcom_file"}
    by_digest = {}
    for row in sections["hash_matches"]:
        if row["sha256"] in direct_hashes:
            by_digest.setdefault(row["sha256"],set()).add(row["artifact_id"])
    linked = {next(iter(ids)) for ids in by_digest.values() if len(ids)==1}
    if snapshot and linked.intersection(snapshot.leads):
        gaps.add("search_lead_only")
        linked.difference_update(snapshot.leads)
    if any(len(ids)>1 for ids in by_digest.values()):
        gaps.add("ambiguous_artifact_digest")
    for receipt in found.get("captures",[]):
        aid = receipt["artifact"]
        row = snapshot.rows["artifacts"].get(aid) if snapshot else None
        if not row:
            gaps.add("unregistered_receipt")
            continue
        if aid in snapshot.leads:
            gaps.add("search_lead_only")
            continue
        expected = row["fields"].get("sha256","").strip().lower()
        if not expected:
            gaps.add("no_registered_digest")
        elif expected!=receipt["sha256"]:
            pair = [aid,receipt["file"]]
            if pair not in mismatches:
                mismatches.append(pair)
        else:
            linked.add(aid)
    sections["hash_mismatches"] = mismatches
    if mismatches:
        gaps.add("artifact_hash_mismatch")
        artifacts.difference_update(aid for aid,_ in mismatches)
    if artifacts-linked and found.get("events"):
        gaps.add("unverified_artifact_reference")
    artifacts.intersection_update(linked)


def page_overlap(review,locator,span,fields):
    interval = review["interval"](span) if span else None
    if not locator or not interval:
        return None
    for line,_,tag,text in fields:
        if tag!="PAGE":
            continue
        match = re.fullmatch(r"(.+?)\s+(?:page|p\.?|стр\.?|с\.?)\s*(\d{1,12})",review["norm"](text))
        if (match and review["norm"](locator)==match[1]
                and interval[0]<=int(match[2])<=interval[1]):
            return line
    return None


def person_context(db,r,pid,reg,snapshot,artifacts,sections,gaps):
    review = r.review
    if pid not in review["persons"](reg):
        raise ValueError("unavailable stored person")
    person = review["person"](db,reg,pid,True)
    for row in person["claims"]:
        claim = snapshot.claim(row["claim_id"].strip(),brief=True)
        scope = "shared_artifact" if artifacts.intersection(claim["support"]+claim["against"]) else "person_context"
        sections["claims"].append(dict(select(claim,"claim_id status support against groups origin gaps"),
            scope=scope,text=claim["text"][:240],truncated=len(claim["text"])>240))
        if claim["against"]:
            sections["conflicts"].append(dict(kind="counterevidence",scope=scope,
                claim_id=claim["claim_id"],against=claim["against"]))
    sections["claims"].sort(key=lambda row:row["scope"]!="shared_artifact")
    if not any(c["scope"]=="shared_artifact" for c in sections["claims"]):
        gaps.add("no_claim_linked_by_artifact")
    if person["unconfirmed"]:
        gaps.add("unconfirmed_searches_omitted")
    if not person["searches"]:
        gaps.add("no_confirmed_card_search")
    holds = set()
    for row in person["searches"]:
        if row["coverage"]!="complete":
            gaps.add("search_coverage_incomplete")
        sections["searches"].append(dict(select(row,"id key version resource locator range reviewed result coverage"),
                                          scope="person_context"))
        holds.update(item["key"] for item in row.get("scan_reviews",[]))
    for path,version,line,row in reg.get("log",[]):
        if pid not in review["split_ids"](row,"target_person_ids"):
            continue
        sections["searches"].append(dict(scope="person_context",id=row["search_id"],
            result=row["result_status"],coverage="unknown",key=path,version=version,line=line,
            locator=row.get("locator",""),reviewed=row.get("reviewed","")))
    fields = [f for e in sections["events"] for f in e["fields"]]
    overlapping = []
    rest = []
    for search in sections["searches"]:
        line = page_overlap(review,search.get("locator",""),search.get("reviewed",""),fields)
        (overlapping if line else rest).append(search)
        if line and review["search_status"](search["result"]) in ("not_found","negative"):
            sections["conflicts"].append(dict(kind="possible_negative_overlap",search=search["id"],
                page_line=line,scope="locator_only"))
    sections["searches"] = overlapping + rest
    return holds


def scan_snapshot(db,r):
    legacy = []
    return list(r.review["scan_rows"](db,legacy)),legacy


def scan_context(scans,r,sections,holds,gaps):
    rows,legacy = scans
    def attached(row,key):
        return any(row["file"]==x["file"] or row["sha256"]==x["sha256"] for x in sections[key])
    fields = [f for e in sections["events"] for f in e["fields"]]
    for row in rows:
        copy = attached(row,"copies")
        source = attached(row,"source_files") or attached(row,"hash_matches")
        overlap = page_overlap(r.review,row["locator"],row["range"],fields)
        if copy or source or row["key"] in holds or overlap:
            scope = ("copy" if copy else "source_context" if source else
                     "person_context" if row["key"] in holds else "locator_only")
            sections["scan_reviews"].append(dict(select(row,"key version status resource locator range"),
                                                  scope=scope))
    if legacy:
        gaps.add("invalid_scan_cards")
    if any(row["status"] in ("pending","unclear","stale") for row in sections["scan_reviews"]):
        gaps.add("human_scan_review")
    if any(row["status"]=="possible" for row in sections["scan_reviews"]):
        gaps.add("possible_reading_needs_verification")


def run(a,r,app):
    with closing(r.connect(r.DB)) as db:
        root = r.ROOT.lstat()
        with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
            if not os.path.samestat(root,r.ROOT.lstat()):
                raise ValueError("changed workspace")
            db.execute("begin")
            return locked(a,r,app,db)


def locked(a,r,app,db,*,snapshot_retired=None):
    gate,index = app.load("dispatch",r.ROOT),app.load("local_index",r.ROOT)
    api = app.load("identity",r.ROOT)
    catalog = app.load("catalog",r.ROOT)
    page = argparse.Namespace(**vars(a))
    # The output cursor is independent of evidence verification. Check the
    # whole candidate set in one lookup using a single catalog snapshot.
    page.offset,page.limit,page.brief = 0,sys.maxsize,False
    batch,cat = catalog.find(page,r,index,gate,app,return_catalog=True)
    rows = batch["results"] if a.also else [batch]
    if len(rows)!=1+len(a.also) or any(row["next_offset"] is not None or
            len(row["candidates"])!=row["candidate_count"] for row in rows):
        raise ValueError("incomplete catalog")
    tree_path,tree_digest = cat["tree"],cat["sha256"]
    del cat
    history = api.history(r,app)
    states = api.live_states(tree_path,r,app,history)
    confirmed = {}
    for (xref,pid),state in states.items():
        if state=="confirm":
            confirmed.setdefault(xref,[]).append(pid)
    tree = r.read(tree_path,exact=True)
    if r.sha(tree)!=tree_digest:
        raise ValueError("changed tree")
    direct = direct_files(tree,r,app)
    if snapshot_retired is None:
        with redirect_stdout(io.StringIO()):
            _,retired = r.verify_snapshot(db,True)
    else:
        retired = snapshot_retired
        r.verify_documents(db,retired,True)
    revision = r.revision(db)
    people = []
    for row in rows:
        ids = confirmed.get(row["xref"],[])
        people.append(ids[0] if len(ids)==1 else None)
    needed = any(people) or any(row.get("captures") for row in rows)
    reg = r.review["registers"](db,r.boundary,r.REGISTERS) if needed else {}
    snapshot = None
    if any(people) or reg.get("artifacts"):
        snapshot = app.load("evidence",r.ROOT).Snapshot(db,revision,r.case_format,r.boundary)
    scans = scan_snapshot(db,r)
    results = [event_report(a,r,db,revision,found,pid,reg,snapshot,direct,scans)
               for found,pid in zip(rows,people)]
    # Recheck the entire union, including off-page candidates, origin
    # registers, current receipts and live identity dependencies.
    current = catalog.find(page,r,index,gate,app,return_catalog=True)[0]
    if (current!=batch or api.live_states(tree_path,r,app,history)!=states
            or scan_snapshot(db,r)!=scans):
        raise ValueError("changed batch dependencies")
    r.verify_documents(db,retired,True)
    app.recheck()
    if api.history(r,app)!=history or r.sha(r.read(tree_path,exact=True))!=tree_digest:
        raise ValueError("changed inputs")
    if a.also:
        return dict(schema=1,revision=revision,results=results,verified_fact=False,
                    coverage_complete=False,authorized=False)
    return results[0]


def event_report(a,r,db,revision,found,pid,reg,snapshot,direct,scans):
    sections = {k:[] for k in ("events","copies","source_files","claims","searches","conflicts","scan_reviews")}
    gaps = set()
    artifacts = event_data(found,sections,gaps,direct)
    holds = set()
    reviewed_artifacts(found,snapshot,artifacts,sections,gaps)
    if pid:
        holds = person_context(db,r,pid,reg,snapshot,artifacts,sections,gaps)
    else:
        gaps.add("no_current_identity")
    scan_context(scans,r,sections,holds,gaps)
    if gaps.intersection({"human_scan_review","invalid_scan_cards"}):
        step = "human_scan_review"
    elif sections["hash_mismatches"]:
        step = "verify_artifact_hash"
    elif not pid:
        step = "review_identity"
    elif sections["conflicts"] or "possible_reading_needs_verification" in gaps:
        step = "compare_original_and_counterevidence"
    elif not sections["events"]:
        step = "check_event_assignment"
    elif not sections["copies"] and sections["hash_matches"]:
        step = "review_registered_copy"
    elif not sections["copies"]:
        step = "locate_original"
    else:
        step = "inspect_original_and_locator"
    counts = {key:len(rows) for key,rows in sections.items()}
    if a.brief:
        return dict(schema=1,revision=revision,identity_confirmed=pid is not None,
                    candidate_count=found["candidate_count"],counts=counts,gaps=sorted(gaps),
                    conflict_kinds=sorted({row["kind"] for row in sections["conflicts"]}),
                    next_step=step,details_omitted=True,verified_fact=False,
                    coverage_complete=False,authorized=False)
    end = a.offset+a.limit
    return dict(schema=1,revision=revision,xref=found["xref"],event=found["event"],tree_sha256=found["tree_sha256"],
                candidate_count=found["candidate_count"],person_id=pid,counts=counts,gaps=sorted(gaps),next_step=step,
                next_offset=end if max(counts.values())>end else None,
                verified_fact=False,coverage_complete=False,authorized=False,
                **{k:rows[a.offset:end] for k,rows in sections.items()})


def main(args,r,app):
    parser = argparse.ArgumentParser(prog="fact",allow_abbrev=False)
    for name in ("catalog","digest","xref","event"):
        parser.add_argument(name)
    parser.add_argument("--json",action="store_true",required=True)
    parser.add_argument("--limit",type=int,default=5)
    parser.add_argument("--offset",type=int,default=0)
    parser.add_argument("--also",nargs=2,action="append",default=[],metavar=("XREF","EVENT"))
    parser.add_argument("--brief",action="store_true")
    a = parser.parse_args(args)
    if len(a.also)>=32:
        raise ValueError("use up to 32 events per batch")
    if not 1<=a.limit<=100 or a.offset<0:
        raise ValueError("invalid fact page")
    try:
        result = run(a,r,app)
        print(r.search_json(result,sort_keys=True))
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError,IndexError,OSError):
        raise ValueError("invalid or changed fact inputs, check catalog, identity and store drift") from None
