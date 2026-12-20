"""Receive a reviewed browser download. No remote locator is ever opened."""
import json
import os
from pathlib import Path
import re
import tempfile

FOLDER = "evidence-v1"
LIMIT = 256*1024**2
TAGS = {
    "INDI":set("ADOP BAPM BARM BASM BIRT BLES BURI CAST CENS CHR CHRA CONF CREM DEAT DSCR EDUC EMIG EVEN FACT FCOM GRAD IDNO IMMI NATI NATU NCHI NMR OCCU ORDN PROP RELI RESI RETI TITL WILL PROB".split()),
    "FAM":set("ANUL CENS DIV DIVF ENGA EVEN MARB MARC MARL MARR MARS RESI".split())}



def require(value):
    if not value:
        raise ValueError("invalid or changed evidence receipt")


def suffix(data):
    # Signature screening only. Never render, extract, execute or parse active content.
    for magic,extension in ((b"%PDF-",".pdf"),(b"\x89PNG\r\n\x1a\n",".png"),
                            (b"\xff\xd8\xff",".jpg"),(b"MM\x00*",".tif"),(b"II*\x00",".tif")):
        if data.startswith(magic):
            return extension
    raise ValueError("unsupported download")


def validate(item,r,gate,index):
    r.events["fields"](item,"schema tree tree_sha256 xref event line artifact resource locator captured_at sha256")
    require(type(item["schema"]) is int and item["schema"]==1)
    require(type(item["line"]) is int and item["line"]>=0)
    for k in item.keys()-{"schema","line"}:
        r.events["text"](item[k],r.UNSAFE_CARD)
        require(item[k].strip()==item[k] and len(item[k])<=512)
    for k in ("xref","resource","artifact"):
        r.events["identifier"](item[k],r.UNSAFE_CARD)
    require(re.fullmatch("[A-Z_0-9]+",item["event"]))
    for k in ("tree_sha256","sha256"):
        require(re.fullmatch("[0-9a-f]{64}",item[k]))
    gate.selected_file(item["tree"],{".ged"},index,tree=True)
    r.events["validate_timestamp"](item["captured_at"],item["captured_at"][:10])


def entries(r,app,gate,index):
    root = r.ROOT/FOLDER
    if not os.path.lexists(root):
        return
    app.check_folder(root)
    seen = {}
    for folder in sorted(root.iterdir()):
        require(re.fullmatch("[0-9a-f]{64}",folder.name))
        app.check_folder(folder)
        files = sorted(folder.iterdir())
        media = [p for p in files if p.stem=="source" and p.suffix in {".pdf",".png",".jpg",".tif"}]
        require(len(media)==1 and len(files)>1)
        key = media[0].relative_to(r.ROOT).as_posix()
        for p in files:
            if p==media[0]:
                continue
            require(re.fullmatch("[0-9a-f]{64}[.]json",p.name))
            raw = r.read(p.relative_to(r.ROOT).as_posix(),exact=True)
            require(r.sha(raw)==p.stem)
            item = json.loads(raw,object_pairs_hook=r.unique_object)
            validate(item,r,gate,index)
            require(item["sha256"]==folder.name)
            require(seen.setdefault(item["artifact"],key)==key)
            yield p.name,key,item


def bindings(app,r,tree):
    allowed = set()
    for depth,xid,tag,value,line in app.load("validate_gedcom",r.ROOT).validated_fields(tree,numbered=True):
        if depth==0:
            owner,kind = xid,tag
            if kind in TAGS:
                allowed.add((owner,kind,0))
        elif depth==1 and kind in TAGS and tag in TAGS[kind]:
            allowed.add((owner,tag,line))
    return allowed


def valid_event(item,allowed):
    label = item["xref"],item["event"],item["line"]
    if item["line"]==0:
        return any((item["xref"],kind,0) in allowed and item["event"] in tags
                   for kind,tags in TAGS.items())
    return label in allowed


def selected(pairs,r,app,gate,index,*,allowed_trees=None):
    checked = {}
    trees = {}
    items = []
    if allowed_trees is None:
        allowed_trees = app.load("intake",r.ROOT).scope(r,app)["trees"]
    for name,key,item in entries(r,app,gate,index):
        if item["tree"] not in allowed_trees:
            continue
        if pairs is not None and (item["xref"],item["event"]) not in pairs:
            continue
        if key not in checked:
            data = r.read(key,exact=True)
            require(key.endswith(suffix(data)))
            checked[key] = r.sha(data)
        require(checked[key]==item["sha256"])
        path = item["tree"]
        if path not in trees:
            tree = r.read(path,exact=True)
            trees[path] = r.sha(tree),bindings(app,r,tree)
        digest,allowed = trees[path]
        current = digest==item["tree_sha256"]
        require(not current or valid_event(item,allowed))
        items.append(dict(item,file=key,receipt=name,tree_current=current,
                          event_linked=item["line"]>0 and current))
    return items


def saved(a,r,app,gate,index):
    items = selected({(a.xref,a.event)},r,app,gate,index)
    return dict(schema=1,items=items,verified_fact=False,coverage_complete=False)


def capture(a,r,app,gate,index):
    identity = r.ROOT.lstat()
    with r._sqlite_guard["directory_lock"](r.ROOT/FOLDER,identity):
        require(os.path.samestat(identity,r.ROOT.lstat()))
        return locked_capture(a,r,app,gate,index)


def locked_capture(a,r,app,gate,index):
    for path in (a.source,a.plan):
        require(Path(path).is_absolute())
        app.checked_path(path)
    raw = r.reviewed_input(a.plan,a.digest,"receipt",limit=65536)
    item = json.loads(raw.decode("utf-8-sig"),object_pairs_hook=r.unique_object)
    validate(item,r,gate,index)
    require(item["tree"] in app.load("intake",r.ROOT).scope(r,app)["trees"])
    tree = r.read(item["tree"],exact=True)
    require(r.sha(tree)==item["tree_sha256"])
    require(valid_event(item,bindings(app,r,tree)))
    source = Path(a.source)
    digest = item["sha256"]
    require(source.lstat().st_size<=LIMIT)
    data = r.reviewed_input(source,digest,"download",limit=LIMIT)
    require(len(data)<=LIMIT and index.check_disk()-len(data)>=5*1024**3)
    filename = "source"+suffix(data)
    parent = r.ROOT/FOLDER
    target = parent/digest
    key = (target/filename).relative_to(r.ROOT).as_posix()
    payload = gate.encode(item)
    name = r.sha(payload)+".json"
    existing = duplicate = False
    for stored,path,other in entries(r,app,gate,index):
        if other["artifact"]==item["artifact"]:
            require(path==key)
        if path==key:
            existing = True
            require(r.sha(r.read(key,exact=True))==digest)
            if stored==name:
                duplicate = True
    if duplicate:
        return dict(schema=1,state="existing",file=key,receipt=name,coverage_complete=False)
    # A new content directory and first receipt appear together. Further associations
    # are immutable files, each published with an exclusive rename.
    r.private(parent)
    dest = target if existing else parent
    app.check_folder(dest)
    original = dest.lstat()
    with tempfile.TemporaryDirectory(dir=dest,prefix=".incoming-") as tmp:
        temp = Path(tmp)
        app.check_folder(temp)
        app.write_new(temp/name,payload)
        if not existing:
            app.write_new(temp/filename,data)
        require(item["tree"] in app.load("intake",r.ROOT).scope(r,app)["trees"])
        require(r.read(item["tree"],exact=True)==tree and
                r.reviewed_input(a.plan,a.digest,"receipt",limit=65536)==raw and
                r.reviewed_input(source,digest,"download",limit=LIMIT)==data)
        app.check_folder(parent)
        app.check_folder(dest)
        require(os.path.samestat(original,dest.lstat()))
        if existing:
            require(r.sha(r.read(key,exact=True))==digest)
            r.case_format["publish"](temp/name,target/name)
        else:
            r.case_format["publish"](temp,target)
    require(r.sha(r.read(key,exact=True))==digest and r.read(f"{FOLDER}/{digest}/{name}",exact=True)==payload)
    return dict(schema=1,state="saved",file=key,receipt=name,coverage_complete=False)
