"""Reconcile one reviewed migration receipt without reopening it for writes."""
from collections import Counter
from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import sqlite3
from types import SimpleNamespace
import zipfile


def require(ok, message="invalid migration receipt"):
    if not ok:
        raise ValueError(message)


def validate(receipt,r,app):
    require(type(receipt["schema"]) is int and receipt["schema"]==1 and receipt["state"]=="migrated")
    require(type(receipt["revision"]) is int and receipt["revision"]>0)
    for field in ("sha256","source_id","destination_id"):
        require(re.fullmatch("[a-f0-9]{64}",receipt[field]))
    require(isinstance(receipt["copied"],list) and receipt["copied"])
    check_key = app.load("windows_fs",r.ROOT).check_key
    portable_key = app.load("onboard_move",r.ROOT).portable_key
    sources,targets = set(),set()
    for row in receipt["copied"]:
        require(row["verified"] is True and type(row["bytes"]) is int and row["bytes"]>=0
                and re.fullmatch("[a-f0-9]{64}",row["sha256"]))
        if "registered_copy" in row:
            require(row["kind"]=="tree" and row["registered_copy"]==row["path"]
                    and "originals" in Path(row["path"]).parts and Path(row["path"]).suffix.casefold()==".ged")
        for key,seen in (("path",sources),("destination",targets)):
            name = row[key]
            if key=="path" and "portable_source" in row:
                require(row["kind"] in ("note","document","media") and name!=row["portable_source"]
                        and portable_key(name,check_key)==row["portable_source"])
                parts = name.split("/")
            else:
                parts = check_key(name)
            require(name.isprintable() and all(not p.startswith(".") for p in parts)
                    and r.canonical(name) not in seen)
            seen.add(r.canonical(name))
    for key in ("excluded","inventory_excluded","pending_reasons","unindexed","invalid_tree_paths"):
        require(isinstance(receipt.get(key,[]),list))
    require(isinstance(receipt["excluded_counts"],dict))
    require(all(isinstance(x,str) for x in receipt.get("pending_reasons",[])))
    require(type(receipt.get("case_imported")) is bool and receipt.get("verified") is True)
    for row in receipt["excluded"]+receipt.get("inventory_excluded",[]):
        require(isinstance(row["path"],str) and isinstance(row["reason"],str))
    originals = {row["path"] for row in receipt["copied"] if row["kind"] in {"note","document"}}
    if receipt.get("archived_tree_metadata") is True:
        originals.update(row["path"] for row in receipt["copied"] if row["kind"]=="archived_tree")
    processed = set()
    for entry in receipt.get("derived",[]):
        key = entry["path"]
        require(key in originals and key not in processed and isinstance(entry["status"],str))
        processed.add(key)
        if entry["destination"] is None:
            require(entry["sha256"] is None)
        else:
            require(entry["destination"]=="krk-extracts/"+r.sha(key.encode())+".md"
                    and re.fullmatch("[0-9a-f]{64}",entry["sha256"]))
    if "derived" in receipt:
        require(originals==processed)
    if "text_summary" in receipt:
        require(receipt["text_summary"]==app.load("onboard_text",r.ROOT).text_summary(receipt["derived"]))
    if "receipt_sha256" in receipt:
        stored = {k:v for k,v in receipt.items() if k!="receipt_sha256"}
        require(receipt["receipt_sha256"]==r.sha(app.load("onboard",r.ROOT).encode(stored)))


def store_status(target,app):
    state = dict(verified=False,revision=None)
    try:
        require(target.read(app.MARK,exact=True)==app.manifest(target))
        with closing(target.connect(target.DB)) as db:
            db.execute("begin")
            state["revision"] = target.revision(db)
            with redirect_stdout(io.StringIO()):
                target.verify_snapshot(db,True)
            require(target.extended_format(db))
            db.check_paths()
        state["verified"] = True
    except (OSError,ValueError,sqlite3.Error,zipfile.BadZipFile,KeyError,TypeError):
        state["error"] = "verify_destination_store_and_live_documents"
    return state


def catalog_stamp(idx):
    """Detect a replaced index or a late commit. Never use stamps to bless unread data."""
    path=idx.CACHE/"catalog.sqlite"
    directory,main=idx._sqlite_guard["check_family"](path)
    def stamp(info):
        return info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns
    def sidecar(ext):
        try:
            return stamp(Path(str(path)+ext).lstat())
        except FileNotFoundError:
            return None
    return (directory.st_dev,directory.st_ino,stamp(main),sidecar("-wal"),sidecar("-journal"))


def index_status(target,app,*,guards=None):
    idx = app.load("local_index",target.ROOT)
    state = dict(verified=False,revision=None)
    try:
        with closing(idx.open_private_db(idx.CACHE/"catalog.sqlite","ro")) as db:
            if guards is not None:
                before=catalog_stamp(idx)
            db.execute("begin")
            require(db.execute("pragma integrity_check").fetchall()==[("ok",)] and idx.sealed(db))
            state["revision"] = idx.revision(db)
            saved = dict(db.execute("select path,stamp from files"))
            require(saved.pop("tools/local_index.py",None)==idx.sha(Path(idx.__file__).read_bytes()))
            # Compare the live inventory too. Seals protect the saved snapshot,
            # but a new or removed material need not change its SQLite bytes.
            current = dict(idx.inventory())
            require(current.keys()==saved.keys())
            for key,stamp in current.items():
                if key in idx.DOCS.values() or (key.startswith("reports/") and
                        key.endswith(("/README.md","/result.md","/index-card.tsv"))):
                    stamp += ":"+idx.sha(idx.read(key))
                require(stamp==saved[key])
            db.check_paths()
        if guards is not None:
            require(catalog_stamp(idx)==before)
            # One close only. Check membership again after other slow reads.
            def unchanged():
                return dict(idx.inventory())==current and catalog_stamp(idx)==before
            guards.append(unchanged)
        state["verified"] = True
    except (OSError,ValueError,sqlite3.Error,KeyError,TypeError):
        state["error"] = "verify_destination_index_and_inventory"
    return state


def file_state(target,key,row):
    try:
        raw = target.read(key,exact=True)
        return "matched" if len(raw)==row["bytes"] and target.sha(raw)==row["sha256"] else "changed"
    except (OSError,ValueError):
        return "unavailable" if os.path.lexists(target.ROOT/key) else "missing"


def exclusion_summary(rows):
    """Routing hints only. Never open excluded files or infer safe disposal."""
    counts = Counter()
    for row in rows:
        kind = row["reason"]
        if kind == "unsupported":
            path = Path(row["path"])
            ext = path.suffix.casefold()
            if re.fullmatch(r"\.bak(?:-\d+)?",ext):
                kind = "backup"
            elif ext in {".py",".h",".pyd",".js",".lib",".sh",".dll",".typed",".swift"}:
                kind = "software"
            elif ext in {".onnx",".bin",".hdr"}:
                kind = "binary_or_model"
            elif ext in {".sha256",".pem"} or path.name.upper().endswith("SHA256SUMS"):
                kind = "checksum_or_certificate"
            else:
                kind = "unknown"
        counts[kind] += 1
    return dict(counts)


def migration_stamp(r):
    """Detect additions, replacements and late edits around the byte checks."""
    scan = dict(files=set(),issues={},directories={})
    r.boundary["workspace"](r.ROOT,scan)
    def stamp(st):
        return (st.st_dev,st.st_ino,st.st_mode,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
    # SQLite readers can update shared-memory locks. Compare the database and WAL.
    locks = {".research-store/research.sqlite-shm",".local-index/catalog.sqlite-shm"}
    files = {key:stamp((r.ROOT/key).lstat()) for key in scan["files"]-locks-scan["issues"].keys()}
    return files,scan["issues"],{path:stamp(st) for path,st in scan["directories"].items()}


def check(r,app,receipt_path,digest,destination):
    onboard = app.load("onboard",r.ROOT)
    external = app.load("materials",r.ROOT).external
    dest = external(destination,r,app)
    require(not r.ROOT.is_relative_to(dest),"use separate directories")
    app.check_folder(dest)
    r.boundary["workspace"](dest)
    target = app.load("research",dest)
    if Path(receipt_path)==dest/".krk-migration.json":
        path = app.checked_path(receipt_path)
    else:
        path = external(receipt_path,r,app)
        require(not path.is_relative_to(dest),"use the migration receipt or a separate external file")
    raw = r.reviewed_input(path,digest,"migration receipt",limit=onboard.MAX_CATALOG)
    try:
        receipt = json.loads(raw.decode("utf-8-sig"),object_pairs_hook=r.unique_object)
        validate(receipt,r,app)
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
        raise ValueError("invalid migration receipt") from None
    require(onboard.source_id(r)==receipt["source_id"],"wrong migration source")
    require(target.workspace_id()==receipt["destination_id"],"wrong migration destination")
    # A first read after a writer closed can create SQLite's empty WAL and
    # shared-memory files. Establish them before recording the filesystem state.
    # Do not open a source store outside the selected migration scope.
    scope = receipt.get("isolation",{})
    active = receipt.get("selected_group")=="registers" and scope.get("source_has_store") is True
    for owner in (target,r):
        if owner is r:
            if (receipt.get("isolated_case") and not active) or not os.path.lexists(r.ROOT/app.MARK):
                continue
            require(r.read(app.MARK,exact=True)==app.manifest(r),"baseline changed")
        if os.path.lexists(owner.DB):
            with closing(owner.connect(owner.DB)) as db:
                db.execute("pragma data_version").fetchone()
                db.check_paths()
    initial = migration_stamp(r),migration_stamp(target)
    options = SimpleNamespace(register_set=receipt.get("selected_set"),group=receipt.get("selected_group"),
                              tree=scope.get("requested_tree",receipt.get("selected_tree")),
                              registered=scope.get("include_registered") is True,
                              defer_tree="deferred_tree_scope" in scope)
    reading = dict(selective="selection" in receipt,biography="biography" in receipt,legacy_text="text_summary" not in receipt)
    try:
        fresh = onboard.inventory(r,app,options,isolate=receipt.get("isolated_case") is True,**reading)
    except ValueError as exc:
        if str(exc) not in {"unknown register group or invalid tree","unknown register set"}:
            raise
        # A selected file may have disappeared. Do not silently adopt a new
        # selection for migration. Only use this inventory to explain the gap.
        if receipt.get("isolated_case") is True:
            options.tree = None
            fresh = onboard.inventory(r,app,options,isolate=True,**reading)
        else:
            fresh = onboard.inventory(r,app,SimpleNamespace(group=None,tree=None),**reading)
    manual = set(receipt.get("pending_reasons",[]))
    if options.defer_tree:
        manual.add("review_excluded_tree")
    if receipt.get("selected_set"):
        manual.add("verify_register_provenance")
    source_changes,destination_changes = [],[]
    if "receipt_sha256" in receipt:
        try:
            require(target.sha(target.read(".krk-migration.json",exact=True))==receipt["receipt_sha256"])
        except (ValueError,OSError):
            manual.add("verify_saved_receipt")
    copied = receipt["copied"]
    known = {row["path"] for row in copied}
    excluded = receipt["excluded"]+receipt.get("inventory_excluded",[])
    known.update(row["path"] for row in excluded)
    live = {row["path"]:row for row in fresh["files"]}
    discovered = live.keys()|{row["path"] for row in fresh["excluded"]}
    for row in excluded:
        key = row["path"]
        if key not in discovered:
            source_changes.append(dict(path=key,state="excluded_missing"))
        elif row.get("sha256") and live.get(key,{}).get("sha256")!=row["sha256"]:
            source_changes.append(dict(path=key,state="excluded_changed"))
    for key in sorted(discovered-known):
        source_changes.append(dict(path=key,state="new"))
    if fresh["sha256"]!=receipt["sha256"]:
        manual.add("source_inventory_changed")
    else:
        expected,omitted,complete = app.load("onboard_move",r.ROOT).routing(r,app,fresh)
        require(copied==[dict(row,verified=True) for row in expected] and omitted==receipt["excluded"]
                and receipt.get("inventory_excluded",[])==fresh["excluded"]
                and receipt["excluded_counts"]==fresh["excluded_counts"]
                and complete==receipt["case_imported"],"receipt does not match migration plan")
    move = app.load("onboard_move",r.ROOT)
    history = move.history_hashes(receipt.get("review",{}))
    if (any(move.needs_review(row,history) for row in excluded)
            or any(receipt["excluded_counts"].values()) or fresh["excluded"]):
        manual.add("review_exclusions")
    if not receipt.get("case_imported"):
        manual.add("no_complete_case")
    if any(live.get(path,{}).get("sha256") not in history
           for path in fresh["invalid_tree_paths"]+receipt.get("invalid_tree_paths",[])):
        manual.add("review_invalid_trees")
    if fresh["unresolved_links"] or receipt.get("inventory_unresolved_links") or receipt.get("target_unresolved_links"):
        manual.add("unresolved_local_links")
    if fresh["blockers"]:
        manual.add("source_not_ready")
    matched = 0
    changed_inputs = set()
    for row in copied:
        key = row["path"]
        # Never read a newly excluded or private source through an old receipt.
        if key in live:
            source = file_state(r,key,row)
        else:
            source = "unavailable" if os.path.lexists(r.ROOT/key) else "missing"
        output = row
        if row["destination"]==target.case_format["RELATION_PATH"] and "relationships" in receipt:
            output = receipt["relationships"]
            # The destination has normalized cells. Verify its byte-for-byte
            # predecessor and recompute the expected output independently.
            with closing(target.connect(target.DB)) as db:
                original = db.execute("select v.body from baseline b join versions v using(id) "
                                      "where b.path=?",(row["destination"],)).fetchone()
                require(original and target.sha(original[0])==row["sha256"] and len(original[0])==row["bytes"])
            converted,details = target.case_format["relationships"](original[0],target.boundary)
            require(details["corrected"] and output==dict(details,sha256=target.sha(converted),bytes=len(converted)))
        actual = file_state(target,row["destination"],output)
        if source!="matched":
            source_changes.append(dict(path=key,state=source))
        if actual!="matched":
            changed_inputs.add(key)
            destination_changes.append(dict(path=row["destination"],state=actual))
        archive = "matched"
        if "registered_copy" in row:
            archive = file_state(target,row["registered_copy"],row)
            if archive!="matched":
                destination_changes.append(dict(path=row["registered_copy"],state=archive))
        if source==actual==archive=="matched":
            matched += 1
    # Detect new files, including unindexed GEDCOM, without opening their
    # contents or returning private control names.
    scan = dict(files=set(),issues={},directories={})
    target.boundary["workspace"](dest,scan)
    if scan["issues"]:
        manual.add("review_destination_permissions")
    generated = {"WORKLOG.md","RESEARCH-PLAN.md","CHECKPOINT-DETAILS.md",
                 "registers/search-register.csv","registers/claims-register.csv",
                 "registers/artifact-register.csv","registers/search-log.csv"}
    generated.update(row["registered_copy"] for row in copied if "registered_copy" in row)
    if "handoff_sha256" in receipt:
        generated.add("AGENTS.md")
        try:
            require(target.sha(target.read("AGENTS.md",exact=True))==receipt["handoff_sha256"])
        except (ValueError,OSError):
            destination_changes.append(dict(path="AGENTS.md",state="changed" if "AGENTS.md" in scan["files"] else "missing"))
    derived = receipt.get("derived",[])
    changed_text = set()
    text_coverage = "partial" if any(item["status"]!="ok" for item in derived) else (
        "complete" if derived else "not_assessed")
    for item in derived:
        key = item["destination"]
        if key is None:
            if item["path"] in changed_inputs:
                text_coverage = "partial"
                changed_text.add(item["path"])
            continue
        try:
            require(target.sha(target.read(key,exact=True))==item["sha256"])
        except (ValueError,OSError):
            text_coverage = "partial"
            changed_text.add(key)
            manual.add("verify_derived_text")
            destination_changes.append(dict(path=key,state="changed" if key in scan["files"] else "missing"))
        else:
            generated.add(key)
    if "review" in receipt:
        review = receipt["review"]
        require(isinstance(review,dict) and isinstance(review.get("outputs"),dict))
        repairs = {name for name in review["outputs"] if re.fullmatch(r"repaired-[a-f0-9]{64}\.ged\.data",name)}
        require(set(review["outputs"])-repairs in ({"review.sqlite"},{"review.sqlite","draft.ged"},{"review.sqlite","enriched.ged"}))
        for name,pin in review["outputs"].items():
            key = "krk-"+name
            generated.add(key)
            try:
                require(target.sha(target.read(key,exact=True))==pin)
            except (OSError,ValueError):
                destination_changes.append(dict(path=key,state="changed" if key in scan["files"] else "missing"))
    reported = {row["path"] for row in destination_changes}
    for key in sorted(scan["files"]-generated-reported-{row["destination"] for row in copied}):
        if not any(part.startswith(".") for part in Path(key).parts):
            try:
                r.events["text"](key,r.UNSAFE_CARD)
            except ValueError:
                manual.add("review_private_destination_additions")
            else:
                destination_changes.append(dict(path=key,state="new"))
    store = store_status(target,app)
    index = index_status(target,app)
    if not store["verified"]:
        manual.add("verify_store")
    if not index["verified"]:
        manual.add("verify_index")
    if store["revision"]!=receipt["revision"]:
        manual.add("preserve_newer_versions" if (store["revision"] or 0)>receipt["revision"]
                   else "verify_destination_revision")
    if index["revision"]!=receipt.get("index_revision"):
        manual.add("review_index_revision")
    if source_changes:
        manual.add("review_source_changes")
    if destination_changes:
        manual.add("preserve_destination_changes")
    # A verified transfer is narrower than a completed migration. Allow only
    # documented coverage gaps, never integrity errors or unknown warnings.
    gaps = {"review_exclusions","review_invalid_trees","review_extracted_candidates",
            "review_metadata_only","review_unassigned_registers","review_unassigned_trees",
            "unresolved_local_links"}
    copies_verified = bool(copied and matched==len(copied) and not source_changes
                           and not destination_changes and
                           all(row["reason"] in {"unsupported","invalid_tree","review_unknown_format"}
                               or not move.needs_review(row,history) for row in excluded))
    transfer_verified = copies_verified and manual <= gaps
    # A receipt is user-supplied. Rebuild the summary from the reviewed inputs
    # only when the current source, routing and destination copies still match.
    links,moved = None,[]
    if copies_verified and fresh["sha256"]==receipt["sha256"]:
        _,links,moved = move.predict_links(app,r,dict(copy=expected,complete_registers=complete),resume=True)
    require(initial == (migration_stamp(r),migration_stamp(target)),
            "migration files changed during verification")
    require(target.workspace_id()==receipt["destination_id"] and onboard.source_id(r)==receipt["source_id"]
            and r.reviewed_input(path,digest,"migration receipt",limit=onboard.MAX_CATALOG)==raw,
            "migration inputs changed during verification")
    # A verified notes-only workspace can support place research independently.
    # Never turn that narrower result into a complete register migration.
    place_work_ready = (copies_verified and manual <= gaps | {"no_complete_case"}
                        and store["verified"] and index["verified"])
    if not transfer_verified and not manual:
        manual.add("verify_transfer")
    ready = not manual
    blockers = sorted(manual-gaps)
    if not transfer_verified and not blockers:
        blockers.append("verify_transfer")
    attention = dict(blockers=blockers, deferred=sorted(manual & gaps),
                     unresolved_links=dict(target=len(receipt.get("target_unresolved_links",[])),
                                           initial=receipt.get("inventory_unresolved_links",0),
                                           current=fresh["unresolved_links"]),
                     transfer_blocked=not transfer_verified)
    # Deferred items are optional only for work independent of those materials.
    # Keep every gap in manual_review and the original completion decision.
    local_ready = receipt["case_imported"] and store["verified"] and index["verified"]
    plan = [] if ready else ["preserve_both_folders_and_back_up_destination",
                             "review_exclusions_and_reconcile_newer_versions",
                             "inspect_reconciled_source_and_review_new_digest",
                             "migrate_only_to_a_new_directory","verify_new_receipt"]
    followup = "review_document_links" if links and links["requires_review"] else "complete"
    return dict(schema=1,selected_set=receipt.get("selected_set"),case_imported=receipt["case_imported"],
                ready_scope="transfer_only",document_links=links,relocated_references=moved,
                status="verified" if ready else "partial",ready=ready,
                local_ready=local_ready,local_work_ready=local_ready and transfer_verified and not blockers,
                optional_review=attention["deferred"],
                next_action=followup if ready else plan[0],plan=plan,
                progress=dict(copied=len(copied),matched=matched,excluded=len(excluded)),
                transfer_verified=transfer_verified,place_work_ready=place_work_ready,
                attention=attention,exclusion_summary=exclusion_summary(excluded),
                manual_review=sorted(manual),store=store,index=index,text_coverage=text_coverage,
                text_summary=app.load("onboard_text",r.ROOT).text_summary(derived,changed_text),
                source_changes=source_changes,destination_changes=destination_changes,
                excluded=excluded,excluded_counts=receipt["excluded_counts"],ignored=fresh["ignored"],
                unindexed=receipt.get("unindexed",[]),revision=store["revision"],
                target_unresolved_links=receipt.get("target_unresolved_links",[]),
                inventory_unresolved_links=fresh["unresolved_links"],
                receipt_sha256=digest,source_sha256=fresh["sha256"],
                coverage_complete=False,kinship_verified=False,modified=False)
