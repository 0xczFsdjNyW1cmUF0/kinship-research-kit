"""Private, derived local evidence inventory. Never resolve a locator from a record."""
import argparse
from collections import defaultdict, deque
import json
from pathlib import Path
import re


def require(ok, message="invalid local catalog"):
    if not ok:
        raise ValueError(message)


TEXT = {".txt",".md"}
ARTIFACT = re.compile(r"(?<!\w)A-?\d+(?!\w)")
REGISTER = "registers/artifact-register.csv"
WORD = re.compile(r"[^\W_]+(?:-[^\W_]+)*")
FILENAME = re.compile(r"[\w.-]+\.(?:png|jpe?g|tiff?|pdf|djvu|heic|webp|jp2|txt|md)\b",re.I)


def tree_data(raw,validate,r):
    records = {}
    for depth,xid,tag,value,line in validate.validated_fields(raw,numbered=True):
        if depth==0:
            node = dict(kind=tag,parts=[])
            if xid:
                r.events["text"](xid,r.UNSAFE_CARD)
                records[xid] = node
            if tag not in {"SOUR","OBJE","NOTE","SNOTE","REPO"}:
                continue
        if depth<=1:
            part = dict(tag=tag,line=line,fields=[],refs=[],hints=[],files=[],artifacts=[])
            node["parts"].append(part)
        pointer = re.fullmatch(r"@([^@]+)@",value)
        if pointer and tag in {"SOUR","OBJE","REPO","NOTE","SNOTE","FAMS","FAMC"}:
            part["refs"].append([tag,pointer[1]])
            continue
        if node["kind"]=="SOUR" and depth==1 and tag=="NOTE" and value.startswith("SHA-256:"):
            part["source_digest"] = value[8:].strip().lower() if re.fullmatch(
                r"SHA-256: [a-fA-F0-9]{64}",value) else None
        if tag=="FILE":
            part["files"].append(value)
        part["artifacts"].extend(ARTIFACT.findall(value))
        part["hints"].extend(FILENAME.findall(re.sub(r"\S*://\S+","",value)))
        if depth and tag in {"DATE","PLAC","TYPE","PAGE","TITL","CALN","SOUR","OCCU","RELI","EDUC"}:
            if value and len(value)<=160 and not r.UNSAFE_CARD.search(value):
                part["fields"].append([line,depth,tag,value])
    return records


def digest_only(key):
    return (key=="sources/index.csv" or Path(key).suffix.lower()==".markdown" or
            key.startswith("imported-documents/") and Path(key).suffix.lower() in {".tsv",".csv"})


def inventory(index,gate,r,tables=False):
    for key,stamp in (index.inventory(include_markdown=True) if tables else index.inventory()):
        if Path(key).suffix.lower() in gate.MEDIA | TEXT or key==REGISTER or (tables and digest_only(key)):
            yield key,stamp


def hash_links(declared,names,hashes,by_name,links,origins):
    """Resolve only against the finished inventory. Never follow a locator."""
    by_digest = defaultdict(list)
    for path,digest in hashes.items():
        if path!=REGISTER:
            by_digest[digest].append(path)
    expected = defaultdict(set)
    for label, digest in declared.items():
        if re.fullmatch("[a-f0-9]{64}",digest):
            for name in names[label]:
                if name and "://" not in name:
                    expected[name].add(digest)
    info = {}
    for label,digest in declared.items():
        if not re.fullmatch("[a-f0-9]{64}",digest):
            info[label] = dict(warnings=["invalid_registered_digest"],copy_count=0,named=[])
            continue
        matching = by_digest.get(digest,[])
        named = set()
        alternatives = set()
        warnings = set()
        for value in names[label]:
            if len(expected.get(value,()))>1:
                warnings.add("conflicting_registered_digests")
            if value in hashes and value!=REGISTER:
                named.add(value)
            elif value and not re.search(r"://",value):
                warnings.add("registered_path_unresolved")
                basename = value.replace("\\","/").rsplit("/",1)[-1].casefold()
                alternatives.update(k for k in by_name.get(basename,[]) if k!=REGISTER)
        if not matching:
            warnings.add("registered_digest_not_in_catalog")
        if any(hashes[path]!=digest for path in named):
            warnings.add("registered_path_hash_conflict")
        if any(hashes[path]!=digest for path in alternatives):
            warnings.add("basename_hash_conflict")
        # A match is a possible copy, not a second independent source.
        # Associate both files and conflicts with the register so a paged
        # lookup also verifies the exact register bytes behind each lead.
        for path in set(matching)|alternatives:
            links[label].add(path)
            origins[label][path].add(REGISTER)
        info[label] = dict(warnings=sorted(warnings),copy_count=len(matching),named=sorted(named))
    return info


def build(a,r,index,gate,validate,*,checks=None):
    tree = gate.selected_file(a.tree,{".ged"},index,tree=True)
    raw = r.read(tree,exact=True)
    require(r.sha(raw)==a.digest,"changed GEDCOM")
    records = tree_data(raw,validate,r)
    sources = [node for node in records.values() if node["kind"]=="SOUR"
               and any("source_digest" in part for part in node["parts"])]
    scanned = dict(inventory(index,gate,r,bool(sources)))
    files = {k:v for k,v in scanned.items() if not digest_only(k)}
    excluded = set()
    for key in scanned:
        try:
            r.events["text"](key,r.UNSAFE_CARD)
            if not r.boundary["windows"]:
                for item in (r.ROOT/key,*(r.ROOT/key).parents):
                    if item==r.ROOT:
                        break
                    st = item.lstat()
                    if st.st_uid!=r.os.getuid() or st.st_mode & 0o077:
                        excluded.add(key)
                        break
        except ValueError:
            excluded.add(key)
    controls = {key for key in files if Path(key).name.casefold() in r.boundary["POLICY_NAMES"]}
    by_name = defaultdict(list)
    for key in files.keys()-excluded-controls:
        by_name[Path(key).name.casefold()].append(key)
    hashes = {}
    mentions = defaultdict(list)
    links = defaultdict(set)
    origins = defaultdict(lambda:defaultdict(set))
    declared = {}
    names = {}
    seen = set()
    skipped = 0
    for key in sorted(files.keys()-excluded):
        data = r.read(key)
        hashes[key] = r.sha(data)
        if key in controls:
            continue
        if key=="registers/artifact-register.csv":
            for line,row in r.boundary["register_records"]("artifacts",data):
                label = row["artifact_id"].strip()
                r.events["text"](label,r.UNSAFE_CARD)
                require(label not in seen)
                seen.add(label)
                if row.get("sha256"):
                    declared[label] = row["sha256"].strip().lower()
                    names[label] = [row.get(k,"") for k in ("local_path","source_url_or_path")]
                for field in ("local_path","source_url_or_path"):
                    path = row.get(field)
                    if path in files and path not in excluded and path not in controls:
                        links[label].add(path)
                        origins[label][path].add(key)
                mentions[label].append([key,line])
        elif Path(key).suffix.lower() in TEXT:
            try:
                lines = data.decode("utf-8-sig").splitlines()
            except UnicodeError:
                skipped += 1
                continue
            for line,text in enumerate(lines,1):
                ids = {x for x in WORD.findall(text) if x in records}
                ids.update(ARTIFACT.findall(text))
                for label in sorted(ids):
                    mentions[label].append([key,line])
                    for name in FILENAME.findall(re.sub(r"\S*://\S+","",text)):
                        for hit in by_name.get(name.casefold(),()):
                            links[label].add(hit)
                            origins[label][hit].add(key)
        for label in set(WORD.findall(key)):
            if label in records or ARTIFACT.fullmatch(label):
                links[label].add(key)
    evidence = {k:v for k,v in hashes.items() if k not in controls}
    hash_info = hash_links(declared,names,evidence,by_name,links,origins)
    # Compare only bytes in the selected inventory. A GEDCOM note is never a path to open.
    stats = dict(matched=0,missing=0,ambiguous=0)
    if sources:
        by_digest = defaultdict(list)
        for key,digest in evidence.items():
            if key!=REGISTER:
                by_digest[digest].append(key)
        for key in sorted(scanned.keys()-files.keys()-excluded):
            by_digest[r.sha(r.read(key,exact=True))].append(key)
        for source in sources:
            declarations = [p for p in source["parts"] if "source_digest" in p]
            digests = {p["source_digest"] for p in declarations}
            if len(digests)!=1 or None in digests:
                stats["ambiguous"] += 1
                continue
            hits = sorted(by_digest.get(declarations[0]["source_digest"],[]))
            stats["matched" if hits else "missing"] += 1
            declarations[0]["digest_files"] = hits
    for node in records.values():
        for part in node["parts"]:
            part["unresolved"] = sum(k not in evidence for k in part["files"])
            part["files"] = sorted(set(part["files"]).intersection(evidence))
            part["hints"] = sorted({k for name in part["hints"] for k in by_name.get(name.casefold(),())})
    for source in sources:
        for part in source["parts"]:
            for key in part.get("digest_files",[]):
                hashes[key] = part["source_digest"]
    def unchanged():
        require(scanned==dict(inventory(index,gate,r,bool(sources))) and r.read(tree,exact=True)==raw,"changed inputs")
    unchanged()
    if checks is not None:
        checks.append(unchanged)
    return dict(schema=1,workspace=r.workspace_id(),tree=tree,sha256=a.digest,records=records,
                documents=hashes,mentions=mentions,links={k:sorted(v) for k,v in links.items()},
                origins={k:{p:sorted(v) for p,v in paths.items()} for k,paths in origins.items()},
                declared={k:v for k,v in declared.items() if re.fullmatch("[a-f0-9]{64}",v)},
                hash_info=hash_info,source_digests=stats,
                excluded_unsafe=len(excluded),undecodable=skipped,coverage_complete=False)


def event_view(records,owner,part):
    queue = deque([(owner,part)])
    seen = set()
    rows = []
    missing = 0
    while queue:
        key,row = queue.popleft()
        if (key,row["line"]) in seen:
            continue
        seen.add((key,row["line"]))
        rows.append(dict(row,owner=key))
        for tag,x in row["refs"]:
            if tag in {"FAMC","FAMS"}:
                continue
            if x not in records or records[x]["kind"] not in {"SOUR","REPO","OBJE","NOTE","SNOTE"}:
                missing += 1
                continue
            queue.extend((x,other) for other in records[x]["parts"])
    return dict(owner=owner,line=part["line"],records=rows,unresolved=missing)


def check_policy_origins(cat,r):
    """Old catalogs may have linked a person or file from agent instructions."""
    controls = {key for key in cat["documents"] if Path(key).name.casefold() in r.boundary["POLICY_NAMES"]}
    if controls:
        unsafe = (any(key in controls for rows in cat["mentions"].values() for key,_ in rows)
                  or any(controls.intersection(keys) for keys in cat["links"].values())
                  or any(controls.intersection(keys) for paths in cat["origins"].values() for keys in paths.values())
                  or any(controls.intersection(part.get(k,())) for node in cat["records"].values()
                         for part in node["parts"] for k in ("files","hints","digest_files")))
        require(not unsafe,"instruction references, refresh catalog")
    return controls


def find(a,r,index,gate,app,*,return_catalog=False):
    data = r.reviewed_input(a.catalog,a.digest,"catalog")
    cat = json.loads(data,object_pairs_hook=r.unique_object)
    require(cat["schema"]==1 and cat["workspace"]==r.workspace_id(),"wrong workspace")
    check_policy_origins(cat,r)
    tree = gate.selected_file(cat["tree"],{".ged"},index,tree=True)
    require(r.sha(r.read(tree,exact=True))==cat["sha256"],"changed tree")
    requests = [(a.xref,a.event),*a.also]
    results = []
    checked = {}
    for xref,event in requests:
        require(re.fullmatch("[A-Z_0-9]+",event))
        results.append(lookup(a,r,index,gate,cat,checked,xref,event,batch=return_catalog))
    api = app.load("capture",r.ROOT)
    if api.os.path.lexists(r.ROOT/api.FOLDER):
        pairs = {(e["owner"],row["event"]) for row in results for e in row["events"]}
        saved = api.selected(pairs.union(map(tuple,requests)),r,app,gate,index)
        for row in results:
            origins = {(e["owner"],e["line"]) for e in row["events"]}
            owners = {row["xref"]} | {k for k,_ in origins}
            relevant = [x for x in saved if x["event"]==row["event"] and x["xref"] in owners]
            row["captures"] = [x for x in relevant if x["tree"]==tree and x["tree_current"]
                               and (x["xref"],x["line"]) in origins]
            row["other_captures"] = len(relevant)-len(row["captures"])
    require(r.sha(r.read(tree,exact=True))==cat["sha256"],"changed tree")
    result = dict(schema=1,results=results,coverage_complete=False) if a.also else results[0]
    return (result,cat) if return_catalog else result


def lookup(a,r,index,gate,cat,checked,xref,event,*,batch=False):
    records = cat["records"]
    require(xref in records and records[xref]["kind"]=="INDI","unknown XREF")
    families = {x:tag for part in records[xref]["parts"] for tag,x in part["refs"]
                if tag in {"FAMS","FAMC"} and x in records and records[x]["kind"]=="FAM"}
    events,context = [],[]
    labels = {xref}
    for owner in [xref,*sorted(families)]:
        for part in records[owner]["parts"]:
            if part["tag"]==event:
                item = event_view(records,owner,part)
                item["role"] = families.get(owner,"INDI")
                (context if item["role"]=="FAMC" else events).append(item)
            elif part["tag"] in {"SOUR","OBJE","NOTE","SNOTE"}:
                context.append(event_view(records,owner,part))
    paths = set()
    digest_paths = set()
    event_labels = {x for e in events for row in e["records"] for x in row["artifacts"]}
    for entry in events+context:
        for row in entry["records"]:
            labels.add(row["owner"])
            labels.update(row["artifacts"])
            paths.update(row["files"])
            for key in row.get("digest_files",[]):
                require(row["source_digest"]==cat["documents"][key])
                digest_paths.add(key)
                paths.add(key)
            paths.update(row["hints"])
    candidates = []
    for label in sorted(labels):
        for key,line in cat["mentions"].get(label,[]):
            candidates.append([label,key,line])
        for key in cat["links"].get(label,[]):
            candidates.append([label,key,None])
    def priority(item):
        label,key,line = item
        direct = "registers/artifact-register.csv" in cat["origins"].get(label,{}).get(key,[])
        matched = direct and cat["documents"][key]==cat["declared"].get(label)
        return (0 if label in event_labels else 1 if label==xref else 2,
                -1 if matched else 0 if direct else 1 if line is None else 2)
    candidates.sort(key=priority)
    page = candidates[a.offset:a.offset+a.limit]
    paths.update(row[1] for row in page)
    if event_labels and REGISTER in cat["documents"]:
        paths.add(REGISTER)
    mismatches = []
    matches = []
    warnings = {}
    for label,key,line in page:
        info = cat.get("hash_info",{}).get(label)
        if info and info["warnings"]:
            paths.add(REGISTER)
            warnings[label] = info["warnings"]
        if line is None:
            sources = cat["origins"].get(label,{}).get(key,[])
            paths.update(sources)
            if ("registers/artifact-register.csv" in sources and label in cat["declared"]
                    and cat["documents"][key]!=cat["declared"][label]):
                mismatches.append([label,key])
            elif info and REGISTER in sources and label in cat["declared"]:
                matches.append(dict(artifact_id=label,file=key,sha256=cat["documents"][key],
                                    registered_path=key in info["named"],copy_count=info["copy_count"],
                                    independence_verified=False))
    files = {}
    for key in sorted(paths):
        if key!="registers/artifact-register.csv":
            allowed = {".csv",".tsv",".markdown"} if key in digest_paths and digest_only(key) else set()
            gate.selected_file(key,gate.MEDIA|TEXT|allowed,index)
        files[key] = cat["documents"][key]
    if batch:
        checked.update(r.verified_digests(files.keys()-checked.keys()))
    for key,digest in files.items():
        if key not in checked:
            checked[key] = r.sha(r.read(key,exact=True))
        require(checked[key]==digest,"changed document, rebuild catalog")
    if a.brief:
        events = [dict(owner=e["owner"],role=e["role"],line=e["line"],
                       unresolved_files=sum(row["unresolved"] for row in e["records"]),
                       unresolved=e["unresolved"],fields=[f for row in e["records"] for f in row["fields"]][:6],
                       artifact_ids=sorted({x for row in e["records"] for x in row["artifacts"]})[:5],
                       files=sorted({x for row in e["records"] for x in row["files"]})[:5]) for e in events]
        context = dict(count=len(context))
    return dict(schema=1,xref=xref,event=event,tree_sha256=cat["sha256"],events=events,details_omitted=a.brief,
                context=context,hash_mismatches=mismatches,hash_matches=matches,hash_warnings=warnings,
                candidates=page,documents=files,candidate_count=len(candidates),
                next_offset=a.offset+a.limit if len(candidates)>a.offset+a.limit else None,
                scope="snapshot; only returned files rechecked",verified_fact=False,coverage_complete=False)


def main(args,r,app):
    load = app.load
    parser = argparse.ArgumentParser(prog="catalog",allow_abbrev=False)
    sub = parser.add_subparsers(dest="action",required=True)
    capture = sub.add_parser("capture",allow_abbrev=False)
    capture.add_argument("source")
    capture.add_argument("plan")
    capture.add_argument("digest")
    capture.add_argument("--json",action="store_true",required=True)
    saved = sub.add_parser("saved",allow_abbrev=False)
    saved.add_argument("xref")
    saved.add_argument("event")
    saved.add_argument("--json",action="store_true",required=True)
    refresh = sub.add_parser("refresh",allow_abbrev=False)
    refresh.add_argument("catalog")
    refresh.add_argument("digest")
    refresh.add_argument("output")
    refresh.add_argument("--json",action="store_true",required=True)
    create = sub.add_parser("build",allow_abbrev=False)
    create.add_argument("tree")
    query = sub.add_parser("find",allow_abbrev=False)
    query.add_argument("catalog")
    for p in (create,query):
        p.add_argument("digest")
        p.add_argument("--json",action="store_true",required=True)
    query.add_argument("xref")
    query.add_argument("event")
    query.add_argument("--also",nargs=2,action="append",default=[],metavar=("XREF","EVENT"))
    query.add_argument("--brief",action="store_true")
    query.add_argument("--limit",type=int,default=10)
    query.add_argument("--offset",type=int,default=0)
    a = parser.parse_args(args)
    index,gate = load("local_index",r.ROOT),load("dispatch",r.ROOT)
    try:
        if a.action in ("capture","saved"):
            api = load("capture",r.ROOT)
            result = getattr(api,a.action)(a,r,app,gate,index)
        elif a.action=="refresh":
            index.check_disk()
            result = load("catalog_refresh",r.ROOT).refresh(a,r,app,index,gate,load("catalog",r.ROOT))
        elif a.action=="build":
            index.check_disk()
            result = build(a,r,index,gate,load("validate_gedcom",r.ROOT))
        else:
            require(0<a.limit<=100 and a.offset>=0 and re.fullmatch("[A-Z_0-9]+",a.event))
            result = find(a,r,index,gate,app)
        print(json.dumps(result,sort_keys=True,separators=(",",":")))
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError,IndexError,OSError) as exc:
        if type(exc) is ValueError and str(exc) in {"changed tree","changed GEDCOM","unknown XREF",
                "wrong workspace","changed document, rebuild catalog","changed inputs","instruction references, refresh catalog"}:
            raise
        raise ValueError("invalid or inaccessible private catalog input") from None
