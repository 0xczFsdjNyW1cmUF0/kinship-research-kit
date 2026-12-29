"""Migrate register sets without merging cases, guessing missing data or copying scripts."""
from collections import Counter
from contextlib import closing, redirect_stdout
import csv
from datetime import datetime
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile


RECEIPT = "register-groups.json"
RESERVE = 5 * 1024**3
MAX_GROUP = 128 * 1024**2


def require(ok, message="register migration changed, review a fresh plan"):
    if not ok:
        raise ValueError(message)


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def read_group(r, directory, names):
    remaining = MAX_GROUP
    files = {}
    for name in sorted(names):
        require(name in r.case_format["TABLES"])
        key = (Path(directory) / name).as_posix()
        raw = r.read(key, exact=True, limit=remaining)
        remaining -= len(raw)
        files[name] = raw
    return files


LOG = "search-log.csv"
DATED = ("search_id","date","query","result_status","artifact_ids","notes")
RESULTS = ("query","returned_count","urls","assessment")
DOWNLOAD = ("timestamp","lang","url","file")
ACTION = ("timestamp","action_id","action","operator","lang","url","query","method")
ARCHIVED = re.compile(r"(?:^|[_. -])(?:backups?|before)(?:$|[_. -])",re.I)


def dated_value(value):
    """Recognize ISO dates and partial calendar dates without filling missing fields."""
    if not re.fullmatch(r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2}(?:[T ][0-9:.+Z-]+)?)?)?",value):
        return False
    try:
        datetime.fromisoformat(value + {4:"-01-01",7:"-01"}.get(len(value),""))
    except ValueError:
        return False
    return True


def convert_search(r, raw):
    """Project recognized records only. Never infer people, outcomes or search coverage."""
    try:
        source = raw.decode("utf-8-sig")
        stream = io.StringIO(source,newline="")
    except UnicodeError:
        return None
    canonical = tuple(r.boundary["FIELDS"]["log"].split())
    layouts = {DATED:"dated", RESULTS:"results", DOWNLOAD:"download", ACTION:"action", canonical:"standard"}
    columns = list(dict.fromkeys((*canonical,*DATED,*RESULTS,*DOWNLOAD,*ACTION,"legacy_format","legacy_line")))
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output,fieldnames=columns)
    writer.writeheader()
    reader = csv.reader(stream,strict=True)
    layout = None
    counts, unparsed = Counter(), []
    remaining = MAX_GROUP
    while True:
        start = stream.tell()
        try:
            row = next(reader)
            text = source[start:stream.tell()]
            r.boundary["check_quotes"](text)
        except StopIteration:
            break
        except (csv.Error, ValueError):
            text = source[start:stream.tell()]
            row = None
        if row == []:
            continue
        if row and tuple(row) in layouts:
            layout = tuple(row)
            continue
        fields = layout
        # Headerless actions and downloads are activity, not evidence of a search result.
        activity = None
        if row and len(row) in (4,8) and dated_value(row[0]) and re.fullmatch(r"\d{4}-\d\d-\d\d(?:[T ][0-9:.+Z-]+)?",row[0]):
            offset = 1 if len(row)==4 else 4
            if (re.fullmatch(r"[a-zA-Z]{2,3}(?:[-_][a-zA-Z]+)*",row[offset])
                    and re.fullmatch(r"https?://[^\s]+",row[offset+1],re.I)):
                if len(row)==4:
                    activity = DOWNLOAD
                elif all(x.strip() for x in row[1:4]) and re.fullmatch("[A-Z]+",row[7]):
                    activity = ACTION
        if activity:
            fields = activity
            layout = None
        if (not row or not fields or len(row)!=len(fields) or "\0" in text
                or fields==DATED and not dated_value(row[1])
                or fields==canonical and not (dated_value(row[1]) or re.fullmatch("[0-9]+",row[1]))
                or fields==RESULTS and not re.fullmatch("[0-9]+",row[1])
                or fields in (DOWNLOAD,ACTION) and not activity):
            # After a schema break, require a new known header or a self-describing activity.
            layout = None
            unknown = encode(dict(line=reader.line_num,raw=text))+b"\n"
            remaining -= len(unknown)
            require(remaining>=0,"legacy review file too large")
            unparsed.append(unknown)
            continue
        item = dict(zip(fields,row))
        if fields==DATED:
            item["timestamp"] = item["date"]
        if fields in (DATED,RESULTS):
            item["research_goal"] = item["query"]
        item.setdefault("search_id","legacy-%d" % reader.line_num)
        writer.writerow(dict(item,legacy_format=layouts[fields],legacy_line=reader.line_num))
        require(output.tell()<=MAX_GROUP,"converted log too large")
        counts[layouts[fields]] += 1
    if not counts and layout is None and not unparsed:
        return None
    converted = output.getvalue().encode()
    require(len(converted)<=MAX_GROUP,"converted log too large")
    report = dict(converted=sum(counts.values()),formats=dict(counts),unparsed=len(unparsed),
                  coverage_complete=False,importable=False)
    return report,converted,b"".join(unparsed)


def baseline_for(group, entries):
    """Stop at the nearest case boundary, including missing or ambiguous layouts."""
    path = Path(group["directory"])
    for ancestor in path.parents:
        candidates = [e for e in entries if Path(e["directory"]) in (ancestor,ancestor/"registers")
                      and e is not group]
        if ancestor.name.casefold()=="coordination" and path==ancestor/"before":
            candidates += [e for e in entries if Path(e["directory"]) in
                           (ancestor/"stage",ancestor/"stage/registers")]
        if candidates:
            return candidates[0] if len(candidates)==1 and candidates[0]["mode"]=="case" else None
        child = path.relative_to(ancestor).parts[0]
        if ARCHIVED.search(child) or child.casefold()=="coordination":
            if not ARCHIVED.search(ancestor.name) and ancestor.name.casefold()!="coordination":
                return None
    return None


def checked_files(r, group):
    files = read_group(r, group["directory"], group["files"])
    require({k:r.sha(v) for k,v in files.items()}==group["files"])
    return files


def read_journal(r,group):
    journal = group.get("request_journal")
    if journal is None:
        return None
    fmt = r.case_format
    key = (fmt["group_root"](group["directory"])/fmt["REQUESTS"]).as_posix()
    raw = r.read(key,exact=True,limit=journal["bytes"])
    require(len(raw)==journal["bytes"] and r.sha(raw)==journal["sha256"])
    return raw


def historical_rows(r, files, group, baseline):
    previous = checked_files(r,baseline) if baseline else {}
    unique = {}
    seen = shared = 0
    remaining = MAX_GROUP
    for name,raw in files.items():
        if name in group["invalid"]:
            continue
        kind = r.case_format["TABLES"][name]
        records = r.boundary["register_records"]
        current = {r.sha(encode(row)) for _,row in records(kind,previous[name])} if name in previous else set()
        for line,row in records(kind,raw):
            seen += 1
            if not baseline:
                continue
            digest = r.sha(encode(row))
            if digest in current:
                shared += 1
                continue
            if (name,digest) not in unique:
                item = dict(file=name,lines=[],row=row)
                remaining -= len(encode(item))+1
                unique[name,digest] = item
            remaining -= len(str(line))+1
            require(remaining>=0,"historical review file too large")
            unique[name,digest]["lines"].append(line)
    # Correspondence is preserved separately and never diffed into review excerpts.
    # Do not call a group empty or redundant when the journal remains unexamined.
    partial = "request_journal" in group or any(
        files[name].removeprefix(b"\xef\xbb\xbf").strip() for name in group["invalid"])
    classification = ("partial" if partial else "empty" if not seen else
                      "uncompared" if not baseline else "unique" if unique else "predecessor")
    report = dict(classification=classification,baseline=baseline["directory"] if baseline else None,
                  rows=seen,matched=shared if baseline else None,unique=len(unique) if baseline else None,
                  coverage_complete=False)
    return report,b"".join(encode(item)+b"\n" for item in unique.values())


def derive(r, group, entries, files, journal):
    details,outputs = {},{}
    if LOG in group["invalid"]:
        result = convert_search(r,files[LOG])
        if result:
            conversion,converted,unparsed = result
            details["search_conversion"] = conversion
            if unparsed:
                outputs["search-log.unparsed.jsonl"] = unparsed
            candidate = {**files,LOG:converted}
            if journal is not None:
                candidate[r.case_format["REQUESTS"]] = journal
            try:
                if "action" in conversion["formats"] or not conversion["converted"] and unparsed:
                    raise ValueError("activity history or unparsed rows only")
                conversion["rows"] = r.case_format["audit"](candidate,r.boundary)
            except ValueError:
                if conversion["converted"] or not unparsed:
                    outputs["search-log.converted.csv"] = converted
            else:
                conversion["importable"] = True
                outputs.update({"converted/"+name:data for name,data in candidate.items()})
    if group["missing"] and any(ARCHIVED.search(p) for p in Path(group["directory"]).parts):
        baseline = baseline_for(group,entries)
        if "historical" in group and group["historical"]["baseline"] is None:
            # Excluded folders are boundaries during discovery, never inputs during staging.
            baseline = None
        details["historical"],unique = historical_rows(r,files,group,baseline)
        if unique:
            outputs["historical-unique.jsonl"] = unique
    if outputs:
        details["derived"] = {name:r.sha(data) for name,data in outputs.items()}
    return details,outputs


def check_lineage(active, old):
    """A complete case copy must share the nonempty people, relationships and claims."""
    keys = ("person-register.csv","relationship-register.csv","claims-register.csv")
    require(all(active["rows"][k] and active["files"][k]==old["files"][k] for k in keys),
            "person, relationship or claim lineage differs")


def peer_group(r,app,scan,groups,key,*,tree):
    """Select one file under a unique, ordinary case. Never extend the working inventory."""
    path = Path(key)
    require(key in scan["files"] and "registers" in groups)
    move = app.load("onboard_move",r.ROOT)
    index = app.load("local_index",r.ROOT)
    allowed = app.load("intake",r.ROOT).document_filter(r,app,index,move)
    require(allowed(key,tree=tree) and not any(
        r.boundary["RECOVERY_BUNDLE"].fullmatch(p) for p in path.parts))
    r.events["text"](key,r.UNSAFE_CARD)
    other = r.case_format["other_roots"]
    parents = set(path.parents)
    boundaries = other(scan["files"],trees=False).intersection(parents)
    require(len(boundaries)==1)
    root, = boundaries
    require(root.parts and not any(p.casefold() in move.RESERVED | index.SKIP for p in root.parts))
    if tree:
        require(path.suffix.casefold()==".ged" and path.parent.name=="gedcom-working"
                and root==path.parent.parent)
    else:
        require(path.suffix.casefold() in {".jpg",".jpeg",".tif",".tiff",".png",".pdf"}
                and not any(p.casefold() in index.SKIP for p in path.parts))
    selected = [k for k in groups if move.root_of(k)==root]
    require(len(selected)==1)
    directory, = selected
    # Another case, noncanonical registers and collection markers still block
    # the exception, even at the same root or inside either registers folder.
    remaining = scan["files"]-{(Path(directory)/name).as_posix() for name in groups[directory]}
    markers = other(remaining,trees=False)
    roots = other(remaining)
    require(markers.isdisjoint(parents) and roots.isdisjoint({Path(directory),Path("registers")}-{root}))
    # Sibling trees in this exact case cannot authorize access to any other file.
    require(roots.isdisjoint(root.parents if tree else parents-{root}))
    return directory


def matching_case(r,app,db,scan,groups,key,*,tree):
    """Bind the selected source to two audited register sets and their exact versions."""
    directory = peer_group(r,app,scan,groups,key,tree=tree)
    def checked(folder):
        body = read_group(r,folder,groups[folder])
        rows = r.case_format["audit"](body,r.boundary)
        files = {name:r.sha(raw) for name,raw in body.items()}
        sources = {row["artifact_id"].strip():row for _,row in
                   r.boundary["register_records"]("artifacts",body["artifact-register.csv"])}
        return dict(rows=rows,files=files),sources
    active,sources = checked("registers")
    current = {name:head[1] for name in r.case_format["TABLES"] if (head:=r.head(db,"registers/"+name))}
    require(active["files"]==current and sources and all(row["source_title"].strip() for row in sources.values()))
    old,previous = checked(directory)
    check_lineage(active,old)
    require(sources.keys()==previous.keys() and all(
        row["source_title"]==previous[aid]["source_title"] for aid,row in sources.items()))
    return (directory,active["files"],old["files"]),previous


def historical(r, app, scan, entries, directory):
    groups = {g["directory"]:g for g in entries if g["mode"]=="case"}
    require(directory in groups and directory!="registers" and "registers" in groups,
            "select a separate complete historical case")
    active, old = groups["registers"], groups[directory]
    check_lineage(active,old)
    move = app.load("onboard_move",r.ROOT)
    index = app.load("local_index",r.ROOT)
    allowed = app.load("intake",r.ROOT).document_filter(r,app,index,move)
    root = move.root_of(directory)
    other = r.case_format["other_roots"](scan["files"],directory)
    blocked = r.case_format["protected_roots"](scan["files"])
    folder = Path(directory)
    require(root.parts and root not in other and blocked.isdisjoint((folder,*folder.parents)) and not any(
        p.startswith(".") or p.casefold() in move.RESERVED | index.SKIP | {"before"} for p in root.parts),
        "ambiguous or protected historical root")

    def records(group):
        name = "artifact-register.csv"
        raw = read_group(r,group["directory"],[name])[name]
        require(r.sha(raw)==group["files"][name])
        return list(r.boundary["register_records"]("artifacts",raw))

    current = records(active)
    previous = {row["artifact_id"].strip():row for _,row in records(old)}
    rows = {row["artifact_id"].strip():row for _,row in current if row["source_title"].strip()
            and previous.get(row["artifact_id"].strip(),{}).get("source_title")==row["source_title"]}
    require(rows,"no common source identity")
    shared = {aid for group in app.load("link_repair",r.ROOT).shared(
              current,sheet_match=app.load("migration_catalog",r.ROOT).match_sheet)
              if group["review_source"] for aid in group["artifact_ids"]}
    links = app.load("relink",r.ROOT)
    module = app.load("link_sources",r.ROOT)
    names = {}
    screens = []
    for aid,row in rows.items():
        screens.extend(module.fragment_query(row)["screens"])
        for item in (row,previous[aid]):
            for ref in [item.get("local_path",""),*links.references(item.get("source_url_or_path",""))]:
                if ref:
                    names.setdefault(links.normalized(Path(ref).name),set()).add(aid)
    def priority(path):
        name = path.name.casefold()
        if links.normalized(name) in names or any(name.startswith(a) and name.endswith("."+b) for a,b in screens):
            return 0
        return 1 if path.suffix.casefold() in {".jsonl",".html",".htm"} else 2

    unsafe_names = 0
    candidates = []
    for key in scan["files"]:
        path = Path(key)
        if not path.is_relative_to(root) or not allowed(key):
            continue
        if any(parent in other and parent.is_relative_to(root) for parent in path.parents):
            continue
        try:
            r.events["text"](key,r.UNSAFE_CARD)
        except ValueError:
            unsafe_names += 1
            continue
        candidates.append((priority(path),key))
    sizes = {}
    for _,key in candidates:
        info = (r.ROOT/key).lstat()
        if not r.boundary["windows"]:
            try:
                r.boundary["restricted"](info)
            except ValueError:
                continue
        sizes[key] = info.st_size
    # Hash all eligible files independently of text extraction and hit limits.
    hashes = r.verified_digests([k for k,n in sizes.items() if 0<n<=MAX_GROUP],limit=MAX_GROUP)
    def inputs():
        for rank,key in sorted(candidates):
            if key not in hashes or rank>=2:
                continue
            ext = Path(key).suffix.casefold()
            if ext in {".png",".jpg",".jpeg"}:
                yield key,None
            elif ext in {".jsonl",".html",".htm"}:
                raw = r.read(key,exact=True,limit=sizes[key])
                require(r.sha(raw)==hashes[key])
                yield key,raw
    hits,stats = module.fragments(list(rows.values()),inputs(),app.load("onboard_text",r.ROOT),r.UNSAFE_CARD)
    diagnostics = links.digest_diagnostics(list(rows.values()),hashes)
    claims = links.media_owners([*(row for _,row in current),*previous.values()],
                                app.load("intake",r.ROOT).components)
    named = links.named_media(claims,hashes)
    matched = {}
    def add(key,aid,basis):
        row = rows[aid]
        pin = row.get("sha256","").strip().lower()
        prior = previous[aid].get("sha256","").strip().lower()
        digest = hashes[key]
        conflict = aid in shared or aid in diagnostics or any(v and v!=digest for v in (prior,pin))
        if digest in (pin,prior) and links.media_conflicts(claims,named,aid,key):
            conflict = True
        state = "review_conflict" if conflict else "digest_match" if pin==digest else "review_candidate"
        matched.setdefault(key,{})[aid] = dict(basis=basis,state=state)
    pins, prior_pins = {}, {}
    for aid,row in rows.items():
        prior_pins.setdefault(previous[aid].get("sha256","").strip().lower(),[]).append(aid)
        pins.setdefault(row.get("sha256","").strip().lower(),[]).append(aid)
        for hit in hits.get(aid,[]):
            if hit["basis"] not in {"query_terms","post_mention"}:
                add(hit["file"],aid,hit["basis"])
    for key,digest in hashes.items():
        for aid in names.get(links.normalized(Path(key).name),()):
            add(key,aid,"filename")
        for aid in prior_pins.get(digest,()):
            add(key,aid,"historical_sha256")
        for aid in pins.get(digest,()):
            add(key,aid,"sha256")
    materials = [dict(path=k,bytes=sizes[k],sha256=hashes[k],matches=matched[k]) for k in sorted(matched)]
    return dict(directory=directory,common_sources=len(rows),materials=materials,
                unique_files=len({m["sha256"] for m in materials}),
                checked=len(hashes),unsafe_names=unsafe_names,unsafe_files=len(candidates)-len(sizes),
                outside_budget=len(sizes)-len(hashes),scan=stats,
                coverage_complete=False,register_modified=False)


def inspect(r, app, target, recheck, include, recover_from=None, *, include_archives=False):
    recheck()
    sync = app.load("register_sync", r.ROOT)
    scan, existing, groups = sync.discover(r, app, include=include, include_archives=include_archives)
    require(groups, "no eligible register groups")
    fmt = r.case_format
    compat = app.load("skill_changes", r.ROOT)
    skill = compat.inspect(None, r, app)
    require(compat.allows_local(skill), "check skill compatibility")
    instructions = app.load("agent_link", r.ROOT).inspect_instructions(r, app)
    require(not instructions["conflict"], "review local instructions")
    source = app.load("onboard", r.ROOT).source_id(r)
    revision = None
    active = None
    if existing:
        with closing(r.connect(r.DB)) as db:
            db.execute("begin")
            with redirect_stdout(io.StringIO()):
                r.verify_snapshot(db, True)
            revision = r.revision(db)
            active = r.case_format["stored"](db)
            if r.extended_format(db) and fmt["REQUIRED"].issubset(active):
                _, pending, _ = app.load("search_once", r.ROOT).project(db, r, active)
                require(not pending, "reconcile active search exports first")
    entries = []
    total = 0
    for ordinal, (directory, names) in enumerate(sorted(groups.items()), 1):
        files = read_group(r, directory, names)
        key = fmt["request_path"](scan["files"],directory)
        journal = None
        if key:
            data = r.read(key,exact=True,limit=MAX_GROUP-sum(map(len,files.values())))
            files[fmt["REQUESTS"]] = data
            journal = dict(sha256=r.sha(data),bytes=len(data))
        invalid, counts = [], {}
        for name,raw in files.items():
            total += len(raw)
            try:
                counts[name] = sum(1 for _ in r.boundary["register_records"](fmt["EXCHANGE"][name], raw))
            except ValueError:
                invalid.append(name)
        missing = sorted(fmt["REQUIRED"].difference(files))
        valid = None
        if not invalid and not missing:
            try:
                fmt["audit"](files, r.boundary)
                valid = True
            except ValueError:
                valid = False
        mode = ("nonstandard" if invalid else "incomplete" if missing else
                "invalid_references" if valid is False else "case" if any(counts.values()) else "template")
        current = existing and directory == "registers"
        if current:
            require(files == {k:v for k,v in active.items() if k in fmt["EXCHANGE"]},
                    "active registers differ from the store")
        # A separate pin keeps private rows out of historical comparisons.
        files.pop(fmt["REQUESTS"],None)
        # No user-controlled output directory names. Even identical sets stay separate.
        folder = "group-%04d" % ordinal
        entries.append(dict(directory=directory, destination=folder, active=current, mode=mode,
                            missing=missing, invalid=invalid, rows=counts, references_valid=valid,
                            files={name:r.sha(raw) for name,raw in files.items()}))
        if journal:
            entries[-1]["request_journal"] = journal
        if valid:
            _,summary = fmt["relationships"](files[fmt["RELATIONS"]],r.boundary)
            if summary["corrected"] or summary["agent_tasks"]:
                entries[-1]["relationships"] = summary
        del files
    boundaries = entries + [dict(directory=key,mode="excluded") for key in scan["held_groups"]]
    for group in entries:
        if not group["references_valid"]:
            details,outputs = derive(r,group,boundaries,checked_files(r,group),read_journal(r,group))
            group.update(details)
            total += sum(map(len,outputs.values()))
            del outputs
    recheck()
    result = dict(schema=1, source=source, source_revision=revision, bytes=total, groups=entries,
                  skill_sha256=r.sha(encode(skill)), policy_sha256=instructions["review_sha256"],
                  target_sha256=r.sha(str(target).encode()), counts=dict(Counter(x["mode"] for x in entries)),
                  scope="registers_only", excluded_groups=scan["excluded_groups"],
                  explicitly_included=scan["included_archives"], history_transferred=False, materials_transferred=False,
                  kinship_verified=False, network_authorized=False)
    if recover_from is not None:
        history = historical(r,app,scan,entries,recover_from)
        result.update(historical_recovery=history,scope="registers_and_isolated_candidates",
                      materials_planned=history["unique_files"])
        result["bytes"] += sum(row["bytes"] for row in recovery_files(result).values())
    return result


def recovery_files(plan):
    return {row["sha256"]+".data":row for row in plan["historical_recovery"]["materials"]}


def write_groups(r, app, parent, plan):
    if "historical_recovery" in plan:
        folder = parent/"recovery"
        folder.mkdir(mode=0o700)
        app.check_folder(folder)
        for name,row in recovery_files(plan).items():
            raw = r.read(row["path"],exact=True,limit=row["bytes"])
            require(r.sha(raw)==row["sha256"])
            app.write_new(folder/name,raw)
    for group in plan["groups"]:
        folder = parent / group["destination"]
        files = checked_files(r,group)
        journal = read_journal(r,group)
        size = sum(map(len,files.values())) + len(journal or b"")
        require(shutil.disk_usage(parent).free >= RESERVE + size, "disk reserve")
        if group["references_valid"]:
            if journal is not None:
                files[r.case_format["REQUESTS"]] = journal
            target = app.load("research", folder)
            with redirect_stdout(io.StringIO()):
                app.initialize(target, files)
                target.enable_search_cards()
            app.write_new(folder / app.MARK, app.manifest(target))
        else:
            # Preserve every unknown value as inert data. No fabricated rows or status.
            folder.mkdir(mode=0o700)
            app.check_folder(folder)
            if journal is not None:
                app.write_new(folder/"request-register.csv.data",journal)
            for name, raw in files.items():
                app.write_new(folder / (name + ".data"), raw)
            if group.get("derived"):
                details,outputs = derive(r,group,plan["groups"],files,journal)
                require(details["derived"]==group["derived"])
                if group.get("search_conversion",{}).get("importable"):
                    (folder/"converted").mkdir(mode=0o700)
                    app.check_folder(folder/"converted")
                    if journal is not None:
                        (folder/"converted"/"requests").mkdir(mode=0o700)
                        app.check_folder(folder/"converted"/"requests")
                for name,raw in outputs.items():
                    app.write_new(folder/name,raw)
                del outputs
        del files


def identity(path):
    info = path.lstat()
    return [info.st_dev, info.st_ino]


def workspace_seal(target, app, group):
    root = target.ROOT
    metadata = {app.MARK, "AGENTS.md", "WORKLOG.md", "CHECKPOINT-DETAILS.md", "RESEARCH-PLAN.md"}
    extra = set()
    if "request_journal" in group:
        extra.add("requests")
        app.check_folder(root/"requests")
        require(set(os.listdir(root/"requests"))=={"request-register.csv"})
    require(set(os.listdir(root)) == metadata | extra | {"registers", target.HOME.name, target.ARCH.name})
    for folder in (root/"registers", target.HOME, target.ARCH):
        app.check_folder(folder)
    require(set(os.listdir(root/"registers")) == set(group["files"]) | {"search-register.csv"})
    require(set(os.listdir(target.ARCH)) == {target.ZIP.name})
    family = set(os.listdir(target.HOME))
    require(target.DB.name in family and family <= {target.DB.name + s for s in ("","-shm","-wal")})
    target._sqlite_guard["check_family"](target.DB)
    wal = Path(str(target.DB)+"-wal")
    require(wal.name not in family or wal.lstat().st_size==0, "unfinished database writes")
    markers = {key:target.sha(target.read(key,exact=True,limit=1024**2))
               for key in metadata | {"registers/search-register.csv"}}
    require(target.read(app.MARK, exact=True) == app.manifest(target))
    with closing(target.connect(target.DB)) as db:
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            target.verify_snapshot(db, True)
        stored = target.case_format["stored"](db)
        require(target.extended_format(db) and target.case_format["audit"](stored, target.boundary)==group["rows"])
        originals = dict(stored)
        fmt = target.case_format
        if "request_journal" in group:
            journal = originals.pop(fmt["REQUESTS"],None)
            require(journal is not None and target.sha(journal)==group["request_journal"]["sha256"])
            require(target.read(fmt["REQUESTS"],exact=True,limit=len(journal))==journal)
        name = fmt["RELATIONS"]
        originals[name] = fmt["original_relations"](db,stored[name],target.boundary)
        require({k:target.sha(v) for k,v in originals.items()} == group["files"])
        require(all(target.read("registers/"+k, exact=True, limit=len(v))==v
                    for k,v in stored.items() if k in fmt["TABLES"]))
        revision = target.revision(db)
    return dict(revision=revision, markers=markers, database=identity(target.DB), archive=identity(target.ZIP))


def seal(r, app, parent, plan, *, published):
    app.check_folder(parent)
    names = {g["destination"] for g in plan["groups"]}
    if "historical_recovery" in plan:
        names.add("recovery")
        folder = parent/"recovery"
        app.check_folder(folder)
        expected = recovery_files(plan)
        require(set(os.listdir(folder))==set(expected))
        for name,row in expected.items():
            raw = r.boundary["read_private"](folder/name,limit=row["bytes"])
            require(r.sha(raw)==row["sha256"])
    if published:
        names.add(RECEIPT)
    require(set(os.listdir(parent)) == names)
    bindings = {}
    for group in plan["groups"]:
        folder = parent / group["destination"]
        app.check_folder(folder)
        before = identity(folder)
        target = app.load("research", folder)
        target.boundary["workspace"](folder)
        info = dict(folder=before)
        if group["references_valid"]:
            info.update(workspace_seal(target,app,group))
        else:
            derived = group.get("derived",{})
            names_in_group = {k+".data" for k in group["files"]} | {k.split("/")[0] for k in derived}
            if "request_journal" in group:
                names_in_group.add("request-register.csv.data")
                require(r.sha(target.read("request-register.csv.data",exact=True,limit=MAX_GROUP))==
                        group["request_journal"]["sha256"])
            require(set(os.listdir(folder))==names_in_group)
            if "converted" in names_in_group:
                app.check_folder(folder/"converted")
                expected = set(group["files"])
                if "request_journal" in group:
                    expected.add("requests")
                    nested = folder/"converted"/"requests"
                    app.check_folder(nested)
                    require(set(os.listdir(nested))=={"request-register.csv"})
                    require(derived["converted/"+r.case_format["REQUESTS"]]==group["request_journal"]["sha256"])
                require(set(os.listdir(folder/"converted"))==expected)
            for name,digest in derived.items():
                require(r.sha(target.read(name,exact=True,limit=MAX_GROUP))==digest)
            for name, digest in group["files"].items():
                require(r.sha(target.read(name+".data", exact=True, limit=MAX_GROUP)) == digest)
        require(identity(folder)==before)
        bindings[group["destination"]] = info
    require(set(os.listdir(parent)) == names)
    return encode(dict(schema=1,plan=plan,container=identity(parent),created=bindings))


class SkillContractChanged(ValueError):
    """A pinned earlier receipt differs solely in the reviewed skill contract."""


def only_skill_changed(stored,expected):
    """Explain a refused receipt without accepting or updating any of its pins."""
    try:
        old = json.loads(stored)["plan"]["skill_sha256"]
    except (ValueError,TypeError,KeyError,RecursionError):
        return False
    if not isinstance(old,str) or not re.fullmatch("[0-9a-f]{64}",old):
        return False
    current = json.loads(expected)
    if current["plan"]["skill_sha256"]==old:
        return False
    current["plan"]["skill_sha256"] = old
    return encode(current)==stored


def verify_groups(r, app, parent, plan, pin):
    expected = seal(r, app, parent, plan, published=True)
    stored = r.boundary["read_private"](parent / RECEIPT, limit=len(expected))
    require(r.sha(stored)==pin,"receipt or isolated register group changed")
    if expected!=stored and only_skill_changed(stored,expected):
        raise SkillContractChanged("register receipt requires the original skill contract")
    require(expected==stored,"receipt or isolated register group changed")


def review_summary(r,plan,app=None):
    """Derive triage from pinned bytes without changing previously issued receipts."""
    groups = {g["directory"]:g for g in plan["groups"]}
    reviewed={}
    context="not_selected"
    if app and plan["source_revision"] is not None:
        try:
            reviewed=app.load("migration_history",r.ROOT).register_notes(r,app,plan)
            context="matched" if reviewed else "no_matching_decisions"
        except (ValueError,OSError,TypeError,KeyError,AttributeError,RecursionError):
            # A broken optional interpretation must never clear a source
            # task, or prevent preservation of the unchanged primary CSVs.
            context="unavailable"
    counts = dict.fromkeys(("converted_rows","unparsed_rows","dated_fragments","other_fragments",
                            "changed_ids","other_rows","matched_rows","uncompared_rows",
                            "direction_tasks","converted_cases","historical_copies"),0)
    steps,directions,ledger = [],[],[]
    interpreted=0
    for group in groups.values():
        events,resolved=reviewed.get(group["destination"],(set(),set()))
        original=group.get("relationships",{}).get("agent_tasks",())
        tasks=[t for t in original if t["line"] not in resolved]
        counts["direction_tasks"] += len(original)
        step = "check_relationship_sources" if tasks else None
        outcome = dict(group=group["destination"],mode=group["mode"],active=group["active"],
                       files=len(group["files"])+int("request_journal" in group),records=sum(group["rows"].values()),
                       references_valid=group["references_valid"])
        ledger.append(outcome)
        if len(tasks)!=len(original):
            outcome["previously_reviewed_directions"]=len(original)-len(tasks)
        if tasks:
            eligible = set(r.case_format["parent_context"](checked_files(r,group),r.boundary))
            for task in tasks:
                directions.append(dict(group=group["destination"],line=task["line"],
                     check_endpoints_claim_and_source=True,reviewable_parent=task["line"] in eligible))
        conversion = group.get("search_conversion")
        if conversion:
            outcome.update(converted=conversion["converted"],unparsed=conversion["unparsed"],
                           importable=conversion["importable"])
            counts["converted_rows"] += conversion["converted"]
            counts["unparsed_rows"] += conversion["unparsed"]
            counts["converted_cases"] += int(conversion["importable"])
            step = "review_converted_registers" if conversion["importable"] else "keep_activity_separate"
            if conversion["unparsed"]:
                raw = checked_files(r,group)[LOG]
                _,_,left = convert_search(r,raw)
                require(r.sha(left)==group["derived"]["search-log.unparsed.jsonl"])
                linked=0
                for item in left.splitlines():
                    # Preserve unrecognised records verbatim. A timestamp alone cannot
                    # establish the question, target person or pages examined.
                    row=json.loads(item)
                    linked+=int(row["line"] in events)
                    text = row["raw"].lstrip(' "\t')
                    counts["dated_fragments" if re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:T| |,)",text)
                           else "other_fragments"] += 1
                if linked:
                    outcome["session_fragments"]=linked
                    interpreted+=linked
                if linked!=conversion["unparsed"]:
                    step = "review_preserved_fragments"
        history = group.get("historical")
        if history:
            outcome.update(comparison=history["classification"],matched=history["matched"],unique=history["unique"])
            counts["matched_rows"] += history["matched"] or 0
            if history["classification"] in ("predecessor","empty"):
                counts["historical_copies"] += 1
                step = step or "retain_predecessor"
            if not history["baseline"]:
                counts["uncompared_rows"] += history["rows"]
            elif history["unique"]:
                base = groups[history["baseline"]]
                before = checked_files(r,base)
                _,changes = historical_rows(r,checked_files(r,group),group,base)
                require(r.sha(changes)==group["derived"]["historical-unique.jsonl"])
                ids = {}
                for line in changes.splitlines():
                    change = json.loads(line)
                    name = change["file"]
                    kind = r.case_format["TABLES"][name]
                    identifier = r.boundary["FIELDS"][kind].split()[0]
                    def key(row):
                        return row[identifier].strip(), row["seq"].strip() if kind=="history" else ""
                    if name not in ids:
                        ids[name] = {key(row) for _,row in r.boundary["register_records"](kind,before[name])} if name in before else set()
                    counts["changed_ids" if key(change["row"]) in ids[name] else "other_rows"] += 1
                if step:
                    steps.append(dict(group=group["destination"],action=step))
                step = "compare_historical_values"
        if step or not group["references_valid"]:
            steps.append(dict(group=group["destination"],action=step or "review_missing_or_invalid_registers"))
    review = dict(counts,coverage_inferred=False,actions=steps,sets=ledger,directions=directions,
                  history_context=context,responses_rechecked=False,session_fragments=interpreted,
                  pending_fragments=counts["unparsed_rows"]-interpreted,pending_directions=len(directions))
    if any(entry["reviewable_parent"] for entry in directions):
        review["after_direction_review_argv"] = ["case","export","NEW_DIRECTORY","--json","--parent-at","LINE","A_OR_B"]
    return review


def main(a, r, app, recheck):
    """One publish step, with a plan-bound, independently verifiable receipt."""
    external = app.load("materials", r.ROOT).external
    target = external(str(a.into), r, app, new=a.verify is None)
    require(not r.ROOT.is_relative_to(target)
            and not app.load("skill_changes", r.ROOT).protected_output(target, app))
    parent = target.parent.lstat()

    def guard():
        recheck()
        app.check_folder(target.parent)
        require(os.path.samestat(parent, target.parent.lstat()) and target.parent.resolve()==target.parent)
    def examine():
        return inspect(r, app, target, guard, a.include_group, a.recover_from,
                       include_archives=a.include_archives)
    plan = examine()
    pin = r.sha(encode(plan))
    manual = sum(not x["references_valid"] for x in plan["groups"])
    report = dict(plan, plan_sha256=pin, review_groups=manual, ready=False, written=False,
                  registers_verified=False, next_action="review_group_boundaries_and_apply")
    report["inventory"] = dict(groups=len(plan["groups"]),
                               files=sum(len(g["files"])+int("request_journal" in g) for g in plan["groups"]),
                               included_archives=len(plan["explicitly_included"]),excluded=plan["excluded_groups"])
    report["review"] = review_summary(r,plan,app)
    recovery = plan.get("historical_recovery")
    if recovery:
        report["material_review_required"] = True
    receipt_pin = a.verify
    if a.apply is not None:
        require(pin == a.apply)
        require(shutil.disk_usage(target.parent).free >= RESERVE + plan["bytes"], "disk reserve")
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            stage = Path(tmp)/"groups"
            stage.mkdir(mode=0o700)
            app.check_folder(stage)
            write_groups(r, app, stage, plan)
            receipt = seal(r, app, stage, plan, published=False)
            receipt_pin = r.sha(receipt)
            app.write_new(stage / RECEIPT, receipt)
            verify_groups(r, app, stage, plan, receipt_pin)
            require(examine() == plan)
            external(str(target), r, app, new=True)
            require(shutil.disk_usage(stage).free >= RESERVE, "disk reserve")
            guard()
            r.case_format["publish"](stage, target)
        report["written"] = True
    if a.apply is not None or a.verify is not None:
        try:
            verify_groups(r, app, target, plan, receipt_pin)
        except SkillContractChanged:
            if a.verify is None:
                raise
            guard()
            print(json.dumps(dict(schema=1,ready=False,registers_verified=False,written=False,
                error="skill_contract_changed",next_action="verify_with_original_skill_contract",
                network_authorized=False,kinship_verified=False),sort_keys=True))
            return 1
        guard()
        report.update(registers_verified=True, receipt_sha256=receipt_pin, ready=not manual and not recovery,
                      next_action="review_inert_groups" if manual else "select_one_case")
        if recovery:
            report.update(materials_transferred=bool(recovery["unique_files"]),
                          next_action="review_inert_groups_and_materials" if manual else "review_materials")
    report["preservation_verified"] = report["registers_verified"]
    report["all_groups_preserved"] = report["registers_verified"] and not plan["excluded_groups"]
    report["active_case_replaced"] = False
    if a.brief:
        report = {key:report[key] for key in (
            "schema","source_revision","plan_sha256","receipt_sha256","inventory","counts","ready",
            "registers_verified","preservation_verified","all_groups_preserved","review_groups",
            "active_case_replaced","scope","written","history_transferred","materials_transferred",
            "materials_planned","material_review_required","review","network_authorized","kinship_verified",
            "next_action") if key in report}
    print(json.dumps(report, sort_keys=True))
    return 2 if report["registers_verified"] and not report["ready"] else 0
