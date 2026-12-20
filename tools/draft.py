"""Private, immutable card drafts. Never retry a write or merge automatically."""
import argparse
from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import re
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


class Ambiguous(ValueError):
    """A document lies outside the supported Markdown subset."""


def boundaries(text,r):
    # Keep offsets into the original UTF-8 text. Newlines and the BOM count
    # as edits, including inside fenced code and before the first heading.
    seen = set()
    headings = []
    levels = []
    fence = None
    offset = 0
    for number,raw in enumerate(io.StringIO(text,newline=""),1):
        start = offset
        offset += len(raw)
        line = raw.rstrip("\r\n")
        if number==1:
            line = line.removeprefix("\ufeff")
        if fence:
            if fence.fullmatch(line):
                fence = None
            continue
        opening = re.match(r"^ {0,3}(`{3,}|~{3,})",line)
        if opening:
            token = opening[1]
            if token[0]=="`" and "`" in line[opening.end():]:
                raise Ambiguous("invalid_fence")
            fence = re.compile(r" {0,3}"+token[0]+"{"+str(len(token))+",}[ \t]*")
            continue
        if (re.match(r"^[ \t]*[><]",line)
                or (re.match(r"^[ \t]*(?:[-+*]|\d{1,9}[.)])[ \t]",line)
                    and any(token in line for token in ("#","```","~~~")))
                or re.fullmatch(r"[ \t]*(?:=+|-+)[ \t]*",line)
                or re.match(r"^[ \t]+(?:#|`{3}|~{3})",line)):
            raise Ambiguous("unsupported_markdown")
        match = re.fullmatch(r"(#{1,6})[ \t]+(.+)",line)
        if not match:
            if line.startswith("#"):
                raise Ambiguous("invalid_heading")
            continue
        if len(match[2])>256 or len(headings)>=4096:
            raise Ambiguous("unsupported_heading")
        title = re.sub(r"[ \t]+#+$","",match[2].strip()).strip()
        if not title.strip("#"):
            raise Ambiguous("unsupported_heading")
        try:
            r.events["text"](title,r.UNSAFE_CARD)
        except ValueError:
            raise Ambiguous("unsafe_heading") from None
        identity = r.canonical(" ".join(title.split()))
        if identity in seen:
            raise Ambiguous("duplicate_heading")
        seen.add(identity)
        headings.append((match[1]+" "+title,start,number))
        levels.append(len(match[1]))
    if fence:
        raise Ambiguous("unclosed_fence")
    if not headings:
        raise Ambiguous("no_headings")
    if len(set(levels))>1 and not (levels[0]==1 and set(levels[1:])=={2}):
        raise Ambiguous("nested_headings")
    return headings


def classify(report, bodies, r):
    texts = [body.decode("utf-8") for body in bodies]
    require(all("\0" not in text for text in texts))
    for field in ("conflicting_sections","store_only","draft_only","matching_changes","unchanged"):
        report[field] = []
    report.update(state="manual_review",warnings=[],lines={})
    try:
        layouts = [boundaries(text,r) for text in texts]
        labels = [[row[0] for row in layout] for layout in layouts]
        if not labels[0]==labels[1]==labels[2]:
            raise Ambiguous("heading_structure_changed")
    except Ambiguous as exc:
        report["warnings"].append(str(exc))
        return
    if any(layout[0][1] for layout in layouts):
        for layout in layouts:
            layout.insert(0,("(preamble)",0,1))
    for layout,text in zip(layouts,texts):
        layout.append((None,len(text),None))
    for i,(label,_,_) in enumerate(layouts[0][:-1]):
        base,current,draft = [text[layout[i][1]:layout[i+1][1]] for text,layout in zip(texts,layouts)]
        if current==draft:
            field = "unchanged" if draft==base else "matching_changes"
        elif current==base:
            field = "draft_only"
        elif draft==base:
            field = "store_only"
        else:
            field = "conflicting_sections"
        report[field].append(label)
        report["lines"][label] = [layout[i][2] for layout in layouts]
    report["state"] = "conflict" if report["conflicting_sections"] else "compared"


def sections(a,r,app):
    require(0<a.base<2**63 and r.eligible(a.key) and
            all(Path(name).suffix.lower() in {".md",".markdown"} for name in (a.key,a.path)))
    path = app.load("materials",r.ROOT).external(a.path,r,app)
    draft = r.reviewed_input(path,a.digest,"Markdown draft",limit=LIMIT)
    with closing(r.connect(r.DB)) as db:
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            _,retired = r.verify_snapshot(db,True)
        current = r.head(db,a.key)
        require(current and a.key not in retired)
        def read(vid):
            row = db.execute("select body from versions where id=? and path=? and kind='markdown' "
                             "and length(body)<=?",(vid,a.key,LIMIT)).fetchone()
            require(row)
            return row[0]
        base,latest = read(a.base),read(current[0])
        report = dict(schema=1,key=a.key,base=a.base,current_version=current[0],revision=r.revision(db),
                      base_sha256=r.sha(base),current_sha256=r.sha(latest),draft_sha256=a.digest,
                      applied=False,manual_review_required=True,line_order=["base","current","draft"])
        classify(report,(base,latest,draft),r)
        app.recheck()
        require(r.read(a.key,exact=True)==latest and
                r.reviewed_input(path,a.digest,"Markdown draft",limit=LIMIT)==draft)
    print(json.dumps(report))


def main(args,r,app):
    parser = argparse.ArgumentParser(prog="draft",allow_abbrev=False)
    sub = parser.add_subparsers(dest="action",required=True)
    p = sub.add_parser("sections",allow_abbrev=False)
    p.add_argument("key")
    p.add_argument("base",type=int)
    p.add_argument("path")
    p.add_argument("digest")
    p.add_argument("--json",action="store_true",required=True)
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
    if a.action=="sections":
        return sections(a,r,app)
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
