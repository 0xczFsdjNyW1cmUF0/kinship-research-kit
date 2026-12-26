"""Private, workspace-bound snapshots of place discovery. No source or tree writes."""
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile


CHUNK = 2*1024**2
MANIFEST = 16*1024**2
RESERVE = 5*1024**3
COUNTS = ("revision","total","documents","stored_only","references","topics","stats","gaps",
          "include_documents","include_history","include_tree","read_pdf")
FIELDS = {
    "topics":{"civil","rename","parish","registry","settlement","recorded_place"},
    "stats":{"unread_total","references","documents_checked","identical_inputs","pdf_pages","cached_ocr"},
    "gaps":{"long_lines","unsafe_lines","unread_print","human_reading","encoding","unsafe","limit",
            "unsupported","no_safe_fields","unread_text","partial_text","unverified_locator",
            "redacted_names","not_private","oversize"},
}


def require(ok):
    if not ok:
        raise ValueError("check private discovery report, workspace and revision")


def encoded(obj):
    return (json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False)+"\n").encode()


def folder(name,r,app,*,new=False):
    target = app.load("materials",r.ROOT).external(name,r,app,new=new)
    require(not target.name.startswith(".") and not app.load("skill_changes",r.ROOT).protected_output(target,app))
    if not new:
        app.check_folder(target)
        r.boundary["location"](target)
    return target


def part(index):
    return f"leads-{index:06d}.jsonl"


def file_state(folder):
    """Detect replacement, new files or drift between the read-back and the last guard."""
    snapshot = {}
    for path in folder.iterdir():
        s = path.lstat()
        require(stat.S_ISREG(s.st_mode) and s.st_nlink==1)
        snapshot[path.name] = (s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns,s.st_mtime_ns,s.st_mode)
    return snapshot


def validate(info):
    """Only allow known counter names and scalar types to pass into a brief response."""
    def integer(n):
        return type(n) is int and 0<=n<2**63
    require(isinstance(info,dict) and set(info)=={"format","workspace","archive","policy","selection","summary","parts"})
    require(info["format"]=="place-leads-v1" and isinstance(info["parts"],list))
    for digest in (info["workspace"],info["archive"],info["policy"],*info["parts"]):
        require(isinstance(digest,str) and re.fullmatch(r"[a-f0-9]{64}",digest))
    summary = info["summary"]
    require(isinstance(summary,dict) and set(summary)==set(COUNTS))
    require(all(integer(summary[k]) for k in COUNTS[:5]) and all(type(summary[k]) is bool for k in COUNTS[-4:]))
    for key,allowed in FIELDS.items():
        counts = summary[key]
        require(isinstance(counts,dict) and counts.keys()<=allowed and all(integer(v) for v in counts.values()))
    require(summary["references"]==summary["stats"].get("references",0))
    selection = info["selection"]
    require(isinstance(selection,dict) and set(selection)=={"name","year","also","tree"})
    require(selection["name"] is None or isinstance(selection["name"],str))
    require(selection["year"] is None or integer(selection["year"]))
    require(isinstance(selection["also"],list) and len(selection["also"])<=99
            and all(isinstance(s,str) for s in selection["also"]))
    tree = selection["tree"]
    require((tree is None and not summary["include_tree"]) or
            (summary["include_tree"] and isinstance(tree,list) and len(tree)==2 and all(isinstance(s,str) for s in tree)))


def contents(folder,pin,r,app):
    """Verify every part, including parts outside the requested page. Never follow a supplied path."""
    app.check_folder(folder)
    names = {p.name for p in folder.iterdir()}
    data = r.boundary["read_private"](folder/"manifest.json",limit=MANIFEST)
    require(r.sha(data)==pin)
    try:
        info = json.loads(data,object_pairs_hook=r.unique_object)
    except RecursionError as error:
        raise ValueError("invalid discovery report") from error
    validate(info)
    hashes = info["parts"]
    require(names=={"manifest.json",*(part(i) for i in range(len(hashes)))})
    return info


def parts(folder,info,r):
    for i,digest in enumerate(info["parts"]):
        raw = r.boundary["read_private"](folder/part(i),limit=CHUNK)
        require(r.sha(raw)==digest)
        yield raw


def staging(name,r,app):
    """Rename this private directory on success. Never recursively remove a failed or replaced path."""
    target = folder(name,r,app,new=True)
    parent = target.parent.lstat()
    require(shutil.disk_usage(target.parent).free>=RESERVE)
    stage = Path(tempfile.mkdtemp(dir=target.parent,prefix=".place-review-"))
    output = Output(r,app,target,stage,parent)
    output.check()
    return output


class Output:
    """Bound the write buffer independently of the size and repetition of the archive."""
    def __init__(self,r,app,target,stage,parent):
        self.r,self.app,self.target,self.stage = r,app,target,stage
        self.parent,self.identity = parent,stage.lstat()
        self.pending,self.hashes = bytearray(),[]

    def check(self):
        require(folder(self.target,self.r,self.app,new=True)==self.target)
        require(os.path.samestat(self.parent,self.target.parent.lstat()))
        require(os.path.samestat(self.identity,self.stage.lstat()))
        self.r.boundary["location"](self.stage)
        self.app.check_folder(self.stage.parent)
        self.app.check_folder(self.stage)

    def save(self,name,raw):
        self.check()
        require(shutil.disk_usage(self.stage).free>=RESERVE+len(raw))
        windows = self.r.boundary["windows"]
        if windows:
            with windows["locked_directory"](self.stage) as state:
                require(os.path.samestat(self.identity,state))
                self.app.write_new(self.stage/name,raw)
                windows["private"](self.stage/name)
        else:
            directory = os.open(self.stage,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:
                state = os.fstat(directory)
                require(os.path.samestat(self.identity,state) and state.st_uid==os.getuid()
                        and not state.st_mode & 0o077 and stat.S_ISDIR(state.st_mode))
                flags = os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW
                with os.fdopen(os.open(name,flags,0o600,dir_fd=directory),"wb") as stream:
                    self.r.boundary["restricted"](os.fstat(stream.fileno()))
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                    current = os.stat(name,dir_fd=directory,follow_symlinks=False)
                    self.r.boundary["restricted"](current)
                    require(os.path.samestat(current,os.fstat(stream.fileno())))
            finally:
                os.close(directory)
        return self.r.sha(raw)

    def flush(self):
        if self.pending:
            self.hashes.append(self.save(part(len(self.hashes)),self.pending))
            self.pending.clear()

    def emit(self,*record):
        raw = encoded(record)
        require(len(raw)<=CHUNK)
        if len(self.pending)+len(raw)>CHUNK:
            self.flush()
        self.pending.extend(raw)

    def finish(self,report,root,policy,a):
        self.check()
        self.flush()
        summary = {k:report[k] for k in COUNTS}
        selection = dict(name=a.name,also=a.also,year=a.year,tree=a.tree)
        data = encoded(dict(format="place-leads-v1",workspace=root,policy=policy,archive=self.r.ARCHIVE_SIGNATURE,
                            selection=selection,
                            summary=summary,parts=self.hashes))
        require(len(data)<=MANIFEST)
        self.pin = self.save("manifest.json",data)

        self.check()
        self.files = file_state(self.stage)
        info = contents(self.stage,self.pin,self.r,self.app)
        for _ in parts(self.stage,info,self.r):
            pass

    def publish(self,report):
        self.check()
        require(file_state(self.stage)==self.files)
        require(shutil.disk_usage(self.stage).free>=RESERVE)
        self.r.case_format["publish"](self.stage,self.target)
        report.update(report_written=True,report_sha256=self.pin,report_parts=len(self.hashes),
                      next_action="review_private_snapshot_and_check_originals")


def records(directory,info,r):
    for chunk in parts(directory,info,r):
        for line in chunk.split(b"\n"):
            if line:
                yield json.loads(line,object_pairs_hook=r.unique_object)


def complete_copies(directory,info,r,pending):
    """Only revisit selected offsets of copies. Memory stays bounded even for many repeats."""
    seen = Counter()
    for tag,n,*values in records(directory,info,r):
        if tag!="ref":
            continue
        doc,_,ref = values
        key = doc,n
        if key in pending:
            for origin,locations,slot in pending[key].pop(seen[key],()):
                locations[slot] = dict(origin,**ref)
            seen[key] += 1
    require(not any(pending.values()))


def page(directory,info,a,r,app):
    summary = info["summary"]
    start,end = a.offset,a.offset+a.limit
    offset = a.location_offset or 0
    stop = offset+app.load("place_discovery",r.ROOT).LOCATIONS
    fold = app.load("place_cards",r.ROOT).fold
    wanted = {fold(v) for v in a.contains}
    hits,unread = {},[]
    counts = defaultdict(Counter)
    pending = defaultdict(dict)
    samples = defaultdict(list)
    copies = Counter()
    leads = refs = skipped = matched = truncated = 0
    for tag,n,*values in records(directory,info,r):
        require(type(n) is int and n>=0)
        if tag=="hit":
            item, = values
            require(n==leads and isinstance(item,dict) and type(item["truncated"]) is bool
                    and isinstance(item["excerpt"],str) and len(item["excerpt"])<=360)
            leads += 1
            truncated += item["truncated"]
            if wanted:
                text = fold(item["excerpt"])
                if not any(term in text for term in wanted):
                    continue
            if not a.brief and start<=matched<end:
                hits[n] = dict(item,locations=[],locations_total=0)
                if wanted:
                    hits[n]["original_offset"] = n
            matched += 1
        elif tag=="ref":
            doc,origin,ref = values
            require(n<leads and (doc is None or type(doc) is int and doc>=0))
            refs += 1
            if doc is not None:
                copies[doc] += 1
            if n in hits:
                item = hits[n]
                if doc is not None:
                    counts[doc][n] += 1
                if offset<=item["locations_total"]<stop:
                    item["locations"].append(dict(origin,**ref))
                    if doc is not None and not offset:
                        samples[doc,n].append(ref)
                item["locations_total"] += 1
        elif tag=="copy":
            origin, = values
            require(copies[n]>0)
            refs += copies[n]
            for pos,count in counts.get(n,{}).items():
                item = hits[pos]
                base = item["locations_total"]
                locations = item["locations"]
                # Count the entire copy without expanding its off-page locators.
                for k in range(max(0,offset-base),min(count,stop-base)):
                    if offset:
                        pending[n,pos].setdefault(k,[]).append((origin,locations,len(locations)))
                        locations.append(None)
                    else:
                        locations.append(dict(origin,**samples[n,pos][k]))
                item["locations_total"] += count
        elif tag=="unread":
            item, = values
            require(n==skipped)
            skipped += 1
            if not a.brief and start<=n<end:
                unread.append(item)
        else:
            raise ValueError("unknown place report record")
    require(leads==summary["total"] and refs==summary["references"] and skipped==summary["stats"].get("unread_total",0))
    if pending:
        complete_copies(directory,info,r,pending)
    result = {k:summary[k] for k in COUNTS}
    selection = info["selection"]
    result.update(next_offset=end if not a.brief and matched>end else None,
                  next_unread_offset=end if not a.brief and skipped>end else None,
                  filtered=bool(selection["name"] or selection["year"]),name_filter=bool(selection["name"]),
                  year_filter=bool(selection["year"]),aliases=len(selection["also"]),
                  excerpt_filter=bool(wanted),matched_total=matched,truncated_excerpts=truncated)
    if not a.brief:
        for item in hits.values():
            item["next_location_offset"] = stop if item["locations_total"]>stop else None
        result.update(hits=list(hits.values()),unread=unread,
                      more_locations=any(item["next_location_offset"] for item in hits.values()))
    return result


def read(a,r,app,db,recheck):
    """A pinned derivative is never authorization to record a claim or bypass a live check."""
    name,pin = a.from_report
    directory = folder(name,r,app)
    identity = directory.lstat()
    files = file_state(directory)
    info = contents(directory,pin,r,app)
    rules = app.load("reconcile",r.ROOT)
    def guard():
        recheck()
        db.check_paths()
        r.checked_retired_paths(db)
        require(folder(name,r,app)==directory and os.path.samestat(identity,directory.lstat()))
        require(r.workspace_id()==info["workspace"] and r.ARCHIVE_SIGNATURE==info["archive"]
                and rules.context(r,app)==info["policy"]
                and r.revision(db)==info["summary"]["revision"])
    guard()
    try:
        result = page(directory,info,a,r,app)
    except (AttributeError,IndexError,RecursionError) as error:
        raise ValueError("invalid place report") from error
    guard()
    require(file_state(directory)==files)
    result.update(schema=1,ready=True,snapshot_only=True,live_verified=False,report_sha256=pin,
                  network_authorized=False,kinship_verified=False,written=False,
                  coverage_complete=False,automatic_claims=False,next_action="check_originals_before_recording")
    return result
