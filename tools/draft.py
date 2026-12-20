"""Private, immutable card drafts. Never retry a write or merge automatically."""
import argparse
from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile

LIMIT = 4*1024*1024


def require(ok):
    if not ok:
        raise ValueError("invalid or stale card draft")


def decode(raw,r):
    require(len(raw)<=LIMIT)
    try:
        data = json.loads(raw.decode("utf-8-sig"),object_pairs_hook=r.unique_object)
    except (ValueError,RecursionError):
        raise ValueError("invalid draft JSON") from None
    require(isinstance(data,dict))
    return data


def comparison(db,r,card):
    key = "@"+card["id"]
    head = r.head(db,key)
    current = head[0] if head else 0
    base = card["base"]
    def load(vid):
        if not vid:
            return {}
        row = db.execute("select body from versions where path=? and id=?",(key,vid)).fetchone()
        require(row)
        return json.loads(row[0])
    original,live = load(base),load(current)
    def changed(left,right):
        return {k for k in left.keys()|right.keys() if k!="base" and left.get(k)!=right.get(k)}
    theirs,mine = changed(original,live),changed(original,card)
    return dict(key=key,base=base,current_version=current,state="ready" if current==base else "conflict",
                changed_in_store=sorted(theirs),changed_in_draft=sorted(mine),
                conflicting_fields=sorted(theirs & mine & changed(live,card)))


def main(args,r,app):
    parser = argparse.ArgumentParser(prog="draft",allow_abbrev=False)
    sub = parser.add_subparsers(dest="action",required=True)
    for action in ("save","inspect","apply"):
        p = sub.add_parser(action,allow_abbrev=False)
        p.add_argument("path")
        p.add_argument("--json",action="store_true",required=True)
        if action=="save":
            p.add_argument("--author",required=True)
        else:
            p.add_argument("digest")
        if action=="apply":
            p.add_argument("--review",required=True)
    a = parser.parse_args(args)
    saving = a.action=="save"
    path = app.load("materials",r.ROOT).external(a.path,r,app,new=saving)
    workspace = r.workspace_id()
    if saving:
        card = decode(sys.stdin.buffer.read(LIMIT+1),r)
        item = dict(schema=1,workspace=workspace,author=a.author,card=card)
        raw = json.dumps(item,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()
        require(len(raw)<=LIMIT)
    else:
        raw = r.reviewed_input(a.path,a.digest,"draft",limit=LIMIT)
        item = decode(raw,r)
        r.events["fields"](item,"schema workspace author card")
        require(type(item["schema"]) is int and item["schema"]==1 and item["workspace"]==workspace)
        card = item["card"]
    r.check_author(item["author"])
    with closing(r.connect(r.DB,a.action=="apply")) as db:
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            _,retired = r.verify_snapshot(db,True)
        revision = r.revision(db)
        r.validate_payload(card,r.extended_format(db))
        require(not card["id"].startswith(("krk-dispatch-","krk-decision-","krk-scan-")) and
                0<=card["base"]<2**63)
        # Reuse the normal event validator before persisting private input.
        r.events["History"]().validate(db,card,2**63,r.UNSAFE_CARD,r.boundary,structure_only=True)
        history = r.events["History"]()
        r.validate_state(db,history=history)
        report = comparison(db,r,card)
        if report["state"]=="ready":
            try:
                history.validate(db,card,revision+1,r.UNSAFE_CARD,r.boundary)
                r.review["guard"](db,report["key"],card,r.events["Invalid"])
            except r.events["Invalid"] as exc:
                report.update(state="blocked",reason=str(exc).split()[0])
        digest = r.sha(raw)
        report.update(schema=1,revision=revision,sha256=digest,applied=False)
        if saving:
            app.load("local_index",r.ROOT).check_disk()
            parent = path.parent.stat()
            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                stage = Path(tmp)/"draft"
                app.write_new(stage,raw)
                app.recheck()
                app.check_folder(path.parent)
                require(r.os.path.samestat(parent,path.parent.stat()) and r.workspace_id()==workspace)
                r.case_format["publish"](stage,path)
        def recheck():
            app.recheck()
            if a.action=="apply":
                r.verify_documents(db,retired)
            require(r.workspace_id()==workspace and r.reviewed_input(str(path),digest,"draft",limit=LIMIT)==raw)
        recheck()
        if not saving and report["state"]=="ready":
            report["review_sha256"] = r.sha(json.dumps([workspace,report],sort_keys=True).encode())
        if a.action=="apply":
            require(a.review==report.get("review_sha256"))
            db.rollback()
            with redirect_stdout(io.StringIO()) as out:
                r.write_cards(db,item["author"],[card],expected=revision,recheck=recheck)
            report = dict(json.loads(out.getvalue()),applied=True,sha256=digest)
        print(json.dumps(report))
