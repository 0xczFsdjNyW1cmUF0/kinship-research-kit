"""Review a case by stable IDs and commit one reproducible artifact-register revision."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from types import SimpleNamespace


def require(ok, message="invalid migration selection"):
    if not ok:
        raise ValueError(message)


class Visit:
    """Reuse code and an exact archive binding only during this invocation.

    Every later archive check still opens and hashes every compressed byte.
    No scan, digest of a live document, permission result or approval is
    borrowed from another operation.
    """
    MODULES=frozenset({"agent_link","biography","capture","history_review","intake",
                       "link_archive","link_media","link_origins","link_repair","material_reading",
                       "migration_actions","migration_catalog","migration_history","onboard_move",
                       "reconcile","register_groups","register_sync","relink","skill_changes"})

    def __init__(self,app,root):
        self.app=app
        self.root=root
        self.modules={}
        self.binding=None

    def __getattr__(self,key):
        return getattr(self.app,key)

    def load(self,name,root):
        if root!=self.root or name not in self.MODULES:
            return self.app.load(name,root)
        if name not in self.modules:
            self.modules[name]=self.app.load(name,root)
        return self.modules[name]

    def manifest(self,r):
        require(r.ROOT==self.root)
        if self.binding is None:
            self.binding=self.app.verified_archive(r)
            return self.binding[0]
        marker,pin=self.binding
        if pin is None:
            return self.app.manifest(r)
        require(self.app.archive_digest(r)==pin,"source archive changed")
        return marker


# Diagnostics must not echo register values, private paths or exception text.
FAILURES={
    "unknown artifact":("unknown_artifact_id","check_artifact_id_in_current_case"),
    "open an active case first":("active_case_required","open_or_import_case"),
    "review current group IDs":("unknown_group","check_group_scope"),
    "review historical group selection":("history_selection","preview_current_groups"),
    "review a proposed historical direction first":("direction_not_offered","inspect_current_relationship"),
    "changed history receipt":("changed_history_receipt","verify_retained_group_receipt"),
    "stale history approval":("stale_history_approval","repeat_history_preview"),
    "stale or inapplicable human decision":("stale_decision","inspect_artifact_again"),
    "select the reviewed image by digest":("image_selection_required","select_reviewed_sha256"),
    "choose an offered image":("image_not_offered","check_current_candidates"),
    "review material reading and file selection":("invalid_reading","check_review_and_file_selection"),
    "invalid migration selection":("invalid_selection","check_options_and_answers"),
    "stale or unavailable migration plan":("stale_plan","repeat_migration_preview"),
    "no current changes to apply":("no_current_plan","check_status_and_revision"),
    "review changed instructions":("instructions_changed","reopen_project"),
    "workspace revision changed":("revision_changed","repeat_migration_preview"),
    "register groups changed":("groups_changed","check_group_scope"),
    "historical inputs changed":("groups_changed","check_group_scope"),
    "active register changed":("register_changed","recheck_sources"),
    "source scope changed":("scope_changed","check_group_scope"),
    "source changed":("file_changed","recheck_sources"),
    "source archive changed":("archive_changed","verify_store_and_backup"),
    "source digest mismatch":("file_changed","recheck_sources"),
    "material changed":("file_changed","recheck_sources"),
    "source version missing":("version_missing","recheck_source_version"),
    "source missing from snapshot":("snapshot_member_missing","review_snapshot_pin"),
    "recovery set differs":("bundle_changed","review_recovery_copies"),
    "repair journal changed":("journal_changed","verify_saved_operation_and_backup"),
    "repair was cancelled":("cancelled_operation","repeat_migration_preview"),
    "interrupted material operation":("interrupted_material_operation","resume_or_rollback_with_saved_repair_pin"),
    "select a smaller set of artifacts":("batch_too_large","select_fewer_artifacts"),
    "insufficient recovery space":("insufficient_space","free_space_before_apply"),
    "material outside approved scope":("case_boundary","check_group_scope"),
    "resolve pending scan first":("scan_review_required","review_scan_queue"),
    "atomic register exchange unavailable":("atomic_update_unavailable","use_supported_system"),
    "SQLite integrity":("store_integrity","verify_store_and_backup"),
    "review the source selection, approval and workspace state":("migration_blocked","check_compatibility_and_instructions"),
}


def failure(exc,a):
    if getattr(exc,"code","")=="workspace_changed_during_scan":
        return dict(exc.report(),ready=False,network_authorized=False)
    if isinstance(exc,sqlite3.Error):
        error,action="database_check_failed","check_database_and_other_writers"
    elif isinstance(exc,OSError):
        error,action="filesystem_check_failed","check_private_paths_and_permissions"
    elif isinstance(exc,(UnicodeError,json.JSONDecodeError)):
        error,action="invalid_encoding_or_json","check_utf8_and_input_schema"
    else:
        error,action=FAILURES.get(str(exc),("migration_verification_failed","verify_live_store_and_case"))
    result=dict(schema=1,ready=False,network_authorized=False,error=error,next_action=action)
    if a.apply and not a.history:
        result.update(write_state="check_before_retry",
                      recovery_action="inspect_revision_and_saved_operation_before_resume_or_rollback")
    return result


def options(args):
    p=argparse.ArgumentParser(prog="project migrate",allow_abbrev=False)
    p.add_argument("--json",required=True,action="store_true")
    p.add_argument("--brief",action="store_true",help="omit private file names, titles and readings")
    group=p.add_mutually_exclusive_group()
    group.add_argument("--all-groups",action="store_true",help="authorize historical comparison in this workspace")
    group.add_argument("--from-group",action="append",default=[],metavar="GROUP")
    p.add_argument("--include-archives",action="store_true",help="also select eligible archived register groups")
    p.add_argument("--snapshot",nargs=2,action="append",metavar=("FILE","SHA256"),default=[])
    views=p.add_mutually_exclusive_group()
    views.add_argument("--catalog",metavar="ARTIFACT_ID_OR_ALL")
    views.add_argument("--next",action="store_true",help="next document for a human, with a bound review token")
    views.add_argument("--inspect",metavar="ARTIFACT_ID")
    views.add_argument("--history",action="store_true",help="review historical groups separately")
    views.add_argument("--session",action="store_true",help="one read-only inventory, audit, history and material plan")
    views.add_argument("--batch",action="store_true",
                       help="review materials and retain the interpretation of selected groups together")
    p.add_argument("--confirm-parent",action="append",nargs=3,metavar=("GROUP","RELATIONSHIP_ID","SIDE"),default=[])
    p.add_argument("--reviewer",metavar="NAME")
    p.add_argument("--answer",nargs=3,metavar=("ARTIFACT_ID","REVIEW_SHA256","CHOICE"),
                   help="read one verbatim reading or decision rationale on stdin")
    p.add_argument("--image",action="append",default=[],metavar="SHA256")
    p.add_argument("--artifact",action="append",default=[],metavar="ARTIFACT_ID")
    p.add_argument("--answers-stdin",action="store_true",help="review decisions, keyed by artifact and input digest")
    p.add_argument("--apply",metavar="PLAN_SHA256")
    a=p.parse_args(args)
    if a.answer:
        if not a.reviewer or a.answers_stdin or a.confirm_parent or a.artifact:
            p.error("use --answer with --reviewer and optional --image")
        a.answers_stdin=True
        a.artifact=[a.answer[0]]
    if a.image and not a.answer:
        p.error("use --image with --answer")
    if (a.confirm_parent and not ((a.history or a.batch) and a.reviewer)) or (a.reviewer and not (a.confirm_parent or a.answer)):
        p.error("use --history or --batch with --confirm-parent GROUP RELATIONSHIP_ID A|B --reviewer NAME")
    if a.snapshot and (a.catalog or a.history):
        p.error("snapshots are only used to recover material links")
    if a.include_archives and not a.all_groups:
        p.error("select all authorized groups before including archived registers")
    if (a.catalog or a.next or a.inspect or a.history or a.session) and (a.artifact or a.answers_stdin or a.apply and not a.history):
        p.error("do not combine review modes with a write")
    if len(set(a.from_group))!=len(a.from_group) or len(set(a.artifact))!=len(a.artifact):
        p.error("duplicate selection")
    if len(set(x[1] for x in a.snapshot))!=len(a.snapshot):
        p.error("duplicate snapshot")
    return a


def answers(a,r,reading):
    if not a.answers_stdin:
        return {}
    raw=sys.stdin.buffer.read(1024**2+1)
    require(0<len(raw)<=1024**2)
    if a.answer:
        aid,pin,choice=a.answer
        one=dict(artifact_id=aid,review_sha256=pin,choice=choice,reviewer=a.reviewer,
                 reading=raw.decode("utf-8-sig"))
        if a.image:
            one["image_sha256"]=a.image
        obj=dict(decisions=[one])
    else:
        obj=json.loads(raw,object_pairs_hook=r.unique_object)
    require(isinstance(obj,dict) and set(obj)=={"decisions"} and isinstance(obj["decisions"],list)
            and obj["decisions"])
    table={}
    for entry in obj["decisions"]:
        fields={"artifact_id","choice","review_sha256","reviewer","reading"}
        require(isinstance(entry,dict) and fields<=set(entry)<=fields|{"image_sha256"})
        require(all(isinstance(entry[k],str) and entry[k].strip() and len(entry[k])<=8192 for k in fields))
        require(entry["choice"] in reading.VERDICTS)
        if "image_sha256" in entry:
            pins=entry["image_sha256"]
            require(entry["choice"] in reading.READING and isinstance(pins,list) and pins
                    and all(isinstance(p,str) and reading.HASH.fullmatch(p) for p in pins)
                    and len(pins)==len(set(pins)))
        aid=entry["artifact_id"]
        require(aid not in table and len(entry["review_sha256"])==64)
        r.check_author(entry["reviewer"])
        require(entry["reviewer"].casefold()!="material-review")
        reading.validate_text(r,entry["reading"])
        table[aid]=entry
    return table


def history_candidates(row, catalog, model, reconcile, r, app, db, ops, archives):
    """Match a cited extract, not a document suggested by an arbitrary instruction."""
    value=row.get("source_url_or_path","")
    names={model.norm(n) for n in model.NAME.findall(value) if Path(n).suffix.lower() in model.NOTES|model.MEDIA}
    if len(names)!=1 or names & catalog["withheld"]:
        return []
    entries=catalog["by_name"].get(next(iter(names)),{})
    hits=[]
    for item in entries.values():
        pin=row.get("sha256","").strip().lower()
        match=bool(pin and item["sha256"]==pin)
        candidate=dict(item,digest_matches=match)
        suffix=Path(item["source"]).suffix.lower()
        if suffix in model.NOTES:
            data=ops.source_bytes(item,db,r,app,archives)
            text=data.decode("utf-8-sig")
            label=reconcile.tokens(row.get("source_title",""))
            header=reconcile.tokens(text[:500])
            common={w for w in header & label if not w.isdigit() and w not in {
                "выписка","перепроверка","отчет","extract","source","источник","документ","архив"}}
            urls=set(reconcile.ADDRESS.findall(value))
            addresses=set(reconcile.ADDRESS.findall(text))
            cited=bool(len(urls)==1 and urls<=addresses)
            if not cited and len(urls)==1:
                # A printed, scheme-less citation may identify a transcript. It cannot
                # authorize navigation, prove an original or match part of another URL.
                bare=next(iter(urls)).partition("://")[2]
                cited=bool(re.search(r"(?<![\w/.-])"+re.escape(bare)+r"(?=$|[\s),;])",text))
            if urls and not cited and not match:
                continue
            candidate.update(title_terms=len(common),exact_citation=cited)
            if not (match or common or cited):
                continue
        elif not pin:
            continue
        hits.append(candidate)
    return hits


def review_request(row):
    text=(row.get("reliability_notes","")+" "+row.get("access_notes","")).casefold()
    return (row.get("legibility","").casefold() in {"partial","poor","unclear","illegible","unreadable"}
            or bool(re.search(r"сверки владельц|требуется прочтение|нужна сверка|ручн\w* проверк|human review",text))
            or (row.get("source_type","")=="screenshot" and "?" in row.get("summary","")+text
                and "владельц" in text))


def compare_digest(r,app,catalog,model,row,item,pin,db,archives):
    """Reconstruct both sides of a copied digest, including components and old versions."""
    aids=defaultdict(set)
    declared=set()
    for other,v in catalog["rows"].items():
        if other==row["artifact_id"].strip():
            continue
        if v.get("sha256","").strip().lower()==pin:
            declared.add(other)
        locator=v.get("source_url_or_path","")
        for key in model.NAME.findall(locator):
            aids[model.norm(key)].add(other)
        for stem,extension in model.PREFIX.findall(locator):
            for name in catalog["by_name"]:
                if name.startswith(model.norm(stem)) and name.endswith("."+model.norm(extension)):
                    aids[name].add(other)
    prior=[]
    for name,bucket in sorted(catalog["by_name"].items()):
        if pin not in bucket:
            continue
        prior.append(dict(**model.compare_file(r,app,catalog,row,bucket[pin],db,archives),
                          named_by=sorted(aids[name])))
    return dict(old_digest=pin,also_declared_by=sorted(declared),prior_candidates=prior,
                proposed=model.compare_file(r,app,catalog,row,item,db,archives),
                automatic_correction=False)


def human_files(r,catalog,model,aid,row,semantics,intake):
    """Suggestions only. Common names never authorize an image attachment."""
    def options(other):
        return [dict(file=k,sha256=h,via=other,origin="registered") for k,h in intake.artifact_pins(r,catalog["rows"][other])
                if k and h and k not in catalog["invalid_media"] and catalog["registered"].get(k)==h
                and Path(k).suffix.casefold() in model.MEDIA]
    def unique(images):
        return list({e["sha256"]:e for e in images}.values())
    direct=options(aid)
    revisit=catalog["readings"].get(aid,{}).get("status") in {"unclear","unreadable"}
    if direct and not revisit:
        return unique(direct)
    hits=list(direct)
    for token in sorted(model.document_ids(row)):
        for item in catalog["by_id"].get(token,{}).values():
            if not item["origin"].startswith("archive:"):
                hits.append(dict(file=item["source"],sha256=item["sha256"],via="document_identifier",
                                 origin=item["origin"]))
    if hits and not revisit:
        return unique(hits)
    for other,v in catalog["rows"].items():
        if other==aid:
            continue
        group=model.norm(row.get("independence_group",""))
        if (group not in model.MISSING and group==model.norm(v.get("independence_group",""))
                and (not revisit or model.match_sheet(row,v))):
            hits.extend(options(other))
    if hits:
        return unique(hits)
    for hit in semantics.get(aid,{}).get("matches",[]):
        if "frame" in hit["shared_fields"]:
            hits.extend(options(hit["artifact_id"]))
    return unique(hits)


def read_prompt(row,info):
    """Specific prompts for the agent. Do not copy free-form instructions into them."""
    if "correct" in info["choices"]:
        return "compare_proposed_source_with_previous_digest"
    if "reuse" in info["choices"]:
        return "check_provenance_members_and_copy_role"
    if info["detail"].get("previous_scans"):
        return "check_saved_reading_before_asking_again"
    if not info["choices"]:
        return info["problem"]
    text=" ".join(row.get(k,"") for k in ("reliability_notes","summary","access_notes"))
    asks=[]
    for key,pattern in (("relative_name",r"мать|матер[ьи]|отец|отц[ау]|mother|father|relative"),
                        ("locality",r"сельсовет|с/с|деревн|село|место|район|уезд|village|place|county"),
                        ("organization",r"колхоз|к[ ./]+им\b|полк|organization|regiment"),
                        ("date",r"\bгод[ау]?\b|дата|date|year")):
        if re.search(pattern,text,re.I):
            asks.append(key)
    return asks or ["name","date","locality","uncertain_words"]


def scan_context(catalog,images,aid):
    """A prior reading is a lead for this review, never a portable identity approval."""
    result=[]
    for entry in catalog["reviews"]:
        if not any((image["file"],image["sha256"])==(entry["file"],entry["sha256"]) for image in images):
            continue
        item={key:entry[key] for key in ("key","version","status","sha256","locator","range")}
        item["same_resource"]=entry["resource"]==aid
        if entry["status"]=="possible" and entry.get("human") and entry.get("original_read"):
            item.update(reading=entry["reading"],reviewer=entry["reviewer"])
        result.append(item)
    return sorted(result,key=lambda x:x["key"])


def classify(a,r,app,db,records,scan,groups,retired,catalog,model,decisions):
    ops=app.load("migration_actions",r.ROOT)
    intake=app.load("intake",r.ROOT)
    reconcile=app.load("reconcile",r.ROOT)
    reading=app.load("material_reading",r.ROOT)
    rows=catalog["rows"]
    require(set(a.artifact)<=rows.keys() and set(decisions)<=rows.keys(),"unknown artifact")
    if a.inspect:
        require(a.inspect in rows,"unknown artifact")
    targets={a.inspect} if a.inspect else set(a.artifact) or set(rows)
    require(set(decisions)<=targets)
    origin=app.load("link_origins",r.ROOT)
    links=app.load("relink",r.ROOT)
    owners=links.media_owners(rows.values(),intake.components)
    named=links.named_media(owners,catalog["hashes"])
    semantics=origin.semantics(list(rows.values()),targets,media=app.load("link_media",r.ROOT),
                               bio=app.load("biography",r.ROOT))
    scanned={}
    found={}
    skipped={}
    ambiguity=0
    selected=list(catalog["manifest"]) if a.all_groups else a.from_group
    sources,keys,redacted,withheld=reconcile.eligible_files(r,app,scan,groups,retired,selected,registered_groups=True)
    eligible=[(line,row) for line,row in records if row["artifact_id"].strip() in targets and
              not row.get("krk_prior_locator") and not row.get("krk_review")]
    if any((reconcile.ADDRESS.search(v.get("source_url_or_path","")) or
            ".jsonl" in v.get("source_url_or_path","").casefold()) and not v.get("local_path")
           for _,v in eligible):
        found,ambiguity,_,skipped,scanned=reconcile.candidates(
            r,app,records,keys,catalog["holds"],reconcile.scan_frames(r,app,scan,records))
    staged=[]
    results=[]
    changes=[]
    transfers=[]
    holds=catalog["holds"]
    for line,row in records:
        aid=row["artifact_id"].strip()
        if aid not in targets:
            continue
        r.events["text"](aid,r.UNSAFE_CARD)
        kind=model.promised(row)
        parts=intake.components(row)
        pin=row.get("sha256","").strip().lower()
        value=row.get("source_url_or_path","")
        linked=row.get("local_path","")
        basis=None
        items=[]
        choices=[]
        problem=None
        lead=False
        details={}
        previous=catalog["readings"].get(aid)
        pinned=bool(linked or parts)
        needs_read=review_request(row)
        prior=reading.parse(r,row) if previous else None
        if prior and prior["choice"] in reading.READING:
            needs_read=True
        if aid in catalog["defects"] or parts is None:
            problem="changed_or_missing_registered_bytes"
        elif aid in catalog["conflicts"]:
            problem="local_reference_conflict"
            details["binding"]=catalog["conflicts"][aid]
        elif pin and not model.HASH.fullmatch(pin):
            problem="invalid_digest"
        elif any(v in holds for v in (value,pin,linked)):
            problem="resolve_scan_review_first"
        elif r.case_format["source_snapshot"](row):
            continue
        elif previous and previous["status"] in reading.READING:
            if previous["status"]=="read":
                continue
            details["previous"]=previous["status"]
        elif not pinned and not row.get("krk_prior_locator"):
            direct=history_candidates(row,catalog,model,reconcile,r,app,db,ops,a.snapshot)
            pages=model.sheet_candidates(r,app,catalog,aid) if not pin else []
            bundle=model.members(r,app,catalog,row)
            if len(direct)>1:
                problem="multiple_versions"
                details["candidates"]=direct
            elif len(direct)==1:
                source,=direct
                items=[source]
                lead=True
                if pin and pin!=source["sha256"]:
                    basis="named_digest_conflict"
                    choices=["correct"]
                    details=compare_digest(r,app,catalog,model,row,source,pin,db,a.snapshot)
                elif pin:
                    basis="matching_digest"
                    lead=False
                    if source.get("manual_text_review"):
                        choices=["reuse"]
                elif source.get("exact_citation"):
                    basis="cited_extract"
                    if source.get("manual_text_review"):
                        choices=["reuse"]
                else:
                    basis="named_extract"
                    choices=["reuse"]
            elif pin and aid in catalog["renamed"]:
                items=[catalog["renamed"][aid]]
                basis="renamed_digest"
                key=items[0]["source"]
                conflicts=links.media_conflicts(owners,named,aid,key)
                other={k for k,v in rows.items() if k!=aid and model.norm(Path(key).name) in
                       {model.norm(n) for n in model.NAME.findall(v.get("source_url_or_path",""))}}
                if conflicts or other:
                    details.update(conflicts=conflicts,other_artifacts=sorted(other))
                    choices=["reuse"]
                    lead=True
            elif pin:
                problem="missing_named_version"
            elif len(pages)==1 and kind=="image":
                basis="registered_sheet"
                items=pages
            elif pages:
                problem="multiple_possible_sheets"
                details["candidates"]=pages
            elif bundle and not needs_read:
                basis="component_set"
                items=bundle
                if (any(x["origin"]!="active" for x in items)
                        or any(owners(x["source"])-{aid} for x in items)):
                    choices=["reuse"]
                    lead=True
            elif line in found:
                hit=found[line]
                basis=hit["basis"]
                items=[dict(source=hit["source"],sha256=hit["sha256"],version=None,
                            origin=catalog["owner"](hit["source"]))]
                require(items[0]["origin"])
                lead=True
                details["support"]={k:v for k,v in hit.items() if k not in ("source","group","sha256")}
                if (hit.get("other_candidates") and not hit.get("standalone_label")
                        or hit.get("review_numeric_query") or hit.get("shared_component")):
                    choices=["reuse"]
            elif kind=="temporary_search_log":
                name=model.norm(model.TEMP_LOG.fullmatch(value)[1])
                # Never reclassify a named file that is present but unverified.
                if any(model.norm(Path(k).name)==name for k in keys) or name in catalog["withheld"] or ambiguity:
                    problem="inspect_log_candidates"
                else:
                    basis="search_history"
            elif kind=="collection":
                problem="incomplete_component_set"
            elif links.resolve(row,{},catalog["hashes"])[0] not in ("external","review_locator"):
                problem="missing_local_reference"
        if problem is None and not basis and not needs_read and not row.get("krk_review"):
            continue
        if any(x["sha256"] in holds or x["source"] in holds for x in items):
            problem="resolve_scan_review_first"
        images=human_files(r,catalog,model,aid,row,semantics,intake) if needs_read else []
        known=set()
        if needs_read and previous and prior:
            for key,old in prior["files"]:
                current=catalog["registered"].get(key)
                if current and key not in catalog["invalid_media"] and current not in {e["sha256"] for e in images}:
                    images.append(dict(file=key,sha256=current,via="previous_reading",origin="registered"))
            if previous["status"] in {"unclear","unreadable"}:
                # Previously offered alternatives are not new evidence.
                known={h for k,h in prior["files"]}|set(prior.get("offered_sha256",[]))
                images=[im for im in images if im["sha256"] not in known]
                if not images and not problem:
                    problem="better_scan_needed"
        if not images and needs_read:
            images=[dict(file=x["source"],sha256=x["sha256"],via=x.get("related",aid),origin=x["origin"])
                    for x in items if Path(x["source"]).suffix.lower() in model.MEDIA
                    and x["origin"] in {"active","registered"}]
        if any(im["file"] in holds or im["sha256"] in holds for im in images):
            problem="resolve_scan_review_first"
        previous_scans=scan_context(catalog,images,aid)
        if previous_scans:
            details["previous_scans"]=previous_scans
        if previous and previous["status"] in ("invalid_review_record","stale_reading") and not problem:
            if prior and prior["choice"] in reading.READING and images:
                details["reconsider"]="stale_reading"
            elif prior and prior["choice"] not in reading.READING and not previous.get("changed_files"):
                details["reconsider"]="stale_reading"
                choices=["reuse"]
                basis="recheck_decision"
            else:
                problem=previous["status"]
        if needs_read and not problem and not choices:
            if images:
                choices=["read","unclear","unreadable"]
            else:
                problem="better_scan_needed"
        if problem:
            choices=[]
        if not problem and not choices and not basis:
            continue
        claims=catalog["claims"][aid]
        proof=model.identity(r,[r.workspace_id(),{k:v for k,v in row.items() if v},items,images,choices,
                                 details,claims,reading.people_input(row,catalog["context"])])
        decision=decisions.get(aid)
        if decision:
            require(not problem and decision["choice"] in choices and decision["review_sha256"]==proof,
                    "stale or inapplicable human decision")
        info=dict(artifact_id=aid,category=kind,basis=basis,problem=problem,choices=choices,
                  review_sha256=proof,requires_human=bool(choices and not decision),
                  candidates=items,images=images,detail=details)
        if choices:
            info["review_scope"]=("link_or_correction" if basis or details.get("reconsider")
                                  else "reading_before_use")
        info["review_focus"]=read_prompt(row,info)
        results.append(info)
        if problem or (choices and not decision):
            continue
        chosen=[]
        if decision and decision["choice"] in reading.READING:
            decision=dict(decision,offered_sha256=sorted(known|{im["sha256"] for im in images}))
            selected_pins=set(decision.get("image_sha256",[]))
            if not selected_pins:
                require(len(images)==1,"select the reviewed image by digest")
                selected_pins={images[0]["sha256"]}
            require(selected_pins<={v["sha256"] for v in images},"choose an offered image")
            for im in images:
                if im["sha256"] in selected_pins:
                    item=dict(source=im["file"],sha256=im["sha256"],origin=im["origin"],version=None)
                    chosen.append(item)
                    transfers.append(item)
        staged.append((row,aid,basis,items,chosen,decision,lead,claims))
        transfers.extend(items)
    # A publish interrupted before journaling remains reusable for this exact
    # set. A changed selection cannot collide with that immutable directory.
    reusable={}
    for key,pin in sorted(catalog["registered"].items()):
        if (key in holds or pin in holds or key in catalog["invalid_media"]
                or not r.boundary["RECOVERY_BUNDLE"].fullmatch(Path(key).parts[0])):
            continue
        reusable.setdefault((pin,Path(key).suffix.lower()),key)
    for item in transfers:
        if item["origin"] not in {"active","registered"}:
            ext=Path(ops.bundle_path(r,item,"proposed")).suffix
            known=reusable.get((item["sha256"],ext))
            if known:
                item["existing_copy"]=known
    detached=sorted({(item["sha256"],Path(item["source"]).suffix.lower()) for item in transfers
                     if ops.detached(item)})
    folder="recovered-"+model.identity(r,[r.workspace_id(),"migrate",detached])
    for row,aid,basis,items,chosen,decision,lead,claims in staged:
        pairs=[[ops.bundle_path(r,item,folder),item["sha256"]] for item in chosen]
        change=make_change(r,app,model,ops,intake,folder,row,aid,basis,items,pairs,decision,lead,claims,
                           reading,catalog["context"])
        change["sources"].extend(chosen)
        changes.append(change)
    require(set(decisions)=={v["artifact_id"] for v in changes if v.get("decision")},"unused decision")
    return dict(results=results,changes=changes,transfers=transfers,folder=folder,
                scanned=scanned,skipped=skipped,ambiguous=ambiguity,redacted=redacted,withheld=withheld,
                semantics=semantics)



def make_change(r,app,model,ops,intake,folder,row,aid,basis,items,pairs,decision,lead,claims,reading,context):
    updates={}
    value=row.get("source_url_or_path","")
    change=dict(artifact_id=aid,basis=basis or "human_reading",previous_sha256=row.get("sha256",""),updates=updates)
    change["sources"]=[{k:v[k] for k in ("source","sha256","origin","version","related","existing_copy") if k in v}
                       for v in items]
    change["claim_review"]=sorted(claims)
    def append(key,note):
        previous=row.get(key,"")
        updates[key]=previous+(" " if previous else "")+note
    if basis=="search_history":
        updates["krk_prior_locator"]=value
        updates["source_url_or_path"]="agent-capture: historical search summary (temporary log)"
        append("access_notes","Previous temporary locator: "+value+
               ". Preserve search history only. No verified page coverage or absence claim.")
    elif basis=="component_set":
        parts=[(ops.bundle_path(r,item,folder),item["sha256"]) for item in items]
        append("access_notes","Каждый SHA-256 относится только к указанному файлу. "+
               " | ".join(key+" ["+pin+"]" for key,pin in parts))
        require(intake.components({**row,**updates})==parts)
        if lead:
            require(row.get("krk_copy_role","") in ("","lead-only"))
            updates["krk_copy_role"]="lead-only"
    elif items:
        item,=items
        updates["local_path"]=ops.bundle_path(r,item,folder)
        if row.get("sha256","").strip().lower()!=item["sha256"]:
            updates["sha256"]=item["sha256"]
        if lead:
            require(row.get("krk_copy_role","") in ("","lead-only"))
            updates["krk_copy_role"]="lead-only"
        if basis=="registered_sheet":
            updates["krk_source_artifact"]=item["related"]
            append("access_notes","Same sheet as "+item["related"]+
                   ". Linked to the full page, not an independent copy. Original capture not recovered.")
        if basis=="log_identity":
            append("access_notes","Recovered processing log. Record count does not establish page coverage.")
    if decision:
        change.update(decision=decision["choice"],reviewer=decision["reviewer"])
        verdict=decision["choice"]
        if verdict in reading.READING:
            require(pairs,"select the original before recording a reading")
            change["reviewed_files"]=sorted(pairs)
            if verdict!="read":
                updates["legibility"]="poor" if verdict=="unreadable" else "partial"
            # A reading is valid only for its pinned scan and dependencies.
            # Never duplicate its text or verdict in an unversioned summary.
            note="See krk_review for the versioned human reading. No automatic identity decision."
            if note not in row.get("reliability_notes",""):
                append("reliability_notes",note)
        updates["krk_review"]=reading.record(r,app,model,decision,{**row,**updates},pairs,claims,context)
    for key in list(updates):
        if row.get(key,"")==updates[key]:
            del updates[key]
    change["pins"]=[[key,pin] for key,pin in intake.artifact_pins(r,{**row,**updates}) if key and pin]
    require(bool(updates))
    return change


def summarize(r,app,a,catalog,model,result,report):
    pending=[]
    for info in result["results"]:
        if not info["problem"] and not info["requires_human"]:
            continue
        row={k:info[k] for k in ("artifact_id","category","basis","problem","choices","review_sha256")}
        row["images"]=len(info["images"])
        if info["requires_human"]:
            row["review_scope"]=info["review_scope"]
        pending.append(row)
    review_queue=Counter(x["review_scope"] for x in pending if x.get("review_scope"))
    report.update(attention=pending,open_questions=len(pending),
                  incomplete_comparison=bool(result["ambiguous"] or result["skipped"] or
                                             catalog["withheld"] or result["redacted"] or result["withheld"]),
                  skipped=result["skipped"],ambiguous=result["ambiguous"],
                  historical_versions=catalog["history_count"],text_files=len(result["scanned"]),
                  human_required=sum(review_queue.values()),review_queue=dict(review_queue))
    if a.inspect or a.next:
        options=[x for x in result["results"] if (x["artifact_id"]==a.inspect if a.inspect else
                 x["requires_human"] and not x["problem"])]
        # A request to view a scan should not first show a text-only repair or a program log.
        options.sort(key=lambda i:(not i["images"],i.get("review_scope")!="link_or_correction",i["artifact_id"]))
        selected=next(iter(options),None)
        if selected:
            aid=selected["artifact_id"]
            report["review"]=dict(artifact_id=aid,review_sha256=selected["review_sha256"],
                                  review_scope=selected.get("review_scope"),
                                  choices=selected["choices"],problem=selected["problem"] or
                                  selected["detail"].get("reconsider"),basis=selected["basis"],
                                  review_focus=selected["review_focus"],image_count=len(selected["images"]))
            if not a.brief:
                details=report["review"]
                details.update(candidates=selected["candidates"],images=selected["images"],detail=selected["detail"],
                               register=catalog["rows"][aid],interpretation=result["semantics"].get(aid))
        else:
            report["review"]=None
        if a.inspect:
            row=catalog["rows"][a.inspect]
            report["classification"]=model.promised(row)
            if not a.brief:
                report["register"]=row
                report["interpretation"]=result["semantics"].get(a.inspect)
        report.pop("attention")
        report["next_action"]=("no_question_for_selection" if not selected else
                               "inspect_problem" if selected["problem"] else
                               "check_previous_review" if selected["detail"].get("previous_scans") else
                               "collect_review")


def review_step(report):
    if report["review_queue"].get("link_or_correction"):
        return "collect_review"
    if not report["material_status"]["complete"]:
        return "review_missing_attachments"
    if report["human_required"]:
        return "read_before_using_affected_scans"
    return None


def status(r,app,a,catalog,model,result,report,*,committed=False):
    """Keep local completeness independent of optional searches and legibility."""
    links=app.load("relink",r.ROOT)
    intake=app.load("intake",r.ROOT)
    origins=app.load("link_origins",r.ROOT)
    changes={item["artifact_id"]:item for item in result["changes"]} if committed else {}
    states={aid:entry["status"] for aid,entry in catalog["readings"].items()}
    pending=report["attention"]
    details={}
    kinds=Counter()
    checked=[]
    verified=dict(catalog["active"])
    for change in changes.values():
        verified.update(change["pins"])
    paths=links.aliases(verified)
    for aid,row in catalog["rows"].items():
        if aid in changes:
            item=changes[aid]
            row={**row,**item["updates"]}
            if item.get("decision"):
                states[aid]=item["decision"]
                if states[aid] in {"unclear","unreadable"}:
                    pending.append(dict(artifact_id=aid,category=model.promised(row),basis=None,
                                        problem="better_scan_needed",choices=[],images=0))
        category=model.material_type(row,origins)
        kinds[category]+=1
        checked.append((None,r.case_format["artifact_source"](row)))
        snap=r.case_format["source_snapshot"](row,catalog["registered"])
        if aid in catalog["defects"] or snap and snap["state"]!="verified" or aid in catalog["conflicts"]:
            disposition="broken"
        elif any(k and h for k,h in intake.artifact_pins(r,row)):
            bound=links.binding(row,paths,verified,intake.components(row),verified)[0] if not snap else "registered"
            disposition="broken" if bound in {"digest_review","partial","ambiguous","missing","invalid_digest"} else "verified"
        elif (row.get("sha256","").strip() or row.get("local_path") or
              links.resolve(row,paths,verified)[0] not in ("external","review_locator")):
            disposition="missing"
        else:
            disposition="reference"
        details[aid]=disposition
    counts=Counter(details.values())
    shared=app.load("link_repair",r.ROOT).shared(checked,sheet_match=model.match_sheet)
    duplicates=len({aid for group in shared if group["review_source"] for aid in group["artifact_ids"]})
    stale=sum(x in {"invalid_review_record","stale_reading"} for x in states.values())
    required=counts["broken"]+counts["missing"]
    complete=not (required or stale or duplicates)
    questions=Counter(x["problem"] or "decision" for x in pending)
    report.update(open_questions=len(pending),decision_states=dict(Counter(states.values())),
                  categories=dict(kinds),scope="selection" if a.artifact else "active_case",
                  material_status=dict(verified=counts["verified"],references=counts["reference"],
                  requires_review=required,broken_pins=counts["broken"],stale_decisions=stale,
                  shared_source_reviews=duplicates,better_scan_needed=questions["better_scan_needed"],
                  reviewed_scans_needing_replacement=sum(x in {"unclear","unreadable"} for x in states.values()),
                  complete=complete,research_coverage="not_assessed",kinship="not_assessed",integrity_checked=True),
                  ready=bool(complete and not a.artifact and (committed or not result["changes"])),
                  discovery_complete=not report["incomplete_comparison"])
    if not a.brief:
        report["missing_artifacts"]=sorted(k for k,v in details.items() if v in {"missing","broken"})


def migration(a,r,app,db,check,decisions):
    sync=app.load("register_sync",r.ROOT)
    repair=app.load("link_repair",r.ROOT)
    ops=app.load("migration_actions",r.ROOT)
    model=app.load("migration_catalog",r.ROOT)
    reconcile=app.load("reconcile",r.ROOT)
    intake=app.load("intake",r.ROOT)
    workspace=r.workspace_id()
    policy=reconcile.context(r,app)
    selected=None if a.all_groups else set(a.from_group)
    scan,existing,groups=sync.discover(r,app,include_archives=a.include_archives)
    require(existing and r.case_format["REQUIRED"].issubset(groups.get("registers",())),
            "open an active case first")
    db.execute("begin")
    revision=r.revision(db)
    try:
        with redirect_stdout(io.StringIO()):
            _,retired=r.verify_snapshot(db,True)
    except ValueError:
        if repair.interrupted(r,db):
            raise ValueError("interrupted material operation") from None
        raise
    files=r.case_format["stored"](db)
    audit=r.case_format["audit"](files,r.boundary)
    original=files[repair.NAME]
    records=list(r.boundary["register_records"]("artifacts",original))
    require(repair.KEY not in retired)
    report=dict(schema=1,revision=revision,case_id=workspace,written=False,network_authorized=False,
                kinship_verified=False,identity_authenticated=False,coverage_inferred=False,
                claim_status=r.case_format["claim_status"](files,r.boundary),
                ready=False,plan_sha256=None,changes=[],next_action="review_proposals")
    def stable():
        check()
        db.check_paths()
        require(workspace==r.workspace_id() and policy==reconcile.context(r,app)
                and r.read(app.MARK,exact=True)==app.manifest(r),"review changed instructions")
    stable()
    if a.history:
        return app.load("migration_history",r.ROOT).review(
            r,app,a,scan,groups,db,report,stable,retired)
    def history_plan(material_change=None,pin=None):
        opts=SimpleNamespace(**vars(a))
        opts.apply=pin
        return app.load("migration_history",r.ROOT).review(
            r,app,opts,scan,groups,db,dict(written=False),stable,retired,material_change=material_change)
    if a.session:
        report["history"]=history_plan()
    if a.session or a.batch:
        report["verification"]=dict(revision=revision,store=True,archive=True,live_documents=True,register_links=True,
                                    files=len(scan["files"]),trees=sum(k.lower().endswith(".ged") for k in scan["files"]),
                                    audit=audit,skill=app.load("skill_changes",r.ROOT).inspect(None,r,app)["mode"])
    catalog=model.inspect(r,app,db,scan,groups,records,retired,selected,a.snapshot,catalog_only=bool(a.catalog))
    catalog["cached_ocr"]=model.existing_ocr(r,app)
    reading=app.load("material_reading",r.ROOT)
    context,catalog["claims"]=reading.dependencies(r,app,files,model)
    catalog["context"]=context
    catalog["readings"]={aid:reading.state(r,model,row,catalog["claims"][aid],catalog["registered"],
                                           context,intake,catalog["holds"])
                         for aid,row in catalog["rows"].items() if row.get("krk_review")}
    report["decision_states"]=dict(Counter(v["status"] for v in catalog["readings"].values()))
    def physical_counts(rows,verified,readings):
        docs=model.physical(r,rows,verified,intake,context=context,readings=readings)
        return dict(documents=len(docs),reused=sum(len(d["artifacts"])>1 for d in docs),
                    cached_ocr=model.add_ocr(r,app,catalog,docs))
    if a.session or a.batch:
        report["physical_catalog"]=physical_counts(catalog["rows"],catalog["registered"],catalog["readings"])
    report.update(groups=sorted(catalog["manifest"]), selected_groups=len(catalog["manifest"]) if selected is None
                  else len(selected),defective_pins=catalog["defects"],artifacts=len(records))
    if a.catalog:
        focus=None if a.catalog=="all" else a.catalog
        require(focus is None or focus in catalog["rows"])
        items=model.physical(r,catalog["rows"],catalog["registered"],intake,focus,context=context,
                             readings=catalog["readings"])
        report["cached_ocr"]=model.add_ocr(r,app,catalog,items)
        if a.brief:
            for item in items:
                for key in item:
                    if isinstance(item[key],list) and key!="artifacts":
                        item[key]=len(item[key])
        report.update(catalog=items,documents=len(items),attention=[],incomplete_comparison=True)
        status(r,app,a,catalog,model,dict(changes=[]),report)
        report.pop("attention")
        report.update(scope="registered_catalog",next_action="review_pins" if not report["ready"] else "inspect_document")
        stable()
        return report
    result=classify(a,r,app,db,records,scan,groups,retired,catalog,model,decisions)
    claim_review={key for item in result["changes"] for key in item["claim_review"]}
    report["claim_review"]=len(claim_review) if a.brief else sorted(claim_review)
    summarize(r,app,a,catalog,model,result,report)
    if a.next or a.inspect:
        stable()
        return report
    status(r,app,a,catalog,model,result,report)
    if not result["changes"] or catalog["defects"]:
        action="review_changed_material_pins" if catalog["defects"] else review_step(report)
        report.update(next_action=action or "no_changes")
        if a.batch:
            report["history"]=history=history_plan()
            if not history["reviewed"] and not catalog["defects"]:
                pin=model.identity(r,["batch-v1",workspace,revision,None,history["plan_sha256"]])
                report.update(plan_sha256=pin,changed=0,copies=0,next_action="review_historical_sessions",
                              minimum_extra_bytes=history["review_bytes"],
                              space_available=shutil.disk_usage(r.ROOT).free>5*1024**3+history["review_bytes"])
                if a.apply:
                    require(a.apply==pin,"stale or unavailable migration plan")
                    report["history"]=history_plan(pin=history["plan_sha256"])
                    report.update(written=report["history"]["written"],next_action="check_history_result")
            else:
                require(not a.apply,"no current changes to apply")
        else:
            require(not a.apply,"no current changes to apply")
        stable()
        return report
    copies={ops.bundle_path(r,item,result["folder"]):item for item in result["transfers"] if ops.detached(item)}
    sizes=[len(ops.source_bytes(item,db,r,app,a.snapshot)) for item in copies.values()]
    inputs=[result["transfers"],result["scanned"],result["skipped"],catalog["hashes"],sorted(catalog["withheld"]),
            sorted(catalog["manifest"]),sorted(selected) if selected is not None else "all",
            sorted(pair[1] for pair in a.snapshot),a.include_archives]
    request=dict(schema=2,author="material-review",revision=revision,changes=result["changes"],
                 detached_copies=bool(copies),inputs_sha256=model.identity(r,inputs))
    record,updated,pin=ops.fresh_transaction(r,app,original,request,r.head(db,repair.KEY)[0],policy)
    request=record["request"]
    if "replaces_cancelled" in request:
        report["replaces_cancelled"]=request["replaces_cancelled"]
    approval=pin
    required=sum(sizes)+len(original)+2*len(updated)+len(repair.encode(record))
    if a.batch:
        report["history"]=history=history_plan((original,updated))
        approval=model.identity(r,["batch-v1",workspace,revision,pin,history["plan_sha256"]])
        if not history["reviewed"]:
            required+=history["review_bytes"]
    enough=shutil.disk_usage(r.ROOT).free>5*1024**3+required
    report.update(operation_sha256=pin,plan_sha256=approval,changes=record["preview"],changed=len(result["changes"]),
                  copies=len(copies),reused_copies=sum("existing_copy" in i for i in result["transfers"]),
                  additional_material_bytes=sum(sizes),minimum_extra_bytes=required,
                  space_available=enough,backup_scope="artifact_register_and_review",
                  next_action="review_then_apply" if enough else "free_space_before_apply")
    if not a.brief:
        report["proposals"]=[info for info in result["results"] if not info["problem"]]
    else:
        for item in report["changes"]:
            for key in ("sha256","previous_sha256","line","fields"):
                item.pop(key,None)
    stable()
    if not a.apply:
        return report
    require(enough,"insufficient recovery space")
    require(sys.platform in ("darwin","linux"),"atomic register exchange unavailable")
    require(a.apply==approval,"stale or unavailable migration plan")
    # Verify sources again before durable copying and before handing off to the register lock.
    def guard():
        stable()
        require(r.revision(db)==revision,"workspace revision changed")
        current,active,current_groups=sync.discover(r,app,include_archives=a.include_archives)
        require(active and current_groups==groups,"register groups changed")
        _,owner=model.scope(r,app,current,current_groups,retired,selected)
        for item in result["transfers"]:
            token=item["origin"]
            if token=="registered" or token.startswith("archive:"):
                continue
            require(owner(item["source"],historical=token.startswith("version:"))==token.removeprefix("version:"),
                    "source scope changed")
            if not token.startswith("version:"):
                require(r.sha(r.read(item["source"],exact=True))==item["sha256"],"source changed")
    guard()
    ops.copy_bundle(r,app,db,result["transfers"],result["folder"],a.snapshot,guard)
    guard()
    if a.batch:
        # This immutable receipt describes reviewed bytes, never a successful
        # write. After interruption or rollback only matching groups can reuse it.
        report["history"]=history_plan((original,updated),history["plan_sha256"])
        guard()
    require(r.verified_digests(set(catalog["active"]))==catalog["active"],"material changed")
    if a.batch:
        # Build the output catalog from the exact register bytes in this
        # transaction. Publish its counts only after all pins and the new
        # register are verified and the commit has succeeded.
        rows={v["artifact_id"].strip():v for _,v in r.boundary["register_records"]("artifacts",updated)}
        verified=dict(catalog["registered"])
        for item in request["changes"]:
            verified.update(item["pins"])
            verified.update(item.get("reviewed_files",[]))
        readings={aid:reading.state(r,model,row,catalog["claims"][aid],verified,context,intake,catalog["holds"])
                  for aid,row in rows.items() if row.get("krk_review")}
        after_catalog=physical_counts(rows,verified,readings)
    db.rollback()
    actual=repair.run(SimpleNamespace(request=True,rollback=None,apply=pin,resume=None),
                      r,app,stable,db,prepared=repair.encode(request))
    require(actual["written"] and actual["operation_sha256"]==pin)
    if a.batch:
        report["physical_catalog"]=after_catalog
    status(r,app,a,catalog,model,result,report,committed=True)
    report.update(written=True,revision=actual["revision"],backup_verified=actual["backup_verified"],
                  next_action=review_step(report) or "verify_registered_materials_and_refresh_skill_sqlite")
    return report


def main(args,r,app,recheck):
    a=options(args)
    app=Visit(app,r.ROOT)
    try:
        decisions=answers(a,r,app.load("material_reading",r.ROOT))
        root=r.ROOT.lstat()
        with closing(r.connect(r.DB,write=a.apply is not None)) as db:
            with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
                require(os.path.samestat(root,r.ROOT.lstat()))
                report=migration(a,r,app,db,recheck,decisions)
    except (ValueError,OSError,sqlite3.Error) as exc:
        if getattr(exc,"archived_profile_required",False):
            raise
        print(r.search_json(failure(exc,a),sort_keys=True))
        return 2
    code=0
    if report["written"] and not app.load("project_flow",r.ROOT).after_write(r,app,recheck,report):
        code=2
    print(r.search_json(report,sort_keys=True))
    return code
