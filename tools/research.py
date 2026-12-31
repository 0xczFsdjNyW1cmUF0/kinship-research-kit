"""Private offline research store. Standard library only."""
import sys
def offline(event,args):
    if event.startswith("socket."):
        raise PermissionError("offline")
if "_guarded_dependencies" in globals():
    _sqlite_guard,boundary=_guarded_dependencies()
else:
    sys.addaudithook(offline)
import contextlib
import io, itertools, tempfile, unicodedata
import argparse, datetime, hashlib, json, os, re, sqlite3, stat, zipfile
from pathlib import Path
from contextlib import closing,contextmanager

import runpy
if "_guarded_dependencies" not in globals():
    _sqlite_guard=runpy.run_path(str(Path(__file__).resolve().with_name('private_sqlite.py')))
    boundary=runpy.run_path(str(Path(__file__).resolve().with_name('boundary.py')))
open_private_db=_sqlite_guard['open_private_db']

if __name__ == '__main__' and 'WORKSPACE' not in globals():
    raise SystemExit('Use toolkit.py')
ROOT = globals().get('WORKSPACE', Path(__file__).resolve().parents[1])
HOME=ROOT/'.research-store'
ARCH=ROOT/'.research-archive'
DB=HOME/'research.sqlite'
ZIP=ARCH/'markdown-initial.zip'
# Retired files are forbidden in fresh workspaces.
ARCHIVE_SIGNATURE=hashlib.sha256(b"{}").hexdigest()
# Set by the CLI on a fresh module for one read-only search or MCP process.
SEARCH_ARCHIVE = None
def sha(b):
    return hashlib.sha256(b).hexdigest()
def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()
def private(p):
    p.mkdir(mode=0o700,exist_ok=True)
    if boundary["windows"]:
        return boundary["windows"]["private"](p, directory=True)
    s=p.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_mode&0o077 or s.st_uid!=os.getuid():
        raise ValueError("unsafe directory")
case_format = runpy.run_path(str(Path(__file__).with_name("case_format.py")))
REGISTERS = {"registers/"+name: kind for name, kind in case_format["TABLES"].items()}
REGISTERS["registers/search-register.csv"] = "search"
# Keep correspondence out of skill SQL projections, evidence and search coverage.
TRACKED_REGISTERS = {**REGISTERS, case_format["REQUESTS"]:"requests"}


def search_scope(db):
    # Keep every line in integrity checks and explicit reads. Filter before
    # LIMIT, guarding generated notes by their original source, not their hash name.
    db.create_function("krk_excerpt",1,case_format["searchable_excerpt"])
    size = case_format["EXCERPT_PREFIX"]
    return ("instr('/'||lower(v.path),'/requests/')=0 and "
            "case when v.path glob 'krk-extracts/*' then "
            f"krk_excerpt(substr(v.body,1,{size})) else 1 end")


def check_journal_scope(scan=None):
    if scan is None:
        scan = dict(files=set(), issues={}, directories={})
        boundary["workspace"](ROOT,scan)
    if scan["issues"] or case_format["request_path"](scan["files"],"registers")!=case_format["REQUESTS"]:
        raise ValueError("unverified request journal scope")


def validate_register(key, data, prior=None):
    kind = TRACKED_REGISTERS[key]
    rows = boundary["register_rows"]
    count = sum(1 for _ in rows(kind, data))
    if not count and prior is not None and any(rows(kind, prior)):
        raise ValueError("refusing to empty populated register " + key)


def validate_case(db, proposed=None):
    files = {path.removeprefix("registers/"): body for path,body in db.execute(
        "select v.path,v.body from current c join versions v using(id) "
        "where v.path glob 'registers/*.csv' or v.path=?",(case_format["REQUESTS"],))}
    files.update(proposed or {})
    case_present = bool(files.keys() & {"person-register.csv", "relationship-register.csv", "claims-history.csv"})
    if case_present:
        case_format["audit"](files, boundary)
        files = {k:v for k,v in files.items() if k not in case_format["EXCHANGE"]}
    for name, data in files.items():
        key = name if name==case_format["REQUESTS"] else "registers/" + name
        if key in TRACKED_REGISTERS:
            validate_register(key, data)
    return case_present


def eligible(key):
    if key.startswith("@"):
        return False
    # Inspect the original separators. Empty components reject absolute paths,
    # doubled separators and trailing slashes. Dot components include . and ..
    parts = boundary["windows"]["check_key"](key) if boundary["windows"] else key.split("/")
    for part in parts:
        if (not part or part.startswith(".") or
                part.casefold() in ('work-tmp','discard','originals','gedcom-working','__pycache__')):
            return False
    return parts[-1].lower().endswith(('.md','.markdown')) or key in REGISTERS or key in case_format["EXTRA"]

def historical(key):
    # Old text and hidden agent notes stay in the database, never on disk as active instructions.
    p=Path(key)
    return (ARCHIVE_SIGNATURE!=sha(b"{}") and bool(p.parts) and not p.is_absolute()
            and p.as_posix()==key and ".." not in p.parts and not key.startswith("@")
            and not any(x.casefold()==".git" for x in p.parts)
            and not any(ord(c)<32 or c in "\\:" for c in key)
            and (p.suffix.lower()==".txt" or ((p.parts[0].startswith(".") or "work-tmp" in p.parts[:-1])
                 and p.suffix.lower() in (".md",".markdown"))))


def paths(existing=()):
    def fail(err):
        raise err
    device=ROOT.stat().st_dev
    for root,dirs,files in os.walk(ROOT,onerror=fail):
        base=Path(root)
        dirs[:]=sorted(x for x in dirs if base/x not in (HOME,ARCH) and not (base/x).is_symlink() and (base/x).stat().st_dev==device)
        prefix = "" if base == ROOT else base.relative_to(ROOT).as_posix()+"/"
        for f in sorted(files):
            key=prefix+f
            if Path(f).suffix.lower() in ('.md','.markdown') or key in REGISTERS or key in case_format["EXTRA"]:
                if key in existing or (eligible(key) and
                        (key==case_format["REQUESTS"] or not case_format["private_request"](key))):
                    yield key
def canonical(key):
    return unicodedata.normalize("NFD",key).casefold()

class InventoryRefusal(ValueError):
    code="unsafe_inventory_entry"

    def __init__(self,exc,key):
        super().__init__(str(exc))
        self.stage="managed"
        self.local_path=None
        self.key=key
        self.entry_type="directory" if "directory required" in str(exc) else "file"
        self.reason=("unreadable" if isinstance(exc,PermissionError) else
                     "unsafe_path" if str(exc) in ("unsafe path component","single-link regular file required")
                     else "owner_only_required")
        # Never pass the OS message to a caller, even outside the JSON lifecycle.
        if isinstance(exc,PermissionError):
            self.args=("private input unreadable",)


def verified_digests(keys, *, limit=None, consume=None):
    """Check exact names twice per group of siblings, using pinned directories."""
    checked = {}
    def audited(key,**kw):
        try:
            return read(key,exact=True,limit=limit,**kw)
        except PermissionError as exc:
            raise InventoryRefusal(exc,key) from None
        except ValueError as exc:
            if str(exc) in ("private owner-only regular file required","private input directory required",
                            "unsafe path component","single-link regular file required",
                            "private Windows owner and DACL required",
                            "private Windows ACL required; use a new local private directory"):
                raise InventoryRefusal(exc,key) from None
            raise
    def collect(key,raw):
        digest = checked[key] = sha(raw)
        if consume is not None:
            # Callers accumulate private candidates only. Do not publish any
            # observations until all parent and file rechecks have succeeded.
            consume(key,raw,digest)
    for _,group in itertools.groupby(sorted(keys), key=lambda k:Path(k).parent):
        paths = list(group)
        if boundary["windows"] or len(paths)<=2:
            for key in paths:
                collect(key,audited(key))
            continue
        with contextlib.ExitStack() as stack:
            parents = {}
            def check_name(fd,depth,part):
                current = os.fstat(fd)
                if depth not in parents:
                    pinned = os.dup(fd)
                    stack.callback(os.close,pinned)
                    parents[depth] = pinned,current,set(os.listdir(pinned)),{}
                pinned,original,names,children = parents[depth]
                if not os.path.samestat(original,current) or part not in names:
                    raise ValueError("changed or noncanonical batch path")
                info = os.stat(part,dir_fd=pinned,follow_symlinks=False)
                if not os.path.samestat(children.setdefault(part,info),info):
                    raise ValueError("replaced batch input")
                return info
            for key in paths:
                collect(key,audited(key,_check_name=check_name))
            # Re-enumerate the exact directories and recheck all edges from
            # leaves to root. No name or digest cache survives this call.
            for pinned,original,_,children in reversed(parents.values()):
                if not children.keys() <= set(os.listdir(pinned)):
                    raise ValueError("missing batch input")
                for name,expected in children.items():
                    info = os.stat(name,dir_fd=pinned,follow_symlinks=False)
                    if (not os.path.samestat(expected,info) or expected.st_ctime_ns!=info.st_ctime_ns
                            or expected.st_mtime_ns!=info.st_mtime_ns or expected.st_size!=info.st_size):
                        raise ValueError("changed batch input")
                    if stat.S_ISREG(info.st_mode):
                        boundary["restricted"](info)
                    elif not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077:
                        raise ValueError("changed batch directory")
                if os.fstat(pinned).st_ctime_ns!=original.st_ctime_ns:
                    raise ValueError("changed directory during batch")
            if not os.path.samestat(parents[0][1],ROOT.lstat()):
                raise ValueError("root replaced")
    return checked


def read(key,exact=False,*,_check_name=None,limit=None):
    rel=Path(key)
    if rel.is_absolute() or '..' in rel.parts or not rel.parts or rel.parts[0] in (HOME.name,ARCH.name):
        raise ValueError('bad path')
    if boundary["windows"]:
        return boundary["windows"]["read"](ROOT, key, limit=limit)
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
            if exact and _check_name is not None:
                before=_check_name(fd,i,part)
            else:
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
            if last:
                boundary["restricted"](before)
            child=os.open(part,flags|(os.O_NONBLOCK if last else os.O_DIRECTORY),dir_fd=fd)
            stack.callback(os.close,child)
            info=os.fstat(child)
            if not os.path.samestat(info,before) or (last and info.st_nlink!=1):
                raise ValueError('input replaced')
            chain.append((fd,part,info))
            fd=child
        if limit is not None and info.st_size>limit:
            raise ValueError("input too large")
        with os.fdopen(fd,'rb',closefd=False) as stream:
            data=stream.read() if limit is None else stream.read(limit+1)
        if limit is not None and len(data)>limit:
            raise ValueError("input too large")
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


SCHEMA="""
create table versions(id integer primary key,path text not null,digest text not null,body blob not null,stamp text not null,author text not null,kind text not null,branch text not null);
create index history on versions(path,id);
create table current(path text primary key,id integer unique references versions);
create table baseline(path text primary key,id integer unique references versions);
create virtual table lines using fts5(body,vid unindexed,num unindexed,tokenize='unicode61 remove_diacritics 0');
create trigger no_update before update on versions begin select raise(abort,'immutable'); end;
create trigger no_delete before delete on versions begin select raise(abort,'immutable'); end;
"""
def check_author(author):
    if not isinstance(author,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',author):
        raise ValueError('use a short local agent ID')

def add(db,key,data,author='archive',kind='markdown',branch=''):
    check_author(author)
    if key.startswith('@') == (kind=='markdown'):
        raise ValueError('reserved namespace')
    head(db,key)
    prior=db.execute('select kind from versions where path=? order by id desc limit 1',(key,)).fetchone()
    if prior and (prior[0]=='markdown') != (kind=='markdown'):
        raise ValueError('record type conflict')
    digest=sha(data)
    vid=db.execute('insert into versions values(NULL,?,?,?,?,?,?,?)',(key,digest,data,now(),author,kind,branch)).lastrowid
    db.execute('insert or replace into current values(?,?)',(key,vid))
    db.executemany('insert into lines(body,vid,num) values(?,?,?)',((line,vid,n) for n,line in enumerate(data.decode('utf-8-sig','replace').splitlines(),1) if line.strip()))
    return vid
def head(db,key):
    latest=db.execute('select id,digest from versions where path=? order by id desc limit 1',(key,)).fetchone()
    pointer=db.execute('select id from current where path=?',(key,)).fetchone()
    if pointer != (latest[:1] if latest else None):
        raise ValueError('invalid current pointer '+key)
    return latest
def connect(path,write=False):
    db=open_private_db(path,'rw' if write else 'ro')
    db.execute("pragma foreign_keys=on")
    db.execute("pragma trusted_schema=off")
    return db
def verify(db,live=False):
    if db.in_transaction: raise ValueError('verify requires a committed snapshot')
    db.execute("begin")
    try:
        verify_snapshot(db,live)
    finally:
        db.rollback()

events = runpy.run_path(str(Path(__file__).with_name("search_events.py")))
review = runpy.run_path(str(Path(__file__).with_name("search_review.py")),init_globals={
    "read_scan":read,"resource_index":lambda data: events["index_rows"](data,boundary["check_quotes"]) })
FORMAT_VIEW = "CREATE VIEW card_format_v2 AS SELECT 2 AS version"


def extended_format(db):
    return db.execute("select type,sql from sqlite_master where name='card_format_v2'").fetchone() == ("view", FORMAT_VIEW)


def enable_search_cards():
    # Only called before installing the marker in a freshly created copy.
    with closing(connect(DB, True)) as db, db:
        db.execute("begin immediate")
        validate_state(db, writing=True)
        if not extended_format(db):
            db.execute(FORMAT_VIEW)
        schema_contract(db)
        check_fts(db, writing=True)


def schema_contract(db):
    query="select type,name,sql from sqlite_master where sql is not null and name!='archived_paths'"
    with closing(sqlite3.connect(':memory:')) as reference:
        reference.executescript(SCHEMA)
        if extended_format(db):
            reference.execute(FORMAT_VIEW)
        if set(reference.execute(query))!=set(db.execute(query)):
            raise ValueError('unexpected database schema or missing guards')
    extra=db.execute("select type,sql from sqlite_master where name='archived_paths'").fetchone()
    if extra and extra!=('table','CREATE TABLE archived_paths(path text primary key references baseline(path),digest text not null)'):
        raise ValueError('invalid archived_paths schema')

def unique_object(items):
    result=dict(items)
    if len(result)!=len(items): raise ValueError('duplicate JSON key')
    return result

def check_document_paths(db, additions=(), *, check_eligibility=False):
    # Compare components, not string prefixes: a.md and a.md2 are siblings.
    known = {}
    archived = set()
    paths = (row[0] for row in db.execute(
        "select distinct path from versions where kind='markdown'"))
    for name in itertools.chain(paths, additions):
        if check_eligibility and not eligible(name):
            if not historical(name):
                raise ValueError('unsafe document path')
            archived.add(name)
        key = canonical(name)
        if known.setdefault(key, name) != name:
            raise ValueError('ambiguous key '+name)
    for key in known:
        # Validated document keys use POSIX separators, including on Windows.
        parent = key.rpartition("/")[0]
        while parent:
            if parent in known:
                raise ValueError('document is also a directory '+known[key])
            parent = parent.rpartition("/")[0]
    return archived


def validate_state(db, *, writing=False, history=None):
    schema_contract(db)
    return _validate_contents(db, writing=writing, history=history)

def _validate_contents(db, *, writing=False, history=None):
    if writing:
        for digest,body in db.execute("select digest,body from versions where kind='markdown'"):
            if sha(body)!=digest:
                raise ValueError('damaged Markdown version')
    for author, in db.execute("select distinct author from versions"):
        check_author(author)
    mismatch=db.execute("""select 1 from (select path,max(id) latest from versions group by path) v
        left join current c using(path) where c.id is not v.latest limit 1""").fetchone()
    if mismatch or db.execute("select 1 from current c left join versions v on v.id=c.id where c.path is not v.path limit 1").fetchone():
        raise ValueError("invalid current pointers")
    if db.execute("select 1 from versions where (substr(path,1,1)='@')=(kind='markdown') limit 1").fetchone():
        raise ValueError("invalid namespace")
    if db.execute("select 1 from baseline b left join versions v on v.id=b.id where b.path is not v.path or v.kind!='markdown' limit 1").fetchone():
        raise ValueError('invalid baseline pointers')
    if (ARCHIVE_SIGNATURE==sha(b"{}")
            and db.execute("select 1 from sqlite_master where type='table' and name='archived_paths'").fetchone()
            and db.execute("select 1 from archived_paths limit 1").fetchone()):
        error = ValueError("use the original profile with a trusted archived_paths_sha256")
        error.archived_profile_required = True
        raise error
    archived = check_document_paths(db, check_eligibility=True)
    if 'WORKSPACE' in globals():
        baseline=dict(db.execute('select b.path,v.digest from baseline b join versions v using(id)'))
        if not writing and SEARCH_ARCHIVE is not None:
            check_search_archive(baseline, SEARCH_ARCHIVE)
        elif baseline or not writing:
            with archive_reader() as z:
                if sorted(z.namelist())!=sorted(baseline) or any(sha(z.read(k))!=v for k,v in baseline.items()):
                    raise ValueError('baseline mismatch')
        elif ZIP.exists():
            raise ValueError('missing baseline')
    retired = checked_retired_paths(db)
    validate_case(db)
    previous={}
    history = history or events["History"]()
    extended = extended_format(db)
    for vid,key,h,body,kind,branch in db.execute("select id,path,digest,body,kind,branch from versions where kind!='markdown' order by id"):
        if sha(body)!=h: raise ValueError('card digest mismatch')
        obj=json.loads(body,object_pairs_hook=unique_object)
        validate_payload(obj, extended)
        history.validate(db, obj, vid, UNSAFE_CARD, boundary)
        if (key,branch,kind,previous.get(key,0))!=('@'+obj['id'],obj['branch'],obj['kind'],obj['base']):
            raise ValueError('card metadata or ancestry mismatch')
        previous[key]=vid
    return set(retired) | archived


def checked_retired_paths(db):
    """Bind the baseline and latest versions to the selected archive profile."""
    retired={}
    if db.execute("select 1 from sqlite_master where type='table' and name='archived_paths'").fetchone():
        for key,digest,base,latest in db.execute("""
            select a.path,a.digest,bv.digest,cv.digest from archived_paths a
            left join baseline b on b.path=a.path
            left join versions bv on bv.id=b.id
            left join current c on c.path=a.path
            left join versions cv on cv.id=c.id"""):
            if not key or not digest or digest!=base or digest!=latest:
                raise ValueError('inconsistent archived path')
            retired[key]=digest
    if sha(json.dumps(retired,sort_keys=True).encode())!=ARCHIVE_SIGNATURE:
        raise ValueError('incomplete archive register')
    return retired

@contextmanager
def archive_stream():
    if ZIP.parent.resolve(strict=True)!=ZIP.parent:
        raise ValueError('unsafe archive directory')
    if boundary["windows"]:
        with boundary["windows"]["locked_file"](ZIP) as stream:
            yield stream
        return
    parent=ZIP.parent.lstat()
    def fingerprint(info):
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or
                info.st_dev!=parent.st_dev or info.st_nlink!=1 or info.st_mode&0o077):
            raise ValueError('unsafe archive')
        return info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns
    if parent.st_uid!=os.getuid() or parent.st_mode&0o077:
        raise ValueError('unsafe archive directory')
    expected=fingerprint(ZIP.lstat())
    with os.fdopen(os.open(ZIP,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as stream:
        if fingerprint(os.fstat(stream.fileno()))!=expected:
            raise ValueError('archive changed')
        yield stream
        if fingerprint(os.fstat(stream.fileno()))!=expected or fingerprint(ZIP.lstat())!=expected:
            raise ValueError('archive changed')

@contextmanager
def archive_reader():
    with archive_stream() as stream, zipfile.ZipFile(stream) as archive:
        yield archive


def check_search_archive(baseline, pin):
    # The first pass hashes every uncompressed member. Compare that exact
    # manifest with the DB, then re-read all protected ZIP bytes under guard.
    manifest, raw_digest = pin
    if sha(json.dumps(sorted(baseline.items())).encode()).encode() != manifest:
        raise ValueError("baseline mismatch")
    with archive_stream() as stream:
        if hashlib.file_digest(stream, "sha256").digest() != raw_digest:
            raise ValueError("archive changed")

def check_rows(db, verify_digests=False):
    # Validate exactly one index row per nonblank source line. A full verify
    # also hashes these same bytes without fetching every document twice.
    columns = "id,body,digest,path" if verify_digests else "id,body"
    actual=db.execute("select vid,num,body from lines order by rowid")
    count = 0
    for row in db.execute("select "+columns+" from versions order by id"):
        vid,body = row[:2]
        if verify_digests and sha(body) != row[2]:
            raise ValueError(row[3])
        count += 1
        for num,line in enumerate(body.decode('utf-8-sig','replace').splitlines(),1):
            if not line.strip():
                continue
            hit = next(actual,None)
            if hit != (vid,num,line) or type(hit[0]) is not int or type(hit[1]) is not int:
                raise ValueError("FTS content mismatch")
    if next(actual,None) is not None:
        raise ValueError("FTS content mismatch")
    return count

def native_fts(db):
    db.execute("insert into lines(lines) values('integrity-check')")

def check_fts(db,writing=False,*,verify_digests=False):
    if writing:
        # Keep both checks on the active transaction before commit.
        count = check_rows(db,verify_digests)
        native_fts(db)
        return count
    if not db.in_transaction:
        raise ValueError('FTS requires a read snapshot')
    # Pin and validate the schema before copying any untrusted SQLite objects.
    # All other checks still use this transaction, never a cached revision.
    schema_contract(db)
    # Only the scratch database changes threads. Its owner waits before closing it.
    with closing(sqlite3.connect(':memory:',check_same_thread=False)) as scratch:
        scratch.execute("pragma trusted_schema=off")
        scratch.execute("pragma temp_store=memory")
        db.backup(scratch)
        if not sqlite3.threadsafety:
            retired = _validate_contents(db)
            count = check_rows(db,verify_digests)
            native_fts(scratch)
            return retired, count
        return parallel_checks(db, scratch, verify_digests)


def parallel_checks(db, scratch, verify_digests):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            checked = pool.submit(native_fts, scratch)
        except RuntimeError:
            raise ValueError("verification worker unavailable") from None
        retired = _validate_contents(db)
        count = check_rows(db,verify_digests)
        checked.result()
        return retired, count

ROLES = {f".zcode/agents/{name}.md" for name in
         ("researcher", "maintenance", "lib-reader", "handwriting")}


def installed_role(key, archived):
    return historical(key) and key not in archived and key in ROLES


def check_inert_paths(files, retired, archived):
    # Restore never installs policies. If present, require the entire known set.
    permitted = set()
    roles = ROOT/'.zcode'/'agents'
    if os.path.lexists(ROOT/'.zcode') and (ROOT/'.zcode').is_symlink():
        raise ValueError('linked role root')
    if os.path.lexists(roles):
        if roles.is_symlink() or not roles.is_dir():
            raise ValueError('unsafe role directory')
        names = {p.relative_to(ROOT).as_posix() for p in roles.iterdir()}
        if names != ROLES or not names <= files.keys():
            raise ValueError('unexpected or incomplete role set')
        for key in names:
            if not installed_role(key, archived) or sha(read(key,exact=True)) != files[key]:
                raise ValueError('unverified installed role')
        permitted.update(names)
    # This legacy prompt may already exist locally, but is never restored.
    prompt = 'CONTINUE-PROMPT.txt'
    if prompt in retired and prompt not in archived and os.path.lexists(ROOT/prompt):
        if sha(read(prompt,exact=True)) != files[prompt]:
            raise ValueError('changed legacy prompt')
        permitted.add(prompt)
    forbidden = retired - permitted
    # Never follow a link when looking for reappearing archived material.
    device = ROOT.stat().st_dev
    for key in forbidden:
        path = ROOT
        for part in Path(key).parts:
            path = path/part
            try:
                entry = path.lstat()
            except FileNotFoundError:
                break
            if (not stat.S_ISDIR(entry.st_mode) or entry.st_dev != device):
                raise ValueError('drift in archived path '+key)
        else:
            raise ValueError('drift in archived path '+key)
    return permitted


def verify_snapshot(db,live):
    retired,count=check_fts(db,verify_digests=True)
    if db.execute('pragma integrity_check').fetchall()!=[('ok',)] or db.execute('pragma foreign_key_check').fetchall():
        raise ValueError('SQLite integrity')
    archive=dict(db.execute('select b.path,v.digest from baseline b join versions v using(id)'))
    with archive_reader() as z:
        if sorted(z.namelist())!=sorted(archive):
            raise ValueError('archive paths')
        for k,h in archive.items():
            if sha(z.read(k))!=h: raise ValueError('archive '+k)
    files = verify_documents(db,retired,live)
    print('verified archive',len(archive),'versions',count,'live',live,flush=True)
    return files,retired


def verify_documents(db,retired,live=True,*,pending_artifacts=None):
    files=dict(db.execute("select v.path,digest from current c join versions v using(id) where kind='markdown'"))
    if pending_artifacts is not None:
        # A reviewed journal may span a file exchange and SQLite commit.
        # Require both exact digests. Never ignore the register or other drift.
        old,new=pending_artifacts
        key="registers/artifact-register.csv"
        if files.get(key)!=old or key in retired or not re.fullmatch("[0-9a-f]{64}",new):
            raise ValueError("unexpected repair predecessor")
        files[key]=new
    if live:
        verify_live_documents(files,retired,archived_paths(db))
    return files


def archived_paths(db):
    return ({row[0] for row in db.execute("select path from archived_paths")}
            if db.execute("select 1 from sqlite_master where type='table' and name='archived_paths'").fetchone()
            else set())


def verify_live_documents(files,retired,archived):
    """Consume one manifest, retaining only retired entries missing from disk."""
    drift=[]
    permitted=check_inert_paths(files,retired,archived)
    live_keys = list(paths(files))
    if len(set(live_keys))!=len(live_keys):
        raise ValueError("duplicate live path")
    allowed = [k for k in live_keys if k not in retired or k in permitted]
    digests = verified_digests(allowed)
    for k in live_keys:
        if k not in digests or digests[k]!=files.pop(k,None):
            drift.append(k)
    missing=set(files)-retired
    if drift or missing:
        raise ValueError(f"drift total={len(drift)+len(missing)} paths omitted; use store drift --json")


def init(*, original_relations=None):
    """Create the immutable baseline of a fresh workspace."""
    if DB.exists() or ZIP.exists(): raise ValueError('already initialized')
    if os.path.lexists(ROOT/case_format["REQUESTS"]):
        check_journal_scope()
    stage=HOME/'initial.tmp'
    temp=ARCH/'initial.tmp'
    if any(p.exists() or p.is_symlink() for p in (stage,temp,DB,ZIP)): raise ValueError('occupied')
    _sqlite_guard['check_family'](DB,creating=True)
    with closing(open_private_db(stage,'rwc')) as db:
        db.executescript(SCHEMA)
        db.execute('begin immediate')
        validate_state(db,writing=True)
        with zipfile.ZipFile(temp,'x',zipfile.ZIP_DEFLATED) as z:
            for k in sorted(paths()):
                data=read(k)
                source = data
                if k==case_format["RELATION_PATH"] and original_relations is not None:
                    source = original_relations
                    if case_format["relationships"](source,boundary)[0]!=data:
                        raise ValueError("unexpected relationship conversion")
                z.writestr(k,source)
                db.execute('insert into baseline values(?,?)',(k,add(db,k,source)))
                if source!=data:
                    add(db,k,data,author="relationship-conversion")
        db.commit()
        db.execute("insert into lines(lines) values('integrity-check')")
        db.commit()
        temp.chmod(0o600)
        temp.rename(ZIP)
        verify(db,True)
        db.execute('pragma journal_mode=wal')
    stage.rename(DB)


def check_pending_repair(db):
    """Keep the original revision available after an interrupted file exchange."""
    from types import SimpleNamespace
    if any(ARCH.glob("append-pending-*.json")):
        raise ValueError("review and resume the interrupted append first")
    if any(ARCH.glob("repair-*")):
        interrupted = runpy.run_path(str(Path(__file__).with_name("link_repair.py")))["interrupted"]
        if interrupted(SimpleNamespace(**globals()), db):
            raise ValueError("resume or roll back the interrupted register repair first")


def ingest(db, author, expected, approved=None, *, preview=False, confirm_loss=None):
    check_author(author)
    if not approved or len({p for p,h in approved}) != len(approved):
        raise ValueError('explicit unique file and SHA-256 pairs required')
    registers = {}
    proposed = {}
    changes = []
    versions = []
    with db:
        if preview:
            db.execute("begin")
            with contextlib.redirect_stdout(io.StringIO()):
                _, retired = verify_snapshot(db, False)
        else:
            db.execute('begin immediate')
            retired = validate_state(db, writing=True)
            check_pending_repair(db)
        if revision(db) != expected:
            raise ValueError('revision conflict')
        check_document_paths(db, (k for k,_ in approved))
        journal = any(k==case_format["REQUESTS"] for k,_ in approved)
        if journal:
            check_journal_scope()
        # Review all register losses before staging any writes. Other documents
        # still need just two reads, regardless of the size of the batch.
        for key, checksum in approved:
            if not eligible(key) or key in retired:
                raise ValueError('ineligible or archived path '+key)
            if key not in TRACKED_REGISTERS:
                continue
            data = read(key, exact=True)
            if sha(data) != checksum:
                raise ValueError('unreviewed content '+key)
            h = head(db, key)
            prior = db.execute('select body from versions where id=?',(h[0],)).fetchone()[0] if h else None
            validate_register(key, data, prior)
            proposed[key.removeprefix("registers/")] = data
            registers[key] = case_format["register_delta"](TRACKED_REGISTERS[key], prior, data, boundary)
        if (proposed and extended_format(db) and
                db.execute("select 1 from current where path glob '@krk-search-receipt-*' limit 1").fetchone()):
            from types import SimpleNamespace
            projection = runpy.run_path(str(Path(__file__).with_name("search_once.py")))["project"]
            files = case_format["stored"](db)
            projection(db,SimpleNamespace(**globals()),dict(files,**proposed),
                       prior=files["search-log.csv"])
        loss = None
        if any(item["removed_ids"] or item["removed_columns"] or
               (key==case_format["REQUESTS"] and item["changed_rows"])
               for key,item in registers.items()):
            payload = [workspace_id(), expected, approved, registers]
            loss = sha(json.dumps(payload, sort_keys=True).encode())
        if not preview and loss != confirm_loss:
            raise ValueError("register loss decision mismatch; review store import --preview")
        for key, checksum in approved:
            data = proposed[key.removeprefix("registers/")] if key in TRACKED_REGISTERS else read(key,exact=True)
            if sha(data) != checksum:
                raise ValueError('unreviewed content '+key)
            h = head(db, key)
            if h and h[1] == checksum:
                continue
            if key == 'WORKLOG.md' and h:
                prior, = db.execute('select body from versions where id=?',(h[0],)).fetchone()
                if not data.startswith(prior):
                    raise ValueError('non-append WORKLOG')
            changes.append(key)
            if not preview:
                versions.append((key,add(db,key,data,author)))
        checked = validate_case(db, proposed if preview else None)
        if not preview:
            check_fts(db, writing=True)
        for key, checksum in approved:
            if sha(read(key,exact=True)) != checksum:
                raise ValueError('concurrent change '+key)
        if journal:
            check_journal_scope()
    if preview:
        print(json.dumps(dict(schema=1, revision=expected, changed=changes, registers=registers,
                              loss_sha256=loss, references_checked=checked, written=False)))
    else:
        print('imported',versions)
        return versions[-1][1] if versions else None


def revision(db):
    return db.execute('select coalesce(max(id),0) from versions').fetchone()[0]
def check_branch(key):
    if not re.fullmatch(r'[\w-]+',key): raise ValueError('branch key')

# Only trusted schema field names and fixed diagnostics may appear in rejections.
# Digest auth parameters may start with short names (e.g. realm or qop).
# Keep the opaque-token guard except for the complete prose phrase below.
UNSAFE_CREDENTIAL=re.compile(
    r'password|bearer\s+|\bbasic\s+[A-Za-z0-9+/]{8,}={0,2}'
    r'|\bdigest\s+[\w.*-]+\s*='
    r'|\bdigest\s+(?!(?<=\boriginal digest )retained(?=[.,;:!?)]?(?:\s|$)))[A-Za-z0-9+/]{8,}={0,2}'
    r'|(?:api[\s_-]*key|token|secret|passwd|pwd|authorization|cookie|private[\s_-]*key)\s*["\']?\s*[:=]'
    r'|\b(?:session(?:[\s_-]*id)?|api[\s_-]*key|sid|jsessionid|phpsessid)["\x27]?\s*[:=]'
    r'|\b(?:api[\s_-]*key|session[\s_-]*id)\s+\S+|(?<![^\s/:@])[^\s/:@]+:[^\s/@]+@[^\s/@]+'
    r'|\b(?:aws_secret_access_key|aws_access_key_id|aws_session_token|authorization|client[\s_-]*secret|(?:(?:api|access|refresh)[\s_-]*)?token)(?:["\x27]?\s*[:=]|\s+\S+)'
    r'|-{5}BEGIN [^\n]*PRIVATE KEY-----',re.IGNORECASE)
UNSAFE_CARD=re.compile(
    r'://|//(?!(?:фонд|опись|дело)\s+(?:No)?\s*\d)[^\s/]|(?:\bwww\.|\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}[:/])|'
    +UNSAFE_CREDENTIAL.pattern,re.IGNORECASE)

def validate_payload(payload, extended=False):
    if not isinstance(payload,dict): raise ValueError('invalid record')
    fields={'id','branch','kind','status','summary','source','next','base'}
    extra = set()
    if "schema" in payload:
        if not extended:
            raise ValueError("use init or restore with --cards-v2 on a new copy")
        if type(payload["schema"]) is not int or payload["schema"] != 2:
            raise ValueError("invalid card schema")
        extra = {"schema","people","resources","searches"}
    if set(payload)!=fields | extra or type(payload['base'])!=int or not all(isinstance(payload[k],str) and payload[k].strip() for k in fields-{'base'}):
        raise ValueError('required '+str(sorted(fields)))
    for field in fields-{'base'}:
        text=unicodedata.normalize('NFKC',payload[field])
        if extra:
            try:
                events["text"](payload[field], UNSAFE_CARD)
            except events["Invalid"]:
                raise ValueError('unsafe_content field='+field+' rule=no_urls_or_credentials') from None
        elif UNSAFE_CARD.search(text):
            raise ValueError('unsafe_content field='+field+' rule=no_urls_or_credentials')
    if not re.fullmatch(r'[\w.-]+',payload['id']) or payload['kind'] not in ('check','hypothesis','finding','handoff','blocker'):
        raise ValueError('invalid id or kind')
    check_branch(payload['branch'])

def record(db,author,payload):
    write_cards(db, author, [payload])


def write_cards(db, author, cards, expected=None, recheck=None, *, dispatch=False, decision=False, scan=False,
                search_once=False, migrate_log=False, question=False, shift=False, controls=()):
    check_author(author)
    batch = expected is not None
    if search_once and (not batch or not cards or len(cards)%2):
        raise ValueError("incomplete search pairs")
    if controls and (not search_once or dispatch or decision or scan or question or shift or migrate_log):
        raise ValueError("expected search pairs before shift controls")
    history = events["History"]()
    seen, records = set(), []
    with db:
        db.execute("begin immediate")
        retired = validate_state(db, writing=True, history=history)
        check_pending_repair(db)
        base = revision(db)
        if batch and base != expected:
            raise ValueError("revision_conflict")
        extended = extended_format(db)
        for line, payload in enumerate((*cards,*controls), 1):
            control=line>len(cards)
            try:
                validate_payload(payload, extended)
                key = "@" + payload["id"]
                receipt = "@krk-search-receipt-"
                if events["log_projection"](payload) != migrate_log:
                    raise events["Invalid"]("reserved_namespace")
                if payload["base"] and key.startswith("@"+events["LOG_PREFIX"]):
                    previous = db.execute("select body from versions where path=? order by id desc limit 1",
                                          (key,)).fetchone()
                    if previous and events["log_projection"](json.loads(previous[0])):
                        raise events["Invalid"]("immutable_log_projection")
                if key.startswith(receipt) != (search_once and not control and line%2==0):
                    raise events["Invalid"]("reserved_namespace")
                if search_once and not control and line%2==0 and key!=receipt+sha(cards[line-2]["id"].encode()):
                    raise events["Invalid"]("reserved_namespace")
                if payload["base"] and head(db,receipt+sha(payload["id"].encode())):
                    raise events["Invalid"]("immutable_search_receipt")
                # Control records can only follow a complete reviewed search pair.
                # No extra event, ordinary note, receipt or unrelated namespace.
                if control and (payload.get("schema") or payload["kind"]!="handoff" or payload["branch"]!="shift"
                                or not key.startswith(("@krk-shift-gwar-","@krk-shift-frame-"))):
                    raise events["Invalid"]("reserved_namespace")
                paired_scan=shift and key.startswith("@krk-scan-") and payload["status"]=="pending"
                if (key.startswith("@krk-dispatch-") != dispatch or
                        key.startswith("@krk-decision-") != decision or
                        key.startswith("@krk-question-") != question or
                        key.startswith("@krk-shift-") != (control or shift and not paired_scan) or
                        key.startswith("@krk-scan-") != (scan or paired_scan)):
                    raise events["Invalid"]("reserved_namespace")
                if key in seen:
                    raise events["Invalid"]("duplicate_card")
                seen.add(key)
                prior = head(db,key)
                if (prior[0] if prior else 0) != payload["base"]:
                    raise events["Invalid"]("record conflict")
                history.validate(db, payload, base+1, UNSAFE_CARD, boundary)
                # Historical leads are exact CSV projections, never new search attempts.
                if not migrate_log:
                    review["guard"](db, key, payload, events["Invalid"])
                data = json.dumps(payload,ensure_ascii=False,indent=1,sort_keys=True).encode()
            except ValueError as exc:
                if not batch:
                    raise
                code = str(exc).replace(" ", "_") if isinstance(exc, events["Invalid"]) else "invalid_card"
                if code.startswith("repeat_requires_reference_"):
                    code = "repeat_requires_reference"
                raise ValueError(f"line={line} code={code}") from None
            vid = add(db,key,data,author,payload["kind"],payload["branch"])
            records.append(dict(line=line,key=key,version=vid))
        check_fts(db,writing=True)
        if dispatch or decision or scan or question or shift or controls:
            verify_documents(db,retired)
        if recheck is not None:
            recheck()
            db.check_paths()
    if dispatch or decision or scan or question or shift:
        return vid
    if batch:
        print(json.dumps(dict(schema=1,base=base,revision=vid,records=records)))
    else:
        print(key,vid)


def record_batch(db, author, expected, path, digest):
    def checked():
        return reviewed_input(path, digest, "batch")

    raw = checked()
    lines = raw.removeprefix(b"\xef\xbb\xbf").split(b"\n")
    if not lines[-1]:
        lines.pop()
    if not lines:
        raise ValueError("empty_batch")
    cards = []
    for line, data in enumerate(lines, 1):
        try:
            cards.append(json.loads(data.decode("utf-8"), object_pairs_hook=unique_object))
        except (ValueError, RecursionError):
            raise ValueError(f"line={line} code=invalid_json") from None
    write_cards(db, author, cards, expected, checked)


def backup(db):
    path=ARCH/('snapshot-'+now().replace(':','-')+'.sqlite')
    if db.in_transaction: raise ValueError('backup requires a committed snapshot')
    with tempfile.TemporaryDirectory(dir=ARCH) as tmp:
        pending=Path(tmp)/'pending.sqlite'
        _sqlite_guard['check_family'](path,creating=True)
        with closing(open_private_db(pending,'rwc')) as copy:
            db.backup(copy)
            verify(copy,live=True)
            included = {k for k, in copy.execute("select path from current")}
            print("Snapshot registers:", ", ".join(sorted(included.intersection(TRACKED_REGISTERS))))
            missing = sorted(name for name in case_format["REQUIRED"] if "registers/"+name not in included)
            if missing:
                print("Incomplete upstream case. Missing:", ", ".join(missing))
            for folder in (ROOT, ROOT/"registers"):
                if folder.is_dir() and not folder.is_symlink():
                    for entry in sorted(folder.glob("*.csv")):
                        key = entry.relative_to(ROOT).as_posix()
                        if key not in included:
                            print("Excluded CSV:", key)
            print("Managed documents and cards only. Back up GEDCOM, scans and other files separately.")
        os.link(pending,path)
    digest = sha(path.read_bytes())
    print(path,digest)
    return path,digest

def workspace_id():
    # A restored copy has the same baseline but must not accept another copy's plan.
    info = ROOT.stat()
    return sha(json.dumps([str(ROOT), info.st_dev, info.st_ino,
                           sha(boundary["read_private"](ROOT/".toolkit-v1"))]).encode())


def drift(db, scan):
    if scan is None:
        raise ValueError("checked workspace scan required")
    if case_format["REQUESTS"] in scan["files"]:
        check_journal_scope(scan)
    db.execute("begin")
    with contextlib.redirect_stdout(io.StringIO()):
        files, retired = verify_snapshot(db, False)
    issues = scan["issues"]
    if not issues:
        archived = ({row[0] for row in db.execute("select path from archived_paths")}
                    if db.execute("select 1 from sqlite_master where name='archived_paths'").fetchone()
                    else set())
        check_inert_paths(files, retired, archived)
    pending = set(files) - retired
    entries = []
    # Classify file/directory conflicts before reading either the replacement
    # or any newly visible documents below it.
    for key in pending:
        path = Path(key)
        if ROOT/path in scan["directories"]:
            issues[key] = "unsafe"
        for parent in path.parents:
            if parent.as_posix() in scan["files"]:
                issues[parent.as_posix()] = "unsafe"
    candidates = []
    for key in sorted(scan["files"]):
        if issues and (key in issues or any(p.as_posix() in issues for p in Path(key).parents)):
            continue
        if key in retired or not eligible(key):
            continue
        if key not in files and key!=case_format["REQUESTS"] and case_format["private_request"](key):
            continue
        pending.discard(key)
        candidates.append(key)
    for _,siblings in itertools.groupby(candidates,key=lambda k:k.rpartition("/")[0]):
        keys = list(siblings)
        try:
            digests = verified_digests(keys)
        except (ValueError, OSError) as exc:
            # Report individual inaccessible files without ever declaring a
            # failed batch clean, even when a replacement is short-lived.
            failed = False
            for key in keys:
                try:
                    digest = sha(read(key,exact=True))
                except (ValueError,OSError) as problem:
                    failed = True
                    issues[key] = "unsafe" if isinstance(problem,ValueError) else "unreadable"
                else:
                    if files.get(key)!=digest:
                        entries.append(dict(path=key,state="changed" if key in files else "new",sha256=digest))
            if not failed:
                raise ValueError("material changed during inventory") from exc
            continue
        for key,digest in digests.items():
            if files.get(key)!=digest:
                entries.append(dict(path=key,state="changed" if key in files else "new",sha256=digest))
    for directory, before in scan["directories"].items():
        parts = directory.relative_to(ROOT).parts
        work_tmp = bool(parts and parts[0].casefold()=="work-tmp")
        try:
            after = directory.lstat()
            if not os.path.samestat(before, after):
                raise ValueError("directory replaced during scan")
            if directory in scan.get("names", {}):
                if boundary["windows"]:
                    boundary["windows"]["private"](directory, directory=True)
                elif after.st_uid != os.getuid() or after.st_mode & 0o077:
                    raise ValueError("unsafe directory during scan")
                changed = set(os.listdir(directory)) ^ scan["names"][directory]
                final = directory.lstat()
                if not os.path.samestat(before,final):
                    raise ValueError("directory replaced during scan")
                if (changed or final.st_mtime_ns!=before.st_mtime_ns
                        or final.st_ctime_ns!=before.st_ctime_ns):
                    if changed and not parts:
                        work_tmp = all(name.casefold()=="work-tmp" for name in changed)
                    raise boundary["ScanChanged"](work_tmp)
        except FileNotFoundError:
            raise boundary["ScanChanged"](work_tmp) from None
    # Never infer absence underneath a directory we could not inspect.
    for key in sorted(pending):
        path = Path(key)
        if not any(p.as_posix() in issues for p in (path, *path.parents)):
            entries.append(dict(path=key, state="missing"))
    entries.extend(dict(path=k, state=v) for k,v in sorted(issues.items()))
    counts = {kind: sum(row["state"] == kind for row in entries)
              for kind in ("changed","new","missing","unsafe","unreadable")}
    state = "incomplete" if issues else "changes" if entries else "clean"
    rev = revision(db)
    manifest = None
    if state == "changes" and not counts["missing"]:
        manifest = dict(schema=1, workspace=workspace_id(), base=rev,
                        files=[dict(path=e["path"], sha256=e["sha256"]) for e in entries])
    return dict(schema=1, revision=rev, checked_at=now(), scope="managed documents and registers",
                state=state, counts=counts, entries=entries, manifest=manifest)


def report_live(db, scan, args):
    try:
        report = drift(db, scan)
    except boundary["ScanChanged"] as exc:
        if args.cmd!="drift" or not args.json:
            raise
        print(json.dumps(exc.report(revision(db)),sort_keys=True))
        return 2
    state = report["state"]
    total = len(report["entries"])
    summary = " ".join(f"{key}={value}" for key,value in report["counts"].items())
    if args.cmd == "verify":
        if state != "clean":
            raise ValueError(f"drift {state} total={total} {summary} paths omitted; use store drift --json")
        print("verified revision", report["revision"], "live True")
    elif args.cmd == "drift" and args.json:
        print(json.dumps(report, sort_keys=True))
    else:
        print("revision", report["revision"], report["checked_at"], report["scope"],
              state, "total="+str(total), summary)
        if total:
            print("Details: store drift --json (private output only)")
    if state == "incomplete":
        return 2
    return int(args.cmd == "status" and state != "clean")


def reviewed_input(path, digest, label, *, limit=None):
    path = Path(path)
    if (not path.is_absolute() or path.parent.resolve(strict=True) != path.parent
            or any(parent.samefile(ROOT) for parent in path.parents)):
        raise ValueError(f"use an absolute {label} path outside the workspace")
    boundary["location"](path.parent)
    if boundary["windows"]:
        boundary["windows"]["private"](path.parent, directory=True)
    else:
        parent = path.parent.lstat()
        if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            raise ValueError(f"private {label} directory required")
    raw = boundary["read_private"](path,limit=limit)
    if sha(raw) != digest:
        raise ValueError(f"unapproved {label} digest")
    return raw


def import_manifest(db, author, path, digest, **options):
    raw = reviewed_input(path, digest, "manifest")
    plan = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    if (not isinstance(plan, dict) or set(plan) != {"schema","workspace","base","files"}
            or type(plan["schema"]) is not int or plan["schema"] != 1
            or type(plan["base"]) is not int or not isinstance(plan["files"], list)):
        raise ValueError("invalid manifest")
    if plan["workspace"] != workspace_id():
        raise ValueError("manifest belongs to another workspace")
    approved = []
    for row in plan["files"]:
        if (not isinstance(row, dict) or set(row) != {"path","sha256"}
                or not isinstance(row["path"], str) or not eligible(row["path"])
                or not isinstance(row["sha256"], str) or not re.fullmatch("[a-f0-9]{64}",row["sha256"])):
            raise ValueError("invalid manifest entry")
        approved.append((row["path"], row["sha256"]))
    return ingest(db, author, plan["base"], approved, **options)


def reference(db, a):
    db.execute("begin")
    retired = validate_state(db)
    result = dict(schema=1, revision=revision(db), kind=a.kind, state="missing")
    if a.kind == "archive":
        if a.version or not a.key.strip() or UNSAFE_CARD.search(unicodedata.normalize("NFKC",a.key)):
            raise ValueError("invalid archive reference")
        result["state"] = "unverified"
    else:
        if a.kind == "card" and not re.fullmatch(r"@[\w.-]+", a.key):
            raise ValueError("expected @card-id")
        if a.kind == "document" and not (eligible(a.key) or historical(a.key)):
            raise ValueError("expected a managed document key")
        current = head(db, a.key)
        if current:
            version = a.version or current[0]
            row = db.execute("select body,digest from versions where path=? and id=?",
                             (a.key,version)).fetchone()
            if row:
                if sha(row[0]) != row[1]:
                    raise ValueError("damaged reference")
                state = "card" if a.kind == "card" else "current"
                if a.key in retired or version != current[0]:
                    state = "historical"
                result.update(state=state, version=version, sha256=row[1])
    print(json.dumps(result, sort_keys=True))
    return int(result["state"] == "missing")


def freshness(key, digest, retired):
    if key in retired or not eligible(key):
        return "stored only"
    try:
        return "matches" if sha(read(key, exact=True)) == digest else "changed"
    except (ValueError, OSError):
        return "unavailable"


def projection(db,a):
    db.execute("begin")
    with contextlib.redirect_stdout(io.StringIO()):
        verify_snapshot(db,False)
    return project_verified(db,a)


def project_verified(db,a,*,search_plan=None):
    """Read from an already verified transaction without changing its lifetime."""
    rev = revision(db)
    code = 0
    evidence_mode = a.cmd in ("claim","impact")
    if evidence_mode:
        api = runpy.run_path(str(Path(__file__).with_name("evidence.py")))
        def snapshot(cutoff):
            return api["Snapshot"](db, cutoff, case_format, boundary)
        if a.cmd == "claim":
            result = snapshot(rev if a.at is None else a.at).claim(a.term, brief=a.brief)
        else:
            if not 0 < a.since <= rev:
                raise ValueError("unavailable version cutoff")
            result = api["impact"](snapshot(a.since), snapshot(rev))
        result["transaction_boundary_known"] = False
    else:
        reg = review["registers"](db,boundary,REGISTERS)
    if a.cmd == "check-search":
        try:
            plan = search_plan if search_plan is not None else json.load(sys.stdin,object_pairs_hook=unique_object)
            ids,result = review["check"](db,plan,events,UNSAFE_CARD,reg)
            events["bind_log_candidates"](db,reg,result,review,plan["resource"])
        except (ValueError,RecursionError):
            print(json.dumps(dict(schema=1,revision=rev,authorized=False,decision="invalid")))
            return 2
        if not result["restrictions"] and (not ids or not ids.issubset(review["persons"](reg))):
            result["decision"] = "unknown_person"
        result["ranges"] = None
        if ids and ids.issubset(review["persons"](reg)) and not result["restrictions"]:
            result["ranges"] = review["numeric_coverage"](db,plan)
        if a.brief:
            review["brief_check"](result)
        decision = result["decision"]
        code = 0 if decision=="new" else 10 if decision.startswith("repeat_") else 11
    elif a.cmd == "person":
        if a.biography or a.counts:
            if a.biography and (a.brief or a.counts or a.offset<0 or not 1<=a.limit<=100):
                raise ValueError("use --biography with a person ID, --offset >= 0 and --limit 1..100")
            found = a.term in review["persons"](reg)
            result = dict(exact_id=found,details_omitted=True,coverage_complete=False,
                          gedcom_mapped=False,next_action="check_person_id")
            if found:
                context = runpy.run_path(str(Path(__file__).with_name("biography.py")))["Context"](reg)
                entries = context.biography(a.term,offset=a.offset if a.biography else 0,
                                             limit=a.limit if a.biography else 0)
                result["biographical_artifacts"] = entries["total"]
                from types import SimpleNamespace
                geography = runpy.run_path(str(Path(__file__).with_name("place_cards.py")))
                hint = geography["person_hint"](db,SimpleNamespace(**globals()),reg,a.term)
                if hint:
                    result["place_context"] = hint
            if found and a.biography:
                result.update(details_omitted=False,biography=entries,
                              next_action="review_biographical_sources_and_claims")
            elif found:
                data = review["person"](db,reg,a.term,True)
                counts = {key:len(data[key]) for key in
                          ("claims","artifacts","searches","records","unconfirmed","logs","gaps")}
                holds = any(row.get("scan_reviews") for key in ("searches","unconfirmed") for row in data[key])
                result.update(counts=counts,human_scan_review=holds,
                              next_action="human_scan_review" if holds else "review_person_and_coverage")
            else:
                code = 2
        else:
            result = review["person"](db,reg,a.term,a.brief)
    elif a.cmd == "summary":
        if not 0 <= a.since <= rev:
            raise ValueError("unknown revision")
        result = review["summary"](db,a.since,review["persons"](reg))
    elif a.cmd == "person-backfill":
        result = review["backfill"](db,reg)
    result.update(schema=1,revision=rev,scope="stored case only",live="unchecked",authorized=False)
    if a.json:
        print(search_json(result,sort_keys=True))
    else:
        print("revision",rev,"stored case only, live unchecked, no authorization")
        for key,value in result.items():
            if key not in ("schema","scope","revision","live","authorized"):
                for item in (value if isinstance(value,list) else [value]):
                    print(key,json.dumps(item,ensure_ascii=False))
    return code


def structured_search(db,a,rev,retired,*,batch=False,checked=None):
    params = []
    if a.unordered:
        tokens = review["words"](a.term)
        if not tokens:
            raise ValueError("empty tokens")
        db.create_function("contains_words",1,lambda s: int(tokens <= review["words"](s)))
        condition = "contains_words(lines.body)"
    elif a.literal:
        db.create_function("fold",1,fold)
        condition = "instr(fold(lines.body),?)"
        params.append(fold(a.term))
    else:
        condition = "lines match ?"
        params.append('"'+a.term.replace('"','""')+'"')
    condition += " and "+search_scope(db)
    if a.path:
        condition += " and v.path=?"
        params.append(a.path)
    if a.person is not None:
        allowed = review["participant_lines"](db,a.person)
        db.create_function("allowed_event",2,lambda vid,num: int((vid,num) in allowed))
        condition += " and allowed_event(v.id,lines.num)"
    # check_fts has verified every indexed line already. Locator replies still
    # verify the full source body and freshness below, but need no line text.
    column = "NULL" if getattr(a,"locators",False) and getattr(a,"brief",False) else "lines.body"
    rows = db.execute("""select v.path,v.id,lines.num,"""+column+""" from lines
        join current c on c.id=lines.vid join versions v on v.id=c.id where """+condition+
        " order by v.id desc,lines.num limit ? offset ?",[*params,a.limit+1,a.offset]).fetchall()
    results = []
    if checked is None:
        checked = {}
    for key,vid,num,text in rows[:a.limit]:
        if vid not in checked:
            body,digest = db.execute("select body,digest from versions where id=?",(vid,)).fetchone()
            if sha(body)!=digest:
                raise ValueError("damaged search source")
            checked[vid] = freshness(key,digest,retired) if eligible(key) else "stored only"
        results.append(dict(key=key,version=vid,line=num,text=text,live=checked[vid]))
    more = a.offset+a.limit if len(rows)>a.limit else None
    if batch:
        return dict(rows=results,offset=a.offset,limit=a.limit,next_offset=more)
    if a.json:
        print(search_json(dict(schema=1,revision=rev,scope="current stored lines",rows=results,
                              offset=a.offset,limit=a.limit,next_offset=more)))
    else:
        print("revision",rev,"stored snapshot, live unchecked")
        for row in results:
            print(row["key"],row["version"],row["line"],row["live"],row["text"])
        if more:
            print("INCOMPLETE next --offset",more)


def readonly_digest(identity):
    # Closing another fd in this process could release the SQLite connection's
    # POSIX locks. A separate reader hashes a pinned, owner-only regular file.
    import subprocess
    reader = """
import hashlib,os,stat,sys
path = sys.stdin.buffer.read()
with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as stream:
    def check():
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or
                info.st_mode&0o077 or info.st_nlink!=1 or
                (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
                !=tuple(map(int,sys.argv[1:]))):
            sys.exit(1)
    check()
    digest = hashlib.file_digest(stream,"sha256").digest()
    check()
    sys.stdout.buffer.write(digest)
"""
    result = subprocess.run([sys.executable,"-ISB","-X","utf8","-c",reader,*map(str,identity)],
                            input=os.fsencode(DB),capture_output=True)
    if result.returncode or len(result.stdout)!=32:
        raise ValueError("read-only source verification failed")
    return result.stdout


def session_stamp(source):
    # These detect changes, never authorize reading unverified database pages.
    # data_version is comparable only on this same open, idle connection.
    if source.in_transaction:
        raise ValueError("unexpected transaction between queries")
    version = source.execute("pragma data_version").fetchone()[0]
    paths = (DB,Path(str(DB)+"-wal"))

    def identities():
        source.check_paths()
        result = []
        for path in paths:
            try:
                s = path.lstat()
            except FileNotFoundError:
                if path == DB:
                    raise
                result.append(None)
            else:
                result.append((s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns))
        source.check_paths()
        return result

    initial = identities()
    # Read-only macOS sandboxes can rebuild a private WAL index on each
    # read transaction. Require reproducible counter drift, an empty WAL
    # and identical pinned bytes instead of accepting arbitrary drift.
    if (sys.platform=="darwin" and initial[1] and initial[1][2]==0
            and not any(os.access(p,os.W_OK) for p in (*paths,Path(str(DB)+"-shm")))):
        counters = [source.execute("pragma data_version").fetchone()[0] for _ in range(2)]
        if counters==[version+1,version+2]:
            digest = readonly_digest(initial[0])
            if identities()!=initial:
                raise ValueError("source changed during read-only verification")
            return [("readonly_bytes",digest),*initial]
        if counters!=[version,version]:
            raise ValueError("unstable source version")
    return [version,*initial]


def search_json(value,*,compact=True,sort_keys=False):
    """Render a terminal-safe UTF-8 reply. Keep canonical hashes independent of presentation."""
    # JSONL must remain one physical line even for non-ASCII line separators.
    text = json.dumps(value,ensure_ascii=False,sort_keys=sort_keys,separators=(",",":") if compact else None)
    return boundary["safe"](text,json_output=True).replace("\u2028","\\u2028").replace("\u2029","\\u2029")


def page_cursors(db,q,revision):
    """Bind each unseen suffix to a single term, reader, workspace and content snapshot."""
    reader=getattr(q,"reader",None)
    if reader is None:
        return None
    content=hashlib.sha256()
    for vid,digest in db.execute("select v.id,v.digest from current c join versions v using(id) order by v.id"):
        content.update(f"{vid}:{digest}\n".encode())
    guard=["stored-lines-v1",workspace_id(),revision,content.hexdigest(),reader,
           q.literal,q.unordered,q.path,q.person]
    def pin(term,offset):
        return sha(search_json([guard,term,offset]).encode())
    if q.continuation is not None and q.continuation!=pin(q.term,q.offset):
        raise ValueError("search continuation changed; review the current scope")
    return pin


def remaining_pages(q,result,pin):
    pending=[]
    for i,(term,page) in enumerate(zip((q.term,*q.also),result.get("pages",[result]),strict=True)):
        if page["next_offset"] is not None:
            pending.append(i)
            if pin:
                page["continuation"]=pin(term,page["next_offset"])
        else:
            page.pop("continuation",None)
    if pending or pin or "unfinished" in result:
        result["unfinished"]=pending
    return result


def search_options(q):
    reader=getattr(q,"reader",None)
    cursor=getattr(q,"continuation",None)
    if reader is not None and (not isinstance(reader,str) or not re.fullmatch(r"[\w.-]{1,64}",reader)
                               or not getattr(q,"json",True) or q.offset and cursor is None):
        raise ValueError("reader requires JSON and a continuation for later pages")
    if cursor is not None and (not reader or q.also or not isinstance(cursor,str)
                               or not re.fullmatch("[a-f0-9]{64}",cursor)):
        raise ValueError("continue a single query with its original reader")
    budget = getattr(q,"reply_bytes",None)
    locators = getattr(q,"locators",False)
    if type(locators) is not bool or locators and not q.brief:
        raise ValueError("locators require brief search")
    if type(q.brief) is not bool or (budget is not None and
            (not q.brief or type(budget) is not int or not 1024 <= budget <= 1048576)):
        raise ValueError("brief search requires a reply budget of 1024 to 1048576 bytes")
    if q.brief and isinstance(q.also,(list,tuple)) and len(q.also) >= 32:
        raise ValueError("split brief search into batches of up to 32 terms")


def excerpt(text,term):
    # Folded offsets need not be original offsets (e.g. sharp s).
    width = 128
    if len(text) <= width:
        return text
    folded = fold(text)
    pos = folded.find(fold(term))
    if pos < 0:
        pos = next((folded.index(t) for t in fold(term).split() if t in folded),0)
    if len(folded) != len(text) and pos:
        used = 0
        for n,ch in enumerate(text):
            used += len(fold(ch))
            if used > pos:
                pos = n
                break
    start = min(len(text)-width,max(0,pos-40))
    return text[start:start+width]


def brief_search(db,q,header,retired):
    """Share exact line locators and optional excerpts across query pages."""
    budget = q.reply_bytes or 4096
    pin=page_cursors(db,q,header["revision"])
    # Cap the SQL window too. The wire envelope cannot fit more hit objects.
    query = argparse.Namespace(**{**vars(q),"limit":min(q.limit,budget//40,256)})
    pages = structured_batch(db,query,header["revision"],retired)["pages"]
    terms = [q.term,*q.also]
    docs, hits, refs = [], [], [dict(hits=[],next_offset=None) for _ in pages]
    doc_index, hit_index = {}, {}
    locators = getattr(q,"locators",False)
    result = dict(header)
    result["locators_only" if locators else "excerpts_only"] = True
    result.update(offset=q.offset,documents=docs,hits=hits,pages=refs)
    # Reserve the longest possible cursor for each page, plus the line ending.
    # Count additions once rather than re-encoding all previous hits per row.
    def size(value):
        return len(search_json(value).encode("utf-8"))
    for ref in refs:
        ref["next_offset"] = max(1000,q.offset+query.limit)
    result["incomplete"] = False
    remaining_pages(q,result,pin)
    remaining = budget-size(result)-len(os.linesep)
    def render():
        for page,ref in zip(pages,refs):
            used = len(ref["hits"])
            ref["next_offset"] = q.offset+used if used<len(page["rows"]) else page["next_offset"]
        result["incomplete"] = any(ref["next_offset"] is not None for ref in refs)
        return search_json(remaining_pages(q,result,pin))
    # Round-robin allocation keeps common terms from hiding rare ones.
    stopped = set()
    for n in range(max(len(p["rows"]) for p in pages)):
        for i,page in enumerate(pages):
            if i in stopped or n>=len(page["rows"]):
                continue
            row = page["rows"][n]
            vid = row["version"]
            key = (vid,row["line"])
            new_doc, new_hit = vid not in doc_index, key not in hit_index
            ref = refs[i]["hits"]
            index = hit_index.get(key,len(hits))
            cost = len(str(index))+bool(ref)
            if new_doc:
                doc = {k:row[k] for k in ("key","version","live")}
                cost += size(doc)+bool(docs)
            if new_hit:
                hit = dict(doc=doc_index.get(vid,len(docs)),line=row["line"])
                if not locators:
                    snippet = excerpt(row["text"],terms[i])
                    hit.update(excerpt=snippet,clipped=snippet!=row["text"])
                cost += size(hit)+bool(hits)
            if cost > remaining:
                stopped.add(i)
                continue
            remaining -= cost
            if new_doc:
                doc_index[vid] = len(docs)
                docs.append(doc)
            if new_hit:
                hit_index[key] = index
                hits.append(hit)
            ref.append(index)
    text = render()
    if len(text.encode("utf-8"))+len(os.linesep)>budget or (not hits and result["incomplete"]):
        raise ValueError("reply budget too small for locators; raise reply bytes or split terms")
    return text


def literal_pages(db,args,retired):
    """After check_rows, current source lines equal the verified index, including line numbers."""
    terms = list(map(fold,[args.term,*args.also]))
    allowed = review["participant_lines"](db,args.person) if args.person is not None else None
    pages = [dict(rows=[],offset=args.offset,limit=args.limit,next_offset=None) for _ in terms]
    remaining = [args.offset]*len(terms)
    active = set(range(len(terms)))
    sql = "select v.path,v.id,v.body,v.digest from versions v join current c on c.id=v.id where "+search_scope(db)
    params = ()
    if args.path:
        sql += " and v.path=?"
        params = (args.path,)
    for key,vid,body,digest in db.execute(sql+" order by v.id desc",params):
        live = None
        for num,text in enumerate(body.decode("utf-8-sig","replace").splitlines(),1):
            if not text.strip() or (allowed is not None and (vid,num) not in allowed):
                continue
            line = fold(text)
            for i in [i for i in active if terms[i] in line]:
                if remaining[i]:
                    remaining[i] -= 1
                    continue
                page = pages[i]
                if len(page["rows"]) == args.limit:
                    page["next_offset"] = args.offset+args.limit
                    active.remove(i)
                    if not active:
                        return dict(pages=pages)
                    continue
                if live is None:
                    if sha(body)!=digest:
                        raise ValueError("damaged search source")
                    live = freshness(key,digest,retired)
                page["rows"].append(dict(key=key,version=vid,line=num,text=text,live=live))
    return dict(pages=pages)


def structured_batch(db, args, rev, retired):
    if args.literal and (args.also or getattr(args,"brief",False)):
        return literal_pages(db,args,retired)
    pages = []
    checked = {}
    for term in (args.term, *args.also):
        query = argparse.Namespace(**{**vars(args), "term":term})
        pages.append(structured_search(db, query, rev, retired, batch=True, checked=checked))
    return dict(pages=pages)


def session_line(db,q,header,retired):
    """Expand one exact current locator inside the same verified snapshot."""
    loc = q.read
    if (not isinstance(loc,dict) or set(loc)!={"key","version","line"}
            or not isinstance(loc["key"],str) or not loc["key"]
            or any(type(loc[k]) is not int or not 1<=loc[k]<2**63 for k in ("version","line"))
            or type(q.offset) is not int or q.offset<0
            or type(q.reply_bytes) is not int or not 1024<=q.reply_bytes<=1048576):
        raise ValueError("invalid line locator or budget")
    row = db.execute("""select v.body,v.digest from versions v join current c using(id)
        where v.id=? and v.path=?""",(loc["version"],loc["key"])).fetchone()
    if not row or sha(row[0])!=row[1]:
        raise ValueError("unknown or damaged current version")
    try:
        lines = row[0].decode("utf-8-sig").splitlines()
    except UnicodeError:
        raise ValueError("invalid UTF-8, inspect the original bytes privately") from None
    if loc["line"]>len(lines):
        raise ValueError("unknown line")
    text = lines[loc["line"]-1]
    if not text.strip() or q.offset>=len(text):
        raise ValueError("invalid line offset")
    live = freshness(loc["key"],row[1],retired)
    low,high = q.offset+1,min(len(text),q.offset+q.reply_bytes)
    best = None
    while low<=high:
        end = (low+high)//2
        more = end<len(text)
        page = search_json(dict(**header,read=loc,live=live,offset=q.offset,
                                text=text[q.offset:end],incomplete=more,next_offset=end if more else None))
        if len(page.encode("utf-8"))+len(os.linesep)<=q.reply_bytes:
            best = page
            low = end+1
        else:
            high = end-1
    if best is None:
        raise ValueError("increase reply_bytes for this locator")
    return best


def session_query(line, *, brief=False):
    try:
        obj = json.loads(line,object_pairs_hook=unique_object)
    except (ValueError,RecursionError):
        raise ValueError("invalid session JSON") from None
    if isinstance(obj,dict) and "read" in obj:
        if obj.keys()-{"read","offset","reply_bytes"}:
            raise ValueError("expected line locator only")
        return argparse.Namespace(**({"offset":0,"reply_bytes":4096}|obj))
    fields = dict(term=None, also=(), path=None, person=None, literal=False, unordered=False, limit=8, offset=0, brief=brief, reply_bytes=None, locators=False,
                  reader=None, continuation=None)
    if not isinstance(obj,dict) or obj.keys()-fields.keys():
        raise ValueError("expected search fields only")
    q = argparse.Namespace(**(fields | obj))
    search_options(q)
    if brief and not q.brief:
        raise ValueError("brief session requires bounded replies")
    if "reply_bytes" in obj and q.reply_bytes is None:
        raise ValueError("invalid reply budget")
    if "also" in obj:
        if not isinstance(q.also, list) or not q.also:
            raise ValueError("expected additional search terms")
        for term in q.also:
            if not isinstance(term, str) or not term.strip() or "\0" in term:
                raise ValueError("invalid search text")
            term.encode("utf-8")
    for field in ("term","path","person"):
        if field not in obj:
            continue
        value = obj[field]
        if not isinstance(value,str) or not value.strip() or "\0" in value:
            raise ValueError("invalid search text")
        value.encode("utf-8")
    if (q.term is None or type(q.literal) is not bool or type(q.unordered) is not bool
            or (q.literal and q.unordered) or type(q.limit) is not int or type(q.offset) is not int
            or not 1 <= q.limit < 2**63-1 or not 0 <= q.offset < 2**63):
        raise ValueError("invalid session query")
    return q


# Eligibility ceiling for the shared memory VFS, not a process memory limit.
# Larger snapshots still work with the ordinary private SQLite pager.
SESSION_SHARED_MIB = 1024


def scratch_mib(value):
    n = int(value)
    if n < 0:
        raise argparse.ArgumentTypeError("nonnegative MiB required")
    return n


def session_parallel_checks(source, max_mib):
    if not sqlite3.threadsafety or max_mib <= 0:
        return False
    pages, = source.execute("pragma page_count").fetchone()
    size, = source.execute("pragma page_size").fetchone()
    return 0 < pages * size <= min(max_mib, SESSION_SHARED_MIB) * 1024**2


def memory_settings(db, logical_name=None):
    # Some memdb builds (including Debian 12) report the logical VFS name.
    # A plain :memory: connection must still report an empty filename.
    databases = db.execute("pragma database_list").fetchall()
    if (databases != [(0, "main", "")] and
            (logical_name is None or databases != [(0, "main", logical_name)])):
        raise ValueError("private memory database unavailable")
    if db.execute("pragma journal_mode").fetchall() != [("memory",)]:
        raise ValueError("private memory database unavailable")
    db.execute("pragma trusted_schema=off")
    db.execute("pragma temp_store=memory")


@contextmanager
def memory_pair():
    # SQLite memdb shares bytes inside this process only. Keep the connections'
    # page caches and locks independent. Never name a DB after a workspace.
    import secrets
    # mode=rw forbids filesystem creation. On POSIX a name under the null
    # device cannot have a disk backing or a journal, even if a VFS is wrong.
    logical_name = None
    token = "/krk-" + secrets.token_hex(24)
    if os.name == "posix":
        logical_name = "/dev/null" + token
        try:
            os.lstat(logical_name)
        except NotADirectoryError:
            pass
        else:
            raise ValueError("private memory namespace unavailable")
    uri = "file:" + (logical_name or token) + "?vfs=memdb&cache=private&mode=rw"
    with closing(sqlite3.connect(uri, uri=True, check_same_thread=False)) as writer, \
            closing(sqlite3.connect(uri, uri=True)) as reader:
        memory_settings(writer, logical_name)
        memory_settings(reader, logical_name)
        yield writer, reader


def shared_memory_supported():
    """Probe only disposable data. Never retry a failed workspace verification."""
    import secrets
    marker = secrets.token_hex(16)
    try:
        with memory_pair() as (writer, reader):
            writer.execute("create virtual table probe using fts5(body)")
            writer.execute("insert into probe values(?)", (marker,))
            writer.commit()
            reader.execute("begin")
            if reader.execute("select body from probe").fetchall() != [(marker,)]:
                return False
            writer.execute("insert into probe(probe) values('integrity-check')")
            writer.rollback()
            return reader.execute("select body from probe").fetchall() == [(marker,)]
    except sqlite3.OperationalError as exc:
        if str(exc) in ("no such vfs: memdb", "no such table: probe"):
            return False
        raise


def memory_journal(writer):
    # A backup can carry a WAL header. Switch only the in-memory destination
    # before opening its read transaction, without creating disk sidecars.
    for pragma, expected in (("locking_mode=exclusive", "exclusive"),
                             ("journal_mode=memory", "memory"),
                             ("locking_mode=normal", "normal")):
        if writer.execute("pragma " + pragma).fetchall() != [(expected,)]:
            raise ValueError("private memory journal unavailable")


@contextmanager
def session_snapshot(source, max_mib):
    with contextlib.ExitStack() as stack:
        source.execute("begin")
        try:
            schema_contract(source)
            if session_parallel_checks(source, max_mib) and shared_memory_supported():
                writer, copy = stack.enter_context(memory_pair())
            else:
                writer = copy = stack.enter_context(closing(sqlite3.connect(":memory:")))
                memory_settings(copy)
            source.backup(writer)
        finally:
            source.rollback()
        if writer is not copy:
            memory_journal(writer)
        schema_contract(writer)
        if writer is copy:
            native_fts(writer)
            writer.rollback()
        copy.execute("pragma query_only=on")
        if copy.execute("pragma query_only").fetchone() != (1,):
            raise ValueError("read-only snapshot unavailable")
        copy.execute("begin")
        if writer is copy:
            retired = _validate_contents(copy)
            check_rows(copy, verify_digests=True)
        else:
            schema_contract(copy)
            try:
                retired, _ = parallel_checks(copy, writer, True)
            finally:
                writer.rollback()
                writer.close()
        yield copy, retired


def search_session(source, recheck, requests, *, max_scratch_mib=SESSION_SHARED_MIB, ready=False, brief=False):
    """One verified, process-local copy. Never hold a disk read transaction while waiting."""
    if recheck is None:
        raise ValueError("workspace guard required")
    initial = session_stamp(source)
    with session_snapshot(source, max_scratch_mib) as (copy, retired):
        if ready:
            recheck()
        if session_stamp(source) != initial:
            raise ValueError("source changed during session setup")
        rev = revision(copy)
        header = dict(schema=1, revision=rev, scope="verified memory snapshot")
        if ready:
            print(json.dumps(dict(**header, ready=True)), flush=True)
        for line in requests:
            q = session_query(line,brief=brief)
            recheck()
            if session_stamp(source) != initial:
                raise ValueError("source changed; end search session")
            if hasattr(q,"read"):
                text = session_line(copy,q,header,retired)
            elif q.brief:
                text = brief_search(copy,q,header,retired)
            else:
                pin=page_cursors(copy,q,rev)
                page = (structured_batch(copy,q,rev,retired) if q.also else
                        structured_search(copy,q,rev,retired,batch=True))
                text = search_json(remaining_pages(q,dict(**header, **page),pin),compact=False)
            recheck()
            if session_stamp(source) != initial:
                raise ValueError("source changed during search")
            print(text,flush=True)


def delta_rows(db,since,limit,offset=0):
    values=db.execute("select path,id,author,kind,branch,stamp from versions "
                      "where id>? order by id desc limit ? offset ?",
                      (since,limit+1,offset)).fetchall()
    rows=[dict(zip(("key","version","author","kind","branch","stored_at"),row)) for row in values[:limit]]
    return rows,len(values)>limit


def delta_page(db,a,recheck):
    """Keep the text command intact. JSON continuations cannot shift to a newer tip."""
    db.execute("begin")
    validate_state(db)
    rev=revision(db)
    def failed(reason):
        print(search_json(dict(schema=1,ready=False,revision=rev,error=reason,
                               network_authorized=False,next_action="review_current_revision")))
        return 2
    if a.revision is not None and a.revision!=rev:
        return failed("revision_changed")
    if (not 0<=a.since<=rev or not 1<=a.limit<=1000 or not 0<=a.offset<=rev-a.since
            or a.offset and (a.revision is None or a.offset==rev-a.since)):
        return failed("invalid_delta_range")
    workspace=workspace_id()
    def token(offset):
        return sha(json.dumps(["delta-v1",workspace,rev,a.since,a.limit,offset]).encode())
    if (a.offset and a.continuation!=token(a.offset)) or (not a.offset and a.continuation is not None):
        return failed("delta_scope_changed")
    rows,more=delta_rows(db,a.since,a.limit,a.offset)
    argv=["store","delta",str(a.since),"--revision",str(rev),"--limit",str(a.limit),
          "--offset",str(a.offset+a.limit),"--continuation",token(a.offset+a.limit),"--json"] if more else None
    if recheck:
        recheck()
    db.check_paths()
    if workspace_id()!=workspace:
        return failed("delta_scope_changed")
    print(search_json(dict(schema=1,revision=rev,since=a.since,offset=a.offset,rows=rows,
                           incomplete=more,next_page_argv=argv,live="unchecked",network_authorized=False)))
    return 0


def branch_context(db,branch,retired,*,no_handoff=False):
    check_branch(branch)
    key='CHECKPOINT-DETAILS.md'
    saved = head(db,key)
    if not saved:
        raise ValueError("missing stored handoff")
    v,h=saved
    body=db.execute('select body from versions where id=?',(v,)).fetchone()[0]
    if sha(body)!=h: raise ValueError('damaged handoff')
    omit = no_handoff
    if key in retired:
        raise ValueError("retired handoff")
    try:
        (ROOT/key).lstat()
    except FileNotFoundError:
        matches = False
    else:
        matches = sha(read(key,exact=True)) == h
    if omit:
        print("INCOMPLETE: handoff omitted; stored cards only")
    elif not matches:
        raise ValueError("stale handoff CHECKPOINT-DETAILS.md; use store drift --json and review before import")
    else:
        lines=body.decode().splitlines()
        marker='## '+branch
        if marker in lines:
            start=lines.index(marker)
            print(key,v,'line',start+1)
            for line in lines[start:]:
                if line.startswith('## ') and line!=marker: break
                print(line)
        else: print('no section, check live queue and registers')
    for path,vid,body in db.execute('select v.path,v.id,v.body from versions v join current c on c.id=v.id where v.branch=? order by v.id desc',(branch,)):
        obj=json.loads(body)
        print(path,vid,obj['status'],obj['summary'],obj['source'],obj['next'])
    return


def output(db,a):
    if a.cmd == 'search':
        if not (1 <= a.limit < 2**63-1 and 0 <= a.offset < 2**63):
            raise ValueError('invalid range')
        terms = (a.term,*getattr(a,'also',()))
        if any(not t.strip() for t in terms):
            raise ValueError('empty term')
    db.execute('begin')
    if a.cmd == 'search' or (a.cmd == 'context' and getattr(a,'no_handoff',False)):
        retired,_ = check_fts(db)
    else:
        retired = validate_state(db)
    rev=revision(db)
    if a.cmd=='read':
        version=a.version if a.version is not None else (head(db,a.key) or [None])[0]
        row=db.execute('select body,digest from versions where id=? and path=?',(version,a.key)).fetchone()
        if not row:
            raise ValueError("unknown version; try store locate TEXT or store history KEY")
        if sha(row[0])!=row[1]:
            raise ValueError("damaged version")
        print("stored revision",rev,"live",freshness(a.key,row[1],retired),file=sys.stderr)
        if a.raw:
            if sys.stdout.isatty():
                raise ValueError('redirect raw output to a private file')
            sys.stdout.buffer.write(row[0])
            return
        lines=row[0].decode('utf-8-sig','replace').splitlines()
        start=a.start
        end=a.end if a.end is not None else len(lines)
        if not lines and start==1 and end==0:
            print(a.key,version,row[1],'0 lines')
            return
        if start<1 or start>end or end>len(lines):
            raise ValueError(f"invalid range for store read. {len(lines)} lines. "
                             "Use one-based inclusive lines or omit --end to read through the last line.")
        print(a.key,version,row[1],len(lines),'lines')
        for n in range(start,end+1): print(str(n),lines[n-1])
        return
    if a.cmd!='search':print('revision',rev,'offline leads only; stored snapshot, live unchecked')
    if a.cmd=='status': return
    if a.cmd=='context':
        return branch_context(db,a.branch,retired,no_handoff=getattr(a,'no_handoff',False))
    if a.cmd=='search':
        if getattr(a,"brief",False):
            header = dict(schema=1,revision=rev,scope="current stored lines")
            print(brief_search(db,a,header,retired))
            return
        if getattr(a,"person",None) is not None or any(getattr(a,k,False) for k in ("json","unordered")):
            if a.json:
                pin=page_cursors(db,a,rev)
                data=(structured_batch(db,a,rev,retired) if len(terms)!=1
                      else structured_search(db,a,rev,retired,batch=True))
                result=dict(schema=1,revision=rev,scope="current stored lines",**data)
                print(search_json(remaining_pages(a,result,pin)))
                return
            if len(terms)!=1:
                raise ValueError("multiple structured queries require --json")
            return structured_search(db,a,rev,retired)
        # Keep the entire batch private until every page has been verified.
        with io.StringIO() as pending:
            print('revision',rev,'offline leads only; stored snapshot, live unchecked',file=pending)
            for number,term in enumerate(terms,1):
                if len(terms)>1:print('query',number,file=pending)
                _page(db,argparse.Namespace(**{**vars(a),'term':term}),rev,pending,retired)
            sys.stdout.write(pending.getvalue())
        return
    if a.limit<1 or a.offset<0: raise ValueError('invalid range')
    _page(db,a,rev,sys.stdout,retired)

def _page(db,a,rev,stream,retired):
    params=[]
    if a.cmd=='locate':
        db.create_function('fold',1,fold)
        sql="select c.path,c.id from current c where instr(fold(c.path),?)>0 order by c.path"
        params.append(fold(a.term))
    elif a.cmd=='search':
        if a.literal:
            cond='instr(fold(lines.body),?)>0'
            params.append(fold(a.term))
            db.create_function('fold',1,fold)
        else:
            cond='lines match ?'
            params.append('"'+a.term.replace('"','""')+'"')
        sql="""select v.path,v.id,lines.num,lines.body from lines
               join current c on c.id=lines.vid join versions v on v.id=c.id where """+cond+" and "+search_scope(db)
        if a.path:
            sql+=' and v.path=?'
            params.append(a.path)
        sql+=' order by v.id desc,lines.num'
    else:
        sql="select v.path,v.id,v.author,v.kind,v.branch,v.stamp from versions v "
        if a.cmd=='delta':
            if not 0<=a.since<=rev: raise ValueError('unknown revision')
            sql+='where v.id>?'
            params.append(a.since)
        elif a.cmd=='history':
            sql+='where v.path=?'
            params.append(a.key)
        else:
            sql+="join current c on c.id=v.id where v.kind!='markdown'"
            if a.branch:
                sql+=' and branch=?'
                params.append(a.branch)
        sql+=' order by v.id desc'
    rows=db.execute(sql+' limit ? offset ?',params+[a.limit+1,a.offset]).fetchall()
    if a.cmd=='search':
        checked=None
        for key,vid,num,text in rows:
            if checked!=vid:
                body,digest=db.execute('select body,digest from versions where id=?',(vid,)).fetchone()
                if sha(body)!=digest: raise ValueError('damaged search source')
                lines=body.decode('utf-8-sig','replace').splitlines()
                checked=vid
            if type(num)!=int or not 1<=num<=len(lines) or lines[num-1]!=text or not text.strip():
                raise ValueError('damaged search hit')
    if a.cmd in ("search","locate"):
        for key in dict.fromkeys(row[0] for row in rows[:a.limit]):
            if eligible(key):
                state = freshness(key, head(db,key)[1], retired)
                if state != "matches":
                    print("WARNING stored document live",state,"use store drift --json",file=stream)
    last=None
    for row in rows[:a.limit]:
        vals=list(map(str,row))
        if a.cmd=='search' and not a.full and len(vals[-1])>280:
            pos=max(0,fold(vals[-1]).find(fold(a.term))-95)
            vals[-1]='[…]' + vals[-1][pos:pos+280]+'[…]'
        if a.cmd=='search' and a.path:
            if last!=row[1]:
                print('version',row[1],file=stream)
                last=row[1]
            vals=vals[2:]
        print('\t'.join(vals),file=stream)
    if len(rows)>a.limit:print('INCOMPLETE next --offset',a.offset+a.limit,file=stream)
    if not rows: print('no indexed matches',file=stream)
def fold(s):
    return s.casefold().replace('ё','е')
def positive(value):
    n=int(value)
    if not 1 <= n < 2**63: raise argparse.ArgumentTypeError('positive signed 64-bit number required')
    return n

def context_page(text, rev, budget, cursor, partial, *, scope=None):
    """Bound the complete UTF-8 envelope, including escapes, cursor and newline."""
    text = boundary["safe"](text)
    signature = sha(text.encode("utf-8"))
    if scope is not None:
        signature = sha(json.dumps([scope,signature],separators=(",",":")).encode())
    def token(position):
        checksum = sha(f"{rev}:{signature}:{position}".encode())
        return f"{checksum}:{position}"
    start = 0
    if cursor is not None:
        match = re.fullmatch(r"([0-9a-f]{64}):([1-9][0-9]{0,18})", cursor)
        if not match or cursor != token(int(match[2])) or int(match[2]) >= len(text):
            raise ValueError("invalid or stale cursor; restart from the first page")
        start = int(match[2])

    def page(end):
        more = end < len(text)
        obj = dict(schema=1, revision=rev, incomplete=more or partial,
                   next_cursor=token(end) if more else None, content=text[start:end])
        return (json.dumps(obj,ensure_ascii=False,separators=(",",":"))+"\n").encode()

    # A final page has a shorter envelope because it needs no cursor.
    hi = min(len(text), start+budget)
    if hi == len(text) and len(last := page(hi)) <= budget:
        return last
    lo = start
    while lo+1 < hi:
        mid = (hi+lo)//2
        if len(page(mid)) <= budget:
            lo = mid
        else:
            hi = mid
    if lo == start:
        raise ValueError("insufficient page budget")
    return page(lo)


def main(scan=None, *, recheck=None, app=None):
    boundary['location'](ROOT)
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='cmd',required=True)
    sub.add_parser("append",help="preview a journal append or a reviewed report transfer")
    scratch = sub.add_parser("scratch",allow_abbrev=False,
                             help="create a private external directory or remove it only when empty")
    scratch.add_argument("path")
    if app is not None:
        app.load("scratch", ROOT).options(scratch)
    scratch.add_argument("--json",action="store_true",required=True)
    gate = sub.add_parser("dispatch",allow_abbrev=False)
    gate.add_argument("plan")
    gate.add_argument("sha256")
    gate.add_argument("--json",action="store_true",required=True)
    gate.add_argument("--reserve")
    gate.add_argument("--review")
    gate.add_argument("--reason")
    gate.add_argument("--scratch-mib",type=scratch_mib,default=0)
    gate.add_argument("--page-size",type=positive,default=3)
    gate.add_argument("--page",type=positive,default=1)
    gate.add_argument("--seen",action="append",default=[])
    assignment = sub.add_parser("assignment",allow_abbrev=False)
    assignment.add_argument("ticket")
    assignment.add_argument("sha256")
    assignment.add_argument("--json",action="store_true",required=True)
    assignment.add_argument("--worker")
    close = sub.add_parser("finish",allow_abbrev=False)
    close.add_argument("key")
    close.add_argument("--reconcile-restored",action="store_true")
    close.add_argument("--version",type=positive,required=True)
    close.add_argument("--author",required=True)
    outcome = close.add_mutually_exclusive_group(required=True)
    outcome.add_argument("--cancel",action="store_true")
    outcome.add_argument("--result",nargs=2,metavar=("CARD","VERSION"))
    session = sub.add_parser("search-session", allow_abbrev=False,
                             help="read JSON search requests, one per line, on one verified snapshot")
    session.add_argument("--brief",action="store_true",help="default to bounded excerpts for each request")
    session.add_argument("--ready", action="store_true", help="emit one readiness record before reading requests")
    session.add_argument("--max-scratch-mib", type=scratch_mib, default=SESSION_SHARED_MIB,
                         help="parallel snapshot size ceiling in MiB (default and maximum %(default)s, 0 for serial checks)")
    for cmd in ('claim','impact','person','person-backfill','summary','check-search','drift','reference','status','verify','backup','record','import','search','read','delta','history','cards','locate','context'):
        p=sub.add_parser(cmd,allow_abbrev=False)
        if cmd in ("claim","impact","context","person","summary","search"):
            p.add_argument("--max-bytes",type=positive)
            p.add_argument("--cursor")
        if cmd in ('record','import'):p.add_argument('--author',required=True)
        if cmd=="record":
            p.add_argument("--jsonl", nargs=2, metavar=("PATH","SHA256"))
            p.add_argument("--revision", type=int)
        if cmd=='import':
            p.add_argument('--base',type=int)
            decision = p.add_mutually_exclusive_group()
            decision.add_argument("--preview",action="store_true")
            decision.add_argument("--confirm-loss",metavar="SHA256")
            group=p.add_mutually_exclusive_group(required=True)
            group.add_argument('--file',nargs=2,action='append',metavar=('PATH','SHA256'))
            group.add_argument('--manifest',nargs=2,metavar=('PATH','SHA256'))
        if cmd in ("claim","impact","drift","person","person-backfill","summary","check-search","search"):
            p.add_argument("--json",action="store_true")
        if cmd=="check-search":
            p.add_argument("--brief", action="store_true")
        if cmd=="claim":
            p.add_argument("term", metavar="CLAIM_ID")
            p.add_argument("--at", type=positive)
            p.add_argument("--brief", action="store_true")
        if cmd=="impact":
            p.add_argument("--since", type=positive, required=True)
        if cmd=="person":
            p.add_argument("term")
            p.add_argument("--counts",action="store_true",help="exact ID only, omit personal details")
            p.add_argument("--brief",action="store_true")
            p.add_argument("--biography",action="store_true",help="private register summaries for an exact person ID")
            p.add_argument("--limit",type=int,default=20)
            p.add_argument("--offset",type=int,default=0)
        if cmd=="person-backfill":
            p.add_argument("--dry-run",required=True,action="store_true")
        if cmd=="summary":
            p.add_argument("--since",type=int,default=0)
        if cmd=='reference':
            p.add_argument('kind',choices=['document','card','archive'])
            p.add_argument('key')
            p.add_argument('--version',type=positive)
        if cmd in ('status','verify'):p.add_argument('--live',action='store_true')
        if cmd in ('read','history'):p.add_argument('key')
        if cmd=='read':
            p.add_argument('--version',type=positive)
            p.add_argument('--raw',action='store_true')
            p.add_argument('--start',type=positive,default=1)
            p.add_argument('--end',type=positive)
        if cmd=='locate':p.add_argument('term')
        if cmd=='search':
            p.add_argument('term')
            p.add_argument("--reader",help="bind continuations to this reader and the current snapshot")
            p.add_argument("--continuation",help="resume one term with its next offset")
            p.add_argument('--also',action='append',default=[],metavar='TERM',
                           help='repeat search on the same verified snapshot, in order')
            matching = p.add_mutually_exclusive_group()
            matching.add_argument('--literal',action='store_true')
            matching.add_argument('--unordered',action='store_true')
            p.add_argument("--person")
            p.add_argument('--path')
            p.add_argument('--full',action='store_true')
            p.add_argument('--brief',action='store_true',help='deduplicated JSON excerpts with per-term continuation')
            p.add_argument('--locators',action='store_true',help='omit excerpts from --brief results, retain exact line locators')
            p.add_argument('--reply-bytes',type=positive,help='brief JSON envelope size, default 4096')
        if cmd=='context':
            p.add_argument('branch')
            p.add_argument('--no-handoff',action='store_true')
        if cmd=='cards':p.add_argument('branch',nargs='?')
        if cmd=='delta':
            p.add_argument('since',type=int)
            p.add_argument("--json",action="store_true",help="version metadata with a revision-bound continuation")
            p.add_argument("--revision",type=int)
            p.add_argument("--continuation")
        if cmd in ('search','history','delta','cards','locate'):
            p.add_argument('--limit',type=int,default=8)
            p.add_argument('--offset',type=int,default=0)
    a=parser.parse_args()
    budget = getattr(a, "max_bytes", None)
    if a.cmd == "search":
        try:
            search_options(a)
        except ValueError as exc:
            parser.error(str(exc))
        if a.brief and (not a.json or budget is not None or a.full):
            parser.error("--brief requires --json without --full or --max-bytes")
    if budget is not None and budget < 256:
        parser.error("--max-bytes requires at least 256")
    if budget is not None and a.cmd == "search" and not a.json:
        parser.error("bounded search requires --json")
    if getattr(a,"cursor",None) is not None and budget is None:
        parser.error("--cursor requires --max-bytes")
    if not HOME.exists(): raise ValueError('missing primary store')
    private(HOME)
    if a.cmd=="scratch":
        from types import SimpleNamespace
        return app.load("scratch",ROOT).run(a,SimpleNamespace(**globals()),app,recheck)
    if a.cmd in ('backup','verify'):private(ARCH)
    write = a.cmd == "record" or (a.cmd == "import" and not a.preview)
    write = write or a.cmd == "finish" or (a.cmd == "dispatch" and a.reserve is not None)
    with closing(connect(DB,write)) as db:
        if a.cmd=="delta":
            if a.json:
                return delta_page(db,a,recheck)
            if a.revision is not None or a.continuation is not None:
                parser.error("--revision and --continuation require --json")
        if a.cmd in ("dispatch","finish","assignment"):
            from types import SimpleNamespace
            api = runpy.run_path(str(Path(__file__).with_name("dispatch.py")))
            return api["run"](db,a,SimpleNamespace(**globals(),catalog_app=app),recheck)
        if a.cmd=="search-session":
            return search_session(db, recheck, sys.stdin, max_scratch_mib=a.max_scratch_mib, ready=a.ready, brief=a.brief)
        if budget is not None:
            with contextlib.redirect_stdout(io.StringIO()) as pending:
                if a.cmd in ("context","search"):
                    output(db,a)
                else:
                    projection(db,a)
            text = pending.getvalue()
            partial = getattr(a,"no_handoff",False)
            if a.cmd == "search":
                result = json.loads(text)
                partial = any(p["next_offset"] is not None for p in result.get("pages",[result]))
            data = context_page(text,revision(db),budget,a.cursor,partial)
            sys.stdout.buffer.write(data)
            return
        if a.cmd=='drift' or (a.cmd in ('status','verify') and a.live):
            return report_live(db,scan,a)
        if a.cmd in ("claim","impact","person","person-backfill","summary","check-search"):
            return projection(db,a)
        if a.cmd=='reference':return reference(db,a)
        if a.cmd=='import':
            options = dict(preview=a.preview, confirm_loss=a.confirm_loss)
            if a.manifest:
                if a.base is not None:parser.error("--manifest includes its own base")
                committed = import_manifest(db,a.author,*a.manifest,**options)
            else:
                if a.base is None:parser.error("--file requires --base")
                committed = ingest(db,a.author,a.base,a.file,**options)
            if committed is not None and app is not None:
                from types import SimpleNamespace
                report = dict(written=True,revision=committed)
                if not app.load("project_flow",ROOT).after_write(SimpleNamespace(**globals()),app,recheck,report):
                    print(f"STOP: written=true revision={committed} index_verified=false next_action=check_index",
                          file=sys.stderr)
                    return 2
        elif a.cmd=="record":
            if bool(a.jsonl) != (a.revision is not None):
                parser.error("--jsonl and --revision must be used together")
            if a.jsonl:
                record_batch(db, a.author, a.revision, *a.jsonl)
            else:
                record(db,a.author,json.load(sys.stdin,object_pairs_hook=unique_object))
        elif a.cmd=='verify':verify(db,a.live)
        elif a.cmd=='backup':backup(db)
        else:output(db,a)
if __name__=='__main__':
    try:main()
    except (ValueError,sqlite3.Error,OSError,zipfile.BadZipFile) as e:
        sys.exit('STOP: '+str(e))
