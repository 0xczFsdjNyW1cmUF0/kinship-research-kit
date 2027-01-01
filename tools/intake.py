"""Plan and verify a single, isolated first visit. Never run code from a case."""
import argparse
from contextlib import closing, redirect_stdout
import io
import json
import re
from pathlib import Path
from types import SimpleNamespace


def handoff(r,app):
    return app.load("agent_link",r.ROOT).block(r,app.KIT_VERSION)


def document_filter(r,app,index,move):
    extensions = move.NOTES | move.DOCUMENTS | app.load("dispatch",r.ROOT).MEDIA
    skip = (index.SKIP - {"gedcom-working"}) | move.RESERVED | {"unassigned-registers","imported-registers","registers"}
    controls = move.CONTROL | {"worklog","checkpoint-details","research-plan"}
    def allowed(key,tree=False,*,registered_tree=False):
        path = Path(key)
        if (key in r.REGISTERS or path.name.casefold() in r.case_format["TABLES"] or
                r.case_format["private_request"](key) or
                path.stem.casefold() in controls or
                path.name.casefold() in r.boundary["POLICY_NAMES"] or
                any(p.startswith(".") or (p.casefold() in skip and not (registered_tree and tree and p=="originals")) for p in path.parts)):
            return False
        ext = path.suffix.casefold()
        return tree or ("gedcom-working" not in path.parts and
                (ext in extensions or (path.parts[0]=="imported-documents" and ext==".data")))
    return allowed


def artifact_pins(r,row):
    snapshot = r.case_format["source_snapshot"](row)
    if snapshot is None:
        yield row.get("local_path"),row.get("sha256","").strip().lower()
    elif "file" in snapshot:
        yield snapshot["file"],snapshot["sha256"]
    yield from components(row) or ()


def components(row):
    """Parse a trailing, fully pinned list. Never open a path from prose."""
    notes = row.get("access_notes","").strip()
    marker = "Каждый SHA-256 относится только к указанному файлу."
    if marker in notes:
        if notes.count(marker)!=1:
            return None
        notes = notes.partition(marker)[2].strip()
    elif "|" not in notes or "[" not in notes:
        return []
    elif ". " in notes.partition(" | ")[0]:
        return None
    entries = notes.split(" | ")
    if len(entries)<2:
        return None
    result = []
    for entry in entries:
        match = re.fullmatch(r"([^|\[\]\\:\r\n]+) \[([a-fA-F0-9]{64})\]",entry)
        if not match:
            return None
        name,digest = match.groups()
        if (not name.isprintable() or name!=name.strip() or name.startswith("~")
                or any(not part or part.startswith(".") or part.casefold()=="originals"
                       for part in name.split("/"))):
            return None
        result.append((name,digest.lower()))
    return result if len({k for k,_ in result})==len(result) else None


def _scan(r):
    scan = dict(files=set(),issues={},directories={})
    r.boundary["workspace"](r.ROOT,scan)
    if scan["issues"]:
        raise ValueError("incomplete material inventory")
    return scan


def catalog_filter(r,app):
    """Fixed policy for one inventory pass. Holds no permissions, paths or hashes."""
    return document_filter(r,app,app.load("local_index",r.ROOT),app.load("onboard_move",r.ROOT))


def _pinned(r,app,scan,rows,tree,compare,*,allowed=None):
    """Match only explicitly pinned files, never expand a sibling case."""
    allowed = allowed or catalog_filter(r,app)
    pins = set()
    for _,row in rows:
        pins.update(artifact_pins(r,row))
    for pin in (tree,*(compare or ())):
        if pin and not allowed(pin[0],tree=Path(pin[0]).suffix.casefold()==".ged"):
            raise ValueError("use a working copy")
    if compare:
        pins.update(map(tuple,compare))
    if tree:
        if Path(tree[0]).suffix.casefold()!=".ged":
            raise ValueError("expected GEDCOM")
        pins.add(tuple(tree))
    wanted = {k for k,d in pins if k in scan["files"] and re.fullmatch("[0-9a-f]{64}",d)
              and allowed(k,tree=Path(k).suffix.casefold()==".ged",registered_tree=True)}
    for key in wanted:
        r.events["text"](key,r.UNSAFE_CARD)
    return wanted


def _select(hashes,wanted,tree):
    result = {k:hashes[k] for k in sorted(wanted)}
    if tree and result.get(tree[0])!=tree[1]:
        raise ValueError("selected tree unavailable or changed")
    return result


def registered(r,app,rows,tree=None,compare=None):
    wanted = _pinned(r,app,_scan(r),rows,tree,compare)
    return _select(r.verified_digests(wanted),wanted,tree)


def scope(r,app,*,scan=None,reviewed_copies=(),allowed=None):
    """Hash only local regular files from the protected inventory, never locators."""
    sync = app.load("register_sync",r.ROOT)
    if scan is None:
        scan = _scan(r)
    markers = {".toolkit-v1",".research-store",".research-archive",".local-index"}
    sync.isolated(r.ROOT,markers)
    if scan["issues"] or any(p!=r.ROOT and names & markers for p,names in scan["names"].items()):
        raise ValueError("incomplete or nested document inventory")
    roots = r.case_format["other_roots"](scan["files"],trees=False)
    if Path(".") in roots:
        raise ValueError("ambiguous register layout")
    redacted = 0
    documents,trees = [],[]
    allowed = allowed or catalog_filter(r,app)
    for key in scan["files"]:
        path = Path(key)
        if r.boundary["RECOVERY_BUNDLE"].fullmatch(path.parts[0]) and key not in reviewed_copies:
            continue
        if roots and (path in roots or not roots.isdisjoint(path.parents)):
            continue
        try:
            r.events["text"](key,r.UNSAFE_CARD)
        except ValueError:
            redacted += 1
            continue
        if path.suffix.casefold()==".ged" and allowed(key,tree=True):
            trees.append(key)
        elif allowed(key):
            documents.append(key)
    return dict(documents=set(documents),trees=set(trees),redacted=redacted,foreign_cases=len(roots))


def catalog(r,app):
    return catalog_and_pins(r,app,[])[0]


def catalog_and_pins(r,app,rows,tree=None,compare=None,*,scan=None,case_only=False,allowed=None):
    """Share one scan and one byte check inside a single inventory pass.

    Explicit and registered files do not expand the active case's catalog.
    No names or digests are retained for the closing pass.
    """
    if scan is None:
        scan = _scan(r)
    recovered = set()
    register = "registers/artifact-register.csv"
    if register in scan["files"] and any(k.startswith("recovered-") for k in scan["files"]):
        for _,row in r.boundary["register_records"]("artifacts",r.read(register,exact=True)):
            for key,digest in artifact_pins(r,row):
                if key and r.boundary["RECOVERY_BUNDLE"].fullmatch(key.partition("/")[0]) and (
                        re.fullmatch("[a-f0-9]{64}",digest)):
                    recovered.add(key)
    allowed = allowed or catalog_filter(r,app)
    selection = scope(r,app,scan=scan,reviewed_copies=recovered,allowed=allowed)
    wanted = _pinned(r,app,scan,rows,tree,compare,allowed=allowed) if rows or tree or compare else set()
    # Research packets may never grant access to another case. Only the
    # separate material recovery flow can review an explicitly pinned copy.
    if case_only and wanted and selection["foreign_cases"]:
        foreign=r.case_format["other_roots"](scan["files"],trees=False)
        if any(path in foreign or not foreign.isdisjoint(path.parents) for path in map(Path,wanted)):
            raise ValueError("registered outside case")
    documents,trees = selection["documents"],selection["trees"]
    empty = r.sha(b"")
    try:
        hashes = r.verified_digests(documents | trees | wanted)
    except r.InventoryRefusal as exc:
        exc.stage="inventory"
        # A registered reference can point outside the case. Never reveal its path.
        if exc.key in documents or exc.key in trees:
            exc.local_path=exc.key
        raise
    selection.update(documents={k:v for k,v in hashes.items() if k in documents and v!=empty},
                     trees={k:v for k,v in hashes.items() if k in trees})
    return selection,_select(hashes,wanted,tree)


def restrict(r,app,scan,group,existing,*,ranking=False,tree=None,registered_only=False,defer_tree=False):
    """Confine an isolated export to its case, including on receipt recheck."""
    groups = app.load("register_sync",r.ROOT).groups_from_scan(r,scan)
    if scan["issues"] or not r.case_format["REQUIRED"].issubset(groups.get(group,())):
        raise ValueError("incomplete isolated case")
    if existing and group=="registers" and not ranking:
        with closing(r.connect(r.DB)) as db:
            db.execute("begin")
            with redirect_stdout(io.StringIO()):
                r.verify_snapshot(db,True)
            if r.extended_format(db):
                _,pending,_ = app.load("search_once",r.ROOT).project(db,r,r.case_format["stored"](db))
                if pending:
                    raise ValueError("export pending search events before isolating active registers")
        # First use of a WAL database may create reader sidecars after
        # discovery. Count the resulting files consistently on both passes.
        for suffix in ("-wal","-shm"):
            path = Path(str(r.DB)+suffix)
            if path.exists():
                scan["files"].add(path.relative_to(r.ROOT).as_posix())
    base = app.load("onboard_move",r.ROOT).root_of
    root = base(group)
    foreign = [p for p in r.case_format["other_roots"](scan["files"],group,trees=False) if p.is_relative_to(root)]
    only_csv = root in foreign or (existing and root==Path("."))
    # An older copy of the registers may surround the actual document archive.
    # Never expand that case. An explicit opt-in can select the exact bytes
    # referenced by the root register and one separately reviewed working tree.
    additional = {}
    if registered_only:
        if existing or group!="registers" or only_csv:
            raise ValueError("use --registered with the incoming root registers only")
        raw = r.read("registers/artifact-register.csv",exact=True)
        records = list(r.boundary["register_records"]("artifacts",raw))
        pins = set()
        for _,row in records:
            pins.update(artifact_pins(r,row))
        outside = {k for k,h in pins if k in scan["files"] and re.fullmatch("[0-9a-f]{64}",h)
                   and any(Path(k).is_relative_to(p) for p in foreign)}
        actual = registered(r,app,records)
        additional = {k:actual[k] for k in sorted(outside) if k in actual and (k,actual[k]) in pins}
        if tree and tree in scan["files"] and any(Path(tree).is_relative_to(p) for p in foreign):
            allowed = document_filter(r,app,app.load("local_index",r.ROOT),app.load("onboard_move",r.ROOT))
            if not tree.lower().endswith(".ged") or not allowed(tree,tree=True):
                raise ValueError("select a working GEDCOM")
            r.events["text"](tree,r.UNSAFE_CARD)
            additional.update(r.verified_digests([tree]))
    # A nested folder in a live installation can contain a whole older
    # installation. Keep direct materials, standard subfolders and exact
    # artifact locators only. Other trees remain inventoried for review.
    locators = set()
    if existing and not only_csv:
        raw = r.read((Path(group)/"artifact-register.csv").as_posix(),exact=True)
        links = app.load("relink",r.ROOT)
        for _,row in r.boundary["register_records"]("artifacts",raw):
            locators.update(k for k in links.references(row.get("source_url_or_path","")) if k)
            locators.update(row.get(k,"") for k in ("local_path","source_url_or_path"))
    trees = {}
    validator = app.load("validate_gedcom",r.ROOT)
    reserved = (app.load("local_index",r.ROOT).SKIP-{"gedcom-working","originals"}
                | app.load("onboard_move",r.ROOT).RESERVED)
    journal = r.case_format["request_path"](scan["files"],group)
    # The optional books are case documents. Include them in a registers-only
    # transfer only where the same case exchange would own the exact path.
    boundaries = r.case_format["other_roots"](scan["files"],group)
    books = {(root/name).as_posix() for name in r.case_format["BOOK_FILES"]
             if boundaries.isdisjoint((root/name).parents)}
    def include(key):
        path = Path(key)
        ancestry = path.parts[:-1] if path.name==".krk-collection.json" else path.parts
        if any(part.startswith(".") or part.casefold() in reserved for part in ancestry):
            return False
        if path.parent.as_posix()==group and path.name in groups[group]:
            return True
        if key==journal or key in books:
            return True
        if key in additional:
            return True
        if only_csv or not path.is_relative_to(root) or any(path.is_relative_to(p) for p in foreign):
            return False
        if not existing:
            return True
        rel = path.relative_to(root)
        if path.suffix.casefold()==".ged" and not any(p.startswith(".") for p in path.parts):
            try:
                r.events["text"](key,r.UNSAFE_CARD)
                if (r.ROOT/key).lstat().st_size>128*1024**2:
                    raise ValueError("large tree")
                body = r.read(key,exact=True)
            except (OSError,ValueError):
                return False
            try:
                fields = validator.validated_fields(body)
                people = sum(tag=="INDI" and level==0 for level,_,tag,_ in fields)
            except ValueError:
                people = None
            trees[key] = dict(sha256=r.sha(body),people=people,valid=people is not None)
            return key==tree
        return len(rel.parts)==1 or rel.parts[0] in {"sources","photos"} or rel.as_posix() in locators
    if defer_tree:
        deferred = outside_trees(r,app,scan,additional)
    outside = len(scan["files"])
    scan["files"] = {key for key in scan["files"] if include(key)}
    valid = [key for key,info in trees.items() if info["valid"]]
    if tree is None and len(valid)==1:
        scan["files"].add(valid[0])
    scan["names"] = {p:n for p,n in scan["names"].items() if ".krk-collection.json" in n and include((p/".krk-collection.json").relative_to(r.ROOT).as_posix())}
    scope = dict(source_has_store=existing,registers_only=only_csv,tree_inventory=trees,
                 selected_material_scope="direct_standard_and_referenced" if existing else "case_folder",
                 outside_files=outside-len(scan["files"]),history_transferred=False)
    if defer_tree:
        scope["deferred_tree_scope"] = deferred
    if registered_only:
        scope.update(include_registered=True,additional_pins=additional,requested_tree=tree)
    return scope


def rank(r,app,groups,scan,existing,selected=None):
    boundaries = app.load("register_sync",r.ROOT).groups_from_scan(r,scan)
    result = app.load("case_choice",r.ROOT).choose(r,groups,scan,selected=selected,boundaries=boundaries)
    winner = result["selected_group"]
    if winner is None:
        return result
    best = next(x for x in result["candidates"] if x["directory"]==winner)
    peers = [x for x in result["candidates"] if x["eligible"] and
             x["csv_sha256"]==best["csv_sha256"] and x["documents"]==best["documents"]]
    if len(peers)>1:
        onboard = app.load("onboard",r.ROOT)
        media = app.load("dispatch",r.ROOT).MEDIA
        skip = app.load("local_index",r.ROOT).SKIP | app.load("onboard_move",r.ROOT).RESERVED
        controls = r.boundary["POLICY_NAMES"]
        material_sets = []
        for item in peers:
            scoped = scan.copy()
            info = restrict(r,app,scoped,item["directory"],existing,ranking=True)
            base = app.load("onboard_move",r.ROOT).root_of(item["directory"])
            keys = {key for key in scoped["files"] if onboard.classification(Path(key),r.case_format["TABLES"],media,skip,controls)
                    in {"tree","document","media","note"}} | set(info["tree_inventory"])
            item["material_candidates"] = len(keys)
            material_sets.append((item,base,keys))
        size = max(len(keys) for _,_,keys in material_sets)
        winners = [(item,base,keys) for item,base,keys in material_sets if len(keys)==size]
        if len(winners)>1:
            digests = [{Path(key).relative_to(base).as_posix():digest for key,digest in r.verified_digests(keys).items()}
                       for _,base,keys in winners]
            if any(d!=digests[0] for d in digests):
                result.update(selected_group=None,selection_reason="ambiguous_materials")
                return result
        result["selected_group"] = winners[0][0]["directory"]
        if len(winners)<len(peers):
            result["selection_reason"] = "more_materials"
    return result


def outside_trees(r,app,scan,included):
    """Count eligible filenames across case boundaries. Do not read or name those files."""
    move = app.load("onboard_move",r.ROOT)
    roots = {move.root_of(group) for group in app.load("register_sync",r.ROOT).groups_from_scan(r,scan)
             if group!="registers"}
    counts = dict(outside_scope=0,registered_digests_checked=0)
    if not roots or Path(".") in roots:
        return counts
    allowed = document_filter(r,app,app.load("local_index",r.ROOT),move)
    for key in scan["files"]:
        if not key.lower().endswith(".ged") or not allowed(key,tree=True):
            continue
        if not any(parent in roots for parent in Path(key).parents):
            continue
        try:
            r.events["text"](key,r.UNSAFE_CARD)
        except ValueError:
            continue
        counts["outside_scope"] += 1
        counts["registered_digests_checked"] += int(key in included)
    return counts


def brief(report,local):
    """Allowlist operational totals. Never echo input strings or paths."""
    result = {k:report[k] for k in ("schema","ready","local_ready","cards_v2","revision","next_action",
              "local_work_ready","transfer_verified","optional_review","place_work_ready","register_inventory",
              "network_authorized","coverage_complete","kinship_verified","selection_reason","plan_sha256",
              "source_has_store","catalog_documents","catalog_records","catalog_trees","tree_review") if k in report}
    if "candidates" not in report:
        return result
    candidates = report["candidates"]
    selected = next((x for x in candidates if x["directory"]==report["selected_group"]),None)
    result.update(candidates=len(candidates),eligible=sum(x["eligible"] for x in candidates))
    if report.get("selection_reason")=="unique_flat_set":
        result.update(candidates=1,eligible=1,rows=report["rows"])
    if selected:
        result.update(rows=sum(selected["rows"].values()),copies=len(selected["copies"]),
                      references_valid=selected["references_valid"])
    data = report.get("preview",{})
    if "biography" in data:
        result["biography"] = data["biography"]
    scope = data.get("isolation",{})
    result.update(plan=data.get("plan"),strategy=data.get("strategy"),outside_files=scope.get("outside_files"),
                  registers_only=scope.get("registers_only"),history_transferred=False,
                  trees=data.get("trees"),tree_selection_pending=data.get("tree_selection_pending","select_tree" in data["blockers"] if "blockers" in data else None))
    if report["next_action"]=="review_then_apply":
        result["append_argv"] = ["--apply",report["plan_sha256"]]
    state = report.get("migration",{})
    if state:
        if "relationships" in state:
            details = state["relationships"]
            result["relationships"] = {k:details[k] for k in ("corrected","reversed")}
        result.update(link_summary=state.get("link_summary"),metadata_only=state.get("metadata_only"),
                      document_links=state.get("document_links"),ready_scope=state.get("ready_scope"),
                      text_summary=state.get("text_summary"),
                      progress=state.get("progress"),migration_status=state.get("status"),
                      receipt_sha256=state.get("receipt_sha256"),
                      store_verified=state.get("store",{}).get("verified",False),
                      index_verified=state.get("index",{}).get("verified",False),
                      unindexed=len(state["unindexed"]) if "unindexed" in state else None,
                      unresolved_links=len(state["target_unresolved_links"]) if "target_unresolved_links" in state else None)
    if "local_evidence" in report:
        result["local_evidence"] = local.brief(report["local_evidence"])
        result["destination_argv"] = (["project","open","--brief","--json"]
                                      if report["next_action"]=="review_document_links" else
                                      ["local-first","--with-document","--brief","--json"])
    return result


def main(args,r,app,recheck,policy_sha256=None):
    parser = argparse.ArgumentParser(prog="start",allow_abbrev=False,
        description="Preview one case. Use --into NEW to isolate a copy even from an existing workspace.")
    parser.add_argument("--json",action="store_true",required=True)
    parser.add_argument("--into",type=app.checked_path)
    parser.add_argument("--apply")
    parser.add_argument("--brief",action="store_true",help="only operational counts, status and review digests")
    parser.add_argument("--group")
    parser.add_argument("--tree")
    parser.add_argument("--registered",action="store_true")
    parser.add_argument("--defer-excluded-tree",action="store_true",
                        help="review a partial transfer without trees from other scopes")
    a = parser.parse_args(args)
    if a.defer_excluded_tree and (not a.into or a.tree):
        parser.error("defer excluded trees only with --into and without --tree")
    if a.apply and not a.into:
        parser.error("--apply requires --into")
    report = dict(schema=1,ready=False,local_ready=False,network_authorized=False,
                  kinship_verified=False,coverage_complete=False)
    def finish(action,argv=None,code=2):
        recheck()
        report.update(next_action=action,next_argv=argv)
        output = brief(report,app.load("local_first",r.ROOT)) if a.brief else report
        if action=="review_then_apply":
            output["before_apply"] = "capture_private_json_even_on_exit_2_keep_receipt_sha256_separately"
        state = report.get("migration",{})
        if state.get("destination_created") and state.get("receipt_sha256"):
            output.update(receipt_sha256=state["receipt_sha256"],destination_created=True,
                          preserve_original_and_destination=True,
                          receipt_action="save_pin_separately_then_project_resume_from_source")
            if code==2:
                output["exit_reason"] = ("migrated_local_review_pending" if report["local_ready"]
                                         else "destination_created_verification_pending")
        print(json.dumps(output,sort_keys=True))
        return code
    recheck()
    if a.into and app.load("skill_changes",r.ROOT).protected_output(a.into,app):
        return finish("choose_destination_outside_skill")
    sync = app.load("register_sync",r.ROOT)
    scan,existing,groups = sync.discover(r,app)
    report["register_inventory"] = sync.overview(scan,groups)
    if a.group is not None and a.group not in groups:
        return finish("select_or_repair_case",["start","--json","--group","DIRECTORY"])
    selection = rank(r,app,groups,scan,existing,a.group)
    group = a.group if a.group is not None else selection["selected_group"]
    report.update(selection,selected_group=group,source_has_store=existing)
    if a.group is not None:
        report["selection_reason"] = "explicit"
    if groups and not any(x["eligible"] and x["directory"]==group for x in selection["candidates"]):
        return finish("select_or_repair_case",["start","--json","--group","DIRECTORY"])
    if existing and not groups:
        return finish("preserve_existing_store",["store","status"])
    if a.into:
        app.load("onboard",r.ROOT).checked_output(str(a.into),r,app)
    options = ["--json"]
    if group is not None:
        options += ["--group",group]
    if a.tree:
        options += ["--tree",a.tree]
    if a.registered:
        if a.group!="registers":
            parser.error("--registered requires --group registers")
        options.append("--registered")
    public_options = options[1:]
    onboard = app.load("onboard",r.ROOT)
    def invoke(extra):
        with redirect_stdout(io.StringIO()) as stream:
            code = onboard.main(options+extra,r,app,recheck,isolate=bool(groups),selective=True,
                                defer_tree=a.defer_excluded_tree)
        return code or 0,json.loads(stream.getvalue())
    code,preview = invoke([])
    if not groups and preview.get("unique_flat_set") and preview["blockers"]==["review_register_sets"]:
        proposal, = preview["register_sets"]
        options.extend(["--register-set",proposal["id"]])
        code,preview = invoke([])
        report.update(selection_reason="unique_flat_set",rows=proposal["rows"])
    trees = preview.get("isolation",{}).get("tree_inventory",{})
    if trees and not preview["selected_tree"]:
        preview.update(strategy="review_only",tree_selection_pending=True,
                       trees=len(trees),tree_paths=sorted(trees))
        report["tree_options"] = [["start","--json","--group",group,"--tree",key]+
                                  (["--registered"] if a.registered else [])
                                  for key in sorted(trees) if trees[key]["valid"]]
    if not existing and group=="registers" and not a.tree and not preview.get("selected_tree"):
        outside = outside_trees(r,app,scan,preview.get("isolation",{}).get("additional_pins",{}))
        if outside["outside_scope"]:
            if a.defer_excluded_tree and outside!=preview["isolation"]["deferred_tree_scope"]:
                return finish("recheck_excluded_tree_scope")
            preview.update(tree_selection_pending=True,strategy="review_only")
            report["tree_review"] = dict(**outside,selected=False,working_tree_verified=False,
                contents_checked=outside["registered_digests_checked"]==outside["outside_scope"],
                external_pins_requested=a.registered,
                defer_with_registered_options=["--group","registers","--registered","--defer-excluded-tree"],
                next_action="review_excluded_tree" if a.defer_excluded_tree else "review_tree_before_transfer",
                preview_options=["--group","registers","--registered","--tree","REVIEWED_RELATIVE_PATH"],
                defer_options=["--group","registers",*(["--registered"] if a.registered else []),"--defer-excluded-tree"],
                deferred=a.defer_excluded_tree)
    report.update(preview=preview)
    if not preview["ready_to_migrate"] and "overlap" not in preview:
        return finish(preview["next_action"],["onboard","--json"],code or 2)
    if not a.into:
        return finish("choose_new_destination",["start","--json","--into","NEW_DIRECTORY"]+public_options,0)
    # Do not recommend applying a reduced scope while asking the agent to
    # select a tree. Crossing case boundaries still requires a reviewed path.
    if report.get("tree_review") and not a.defer_excluded_tree:
        return finish("review_tree_before_transfer",
                      ["start","--json","--into",str(a.into),*report["tree_review"]["preview_options"]],
                      2 if a.apply else 0)
    if a.defer_excluded_tree and not report.get("tree_review"):
        return finish("recheck_excluded_tree_scope")
    pin = r.sha(onboard.encode([str(a.into),selection,a.group,a.tree,preview["plan_sha256"],
                                preview.get("plan",{}).get("relationships")]))
    if a.defer_excluded_tree:
        pin = r.sha(onboard.encode([pin,"defer_excluded_tree",report["tree_review"]["outside_scope"]]))
    if policy_sha256 is not None:
        pin = r.sha(json.dumps([pin,policy_sha256]).encode())
    report["plan_sha256"] = pin
    if a.apply is None:
        argv = ["start","--json","--into",str(a.into),"--apply",pin]
        if a.group is not None:
            argv += ["--group",group]
        if a.tree:
            argv += ["--tree",a.tree]
        if a.registered:
            argv.append("--registered")
        if a.defer_excluded_tree:
            argv.append("--defer-excluded-tree")
        return finish("review_then_apply",argv,0)
    if pin!=a.apply:
        return finish("stale_plan")
    code,status = invoke(["--auto",str(a.into),preview["plan_sha256"]])
    report.update(migration=status, catalog_sha256=status.get("catalog_sha256"),
                  catalog_records=status.get("catalog_records",0))
    if status.get("destination_created"):
        report["place_work_ready"] = bool(status.get("place_work_ready"))
    if not status.get("destination_created") or not status.get("case_imported"):
        return finish(status.get("next_action","review_migration"),code=code)
    target = app.load("research",a.into)
    settings = ["--workspace",str(a.into)]
    if not status.get("store",{}).get("verified") or not status.get("index",{}).get("verified"):
        return finish("check_migration",settings+["case","readiness","--json"])
    with redirect_stdout(io.StringIO()) as out:
        target.case_format["run"](["readiness","--json"],target,app)
    state = json.loads(out.getvalue())
    inventory = catalog(target,app)
    report.update(cards_v2=state["cards_v2"],revision=state["revision"],
                  catalog_documents=len(inventory["documents"]),catalog_trees=len(inventory["trees"]))
    if inventory["trees"] and not status.get("catalog_sha256"):
        return finish("rebuild_catalog")
    if target.read("AGENTS.md",exact=True)!=handoff(target,app):
        return finish("review_agent_setup")
    def check():
        recheck()
        if target.read(app.MARK,exact=True)!=app.manifest(target):
            raise ValueError("destination changed")
    probe = app.load("local_first",a.into).run(
        SimpleNamespace(claim=None,limit=5,offset=0),target,SimpleNamespace(load=app.load,recheck=check))
    report.update(local_ready=state["ready"],ready=status["ready"] and state["ready"],
                  local_work_ready=bool(state["ready"] and status["local_work_ready"]),
                  transfer_verified=status["transfer_verified"],optional_review=status["optional_review"],
                  local_evidence=probe)
    if (status.get("document_links") or {}).get("requires_review"):
        return finish("review_document_links",settings+["project","open","--json"],code)
    return finish("review_local_evidence",settings+["local-first","--with-document","--json"],code)
