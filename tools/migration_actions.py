"""Internal migration transactions. External project repair inputs remain schema 1."""
from collections import defaultdict
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile


FIELDS = {"local_path","sha256","access_notes","source_url_or_path","summary","legibility",
          "reliability_notes","krk_copy_role","krk_review","krk_prior_locator","krk_source_artifact"}
HASH = re.compile("[0-9a-f]{64}")


def require(ok, message="invalid migration decision"):
    if not ok:
        raise ValueError(message)


def fresh_transaction(r,app,original,request,predecessor,policy):
    """A cancelled journal stays cancelled. A new review must have a different pin."""
    repair=app.load("link_repair",r.ROOT)
    seen=set()
    while True:
        record,updated=transaction(r,app,original,request,predecessor,policy)
        pin=r.sha(repair.encode(record))
        require(pin not in seen,"invalid cancellation chain")
        folder=r.ARCH/("repair-"+pin)
        if not os.path.lexists(folder):
            return record,updated,pin
        prior,before,after=repair.journal(r,app,pin)
        require(prior==record and before==original and after==updated,"repair journal changed")
        marker=folder/"cancelled"
        if not os.path.lexists(marker):
            return record,updated,pin
        require(r.boundary["read_private"](marker,limit=64)==pin.encode(),"repair journal changed")
        seen.add(pin)
        request=dict(request,replaces_cancelled=pin)


def transaction(r,app,original,request,predecessor,policy):
    """Only callable for an internally generated plan or its pinned, immutable journal."""
    repair=app.load("link_repair",r.ROOT)
    require(request["schema"]==2 and request["author"]=="material-review"
            and type(request["revision"])==int and request["revision"]>0
            and HASH.fullmatch(request["inputs_sha256"]))
    records=list(r.boundary["register_records"]("artifacts",original))
    rows={v["artifact_id"].strip():(line,v) for line,v in records}
    changes={}
    fields=set()
    preview=[]
    for item in request["changes"]:
        aid=item["artifact_id"]
        require(aid in rows and aid not in changes)
        line,row=rows[aid]
        require(not r.case_format["source_snapshot"](row))
        r.events["text"](aid,r.UNSAFE_CARD)
        updates=item["updates"]
        require(updates and updates.keys()<=FIELDS and all(isinstance(v,str) for v in updates.values()))
        require(all(row.get(k,"")!=value for k,value in updates.items()))
        require(not ("local_path" in updates or "sha256" in updates) or bool(item["pins"]))
        after={**row,**updates}
        if "summary" in updates:
            require(item.get("decision")=="read" and after["summary"].startswith(row.get("summary","")))
        require(not r.case_format["source_snapshot"](after))
        if "krk_copy_role" in updates:
            require(updates["krk_copy_role"]=="lead-only")
        if "source_url_or_path" in updates:
            require(item["basis"]=="search_history" and updates["krk_prior_locator"]==row["source_url_or_path"]
                    and not row.get("local_path") and not row.get("sha256"))
        if "sha256" in updates and row.get("sha256","").strip():
            require(item.get("decision")=="correct" and item["previous_sha256"]==row["sha256"])
        if item.get("decision"):
            r.check_author(item["reviewer"])
            require(item["reviewer"].casefold()!=request["author"])
        intake=app.load("intake",r.ROOT)
        require(intake.components(after) is not None)
        pins={(k,h) for k,h in intake.artifact_pins(r,after) if k and h}
        require(pins=={tuple(p) for p in item["pins"]})
        if "krk_review" in updates:
            e=app.load("material_reading",r.ROOT).parse(r,after)
            require(e and e["choice"]==item["decision"] and e["reviewer"]==item["reviewer"]
                    and e["files"]==item.get("reviewed_files",[]))
        changes[aid]=item
        fields.update(updates)
        preview.append(dict(artifact_id=aid,line=line,basis=item["basis"],fields=sorted(updates),
                            verified_files=len(item["pins"]),decision=item.get("decision"),
                            previous_sha256=row.get("sha256",""),sha256=after.get("sha256","")))
    require(changes)
    updated=repair.rewrite(r,original,changes,fields_to_update=fields)
    require(original!=updated)
    result=dict(schema=1,workspace=r.workspace_id(),request=request,prior_version=predecessor,
                before=r.sha(original),after=r.sha(updated),policy=policy,preview=preview)
    require(len(repair.encode(request))<=repair.LIMIT and len(repair.encode(result))<=8*repair.LIMIT,
            "select a smaller set of artifacts")
    return result,updated


def verify(r,app,db,request,original,retired):
    """Revalidate the selected case, all reused bytes and holds at both commit boundaries."""
    intake=app.load("intake",r.ROOT)
    scan=intake._scan(r)
    old=list(r.boundary["register_records"]("artifacts",original))
    previous={(k,h) for _,v in old for k,h in intake.artifact_pins(r,v) if k and h}
    pins={tuple(p) for item in request["changes"] for p in item["pins"]+item.get("reviewed_files",[])}
    requested={k for k,_ in pins}
    scope=intake.scope(r,app,scan=scan,reviewed_copies=requested)["documents"]
    exceptions=intake._pinned(r,app,scan,old,None,None)
    require(all(k not in retired and (k in scope or (k,h) in previous and k in exceptions)
                for k,h in pins),"material outside approved scope")
    # A resumed journal must never report an intact case after another
    # registered file drifted during interruption. Recheck original pins as
    # well as newly selected files without inheriting unrelated scan verdicts.
    require(all(k in exceptions and k not in retired for k,h in previous),"material outside approved scope")
    verified=r.verified_digests(requested|{k for k,h in previous})
    require(all(verified.get(k)==h for k,h in pins|previous),"material changed")
    holds={v for x in r.review["scan_rows"](db) if x["status"]!="possible"
           for v in (x["file"],x["sha256"])}
    for key,pin in pins:
        require(not (key in holds or pin in holds),"resolve pending scan first")


def source_bytes(item,db,r,app,archives):
    key,token=item["source"],item["origin"]
    archive=app.load("link_archive",r.ROOT)
    if token.startswith("version:"):
        value=db.execute("select body from versions where id=? and path=? and digest=? and kind='markdown'",
                         (item["version"],key,item["sha256"])).fetchone()
        require(value is not None,"source version missing")
        raw,=value
    elif token.startswith("archive:"):
        entry,=[pair for pair in archives if pair[1]==token.partition(":")[2]]
        raw=None
        with archive.archive(r,app,*entry) as (entries,_):
            for name,data,vid in entries:
                if name==key and vid==item["version"] and r.sha(data)==item["sha256"]:
                    raw=data
        require(raw is not None,"source missing from snapshot")
    else:
        raw=r.read(key,exact=True,limit=archive.MEMBER_LIMIT)
    require(r.sha(raw)==item["sha256"],"source digest mismatch")
    return raw


def detached(item):
    return item["origin"] not in {"active","registered"} and not item.get("existing_copy")


def bundle_path(r, item, folder):
    if item.get("existing_copy"):
        return item["existing_copy"]
    if item["origin"] in {"active","registered"}:
        return item["source"]
    suffix=Path(item["source"]).suffix.lower()
    # Restored historical Markdown is inert. It cannot become a new instruction or tracked note.
    if suffix in (".md",".markdown"):
        suffix=".txt"
    require(suffix in {".txt",".html",".htm",".json",".jsonl",".png",".jpg",".jpeg",".tif",".tiff",".pdf",".webp"})
    return folder+"/"+item["sha256"]+suffix


def copy_bundle(r,app,db,items,folder,archives,guard):
    """Publish a new immutable set once. Never modify originals or remove a failed stage."""
    wanted={}
    for item in items:
        if detached(item):
            name=bundle_path(r,item,folder).split("/")[1]
            wanted[name]=item
    if not wanted:
        return
    require(r.boundary["RECOVERY_BUNDLE"].fullmatch(folder))
    repair=app.load("link_repair",r.ROOT)
    parent=r.ROOT.lstat()
    dest=r.ROOT/folder
    def validate(directory,expected):
        app.check_folder(r.ROOT)
        app.check_folder(directory)
        require(os.path.samestat(parent,r.ROOT.lstat()) and os.path.samestat(expected,directory.lstat()))
        saved=directory.lstat()
        require(set(os.listdir(directory))==set(wanted),"recovery set differs")
        checked=r.verified_digests([directory.name+"/"+name for name in wanted])
        for name,item in wanted.items():
            require(checked[directory.name+"/"+name]==item["sha256"])
        after=directory.lstat()
        require(os.path.samestat(saved,after) and saved.st_ctime_ns==after.st_ctime_ns and
                os.path.samestat(parent,r.ROOT.lstat()))
        return after
    if not os.path.lexists(dest):
        stage=Path(tempfile.mkdtemp(prefix=".krk-transfer-",dir=r.ROOT))
        state=stage.lstat()
        for name,item in wanted.items():
            raw=source_bytes(item,db,r,app,archives)
            require(shutil.disk_usage(r.ROOT).free>5*1024**3+len(raw),"insufficient recovery space")
            r.boundary["write_child"](stage,state,name,raw)
        repair.sync_directory(stage)
        guard()
        verified=validate(stage,state)
        r.case_format["publish"](stage,dest,parent=parent,expected=verified)
        repair.sync_directory(r.ROOT)
    validate(dest,dest.lstat())
