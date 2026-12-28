"""Read isolated register groups, retain content-bound interpretations outside the live CSVs."""
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile


def require(ok, text="review historical group selection"):
    if not ok:
        raise ValueError(text)


def proof(r,app,request,scope,verified,source,files,retired,*,protected=None):
    # A recorded response path is a claim only. Look it up in the allowed inventory.
    result=dict(line=request["line"],sha256=request["sha256"],verified=False)
    key=request.get("path")
    if protected is None:
        protected=r.case_format["protected_roots"](files)
    if (not key or not protected.isdisjoint(Path(key).parents)
            or not protected.isdisjoint((Path(source),*Path(source).parents))):
        result["state"]="outside_scope"
        return result
    # Old clients sometimes saved an extensionless HTTP response next to
    # their log. Check that one recorded sibling, never enumerate neighbors
    # from a locator or authorize it for indexing, copying or execution.
    sibling = bool(key and Path(key).parent==Path(source) and not Path(key).suffix
                   and not Path(key).name.startswith(".") and key in files and key not in retired
                   and not any(part.startswith(".") for part in Path(key).parts)
                   and not r.UNSAFE_CARD.search(key))
    if key not in scope and not sibling:
        result["state"]="outside_scope"
        return result
    if key not in verified:
        try:
            data=r.read(key,exact=True)
            verified[key]=(r.sha(data),len(data))
        except (ValueError,OSError):
            result["state"]="unavailable"
            return result
    digest,result["bytes"]=verified[key]
    result["verified"]=digest==request["sha256"]
    result["state"]="verified" if result["verified"] else "changed"
    return result


def recorded_groups(r,app,selected,policy,workspace):
    """Read immutable receipts for this installation, case and policy only."""
    repair=app.load("link_repair",r.ROOT)
    app.check_folder(r.ARCH)
    for name in sorted(os.listdir(r.ARCH)):
        if not re.fullmatch("group-review-[0-9a-f]{64}",name):
            continue
        folder=r.ARCH/name
        app.check_folder(folder)
        require(folder.resolve()==folder and set(os.listdir(folder))=={"groups.json"})
        raw=r.boundary["read_private"](folder/"groups.json",limit=8*repair.LIMIT)
        require(r.sha(raw)==name[-64:],"changed history receipt")
        doc=json.loads(raw,object_pairs_hook=r.unique_object)
        if doc.get("schema")!=1 or doc.get("workspace")!=workspace or doc.get("policy")!=policy:
            continue
        for entry in doc["groups"]:
            group=entry["group"]
            if group in selected:
                yield entry


def previous(r,app,selected,policy,workspace):
    """Only reuse an exact interpretation that can be derived again from the same inputs."""
    data=defaultdict(set)
    for entry in recorded_groups(r,app,selected,policy,workspace):
        for rel in entry["relationships"]:
            if rel.get("decision")=="reviewed_direction":
                data[(entry["group"],entry["input_sha256"],rel["relationship_id"])].add(
                    (rel["parent"],rel["reviewer"],rel["interpretation_sha256"]))
    return data


def project_direction(r,files,rel):
    parent=rel["parent"]
    key=r.case_format["RELATIONS"]
    fixed,_=r.case_format["relationships"](files[key],r.boundary,parents={rel["line"]:parent})
    r.case_format["audit"]({**files,key:fixed},r.boundary)
    rel.update(projected_sha256=r.sha(fixed),parent_at=[str(rel["line"]),parent])


def register_notes(r,app,plan):
    """Interpret only pinned CSV bytes. Never open response paths during preservation."""
    if plan["source_revision"] is None:
        return {}
    model=app.load("migration_catalog",r.ROOT)
    selected={}
    for group in plan["groups"]:
        if (group.get("relationships",{}).get("agent_tasks") or
                group.get("search_conversion",{}).get("unparsed")):
            token=model.origin_id(r,group["directory"])
            require(token not in selected)
            selected[token]=group
    if not selected:
        return {}
    policy=app.load("reconcile",r.ROOT).context(r,app)
    saved=defaultdict(list)
    for entry in recorded_groups(r,app,selected,policy,r.workspace_id()):
        token=entry["group"]
        pins=selected[token]["files"]
        if (entry["files"]==pins and entry["input_sha256"]==model.identity(r,[token,pins])
                and entry["target_schema"]=="historical-review-v1"):
            saved[token].append(entry)
    parser=app.load("history_review",r.ROOT)
    source=app.load("register_groups",r.ROOT)
    result={}
    for token,entries in saved.items():
        group=selected[token]
        files=source.checked_files(r,group)
        # A nonstandard journal can exist next to an invalid register. Never
        # let the latter participate in a relationship interpretation.
        current=parser.analyze(files if group["references_valid"] else {source.LOG:files[source.LOG]})
        events=set()
        for session in current["sessions"]:
            if any({k:v for k,v in prior.items() if k!="responses"}==session
                   for e in entries for prior in e["sessions"]):
                events.update(event["line"] for event in session["events"])
        directions=set()
        if group["references_valid"] and current["relationships"]:
            allowed=set(r.case_format["parent_context"](files,r.boundary))
            for rel in current["relationships"]:
                side=rel.get("suggested_parent") or rel.get("claim_parent_wording")
                if rel["line"] not in allowed or not rel["needs_explicit_confirmation"] or side not in ("A","B"):
                    continue
                previous=[p for e in entries for p in e["relationships"]
                          if p["relationship_id"]==rel["relationship_id"] and p["decision"]=="reviewed_direction"]
                if not previous or any(p!=previous[0] for p in previous):
                    continue
                reviewer=previous[0]["reviewer"]
                r.check_author(reviewer)
                expected=dict(rel,decision="reviewed_direction",reviewer=reviewer,parent=side,
                              interpretation_sha256=model.identity(r,rel),needs_explicit_confirmation=False)
                project_direction(r,files,expected)
                if expected==previous[0]:
                    directions.add(rel["line"])
        if events or directions:
            result[group["destination"]]=(events,directions)
    return result


def group_data(r,app,scan,groups,a,retired,*,material_change=None):
    parser=app.load("history_review",r.ROOT)
    model=app.load("migration_catalog",r.ROOT)
    source=app.load("register_groups",r.ROOT)
    intake=app.load("intake",r.ROOT)
    current=intake.scope(r,app,scan=scan)["documents"]
    current-=retired
    protected=r.case_format["protected_roots"](scan["files"])
    selected={}
    seen=set()
    active_id=model.origin_id(r,"registers")
    for folder,names in sorted(groups.items()):
        token=model.origin_id(r,folder)
        require(token not in seen)
        seen.add(token)
        if not (a.all_groups or token in a.from_group or not a.from_group and folder=="registers"):
            continue
        selected[token]=(folder,names)
    require(set(a.from_group)<=selected.keys())
    previous_decisions=previous(r,app,selected,app.load("reconcile",r.ROOT).context(r,app),r.workspace_id())
    answers={(group,rel):side for group,rel,side in a.confirm_parent}
    require(len(answers)==len(a.confirm_parent))
    if answers:
        r.check_author(a.reviewer)
    responses={}
    report=[]
    for token,(folder,names) in selected.items():
        raw=source.read_group(r,folder,names)
        if token==active_id and material_change is not None:
            original,updated=material_change
            require(raw.get("artifact-register.csv")==original,"active register changed")
            raw={**raw,"artifact-register.csv":updated}
        good={}
        invalid=[]
        counts={}
        for name,value in raw.items():
            try:
                counts[name]=sum(1 for _ in r.boundary["register_records"](r.case_format["TABLES"][name],value))
                good[name]=value
            except ValueError:
                invalid.append(name)
        missing=sorted(r.case_format["REQUIRED"]-raw.keys())
        kind="nonstandard" if invalid else "incomplete" if missing else "case" if any(counts.values()) else "template"
        if source.LOG in raw:
            good[source.LOG]=raw[source.LOG]
        record=dict(group=token,active=token==active_id,kind=kind,files={k:r.sha(v) for k,v in raw.items()},
                    invalid=invalid,missing=missing,session_count=0,relationships=[],sessions=[],
                    references_valid=False)
        if not invalid and not missing:
            try:
                r.case_format["audit"](raw,r.boundary)
                record["references_valid"]=True
            except ValueError:
                record["review"]="broken_links"
        try:
            private,response_map=parser.analyze_with_responses(good)
        except (ValueError,UnicodeError):
            record["review"]="inspect_unrecognized_register"
        else:
            for rel in private["relationships"]:
                r.events["text"](rel["relationship_id"],r.UNSAFE_CARD)
                if (rel["decision"] in {"candidate","suggestion"} or rel.get("claim_parent_wording")) and record["references_valid"]:
                    allowed=set(r.case_format["parent_context"](good,r.boundary))
                    if rel["line"] in allowed:
                        if rel["decision"]!="candidate":
                            rid=rel["relationship_id"]
                            direction=rel.get("suggested_parent") or rel.get("claim_parent_wording")
                            signature=model.identity(r,rel)
                            value=model.identity(r,[token,record["files"]])
                            earlier={(p,n) for p,n,h in previous_decisions[token,value,rid]
                                     if h==signature and p==direction}
                            if (token,rid) in answers:
                                parent=answers.pop((token,rid))
                                require(parent==direction and parent in {"A","B"})
                                reviewer=a.reviewer
                            elif len(earlier)==1:
                                (parent,reviewer),=earlier
                                r.check_author(reviewer)
                            else:
                                record["relationships"].append(rel)
                                continue
                            rel.update(decision="reviewed_direction",reviewer=reviewer,parent=parent,
                                       interpretation_sha256=signature,needs_explicit_confirmation=False)
                        project_direction(r,good,rel)
                record["relationships"].append(rel)
            for block in private["sessions"]:
                # Only a complete, explicitly requested archive comparison may inspect
                # a response in the active set on behalf of a historical log.
                documents=current if a.all_groups or token==active_id else set()
                block["responses"]=[proof(r,app,e,documents,responses,folder,scan["files"],retired,
                                          protected=protected)
                                    for e in response_map[block["id"]]]
                events={e["line"]:e for e in block["events"]}
                for response in block["responses"]:
                    event=events.get(response["line"]-1,{})
                    if "bytes" in event and response.get("verified"):
                        response["expected_bytes"]=event["bytes"]
                        if event["bytes"]!=response["bytes"]:
                            response.update(state="size_mismatch",verified=False)
                if not all(x["verified"] for x in block["responses"]):
                    record["review"]="response_unverified"
                record["sessions"].append(block)
            record["session_count"]=len(record["sessions"])
        record.update(input_sha256=model.identity(r,[token,record["files"]]),source_schema=kind,
                      target_schema="historical-review-v1",reconsider_on="source_policy_or_response_change")
        keys=defaultdict(list)
        for block in record["sessions"]:
            for event in block["events"]:
                if event.get("query_sha256") and event.get("scope_sha256"):
                    keys[event["query_sha256"],event["scope_sha256"]].append(event["line"])
        record["repeat_lines"]=[lines for lines in keys.values() if len(lines)>1]
        report.append(record)
    require(not answers,"review a proposed historical direction first")
    return report


def review(r,app,a,scan,groups,db,report,stable,retired,*,material_change=None):
    repair=app.load("link_repair",r.ROOT)
    data=group_data(r,app,scan,groups,a,retired,material_change=material_change)
    workspace=r.workspace_id()
    binding=dict(schema=1,workspace=workspace,policy=app.load("reconcile",r.ROOT).context(r,app),
                 groups=data,network_authorized=False,kinship_verified=False,coverage_inferred=False)
    payload=repair.encode(binding)
    pin=r.sha(payload)
    folder=r.ARCH/("group-review-"+pin)
    app.check_folder(r.ARCH)
    def verified():
        app.check_folder(folder)
        require(folder.resolve()==folder and set(os.listdir(folder))=={"groups.json"})
        require(r.boundary["read_private"](folder/"groups.json",limit=8*repair.LIMIT)==payload,
                "changed history receipt")
    exists=os.path.lexists(folder)
    if exists:
        verified()
    if a.apply:
        require(sys.platform in ("darwin","linux") and a.apply==pin,"stale history approval")
        require(len(payload)<=8*repair.LIMIT and shutil.disk_usage(r.ARCH).free>5*1024**3+len(payload),
                "history receipt needs more space or a smaller selection")
        stable()
        current,active,sets=app.load("register_sync",r.ROOT).discover(r,app,include_archives=a.include_archives)
        require(active and groups==sets and group_data(
            r,app,current,sets,a,retired,material_change=material_change)==data,"historical inputs changed")
        if not exists:
            parent=r.ARCH.lstat()
            stage=Path(tempfile.mkdtemp(prefix=".group-review-",dir=r.ARCH))
            created=stage.lstat()
            r.boundary["write_child"](stage,created,"groups.json",payload)
            repair.sync_directory(stage)
            stable()
            sealed=stage.lstat()
            require(os.path.samestat(parent,r.ARCH.lstat()) and os.path.samestat(created,sealed)
                    and os.listdir(stage)==["groups.json"]
                    and r.boundary["read_private"](stage/"groups.json",limit=8*repair.LIMIT)==payload)
            r.case_format["publish"](stage,folder,parent=parent,expected=sealed)
            repair.sync_directory(r.ARCH)
            verified()
            report["written"]=True
    stable()
    unresolved=sum(1 for entry in data for rel in entry["relationships"] if not rel.get("projected_sha256"))
    report.update(plan_sha256=pin,reviewed=exists or report["written"],active_case_changed=False,
                  review_bytes=len(payload),projected_materials=material_change is not None,
                  scope="historical_interpretation",ready=(exists or report["written"]) and not unresolved
                  and not any(g.get("review") for g in data),
                  direction_reviews=unresolved,unverified_responses=sum(not v["verified"] for entry in data
                      for s in entry["sessions"] for v in s["responses"]),
                  group_count=len(data),counts=dict(Counter(v["kind"] for v in data)),
                  files=sum(len(x["files"]) for x in data),session_count=sum(x["session_count"] for x in data),
                  directions=sum(len(x["relationships"]) for x in data),
                  next_action="review_historical_sessions" if not exists and not a.apply else "history_receipt_verified")
    report["groups"]=[{k:v[k] for k in ("group","kind","session_count","active","references_valid")}
                      | dict(directions=len(v["relationships"]),attention=v.get("review"))
                      for v in data] if a.brief else data
    return report
