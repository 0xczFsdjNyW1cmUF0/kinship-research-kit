"""Publish a verified, separate first workspace. Never initialize the source."""
from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile


RESERVE = 5 * 1024**3
NOTES = {".md", ".markdown", ".txt"}
TABULAR = {".csv", ".tsv", ".jsonl"}
DOCUMENTS = TABULAR | {".yaml",".yml",".doc", ".docx", ".xls", ".xlsx", ".rtf", ".odt", ".html",
                       ".htm", ".eml", ".json", ".log", ".xml", ".zip", ".gz", ".ods",
                       ".pdfa", ".mht", ".msg", ".pages", ".numbers"}
CONTROL = {"agents", "agents.override", "agent", "claude", "gemini", "skill",
           "instructions", "copilot-instructions", "security", "system", "prompt"}
RESERVED = {"skills", "node_modules", "__pycache__", "work-tmp", "discard", "profiles",
            "identity-v1", "decisions-v1", "evidence-v1", "venv", "krk-extracts"}


def require(ok, message="invalid migration selection"):
    if not ok:
        raise ValueError(message)


def approved(report, pin):
    require(type(report.get("schema")) is int and report["schema"]==1 and
            report["mode"]=="new" and report["ready_to_migrate"] is True and
            re.fullmatch("[0-9a-f]{64}",pin) and pin==report["sha256"],
            "review a fresh inventory of an uninitialized source")


def root_of(group):
    path = Path(group)
    return path.parent if path.name.casefold()=="registers" else path


def portable_key(key, check):
    """Keep local device-name aliases reversible through the migration receipt."""
    try:
        check(key)
        return key
    except ValueError:
        if os.name!="posix":
            raise
    parts = []
    for part in key.split("/"):
        stem = part.split(".",1)[0].rstrip(" ").upper()
        if re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]",stem):
            part = "krk-device-" + part
        parts.append(part)
    safe = "/".join(parts)
    check(safe)
    return safe


def routing(r, app, report):
    groups = {g["directory"]:g for g in report["groups"]}
    selected = report["selected_group"]
    tree = report["selected_tree"]
    require(len(groups)==len(report["groups"]) and
            (selected in groups if groups else selected is None))
    group = groups.get(selected)
    complete = bool(group and not group["missing"])
    if group:
        require(not group["invalid"] and (not complete or group["references_valid"] is True),
                "selected registers need review")
    root = root_of(selected) if selected else Path(".")
    foreign = [root_of(name) for name in groups if name!=selected]
    for key in report.get("tree_collections",[]):
        folder = Path(key)
        if tree and not Path(tree).is_relative_to(folder):
            require(not group or not root.is_relative_to(folder),"tree belongs to another collection")
            foreign.append(folder)
    check_key = (r.boundary["windows"]["check_key"] if os.name=="nt"
                 else app.load("windows_fs", r.ROOT).check_key)
    media = app.load("dispatch",r.ROOT).MEDIA
    copied, excluded = [], []
    names = {}
    seen = set()

    # A flat, complete exchange may already have portable, digest-pinned
    # local paths. Match the inventory, never follow a value from the CSV.
    intake = app.load("intake",r.ROOT)
    pinned = set()
    if complete and root==Path("."):
        register = (Path(selected)/"artifact-register.csv").as_posix()
        for row in report["files"]:
            if row["path"]==register and row["kind"]=="register":
                for _,item in r.boundary["register_records"]("artifacts",checked_bytes(r,row)):
                    pinned.update(intake.artifact_pins(r,item))
    allowed = intake.document_filter(r,app,app.load("local_index",r.ROOT),
                                                        app.load("onboard_move",r.ROOT))

    def target(path, kind, recovered=False):
        if kind=="register":
            for name,key in report.get("selected_registers",{}).items():
                if key==path.as_posix():
                    require(name in r.case_format["REQUIRED"] and complete)
                    return Path("registers")/name,None
            if path.parent.as_posix()!=selected or path.name not in r.case_format["TABLES"]:
                return None,"other_group"
            return Path("registers" if complete else "imported-registers")/path.name,None
        if not path.is_relative_to(root) or any(
                other.is_relative_to(root) and path.is_relative_to(other) for other in foreign):
            return None,"outside_selected_case"
        rel = path.relative_to(root)
        if kind=="request_journal":
            if complete and rel.as_posix()==r.case_format["REQUESTS"] and "requests" in group:
                return rel,None
            return None,"unassigned_request_journal"
        if kind=="other_register":
            return Path("unassigned-registers")/rel,None
        if "originals" in (x.casefold() for x in rel.parts[:-1]):
            rel = Path(*("working-copies" if x.casefold()=="originals" else x for x in rel.parts))
        ext = path.suffix.casefold()
        if path.name in r.case_format["TABLES"]:
            return None,"other_group"
        if path.stem.casefold() in CONTROL:
            return None,"control_document"
        if kind in {"note","document"} and r.case_format["document"](rel.as_posix()):
            return rel,None
        if kind=="tree" and ext==".ged":
            if path.as_posix() in report.get("invalid_tree_paths",()):
                return None,"invalid_tree"
            if path.as_posix()!=tree:
                return None,"other_tree"
        elif kind=="media" and ext in media:
            pass
        elif kind=="note" and ext in NOTES:
            return Path("imported-notes")/rel,None
        elif kind=="document" and ext==".data" and rel.parts[0]=="imported-documents":
            return rel,None
        elif kind=="document" and recovered:
            return Path("imported-documents")/Path(str(rel)+".data"),None
        elif kind=="document" and ext in DOCUMENTS:
            name = Path("imported-documents")/rel
            return name if ext in TABULAR else Path(str(name)+".data"),None
        else:
            return None,"unsupported_input"
        if rel.parts[0].casefold() in {"registers","imported-registers","imported-notes","imported-documents"}:
            rel = Path("imported-materials")/rel
        return rel,None

    stored = set()
    for item in sorted(report["files"],key=lambda x:bool(x.get("backup"))):
        key,kind = item["path"],item["kind"]
        safe = portable_key(key,check_key)
        parts = key.split("/")
        require(key==Path(key).as_posix() and not Path(key).is_absolute() and
                key.isprintable() and all(not p.startswith(".") for p in parts) and
                key not in seen and type(item["bytes"]) is int and item["bytes"]>=0 and
                re.fullmatch("[0-9a-f]{64}",item["sha256"]))
        seen.add(key)
        if any(p.casefold() in RESERVED for p in parts[:-1]):
            dest,reason = None,"reserved_directory"
        else:
            dest,reason = target(Path(key),kind,item.get("recovered_text",False))
        if dest and (key,item["sha256"]) not in pinned:
            if item.get("no_research_signal"):
                dest,reason = None,"no_research_signal"
            elif item.get("backup") and item["sha256"] in stored:
                dest,reason = None,"duplicate_backup"
        archive_copy = False
        path = Path(key)
        if ((key,item["sha256"]) in pinned and kind in {"note","document","tree","media"}
                and (dest or reason in {"invalid_tree","other_tree"}) and allowed(key,tree=kind=="tree",registered_tree=True)):
            if kind!="tree":
                dest = path
            elif "originals" in path.parts and path.suffix.casefold()==".ged":
                if reason in {"invalid_tree","other_tree"}:
                    dest,kind = path,"archived_tree"
                else:
                    archive_copy = True
        if not dest:
            excluded.append(dict(path=key,reason=reason,kind=kind,
                                 sha256=item["sha256"],bytes=item["bytes"]))
            continue
        if safe!=key:
            require((key,item["sha256"]) not in pinned and kind in ("document","note","media"),
                    "registered or structural name needs review")
            dest = Path(portable_key(dest.as_posix(),check_key))
        name = dest.as_posix()
        check_key(name)
        for parent in dest.parents:
            canonical = r.canonical(parent.as_posix())
            require(names.setdefault(canonical,parent)==parent,"colliding directory names")
        require(r.canonical(name) not in names,"colliding destination names")
        names[r.canonical(name)] = None
        stored.add(item["sha256"])
        copied.append(dict(path=key,kind=kind,destination=name,sha256=item["sha256"],bytes=item["bytes"]))
        if item.get("recovered_text"):
            copied[-1]["recovered_text"] = True
        if safe!=key:
            copied[-1]["portable_source"] = safe
        if archive_copy:
            for parent in path.parents:
                require(names.setdefault(r.canonical(parent.as_posix()),parent)==parent,"colliding archive directories")
            require(r.canonical(key) not in names,"colliding registered tree")
            names[r.canonical(key)] = None
            copied[-1]["registered_copy"] = key
    require(copied,"no safe inputs to migrate")
    require(tree is None or any(x["kind"]=="tree" and x["path"]==tree for x in copied),
            "select a tree within the selected case directory")
    return copied,excluded,complete


def checked_bytes(r, row):
    body = r.read(row["path"],exact=True,limit=row["bytes"])
    require(r.sha(body)==row["sha256"] and len(body)==row["bytes"],"pending: source changed during migration")
    return body


def clone_api():
    if sys.platform!="darwin" or not hasattr(os,"O_NOFOLLOW_ANY"):
        return None
    import ctypes
    library = ctypes.CDLL(None,use_errno=True)
    if not hasattr(library,"fclonefileat") or not hasattr(library,"flistxattr"):
        return None
    clone = library.fclonefileat
    clone.argtypes = (ctypes.c_int,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint32)
    attributes = library.flistxattr
    attributes.argtypes = (ctypes.c_int,ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int)
    attributes.restype = ctypes.c_ssize_t
    return clone, attributes


def cloneable(stream, attributes):
    info = os.fstat(stream.fileno())
    return (stat.S_IMODE(info.st_mode)==0o600 and not getattr(info,"st_flags",0)
            and attributes(stream.fileno(),None,0,0)==0)


def copy_input(r, app, row, target, api):
    """Prefer a new, independent copy-on-write inode on the same local APFS volume."""
    data = checked_bytes(r,row)
    require(shutil.disk_usage(target.parent).free>=RESERVE,"migration disk reserve")
    if api and len(data)>=32768:
        import ctypes
        import errno
        clone, attributes = api
        source = r.ROOT/row["path"]
        flags = os.O_RDONLY|os.O_NOFOLLOW_ANY|os.O_NONBLOCK
        with os.fdopen(os.open(source,flags),"rb") as stream:
            info = os.fstat(stream.fileno())
            r.boundary["restricted"](info)
            require(os.path.samestat(info,source.lstat()) and info.st_size==len(data))
            if cloneable(stream,attributes):
                folder = os.open(target.parent,flags|os.O_DIRECTORY)
                try:
                    require(os.path.samestat(os.fstat(folder),target.parent.lstat()))
                    # CLONE_NOOWNERCOPY. The kernel refuses existing names.
                    if clone(stream.fileno(),folder,os.fsencode(target.name),2)==0:
                        with os.fdopen(os.open(target.name,flags,dir_fd=folder),"rb") as output:
                            copied = os.fstat(output.fileno())
                            r.boundary["restricted"](copied)
                            require(not os.path.samestat(info,copied) and os.path.samestat(copied,target.lstat())
                                    and cloneable(output,attributes) and output.read(len(data)+1)==data,
                                    "cloned material changed")
                            os.fsync(output.fileno())
                        return
                    code = ctypes.get_errno()
                    if code not in (errno.EXDEV,errno.ENOTSUP,errno.ENOSYS):
                        raise OSError(code,"material clone failed")
                finally:
                    os.close(folder)
    require(shutil.disk_usage(target.parent).free>=RESERVE+len(data),"migration disk reserve")
    app.write_new(target,data)


def build_index(app,new,copied,details):
    index = app.load("local_index",new.ROOT)
    index.private(index.CACHE)
    path = index.CACHE/"catalog.sqlite"
    with redirect_stdout(io.StringIO()):
        index.initialize_catalog(path,None)
    with closing(index.open_private_db(path,"ro")) as db:
        db.execute("begin")
        require(db.execute("pragma integrity_check").fetchall()==[("ok",)] and index.sealed(db),
                "pending: invalid new index")
        for kind,digest in db.execute("select kind,digest from sources"):
            require(index.sha(index.read(index.DOCS[kind]))==digest,"pending: stale index source")
        paths = {p for p, in db.execute("select path from files")}
        indexed = {item["path"] for item in details if item["destination"] in paths}
        # Standard documents such as case-intake.yaml are already in the
        # verified store FTS even when the file inventory omits their suffix.
        missing = [row["destination"] for row in copied if row["destination"] not in paths
                   and not new.eligible(row["destination"]) and row["kind"]!="tree"
                   and row["path"] not in indexed]
        return index.revision(db),missing


def catalog_assets(app,r,copied):
    """Match the default catalog scope for the planned portable destination paths."""
    catalog = app.load("catalog",r.ROOT)
    index = app.load("local_index",r.ROOT)
    extensions = index.EXT & (app.load("dispatch",r.ROOT).MEDIA | catalog.TEXT)
    for row in copied:
        key = row["destination"]
        path = Path(key)
        if (row["kind"] in {"media","note","document"} and path.suffix.lower() in extensions
                and ".bak-" not in path.name and not any(part.startswith(".") for part in path.parts)
                and not any(part.casefold() in index.SKIP for part in path.parts[:-1])):
            yield key,row["sha256"]


def check_links(app,new,copied,complete,verified):
    """Compare local references with copied paths. Never dereference a locator."""
    catalog = app.load("catalog",new.ROOT)
    index = app.load("local_index",new.ROOT)
    gate = app.load("dispatch",new.ROOT)
    names = {path for path,_ in catalog.inventory(index,gate,new)}
    assets = set(dict(catalog_assets(app,new,copied))) & names
    return unresolved_links(app,new,copied,complete,assets,verified,
                            lambda row:new.read(row["destination"],exact=True,limit=row["bytes"]),details=True)


def predict_links(app,r,routing,*,resume=False):
    """Estimate broken target locators before copying. The final inventory remains authoritative."""
    copied = routing["copy"]
    assets = set(dict(catalog_assets(app,r,copied)))
    hashes = {x["destination"]:x["sha256"] for x in copied}
    hashes.update({x["registered_copy"]:x["sha256"] for x in copied if "registered_copy" in x})
    gaps,_,mapped,documents = unresolved_links(app,r,copied,routing["complete_registers"],assets,hashes,
                                              lambda row:checked_bytes(r,row),resume=resume)
    return len(gaps),documents,relocated_references(copied,mapped)


def relocated_references(copied,mapped):
    """Private output only. Use inventory names, never a path taken from a citation."""
    targets = {p for entry in mapped for p in entry["files"]}
    return [dict(source=x["path"],destination=x["destination"]) for x in copied
            if x["destination"] in targets and x["path"]!=x["destination"]]


def unresolved_links(app,new,copied,complete,assets,verified,read_row,*,details=False,resume=False):
    links = app.load("relink",new.ROOT)
    intake = app.load("intake",new.ROOT)
    allowed = intake.document_filter(new,app,app.load("local_index",new.ROOT),
                                                         app.load("onboard_move",new.ROOT))
    documents = {}
    registered_trees = {x.get("registered_copy",x["destination"]) for x in copied
                        if x["kind"] in {"tree","archived_tree"}}
    for item in copied:
        key = item["destination"]
        if item["kind"] in {"media","note","document"} and item["bytes"] and allowed(key):
            try:
                new.events["text"](key,new.UNSAFE_CARD)
            except ValueError:
                continue
            documents[key] = item["sha256"]
    paths = links.aliases(documents)
    eligible = dict(documents)
    eligible.update({p:verified[p] for p in registered_trees if p in verified})
    audit = {}
    records = []
    summary = {}
    mapped = []
    unresolved = []
    pins = dict(scope="transfer" if details or resume else "preview",assessed=bool(complete),
                pinned=0,reference_only=0,saved_snapshots=0,requires_review=0,matched_unpinned=0,
                kinship_verified=False)
    def check(key,line,value,field=None,digest=None):
        if (field=="local_path" and digest and (value in documents or value in registered_trees)
                and verified.get(value)==digest.strip().lower()):
            return
        if value not in assets:
            unresolved.append(dict(path=key,line=line))
        elif digest and digest.strip().lower()!=verified[value]:
            unresolved.append(dict(path=key,line=line,field=field,reason="sha256_mismatch"))
    for row in copied:
        key = row["destination"]
        if row["kind"]=="tree" and not resume:
            validator = app.load("validate_gedcom",new.ROOT)
            for _,_,tag,value,line in validator.validated_fields(read_row(row),numbered=True):
                if tag=="FILE":
                    check(key,line,value)
        if complete and key=="registers/artifact-register.csv":
            records = list(new.boundary["register_records"]("artifacts",read_row(row)))
            diagnostics = links.digest_diagnostics([new.case_format["artifact_source"](v) for _,v in records],documents)
            for line,item in records:
                aid = item["artifact_id"].strip()
                start = len(unresolved)
                prior_reviews = pins["requires_review"]
                state = "unspecified"
                snapshot = new.case_format["source_snapshot"](item,documents)
                if snapshot:
                    state = "source_snapshot"
                    summary[state] = summary.get(state,0)+1
                    if snapshot["state"]!="verified":
                        pins["requires_review"] += 1
                        unresolved.append(dict(path=key,line=line,field="access_notes",
                                               reason="source_snapshot_"+snapshot["state"]))
                    else:
                        pins["saved_snapshots"] += 1
                    if details:
                        audit[aid] = dict(line=line,locator=state,needs_review=len(unresolved)>start,
                                          source_snapshot=snapshot)
                    continue
                parts = intake.components(item)
                if parts is None:
                    unresolved.append(dict(path=key,line=line,field="access_notes",reason="review_component_list"))
                for component,pin in parts or ():
                    if (component not in documents and component not in registered_trees) or verified.get(component)!=pin:
                        unresolved.append(dict(path=key,line=line,field="access_notes",
                                               reason="missing_or_changed_component"))
                for field in ("local_path","source_url_or_path"):
                    value = item.get(field,"")
                    if not value and not (field=="source_url_or_path" and item.get("sha256","").strip()
                                          and not item.get("local_path")):
                        continue
                    if field=="local_path":
                        check(key,line,value,field,item.get("sha256"))
                        continue
                    state,locations = links.binding(item,paths,documents,parts,eligible)
                    if aid in diagnostics and state=="by_digest":
                        state = "digest_review"
                    summary[state] = summary.get(state,0)+1
                    if state in {"verified","path_only","by_digest","registered","components"}:
                        mapped.append(dict(line=line,files=locations,state=state))
                    elif state not in {"external","review_locator"}:
                        unresolved.append(dict(path=key,line=line,field=field,reason=state))
                # Resolving a citation by filename or digest does not pin the original.
                local = item.get("local_path","")
                digest = item.get("sha256","").strip().lower()
                primary = bool(local and digest and eligible.get(local)==digest)
                if len(unresolved)>start or (local and not primary):
                    pins["requires_review"] += 1
                elif primary or (parts and not digest):
                    pins["pinned"] += 1
                elif not digest and state in {"external","review_locator","unspecified"}:
                    pins["reference_only"] += 1
                else:
                    pins["requires_review"] += 1
                    pins["matched_unpinned"] += int(state in {"verified","by_digest"})
                if details:
                    audit[aid] = dict(line=line,locator=state,needs_review=pins["requires_review"]>prior_reviews)
                    if aid in diagnostics:
                        audit[aid]["digest_diagnostics"] = diagnostics[aid]
    pins["next_action"] = ("review_document_links" if pins["requires_review"] else
                           "open_destination" if complete else "review_registers")
    if not details:
        return unresolved,summary,mapped,pins
    report = link_report(app,new,links,records,audit,copied,documents,eligible,read_row)
    return unresolved,summary,mapped,pins,report


def link_report(app,r,links,records,audit,copied,documents,eligible,read_row):
    """Derived hints only. Never read a path supplied in a register."""
    records = [(line,r.case_format["artifact_source"](item)) for line,item in records]
    rows = [item for _,item in records]
    semantics = app.load("link_origins",r.ROOT).semantics(
        rows,media=app.load("link_media",r.ROOT),bio=app.load("biography",r.ROOT))
    shared = app.load("link_repair",r.ROOT).shared(records,sheet_match=app.load("migration_catalog",r.ROOT).match_sheet)
    for group in shared:
        if group["review_source"]:
            for aid in group["artifact_ids"]:
                audit[aid]["review_shared_digest"] = True
    targets = [row for row in rows if audit[row["artifact_id"].strip()]["locator"] not in {"registered","components","verified","by_digest","source_snapshot"}]
    reader = app.load("onboard_text",r.ROOT)
    module = app.load("link_sources",r.ROOT)
    def inputs():
        remaining = module.FRAGMENT_INPUT
        for item in sorted(copied,key=lambda x:(x["bytes"],x["destination"])):
            key = item["destination"]
            if key not in documents:
                continue
            ext = Path(reader.original_path(key)).suffix.casefold()
            if ext in {".png",".jpg",".jpeg"}:
                yield key,None
            elif ext in reader.PLAIN | {".html",".htm",".log",".jsonl",".pdf"}:
                if item["bytes"]>min(remaining,module.fragment_limit(ext)):
                    omitted.append(key)
                    continue
                raw = read_row(item)
                require(len(raw)==item["bytes"] and r.sha(raw)==documents[key],"changed fragment input")
                remaining -= len(raw)
                yield key,raw
    omitted = []
    hits,stats = module.fragments(targets,inputs() if targets else (),reader,r.UNSAFE_CARD)
    stats["outside_budget"] = len(omitted)
    stats["limits_reached"] |= bool(omitted)
    for aid,entry in audit.items():
        entry.update(semantics[aid])
        entry["file_review_required"] = entry["needs_review"] or entry.get("review_shared_digest",False)
        entry["fragments"] = hits.get(aid,[])
        for hit in entry["fragments"]:
            hit["sha256"] = documents[hit["file"]]
    return dict(records=audit,shared_digests=shared,duplicate_files=links.duplicate_groups(eligible),
                scan=stats,coverage_complete=False,register_modified=False)


def migrate(r,app,report,destination,review_sha256,rescan,*,review=None):
    approved(report,review_sha256)
    external = app.load("materials",r.ROOT).external
    dest = external(destination,r,app,new=True)
    app.load("onboard",r.ROOT).checked_output(destination,r,app)
    r.boundary["location"](dest)
    require(not r.ROOT.is_relative_to(dest),"use a separate new workspace")
    app.check_folder(r.ROOT)
    source = r.ROOT.lstat()
    parent = dest.parent.lstat()
    copied,excluded,complete = routing(r,app,report)
    api = clone_api() if source.st_dev==parent.st_dev else None
    initial = {}
    extra = []
    for row in copied:
        key = row["destination"]
        if row["kind"]=="register" and complete:
            initial[Path(key).name] = checked_bytes(r,row)
        elif r.eligible(key):
            initial[key] = checked_bytes(r,row)
        else:
            extra.append(row)
    conversion = None
    if complete:
        r.case_format["audit"](initial,r.boundary)
        name = r.case_format["RELATIONS"]
        canonical,details = r.case_format["relationships"](initial[name],r.boundary)
        if details["corrected"]:
            conversion = dict(details,sha256=r.sha(canonical),bytes=len(canonical))
    onboard = app.load("onboard",r.ROOT)
    derived,details = onboard.derived_notes(r,app,copied)
    generated = {x["destination"]:x["sha256"] for x in details if x["destination"] is not None}
    require(set(generated)==set(derived),"incomplete derived note inventory")
    keys = set()
    for key,body in derived.items():
        require(re.fullmatch(r"krk-extracts/[\w-]+[.]md",key) and key not in initial and
                r.canonical(key) not in keys and Path(key).stem.casefold() not in CONTROL and
                generated[key]==r.sha(body),"unsafe or changed derived note")
        keys.add(r.canonical(key))
    initial.update(derived)
    # Budget actual store inputs and index space separately from media clones.
    # A filesystem refusing a clone must pass the full byte-copy check above.
    store_bytes = sum(map(len,initial.values()))
    required = 6*store_bytes + 16384*len(copied) + 16*1024**2
    required += sum(x["bytes"]*(1+int("registered_copy" in x))
                    for x in extra if not api or x["bytes"]<32768)
    if review:
        required += sum(map(len,review[1].values()))
    require(shutil.disk_usage(dest.parent).free >= RESERVE+required,"insufficient space for migration")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        app.check_folder(Path(tmp))
        stage = Path(tmp)/"workspace"
        new = app.load("research",stage)
        with redirect_stdout(io.StringIO()):
            app.initialize(new,initial)
            new.enable_search_cards()
        app.write_new(stage/app.MARK,app.manifest(new))
        for row in extra:
            target = stage/row["destination"]
            target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            app.check_folder(target.parent)
            copy_input(r,app,row,target,api)
            if "registered_copy" in row:
                original = stage/row["registered_copy"]
                original.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                app.check_folder(original.parent)
                copy_input(r,app,row,original,api)
        if review:
            summary,payload = review
            for key,body in payload.items():
                require((key in {"review.sqlite","draft.ged","enriched.ged"} or
                         re.fullmatch(r"repaired-[a-f0-9]{64}\.ged\.data",key))
                        and r.sha(body)==summary["outputs"][key])
                require(shutil.disk_usage(stage).free>=RESERVE+len(body),"migration disk reserve")
                app.write_new(stage/("krk-"+key),body)
                require(new.read("krk-"+key,exact=True)==body,"changed review artifact")
        index_revision,unindexed = build_index(app,new,copied,details)
        new.boundary["workspace"](stage)
        with closing(new.connect(new.DB)) as db:
            with redirect_stdout(io.StringIO()):
                new.verify(db,True)
            require(new.extended_format(db),"cards-v2 not enabled")
            revision = new.revision(db)
            if complete:
                new.case_format["audit"](new.case_format["stored"](db),new.boundary)
        require(new.read(app.MARK,exact=True)==app.manifest(new),"new workspace marker mismatch")
        expected = {row["destination"]:row["sha256"] for row in copied}
        expected.update({row["registered_copy"]:row["sha256"] for row in copied if "registered_copy" in row})
        expected.update(generated)
        if conversion:
            expected[new.case_format["RELATION_PATH"]] = conversion["sha256"]
        verified = new.verified_digests(expected)
        require(verified==expected,"pending: migration copy mismatch")
        unresolved,link_counts,mapped,pins,link_audit = check_links(app,new,copied,complete,verified)
        result = receipt(report,review_sha256,copied,excluded,complete,revision,index_revision,
                         unindexed,unresolved,summary if review else {})
        if conversion:
            result["relationships"] = conversion
        if "selection" in report:
            result["selection"] = report["selection"]
        if "biography" in report:
            result["biography"] = report["biography"]["summary"]
        result.update(link_summary=link_counts,local_references=mapped,link_audit=link_audit,
                      document_links=pins,relocated_references=relocated_references(copied,mapped),
                      text_summary=app.load("onboard_text",r.ROOT).text_summary(details),
                      metadata_only=sum(bool(x.get("metadata_only")) for x in details))
        if any(x["kind"]=="archived_tree" for x in copied):
            result["archived_tree_metadata"] = True
        if result["metadata_only"]:
            result["pending"] = True
            result["pending_reasons"].append("review_metadata_only")
        if "isolation" in report:
            result["isolated_case"] = True
            result["isolation"] = report["isolation"]
            if "deferred_tree_scope" in report["isolation"]:
                result["pending"] = True
                result["pending_reasons"].append("review_excluded_tree")
            if any(k!=report["selected_tree"] for k in report["isolation"]["tree_inventory"]):
                result["pending"] = True
                result["pending_reasons"].append("review_unassigned_trees")
        if review:
            result["review"] = summary
            if summary["draft_rows"] or summary["human_reading"] or summary["review_rows"]:
                result["pending"] = True
                result["pending_reasons"].append("review_extracted_candidates")
        result["handoff_sha256"] = new.sha(app.load("intake",stage).handoff(new,app))
        result["derived"] = details
        stage_info = stage.lstat()
        if "source_id" in report:
            marker = new.read(app.MARK,exact=True)
            destination_id = r.sha(json.dumps([str(dest),stage_info.st_dev,stage_info.st_ino,
                                               r.sha(marker)]).encode())
            result.update(source_id=report["source_id"],destination_id=destination_id,
                          inventory_excluded=report["excluded"],invalid_tree_paths=report["invalid_tree_paths"],
                          ignored=report["ignored"],
                          inventory_unresolved_links=report["unresolved_links"],ready=False,
                          next_action="verify_receipt")
            raw = onboard.encode(result)
            require(len(raw)<=onboard.MAX_CATALOG,"pending: migration receipt too large")
            app.write_new(stage/".krk-migration.json",raw)
            require(new.read(".krk-migration.json",exact=True)==raw,"pending: receipt verification failed")
            result["receipt_sha256"] = r.sha(raw)
        fresh = rescan()
        require(fresh.get("sha256")==review_sha256,"pending: inventory changed during migration")
        approved(fresh,review_sha256)
        app.check_folder(r.ROOT)
        onboard.checked_output(dest,r,app)
        require(os.path.samestat(stage_info,stage.lstat()) and os.path.samestat(parent,dest.parent.lstat())
                and os.path.samestat(source,r.ROOT.lstat()),
                "migration directory changed")
        require(shutil.disk_usage(stage).free>=RESERVE,"migration disk reserve")
        r.case_format["publish"](stage,dest)
    return result


def history_hashes(review):
    return {entry["sha256"] for entry in review.get("tree_comparisons",[])
            if entry["decision"]=="retain_history_only" and entry["people_read"]}


def needs_review(row,history):
    return (row["reason"] not in {"duplicate_backup","no_research_signal"}
            and not (row["reason"] in {"invalid_tree","other_tree"} and row.get("sha256") in history))


def receipt(report,review_sha256,copied,excluded,complete,revision,index_revision,unindexed,unresolved,review=None):
    history = history_hashes(review or {})
    renamed = [dict(path=row["path"],destination=row["destination"]) for row in copied
               if row["path"]!=row["destination"]]
    pending = []
    for row in copied:
        if row["kind"]=="archived_tree" and row["sha256"] not in history:
            reason = "review_invalid_trees" if row["path"] in report.get("invalid_tree_paths",()) else "review_unassigned_trees"
            if reason not in pending:
                pending.append(reason)
    if report.get("selected_set"):
        pending.append("verify_register_provenance")
    if report.get("counts",{}).get("other_register"):
        pending.append("review_unassigned_registers")
    if report.get("register_discovery",{}).get("truncated"):
        pending.append("review_incomplete_discovery")
    if any(row["path"] in report.get("exchange_encoding",()) for row in copied):
        pending.append("review_exchange_encoding")
    if not complete:
        pending.append("no_complete_case")
    if any(needs_review(row,history) for row in excluded) or any(report["excluded_counts"].values()):
        pending.append("review_exclusions")
    if unresolved:
        pending.append("unresolved_local_links")
    if unindexed:
        pending.append("outside_index")
    return dict(schema=1,state="migrated",sha256=review_sha256,revision=revision,cards_v2=True,
                index_revision=index_revision,index_verified=True,unindexed=unindexed,
                pending=bool(pending),pending_reasons=pending,target_unresolved_links=unresolved,
                selected_set=report.get("selected_set"),selected_registers=report.get("selected_registers",{}),
                selected_group=report["selected_group"],selected_tree=report["selected_tree"],
                case_imported=complete,verified=True,coverage_complete=False,kinship_verified=False,
                copied=[dict(row,verified=True) for row in copied],renamed=renamed,
                excluded=excluded,excluded_counts=report["excluded_counts"])


def collect(r,app,data,destination,pin,rescan,recheck):
    """Add one reviewed local source under its own new, private directory."""
    approved(data,pin)
    api = app.load("onboard",r.ROOT)
    dest,parent = api.checked_output(destination,r,app)
    check_key = app.load("windows_fs",r.ROOT).check_key
    check_key(dest.name)
    require(not dest.name.startswith(".") and dest.name.casefold() not in RESERVED | app.load("local_index",r.ROOT).SKIP)
    rows = data["routing"]["copy"]
    require(shutil.disk_usage(dest.parent).free >= RESERVE+sum(x["bytes"] for x in rows))
    def guard():
        recheck()
        current,info = api.checked_output(destination,r,app)
        require(current==dest and os.path.samestat(info,parent),"changed collection parent")
    guard()
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        app.check_folder(Path(tmp))
        stage = Path(tmp)/"source"
        stage.mkdir(mode=0o700)
        app.check_folder(stage)
        original = stage.lstat()
        manifest = {}
        for row in rows:
            key = row["path"]
            check_key(key)
            target = stage/key
            target.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            app.check_folder(target.parent)
            require(shutil.disk_usage(stage).free>=RESERVE+row["bytes"])
            app.write_new(target,checked_bytes(r,row))
            manifest[key] = row["sha256"]
        raw = api.encode(dict(schema=1,source_id=data["source_id"],plan_sha256=pin,files=manifest))
        require(len(raw)<=api.MAX_CATALOG)
        app.write_new(stage/".krk-collection.json",raw)
        require(rescan()["sha256"]==pin,"collection source changed")
        guard()
        app.check_folder(stage)
        require(os.path.samestat(original,stage.lstat()))
        new = app.load("research",stage)
        require(new.verified_digests(manifest)==manifest and new.read(".krk-collection.json",exact=True)==raw)
        require(shutil.disk_usage(stage).free>=RESERVE)
        guard()
        r.case_format["publish"](stage,dest)
    return dict(schema=1,source_id=data["source_id"],copied=len(rows),manifest_sha256=r.sha(raw),
                excluded=len(data["excluded"])+len(data["routing"]["excluded"]),ignored=data["ignored"],
                next_action="inventory_combined_folder",source_modified=False,kinship_verified=False)
