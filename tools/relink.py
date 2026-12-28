"""Review possible local copies without following register paths or changing links."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing, redirect_stdout
import io
import os
import re
import unicodedata


STATES = ("exact","relocated","by_hash","ambiguous","conflict","invalid_digest","hints_only","unresolved")


def normalized(text):
    return unicodedata.normalize("NFC",text.strip()).casefold()


def label(text):
    return " ".join(re.findall(r"[^\W_]+",normalized(text)))


def previous_name(key):
    """Undo known migration naming conventions only as a hint."""
    if key.startswith("imported-documents/"):
        key = key.removesuffix(".data")
    for prefix in ("imported-notes/","imported-documents/","imported-materials/"):
        if key.startswith(prefix):
            key = key[len(prefix):]
            break
    return "/".join("originals" if p=="working-copies" else p for p in key.split("/"))


def file_locator(value):
    """Keep local paths and file URIs distinct from descriptions and remote citations."""
    for part in re.split(r"(?:;\s+|\s+\+\s+)",value.strip()):
        if re.match(r"(?i)^(?:https?|ftp)://",part):
            continue
        if (re.match(r"(?i)^(?:file:|/|[A-Z]:[\\/]|[.~]+[\\/])",part)
                or "\\" in part or re.search(r"[^\s\d/]/[^\s/]",part)
                or re.search(r"(?i)[.](?:txt|pdfa?|jp[e]?g|png|tiff?|html?|jsonl?|md|markdown|csv|tsv|ged|"
                             r"docx?|zip|xml|xlsx?|heic|webp|jp2|djvu|yaml|yml|rtf|odt|eml|log|gz|ods|mht|msg|"
                             r"pages|numbers|data)\b",part)):
            return True
    return False


def references(value):
    """Parse annotated skill references as inventory keys, never filesystem paths."""
    value = value.strip()
    if not value:
        return []
    parts = []
    start = depth = 0
    for i,c in enumerate(value):
        if c=="(":
            depth += 1
        elif c==")" and depth:
            depth -= 1
        elif not depth and c in {";","+"} and i+1<len(value):
            if c=="+" and not (i and value[i-1].isspace() and value[i+1].isspace()):
                continue
            if c==";" and not value[i+1].isspace():
                if not value.startswith(("../","./"),i+1) or re.match(r"[a-zA-Z]+://",value[start:start+64].lstrip()):
                    continue
            parts.append(value[start:i].strip())
            start = i+1
    parts.append(value[start:].strip())
    result = []
    for part in parts:
        if re.match(r"[a-zA-Z]+://",part):
            continue
        name = part.replace("\\","/")
        prefix,separator,annotation = name.partition(" (")
        if separator and re.search(r"[.]\w{1,10}$",prefix) and re.fullmatch(r"[^()]*[)]",annotation):
            name = prefix
        # Flattened skill exports keep paths relative to the former registers directory.
        # Only match a single prefix, within the already isolated case.
        name = name.removeprefix("../").removeprefix("./")
        if (not name or ":" in name or any(k in {"",".",".."} for k in name.split("/"))):
            result.append(None)
        else:
            result.append(name)
    return result


def aliases(hashes):
    result = defaultdict(set)
    for key in hashes:
        result[key].add(key)
        result["digest",hashes[key]].add(key)
        result[previous_name(key)].add(key)
    return result


def reference_only(row):
    """Distinguish a narrative or viewer identifier from a promised local file."""
    if row.get("local_path") or row.get("sha256","").strip():
        return False
    value = row.get("source_url_or_path","").strip()
    if not re.match(r"(?i)^(?:agent-capture:|сообщение (?:владельца|пользователя)\b|"
                    r"(?:[\w-]+[.])+(?:ru|org|com|net)\s+вьювер\b|https?://)",value):
        return False
    rest = re.sub(r"(?i)https?://\S+","",value)
    rest = re.sub(r"(?i)\binfo\.htm\?id=\d+\b|\bcatalog/[a-f0-9-]{36}/\d+\b","",rest)
    rest = re.sub(r"(?i)\b[\w.-]+\.(?:com|org|ru|net)/[\w/-]+(?:\?page=\d+)?(?=[: ),]|$)","",rest)
    return not (file_locator(rest) or re.search(r"(?:^|[\s(])(?:[.~]*[/\\]|[a-zA-Z]:|file:)|…\w+",rest))


def resolve(row,paths,hashes):
    value = row.get("source_url_or_path","")
    if value not in hashes and reference_only(row):
        return "external",[]
    keys = [value] if value in hashes else references(value)
    if not keys:
        digest = row.get("sha256","").strip().lower()
        if digest and not row.get("local_path"):
            same = paths.get(("digest",digest),())
            return ("by_digest",sorted(same)) if same else ("missing",[])
        return ("missing" if file_locator(value) or file_locator(re.sub(r"(?i)https?://\S+","",value)) else "external"),[]
    digest = row.get("sha256","").strip().lower()
    files = []
    incomplete = ambiguous = False
    for key in keys:
        choices = paths.get(key,())
        if len(choices)>1:
            ambiguous = True
        if not choices:
            incomplete = True
        else:
            files.extend(sorted(choices))
    if ambiguous:
        return "ambiguous",files
    if incomplete:
        if len(keys)>1 or (digest and any(c in (keys[0] or value) for c in ";+")):
            return "partial",sorted(set(files).union(paths.get(("digest",digest),())))
        if (keys[0] and digest
                and re.fullmatch("[0-9a-f]{64}",digest)):
            matches = paths.get(("digest",digest),())
            if matches:
                return "by_digest",sorted(matches)
        if not digest and not file_locator(value):
            return "review_locator",[]
        return "missing",[]
    if digest and (len(files)!=1 or hashes[files[0]]!=digest):
        return "digest_review",files
    return ("verified" if digest else "path_only"),files


def binding(row,paths,hashes,parts,verified):
    """Treat stale provenance as history only after verifying every declared pin."""
    prior = resolve(row,paths,hashes)
    local = row.get("local_path","")
    digest = row.get("sha256","").strip().lower()
    if parts is None or any(verified.get(p)!=h for p,h in parts):
        return prior
    if local and (not re.fullmatch("[0-9a-f]{64}",digest) or verified.get(local)!=digest):
        return prior
    if not local and (not parts or digest):
        return prior
    pins = dict(parts)
    if local:
        if local in pins and pins[local]!=digest:
            return prior
        pins[local] = digest
    value = row.get("source_url_or_path","")
    refs = [value] if value in hashes else references(value)
    actual = {p for key in refs for p in paths.get(key,())}
    if any(hashes[p] not in pins.values() for p in actual):
        return "digest_review",sorted(actual)
    if len(refs)>1:
        # One good pin must not conceal an additional missing local component.
        names = Counter(previous_name(p).rsplit("/",1)[-1] for p in pins)
        for ref in refs:
            if ref is None:
                return prior
            if file_locator(ref):
                name = ref.rsplit("/",1)[-1]
                names[name] -= 1
                if names[name]<0:
                    return prior
    return ("components" if parts else "registered"),sorted(pins)


def media_owners(rows,components):
    """Index explicit media names and abbreviated screenshot locators, never open them."""
    def basename(key):
        return normalized(previous_name(key).rsplit("/",1)[-1])
    names = defaultdict(set)
    prefixes = defaultdict(lambda:defaultdict(set))
    for row in rows:
        aid = row["artifact_id"].strip()
        locator = row.get("source_url_or_path","")
        refs = references(locator)
        # A local folder can name several screenshots inside one annotation.
        # These fragments can only flag competing references, never supply paths.
        if any(c in locator for c in "[](){}"):
            refs.extend(part.strip().replace("\\","/") for part in re.split(r"[\[\](){}+,;|]",locator)
                        if "://" not in part)
        for key in [row.get("local_path"),*refs,*(k for k,_ in components(row) or ())]:
            if not key:
                continue
            name = basename(key)
            if re.search(r"\.(?:png|jpe?g|tiff?|pdf)$",name):
                names[name].add(aid)
            short = re.fullmatch(r"(.{4,128}?)(?:…|[.]{3})[.]?(png|jpe?g|tiff?|pdf)",name)
            if short:
                prefixes[short[2]][short[1]].add(aid)
    lengths = {ext:sorted({len(p) for p in starts}) for ext,starts in prefixes.items()}

    def claims(key):
        name = basename(key)
        owners = set(names.get(name,()))
        ext = name.rpartition(".")[2]
        for length in lengths.get(ext,()):
            if length>len(name):
                break
            owners.update(prefixes[ext].get(name[:length],()))
        return owners
    return claims


def named_media(claims,inventory):
    """Keep only one path per record. None marks several competing paths."""
    named = {}
    for path in inventory:
        for aid in claims(path):
            if named.setdefault(aid,path)!=path:
                named[aid] = None
    return named


def media_conflicts(claims,named,aid,key):
    """A matching digest alone cannot override competing names in the same case."""
    reasons = []
    if named.get(aid,key)!=key:
        reasons.append("named_copy_present")
    if claims(key)-{aid}:
        reasons.append("selected_name_cited_elsewhere")
    return reasons


def digest_diagnostics(rows,hashes):
    """Distinguish a displaced copy from a pin pointing to another named document."""
    names = defaultdict(set)
    by_hash = defaultdict(set)
    for path,digest in hashes.items():
        names[normalized(previous_name(path).rsplit("/",1)[-1])].add(path)
        by_hash[digest].add(path)
    reports = {}
    for row in rows:
        digest = row.get("sha256","").strip().lower()
        if not digest:
            continue
        name = row.get("local_path","")
        if not name:
            refs = references(row.get("source_url_or_path",""))
            if len(refs)!=1 or not refs[0]:
                continue
            name = refs[0]
        paths = {name} if name in hashes else names.get(normalized(name.rsplit("/",1)[-1]),set())
        if paths and not paths & by_hash[digest]:
            reports[row["artifact_id"].strip()] = dict(
                reason="different_file_has_digest" if by_hash[digest] else "named_file_changed",
                named_files=sorted(paths),digest_files=sorted(by_hash[digest]))
    return reports


def duplicate_groups(hashes):
    groups = defaultdict(list)
    for path,digest in hashes.items():
        groups[digest].append(path)
    return {digest:sorted(paths) for digest,paths in groups.items() if len(paths)>1}


def indices(hashes,receipts):
    index = defaultdict(set)
    index["paths"] = aliases(hashes)
    for key,digest in hashes.items():
        index["sha256",digest].add(key)
        old = previous_name(key)
        if old!=key:
            index["migration_path",normalized(old)].add(key)
        for name in {old,key}:
            base = name.rsplit("/",1)[-1]
            index["basename",normalized(base)].add(key)
            stem = label(base.rsplit(".",1)[0])
            if stem:
                index["stem",stem].add(key)
    for item in receipts:
        index["receipt",item["artifact"]].add(item["file"])
        if label(item["locator"]):
            index["locator",label(item["locator"])].add(item["file"])
    return index


def evaluate(row,hashes,index,details):
    aid = row["artifact_id"].strip()
    digest = row.get("sha256","").strip().lower()
    valid = bool(re.fullmatch("[0-9a-f]{64}",digest))
    matches = index.get(("sha256",digest),set()) if valid else set()
    reasons = defaultdict(set)
    names = {row.get(k,"") for k in ("local_path","source_url_or_path")}
    local = [name for name in names if name.strip() and "://" not in name]
    named = set(local).intersection(hashes)
    resolution,locations = resolve(row,index["paths"],hashes)
    for key in locations:
        reasons[key].add("migration_path")
    receipts = index.get(("receipt",aid),set())
    for key in named:
        reasons[key].add("registered_path")
    for key in receipts:
        reasons[key].add("receipt")
    for name in local:
        path = normalized(name.replace("\\","/"))
        for reason,value in (("migration_path",path),("basename",path.rsplit("/",1)[-1])):
            for key in index.get((reason,value),()):
                reasons[key].add(reason)
    for field in ("source_title","archival_reference","locator"):
        value = label(row.get(field,""))
        if value:
            for key in index.get(("stem",value),()):
                reasons[key].add(field)
            if field!="source_title":
                for key in index.get(("locator",value),()):
                    reasons[key].add("receipt_locator")
    if resolution=="digest_review" and len(locations)==1:
        named.update(locations)
    conflicts = (named | receipts)-matches if valid else set()
    if digest and not valid:
        state = "invalid_digest"
    elif resolution=="digest_review" or conflicts:
        state = "conflict"
    elif resolution in {"partial","ambiguous"}:
        state = "ambiguous"
    elif matches:
        state = "exact" if named else "relocated" if local else "by_hash"
    else:
        state = "hints_only" if reasons else "unresolved"
    if not details:
        return state,None
    def candidate(key):
        return dict(file=key,sha256=hashes[key],hash_matches=key in matches if valid else None,
                    reasons=sorted(reasons.get(key,())))
    return state,dict(artifact_id=aid,reference_state=resolution,local_files=locations,state=state,registered_sha256=digest if valid else None,
                      multiple_hash_matches=len(matches)>1,multiple_hints=len(reasons.keys()-matches-conflicts)>1,
                      matches=[candidate(k) for k in sorted(matches)],
                      conflicts=[candidate(k) for k in sorted(conflicts)],
                      hints=[candidate(k) for k in sorted(reasons.keys()-matches-conflicts)])


def reference_kind(row):
    """Describe the register field without making a network or existence claim."""
    value = row.get("source_url_or_path","").strip()
    if row.get("local_path","").strip():
        return "registered_path"
    if re.match(r"(?i)^https?://",value):
        return "url"
    if re.match(r"(?i)^(?:[\w-]+[.])+(?:ru|рф|org|com|net|gov|edu|info|by|ua|kz)(?=\s|/|$)",value):
        return "domain_hint"
    if file_locator(value):
        return "path_hint"
    return "description" if value else "empty"


def inspect(r,app,offset=0,limit=0,investigate=False,artifact=None,cursor=0,registered=False,tree=None,document_offset=None,compare=None,candidate_limit=3,recover=False,origins=(),prints=(),archives=(),visuals=(),session=None,cache=None,scan_offset=None,focus=None,window=0,evidence_dirs=()):
    scan,existing,_ = app.load("register_sync",r.ROOT).discover(r,app)
    if not existing:
        raise ValueError("active workspace required")
    with closing(r.connect(r.DB)) as db:
        root = r.ROOT.lstat()
        with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
            if not os.path.samestat(root,r.ROOT.lstat()):
                raise ValueError("changed workspace")
            db.execute("begin")
            with redirect_stdout(io.StringIO()):
                _,retired = r.verify_snapshot(db,True)
            files = r.case_format["stored"](db)
            r.case_format["audit"](files,r.boundary)
            intake = app.load("intake",r.ROOT)
            records = list(r.boundary["register_records"]("artifacts",files["artifact-register.csv"]))
            repair = app.load("link_repair",r.ROOT)
            pins = list(records) if registered else []
            explicit = list(compare or [])+list(origins)+list(prints)
            for pair in visuals:
                explicit.extend((pair[:2],pair[2:]))
            def inventory():
                return intake.catalog_and_pins(r,app,pins,tree,explicit)
            baseline,selected = inventory()
            hashes = dict(baseline["documents"])
            catalog = dict(baseline,documents=hashes)
            if any(selected.get(k)!=d or k in retired for k,d in explicit):
                raise ValueError("unavailable or changed comparison file")
            for key,digest in db.execute("select v.path,v.digest from versions v join current c using(id) "
                                         "where v.kind='markdown'"):
                if key in retired:
                    hashes.pop(key,None)
                elif key in hashes and hashes[key]!=digest:
                    raise ValueError("inventory and verified store disagree")
            receipts = []
            if (r.ROOT/"evidence-v1").exists():
                saved = app.load("capture",r.ROOT).selected(None,r,app,app.load("dispatch",r.ROOT),
                    app.load("local_index",r.ROOT),allowed_trees=catalog["trees"])
                receipts = [item for item in saved if item["tree_current"]]
                hashes.update({item["file"]:item["sha256"] for item in receipts})
                baseline["documents"].update({item["file"]:item["sha256"] for item in receipts})
            receipt_names = {item["receipt"] for item in receipts}
            if tree:
                catalog["trees"] = {tree[0]:tree[1]}
            snapshots = {line:info for line,row in records
                         if (info:=r.case_format["source_snapshot"](row,selected if registered else hashes,retired))}
            records = [(line,r.case_format["artifact_source"](row)) for line,row in records]
            shared = repair.shared(records,sheet_match=app.load("migration_catalog",r.ROOT).match_sheet)
            suspects = {aid for group in shared if group["review_source"] for aid in group["artifact_ids"]}
            index = indices(hashes,receipts)
            diagnostics = digest_diagnostics([v for _,v in records],hashes)
            counts = dict.fromkeys(STATES,0)
            counts.update(artifacts=0,documents=len(hashes),redacted=catalog["redacted"],
                          foreign_cases=catalog["foreign_cases"])
            if registered:
                components = intake.components
                coverage = defaultdict(int)
                unresolved_kinds = defaultdict(int)
                file_review = {}
                counts.update(registered_bytes_verified=0,registered_missing=0,registered_changed=0,
                              snapshots_verified=0,snapshots_missing=0,snapshots_changed=0,snapshots_invalid=0,
                              component_sets=0,complete_component_sets=0,
                              components=0,components_verified=0,components_missing=0,components_conflicting=0,malformed_component_sets=0)
            rows = []
            queue = []
            holds = set()
            pending = list(r.review["scan_rows"](db)) if investigate else []
            held_files = {x["file"] for x in pending if x["status"] in ("pending","unclear","stale")}
            held_digests = {x["sha256"] for x in pending if x["file"] in held_files}
            categories = {}
            for line,row in records:
                state,item = evaluate(row,hashes,index,not investigate and offset<=counts["artifacts"]<offset+limit)
                diagnostic = diagnostics.get(row["artifact_id"].strip())
                if diagnostic:
                    if state=="relocated":
                        state = "conflict"
                    if item is not None:
                        item.update(digest_diagnostics=diagnostic,state=state)
                ok = False
                pin_issue = False
                local = row.get("local_path")
                snapshot = snapshots.get(line)
                if snapshot:
                    if registered:
                        counts["snapshots_"+snapshot["state"]] += 1
                    pin_issue = snapshot["state"]!="verified"
                    if item is not None:
                        item.update(source_snapshot=snapshot,reference_state="source_snapshot")
                if registered and local and row.get("sha256","").strip():
                    if local not in selected or local in retired:
                        counts["registered_missing"] += 1
                        pin_issue = True
                    elif selected[local] != row["sha256"].strip().lower():
                        counts["registered_changed"] += 1
                        pin_issue = True
                if (registered and local in selected and local not in retired
                        and re.fullmatch("[0-9a-f]{64}",row.get("sha256","").strip().lower())):
                    ok = selected[local]==row.get("sha256","").strip().lower()
                    counts["registered_bytes_verified"] += int(ok)
                    if not ok or state not in ("invalid_digest","conflict","ambiguous"):
                        state = "exact" if ok else "conflict"
                    if item is not None:
                        item["state"] = state
                        item["registered_bytes_verified"] = ok
                        field = item["matches" if ok else "conflicts"]
                        if not any(x["file"]==local for x in field):
                            field.append(dict(file=local,sha256=selected[local],hash_matches=ok,reasons=["registered_path"]))
                        item["multiple_hash_matches"] = len(item["matches"])>1
                parts = components(row) if registered else []
                if parts is None:
                    counts["malformed_component_sets"] += 1
                    pin_issue = True
                    if state not in ("invalid_digest","conflict"):
                        state = "ambiguous"
                    if item is not None:
                        item.update(state=state,component_error="review_component_list")
                    parts = []
                if parts:
                    verified = missing = 0
                    details = []
                    for key,digest in parts:
                        actual = selected.get(key) if key not in retired else None
                        verified += actual==digest
                        missing += actual is None
                        if item is not None:
                            details.append(dict(status="missing") if actual is None else
                                           dict(file=key,sha256=digest,status="matched" if actual==digest else "conflict"))
                    conflicts = len(parts)-verified-missing
                    counts["component_sets"] += 1
                    counts["complete_component_sets"] += verified==len(parts)
                    counts["components"] += len(parts)
                    counts["components_verified"] += verified
                    counts["components_missing"] += missing
                    counts["components_conflicting"] += conflicts
                    pin_issue |= bool(conflicts or missing)
                    if conflicts:
                        state = "conflict"
                    elif state not in ("invalid_digest","conflict") and (missing or state=="unresolved"):
                        state = "ambiguous"
                    if item is not None:
                        item.update(components=details,state=state)
                if registered:
                    complete = bool(parts) and verified==len(parts)
                    bound = None
                    if not pin_issue and (ok or complete):
                        bound,files_bound = binding(row,index["paths"],hashes,parts,selected)
                        if bound=="digest_review":
                            state = "conflict"
                        elif bound in {"registered","components"}:
                            # Never clear a conflicting capture receipt with an older register.
                            captured = index.get(("receipt",row["artifact_id"].strip()),())
                            if all(path in files_bound and hashes.get(path)==selected.get(path)
                                   for path in captured):
                                state = "exact"
                                if item is not None:
                                    item["conflicts"] = []
                        if item is not None:
                            item.update(state=state,binding=bound,bound_files=files_bound)
                    category = ("primary_and_components" if ok and complete else "primary_only" if ok else
                                "components_only" if complete else "no_complete_pins")
                    categories[row["artifact_id"].strip()] = category
                    coverage[category] += 1
                    kind = "source_snapshot" if snapshot else reference_kind(row)
                    aid = row["artifact_id"].strip()
                    if pin_issue or state in ("conflict","invalid_digest"):
                        status = "broken_pin_or_conflict"
                    elif bound in {"partial","ambiguous","missing"}:
                        status = "review_local_reference"
                    elif ok or complete:
                        status = "verified_bytes"
                    else:
                        # A testimony, research lead, URL or citation can be complete
                        # on its own. A declared local file is a different promise.
                        location = resolve(row,index["paths"],hashes)[0]
                        reference = (not (local or row.get("sha256","").strip() or parts)
                                     and location in ("external","review_locator"))
                        status = "reference_only" if reference else "review_local_reference"
                    file_review[aid] = status
                    if not ok and not complete:
                        unresolved_kinds[kind] += 1
                    if item is not None:
                        item.update(byte_coverage=category,reference_kind=kind,file_review=status)
                if investigate:
                    aid = row["artifact_id"].strip()
                    _,locations = resolve(row,index["paths"],hashes)
                    if compare and aid==artifact:
                        digest = row.get("sha256","").strip().lower()
                        if not re.fullmatch("[0-9a-f]{64}",digest):
                            raise ValueError("comparison requires a registered digest")
                        comparison_matches = [digest==d for _,d in compare]
                        if not all(comparison_matches):
                            state = "conflict"
                        elif state not in ("ambiguous","conflict","exact"):
                            state = "by_hash"
                        locations = [*locations,*(k for k,_ in compare)]
                        if any(d in held_digests for _,d in compare):
                            holds.add(aid)
                    if any(k in held_files or d in held_digests or selected.get(k) in held_digests for k,d in parts):
                        holds.add(aid)
                    paths = set(locations) | {row.get("local_path"),row.get("source_url_or_path")}
                    if (paths & held_files or row.get("sha256","").strip().lower() in held_digests
                            or any(hashes.get(k) in held_digests for k in paths)):
                        holds.add(aid)
                    queue.append((line,row,state))
                counts[state] += 1
                counts["artifacts"] += 1
                if item is not None:
                    rows.append(dict(item,line=line))
            if r.read(app.MARK,exact=True)!=app.manifest(r):
                raise ValueError("baseline changed")
            result = dict(schema=1,revision=r.revision(db),counts=counts,read_only=True,
                          network_authorized=False,kinship_verified=False,coverage_complete=False,
                          next_action="review_candidates")
            result.update(shared_digest_groups=len(shared),review_shared_sources=len(suspects))
            if registered:
                decisions=app.load("material_reading",r.ROOT).queue(db,r,app,files=files,scan=scan,
                                                                    retired=retired,known=hashes)
                result["claim_status"]=r.case_format["claim_status"](files,r.boundary)
                result["reading_states"]=dict(Counter(v["status"] for v in decisions))
                counts["unmatched_locators"]=counts["unresolved"]
                counts["unresolved"]=sum(s in ("review_local_reference","broken_pin_or_conflict")
                                         for s in file_review.values())
                result.update(byte_coverage=dict(coverage),without_complete_pins_by_reference=dict(unresolved_kinds),
                              file_review=dict(Counter(file_review.values())))
            semantics = {}
            if registered and rows:
                semantics = app.load("link_origins",r.ROOT).semantics(
                    [row for _,row in records],{entry["artifact_id"] for entry in rows},
                    media=app.load("link_media",r.ROOT),bio=app.load("biography",r.ROOT))
                for entry in rows:
                    entry["interpretation"] = semantics[entry["artifact_id"]]
            if investigate:
                if recover:
                    media = app.load("link_media",r.ROOT)
                    cache = cache or app.load("link_session",r.ROOT).Cache()
                    result["recovery"] = app.load("link_origins",r.ROOT).recover(
                        r,app,queue,hashes,selected,dict(origins),categories,holds,retired,offset,limit,artifact,held_files,held_digests,cache)
                    recovery = result["recovery"]
                    allowed = list(explicit)
                    for _,row in records:
                        allowed.append((row.get("local_path"),row.get("sha256","").strip().lower()))
                        allowed.extend(components(row) or ())
                    verified = {k:d for k,d in allowed if k not in retired and selected.get(k)==d}
                    printed,ocr_report = media.print_index(r,app,prints)
                    media.enrich(recovery,queue,{**hashes,**verified},printed,db,r,app,held_files,held_digests)
                    if archives or origins:
                        recovery["sources_checked"] = app.load("link_archive",r.ROOT).evidence(
                            r,app,recovery["items"],queue,archives,dict(origins),cache)
                    if scan_offset is not None:
                        discovery = app.load("link_discovery",r.ROOT)
                        report,pairs,copies = discovery.select(r,app,media,{**hashes,**verified},cache,scan_offset,focus,window)
                        recovery["visual_scan"] = report
                        recovery["byte_duplicates"] = copies
                        visuals = pairs
                    if visuals:
                        recovery["visual_comparisons"] = media.visual(r,app,visuals,cache)
                    recovery["ocr"] = ocr_report
                    media.review_links(recovery,queue,{**hashes,**verified},dict(origins),r,app,db)
                    context = app.load("biography",r.ROOT).from_files(r,files)
                    for entry in recovery["items"]:
                        entry["register_people"] = context.describe(entry["artifact_id"],r)
                        entry["file_review"] = file_review[entry["artifact_id"]]
                        entry["shared_source_review"] = entry["artifact_id"] in suspects
                        if entry["shared_source_review"] and entry.get("restore_preview"):
                            entry["restore_preview"].append("--unassigned")
                        if entry["shared_source_review"] and not entry["scan_review"] and not entry["digest_conflict"]:
                            entry["decision"] = "review_shared_source_digest"
                    origins_api = app.load("link_origins",r.ROOT)
                    chosen = origins_api.evidence_files(r,app,evidence_dirs,retired)
                    app.load("link_archive",r.ROOT).enrich_versions(
                        r,app,db,recovery["items"],{row["artifact_id"].strip():row for _,row in records})
                    missing = {i["artifact_id"] for i in recovery["items"]}-semantics.keys()
                    if missing:
                        semantics.update(origins_api.semantics([row for _,row in records],missing,
                            media=media,bio=app.load("biography",r.ROOT)))
                    origins_api.associate(recovery,records,hashes,selected,{**dict(origins),**chosen},r,app,semantics)
                    recovery["page_counts"] = dict(Counter(e["decision"] for e in recovery["items"]))
                    if prints:
                        result.update(read_only=False,ocr_cache_only=True)
                else:
                    result["review"] = app.load("link_review",r.ROOT).review(
                        r,app,catalog,files,queue,holds,offset,limit,artifact,cursor,document_offset,compare,candidate_limit)
                if registered and not recover:
                    for entry in result["review"]["items"]:
                        entry["byte_coverage"] = categories[entry["artifact_id"]]
                        entry["file_review"] = file_review[entry["artifact_id"]]
                if compare:
                    checks = []
                    for (key,digest),matched in zip(compare,comparison_matches):
                        check = dict(hash_matches=matched,identity_verified=False)
                        if limit:
                            check.update(artifact_id=artifact,file=key,sha256=digest)
                        checks.append(check)
                    if len(checks)==1:
                        result["comparison"] = checks[0]
                    else:
                        result["comparisons"] = checks
                        result["mixed_digest_matches"] = any(comparison_matches) and not all(comparison_matches)
                result["next_action"] = "review_local_candidates"
                with redirect_stdout(io.StringIO()):
                    r.verify_snapshot(db,True)
                if recover and chosen!=origins_api.evidence_files(r,app,evidence_dirs,retired):
                    raise ValueError("selected evidence changed during review")
                latest,final_pins = inventory()
                latest_names = set()
                app.load("local_first",r.ROOT).include_captures(r,app,latest,receipts=latest_names)
                if latest!=baseline or receipt_names!=latest_names:
                    raise ValueError("inventory changed during review")
            elif limit:
                end = offset+limit
                result.update(rows=rows,next_offset=end if end<counts["artifacts"] else None)
            if limit:
                page = result.get("recovery",result.get("review",{})).get("items",rows)
                result["shared_digests"] = repair.public_groups(r,shared,{x["artifact_id"] for x in page})
            if not investigate:
                final_pins = intake.registered(r,app,pins,tree,explicit) if pins or tree or explicit else {}
            if selected!=final_pins:
                raise ValueError("registered material changed during review")
            if session:
                session.bind(inventory,baseline,selected,retired,pending,printed,queue,media,receipt_names)
            return result


def summary(r,app):
    return inspect(r,app)["counts"]


def main(args,r,app,recheck):
    parser = argparse.ArgumentParser(prog="project relink",allow_abbrev=False)
    parser.add_argument("--json",required=True,action="store_true")
    parser.add_argument("--brief",action="store_true")
    parser.add_argument("--investigate",action="store_true")
    parser.add_argument("--recover",action="store_true")
    parser.add_argument("--visual-scan",action="store_true",help="find visual candidates in the active case")
    parser.add_argument("--visual-offset",type=int)
    parser.add_argument("--visual-window",type=int)
    parser.add_argument("--visual-focus",metavar="SHA256")
    parser.add_argument("--save-cache",metavar="NEW")
    parser.add_argument("--reuse-cache",nargs=2,metavar=("CACHE","SHA256"))
    parser.add_argument("--session",action="store_true",help="review a verified recovery page over JSONL")
    parser.add_argument("--reuse-origins",nargs=2,metavar=("REPORT","SHA256"))
    parser.add_argument("--print-image",action="append",default=[],nargs=2,metavar=("PATH","SHA256"))
    parser.add_argument("--evidence-group",nargs=2,metavar=("GROUP","DIR"),action="append",default=[],
                        help="include direct documents of one explicitly authorized separate case")
    parser.add_argument("--evidence-dir",action="append",default=[],help="review direct files in an explicitly authorized folder")
    parser.add_argument("--origin",action="append",default=[],nargs=2,metavar=("PATH","SHA256"))
    parser.add_argument("--archive",action="append",default=[],nargs=2,metavar=("ZIP_OR_SNAPSHOT","SHA256"))
    parser.add_argument("--visual",action="append",default=[],nargs=4,metavar=("FIRST","SHA256","SECOND","SHA256"))
    parser.add_argument("--registered",action="store_true")
    parser.add_argument("--compare",action="append",nargs=2,metavar=("PATH","SHA256"))
    parser.add_argument("--tree",nargs=2,metavar=("PATH","SHA256"))
    parser.add_argument("--document-offset",type=int)
    parser.add_argument("--artifact")
    parser.add_argument("--candidate-limit",type=int)
    parser.add_argument("--candidate-offset",type=int,default=0)
    parser.add_argument("--limit",type=int,default=20)
    parser.add_argument("--offset",type=int,default=0)
    a = parser.parse_args(args)
    dirs = [(None,k) for k in a.evidence_dir]+[tuple(x) for x in a.evidence_group]
    if dirs and (not a.recover or a.session or len(dirs)!=len({k for _,k in dirs})):
        parser.error("select unique evidence directories for standalone recovery")
    if a.visual_scan and (not a.recover or a.visual):
        parser.error("use --visual-scan with --recover and without --visual")
    if a.visual_window is not None and (not a.visual_scan or a.visual_window<0):
        parser.error("use --visual-window with --visual-scan")
    if a.visual_focus is not None and (not a.visual_scan or not re.fullmatch("[a-f0-9]{64}",a.visual_focus)):
        parser.error("use --visual-focus SHA256 with --visual-scan")
    if a.visual_offset is not None and (not a.visual_scan or a.visual_offset<0):
        parser.error("use --visual-offset with --visual-scan")
    if (a.save_cache is not None or a.reuse_cache) and (not a.recover or a.session):
        parser.error("use persistent caches only with standalone --recover")
    if a.save_cache is not None:
        app.load("link_session",r.ROOT).cache_path(r,app,a.save_cache,new=True)
    if a.session and (not a.recover or a.brief):
        parser.error("use --session with --recover, without --brief")
    if a.recover:
        if (a.compare or a.tree or a.document_offset is not None
                or a.candidate_limit is not None or a.candidate_offset):
            parser.error("use --recover separately from candidate and comparison options")
        a.registered = a.investigate = True
    workspace = r.workspace_id() if a.recover else None
    if a.archive and (not a.recover or len(a.archive)>16 or len({d for _,d in a.archive})!=len(a.archive)):
        parser.error("use --recover with up to 16 distinct approved ZIPs or closed Kit snapshots")
    if a.visual and (not a.recover or len(a.visual)>8 or any(
            left==right or not all(k.lower().endswith((".jpg",".jpeg",".png")) and re.fullmatch("[a-f0-9]{64}",d)
            for k,d in ((left,h),(right,g))) for left,h,right,g in a.visual)):
        parser.error("use --recover with up to eight pinned PNG or JPEG pairs")
    if a.reuse_origins:
        if not a.recover or a.origin:
            parser.error("reuse a reviewed selection only with --recover and without --origin")
        a.origin,expected = app.load("link_origins",r.ROOT).reuse(r,*a.reuse_origins)
        if workspace!=expected:
            raise ValueError("workspace changed before recovery")
    if a.print_image and (not a.recover or len(a.print_image)>8 or len(dict(a.print_image))!=len(a.print_image)
            or any(not k.lower().endswith((".jpg",".jpeg",".png")) or not re.fullmatch("[a-f0-9]{64}",d)
                   for k,d in a.print_image)):
        parser.error("use --recover with up to eight distinct reviewed print images")
    if a.origin and (not a.recover or len(a.origin)>64 or len(dict(a.origin))!=len(a.origin)
                     or any(not k or not re.fullmatch("[a-f0-9]{64}",d) or k.lower().endswith(".ged") for k,d in a.origin)):
        parser.error("use --recover with up to 64 distinct pinned documents")
    if not 1<=a.limit<=100 or a.offset<0:
        raise ValueError("invalid relink page")
    recheck()
    if a.candidate_limit is not None and (not a.investigate or a.brief or not 1<=a.candidate_limit<=128):
        parser.error("use --candidate-limit 1..128 with detailed investigation")
    if a.candidate_offset and (a.candidate_offset<0 or not a.artifact or a.brief):
        parser.error("use a nonnegative candidate offset with one detailed artifact")
    if a.artifact is not None and (not a.investigate or not a.artifact.strip() or a.offset):
        parser.error("select an artifact with --investigate and no offset")
    if a.compare and not a.artifact:
        parser.error("--compare requires --artifact and --investigate")
    if a.compare and (len(a.compare)>2 or len({k for k,_ in a.compare})!=len(a.compare)):
        parser.error("compare at most two distinct files")
    if a.tree and not a.investigate:
        parser.error("--tree requires --investigate")
    if a.document_offset is not None and (a.brief or not a.investigate or a.document_offset<0):
        parser.error("document pages require detailed investigation")
    pages = app.load("link_session",r.ROOT) if a.recover else None
    session = pages.Session(r,app,a,recheck) if a.session else None
    cache = session.cache if session else (pages.Cache() if pages else None)
    if a.save_cache or a.reuse_cache:
        cache.start(r,app,a.reuse_cache)
    def examine():
        return inspect(r,app,a.offset,0 if a.brief and not a.recover else a.limit,a.investigate,
                       a.artifact,a.candidate_offset,a.registered,a.tree,a.document_offset,a.compare,
                       a.candidate_limit or 3,a.recover,a.origin,a.print_image,a.archive,a.visual,session,cache,(a.visual_offset or 0) if a.visual_scan else None,a.visual_focus,a.visual_window or 0,dirs)
    if session:
        return session.run(examine,workspace)
    result = examine()
    recheck()
    if a.recover and not workspace==result["recovery"]["workspace"]==r.workspace_id():
        raise ValueError("workspace changed during recovery")
    if a.save_cache or a.reuse_cache:
        result["recovery"]["derived_cache"] = cache.finish(r,app,a.save_cache)
        if a.save_cache:
            result.update(read_only=False,ocr_cache_only=False)
    if a.recover and a.brief:
        result = pages.brief(result)
    print(r.search_json(result,sort_keys=True))
