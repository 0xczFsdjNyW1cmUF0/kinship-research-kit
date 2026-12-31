"""Plan one case import or version changed skill registers in place."""
import argparse
from contextlib import closing, redirect_stdout
import io
import json
import os
import tempfile
from pathlib import Path


def isolated(root,markers):
    if any(os.path.lexists(p/m) for p in root.parents for m in markers):
        raise ValueError("nested workspace")


def discover(r, app, *, include=(), include_archives=False):
    root = r.ROOT
    scan = dict(files=set(), issues={}, directories={})
    r.boundary["workspace"](root, scan)
    markers = {app.MARK, ".research-store", ".research-archive", ".local-index"}
    isolated(root,markers)
    if scan["issues"] or any(p != root and names & markers for p, names in scan["names"].items()):
        raise ValueError("incomplete scan or nested workspace")
    existing = os.path.lexists(root/app.MARK)
    if existing:
        if r.read(app.MARK, exact=True) != app.manifest(r):
            raise ValueError("baseline changed")
    elif scan["names"][root] & markers:
        raise ValueError("partial workspace")
    all_groups = groups_from_scan(r,scan)
    # Keep unknown spellings as boundaries and visible omissions. Never report
    # complete preservation after silently skipping one of their files.
    unusual = {k.rpartition("/")[0] or "." for k in scan["files"]
               if k.rpartition("/")[2].casefold() in r.case_format["TABLES"]
               and k.rpartition("/")[2] not in r.case_format["TABLES"]
               and not ignored_group(Path(k))}
    for key in unusual:
        r.events["text"](key,r.UNSAFE_CARD)
        all_groups.pop(key,None)
    reserved = app.load("onboard_move",root).RESERVED | app.load("local_index",root).SKIP
    held = {key:reserved.intersection(p.casefold() for p in Path(key).parts) for key in all_groups}
    eligible = sorted(k for k,parts in held.items() if parts and parts <= {"skills","before"})
    scan["eligible_archives"] = eligible
    if include_archives:
        if include:
            raise ValueError("choose exact groups or eligible archive inventory")
        include = eligible
    if len(include)!=len(set(include)) or any(not held.get(k) or held[k]-{"skills","before"} for k in include):
        raise ValueError("select an exact eligible archived register group")
    # Keep every boundary in the scan, including those not eligible for reading.
    groups = {k:v for k,v in all_groups.items() if not held[k] or k in include}
    scan["held_groups"] = sorted((all_groups.keys()-groups.keys())|unusual)
    scan["unusual_groups"] = len(unusual)
    scan["excluded_groups"] = len(scan["held_groups"])
    scan["included_archives"] = sorted(include)
    return scan, existing, groups


def overview(scan, groups):
    """Keep archived groups visible even when their contents have not been opened."""
    eligible = len(scan["eligible_archives"])
    return dict(total=len(groups)+scan["excluded_groups"], selected=len(groups),
                eligible_archives=eligible, excluded=scan["excluded_groups"],
                archive_contents_selected=len(scan["included_archives"]),
                noncanonical=scan["unusual_groups"],
                preview_argv=["sync-registers","--all","--json","--brief",
                              *(["--include-archives"] if eligible else []),"--into","NEW_DIRECTORY"])


def ignored_group(path):
    return any(part.startswith(".") or part.casefold() in
               {"work-tmp", "discard", "originals", "gedcom-working", "__pycache__"}
               for part in path.parts)


def groups_from_scan(r,scan):
    groups = {}
    for key in sorted(scan["files"]):
        if key.rpartition("/")[2] not in r.case_format["TABLES"]:
            continue
        path = Path(key)
        if ignored_group(path):
            continue
        r.events["text"](key, r.UNSAFE_CARD)
        groups.setdefault(path.parent.as_posix(), []).append(path.name)
    return groups


def main(args, r, app, recheck, policy_sha256=None, discovery=None, verified_case=None):
    parser = argparse.ArgumentParser(prog="sync-registers", allow_abbrev=False)
    parser.add_argument("--json", action="store_true", required=True)
    parser.add_argument("--group")
    parser.add_argument("--all", action="store_true", help="isolate register groups, convert recognized legacy logs and compare local archived rows")
    parser.add_argument("--brief", action="store_true", help="only counts, plan and verification pins, no source paths")
    parser.add_argument("--include-archives", action="store_true",
                        help="include all eligible register files under skills/ and before/ after scope review")
    parser.add_argument("--include-group", action="append", default=[], metavar="DIRECTORY",
                        help="include one explicitly reviewed register directory under skills/ or before/")
    parser.add_argument("--recover-from", metavar="DIRECTORY",
                        help="stage matching material from one reviewed historical case separately")
    parser.add_argument("--verify", metavar="RECEIPT_SHA256")
    parser.add_argument("--into", type=app.checked_path)
    parser.add_argument("--apply")
    parser.add_argument("--author", default="register-sync")
    opt = parser.parse_args(args)
    if opt.all:
        if (opt.group is not None or not opt.into or opt.author!="register-sync"
                or opt.include_archives and opt.include_group
                or opt.apply is not None and opt.verify is not None):
            parser.error("use --all --into DIR with at most one of --apply and --verify")
        return app.load("register_groups",r.ROOT).main(opt,r,app,recheck)
    if opt.verify is not None or opt.include_group or opt.recover_from is not None or opt.include_archives or opt.brief:
        parser.error("--verify , --include-group and --recover-from require --all")
    report = dict(schema=1, ready=False, written=False, kinship_verified=False, plan_sha256=None)

    def finish(action, code=2):
        report["next_action"] = action
        print(json.dumps(report, sort_keys=True))
        return code

    root = r.ROOT
    fmt = r.case_format
    recheck()
    if discovery is not None:
        if opt.apply is not None or opt.into or opt.group!="registers":
            raise ValueError("fresh discovery required")
        scan, existing, groups = discovery
    else:
        scan, existing, groups = discover(r, app)
    selected = opt.group
    if selected is None and len(groups) == 1:
        selected = next(iter(groups))
    report.update(groups=[dict(directory=k, missing=sorted(fmt["REQUIRED"].difference(v)))
                          for k, v in groups.items()], selected_group=selected)
    if selected not in groups:
        return finish("select_group" if groups else "locate_registers")
    if not fmt["REQUIRED"].issubset(groups[selected]):
        return finish("complete_group")
    active = existing and selected == "registers"
    report["mode"] = "store_import" if active else "case_import"
    if active:
        if opt.into:
            return finish("use_backup_to_preserve_history")
        r.check_author(opt.author)
        with closing(r.connect(r.DB)) as db:
            snapshot = r.session_stamp(db) if verified_case else None
            drift = r.drift(db, scan)
            report.update(cards_v2=r.extended_format(db), revision=drift["revision"], drift=drift["counts"], author=opt.author)
            if drift["state"] == "clean":
                stored = fmt["stored"](db)
                fmt["audit"](stored, r.boundary)
                observations=[]
                if report["cards_v2"]:
                    flags=list(r.review["scan_rows"](db,observations=observations))
                    pending,holds = app.load("search_once",root).read_status(db,r,stored,flags)
                    report["pending_search_exports"] = pending
                    if holds:
                        report.update(blocked_searches=len(holds),reading_queue_argv=["scan-review","queue","--json"])
                report["registers_ready"] = True
                if not report["cards_v2"]:
                    return finish("backup_then_restore_cards_v2")
                if verified_case and opt.apply is None:
                    # Only this still-open, clean transaction may be shared. A
                    # concurrent commit, file swap or sidecar change invalidates it.
                    if not db.in_transaction or r.revision(db)!=report["revision"]:
                        raise ValueError("revision changed")
                    verified_case(db,stored,report["revision"],observations)
                if not r.review["scans_unchanged"](observations):
                    return finish("inventory_changed")
                if verified_case and opt.apply is None:
                    db.check_paths()
                    db.rollback()
                    if snapshot!=r.session_stamp(db):
                        report["revision"]=r.revision(db)
                        return finish("revision_changed")
                if report.get("blocked_searches"):
                    return finish("human_reading_required")
                report["ready"] = True
                return finish("case_audit", 0) if opt.apply is None else finish("stale_plan")
            eligible = {"registers/"+n for n in fmt["TABLES"]} | {fmt["REQUESTS"]}
            if not drift["manifest"] or any(e["path"] not in eligible for e in drift["entries"]):
                return finish("review_store_drift")
            if app.load("link_repair", root).interrupted(r, db):
                return finish("resume_or_rollback_with_saved_repair_pin")
            approved = [(e["path"], e["sha256"]) for e in drift["entries"]]
            report["approved_sha256"] = dict(approved)
            db.rollback()
            with redirect_stdout(io.StringIO()) as out:
                r.ingest(db, opt.author, report["revision"], approved, preview=True)
            report["preview"] = json.loads(out.getvalue())
            if report["preview"]["loss_sha256"]:
                return finish("review_store_import_loss")
            identity = r.workspace_id()
    else:
        target = opt.into
        if not target:
            return finish("choose_new_destination")
        if (os.path.lexists(target) or root in target.parents or target in root.parents
                or any(os.path.lexists(p/m) for p in target.parents
                       for m in (app.MARK, ".research-store", ".local-index", ".research-archive"))):
            return finish("choose_new_destination")
        r.boundary["location"](target)
        source = root/selected
        # A conventional registers/ folder belongs to its parent case. Never
        # include documents from the enclosing Kit or a second flat group.
        if source.name == "registers" and source != root and source.parent.relative_to(root).as_posix() not in groups:
            source = source.parent
        # A flat group sharing its root with another layout has no
        # unambiguous case documents. Export just its reviewed register bytes.
        nested = (source/"registers").relative_to(root).as_posix()
        csv_only = existing or (nested in groups and source == root/selected)
        if csv_only:
            files = {name:r.read((Path(selected)/name).as_posix(), exact=True)
                     for name in groups[selected]}
            journal = fmt["request_path"](scan["files"],selected)
            if journal:
                files[fmt["REQUESTS"]] = r.read(journal,exact=True)
            counts = fmt["audit"](files, r.boundary)
            excluded = []
            digest = r.sha(json.dumps(["", {k:r.sha(v) for k,v in files.items()}, []],
                                      sort_keys=True).encode())
            report.update(scope="registers_only", other_materials_included=False)
        else:
            files, counts, excluded, digest = fmt["scan"](source, app.load, r.boundary, app.check_folder)
            report["scope"] = "recognized_case_files"
        for key in excluded:
            r.events["text"](key, r.UNSAFE_CARD)
        report.update(cards_v2=True, rows=counts, included={k:r.sha(v) for k,v in files.items()},
                      excluded=excluded, case_sha256=digest, import_preserves_store_history=False,
                      target_sha256=r.sha(str(target).encode()))
        identity = app.load("onboard", root).source_id(r)

    pin = r.sha(json.dumps([identity, report], sort_keys=True).encode())
    if policy_sha256 is not None:
        pin = r.sha(json.dumps([pin,policy_sha256]).encode())
    report["plan_sha256"] = pin
    if opt.apply is None:
        return finish("review_then_apply", 0)
    if opt.apply != pin:
        return finish("stale_plan")
    recheck()
    with redirect_stdout(io.StringIO()):
        if active:
            with closing(r.connect(r.DB, write=True)) as db:
                committed = r.ingest(db, opt.author, report["revision"], approved)
        else:
            r = app.load("research", target)
            if csv_only:
                with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                    for name, raw in files.items():
                        (Path(tmp)/name).parent.mkdir(parents=True,exist_ok=True)
                        app.write_new(Path(tmp)/name, raw)
                    fmt["run"](["import", tmp, digest], r, app, cards_v2=True,recheck=recheck)
            else:
                fmt["run"](["import", str(source), digest], r, app, cards_v2=True,recheck=recheck)
    report["written"] = True
    with redirect_stdout(io.StringIO()) as out:
        fmt["run"](["audit", "--json"], r, app)
    report.update(json.loads(out.getvalue()), registers_ready=True, ready=report["cards_v2"])
    if active:
        if report["revision"]!=committed:
            report.update(ready=False,revision=committed)
            return finish("revision_changed")
        if not app.load("project_flow",root).after_write(r,app,recheck,report):
            return finish("check_index")
    if not report["ready"]:
        return finish("backup_then_restore_cards_v2")
    return finish("store_context", 0)
