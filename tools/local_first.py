"""Read-only local evidence and search context before planning any search."""
import argparse
from collections import defaultdict
from contextlib import closing, redirect_stdout
import io
import json
import os
import re


def searches(db,r,subjects,artifacts,scans,*,include_scans=False,registers=None):
    """A confirmed person link says nothing about a particular claim."""
    review = r.review
    for key,version,event in review["events"](db):
        people = sorted(subjects.intersection(event["people"]))
        if not people:
            continue
        holds = review["scan_holds"](db,event,scans)
        details = {"scan_keys":[item["key"] for item in holds]} if include_scans else {}
        hold = bool(details["scan_keys"]) if include_scans else any(holds)
        confirmed = event["link"]=="confirmed"
        coverage = event["coverage"] if confirmed and not hold else "unknown"
        yield dict(key=key,version=version,people=people,link=event["link"],
                   id=event["id"],coverage=coverage,result=event["result"],
                   resource=event["resource"],locator=event["locator"],
                   reviewed=event["reviewed"],human_review=hold,**details)
    tables = {k:v for k,v in r.REGISTERS.items() if v in ("log","search")}
    reg = registers if registers is not None else review["registers"](db,r.boundary,tables)
    for kind,field in (("log","target_person_ids"),("search","relevant_ids")):
        for key,version,line,row in reg.get(kind,[]):
            people = sorted(subjects.intersection(review["split_ids"](row,field)))
            shared = sorted(artifacts.intersection(review["split_ids"](row,"artifact_ids")))
            if people or shared:
                yield dict(key=key,version=version,line=line,people=people,link="unconfirmed",
                           shared_artifacts=shared,
                           id=row["search_id"],coverage="unknown",result=row.get("result_status",row.get("result_summary",""))[:160],
                           locator=row.get("locator",""),reviewed=row.get("reviewed",""))


def documents(row,hashes,by_digest):
    # Join against an independent inventory. Never resolve a register value.
    digest = row.get("sha256","").strip().lower()
    valid = bool(re.fullmatch("[a-f0-9]{64}",digest))
    named = {row.get(k,"") for k in ("local_path","source_url_or_path")} & hashes.keys()
    matches = by_digest.get(digest,[]) if valid else []
    conflicts = sorted(k for k in named if valid and hashes[k]!=digest)
    return dict(registered_sha256=digest if valid else None,
                hash_state=("invalid" if digest else "absent") if not valid else
                           "conflict" if conflicts else "match" if matches else "unresolved",
                named_files=sorted(named),conflicts=conflicts,match_count=len(matches),
                example_match=matches[0] if matches else None)


def select_claim(snapshot,evidence,lookup):
    """Prefer a usable citation for the first walkthrough. Keep uncited leads."""
    fallback = None
    for key,record in snapshot.rows["claims"].items():
        for field in ("artifact_ids","contradicting_artifact_ids"):
            for aid in evidence.ids(record["fields"],field):
                if aid not in snapshot.leads and lookup(aid)["hash_state"]=="match":
                    fields = snapshot.rows["artifacts"][aid]["fields"]
                    if fields.get("archival_reference","").strip():
                        return key
                    if fallback is None:
                        fallback = key
    return fallback


def claim_index(r,app,db,hashes,*,snapshot=None,pinned=None):
    """Build the case and file maps once inside the current read transaction."""
    revision = r.revision(db)
    evidence = app.load("evidence",r.ROOT)
    if snapshot is None:
        snapshot = evidence.Snapshot(db,revision,r.case_format,r.boundary)
    parts = app.load("intake",r.ROOT).components if pinned is not None else None
    by_digest = defaultdict(list)
    for path in sorted(hashes):
        by_digest[hashes[path]].append(path)

    links = app.load("relink",r.ROOT)
    paths = links.aliases(hashes)
    groups = app.load("link_repair",r.ROOT).shared(
        ((entry["line"],r.case_format["artifact_source"](entry["fields"])) for entry in snapshot.rows["artifacts"].values()),
        sheet_match=app.load("migration_catalog",r.ROOT).match_sheet)
    shared = {aid for group in groups if group["review_source"] for aid in group["artifact_ids"]}
    def lookup(aid):
        row = snapshot.rows["artifacts"][aid]["fields"]
        saved = r.case_format["source_snapshot"](row,pinned if pinned is not None else hashes)
        if saved:
            row = r.case_format["artifact_source"](row)
        info = documents(row,hashes,by_digest)
        info["identical_file_count"] = info["match_count"]
        state,files = links.resolve(row,paths,hashes)
        if state in {"digest_review","partial","ambiguous"} and info["hash_state"]!="invalid":
            info.update(hash_state="conflict",example_match=None,match_count=0,conflicts=sorted(set(info["conflicts"]+files)))
        info.update(reference_state=state,local_files=files)
        if saved:
            info.update(reference_state="source_snapshot",source_snapshot=saved)
        if aid in shared:
            info["shared_source_review"] = True
        if pinned is not None:
            # A pin may point outside the ordinary inventory. Do not add it
            # to a shared alias/digest index or follow a free-text locator.
            key = row.get("local_path")
            digest = info["registered_sha256"]
            status = "not_pinned"
            if key and digest:
                status = ("unavailable" if key not in pinned else
                          "verified" if pinned[key]==digest else "changed")
                if status=="verified" and key not in hashes:
                    info["identical_file_count"] += 1
                    if info["hash_state"]!="conflict":
                        info.update(hash_state="match",example_match=info["example_match"] or key,
                                    match_count=info["match_count"]+1)
                elif status=="changed":
                    info.update(hash_state="conflict",example_match=None,match_count=0,
                                conflicts=sorted(set(info["conflicts"]) | {key}))
            components = parts(row)
            info["registered"] = dict(primary=status,malformed_components=components is None,
                components=[dict(state="unavailable") if k not in pinned else
                            dict(state="verified" if pinned[k]==h else "changed",file=k)
                            for k,h in components or ()])
            if status=="verified":
                info["registered"]["file"] = key
        return info

    def scan_targets(row,info):
        names = {row.get("local_path"),row.get("source_url_or_path"),*info["local_files"]}
        digests = {info["registered_sha256"]}
        if pinned is not None:
            if info["registered"]["primary"]!="not_pinned":
                digests.add(pinned.get(row.get("local_path")))
            for path,h in parts(row) or ():
                names.add(path)
                digests.update((h,pinned.get(path)))
        digests.update(hashes.get(k) for k in names)
        digests.discard(None)
        return names,digests

    return revision,evidence,snapshot,lookup,scan_targets


def report(a,r,app,db,hashes,*,index=None,collect=None,observed_scans=None):
    revision,evidence,snapshot,lookup,scan_targets = index or claim_index(r,app,db,hashes)
    key = a.claim if a.claim is not None else select_claim(snapshot,evidence,lookup)
    base = dict(schema=1,revision=revision,claim_id=key,authorized=False,kinship_verified=False,
                independence_verified=False,coverage_complete=False,inventory_count=len(hashes))
    if key is None:
        return dict(base,state="no_hash_matched_claim",next_step="review_register_and_local_inventory")
    claim = snapshot.claim(key,brief=True)
    if claim["state"]!="present":
        raise ValueError("unknown claim")
    sections = dict(support=[],against=[],subjects=claim["subjects"],
                    confirmed_searches=[],unconfirmed_searches=[])
    gaps = set()
    scans = getattr(a,"question_scans",None)
    question = scans is not None
    if not question:
        # A shared observation must not change the separate question format.
        scans = list(r.review["scan_rows"](db)) if observed_scans is None else observed_scans
    statuses = {"pending","unclear","stale"}
    if question:
        statuses.add("possible")
    holds = {}
    pins = dict(primary_verified=0,primary_changed=0,primary_unavailable=0,
                component_sets=0,complete_sets=0,malformed_sets=0)
    for side in ("support","against"):
        for aid in claim[side]:
            row = snapshot.rows["artifacts"][aid]
            fields = row["fields"]
            info = lookup(aid)
            if "source_snapshot" in info:
                gaps.add("source_snapshot_"+info["source_snapshot"]["state"])
            if info.get("shared_source_review"):
                gaps.add("shared_source_review")
            if "registered" in info:
                details = info["registered"]
                if details["primary"]!="not_pinned":
                    pins["primary_"+details["primary"]] += 1
                if details["primary"] in ("changed","unavailable"):
                    gaps.add("registered_"+details["primary"])
                if details["malformed_components"]:
                    pins["malformed_sets"] += 1
                    gaps.add("malformed_component_set")
                if details["components"]:
                    pins["component_sets"] += 1
                    states = {item["state"] for item in details["components"]}
                    if states=={"verified"}:
                        pins["complete_sets"] += 1
                    else:
                        gaps.add("incomplete_component_set")
                    if "changed" in states:
                        gaps.add("component_changed")
            related_files,related_digests = scan_targets(fields,info)
            for scan in scans:
                if scan["status"] in statuses and (
                        scan["file"] in related_files or scan["sha256"] in related_digests):
                    gaps.add("human_scan_review")
                    holds[scan["key"]] = {k:scan[k] for k in ("key","version","status")}
            if info["hash_state"]!="match":
                gaps.add("hash_"+info["hash_state"])
            sections[side].append(dict(artifact_id=aid,version=row["version"],line=row["line"],
                locator=fields["archival_reference"][:200],group=fields.get("independence_group",""),**info))
    if not claim["support"]:
        gaps.add("no_listed_support")
    if set(claim["support"]).intersection(claim["against"]):
        gaps.add("same_artifact_on_both_sides")
    if sum(map(len,claim["groups"].values()))<len(claim["support"]):
        gaps.add("unknown_group")
    sections["scan_holds"] = list(holds.values())
    for item in searches(db,r,set(claim["subjects"]),set(claim["support"]+claim["against"]),scans,
                         include_scans=question,registers=getattr(a,"log_tables",None)):
        confirmed = item["link"]=="confirmed"
        sections["confirmed_searches" if confirmed else "unconfirmed_searches"].append(item)
        if item.get("human_review"):
            gaps.add("human_scan_review")
        if item["coverage"]!="complete":
            gaps.add("search_coverage_incomplete")
    if not sections["confirmed_searches"]:
        gaps.add("no_confirmed_subject_search")
    if "human_scan_review" in gaps:
        step = "human_scan_review"
    elif gaps.intersection({"hash_conflict","hash_invalid","registered_changed","component_changed"}):
        step = "verify_artifact_hash"
    elif gaps.intersection({"registered_unavailable","incomplete_component_set","malformed_component_set"}):
        step = "review_registered_materials"
    elif "shared_source_review" in gaps:
        step = "review_shared_source_digest"
    elif claim["against"]:
        step = "compare_original_and_counterevidence"
    elif gaps.intersection({"hash_absent","hash_unresolved","no_listed_support"}):
        step = "locate_and_verify_original"
    else:
        step = "inspect_original_and_locator"
    counts = {name:len(rows) for name,rows in sections.items()}
    if getattr(a,"registered",False):
        base["registered"] = pins
    end = a.offset+a.limit
    matched = {side:sum(item["hash_state"]=="match" for item in sections[side])
               for side in ("support","against")}
    base["byte_matches"] = {side:sum(item["identical_file_count"]>0 for item in sections[side])
                            for side in ("support","against")}
    if getattr(a,"bind_inventory",False):
        if collect is not None:
            collect.update(sections)
        base["page_digests"] = [
            r.sha(json.dumps({key:rows[i:i+a.limit] for key,rows in sections.items()},sort_keys=True).encode())
            for i in range(0,max(1,max(counts.values())),a.limit)]
        base["evidence_sha256"] = r.sha(json.dumps(sections,sort_keys=True).encode())
    return dict(base,state="present",hash_matches=matched,text=claim["text"][:240],truncated=len(claim["text"])>240,
                status=claim["status"],declared_support_groups=len(claim["groups"]),
                search_scope="subjects_or_shared_artifacts",gaps=sorted(gaps),next_step=step,counts=counts,
                next_offset=end if max(counts.values())>end else None,
                **{name:rows[a.offset:end] for name,rows in sections.items()})


def inventory_snapshot(r,app,pins=None):
    intake = app.load("intake",r.ROOT)
    catalog,selected = intake.catalog_and_pins(r,app,pins or (),case_only=True)
    if pins is not None:
        catalog["registered"] = selected
    return include_captures(r,app,catalog)


def include_captures(r,app,catalog,*,receipts=None):
    inventory = catalog["documents"]
    if (r.ROOT/"evidence-v1").exists():
        capture = app.load("capture",r.ROOT)
        saved = capture.selected(None,r,app,app.load("dispatch",r.ROOT),
                                 app.load("local_index",r.ROOT),allowed_trees=catalog["trees"])
        inventory.update({item["file"]:item["sha256"] for item in saved if item["tree_current"]})
        if receipts is not None:
            receipts.update(item["receipt"] for item in saved if item["tree_current"])
    return catalog


def run(a,r,app,*,pin_selection=None):
    with closing(r.connect(r.DB)) as db:
        root = r.ROOT.lstat()
        with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
            if not os.path.samestat(root,r.ROOT.lstat()):
                raise ValueError("changed workspace")
            db.execute("begin")
            with redirect_stdout(io.StringIO()):
                _,retired = r.verify_snapshot(db,True)
            if getattr(app,"scope_revision",None) is not None and r.revision(db)!=app.scope_revision:
                exc=ValueError("changed plan revision")
                exc.revision=r.revision(db)
                raise exc
            return verified_claims(a,r,app,db,retired,pin_selection)


def verified_claims(a,r,app,db,retired,pin_selection=None,*,project=None,finish=None,fingerprints=None):
    """Caller owns the evidence lock, snapshot and live document verification."""
    current = {key:digest for key,digest in db.execute(
        "select v.path,v.digest from versions v join current c using(id) where v.kind='markdown'")
        if key not in retired and key not in r.REGISTERS}
    registered = getattr(a,"registered",False)
    snapshot = None
    pins = None
    if registered:
        evidence = app.load("evidence",r.ROOT)
        snapshot = evidence.Snapshot(db,r.revision(db),r.case_format,r.boundary)
        ids = set()
        for claim_id in getattr(a,"claims",None) or [a.claim]:
            claim = snapshot.claim(claim_id,brief=True)
            if claim["state"]!="present":
                raise ValueError("unknown claim")
            ids.update(claim["support"]+claim["against"])
        pins = [(item["line"],item["fields"]) for aid in sorted(ids)
                for item in (snapshot.rows["artifacts"][aid],)]
        if pin_selection is not None:
            pin_selection.extend(pins)
    catalog = inventory_snapshot(r,app,pins)
    inventory = catalog["documents"]
    hashes = {}
    for key,digest in inventory.items():
        if key in current and current[key]!=digest:
            raise ValueError("inventory and verified store disagree")
        if key not in retired and key not in r.REGISTERS:
            hashes[key] = digest
    pinned = ({k:h for k,h in catalog["registered"].items() if k not in retired}
              if registered else None)
    index = claim_index(r,app,db,hashes,snapshot=snapshot,pinned=pinned)
    if getattr(a,"claims",None):
        results = []
        for key in a.claims:
            item = report(argparse.Namespace(claim=key,limit=a.limit,offset=0,registered=registered,
                          question_scans=getattr(a,"question_scans",None),log_tables=getattr(a,"log_tables",None)),
                          r,app,db,hashes,index=index)
            item.update(redacted=catalog["redacted"],foreign_cases=catalog["foreign_cases"])
            results.append((project or brief)(item))
        if finish:
            finish(results)
        if inventory_snapshot(r,app,pins)!=catalog:
            raise ValueError("inventory changed during batch")
        if fingerprints is not None:
            fingerprints.append(r.sha(json.dumps(catalog,sort_keys=True).encode()))
        app.recheck()
        return results
    result = report(a,r,app,db,hashes,index=index)
    if registered and inventory_snapshot(r,app,pins)!=catalog:
        raise ValueError("registered inventory changed")
    if getattr(a,"bind_inventory",False):
        result["inventory_sha256"] = r.sha(json.dumps(catalog,sort_keys=True).encode())
    result["redacted"] = catalog["redacted"]
    result["foreign_cases"] = catalog["foreign_cases"]
    app.recheck()
    return result


def brief(result):
    """Fixed keys, counts and machine states. No identifiers or record text."""
    return {key:result[key] for key in ("schema","revision","state","authorized","kinship_verified",
            "coverage_complete","inventory_count","counts","gaps","next_step","hash_matches","byte_matches",
            "registered","redacted","foreign_cases","declared_support_groups","independence_verified") if key in result}


def main(args,r,app):
    parser = argparse.ArgumentParser(prog="local-first",allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--claim")
    mode.add_argument("--with-document",action="store_true")
    parser.add_argument("--json",action="store_true",required=True)
    parser.add_argument("--brief",action="store_true",help="omit identifiers, paths and text")
    parser.add_argument("--registered",action="store_true",help="also verify explicitly pinned claim materials")
    parser.add_argument("--limit",type=int,default=5)
    parser.add_argument("--offset",type=int,default=0)
    a = parser.parse_args(args)
    if a.registered and not a.claim:
        parser.error("--registered requires --claim")
    if not 1<=a.limit<=100 or a.offset<0:
        raise ValueError("invalid local-first page")
    result = run(a,r,app)
    print(r.search_json(brief(result) if a.brief else result,sort_keys=True))
