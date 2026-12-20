"""Review possible local copies without following register paths or changing links."""
import argparse
from collections import defaultdict
from contextlib import closing, redirect_stdout
import io
import json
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


def indices(hashes,receipts):
    index = defaultdict(set)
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
    conflicts = (named | receipts)-matches if valid else set()
    if digest and not valid:
        state = "invalid_digest"
    elif conflicts:
        state = "conflict"
    elif len(matches)>1:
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
    return state,dict(artifact_id=aid,state=state,registered_sha256=digest if valid else None,
                      multiple_hash_matches=len(matches)>1,multiple_hints=len(reasons.keys()-matches-conflicts)>1,
                      matches=[candidate(k) for k in sorted(matches)],
                      conflicts=[candidate(k) for k in sorted(conflicts)],
                      hints=[candidate(k) for k in sorted(reasons.keys()-matches-conflicts)])


def inspect(r,app,offset=0,limit=0):
    _,existing,_ = app.load("register_sync",r.ROOT).discover(r,app)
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
            catalog = app.load("intake",r.ROOT).catalog(r,app)
            hashes = catalog["documents"]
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
            index = indices(hashes,receipts)
            counts = dict.fromkeys(STATES,0)
            counts.update(artifacts=0,documents=len(hashes),redacted=catalog["redacted"],
                          foreign_cases=catalog["foreign_cases"])
            rows = []
            for line,row in r.boundary["register_records"]("artifacts",files["artifact-register.csv"]):
                state,item = evaluate(row,hashes,index,offset<=counts["artifacts"]<offset+limit)
                counts[state] += 1
                counts["artifacts"] += 1
                if item is not None:
                    rows.append(dict(item,line=line))
            if r.read(app.MARK,exact=True)!=app.manifest(r):
                raise ValueError("baseline changed")
            result = dict(schema=1,revision=r.revision(db),counts=counts,read_only=True,
                          network_authorized=False,kinship_verified=False,coverage_complete=False,
                          next_action="review_candidates")
            if limit:
                end = offset+limit
                result.update(rows=rows,next_offset=end if end<counts["artifacts"] else None)
            return result


def summary(r,app):
    return inspect(r,app)["counts"]


def main(args,r,app,recheck):
    parser = argparse.ArgumentParser(prog="project relink",allow_abbrev=False)
    parser.add_argument("--json",required=True,action="store_true")
    parser.add_argument("--brief",action="store_true")
    parser.add_argument("--limit",type=int,default=20)
    parser.add_argument("--offset",type=int,default=0)
    a = parser.parse_args(args)
    if not 1<=a.limit<=100 or a.offset<0:
        raise ValueError("invalid relink page")
    recheck()
    result = inspect(r,app,a.offset,0 if a.brief else a.limit)
    recheck()
    print(json.dumps(result,sort_keys=True,separators=(",",":")))
