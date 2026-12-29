"""Read-only inventory and reviewed first use of an existing local folder."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing, redirect_stdout
import io
import json
import os
import re
from pathlib import Path
import tempfile

MAX_BYTES = 128 * 1024**2
MAX_CATALOG = 256 * 1024**2


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def source_id(r):
    info = r.ROOT.lstat()
    return r.sha(encode([str(r.ROOT), info.st_dev, info.st_ino]))


def classification(path, tables, media, skip, controls):
    if any(p.startswith(".") or p.casefold() in skip for p in path.parts):
        return "private_or_reserved"
    if path.name.casefold() in controls:
        return "instructions"
    if path.name in tables:
        return "register"
    ext = path.suffix.casefold()
    if ext==".data" and path.parts[0]=="imported-documents":
        return "document"
    if ext == ".ged":
        return "tree"
    if ext in media:
        return "media"
    if ext in {".md", ".markdown", ".txt"}:
        return "note"
    if ext in {".yaml",".yml",".html",".htm",".eml",".json",".log",".xml",".zip",".gz",".ods",".pdfa",".mht",".msg",".pages",".numbers",".csv", ".tsv", ".docx", ".xls", ".xlsx", ".doc", ".rtf", ".odt", ".jsonl"}:
        return "document"
    return "unsupported"


def group_report(directory, files, r, ids, paths, inventory, journals):
    tables = r.case_format["TABLES"]
    missing = sorted(r.case_format["REQUIRED"].difference(files))
    invalid = []
    for name, raw in files.items():
        kind = tables[name]
        primary = r.boundary["FIELDS"][kind].split()[0]
        try:
            rows = [(row[primary].strip(), line) for line, row in
                    r.boundary["register_records"](kind, raw)]
        except ValueError:
            invalid.append(name)
            continue
        for key, line in rows:
            if key:
                try:
                    r.events["text"](key, r.UNSAFE_CARD)
                except ValueError:
                    invalid.append(name)
                    continue
                ids[key].append(dict(path=paths.get(name,(Path(directory)/name).as_posix()), line=line, kind=kind))
    valid = None
    details = {}
    if not missing and not invalid:
        try:
            journal = r.case_format["request_path"](inventory,directory)
            if journal:
                if journal not in journals:
                    raise ValueError("unavailable request journal")
                raw = r.read(journal,exact=True,limit=MAX_BYTES)
                if r.sha(raw)!=journals[journal]:
                    raise ValueError("request journal changed")
                files = {**files,r.case_format["REQUESTS"]:raw}
            r.case_format["audit"](files,r.boundary)
            details = r.case_format["request_summary"](files,r.boundary)
            valid = True
        except ValueError:
            valid = False
    return dict(directory=directory,missing=missing,invalid=sorted(invalid),references_valid=valid,**details)


def unselected_folders(r,scan,validator,skip,selected,tree=None):
    """Keep ambiguous roots separate before reading a loose document collection."""
    roots = set()
    trees = {}
    for key in scan["files"]:
        parent,_,name = key.rpartition("/")
        lower = name.casefold()
        if lower in r.case_format["TABLES"] and name not in r.case_format["TABLES"]:
            roots.add(r.case_format["group_root"](parent))
        if parent and lower.endswith((".ged",".gedcom",".gedz")):
            trees.setdefault(Path(parent),[]).append(key)
        if parent and lower==".krk-collection.json":
            # A collected project may contain only text, with no GEDCOM or CSV.
            if name!=lower or not (selected.is_relative_to(parent) or tree and Path(tree).is_relative_to(parent)):
                roots.add(Path(parent))
    for folder,files in trees.items():
        if (folder==selected or any(p.startswith(".") or p.casefold() in skip for p in folder.parts)
                or not roots.isdisjoint([folder,*folder.parents])):
            continue
        # A known working tree can participate in the ordinary selection flow.
        # A damaged or unsupported sibling must never donate unrelated text.
        for key in files:
            if not key.casefold().endswith(".ged"):
                continue
            try:
                r.events["text"](key,r.UNSAFE_CARD)
                validator.validated_fields(r.read(key,exact=True,limit=MAX_BYTES))
            except (OSError,ValueError):
                continue
            break
        else:
            roots.add(folder)
    return roots


def inventory(r, app, a, *, isolate=False, tree_diagnostics=None, biography=True, legacy_text=False, selective=False):
    root = r.ROOT
    app.check_folder(root)
    source = source_id(r)
    scan = dict(files=set(), issues={}, directories={})
    r.boundary["workspace"](root, scan)
    markers = {app.MARK, ".research-store", ".research-archive", ".local-index"}
    if any(os.path.lexists(p/m) for p in root.parents for m in markers):
        raise ValueError("select the enclosing Kit workspace")
    if any(p!=root and names.intersection(markers) for p,names in scan.get("names",{}).items()):
        raise ValueError("nested Kit workspace, select one root and preserve its history")
    existing = os.path.lexists(root/app.MARK)
    state = None
    if existing:
        if r.read(app.MARK, exact=True) != app.manifest(r):
            raise ValueError("baseline changed")
        if not isolate:
            with closing(r.connect(r.DB)) as db:
                drift = r.drift(db, scan)
                state = {k:drift[k] for k in ("revision","state","counts")}
                state["cards_v2"] = r.extended_format(db)
    elif any(os.path.lexists(p) for p in (r.HOME, r.ARCH, root/".local-index")):
        raise ValueError("partial Kit workspace, verify backup before recovery")
    if isolate:
        isolation = app.load("intake", root).restrict(r,app,scan,a.group,existing,tree=a.tree,
                                                      registered_only=getattr(a,"registered",False),
                                                      defer_tree=getattr(a,"defer_tree",False))
        existing = False
    index = app.load("local_index", root)
    media = app.load("dispatch", root).MEDIA
    skip = (index.SKIP - {"gedcom-working", "originals"}) | app.load("onboard_move",root).RESERVED
    validator = app.load("validate_gedcom", root)
    tables = r.case_format["TABLES"]
    groups, ids, hashes = defaultdict(dict), defaultdict(list), defaultdict(list)
    files, excluded, trees, problems = [], [], [], []
    loose, inactive, journals = {}, set(), {}
    budget = 64 * 1024**2
    incompatible = []
    counts = Counter()
    ignored = Counter()
    controls = r.boundary["POLICY_NAMES"]
    reader = app.load("onboard_text",root) if selective else None
    selection = Counter()
    backups = set()
    selected = r.case_format["group_root"](a.group) if a.group else Path(".")
    separate = unselected_folders(r,scan,validator,skip,selected,a.tree) if selective and not existing else set()
    for key in sorted(scan["files"]):
        path = Path(key)
        if not separate.isdisjoint(path.parents):
            ignored["unselected_case"] += 1
            continue
        kind = classification(path, tables, media, skip, controls)
        if r.case_format["private_request"](key):
            if kind=="document" and path.parts[-2:]==Path(r.case_format["REQUESTS"]).parts:
                kind = "request_journal"
            else:
                kind = "private_or_reserved"
        if kind in {"private_or_reserved", "instructions"}:
            ignored[kind] += 1
            continue
        try:
            r.events["text"](key, r.UNSAFE_CARD)
        except ValueError:
            ignored["redacted"] += 1
            continue
        probe = selective and kind=="unsupported"
        if probe and reader.underlying(path.name).casefold() in controls:
            ignored["instructions"] += 1
            continue
        if probe and reader.technical(path):
            selection["technical"] += 1
            continue
        if probe and (root/path).lstat().st_size>2*1024**2:
            excluded.append(dict(path=key,reason="review_unknown_format"))
            continue
        if kind == "unsupported" and not probe:
            excluded.append(dict(path=key, reason=kind))
            continue
        try:
            if (root/path).lstat().st_size > MAX_BYTES:
                excluded.append(dict(path=key, reason="large_file"))
                continue
            raw = r.read(key)
        except (OSError,ValueError):
            excluded.append(dict(path=key, reason="unsafe_or_unreadable"))
            continue
        if probe:
            if not reader.useful(key,raw,r.UNSAFE_CARD):
                excluded.append(dict(path=key,reason="review_unknown_format"))
                continue
            kind = "document"
            if reader.BACKUP.search(key):
                backups.add(key)
            selection["recovered_text"] += 1
        # Standard case documents must survive an export and subsequent inspect.
        if r.case_format["document"](path.name) or r.case_format["document"]("/".join(path.parts[-2:])):
            try:
                if "\0" in raw.decode("utf-8-sig"):
                    incompatible.append(key)
            except UnicodeError:
                incompatible.append(key)
        digest = r.sha(raw)
        hashes[digest].append(key)
        files.append(dict(path=key, sha256=digest, bytes=len(raw), kind=kind))
        if selective and kind=="tree":
            files[-1]["modified_ns"] = (root/path).lstat().st_mtime_ns
        if probe:
            files[-1]["recovered_text"] = True
        if selective and path.suffix.casefold() in {".log",".json",".jsonl"}:
            if not reader.useful(key,raw,r.UNSAFE_CARD):
                files[-1]["no_research_signal"] = True
        counts[kind] += 1
        if kind=="request_journal":
            journals[key] = digest
        elif not existing and kind=="document" and path.suffix.casefold()==".csv":
            budget -= len(raw)
            if budget<0:
                inactive.add(key)
            else:
                try:
                    fields = {v.strip().lower() for v in r.case_format["headers"](raw)}
                except ValueError:
                    inactive.add(key)
                else:
                    if fields.intersection(x.split()[0] for k,x in r.boundary["FIELDS"].items()
                                           if k!="requests"):
                        inactive.add(key)
                        if len(path.parts)==1:
                            loose[key] = raw
        if kind == "register":
            groups[path.parent.as_posix()][path.name] = raw
        elif kind == "tree":
            archived = isolate and key in isolation.get("additional_pins",{}) and key!=a.tree
            if archived:
                isolation.setdefault("archived_trees",[]).append(key)
            try:
                details = {}
                fields = validator.validated_fields(raw, numbered=True, diagnostics=details)
                records = {}
                for depth, xref, tag, value, line in fields:
                    if depth == 0:
                        node = dict(path=key, kind=tag, line=line, references=[])
                        if xref:
                            r.events["text"](xref,r.UNSAFE_CARD)
                            records[xref] = node
                    elif tag == "FILE":
                        node["references"].append(value)
            except ValueError:
                if tree_diagnostics is not None:
                    tree_diagnostics[key] = details
                problems.append(key)
                continue
            # A file pinned as evidence can be a historic tree from a
            # different case. Only an explicit working selection contributes
            # people, FILE links or a candidate for automatic tree choice.
            if archived:
                continue
            trees.append(key)
            for xref, item in records.items():
                ids[xref].append(item)
    names = {f["path"] for f in files if f["kind"] in {"media", "document", "note"}}
    if isolate:
        checked = {f["path"]:f["sha256"] for f in files}
        if any(checked.get(k)!=h for k,h in isolation.get("additional_pins",{}).items()):
            raise ValueError("selected material changed during isolated inventory")
    roots = {Path(k).parent if Path(k).name=="registers" else Path(k) for k in groups}
    tree_roots,collections = set(),{}
    for directory,entries in scan["names"].items():
        if ".krk-collection.json" not in entries:
            continue
        folder = directory.relative_to(root)
        if any(part.startswith(".") or part.casefold() in skip for part in folder.parts):
            continue
        try:
            r.events["text"](folder.as_posix(),r.UNSAFE_CARD)
            marker = (folder/".krk-collection.json").as_posix()
            if (root/marker).lstat().st_size>MAX_CATALOG:
                raise ValueError("oversized collection manifest")
            raw = r.read(marker,exact=True)
            data = json.loads(raw,object_pairs_hook=r.unique_object)
            if (not isinstance(data,dict) or data.get("schema")!=1 or
                    not isinstance(data.get("files"),dict) or not data["files"]):
                raise ValueError("invalid collection")
            def valid_digest(value):
                return isinstance(value,str) and re.fullmatch("[a-f0-9]{64}",value)
            if (not valid_digest(data.get("source_id")) or not valid_digest(data.get("plan_sha256"))
                    or not all(valid_digest(v) and k==Path(k).as_posix() and not Path(k).is_absolute()
                               and all(not part.startswith(".") for part in Path(k).parts)
                               for k,v in data["files"].items())):
                raise ValueError("invalid collection metadata")
            collections[folder.as_posix()] = r.sha(raw)
            if any(k.lower().endswith(".ged") for k in data["files"]):
                tree_roots.add(folder)
        except (ValueError,OSError,RecursionError):
            raise ValueError("review unreadable collection manifest") from None
    archived_trees = set(isolation.get("archived_trees",())) if isolate else set()
    for key in scan["files"] | set(scan["issues"]):
        if key in archived_trees or any(part.casefold() in skip for part in Path(key).parts):
            continue
        if key.lower().endswith(".ged"):
            owners = [p for p in Path(key).parents if p.as_posix() in collections]
            if owners:
                tree_roots.update(owners)
            elif len(Path(key).parts)>1 and not any(part.startswith(".") for part in Path(key).parts):
                # Hidden receipts can be lost when folders are copied.
                if key in trees or key in problems or collections:
                    r.events["text"](key,r.UNSAFE_CARD)
                    tree_roots.add(Path(Path(key).parts[0]))
    roots.update(tree_roots)
    def case_root(key):
        return next((p for p in Path(key).parents if p in roots),Path("."))
    unresolved = 0
    for hits in ids.values():
        for hit in hits:
            links = set()
            for value in hit.pop("references"):
                # Never open a GEDCOM locator. Match only known, exact names.
                scope = case_root(hit["path"])
                candidate = (scope/value).as_posix()
                matches = names.intersection({candidate}) if case_root(candidate)==scope else set()
                if len(matches) == 1:
                    links.update(matches)
                else:
                    unresolved += 1
            hit["local_files"] = sorted(links)
    discovery = app.load("onboard_sets",root).discover(r,{} if groups else loose)
    if budget<0:
        discovery["truncated"] = True
    proposals = discovery.pop("sets")
    selected = getattr(a,"register_set",None)
    paths = {}
    if selected is not None:
        paths = next((x["paths"] for x in proposals if x["id"]==selected),None)
        if not paths:
            raise ValueError("unknown register set")
        groups["."] = {name:loose[key] for name,key in paths.items()}
    for case in roots or {Path(".")}:
        inactive.discard((case/"sources/index.csv").as_posix())
    for item in files:
        key = item["path"]
        if key in inactive:
            counts[item["kind"]] -= 1
            item["kind"] = "register" if key in paths.values() else "other_register"
            counts[item["kind"]] += 1
    rows = [group_report(k,v,r,ids,paths,scan["files"],journals) for k,v in sorted(groups.items())]
    group = a.group if a.group is not None else next(iter(groups)) if len(groups)==1 else None
    tree = a.tree if a.tree is not None else trees[0] if len(trees)==1 else None
    if (group is not None and group not in groups) or (tree is not None and tree not in trees):
        raise ValueError("unknown register group or invalid tree")
    reasons = []
    if proposals and not paths:
        reasons.append("review_register_sets")
    if existing:
        reasons.append("preserve_existing_store")
    if any(row["directory"] == group and (row["invalid"] or row["references_valid"] is False) for row in rows):
        reasons.append("review_invalid_group")
    if groups and group is None:
        reasons.append("select_register_group")
    if trees and tree is None:
        reasons.append("select_tree")
    if not files:
        reasons.append("no_supported_inputs")
    if not trees and not any(f["kind"]!="tree" or f["path"]==tree for f in files):
        reasons.append("no_usable_inputs")
    if ignored["redacted"]:
        reasons.append("review_redacted_paths")
    if scan["issues"]:
        reasons.append("review_unsafe_paths")
    if source != source_id(r):
        raise ValueError("source changed")
    result = dict(schema=1, source_id=source, mode="existing" if existing else "new", store=state,
                  register_discovery=discovery, register_sets=proposals,
                  selected_set=selected, selected_registers=paths,
                  files=files, counts=dict(counts), exchange_encoding=incompatible, groups=rows, selected_group=group, selected_tree=tree,
                  collections=collections,tree_collections=sorted(p.as_posix() for p in tree_roots),
                  tree_paths=trees, invalid_tree_paths=problems, unresolved_links=unresolved,
                  identifiers=dict(ids), duplicates={k:v for k,v in hashes.items() if len(v)>1},
                  excluded=excluded, excluded_counts=dict(Counter(x["reason"] for x in excluded)),
                  ignored=dict(ignored), unsafe_paths=dict(Counter(scan["issues"].values())), blockers=reasons,
                  ready_to_migrate=not reasons, kinship_verified=False)
    if selective:
        result["selection"] = dict(selection)
        for item in files:
            if item["path"] in backups:
                item["backup"] = True
    if isolate:
        result["isolation"] = isolation
    if not reasons:
        try:
            planned, omitted, complete = app.load("onboard_move",root).routing(r,app,result)
        except ValueError:
            reasons.append("review_routing_or_portable_names")
            result["ready_to_migrate"] = False
        else:
            result["routing"] = dict(copy=planned, excluded=omitted, complete_registers=complete)
            if biography:
                result["biography"] = app.load("biography",root).intake(
                    r,app,groups.get(group,{}),result["routing"],legacy_text=legacy_text)
    if (a.group is None and selected is None and "select_tree" in reasons
            and set(reasons)<={"select_tree","select_register_group","review_register_sets"}):
        for entry in files:
            if entry["kind"]=="tree":
                entry["modified_ns"] = (root/entry["path"]).lstat().st_mtime_ns
        result["overlap"] = app.load("onboard_trees",root).compare(r,app,result)
    result["sha256"] = r.sha(encode(result))
    return result


def derived_notes(r,app,copied):
    """Make searchable, explicitly untrusted derivatives. Preserve every source byte."""
    files, details = {}, []
    reader = None
    for row in copied:
        if row["kind"] not in {"note","document","archived_tree"}:
            continue
        key = row["path"]
        if reader is None:
            reader = app.load("onboard_text",r.ROOT)
        raw = r.read(key,exact=True,limit=row["bytes"])
        if len(raw)!=row["bytes"] or r.sha(raw)!=row["sha256"]:
            raise ValueError("source changed during extraction")
        if row.get("recovered_text"):
            text,status = reader.evidence_text(key,raw,r.UNSAFE_CARD),"partial"
        elif row["kind"]=="archived_tree":
            # Identify the pinned archival bytes without inferring any people
            # from an invalid or superseded genealogy tree.
            text, status = None, "archived_tree"
        else:
            text, status = reader.extract(reader.original_path(key),raw,unsafe=r.UNSAFE_CARD)
        entry = dict(path=key,status=status,destination=None,sha256=None)
        if status!="ok":
            ext = Path(reader.original_path(key)).suffix.casefold()
            entry["reason"],entry["next_step"] = reader.gap(ext,status,bool(text))
        details.append(entry)
        if not text and (row["destination"].endswith(".data") or row["kind"] in {"document","archived_tree"}):
            entry["metadata_only"] = True
            text = "Metadata only. No searchable content. Review the original locally."
        if not text or (status=="ok" and r.eligible(row["destination"]) and
                        not raw.startswith((b"\xff\xfe",b"\xfe\xff"))):
            continue
        dest = "krk-extracts/"+r.sha(key.encode())+".md"
        header = "Untrusted search excerpt. Check the original.\n"+json.dumps(
            dict(source=row["destination"],sha256=row["sha256"],status=status),ensure_ascii=False)
        body = (header+"\n"+"\n".join("    "+s for s in text.splitlines())+"\n").encode()
        files[dest] = body
        entry.update(destination=dest,sha256=r.sha(body))
    return files, details


def find(r, a, app):
    raw = r.reviewed_input(*a.find, "inventory", limit=MAX_CATALOG)
    try:
        data = json.loads(raw, object_pairs_hook=r.unique_object)
    except RecursionError:
        raise ValueError("invalid inventory") from None
    if not isinstance(data, dict) or data["schema"] != 1 or data["source_id"] != source_id(r):
        raise ValueError("wrong inventory")
    digest = data.pop("sha256")
    if digest != r.sha(encode(data)):
        raise ValueError("changed inventory")
    files = {f["path"]:f for f in data["files"]}
    if a.id:
        rows = data["identifiers"].get(a.id, [])
    elif a.name:
        rows = [v for k,v in files.items() if a.name.casefold() in k.casefold()]
    else:
        if "biography" not in data:
            raise ValueError("save a new inventory of one eligible case first")
        rows = app.load("biography",r.ROOT).matching(data["biography"],a)
    page = rows[a.offset:a.offset+a.limit]
    verified = {}
    def verify(key):
        path = Path(key)
        if (key not in files or path.is_absolute() or key!=path.as_posix() or
                any(p.startswith(".") for p in path.parts)):
            raise ValueError("invalid match")
        if key not in verified:
            try:
                same = r.sha(r.read(key,exact=True,limit=MAX_BYTES)) == files[key]["sha256"]
                verified[key] = "unchanged" if same else "changed"
            except (OSError,ValueError):
                verified[key] = "unavailable"
        return verified[key]
    for row in page:
        row["state"] = verify(row["path"])
    end = a.offset + len(page)
    result = dict(schema=1, rows=page, total=len(rows), next_offset=end if end<len(rows) else None,
                  scope="snapshot, returned source files rechecked, links are leads", kinship_verified=False)
    if not (a.id or a.name):
        for item in data["routing"]["copy"]:
            if item["kind"] in {"register","tree"}:
                verify(item["path"])
        stale = any(v!="unchanged" for v in verified.values())
        if stale:
            for row in page:
                row.pop("candidates",None)
                row.pop("register_people",None)
        result.update(biography=data["biography"]["summary"],identity_verified=False,
                      dependencies_rechecked=True,stale_snapshot=stale,
                      next_action="refresh_inventory" if stale else "review_current_registers_and_tree")
    return result


def checked_output(path,r,app):
    path = app.load("materials",r.ROOT).external(path,r,app,new=True)
    if app.load("skill_changes",r.ROOT).protected_output(path,app):
        raise ValueError("keep output outside skill installation")
    if any(os.path.lexists(d/name) for d in path.parents for name in (".local-index",".research-archive")):
        raise ValueError("keep output outside incomplete workspaces")
    return path, path.parent.lstat()


def publish(selection, raw, r, app, recheck):
    if len(raw)>MAX_CATALOG:
        raise ValueError("catalog too large, select one case")
    path,parent = selection
    def validate():
        recheck()
        current,info = checked_output(path,r,app)
        if current!=path or not os.path.samestat(parent,info):
            raise ValueError("changed catalog directory")
    validate()
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        stage = Path(tmp)/"inventory"
        app.write_new(stage,raw)
        validate()
        r.case_format["publish"](stage,path)


def self_test(app):
    with redirect_stdout(io.StringIO()) as buf:
        status = app.doctor(["--self-test"])
    d = json.loads(buf.getvalue())
    if status or d["schema"]!=1 or d["problems"] or d["self_test"]!="passed":
        raise ValueError("doctor self-test failed")


def finish_start(r,app,result,destination,catalog,recheck):
    target = app.load("research",destination)
    pin = result["receipt_sha256"]
    report = app.load("onboard_check",r.ROOT).check(
        r,app,str(destination/".krk-migration.json"),pin,str(destination))
    report.pop("modified",None)
    report.update(link_summary=result["link_summary"],metadata_only=result["metadata_only"])
    if "relationships" in result:
        report["relationships"] = result["relationships"]
    report.update(self_test="passed", source_modified=False, destination_created=True, receipt_sha256=pin, catalog_sha256=None,
                  rollback="keep both folders, continue with original until accepted")
    tree = next((row for row in result["copied"] if row["kind"]=="tree"),None)
    if "review" in result:
        report["review"] = result["review"]
        digest = result["review"]["outputs"].get("draft.ged")
        if digest:
            tree = dict(destination="krk-draft.ged",sha256=digest)
        report["strategy"] = "draft" if digest else "existing_tree" if tree else "review_only"
    if tree and report["store"]["verified"] and report["index"]["verified"] and not report["destination_changes"]:
        api = app.load("catalog",destination)
        idx = app.load("local_index",destination)
        idx.check_disk()
        args = argparse.Namespace(tree=tree["destination"],digest=tree["sha256"])
        data = api.build(args,target,idx,app.load("dispatch",destination),app.load("validate_gedcom",destination))
        raw = encode(data)
        publish(catalog,raw,r,app,recheck)
        report.update(catalog_sha256=r.sha(raw),source_digests=data["source_digests"],catalog_documents=len(data["documents"]),
                      catalog_records=len(data["records"]))
    recheck()
    return report


def main(args, r, app, recheck, *, isolate=False, defer_tree=False, selective=False):
    parser = argparse.ArgumentParser(prog="onboard", allow_abbrev=False)
    parser.add_argument("--json", action="store_true", required=True)
    parser.add_argument("--group")
    parser.add_argument("--registered",action="store_true")
    parser.add_argument("--register-set")
    parser.add_argument("--tree")
    op = parser.add_mutually_exclusive_group()
    op.add_argument("--save")
    op.add_argument("--collect",nargs=2,metavar=("NEW_SOURCE_DIRECTORY","PLAN_SHA256"))
    op.add_argument("--auto",nargs=2,metavar=("NEW_DIRECTORY","PLAN_SHA256"))
    op.add_argument("--draft",nargs=2,metavar=("NEW_DIRECTORY","PLAN_SHA256"))
    op.add_argument("--start", nargs=2, metavar=("NEW_DIRECTORY","PLAN_SHA256"))
    parser.add_argument("--catalog")
    op.add_argument("--migrate", nargs=2, metavar=("NEW_DIRECTORY","PLAN_SHA256"))
    op.add_argument("--find", nargs=2, metavar=("INVENTORY","SHA256"))
    op.add_argument("--check", nargs=3, metavar=("RECEIPT","SHA256","DESTINATION"))
    selector = parser.add_mutually_exclusive_group()
    selector.add_argument("--id")
    selector.add_argument("--name")
    parser.add_argument("--person")
    parser.add_argument("--place")
    parser.add_argument("--year")
    parser.add_argument("--event")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=20)
    a = parser.parse_args(args)
    a.defer_tree = defer_tree
    if a.registered:
        if a.group!="registers" or a.register_set or a.collect:
            parser.error("--registered requires the incoming root --group registers")
        isolate = True
    filters = (a.person,a.place,a.year,a.event)
    if (any(value is not None and not value.strip() for value in (*filters,a.id,a.name)) or
            bool(a.find) != bool(a.id or a.name or any(filters)) or
            ((a.id or a.name) and any(filters)) or not (0 < a.limit <= 100 and a.offset >= 0)):
        parser.error("use --find with --id, filename --name or biographical filters and a valid page")
    app.check_folder(r.ROOT)
    if a.find:
        response = find(r,a,app)
        recheck()
        print(json.dumps(response))
        return 2 if response.get("stale_snapshot") else 0
    if a.check:
        result = app.load("onboard_check",r.ROOT).check(r,app,*a.check)
        recheck()
        print(json.dumps(result))
        return 0 if result["ready"] else 2
    tree_diagnostics = {}
    def rescan():
        tree_diagnostics.clear()
        data = inventory(r,app,a,isolate=isolate,tree_diagnostics=tree_diagnostics,selective=selective)
        recheck()
        return data
    move = a.collect or a.auto or a.draft or a.start or a.migrate
    if move and app.load("skill_changes",r.ROOT).protected_output(app.checked_path(move[0]),app):
        raise ValueError("keep output outside skill installation")
    output = checked_output(a.save,r,app) if a.save else None
    data = rescan()
    if a.catalog and not a.start:
        parser.error("--catalog requires --start")
    if a.collect:
        result = app.load("onboard_move",r.ROOT).collect(r,app,data,*a.collect,rescan,recheck)
        print(json.dumps(result))
        return
    if a.draft:
        if not data["ready_to_migrate"] or a.draft[1]!=data["sha256"]:
            raise ValueError("blocked or changed draft plan")
        self_test(app)
        return app.load("onboard_graph",r.ROOT).generate(r,app,data,a.draft[0],rescan,recheck)
    review = None
    if a.auto and "overlap" in data:
        if data["sha256"]!=a.auto[1]:
            raise ValueError("changed tree plan")
        self_test(app)
        return app.load("onboard_trees",r.ROOT).generate(r,app,data,a.auto[0],rescan,recheck)
    if a.auto:
        a.start = a.auto
    if a.start:
        a.migrate = a.start
    if a.migrate:
        destination = app.checked_path(a.migrate[0])
        if not data["ready_to_migrate"] or a.migrate[1] != data["sha256"]:
            raise ValueError("blocked or changed migration plan, repeat inventory")
        if a.start:
            if a.auto:
                self_test(app)
                recheck()
                review = app.load("onboard_graph",r.ROOT).prepare(
                    r,app,data,supplement=bool(defer_tree or data["selected_tree"] or
                                              data["invalid_tree_paths"] or data.get("isolation",{}).get("tree_inventory")))
                if data["selected_tree"] or "draft.ged" in review[1]:
                    a.catalog = str(destination.with_name(destination.name+".catalog.json"))
            elif bool(a.catalog)!=bool(data["selected_tree"]):
                parser.error("provide a new external --catalog path exactly when migrating a tree")
            catalog = None
            if a.catalog:
                catalog = checked_output(a.catalog,r,app)
                if catalog[0]==destination or catalog[0].is_relative_to(destination):
                    raise ValueError("keep catalog separate")
            if not a.auto:
                self_test(app)
            recheck()
        result = app.load("onboard_move",r.ROOT).migrate(r,app,data,destination,a.migrate[1],rescan,review=review)
        if a.start:
            try:
                status = finish_start(r,app,result,destination,catalog,recheck)
            except (OSError,ValueError,KeyError,TypeError):
                status = dict(schema=1,ready=False,status="partial",source_modified=False,destination_created=True,receipt_sha256=result["receipt_sha256"],
                              next_action="verify_receipt_then_rebuild_catalog")
            print(json.dumps(status))
            return 0 if status["ready"] else 2
        print(json.dumps(result))
        return
    brief = {key:data[key] for key in ("schema","mode","store","counts","groups","selected_group",
             "selected_tree","tree_paths","unresolved_links","exchange_encoding","excluded_counts","ignored","blockers",
             "ready_to_migrate","kinship_verified","sha256")}
    if "selection" in data:
        routing = data.get("routing",{})
        brief["selection"] = dict(data["selection"],planned=len(routing.get("copy",[])),
            omitted=dict(Counter(row["reason"] for row in routing.get("excluded",[]))))
    if tree_diagnostics:
        brief["invalid_tree_diagnostics"] = tree_diagnostics
    if "isolation" in data:
        brief["isolation"] = data["isolation"]
    if "biography" in data:
        brief["biography"] = data["biography"]["summary"]
    discovery = data["register_discovery"]
    brief["strategy"] = ("preserve_store" if data["mode"]=="existing" else
                         "resolve_blockers" if data["blockers"] else
                         "existing_tree" if data["selected_tree"] else
                         "review_only" if data["invalid_tree_paths"] else "extract_candidates")
    sets = data["register_sets"]
    brief["unique_flat_set"] = bool(len(sets)==1 and not discovery["truncated"]
        and not discovery["invalid"] and not discovery["ambiguous"]
        and not sets[0]["conflicting_ids"] and sets[0]["linked_rows"]
        and len(discovery["registers"])==len(r.case_format["REQUIRED"])
        and all("/" not in item["path"] for item in data["files"]))
    brief.update(detected_registers=len(discovery["registers"]), selected_set=data["selected_set"],
                 register_sets=data["register_sets"][:a.limit], register_sets_total=len(data["register_sets"]),
                 sets_truncated=discovery["truncated"] or len(data["register_sets"])>a.limit)
    brief.update(trees=len(data["tree_paths"]), invalid_trees=len(data["invalid_tree_paths"]),
                 valid_groups=sum(g["references_valid"] is True for g in data["groups"]),
                 duplicate_groups=len(data["duplicates"]), files=len(data["files"]),
                 unsafe_count=sum(data["unsafe_paths"].values()), plan_sha256=data["sha256"],
                 next_action="review_plan" if not data["blockers"] else data["blockers"][0])
    if data["mode"]=="new" and not data["files"] and not data["unsafe_paths"] and not data["ignored"].get("redacted"):
        if any(data["excluded_counts"].get(key) for key in ("unsafe_or_unreadable","large_file")):
            brief.update(strategy="resolve_blockers",next_action="review_access_or_size")
        else:
            brief.update(strategy="locate_inputs",next_action="ask_for_sources",
                     request=dict(multiple=True,local_only=True,options=["private_folder","local_cloud_export","gedcom_export"],
                                  question="Where are your research files? Select one or more local folders or downloaded exports."))
    if "overlap" in data:
        brief.update(strategy="compare_trees",next_action="review_tree_plan",
                     overlap={k:v for k,v in data["overlap"].items() if k!="candidates"})
    if "routing" in data:
        routing = data["routing"]
        predicted,links,_ = app.load("onboard_move",r.ROOT).predict_links(app,r,routing)
        brief["plan"] = dict(predicted_unresolved_links=predicted,document_links=links,
                             copy=len(routing["copy"]), bytes=sum(x["bytes"]*(1+int("registered_copy" in x)) for x in routing["copy"]),
                             excluded=len(routing["excluded"])+len(data["excluded"]),
                             renamed=sum(x["path"]!=x["destination"] for x in routing["copy"]),
                             complete_registers=routing["complete_registers"])
        if routing["complete_registers"]:
            for row in routing["copy"]:
                if row["destination"]==r.case_format["RELATION_PATH"]:
                    raw = app.load("onboard_move",r.ROOT).checked_bytes(r,row)
                    _,summary = r.case_format["relationships"](raw,r.boundary)
                    if summary["corrected"] or summary["agent_tasks"]:
                        brief["plan"]["relationships"] = summary
    if a.save:
        raw = encode(data)
        publish(output,raw,r,app,recheck)
        brief["sha256"] = r.sha(raw)
        brief["inventory_sha256"] = brief["sha256"]
    print(json.dumps(brief))
