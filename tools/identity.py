"""Private, manually reviewed GEDCOM identity links and read-only proposals."""
import argparse
from collections import defaultdict
import csv
from contextlib import closing, nullcontext, redirect_stdout
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata

FOLDER = "identity-v1"
PEOPLE = "registers/person-register.csv"


class Refusal(ValueError):
    pass


def require(ok, message="invalid identity input"):
    if not ok:
        raise Refusal(message)


def encode(item):
    return json.dumps(item, sort_keys=True, separators=(",",":")).encode()


def normal(name):
    return " ".join(unicodedata.normalize("NFC",name).casefold().replace("/"," ").split())


def dependency_index(tree,fields,individuals,r):
    # Hash complete record bytes, never absolute line positions. Validation has
    # already checked unique XREFs, pointer targets and reciprocal family links.
    lines = tree.splitlines(keepends=True)
    records = {}
    links = defaultdict(set)
    kinds = {}
    names = defaultdict(set)
    refs = defaultdict(set)
    start = 0
    owner = None
    for depth,xid,kind,value,line in fields:
        if depth==0:
            if line>1:
                records[owner] = r.sha(b"".join(lines[start:line-1]))
            if kind=="TRLR":
                break
            owner,start = xid,line-1
            kinds[owner] = kind
        pointer = re.fullmatch(r"@([^@]+)@",value)
        if pointer:
            links[owner].add(pointer[1])
    require(None in records and set(kinds)==set(records),"incomplete dependency index")
    for x,row in individuals.items():
        for _,name in row["names"]:
            names[normal(name)].add(x)
        for ref in row["refs"]:
            refs[ref].add(x)

    def dependencies(xref,pid):
        if xref not in individuals:
            return None
        # Direct families and their members, not every distant relative.
        # Follow supporting records transitively, including circular references.
        pending = [xref,None]
        seen = {}
        while pending:
            key = pending.pop()
            if key in seen:
                continue
            require(key in records,"unresolved identity dependency")
            seen[key] = records[key]
            for target in links[key]:
                if kinds.get(target)=="FAM" and key!=xref:
                    continue
                pending.append(target)
        candidates = set(refs.get(pid,()))
        for _,name in individuals[xref]["names"]:
            candidates.update(names[normal(name)])
        return r.sha(encode([records[None],sorted((k,v) for k,v in seen.items() if k is not None),
                             sorted((x,records[x]) for x in candidates)]))
    return dependencies


def inputs(a,r,app,gate,index):
    raw = r.reviewed_input(a.catalog,a.digest,"catalog")
    cat = json.loads(raw,object_pairs_hook=r.unique_object)
    require(cat["schema"]==1 and cat["workspace"]==r.workspace_id(),"wrong workspace")
    try:
        app.load("catalog",r.ROOT).check_scope(cat,r,index)
    except ValueError:
        raise Refusal("check case isolation and refresh catalog") from None
    return tree_inputs(cat["tree"],r,app,gate,index,cat)


def live_states(tree_path,r,app,events,*,with_dependencies=False):
    """Use a checked journal snapshot and current private inputs without a catalog."""
    gate,index = app.load("dispatch",r.ROOT),app.load("local_index",r.ROOT)
    path = gate.selected_file(tree_path,{".ged"},index,tree=True)
    scoped = [item for item in events if item["tree"]==path]
    if not scoped:
        return {}
    cat,individuals,_,people,register,dependencies = tree_inputs(path,r,app,gate,index)
    latest = states(scoped,cat,people,dependencies,individuals)
    if with_dependencies:
        latest = {pair:(state,dependencies(*pair) if state!="revoke" else None)
                  for pair,state in latest.items()}
    recheck(r,cat,register)
    return latest


def tree_inputs(tree_path,r,app,gate,index,cat=None):
    path = gate.selected_file(tree_path,{".ged"},index,tree=True)
    tree = r.read(path,exact=True)
    if cat is None:
        cat = dict(tree=path,sha256=r.sha(tree),workspace=r.workspace_id())
    else:
        require(r.sha(tree)==cat["sha256"],"changed tree, rebuild catalog")
    individuals = {}
    families = {}
    fields = app.load("validate_gedcom",r.ROOT).validated_fields(tree,numbered=True)
    for depth,xid,tag,value,line in fields:
        if depth==0:
            owner,kind = xid,tag
            if kind=="INDI":
                individuals[owner] = dict(names=[],refs=[],spouses=[])
            if kind=="FAM":
                families[owner] = {}
        elif depth==1 and kind=="INDI":
            item = individuals[owner]
            if tag=="NAME" and value:
                r.events["text"](value,r.UNSAFE_CARD)
                item["names"].append([line,value])
            if tag=="REFN":
                r.events["text"](value,r.UNSAFE_CARD)
                item["refs"].append(value)
            if tag=="FAMS":
                item["spouses"].append(value.strip("@"))
        elif depth==1 and kind=="FAM" and tag in {"HUSB","WIFE"}:
            families[owner][value.strip("@")] = tag
    people = {}
    try:
        raw = r.read(PEOPLE,exact=True)
    except (ValueError,OSError):
        raise Refusal("person register unavailable, run case readiness --json") from None
    for line,row in r.boundary["register_records"]("people",raw):
        pid = r.events["identifier"](row["person_id"].strip(),r.UNSAFE_CARD)
        require(pid not in people,"duplicate person ID")
        label = r.events["text"](row["preferred_label"],r.UNSAFE_CARD)
        people[pid] = dict(label=label,line=line,sha256=r.sha(encode(row)))
    return cat,individuals,families,people,r.sha(raw),dependency_index(tree,fields,individuals,r)


def validate_event(item,r,workspace):
    require(type(item["schema"]) is int and item["schema"] in {1,2},"unknown identity schema")
    keys = "schema workspace tree tree_sha256 person_sha256 xref person_id decision reviewer reason at previous"
    if item["schema"]==2:
        keys += " dependencies_sha256"
        require(re.fullmatch("[0-9a-f]{64}",item["dependencies_sha256"]))
    r.events["fields"](item,keys)
    require(item["workspace"]==workspace
            and item["decision"] in {"confirm","reject","revoke"},"invalid identity history")
    for key in ("xref","person_id","reviewer"):
        r.events["identifier"](item[key],r.UNSAFE_CARD)
    r.events["text"](item["reason"],r.UNSAFE_CARD)
    for key in ("workspace","tree_sha256","person_sha256"):
        require(re.fullmatch("[0-9a-f]{64}",item[key]))
    require(item["previous"] is None or re.fullmatch("[0-9a-f]{64}",item["previous"]))
    datetime.fromisoformat(item["at"])


def history(r,app):
    folder = r.ROOT/FOLDER
    events = []
    if not os.path.lexists(folder):
        return events
    app.check_folder(folder)
    prev = None
    for i,path in enumerate(sorted(folder.iterdir()),1):
        raw = r.read(f"{FOLDER}/{path.name}",exact=True)
        digest = r.sha(raw)
        require(path.name==f"{i:08d}-{digest}.json","changed identity journal")
        item = json.loads(raw,object_pairs_hook=r.unique_object)
        validate_event(item,r,r.workspace_id())
        require(item["previous"]==prev,"broken identity history")
        events.append(dict(item,sha256=digest))
        prev = digest
    return events


def states(events,cat,people,dependencies,individuals):
    latest = {}
    for item in events:
        if item["tree"]!=cat["tree"]:
            continue
        pair = item["xref"],item["person_id"]
        latest[pair] = item
    for pair,item in latest.items():
        current = (item["tree_sha256"]==cat["sha256"] if item["schema"]==1 else
                   item["dependencies_sha256"]==dependencies(*pair))
        current = current and item["person_sha256"]==people.get(pair[1],{}).get("sha256")
        latest[pair] = item["decision"] if current or item["decision"]=="revoke" else "stale"
    # A rollback can bring two otherwise valid approvals back into conflict.
    invalid = [pair for pair,value in latest.items() if value=="confirm"
               and (pair[0] not in individuals or conflict(*pair,individuals,latest))]
    for pair in invalid:
        latest[pair] = "stale"
    return latest


def conflict(xref,pid,individuals,latest):
    refs = individuals[xref]["refs"]
    if (refs and refs!=[pid]) or any(pid in row["refs"] for x,row in individuals.items() if x!=xref):
        return "REFN conflict"
    if any((x==xref or p==pid) and (x,p)!=(xref,pid) and d=="confirm" for (x,p),d in latest.items()):
        return "mapping conflict"
    return None


def documents(r,gate,index,cat):
    for key,digest in sorted(cat["documents"].items()):
        if Path(key).suffix.lower() not in {".txt",".md"}:
            continue
        gate.selected_file(key,{".txt",".md"},index)
        data = r.read(key,exact=True)
        require(r.sha(data)==digest,"changed document, rebuild catalog")
        yield key,data


def mentions(a,r,gate,index,cat,individuals,people,controls,skipped,partial):
    decode_document = gate.document_reader()
    names = defaultdict(set)
    labels = defaultdict(set)
    for x,row in individuals.items():
        for _,name in row["names"]:
            names[normal(name)].add(x)
    for pid,row in people.items():
        labels[normal(row["label"])].add(pid)

    def mention(path,line,name,role,locator,xrefs=(),pids=()):
        for value in (name,role,locator):
            r.events["text"](value,r.UNSAFE_CARD)
        xs = set(xrefs) | names.get(normal(name),set())
        ps = set(pids) | labels.get(normal(name),set())
        require(xs<=individuals.keys() and ps<=people.keys(),"unknown mention ID")
        for x in xs:
            ps.update(p for p in individuals[x]["refs"] if p in people)
        return dict(document=path,line=line,name=name,role=role,locator=locator,
                    xrefs=sorted(xs),person_ids=sorted(ps),ambiguous=len(xs)>1 or len(ps)>1,
                    refn={x:individuals[x]["refs"] for x in sorted(xs)})

    for x,row in individuals.items():
        for line,name in row["names"]:
            yield mention(cat["tree"],line,name,"INDI",x,[x])
    lengths = sorted({len(n.split()) for n in names.keys() | labels.keys() if n})
    for key,data in documents(r,gate,index,cat):
        # Keep the digest check above. Agent rules are not source records.
        if key in controls:
            continue
        try:
            decoded,legacy = decode_document(key,data)
            if legacy:
                partial.append(dict(document=key,sha256=cat["documents"][key],reason="legacy_print_symbols"))
        except ValueError:
            skipped.append(dict(document=key,sha256=cat["documents"][key],reason="invalid_utf8"))
            continue
        for line,text in enumerate(decoded.splitlines(),1):
            # Preserve spelling. Match whole names only, never infer from a partial token.
            tokens = list(re.finditer(r"[\w.-]+",text))
            xs = {t.group() for t in tokens if t.group() in individuals}
            ps = {t.group() for t in tokens if t.group() in people}
            for start,t in enumerate(tokens):
                for size in lengths:
                    if start+size>len(tokens):
                        continue
                    name = text[t.start():tokens[start+size-1].end()].strip(".")
                    token = normal(name)
                    if token in names or token in labels:
                        yield mention(key,line,name,"text",f"{line}:{t.start()+1}",xs,ps)
    if a.csv:
        path,digest = a.csv
        raw = r.reviewed_input(path,digest,"mentions")
        text = raw.decode("utf-8-sig")
        r.boundary["check_quotes"](text)
        reader = csv.DictReader(io.StringIO(text,newline=""),strict=True)
        fields = reader.fieldnames or []
        require({"name","role","locator"}<=set(fields) and len(fields)==len(set(fields)))
        for row in reader:
            require(None not in row and None not in row.values())
            yield mention(digest,reader.line_num,row["name"],row["role"],row["locator"],
                          [row["xref"]] if row.get("xref") else [],
                          [row["person_id"]] if row.get("person_id") else [])


def propose(a,r,app,gate,index,cat,individuals,families):
    owner = a.family or a.xref
    role = "INDI"
    if a.family:
        require(a.family in individuals[a.xref]["spouses"] and a.xref in families.get(a.family,{}),
                "not a verified spouse")
        role = families[a.family][a.xref]
    saved = app.load("capture",r.ROOT).selected({(owner,a.event)},r,app,gate,index)
    hits = [x for x in saved if x["receipt"]==a.receipt and x["tree"]==cat["tree"]
            and x["tree_sha256"]==cat["sha256"] and x["event_linked"]]
    require(len(hits)==1,"missing, stale or unlinked receipt")
    item = hits[0]
    raw = r.read(cat["tree"],exact=True)
    # Keep every existing citation scoped to its parent. Application IDs are
    # not GEDCOM pointers, even when their spelling happens to match.
    validate = app.load("validate_gedcom",r.ROOT)
    records = app.load("catalog",r.ROOT).tree_data(raw,validate,r)
    part = next(p for p in records[owner]["parts"] if p["line"]==item["line"])
    view = app.load("catalog",r.ROOT).event_view(records,owner,part)
    scope = {(row["owner"],row["line"]) for row in view["records"]}
    before = []
    stack = []
    for depth,xid,tag,value,line in validate.validated_fields(raw,numbered=True):
        if depth==0:
            current = xid
        if depth<=1:
            selected = (current,line) in scope
        del stack[depth:]
        if selected and tag in {"SOUR","OBJE","PAGE","FILE"} and value:
            try:
                r.events["text"](value,r.UNSAFE_CARD)
            except ValueError:
                value = None
            before.append(dict(owner=current,line=line,parent=stack[-1] if stack else None,
                               tag=tag,value=value))
        stack.append(line)
    proposed = [["SOUR",item["resource"]],["PAGE",item["locator"]],
                ["OBJE",item["artifact"]],["FILE",item["file"]]]
    return dict(owner=owner,role=role,event=a.event,line=item["line"],receipt=item["receipt"],
                media_sha256=item["sha256"],existing=before,proposed=proposed,
                review_existing=bool(before),pointers_resolved=False,tree_written=False)


def portable_export(r,cat,register,events,latest,revision):
    # The source chain was validated in full. Only records for this tree are
    # disclosed. The digest of the exported selection is not a signature.
    payload = dict(schema=1,kind="identity-review",workspace=cat["workspace"],tree=cat["tree"],
                   tree_sha256=cat["sha256"],register_sha256=register,revision=revision,
                   events=[x for x in events if x["tree"]==cat["tree"]],
                   stale=[list(pair) for pair,state in latest.items() if state=="stale"])
    return dict(payload,content_sha256=r.sha(encode(payload)))


def portable_review(a,r,cat,people,individuals,dependencies,local):
    require(0<a.limit<=100 and a.offset>=0)
    raw = r.reviewed_input(a.bundle,a.sha256,"identity review")
    bundle = json.loads(raw.decode("utf-8-sig"),object_pairs_hook=r.unique_object)
    checksum = bundle.pop("content_sha256")
    require(checksum==r.sha(encode(bundle)),"changed identity export")
    r.events["fields"](bundle,"schema kind workspace tree tree_sha256 register_sha256 revision events stale")
    require(type(bundle["schema"]) is int and bundle["schema"]==1 and bundle["kind"]=="identity-review")
    require(type(bundle["revision"]) is int and bundle["revision"]>0)
    require(isinstance(bundle["events"],list) and isinstance(bundle["stale"],list))
    for key in ("workspace","tree_sha256","register_sha256"):
        require(re.fullmatch("[0-9a-f]{64}",bundle[key]))
    # Never open the source tree path. The destination comes exclusively from
    # its own digest-approved catalog, so a restored GEDCOM may be renamed.
    r.events["text"](bundle["tree"],r.UNSAFE_CARD)
    entries = {}
    seen = set()
    for item in bundle["events"]:
        digest = item.pop("sha256")
        require(digest==r.sha(encode(item)),"changed identity event")
        require(re.fullmatch("[0-9a-f]{64}",digest) and digest not in seen)
        seen.add(digest)
        validate_event(item,r,bundle["workspace"])
        require(item["tree"]==bundle["tree"])
        entries[item["xref"],item["person_id"]] = (item,digest)
    stale = {tuple(pair) for pair in bundle["stale"]}
    require(stale<=entries.keys())
    rows = []
    for pair,(item,digest) in entries.items():
        x,p = pair
        reasons = []
        if pair in stale:
            reasons.append("stale_at_export")
        if x not in individuals:
            reasons.append("missing_xref")
        elif item["schema"]==1:
            if item["tree_sha256"]!=cat["sha256"]:
                reasons.append("legacy_tree_changed")
        elif item["dependencies_sha256"]!=dependencies(x,p):
            reasons.append("tree_dependencies_changed")
        if p not in people:
            reasons.append("missing_person")
        elif item["person_sha256"]!=people[p]["sha256"]:
            reasons.append("person_changed")
        if x in individuals and item["decision"]=="confirm":
            issue = conflict(x,p,individuals,local)
            if issue:
                reasons.append(issue)
        current = local.get(pair)
        if current in {"reject","confirm"} and current!=item["decision"]:
            reasons.append("local_decision_conflict")
        status = "revoked" if item["decision"]=="revoke" else "stale" if reasons else "manual_review"
        rows.append(dict(xref=x,person_id=p,decision=item["decision"],source_event=digest,
                         status=status,reasons=reasons,local_state=current))
    end = a.offset+a.limit
    return dict(pairs=rows[a.offset:end],count=len(rows),next_offset=end if len(rows)>end else None,
                applied=False,manual_review_required=True,source_sha256=a.sha256,
                source_revision=bundle["revision"],same_tree_bytes=bundle["tree_sha256"]==cat["sha256"])


def run(a,r,app,db=None):
    gate,index = app.load("dispatch",r.ROOT),app.load("local_index",r.ROOT)
    cat,individuals,families,people,register,dependencies = inputs(a,r,app,gate,index)
    events = history(r,app)
    latest = states(events,cat,people,dependencies,individuals)
    previous = events[-1]["sha256"] if events else None
    context = [cat["workspace"],a.digest,register,a.csv[1] if a.csv else None]
    head = r.sha(encode([*context,previous]))
    result = dict(schema=1,head=head,tree_sha256=cat["sha256"],register_sha256=register,
                  verified_fact=False,coverage_complete=False)
    if a.action in ("export","review"):
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            r.verify_snapshot(db,True)
        revision = r.revision(db)
        if a.action=="export":
            result = portable_export(r,cat,register,events,latest,revision)
        else:
            result.update(portable_review(a,r,cat,people,individuals,dependencies,latest),revision=revision)
        app.recheck()
    elif a.action=="queue":
        require(0<a.limit<=100 and min(a.offset,a.history_offset,a.states_offset)>=0)
        page = []
        total = 0
        names = r.boundary["POLICY_NAMES"]
        controls = {key for key in cat["documents"] if Path(key).name.casefold() in names}
        result["excluded_instruction_files"] = len(controls)
        skipped,partial = [],[]
        for total,row in enumerate(mentions(a,r,gate,index,cat,individuals,people,controls,skipped,partial),1):
            if a.offset<total<=a.offset+a.limit:
                row["alternatives"] = [dict(xref=x,person_id=p,state=latest.get((x,p),"pending"),
                    conflict=conflict(x,p,individuals,latest)) for x in row["xrefs"] for p in row["person_ids"]]
                page.append(row)
        result.update(mentions=page,count=total,next_offset=a.offset+a.limit if total>a.offset+a.limit else None)
        result.update(undecodable=len(skipped),skipped_documents=skipped,
                      foreign_cases=cat.get("foreign_cases",0),
                      partial_documents=partial,
                      gaps=(["undecodable_documents"] if skipped else [])+(["partial_decode"] if partial else []))
        scoped = [item for item in events if item["tree"]==cat["tree"]]
        mappings = [dict(xref=x,person_id=p,state=d) for (x,p),d in latest.items()]
        for key,rows,start in (("history",scoped,a.history_offset),("states",mappings,a.states_offset)):
            end = start+a.limit
            result[key] = rows[start:end]
            result[key+"_count"] = len(rows)
            result["next_"+key+"_offset"] = end if end<len(rows) else None
    else:
        pair = a.xref,a.person_id
        for key in pair:
            r.events["identifier"](key,r.UNSAFE_CARD)
        require(a.xref in individuals and a.person_id in people,"unknown mapping ID")
        current = latest.get(pair)
        issue = conflict(*pair,individuals,latest)
        result.update(xref=a.xref,person_id=a.person_id)
        if a.action=="diff":
            require(current=="confirm" and not issue,"current manual confirmation required")
            result.update(propose(a,r,app,gate,index,cat,individuals,families))
        else:
            require(head==a.head,"changed inputs or decision history")
            if a.decision=="confirm":
                require(not issue,issue)
            if a.decision=="revoke":
                require(current in {"confirm","reject","stale"},"nothing to revoke")
            else:
                require(current not in {"confirm","reject"},"revoke prior decision first")
            item = dict(schema=2,workspace=cat["workspace"],tree=cat["tree"],tree_sha256=cat["sha256"],
                        dependencies_sha256=dependencies(*pair),
                        xref=a.xref,person_id=a.person_id,person_sha256=people[a.person_id]["sha256"],
                        reviewer=r.events["identifier"](a.reviewer,r.UNSAFE_CARD),decision=a.decision,
                        reason=a.reason,at=datetime.now(timezone.utc).isoformat(),previous=previous)
            payload = encode(item)
            digest = r.sha(payload)
            name = f"{len(events)+1:08d}-{digest}.json"
            index.check_disk()
            folder = r.ROOT/FOLDER
            app.recheck()
            r.private(folder)
            app.check_folder(folder)
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                temp = Path(tmp)/name
                app.write_new(temp,payload)
                for _ in documents(r,gate,index,cat):
                    pass
                if a.csv:
                    r.reviewed_input(*a.csv,"mentions")
                app.recheck()
                recheck(r,cat,register)
                app.check_folder(folder)
                r.case_format["publish"](temp,folder/name)
            require(history(r,app)[-1]["sha256"]==digest)
            result.update(decision=item,head=r.sha(encode([*context,digest])))
    recheck(r,cat,register)
    return result


def recheck(r,cat,register):
    require(r.sha(r.read(PEOPLE,exact=True))==register and r.workspace_id()==cat["workspace"]
            and r.sha(r.read(cat["tree"],exact=True))==cat["sha256"],"changed identity inputs")


def main(args,r,app):
    parser = argparse.ArgumentParser(prog="identity",allow_abbrev=False)
    sub = parser.add_subparsers(dest="action",required=True)
    for action in ("queue","decide","diff","export","review"):
        p = sub.add_parser(action,allow_abbrev=False)
        p.add_argument("catalog")
        p.add_argument("digest")
        p.add_argument("--json",action="store_true",required=True)
        p.set_defaults(csv=None)
        if action=="export":
            continue
        if action=="review":
            p.add_argument("bundle")
            p.add_argument("sha256")
            p.add_argument("--limit",type=int,default=20)
            p.add_argument("--offset",type=int,default=0)
            continue
        if action!="diff":
            p.add_argument("--csv",nargs=2,metavar=("PATH","SHA256"))
        if action=="queue":
            p.add_argument("--offset",type=int,default=0)
            p.add_argument("--history-offset",type=int,default=0)
            p.add_argument("--states-offset",type=int,default=0)
            p.add_argument("--limit",type=int,default=20)
            continue
        p.add_argument("xref")
        p.add_argument("person_id")
        if action=="decide":
            p.add_argument("decision",choices=("confirm","reject","revoke"))
            p.add_argument("--head",required=True)
            p.add_argument("--reviewer",required=True)
            p.add_argument("--manual",action="store_true",required=True)
        else:
            p.add_argument("event")
            p.add_argument("receipt")
            p.add_argument("--family")
    a = parser.parse_args(args)
    try:
        if a.action=="decide":
            reason = sys.stdin.buffer.read(4097)
            require(len(reason)<=4096,"reason too long")
            a.reason = r.events["text"](reason.decode("utf-8-sig").strip(),r.UNSAFE_CARD)
        root = r.ROOT.lstat()
        connection = closing(r.connect(r.DB)) if a.action in ("export","review") else nullcontext()
        with connection as db, r._sqlite_guard["directory_lock"](r.ROOT/FOLDER,root):
            require(os.path.samestat(root,r.ROOT.lstat()))
            print(encode(run(a,r,app,db)).decode())
    except Refusal:
        raise
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError,IndexError,OSError,csv.Error,StopIteration):
        raise ValueError("invalid or inaccessible private identity input") from None
