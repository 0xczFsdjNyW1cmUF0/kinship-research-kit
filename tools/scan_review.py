"""Escalate doubtful manuscript readings without discarding a candidate."""
import argparse
from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import sys


def require(ok):
    if not ok:
        raise ValueError("invalid or stale scan review")


def note(r):
    raw = sys.stdin.buffer.read(8193)
    require(len(raw)<=8192)
    return r.events["text"](raw.decode("utf-8-sig").strip(),r.UNSAFE_CARD)


def verify(item,r,app):
    path = item["file"]
    ext = Path(path).suffix.casefold()
    expected = {".jpeg":".jpg",".tiff":".tif"}.get(ext,ext)
    gate = app.load("dispatch",r.ROOT)
    index = app.load("local_index",r.ROOT)
    gate.selected_file(path,{".pdf",".png",".jpg",".jpeg",".tif",".tiff"},index)
    raw = r.read(path,exact=True)
    require(r.sha(raw)==item["sha256"] and app.load("capture",r.ROOT).suffix(raw)==expected)


def task_id(r,item):
    return "@krk-scan-"+r.sha(json.dumps(item,sort_keys=True).encode())


def flag_card(item,key,base):
    return dict(id=key[1:],branch="scan-review",kind="handoff",base=base,
                status="pending",source=json.dumps(item,sort_keys=True,ensure_ascii=False),
                summary=item["reason"],next="Request human reading of original")


def main(args,r,app):
    parser = argparse.ArgumentParser(prog="scan-review",allow_abbrev=False,
                 epilog="Use research readings --json to collect questions or request missing originals.")
    sub = parser.add_subparsers(dest="action",required=True)
    for action in ("queue","flag","resolve"):
        p = sub.add_parser(action,allow_abbrev=False)
        p.add_argument("--json",action="store_true",required=True)
        if action=="queue":
            p.add_argument("--all",action="store_true")
        elif action=="flag":
            p.add_argument("file")
            p.add_argument("sha256")
            for field in ("author","resource","locator","range"):
                p.add_argument("--"+field,required=True)
        else:
            p.add_argument("key")
            p.add_argument("--version",type=int,required=True)
            p.add_argument("--reviewer",required=True)
            p.add_argument("--verdict",choices=("possible","excluded","unclear"),required=True)
            for field in ("human","original-read"):
                p.add_argument("--"+field,action="store_true",required=True)
    a = parser.parse_args(args)
    writing = a.action!="queue"
    if writing:
        message = note(r)
    with closing(r.connect(r.DB,writing)) as db:
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            _,retired=r.verify_snapshot(db,True)
        revision = r.revision(db)
        legacy = []
        rows = {x["key"]:x for x in r.review["scan_rows"](db,legacy)}
        groups=list(r.review["reading_groups"](db))
        if not writing:
            result=queue(db,r,app,retired,rows,groups,legacy)
            if a.all:
                result["reviews"] = list(rows.values())
            print(json.dumps(result))
            return
        if a.action=="flag":
            r.events["identifier"](a.resource,r.UNSAFE_CARD)
            for value in (a.file,a.locator,a.range):
                r.events["text"](value,r.UNSAFE_CARD)
            author = a.author
            r.check_author(author)
            item = dict(schema=1,file=a.file,sha256=a.sha256,resource=a.resource,
                        locator=a.locator,range=a.range,reason=message,author=author)
            key = task_id(r,item)
            require(key not in rows)
            status,base = "pending",0
        else:
            key = a.key
            require(key in rows and rows[key]["version"]==a.version)
            item = {k:v for k,v in rows[key].items() if k not in ("key","version","status","previous_verdict")}
            author = a.reviewer
            r.check_author(author)
            require(author.casefold()!=item["author"].casefold())
            require(all(q["worker"].casefold()!=author.casefold() for g in groups if g["task"]==key
                        for q in g["questions"]))
            item.update(reviewer=author,reading=message,human=True,original_read=True)
            status,base = a.verdict,a.version
        verify(item,r,app)
        def recheck():
            app.recheck()
            verify(item,r,app)
        card = dict(id=key[1:],branch="scan-review",kind="handoff",base=base,
                    status=status,source=json.dumps(item,sort_keys=True,ensure_ascii=False),
                    summary=message,next="Request human reading of original" if status in ("pending","unclear","stale")
                    else "Check source and identity before updating search coverage")
        if a.action=="flag":
            card=flag_card(item,key,base)
        db.rollback()
        version = r.write_cards(db,author,[card],expected=revision,recheck=recheck,scan=True)
        print(json.dumps(dict(schema=1,key=key,version=version,status=status,
                              coverage_complete=False,identity_authenticated=False)))


def queue(db,r,app,retired,rows,groups,legacy):
    revision=r.revision(db)
    for group in groups:
        if group["task"]:
            require(group["task"] in rows)
            rows[group["task"]].update(questions=group["questions"],related_media=group["media"],
                                       superseded_media=group.get("superseded_media",[]))
    readings=app.load("material_reading",r.ROOT).queue(db,r,app,retired=retired)
    result = dict(schema=1,revision=revision,legacy_collisions=legacy,identity_authenticated=False,
                  material_readings=readings,original_requests=[x for x in groups if not x["task"]],
                  better_copy=[v["artifact_id"] for v in readings if v["status"] in {"unclear","unreadable"}],
                  inspect_changed=[v["artifact_id"] for v in readings if v["status"] in {"stale_reading","invalid_review_record"}],
                  pending=[x for x in rows.values() if x["status"] in ("pending","unclear","stale")],
                  possible=[x for x in rows.values() if x["status"]=="possible"])
    return result
