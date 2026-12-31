"""Offline secondary index. No research, remote clients or tree writes."""
import sys
def offline(event, args):
    if event.startswith("socket."):
        raise PermissionError("offline")
if "_guarded_dependencies" in globals():
    _sqlite_guard,boundary=_guarded_dependencies()
else:
    sys.addaudithook(offline)

import argparse, csv, hashlib, io, json, os, re, shutil, sqlite3, stat, subprocess, time
from pathlib import Path
from contextlib import closing

import runpy
if "_guarded_dependencies" not in globals():
    _sqlite_guard=runpy.run_path(str(Path(__file__).resolve().with_name('private_sqlite.py')))
    boundary=runpy.run_path(str(Path(__file__).resolve().with_name('boundary.py')))
open_private_db=_sqlite_guard['open_private_db']

if __name__ == '__main__' and 'WORKSPACE' not in globals():
    raise SystemExit('Use toolkit.py')
ROOT = globals().get('WORKSPACE', Path(__file__).resolve().parents[1])
CACHE = ROOT / ".local-index"
CASE = "registers/"
DOCS = {"plan":"RESEARCH-PLAN.md",
        "log":CASE+"search-log.csv","search":CASE+"search-register.csv",
        "claims":CASE+"claims-register.csv","artifacts":CASE+"artifact-register.csv"}
OPTIONAL = {"people":"person-register.csv", "relations":"relationship-register.csv",
            "history":"claims-history.csv"}
for kind, name in OPTIONAL.items():
    if os.path.lexists(ROOT / CASE / name):
        DOCS[kind] = CASE + name
FIELDS = boundary['FIELDS']
EXT = set(".md .txt .tsv .csv .jsonl .json .xml .docx .doc .xlsx .xls .html .htm .pdf .djvu .png .jpg .jpeg .heic .tif .tiff .webp .jp2 .zip .gz".split())
SKIP = {"originals","work-tmp","venv","node_modules","__pycache__","skills","conversation","gedcom-working","before","discard"}
# The exchange layer handles the optional register separately. Do not make
# correspondence a general catalog, OCR, or file comparison input.
CORRESPONDENCE = {"requests","request-register.csv"}
INDEX_SKIP = SKIP | CORRESPONDENCE

def visible_history(path):
    # Older, still sealed revisions may name letters removed from inventory.
    return not any(part.casefold() in CORRESPONDENCE for part in path.split("/"))

def sha(b):
    return hashlib.sha256(b).hexdigest()

def check_components(parts, explicit_gedcom):
    """Only explicit tree validation may read a .ged directly under gedcom-working."""
    if explicit_gedcom and (not parts or Path(parts[-1]).suffix.lower() != ".ged"):
        raise ValueError("expected a GEDCOM file")
    for i,part in enumerate(parts):
        if explicit_gedcom and i == len(parts)-2 and part == "gedcom-working":
            continue
        if part.startswith(".") or part.casefold() in INDEX_SKIP or boundary["RECOVERY_BUNDLE"].fullmatch(part):
            raise ValueError("excluded path")

def local(name, *, explicit_gedcom=False):
    p = Path(name)
    if p.is_absolute() or '..' in p.parts or not p.parts:
        raise ValueError("relative project files only")
    check_components(p.parts, explicit_gedcom)
    q = ROOT
    for part in p.parts:
        q = q / part
        if q.is_symlink() or q.stat().st_dev != ROOT.stat().st_dev:
            raise ValueError("link or mount")
    if not q.is_file() or q.stat().st_nlink!=1:
        raise ValueError("regular files only")
    return q

def read(name, *, explicit_gedcom=False):
    if boundary["windows"]:
        parts = boundary["windows"]["check_key"](name)
        check_components(parts, explicit_gedcom)
        return boundary["windows"]["read"](ROOT, name)
    local(name, explicit_gedcom=explicit_gedcom)
    rel=Path(name)
    exact=True
    # Pin every parent during traversal. A later path replacement must not redirect a read.
    from contextlib import ExitStack
    with ExitStack() as stack:
        flags=os.O_RDONLY|os.O_NOFOLLOW
        root_fd=os.open(ROOT,flags|os.O_DIRECTORY)
        stack.callback(os.close,root_fd)
        fd=root_fd
        root_info=os.fstat(root_fd)
        chain=[]
        for i,part in enumerate(rel.parts):
            if exact and part not in os.listdir(fd):
                raise ValueError('missing or noncanonical path '+str(rel))
            before=os.stat(part,dir_fd=fd,follow_symlinks=False)
            last=i==len(rel.parts)-1
            if not last and (before.st_uid!=os.getuid() or before.st_mode&0o077):
                raise ValueError("private input directory required")
            if (before.st_dev!=root_info.st_dev or
                    (last and (not stat.S_ISREG(before.st_mode) or before.st_nlink!=1)) or
                    (not last and not stat.S_ISDIR(before.st_mode))):
                raise ValueError('unsafe path component')
            child=os.open(part,flags|(os.O_NONBLOCK if last else os.O_DIRECTORY),dir_fd=fd)
            stack.callback(os.close,child)
            info=os.fstat(child)
            if not os.path.samestat(info,before) or (last and info.st_nlink!=1):
                raise ValueError('input replaced')
            chain.append((fd,part,info))
            fd=child
        with os.fdopen(fd,'rb',closefd=False) as stream:
            data=stream.read()
        if not os.path.samestat(root_info,ROOT.lstat()):
            raise ValueError('root replaced')
        for parent,part,expected in chain:
            current=os.stat(part,dir_fd=parent,follow_symlinks=False)
            if not os.path.samestat(current,expected):
                raise ValueError('path replaced')
        if (current.st_nlink!=1 or info.st_ctime_ns!=current.st_ctime_ns or
                info.st_mtime_ns!=current.st_mtime_ns or info.st_size!=len(data)):
            raise ValueError('input changed')
        boundary['restricted'](current)
        return data


def fingerprint(s):
    return f"{s.st_size}:{s.st_mtime_ns}:{s.st_ctime_ns}:{s.st_ino}"

def inventory(start=None,*,include_markdown=False,markers=None):
    if start and any(part.casefold() in INDEX_SKIP for part in start.relative_to(ROOT).parts):
        return
    extensions = EXT | {".markdown"} if include_markdown else EXT
    def fail(err):
        raise err
    device = ROOT.stat().st_dev
    for root,dirs,files in os.walk(start or ROOT,onerror=fail):
        p = Path(root)
        if markers is not None:
            names,seen = markers
            seen.update((p/x).relative_to(ROOT).as_posix() for x in names.intersection(files+dirs))
        dirs[:] = [x for x in dirs if not x.startswith('.') and x.casefold() not in INDEX_SKIP
                   and not boundary["RECOVERY_BUNDLE"].fullmatch(x)
                   and not (p/x).is_symlink() and (p/x).stat().st_dev==device]
        # Resolve the shared prefix once. Still lstat every eligible entry
        # on each pass, even if its directory and the DB revision are unchanged.
        prefix = "" if p==ROOT else p.relative_to(ROOT).as_posix()+"/"
        for x in files:
            if x.startswith('.') or os.path.splitext(x)[1].lower() not in extensions or '.bak-' in x or x.casefold() in INDEX_SKIP:
                continue
            s = os.lstat(os.path.join(root,x))
            if stat.S_ISREG(s.st_mode) and s.st_dev==device and s.st_nlink==1:
                yield prefix+x,fingerprint(s)

def clean(text):
    text = re.sub(r'(?i)\b(?:https?|file|codex)://\S+','[link]',text)
    return ' '.join(text.split())

def rows(kind,data):
    if kind in FIELDS:
        for number,ref,body in boundary["register_rows"](kind,data):
            yield number,ref,clean(body)
    else:
        text=data.decode('utf-8-sig')
        for i,line in enumerate(text.splitlines(),1):
            m=re.match(r"^\|\s*([^\W\d_]+\d+)\s*(?:\||·)",line)
            if m:
                yield i,m[1],clean(line)
            elif kind=="plan" and line.startswith("|") and re.search(r"[^\W\d_]+\d+",line):
                yield i,"",clean(line)
def fold(s):
    return s.casefold().replace('ё','е')

def entry_digest(db):
    data=list(db.execute("select kind,line,ref,body from entries order by rowid"))
    return sha(json.dumps(data,ensure_ascii=False,allow_nan=False).encode())

def history_digest(db):
    result=hashlib.sha256()
    for query in ('select id,at from revisions order by id',
                  'select rev,op,path from changes order by rowid',
                  'select path,stamp from files order by path'):
        result.update(json.dumps(db.execute(query).fetchall(),ensure_ascii=False,allow_nan=False).encode())
    return result.hexdigest()

def history_floor(db):
    if not db.execute("select 1 from sqlite_master where type='table' and name='history_seal'").fetchone():
        return None
    rows=db.execute("select floor,digest from history_seal").fetchall()
    if len(rows)!=1:return None
    floor,digest=rows[0]
    if type(floor)!=int or not 1<=floor<=(revision(db) or 0):return None
    if digest!=sha(f'{floor}:{history_digest(db)}'.encode()):return None
    return floor

def entries_valid(db,*,previous=False):
    if not db.execute("select 1 from sqlite_master where type='table' and name='entry_seal'").fetchone():
        return False
    # Bind source hashes to the file stamps already covered by the history seal.
    sources=dict(db.execute("select kind,digest from sources"))
    docs=DOCS
    if previous:
        # A newly approved optional register is absent from the sealed inventory.
        docs={k:v for k,v in DOCS.items() if k not in OPTIONAL}
        for kind,name in OPTIONAL.items():
            if db.execute("select 1 from files where path=?",(CASE+name,)).fetchone():
                docs[kind]=CASE+name
    if sources.keys()!=docs.keys():return False
    for kind,name in docs.items():
        row=db.execute("select stamp from files where path=?",(name,)).fetchone()
        if not row or row[0].rsplit(':',1)[-1]!=sources[kind]:return False
    return db.execute("select rev,digest from entry_seal").fetchall()==[(revision(db),entry_digest(db))]

def sealed(db,*,previous=False):
    return history_floor(db) is not None and entries_valid(db,previous=previous)

def refresh(db,*,adopt=None,initialize=False,check_sources=None):
    db.execute("begin immediate")
    if check_sources and (db.execute("pragma integrity_check").fetchall()!=[("ok",)] or not sealed(db,previous=True)):
        raise ValueError("review damaged catalog before refresh")
    existing={name for name, in db.execute("select name from sqlite_master where type='table'")}
    floor=1
    if initialize:
        if existing or adopt is not None:
            raise ValueError('initialization requires an empty new catalog')
        floor=time.time_ns()//1000
    elif not existing and db.execute("pragma database_list").fetchone()[2]:
        raise ValueError('catalog lost its schema, restore a verified snapshot')
    if existing:
        if not {'files','revisions','changes'}<=existing:
            raise ValueError('incomplete catalog history')
        if adopt is not None:
            if ('history_seal' in existing or not revision(db) or not entries_valid(db)
                    or adopt!=history_digest(db)):
                raise ValueError('unapproved history migration')
            floor=revision(db)+1
        else:
            floor=history_floor(db)
            if floor is None:
                raise ValueError('unverified catalog history, restore a verified snapshot')
    elif adopt is not None:
        raise ValueError('missing legacy index')
    db.execute("create table if not exists history_seal(floor integer primary key,digest text not null)")
    db.execute("create table if not exists files(path text primary key, stamp text)")
    db.execute("create table if not exists revisions(id integer primary key, at integer)")
    db.execute("create table if not exists changes(rev integer, op text, path text)")
    db.execute("create table if not exists entries(kind text, line integer, ref text, body text)")
    db.execute("create table if not exists sources(kind text primary key, digest text)")
    db.execute("create table if not exists entry_seal(rev integer primary key,digest text not null)")
    previous=entry_digest(db)
    trusted=entries_valid(db)
    old=dict(db.execute("select * from files"))
    new=dict(inventory())
    # Invalidate derived cards on parser changes even when input files are unchanged.
    engine=Path(__file__).read_bytes()
    new["tools/local_index.py"]=sha(engine)
    populated={kind for kind, in db.execute("select distinct kind from entries")}
    db.execute("delete from entries")
    db.execute("delete from sources")
    counts={}
    for kind,name in DOCS.items():
        data=read(name)
        if new[name]!=fingerprint(local(name).stat()):
            raise ValueError("registry changed during refresh")
        records=list(rows(kind,data))
        if not records and ((kind not in FIELDS and data) or kind in populated):
            raise ValueError("empty registry "+kind)
        counts[kind]=len(records)
        db.executemany("insert into entries values(?,?,?,?)",[(kind,*r) for r in records])
        digest=sha(data)
        new[name]+=':'+digest
        db.execute("insert or replace into sources values(?,?)",(kind,digest))
    for name in sorted(new):
        if not (name.startswith("reports/") and name.endswith(("/README.md","/result.md","/index-card.tsv"))):
            continue
        data=read(name)
        if new[name]!=fingerprint(local(name).stat()):
            raise ValueError("report changed during refresh")
        new[name]+=':'+sha(data)
        if name.endswith(".tsv"):
            if not data.strip():
                raise ValueError("empty card "+name)
            for i,line in enumerate(data.decode("utf-8-sig").splitlines(),1):
                fields=line.split("\t")
                if len(fields)!=5 or not all(x.strip() for x in fields):
                    raise ValueError(f"{name}:{i} invalid card")
                db.execute("insert into entries values(?,?,?,?)",(name,i,fields[0],clean(line)))
                counts["cards"]=counts.get("cards",0)+1
        else:
            for i,line in enumerate(data.decode("utf-8-sig").splitlines(),1):
                if line.startswith("# "):
                    db.execute("insert into entries values(?,?,?,?)",(name,i,"",clean(line)))
                    counts["reports"]=counts.get("reports",0)+1
                    break
    changes=[('+' if p not in old else '-' if p not in new else '~',p)
             for p in sorted(old.keys() | new.keys()) if old.get(p)!=new.get(p)]
    digest=entry_digest(db)
    if not changes and (adopt is not None or not trusted or previous!=digest):
        changes.append(('~','tools/local_index.py'))
    if changes:
        rev=db.execute("insert into revisions(id,at) values(?,?)",(floor if initialize else None,int(time.time()))).lastrowid
        db.executemany("insert into changes values(?,?,?)",[(rev,*r) for r in changes])
        db.executemany("delete from files where path=?",[(p,) for op,p in changes if op=='-'])
        db.executemany("insert or replace into files values(?,?)",[(p,new[p]) for op,p in changes if op!='-'])
    db.execute("delete from entry_seal")
    db.execute("insert into entry_seal values(?,?)",(revision(db),digest))
    db.execute("delete from history_seal")
    db.execute("insert into history_seal values(?,?)",(floor,sha(f'{floor}:{history_digest(db)}'.encode())))
    if check_sources:
        # Bind the bytes used for entries to the approved primary revision before publishing.
        inputs=set(DOCS.values())
        inputs.update(k for k in new if k.startswith("reports/") and k.endswith(("/README.md","/result.md")))
        check_sources({name:new[name].rsplit(":",1)[1] for name in inputs})
        for name in sorted(inputs):
            if new[name]!=fingerprint(local(name).stat())+":"+sha(read(name)):
                raise ValueError("index source changed before commit")
        db.check_paths()
    db.commit()
    print("rev",revision(db),"files",len(new),"changes",len(changes),counts)

def revision(db):
    return db.execute("select max(id) from revisions").fetchone()[0]

def display(db,a):
    db.execute("begin")
    rev=revision(db)
    engine=db.execute("select stamp from files where path='tools/local_index.py'").fetchone()
    if not engine or engine[0]!=sha(Path(__file__).read_bytes()):
        raise ValueError("stale index engine, refresh")
    if {r[0] for r in db.execute("select kind from sources")}!=set(DOCS):
        raise ValueError("incomplete source list, refresh")
    floor=history_floor(db)
    if floor is None:
        raise ValueError('unverified catalog history, restore a verified snapshot')
    if not entries_valid(db):
        raise ValueError("damaged index entries, refresh")
    print("snapshot",rev,"offline leads only, verify sources")
    stale=[k for k,h in db.execute("select * from sources") if sha(read(DOCS[k]))!=h]
    if a.cmd=="card":
        reports=ROOT/'reports'
        if reports.is_symlink() or (reports.exists() and reports.stat().st_dev!=ROOT.stat().st_dev):
            raise ValueError("unsafe reports directory")
        suffixes=('/README.md','/result.md','/index-card.tsv')
        actual={p for p,_ in inventory(reports) if p.endswith(suffixes)} if reports.is_dir() else set()
        saved={p:v for p,v in db.execute("select path,stamp from files where path like 'reports/%'") if p.endswith(suffixes)}
        stale.extend(sorted(actual.symmetric_difference(saved)))
        for path in actual.intersection(saved):
            if sha(read(path))!=saved[path].rsplit(':',1)[-1]:
                stale.append(path)
    if stale:
        raise ValueError("stale registry, refresh: "+str(stale))
    if a.cmd=="delta":
        if not floor<=a.since<=rev:
            raise ValueError(f"unknown revision, recheck full scope from revision {floor}")
        hits=[f"{v} {op} {p}" for v,op,p in db.execute("select * from changes where rev>? order by rev,path",(a.since,))
              if fold(a.query) in fold(p) and visible_history(p)]
    elif a.cmd=="find":
        hits=[p for p, in db.execute("select path from files order by path")
              if fold(a.query) in fold(p) and visible_history(p)]
    else:
        q=fold(a.query)
        hits=[]
        used=set()
        for k,line,ref,body in db.execute("select * from entries order by case kind when 'plan' then 0 when 'legacy' then 1 else 2 end,kind,line"):
            target=fold(body)
            match=q in target
            if re.fullmatch(r'[а-яa-z]+-?\d+',q):
                match=re.search(r'(?<!\w)'+re.escape(q)+r'(?!\w)',target)
            if q!=fold(ref) and not match:
                continue
            if k in DOCS and k not in used:
                print(k,DOCS[k])
                used.add(k)
            snippet=body if a.full or len(body)<=240 else body[:240]+" […]"
            hits.append(f"{k}:{line} {snippet}")
    print("matches",len(hits),"offset",a.offset)
    stop=a.offset+a.limit
    for hit in hits[a.offset:stop]:
        print(hit)
    if len(hits)>stop:
        print("INCOMPLETE next --offset",stop)

def audit(data,first,last):
    if first<1 or last<first:
        raise ValueError("invalid expected range")
    seen=set()
    issues={k:[] for k in ('missing','duplicate','malformed','blank','suspect','outside','reordered')}
    previous=None
    for i,line in enumerate(data.decode('utf-8-sig').splitlines(),1):
        parts=line.split('\t')
        if not re.fullmatch('[0-9]+',parts[0]):
            issues['malformed'].append(f"L{i}")
            continue
        n=int(parts[0])
        if n<first or n>last:
            issues['outside'].append(n)
            continue
        if n in seen:
            issues['duplicate'].append(n)
        if previous is not None and n<previous:
            issues['reordered'].append(n)
        previous=n
        seen.add(n)
        if len(parts)!=3 or not parts[1].strip():
            issues['malformed'].append(f"{n}@L{i}")
        elif not parts[2].strip():
            issues['blank'].append(n)
        elif '�' in parts[2] or not any(c.isalpha() for c in parts[2]):
            issues['suspect'].append(n)
    issues['missing']=[n for n in range(first,last+1) if n not in seen]
    return {"sha256":sha(data),"range":[first,last],"seen":len(seen),
            "issues":{k:v for k,v in issues.items() if v},"visual":"unverified"}

def private(path):
    if path.is_symlink():
        raise ValueError("unsafe storage")
    path.mkdir(mode=0o700,exist_ok=True)
    if boundary["windows"]:
        return boundary["windows"]["private"](path, directory=True)
    s=path.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode & 0o077:
        raise ValueError("private storage required")

def check_disk():
    free=shutil.disk_usage(ROOT).free
    if free < 3*1024**3:
        raise ValueError("disk reserve, stop")
    return free

def vision_data(raw):
    def unique(pairs):
        obj=dict(pairs)
        if len(obj)!=len(pairs):
            raise ValueError("duplicate OCR field")
        return obj
    def unit(n):
        return type(n) in (float,int) and 0<=n<=1
    obj=json.loads(raw,object_pairs_hook=unique)
    if (not isinstance(obj,dict) or type(obj.get('revision')) is not int or
            obj['revision']<1 or not isinstance(obj.get('lines'),list)):
        raise ValueError("invalid OCR response")
    for line in obj['lines']:
        if (not isinstance(line,dict) or not isinstance(line.get('text'),str) or
                not line['text'].strip() or not unit(line.get('confidence'))):
            raise ValueError("invalid OCR line")
        box=line.get('box')
        if (not isinstance(box,list) or len(box)!=4 or
                not all(type(n) in (float,int) and -1e-7<=n<=1+1e-7 for n in box)):
            raise ValueError("invalid OCR box")
        x,y,w,h=box
        if w<=0 or h<=0 or x+w>1.000001 or y+h>1.000001:
            raise ValueError("invalid OCR bounds")
        # Vision may return a tiny negative origin at the edge of a scan.
        left,top = max(0,x),max(0,y)
        right,bottom = min(1,x+w),min(1,y+h)
        if right<=left or bottom<=top:
            raise ValueError("empty OCR bounds")
        if left!=x or top!=y or right!=x+w or bottom!=y+h:
            line["box"] = [left,top,right-left,bottom-top]
    return obj

ocr = runpy.run_path(str(Path(__file__).with_name("print_ocr.py")))


class InvalidImage(ValueError):
    pass


def ocr_failure(exc, apple):
    """Classify only known adapter failures. Never expose a child process diagnostic."""
    if isinstance(exc,InvalidImage):
        return "ocr_invalid_image"
    if apple:
        if isinstance(exc,PermissionError) and exc.filename=="/usr/bin/sandbox-exec":
            return "ocr_sandbox_denied"
        if isinstance(exc,FileNotFoundError) and exc.filename in ("/usr/bin/sandbox-exec","/usr/bin/swift"):
            return "ocr_unavailable"
        if isinstance(exc,subprocess.CalledProcessError):
            if (exc.returncode in (1,71) and (exc.stderr or b"").strip() in (
                    b"sandbox-exec: sandbox_apply: Operation not permitted",
                    b"sandbox-exec: sandbox_apply: Permission denied")):
                return "ocr_sandbox_denied"
            # Exit codes reserved by vision_local.swift.
            if exc.returncode==2:
                return "ocr_invalid_image"
            if exc.returncode==3:
                return "ocr_unavailable"
    return "ocr_failed"


def vision(name,word=None,*,tesseract=None,expected=None,include_lines=False):
    if check_disk()<=5*1024**3:
        raise ValueError("low disk: stop batch, coordinate before proceeding")
    if Path(name).suffix.lower() not in ('.jpg','.jpeg','.png'):
        raise InvalidImage("local PNG/JPEG required")
    data=read(name)
    if expected is not None and sha(data)!=expected:
        raise ValueError("changed print image")
    if not data.startswith((b'\xff\xd8\xff',b'\x89PNG\r\n\x1a\n')):
        raise InvalidImage("invalid image signature")
    if tesseract:
        engine = tesseract[2]
    else:
        helper=Path(__file__).with_name("vision_local.swift")
        if helper.is_symlink() or not helper.is_file():
            raise ValueError("untrusted OCR helper")
        engine=sha(helper.read_bytes()+os.uname().release.encode())
    digest=sha(data)
    folder=CACHE/'vision'
    private(folder)
    path=folder/(sha((engine+digest).encode())+'.json')
    if path.is_symlink():
        raise ValueError("unsafe cache")
    reused=path.exists()
    if not reused:
        if tesseract:
            result = vision_data(json.dumps(ocr["recognize"](data, tesseract)))
        else:
            response=subprocess.run(['/usr/bin/sandbox-exec','-p','(version 1)(allow default)(deny network*)',
                                     '/usr/bin/swift',str(helper)],input=data,stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE,check=True)
            result=vision_data(response.stdout)
        result.update(source_sha256=digest,engine=engine)
        import tempfile
        with tempfile.NamedTemporaryFile(dir=folder,delete=False,mode='w',encoding='utf-8') as f:
            json.dump(result,f,ensure_ascii=False)
        os.replace(f.name,path)
    result=vision_data(boundary["read_private"](path))
    if result.get('source_sha256')!=digest or result.get('engine')!=engine:
        raise ValueError("invalid cache")
    lines=result['lines']
    hits=[i for i,l in enumerate(lines,1) if word and fold(word) in fold(l['text'])]
    summary = dict(file=name,cache=path.relative_to(ROOT).as_posix(),reused=reused,lines=len(lines),
                weak=[i for i,l in enumerate(lines,1) if l['confidence']<0.7],
                hits=hits,visual="unverified" if lines else "blank")

    return (summary,lines) if include_lines else summary

def batch(a):
    data=read(a.manifest)
    records={}
    for i,line in enumerate(data.decode("utf-8-sig").splitlines(),1):
        fields=line.split('\t')
        if len(fields)!=3 or fields[2]!="print":
            raise ValueError(f"print-only OCR: unclassified or non-print row {i}")
        if not fields[0].isascii() or not re.fullmatch('[0-9]+',fields[0]) or int(fields[0])<1:
            raise ValueError(f"bad manifest row {i}")
        n=int(fields[0])
        if n<1 or n in records or not fields[1]:
            raise ValueError(f"invalid, duplicate or empty frame {n}")
        records[n]=fields[1]
    if a.first<1 or a.last<a.first:
        raise ValueError("invalid range")
    print(json.dumps({"manifest":a.manifest,"sha256":sha(data),"range":[a.first,a.last]}),flush=True)
    engine = None
    if any(a.first <= frame <= a.last for frame in records):
        if sys.platform == "darwin" and ocr["probe"]()["status"] == "unavailable":
            print(json.dumps(dict(finished=False, error="ocr_unavailable", engine="apple-vision",
                                  visual="unverified")))
            return 2
        if sys.platform != "darwin":
            try:
                engine = ocr["setup"]()
            except (ValueError, OSError):
                print(json.dumps(dict(finished=False, error="ocr_unavailable", engine="tesseract",
                                      required=["rus","eng"], visual="unverified")))
                return 2
    seen={}
    incomplete=False
    for n in range(a.first,a.last+1):
        if n not in records:
            print(json.dumps(dict(frame=n,error="missing")),flush=True)
            incomplete=True
            continue
        try:
            result = (vision(records[n],a.word,tesseract=engine) if engine else
                      vision(records[n],a.word))
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            print(json.dumps(dict(frame=n,finished=False,visual="unverified",
                                  error=ocr_failure(exc,engine is None))))
            return 2
        key=result['cache']
        if key in seen:
            result['same_image_as']=seen[key]
            incomplete=True
        seen[key]=n
        incomplete |= not result['lines']
        print(json.dumps(dict(frame=n,**result),ensure_ascii=False),flush=True)
    print(json.dumps({"finished":True,"gaps_or_duplicates":incomplete,"visual":"unverified"}))
    return 2 if incomplete else 0

def compare_hits(left,right):
    # Compare exact frame + OCR line including coordinates in two exports of one source.
    if Path(left).parent != Path(right).parent:
        raise ValueError("use exports from one job directory")
    sources={}
    for path,width in ((left,3),(right,2)):
        if path in sources:
            raise ValueError("two different inputs required")
        data=read(path)
        keys={}
        for i,line in enumerate(data.decode("utf-8-sig").splitlines(),1):
            fields=line.split("\t",width-1)
            if len(fields)!=width or not re.fullmatch('[0-9]+',fields[0]) or int(fields[0])<1 or not re.match(r'^\[\d+,\d+\] .+',fields[-1]):
                raise ValueError(f"{path}:{i} invalid hit")
            key=(int(fields[0]),fields[-1])
            keys.setdefault(key,[]).append(i)
        sources[path]=keys
    a,b=sources.values()
    return {"rows":[sum(map(len,x.values())) for x in (a,b)],
            "same_text_lines":[[a[k],b[k]] for k in a if k in b],
            "visual":"unverified"}

def positive(text):
    n=int(text)
    if n<=0:
        raise argparse.ArgumentTypeError("positive value required")
    return n

def initialize_catalog(path, adopt):
    import tempfile
    from contextlib import redirect_stdout
    from io import StringIO
    parent, current = _sqlite_guard["check_family"](path, True)
    if current is not None:
        raise ValueError("preserve existing catalog before initializing")
    output = StringIO()
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".build-") as tmp:
        stage = Path(tmp)/path.name
        with closing(open_private_db(stage, "rwc")) as db, redirect_stdout(output):
            refresh(db, adopt=adopt, initialize=True)
            if db.execute("pragma integrity_check").fetchall() != [("ok",)]:
                raise ValueError("invalid new catalog")
            db.check_paths()
        with _sqlite_guard["directory_lock"](path, parent):
            _, current = _sqlite_guard["check_family"](path, True)
            if current is not None:
                raise ValueError("catalog already created")
            _sqlite_guard["check_family"](stage)
            if set(stage.parent.iterdir()) != {stage}:
                raise ValueError("unexpected catalog sidecar")
            # link is atomic and never replaces an existing destination.
            if boundary["windows"]:
                os.link(stage, path)
            else:
                os.link(stage, path, follow_symlinks=False)
            stage.unlink()
    print(output.getvalue(), end="")


def main():
    boundary['location'](ROOT)
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='cmd',required=True)
    modes=sub.add_parser('refresh').add_mutually_exclusive_group()
    modes.add_argument('--initialize',action='store_true',help='create a missing index with a fresh baseline')
    modes.add_argument('--adopt-history',metavar='REVIEWED_SHA256',help='migrate an independently verified unsealed catalog')
    p=sub.add_parser('overlap')
    p.add_argument('left')
    p.add_argument('right')
    for cmd in ('find','card','delta'):
        p=sub.add_parser(cmd)
        if cmd=='delta':
            p.add_argument('since',type=positive)
        p.add_argument('query',nargs='?' if cmd=='delta' else None,default='')
        p.add_argument('--offset',type=int,default=0)
        p.add_argument('--limit',type=positive,default=10)
        if cmd=='card':
            p.add_argument('--full',action='store_true')
    for cmd in ('audit','vision','ocr'):
        p=sub.add_parser(cmd)
        p.add_argument('manifest')
        p.add_argument('first',type=positive)
        p.add_argument('last',type=positive)
        if cmd in ('vision','ocr'):
            p.add_argument('--word')
    a=parser.parse_args()
    if a.cmd=='overlap':
        print(json.dumps(compare_hits(a.left,a.right),separators=(',',':')))
        return
    if a.cmd=='audit':
        print(json.dumps(audit(read(a.manifest),a.first,a.last),separators=(',',':')))
        return
    if getattr(a,'offset',0)<0:
        parser.error('negative offset')
    if a.cmd not in ('refresh','vision','ocr') and not CACHE.exists():
        raise ValueError("missing index")
    private(CACHE)
    if a.cmd in ('vision','ocr'):
        return batch(a)
    path=CACHE/'catalog.sqlite'
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink!=1)):
        raise ValueError("unsafe database")
    if a.cmd=='refresh':
        check_disk()
        if a.initialize:
            return initialize_catalog(path, a.adopt_history)
        elif not path.exists() or path.stat().st_size==0:
            raise ValueError('missing or empty catalog, restore a verified snapshot')
    mode='rw' if a.cmd=='refresh' else 'ro'
    with closing(open_private_db(path,mode)) as db:
        if a.cmd=='refresh':
            refresh(db,adopt=a.adopt_history,initialize=a.initialize)
        else:
            display(db,a)
if __name__=='__main__':
    try:
        sys.exit(main())
    except (ValueError,OSError,sqlite3.Error,csv.Error,subprocess.CalledProcessError,KeyError) as error:
        sys.exit("INCOMPLETE: "+str(error))
