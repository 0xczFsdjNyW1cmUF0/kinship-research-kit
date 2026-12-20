"""Read-only local evidence and search context before planning any search."""
import argparse
from collections import defaultdict
from contextlib import closing, redirect_stdout
import io
import json
import os
import re


def searches(db,r,subjects,artifacts,scans):
    """A confirmed person link says nothing about a particular claim."""
    review = r.review
    for key,version,event in review["events"](db):
        people = sorted(subjects.intersection(event["people"]))
        if not people:
            continue
        hold = any(review["scan_holds"](db,event,scans))
        confirmed = event["link"]=="confirmed"
        coverage = event["coverage"] if confirmed and not hold else "unknown"
        yield dict(key=key,version=version,people=people,link=event["link"],
                   id=event["id"],coverage=coverage,result=event["result"],
                   resource=event["resource"],locator=event["locator"],
                   reviewed=event["reviewed"],human_review=hold)
    tables = {k:v for k,v in r.REGISTERS.items() if v in ("log","search")}
    reg = review["registers"](db,r.boundary,tables)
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
    for key,record in snapshot.rows["claims"].items():
        for field in ("artifact_ids","contradicting_artifact_ids"):
            for aid in evidence.ids(record["fields"],field):
                if lookup(aid)["hash_state"]=="match":
                    return key
    return None


def report(a,r,app,db,hashes):
    revision = r.revision(db)
    evidence = app.load("evidence",r.ROOT)
    snapshot = evidence.Snapshot(db,revision,r.case_format,r.boundary)
    by_digest = defaultdict(list)
    for path in sorted(hashes):
        by_digest[hashes[path]].append(path)

    links = app.load("relink",r.ROOT)
    paths = links.aliases(hashes)
    def lookup(aid):
        row = snapshot.rows["artifacts"][aid]["fields"]
        info = documents(row,hashes,by_digest)
        info["identical_file_count"] = info["match_count"]
        state,files = links.resolve(row,paths,hashes)
        if state in {"digest_review","partial","ambiguous"} and info["hash_state"]!="invalid":
            info.update(hash_state="conflict",example_match=None,match_count=0,conflicts=sorted(set(info["conflicts"]+files)))
        info.update(reference_state=state,local_files=files)
        return info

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
    scans = list(r.review["scan_rows"](db))
    holds = {}
    for side in ("support","against"):
        for aid in claim[side]:
            row = snapshot.rows["artifacts"][aid]
            fields = row["fields"]
            info = lookup(aid)
            for scan in scans:
                if scan["status"] in ("pending","unclear","stale") and (
                        scan["sha256"]==info["registered_sha256"] or
                        scan["file"] in info["local_files"] or
                        scan["file"] in (fields.get("local_path"),fields.get("source_url_or_path"))):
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
    for item in searches(db,r,set(claim["subjects"]),set(claim["support"]+claim["against"]),scans):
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
    elif gaps.intersection({"hash_conflict","hash_invalid"}):
        step = "verify_artifact_hash"
    elif claim["against"]:
        step = "compare_original_and_counterevidence"
    elif gaps.intersection({"hash_absent","hash_unresolved","no_listed_support"}):
        step = "locate_and_verify_original"
    else:
        step = "inspect_original_and_locator"
    counts = {name:len(rows) for name,rows in sections.items()}
    end = a.offset+a.limit
    matched = {side:sum(item["hash_state"]=="match" for item in sections[side])
               for side in ("support","against")}
    base["byte_matches"] = {side:sum(item["identical_file_count"]>0 for item in sections[side])
                            for side in ("support","against")}
    if getattr(a,"bind_inventory",False):
        base["page_digests"] = [
            r.sha(json.dumps({key:rows[i:i+a.limit] for key,rows in sections.items()},sort_keys=True).encode())
            for i in range(0,max(1,max(counts.values())),a.limit)]
        base["evidence_sha256"] = r.sha(json.dumps(sections,sort_keys=True).encode())
    return dict(base,state="present",hash_matches=matched,text=claim["text"][:240],truncated=len(claim["text"])>240,
                status=claim["status"],declared_support_groups=len(claim["groups"]),
                search_scope="subjects_or_shared_artifacts",gaps=sorted(gaps),next_step=step,counts=counts,
                next_offset=end if max(counts.values())>end else None,
                **{name:rows[a.offset:end] for name,rows in sections.items()})


def inventory_snapshot(r,app):
    catalog = app.load("intake",r.ROOT).catalog(r,app)
    inventory = catalog["documents"]
    if (r.ROOT/"evidence-v1").exists():
        capture = app.load("capture",r.ROOT)
        saved = capture.selected(None,r,app,app.load("dispatch",r.ROOT),
                                 app.load("local_index",r.ROOT),allowed_trees=catalog["trees"])
        inventory.update({item["file"]:item["sha256"] for item in saved if item["tree_current"]})
    return catalog


def run(a,r,app):
    with closing(r.connect(r.DB)) as db:
        root = r.ROOT.lstat()
        with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
            if not os.path.samestat(root,r.ROOT.lstat()):
                raise ValueError("changed workspace")
            db.execute("begin")
            with redirect_stdout(io.StringIO()):
                _,retired = r.verify_snapshot(db,True)
            current = {key:digest for key,digest in db.execute(
                "select v.path,v.digest from versions v join current c using(id) where v.kind='markdown'")
                if key not in retired and key not in r.REGISTERS}
            catalog = inventory_snapshot(r,app)
            inventory = catalog["documents"]
            hashes = {}
            for key,digest in inventory.items():
                if key in current and current[key]!=digest:
                    raise ValueError("inventory and verified store disagree")
                if key not in retired and key not in r.REGISTERS:
                    hashes[key] = digest
            if getattr(a,"claims",None):
                results = []
                for key in a.claims:
                    item = report(argparse.Namespace(claim=key,limit=a.limit,offset=0),r,app,db,hashes)
                    item.update(redacted=catalog["redacted"],foreign_cases=catalog["foreign_cases"])
                    results.append(brief(item))
                if inventory_snapshot(r,app)!=catalog:
                    raise ValueError("inventory changed during batch")
                app.recheck()
                return results
            result = report(a,r,app,db,hashes)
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
            "redacted","foreign_cases","declared_support_groups","independence_verified") if key in result}


def main(args,r,app):
    parser = argparse.ArgumentParser(prog="local-first",allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--claim")
    mode.add_argument("--with-document",action="store_true")
    parser.add_argument("--json",action="store_true",required=True)
    parser.add_argument("--brief",action="store_true",help="omit identifiers, paths and text")
    parser.add_argument("--limit",type=int,default=5)
    parser.add_argument("--offset",type=int,default=0)
    a = parser.parse_args(args)
    if not 1<=a.limit<=100 or a.offset<0:
        raise ValueError("invalid local-first page")
    result = run(a,r,app)
    print(json.dumps(brief(result) if a.brief else result,sort_keys=True,separators=(",",":")))
