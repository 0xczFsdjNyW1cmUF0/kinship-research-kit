"""Plan a reviewed set of local archive questions for a recorded ancestor branch."""
import argparse
from collections import defaultdict
from contextlib import closing, redirect_stdout
import io
import json
import re


def require(ok):
    if not ok:
        raise ValueError("invalid branch plan")


def members(r,reg,root,depth):
    names = r.review["persons"](reg)
    require(isinstance(root,str) and root in names and type(depth) is int and depth>=0)
    parents = defaultdict(set)
    omitted = 0
    for _,_,_,row in reg.get("relations",[]):
        a,b = (row[k].strip() for k in ("person_a_id","person_b_id"))
        kind = row["relationship_type"].strip()
        if kind in {"parent-of","parent_of"}:
            parents[b].add(a)
        elif kind in {"child-of","child_of"}:
            parents[a].add(b)
        else:
            omitted += 1
    levels = {root:0}
    queue = [root]
    for pid in queue:
        if levels[pid]>=depth:
            continue
        for parent in sorted(parents[pid]):
            require(parent in names)
            if parent not in levels:
                levels[parent] = levels[pid]+1
                queue.append(parent)
    return levels,omitted


def sides(spans):
    return [[str(i//2)+"rv"[i%2] for i in pair] for pair in spans]


def row(db,r,reg,gate,slots,events,target,pid,level):
    require(isinstance(target,dict))
    r.events["fields"](target,"event search priority cost"+(" change" if "change" in target else ""))
    require(isinstance(target["search"],dict) and "people" not in target["search"])
    require(isinstance(target["event"],str) and re.fullmatch("[A-Z_0-9]+",target["event"]))
    require(all(type(target[k]) is int and 1<=target[k]<=100 for k in ("priority","cost")))
    plan = dict(target["search"],people=[pid])
    _,check = r.review["check"](db,plan,r.events,r.UNSAFE_CARD,reg)
    norm = r.review["norm"]
    area = r.sha(gate.encode([norm(plan.get(k,"")) for k in ("resource","fonds","inventory","locator")]))
    question = r.sha(gate.encode([pid,target["event"]]))
    span = r.review["interval"](plan["range"])
    busy = [slot["key"] for slot,meta in slots if meta["question"]==question or
            (meta["area"]==area and (not span or max(span[0],meta["span"][0])<=min(span[1],meta["span"][1])))]
    folios = r.review["folios"]
    parse = folios if folios(plan["range"]) else r.review["interval"]
    scope = parse(plan["range"])
    change = target.get("change")
    if "change" in target:
        r.events["fields"](change,"person cause range basis")
        require(isinstance(change["person"],str) and isinstance(change["range"],str))
        require(change["cause"] in ("new_scan","expanded_edition","corrected_reading","access_changed"))
        r.events["text"](change["basis"],r.UNSAFE_CARD)
        bounds = parse(change["range"])
        require(scope and bounds and scope[0]<=bounds[0]<=bounds[1]<=scope[1])
        if change["person"]!=pid:
            change = None
    earlier = []
    variants = []
    previous_partial = []
    for key,v,e in events:
        other = parse(e["range"])
        if (e["link"]!="confirmed" or set(e["people"])!={pid} or not scope or not other
                or max(scope[0],other[0])>min(scope[1],other[1])
                or any(e.get(k)!=plan.get(k) for k in ("resource","fonds","inventory","locator","period"))):
            continue
        ref = dict(key=key,version=v,event=e["id"])
        if e.get("resource_version")!=plan.get("resource_version"):
            earlier.append(ref)
        elif e["query"]!=plan["query"] or sorted(e["variants"])!=sorted(plan["variants"]) or e.get("filters")!=plan.get("filters"):
            variants.append(ref)
        elif e["coverage"]=="partial":
            previous_partial.append(dict(ref,reviewed=e["reviewed"]))
    hits = []
    ranges = None if check["restrictions"] else r.review["numeric_coverage"](db,plan,parse=parse,hits=hits)
    if check["restrictions"] or check["decision"]=="unavailable":
        state = "blocked"
    elif busy:
        state = "in_progress"
    elif change:
        state = "review_change"
    elif not ranges:
        state = "unknown_scope"
    elif not ranges["gaps"]:
        state = "already_reviewed"
    elif ranges["reviewed"]:
        state = "narrow"
    elif check["decision"]!="new" or previous_partial:
        state = "review_overlap"
    elif earlier:
        state = "review_new_copy"
    elif variants:
        state = "review_variants"
    else:
        state = "check_local"
    folio = None
    if ranges and parse is folios:
        folio = {key:sides(values) for key,values in ranges.items()}
        ranges = None
    r.review["brief_check"](check)
    return dict(person=pid,generation=level,event=target["event"],search=plan,state=state,
                priority=target["priority"],cost=target["cost"],active=busy,
                reviewed=ranges["reviewed"] if ranges else None,gaps=ranges["gaps"] if ranges else None,
                negative=hits.count("not_found"),found=hits.count("found"),folios=folio,
                event_verified=False,recheck=change,earlier_editions=earlier,variants=variants,partial=previous_partial,
                history=check,authorized=False)


def main(args,r,app):
    p = argparse.ArgumentParser(prog="branch",allow_abbrev=False)
    p.add_argument("plan")
    p.add_argument("digest")
    p.add_argument("--json",action="store_true",required=True)
    p.add_argument("--limit",type=int,default=20)
    p.add_argument("--offset",type=int,default=0)
    a = p.parse_args(args)
    require(1<=a.limit<=100 and a.offset>=0)
    app.checked_path(a.plan)
    raw = r.reviewed_input(a.plan,a.digest,"branch plan")
    try:
        plan = json.loads(raw,object_pairs_hook=r.unique_object)
    except (ValueError,RecursionError):
        raise ValueError("invalid branch JSON") from None
    r.events["fields"](plan,"schema root depth targets")
    require(type(plan["schema"]) is int and plan["schema"]==1 and
            isinstance(plan["targets"],list) and plan["targets"])
    gate = app.load("dispatch",r.ROOT)
    with closing(r.connect(r.DB)) as db:
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            r.verify_snapshot(db,True)
        reg = r.review["registers"](db,r.boundary,r.REGISTERS)
        levels,omitted = members(r,reg,plan["root"],plan["depth"])
        slots = list(gate.slots(db,r))
        events = list(r.review["events"](db))
        rows = [row(db,r,reg,gate,slots,events,target,pid,level)
                for target in plan["targets"] for pid,level in levels.items()]
        def scope_key(row):
            search = row["search"]
            value = search["range"]
            folios = r.review["folios"]
            span = folios(value) or r.review["interval"](value)
            canonical = ["folio" if folios(value) else "number",span] if span else value
            return gate.encode(dict(search,range=canonical,variants=sorted(search["variants"])))
        require(len({scope_key(x) for x in rows})==len(rows))
        require(all("change" not in t or t["change"]["person"] in levels for t in plan["targets"]))
        defer = {"blocked","in_progress","already_reviewed"}
        rows.sort(key=lambda x:(x["state"] in defer,-x["priority"]/x["cost"],x["generation"]))
        first = rows[0]
        next_task = None if first["state"] in defer else dict(
            person=first["person"],event=first["event"],state=first["state"],
            recheck=first["recheck"],step="review local evidence and dispatch status",priority=first["priority"],cost=first["cost"])
        end = a.offset+a.limit
        print(json.dumps(dict(schema=1,revision=r.revision(db),plan_sha256=a.digest,people=list(levels),
                              omitted_relations=omitted,coverage_complete=False,authorized=False,
                              ranking="actionable first, then supplied priority / cost, then nearest generation",
                              rows=rows[a.offset:end],total=len(rows),next_offset=end if end<len(rows) else None,
                              next=next_task,kinship_verified=False)))
