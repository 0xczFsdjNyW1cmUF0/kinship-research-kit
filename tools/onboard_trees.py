"""Private, read-only cross-tree comparisons and standalone drafts."""
import json
from copy import deepcopy


def inputs(r,app,data):
    sizes = {key:0 for key in data["tree_paths"]}
    for hits in data["identifiers"].values():
        for hit in hits:
            if hit["kind"]=="INDI" and hit["path"] in sizes:
                sizes[hit["path"]] += 1
    trees = {row["path"]:row for row in data["files"] if row["path"] in sizes}
    if sum(row["bytes"] for row in trees.values())>128*1024**2:
        raise ValueError("select a smaller set of trees for comparison")
    move = app.load("onboard_move",r.ROOT)
    return [(key,move.checked_bytes(r,trees[key])) for key in
            sorted(sizes,key=lambda x:(-sizes[x],trees[x]["sha256"],x))]


def compare(r,app,data):
    return app.load("onboard_overlap",r.ROOT).compare(
        inputs(r,app,data),app.load("validate_gedcom",r.ROOT))


def consolidate(app,r,raw,validator,comparison):
    # Also guard unrelated trees and the surviving newer version after pruning.
    for _,body in raw:
        for _,_,tag,value in validator.validated_fields(body):
            if tag=="STAT" and value.strip().casefold()!="proven":
                raise ValueError("unresolved relationship status")
    union = app.load("onboard_union",r.ROOT)
    before,report = union.combine(raw,validator)
    original = report["mapping"]
    overlap = deepcopy(comparison)
    def pair(row):
        return tuple(original[x["path"]][x["xref"]] for x in (row["left"],row["right"]))

    allowed = {frozenset(pair(row)) for row in overlap["candidates"]
               if not row["conflicts"] and "unique_uid" in row["reasons"]}
    module = app.load("onboard_dedup",r.ROOT)
    result = module.structural(before,union,validator,original)
    combined,dedup = result or module.deduplicate(
        before,union,validator,set() if overlap["truncated"] else allowed)
    redirects = dedup["redirects"]
    resolved = set(redirects) | set(redirects.values())
    report["uid_conflicts"] = [row for row in report["uid_conflicts"]
                               if original[row["path"]][row["xref"]] not in resolved]
    dedup["original_mapping"] = original
    report["mapping"] = {}
    for path,ids in original.items():
        updated = {key:dedup["mapping"][value] for key,value in ids.items()}
        union.require(len(set(updated.values()))==len(ids),"same-tree collision")
        report["mapping"][path] = updated
    pending = 0
    for row in overlap["candidates"]:
        left,right = pair(row)
        a,b = dedup["mapping"][left],dedup["mapping"][right]
        row.update(final_xrefs=[a,b],merged=a==b)
        pending += int(a!=b)
    overlap.update(automatic_merge=bool(redirects) or any(x["merged"] for x in overlap["candidates"]),
                   pending_pairs=pending)
    report["records"] -= len(redirects)
    report["merged_individuals"] += dedup["merged_individuals"]
    report["merged_families"] += dedup["merged_families"]
    list(validator.validated_fields(combined))
    return before,combined,report,dedup,overlap


def historical_versions(raw,overlap,stamps,ged):
    """Keep earlier overlapping exports out of a union. Dates never prove kinship."""
    dates = {path:ged.export_stamp(body) for path,body in raw}
    archived = {}
    shared = {}
    seen = set()
    if overlap.get("truncated") or overlap.get("ambiguous_uids"):
        raise ValueError("incomplete_or_ambiguous")
    families = {path for path,body in raw if b" FAM" in body}
    for pair in overlap["candidates"]:
        reasons = set(pair["reasons"])
        if not ("unique_uid" in reasons or
                ("name" in reasons and reasons & {"birth_date","death_date"})):
            continue
        a,b = pair["left"]["path"],pair["right"]["path"]
        if pair.get("conflicts"):
            raise ValueError("disputed_version")
        for person,other in ((pair["left"],b),(pair["right"],a)):
            key = person["path"],person["xref"],other
            if key in seen:
                raise ValueError("ambiguous_version")
            seen.add(key)
        if (not dates[a][0] or not dates[b][0] or dates[a]==dates[b]
                or dates[a][0]==dates[b][0] and not (dates[a][1] and dates[b][1])):
            if families.intersection((a,b)):
                raise ValueError("unknown_family_order")
            continue
        old,new = sorted((a,b),key=dates.get)
        if stamps.get(old) and stamps.get(new) and stamps[old]>stamps[new]:
            raise ValueError("conflicting_version_order")
        uid = pair["left"] if pair["left"]["path"]==old else pair["right"]
        shared.setdefault(old,set()).add(uid["xref"])
        if old in archived and dates[archived[old]["later"]]>=dates[new]:
            continue
        archived[old] = dict(later=new,source_date=dates[old],later_date=dates[new],
                             source_mtime_ns=stamps.get(old),later_mtime_ns=stamps.get(new),
                             decision="retain_history_only")
    for key in archived:
        archived[key]["matched_ids"] = sorted(shared[key])
    return archived


def separate_branches(body,entry,validator):
    """Retain unrelated components without reintroducing old family pointers."""
    from collections import defaultdict
    import re
    links = defaultdict(set)
    people,blocked = set(),set()
    references = defaultdict(set)
    records = set()
    for level,xref,tag,value in validator.validated_fields(body):
        if level==0:
            record = xref or ""
            owner = xref if tag in {"FAM","INDI"} else None
            if owner:
                records.add(owner)
            if tag=="INDI":
                people.add(xref)
        if level:
            references[record].update(re.findall(r"@([^@\s]+)@",value))
        if owner and tag=="STAT" and value.strip().casefold()!="proven":
            blocked.add(owner)
        if owner and level==1 and tag in {"FAMS","FAMC","CHIL","HUSB","WIFE"}:
            match = re.fullmatch(r"@([^@]+)@",value)
            if not match:
                raise ValueError("ambiguous family link")
            links[owner].add(match[1])
            links[match[1]].add(owner)
    removed = set(entry["matched_ids"])
    if not removed or not removed <= people:
        raise ValueError("ambiguous person mapping")
    removed.update(blocked)
    todo = list(removed)
    while todo:
        key = todo.pop()
        todo.extend(links[key]-removed)
        removed.update(links[key])
    entry.update(historical_people=len(people & removed),independent_people=len(people-removed))
    if not people-removed:
        return None
    reachable = (records-removed) | {""}
    todo = list(reachable)
    while todo:
        extra = references[todo.pop()]-reachable
        if extra & removed:
            raise ValueError("shared_historical_dependency")
        reachable.update(extra)
        todo.extend(extra)
    keep = True
    result = bytearray()
    for line in body.splitlines(keepends=True):
        if line.startswith(b"0 "):
            key = re.match(rb"0 +@([^@]+)@",line)
            keep = not key or key[1].decode("utf-8") in reachable
        if keep:
            result.extend(line)
    candidate = bytes(result)
    validator.validated_fields(candidate)
    entry["decision"] = "retain_independent_branches"
    return candidate


def generate(r,app,data,destination,rescan,recheck):
    api = app.load("onboard",r.ROOT)
    target,parent = api.checked_output(destination,r,app)
    raw = inputs(r,app,data)
    overlap = data["overlap"]
    payload = {"overlaps.json":api.encode(overlap)}
    validator = app.load("validate_gedcom",r.ROOT)
    summary = dict(schema=1,strategy="compare_trees",ready=False,kinship_verified=False,
                   plan_sha256=data["sha256"],trees=len(raw),invalid_trees=len(data["invalid_tree_paths"]),
                   candidates=overlap["candidate_count"],truncated=overlap["truncated"],
                   source_modified=False,workspace_created=False)
    stamps = {item["path"]:item.get("modified_ns") for item in data["files"]}
    summary["source_sha256"] = {path:r.sha(body) for path,body in raw}
    try:
        history = historical_versions(raw,overlap,stamps,app.load("onboard_ged",r.ROOT))
    except ValueError as exc:
        summary["comparison_reason"] = str(exc)
        raw,history = [],{}
    if history:
        summary["historical_trees"] = len(history)
        try:
            if overlap["truncated"]:
                raise ValueError("incomplete version comparison")
            payload["original-overlaps.json"] = payload["overlaps.json"]
            selected = []
            for path,body in raw:
                if path in history:
                    body = separate_branches(body,history[path],validator)
                if body:
                    selected.append((path,body))
            raw = selected
            overlap = app.load("onboard_overlap",r.ROOT).compare(raw,validator)
            payload["overlaps.json"] = api.encode(overlap)
            summary.update(candidates=overlap["candidate_count"],truncated=overlap["truncated"])
        except ValueError:
            raw = []
        payload["history.json"] = api.encode(history)
    if not raw:
        summary.update(status="comparison_only",next_action="review_incompatible_tree_formats")
    else:
        merge_payload(app,r,raw,validator,overlap,payload,api,summary)
    summary["outputs"] = {key:r.sha(value) for key,value in payload.items()}
    payload["review.json"] = api.encode(summary)
    app.load("onboard_graph",r.ROOT).publish(
        r,app,data,destination,rescan,recheck,api,target,parent,payload)
    print(json.dumps(summary))
    return 2


def merge_payload(app,r,raw,validator,overlap,payload,api,summary):
    try:
        before,combined,mapping,dedup,review = consolidate(app,r,raw,validator,overlap)
    except ValueError:
        summary.update(status="comparison_only",next_action="review_incompatible_tree_formats")
    else:
        if before!=combined:
            payload["before-dedup.ged.data"] = before
        payload["overlaps.json"] = api.encode(review)
        payload["dedup.json"] = api.encode(dedup)
        summary.update(merge_method=dedup.get("method","stable_uid"),
                       post_union_merges=dedup["merged_individuals"],pending_pairs=review["pending_pairs"])
        payload.update({"combined.ged":combined,"mapping.json":api.encode(mapping)})
        summary.update(status="draft",next_action="review_identities_and_conflicts",
                       merged_individuals=mapping.get("merged_individuals",0),
                       merged_families=mapping.get("merged_families",0))
