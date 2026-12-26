"""Offline historical geography, backed by normal versioned source notes."""
import argparse
from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys


def require(ok):
    if not ok:
        raise ValueError("review place input, source versions and workspace scope")


def options(args):
    p = argparse.ArgumentParser(prog="project places",allow_abbrev=False)
    p.add_argument("--json",required=True,action="store_true")
    p.add_argument("--brief",action="store_true",help="omit user text and paths")
    command = p.add_mutually_exclusive_group()
    command.add_argument("--discover",action="store_true",help="find unreviewed local mentions including stored-only documents")
    command.add_argument("--from-report",nargs=2,metavar=("DIR","SHA256"),help="read a pinned discovery snapshot, without claiming current source verification")
    p.add_argument("--report",metavar="NEW_DIR",help="save all discovery pages privately in one checked pass")
    p.add_argument("--contains",action="append",default=[],metavar="TEXT",help="match any of these spellings within saved excerpts")
    p.add_argument("--location-offset",type=int,help="read the next 100 locations per selected hit in a saved report")
    command.add_argument("--batch",action="store_true",help="read one JSON array of questions on stdin")
    command.add_argument("--record",nargs=2,metavar=("INPUT","SHA256"),help="preview one reviewed place card")
    p.add_argument("--documents",action="store_true",help="include active case files and existing OCR on discovery or verify local sources")
    p.add_argument("--registered",action="store_true",help="with --documents, include exact active-register attachments in nested register or GEDCOM folders")
    p.add_argument("--pdf",action="store_true",help="also extract local PDF text in the supported sandbox")
    p.add_argument("--history",action="store_true",help="include superseded versions as leads")
    p.add_argument("--tree",nargs=2,metavar=("PATH","SHA256"),help="include places from one reviewed local GEDCOM")
    p.add_argument("--also",action="append",default=[],help="include a spelling in this discovery pass")
    p.add_argument("--apply",metavar="PLAN_SHA256")
    p.add_argument("--previous",metavar="OLD_CARD_SHA256",help="permit a reviewed change to a generated card")
    for option in ("id","name","area","person","faith","event","series","edition","question","kind"):
        p.add_argument("--"+option)
    p.add_argument("--year",type=int)
    p.add_argument("--pages",nargs=2,type=int,metavar=("FIRST","LAST"))
    p.add_argument("--offset",type=int)
    p.add_argument("--limit",type=int)
    a = p.parse_args(args)
    if ((a.contains or a.location_offset is not None) and not a.from_report
            or a.location_offset is not None and (a.brief or a.location_offset<0)
            or len(a.contains)>100):
        p.error("check saved report filters and location offset")
    if a.report is not None:
        if not (a.report and a.discover and a.offset is None and a.limit is None):
            p.error("a complete discovery report requires a new folder and no page options")
        a.brief = True
    if a.offset is None:
        a.offset = 0
    if a.limit is None:
        a.limit = 25
    if (a.registered and (not a.documents or a.from_report)
            or a.pdf and not (a.documents and a.discover) or a.history and not a.discover
            or a.tree and not a.discover or a.also and not (a.name and a.discover and len(a.also)<=99)
            or (a.apply is not None or a.previous is not None) and not a.record
            or a.offset<0 or not 1<=a.limit<=100):
        p.error("check mode, document access and page bounds")
    return a


def check_line(r,src,raw):
    """Validate a declared physical line or register record, never a free-text citation."""
    key = src["path"]
    if key in r.REGISTERS:
        for line,row in r.boundary["register_records"](r.REGISTERS[key],raw):
            if line==src["line"]:
                return "verified" if "field" not in src or row.get(src["field"],"").strip() else "unverified_locator"
        return "unverified_locator"
    if key.startswith("imported-documents/"):
        key = key.removesuffix(".data")
    if "field" in src or Path(key).suffix.casefold() not in {
            ".txt",".md",".markdown",".jsonl",".log",".tsv",".csv",".yaml",".yml"}:
        return "unverified_locator"
    try:
        encoding = "utf-16" if raw.startswith((b"\xff\xfe",b"\xfe\xff")) else "utf-8-sig"
        if encoding=="utf-8-sig" and b"\0" in raw:
            return "unverified_locator"
        with io.TextIOWrapper(io.BytesIO(raw),encoding=encoding,newline=None) as lines:
            for n,line in enumerate(lines,1):
                if n==src["line"] and line.strip():
                    return "verified"
    except UnicodeError:
        pass
    return "unverified_locator"


def sources(r,app,db,scan,retired,documents,cards,nested):
    discovery = app.load("place_discovery",r.ROOT)
    pins = discovery.recovery_pins(r,app,db,scan,retired) if documents else {}
    scope = discovery.safe_scope(r,app,scan,reviewed_copies=pins)
    physical = app.load("intake",r.ROOT).scope(r,app,scan=scan,reviewed_copies=pins)["documents"] if documents else set()
    if documents and nested:
        pins.update(nested)
        physical.update(nested)
    live = {}
    def resolve(src):
        key = src.get("path")
        if not key:
            return "citation_only"
        if not scope(key) and key not in r.REGISTERS and not (nested and key in nested):
            return "outside_scope"
        if key in pins and pins[key]!=src["sha256"]:
            return "stale"
        head = None if key in pins else r.head(db,key)
        if head:
            # The full store and the live/retired boundary were verified on entry.
            if head[1]!=src["sha256"]:
                return "stale"
            if "line" not in src and not cards.CARD.fullmatch(key):
                return "verified"
            raw, = db.execute("select body from versions where id=?",(head[0],)).fetchone()
            if cards.CARD.fullmatch(key) and cards.OPEN.encode() in raw:
                return "outside_scope"
            return check_line(r,src,raw) if "line" in src else "verified"
        if key in retired or key not in physical:
            return "missing" if documents else "not_selected"
        if key not in live or "line" in src or cards.CARD.fullmatch(key):
            raw = r.read(key,exact=True,limit=128*1024**2)
            actual = r.sha(raw)
            require(live.setdefault(key,actual)==actual)
            if cards.CARD.fullmatch(key) and cards.OPEN.encode() in raw:
                return "outside_scope"
        if live[key]!=src["sha256"]:
            return "stale"
        return check_line(r,src,raw) if "line" in src else "verified"
    return resolve,live,scope


def register_leads(r,app,records):
    """A verified copy or renamed file does not upgrade a register lead."""
    intake = app.load("intake",r.ROOT)
    references = app.load("relink",r.ROOT).references
    locators,files,digests = set(),set(),set()
    for register,_,line,row in records:
        if not r.case_format["lead_only"](row):
            continue
        # A citation of the entire mixed register must not hide a restricted
        # row. A precise citation of a different row remains independent.
        locators.update(((register,line),(register,None)))
        for path,digest in intake.artifact_pins(r,row):
            if path:
                files.add(path)
            if digest:
                digests.add(digest)
        locator = row.get("local_path") or row.get("source_url_or_path")
        if locator:
            # Compare strings only. An annotated skill locator never grants
            # access to a path or expands the selected case.
            files.add(locator)
            files.update(key for key in references(locator) if key)
    def restricted(src):
        key = src.get("path")
        return (key,src.get("line")) in locators or key in files or src.get("sha256") in digests
    return restricted


def record(a,r,app,db,cards,policy,root,guard,resolve,people,report,scope,restricted):
    raw = r.reviewed_input(*a.record,"place card",limit=cards.LIMIT)
    card = cards.parse(raw,r)
    key = "sources/place-"+card["id"]+".md"
    require(r.eligible(key) and r.case_format["document"](key) and scope(key))
    require(all(x.get("path")!=key for x in card["sources"].values()))
    body = cards.render(card)
    previous = r.head(db,key)
    current = r.read(key,exact=True,limit=cards.LIMIT) if previous else None
    if previous:
        require(r.sha(current)==previous[1])
    require(all(pid in people for pid in card.get("people",[])))
    require(all(x.get("person") in people for x in card.get("checks",[]) if "person" in x))
    states = {sid:resolve(src) for sid,src in card["sources"].items()}
    require(all(s in ("verified","citation_only") for s in states.values()))
    require(cards.decode_card(key,body,r)==card)
    r.check_document_paths(db,[key])
    report.update(card_sha256=r.sha(body),unchanged=current==body,previous_sha256=previous[1] if previous else None,
                  statements=len(card["statements"]),checks=len(card.get("checks",())),
                  citations_only=list(states.values()).count("citation_only"),
                  registered_lead_sources=sum(restricted(src) for src in card["sources"].values()))
    if not a.brief:
        report["file"] = key
    if current==body:
        require(a.apply is None)
        report.update(next_action="already_recorded",ready=True)
        return
    if current is not None:
        # Never discard handwritten material before/after the structured section.
        require(cards.render(cards.decode_card(key,current,r))==current)
        if a.previous is None and a.apply is None:
            report.update(next_action="review_previous_card_and_supply_previous_sha256",ready=False)
            return
        require(a.previous==previous[1] and sys.platform in ("linux","darwin"))
    else:
        require(a.previous is None and not os.path.lexists(r.ROOT/key))
    base = report["revision"]
    plan = [root,base,policy,a.record[1],key,previous,r.sha(body),states,a.documents]
    if a.registered:
        plan.append("registered")
    pin = r.sha(json.dumps(plan,sort_keys=True).encode())
    report.update(plan_sha256=pin,next_action="review_then_apply",ready=False)
    if a.apply is None:
        return
    require(pin==a.apply)
    guard()
    db.rollback()
    require(shutil.disk_usage(r.ROOT).free>=5*1024**3+len(body)+r.DB.stat().st_size)
    with redirect_stdout(io.StringIO()):
        backup,digest = r.backup(db)
    require(r.sha(backup.read_bytes())==digest)
    report.update(backup_verified=True,backup_sha256=digest)
    if not a.brief:
        report["backup"] = str(backup)
    db.execute("begin immediate")
    require(r.revision(db)==base and r.head(db,key)==previous)
    repair = app.load("link_repair",r.ROOT)
    retired = repair.check_store(r,db,True) if r.validate_case(db) else r.validate_state(db,writing=True)
    r.check_pending_repair(db)
    r.verify_documents(db,retired)
    require(key not in retired and r.reviewed_input(*a.record,"place card",limit=cards.LIMIT)==raw)
    guard()
    parent = r.ROOT/"sources"
    r.private(parent)
    app.check_folder(parent)
    version = r.add(db,key,body,author="place-review")
    r.check_fts(db,writing=True,verify_digests=True)
    if current is None:
        origin = parent.lstat()
        stage = parent/(".krk-place-"+os.urandom(16).hex()+".pending")
        state = r.boundary["write_child"](parent,origin,stage.name,body)
        guard()
        require(r.boundary["read_private"](stage,limit=cards.LIMIT)==body)
        r.case_format["publish"](stage,parent/Path(key).name,parent=origin,expected=state)
        if os.name!="nt":
            repair.sync_directory(parent)
    else:
        repair.replace(r,app,current,body,guard,key=key)
    require(r.read(key,exact=True)==body)
    r.verify_documents(db,retired)
    guard()
    db.commit()
    report.update(revision=version,written=True,ready=True,next_action="review_place_chronology")


class TreeSelectionError(ValueError):
    """An explicit tree must be in scope and verified before returning any leads."""


def selected_tree(r,app,db,scan,groups,tree):
    key,digest = tree
    if not re.fullmatch("[a-f0-9]{64}",digest):
        raise TreeSelectionError("tree_digest_mismatch")
    intake = app.load("intake",r.ROOT)
    witness = None
    if key not in intake.scope(r,app,scan=scan)["trees"]:
        try:
            registers = app.load("register_groups",r.ROOT)
            witness,_ = registers.matching_case(r,app,db,scan,groups,key,tree=True)
        except ValueError as exc:
            raise TreeSelectionError("tree_outside_verified_case") from exc
    raw = r.read(key,exact=True)
    if r.sha(raw)!=digest:
        raise TreeSelectionError("tree_digest_mismatch")
    return raw,witness


def run(a,r,app,db,recheck,output=None):
    cards = app.load("place_cards",r.ROOT)
    rules = app.load("reconcile",r.ROOT)
    root,policy = r.workspace_id(),rules.context(r,app)
    scan,existing,groups = app.load("register_sync",r.ROOT).discover(r,app)
    require(existing)
    db.execute("begin")
    with redirect_stdout(io.StringIO()):
        _,retired = r.verify_snapshot(db,True)
    r.validate_case(db)
    base = r.revision(db)
    report = dict(schema=1,revision=base,network_authorized=False,kinship_verified=False,
                  written=False,coverage_complete=False,automatic_claims=False)
    discovery = app.load("place_discovery",r.ROOT)
    nested = discovery.current_nested_pins(r,app,db,scan,retired) if a.registered else None
    report["include_registered"] = a.registered
    resolve,live,scope = sources(r,app,db,scan,retired,a.documents and not a.discover,cards,nested)
    roots = r.case_format["other_roots"](scan["files"])
    def identity():
        recheck()
        require(policy==rules.context(r,app) and root==r.workspace_id())
        db.check_paths()
    def guard(*,finished=False):
        identity()
        if live:
            require(r.verified_digests(live,limit=128*1024**2)==live)
            # Large document sets take time. Recheck policy and case boundaries
            # after that pass, then verify the exact selected tree last.
            identity()
        if finished or a.apply or live:
            # discover also checks the workspace marker against the archive.
            current,existing,now = app.load("register_sync",r.ROOT).discover(r,app)
            require(existing and r.case_format["other_roots"](current["files"])==roots)
            if a.registered:
                require(discovery.current_nested_pins(r,app,db,current,retired)==nested)
        else:
            require(r.read(app.MARK,exact=True)==app.manifest(r))
        if finished and a.tree:
            require(selected_tree(r,app,db,current,now,a.tree)[1]==tree_scope)
    guard()
    query = cards.question({k:getattr(a,k) for k in cards.QUESTIONS if getattr(a,k) is not None},r)
    if a.discover:
        require(query.keys()<={"name","year"})
        for variant in a.also:
            cards.question({"name":variant},r)
        fields = tree_scope = None
        if a.tree:
            raw,tree_scope = selected_tree(r,app,db,scan,groups,a.tree)
            gedcom = app.load("validate_gedcom",r.ROOT)
            try:
                fields = gedcom.validated_fields(raw,numbered=True)
            except ValueError as exc:
                raise TreeSelectionError("tree_invalid_gedcom") from exc
            del raw
        report.update(discovery.discover(a,db,r,app,scan,retired,cards,live,output,fields=fields,nested=nested))
        del fields
        if tree_scope:
            report["stats"]["matched_case_trees"] = 1
        if output:
            output.finish(report,root,policy,a)
        elif report["total"]>a.limit or report["stats"].get("unread_total",0)>a.limit or report.get("more_locations"):
            report["complete_report_option"] = ["--report","NEW_PRIVATE_DIRECTORY"]
    else:
        reg = r.review["registers"](db,r.boundary,r.REGISTERS)
        restricted = register_leads(r,app,reg.get("artifacts",()))
        people = cards.person_index((row for *_,row in reg.get("people",())),
                                    (row for *_,row in reg.get("artifacts",())),r.review["split_ids"])
        if a.record:
            require(not query)
            record(a,r,app,db,cards,policy,root,guard,resolve,people,report,scope,restricted)
        else:
            found,invalid = cards.cards(db,r,scan)
            def answer(q):
                return cards.answer(found,invalid,q,people,resolve,a.offset,a.limit,a.brief,restricted)
            if a.batch:
                require(not query)
                text = sys.stdin.read(cards.LIMIT+1)
                require(len(text)<=cards.LIMIT)
                questions = json.loads(text,object_pairs_hook=r.unique_object)
                require(isinstance(questions,list) and 1<=len(questions)<=100)
                results = [answer(cards.question(q,r)) for q in questions]
                report.update(results=results,ready=all(q["ready"] for q in results))
            else:
                report.update(answer(query))
            report["next_action"] = "review_local_evidence" if report["ready"] else "review_matches_sources_and_dates"
    guard(finished=True)
    if not report["written"]:
        db.rollback()
        require(r.revision(db)==base)
    if output:
        output.publish(report)
    return report


def main(args,r,app,recheck):
    a = options(args)
    with closing(r.connect(r.DB,write=a.apply is not None)) as db:
        if a.from_report:
            cards = app.load("place_cards",r.ROOT)
            require(not a.documents and all(getattr(a,k) is None for k in cards.QUESTIONS))
            for value in a.contains:
                cards.question({"name":value},r)
                require(cards.fold(value))
            report = app.load("place_report",r.ROOT).read(a,r,app,db,recheck)
        else:
            output = app.load("place_report",r.ROOT).staging(a.report,r,app) if a.report else None
            try:
                report = run(a,r,app,db,recheck,output)
            except TreeSelectionError as exc:
                action = {"tree_outside_verified_case":"check_relative_path_and_case_or_use_separate_workspace",
                          "tree_invalid_gedcom":"run_gedcom_on_the_selected_copy",
                          "tree_digest_mismatch":"verify_selected_tree_and_hash"}[str(exc)]
                print(r.search_json(dict(schema=1,ready=False,error=str(exc),next_action=action,
                                         network_authorized=False,written=False,coverage_complete=False)))
                return 1
    code = 0
    if report["written"] and not app.load("project_flow",r.ROOT).after_write(r,app,recheck,report):
        code = 2
    print(r.search_json(report,sort_keys=True))
    return code
