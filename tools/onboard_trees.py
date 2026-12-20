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
    summary["outputs"] = {key:r.sha(value) for key,value in payload.items()}
    payload["review.json"] = api.encode(summary)
    app.load("onboard_graph",r.ROOT).publish(
        r,app,data,destination,rescan,recheck,api,target,parent,payload)
    print(json.dumps(summary))
    return 2
