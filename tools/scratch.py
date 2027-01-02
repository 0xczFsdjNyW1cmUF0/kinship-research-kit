"""Private work outside every case. Never infer ownership from a filename."""
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat


MARKER = ".krk-scratch-"
HASH = r"[0-9a-f]{64}"
PACKETS = re.compile(re.escape(MARKER)+r"([0-9a-f]{32})-packets-"+HASH)
COPY = re.compile(r"copy-[0-9a-f]{32}-("+HASH+")-("+HASH+")")
PAYLOAD = "document.tmp"


def options(parser):
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--cleanup",metavar="SHA256",help="remove an approved empty directory")
    actions.add_argument("--stage-copy",nargs=2,metavar=("KEY","SHA256"),
                         help="stage one reviewed case document in an empty scratch directory")
    actions.add_argument("--inspect",action="store_true",help="review space, snapshot hashes and disposal")
    actions.add_argument("--discard",metavar="SHA256",help="approve the exact reviewed copy disposal")
    parser.add_argument("--review-media",action="store_true",help="inspect candidate file hashes before disposal")
    parser.add_argument("--reader",help="bind a new private directory to one reader label")
    parser.add_argument("--receipt",metavar="SHA256",help="directory or staged copy receipt")
    parser.add_argument("--snapshot-sha256",action="append",default=[],metavar="SHA256",
                        help="independently retained snapshot digest for --inspect, repeatable")


class Refused(ValueError):
    pass


def require(ok, code="scratch_changed"):
    if not ok:
        raise Refused(code)


@contextmanager
def pinned(path, expected, windows):
    """Keep the parent pinned while checking or changing one direct child."""
    if windows:
        with windows["locked_directory"](path) as current:
            require(os.path.samestat(expected,current))
            yield path
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        def check():
            info = os.fstat(fd)
            require(os.path.samestat(expected,info) and os.path.samestat(info,path.lstat())
                    and info.st_uid==os.getuid() and not info.st_mode & 0o077)
        check()
        yield fd
        check()
    finally:
        os.close(fd)


def child(parent, name):
    if isinstance(parent,Path):
        return (parent/name).lstat()
    return os.stat(name,dir_fd=parent,follow_symlinks=False)


def coordinator_marker(r, workspace, path, info, nonce):
    # A receipt is still mandatory for inspection, staging and disposal.
    # This additional scope lets packet delivery distinguish a fresh
    # coordinator directory from a reader, another case or a moved copy.
    binding = ["scratch_packets_v1",workspace,str(path),info.st_dev,info.st_ino,nonce]
    return MARKER+nonce+"-packets-"+r.sha(json.dumps(binding).encode())


def outside_cases(path, r, *, for_packets=False):
    """Reject partial cases and scratch ancestors. Only packets can use a coordinator."""
    scope = None
    if for_packets:
        require(not path.name.casefold().startswith(MARKER),"destination_inside_scratch")
    windows = r.boundary["windows"]
    markers = r.case_format["PROTECTED_MARKERS"] | r.case_format["TABLES"].keys() | {
        "search-register.csv","case-intake.yaml",".krk-migration.json"}

    def open_directory(stack, parent, part, folder, info):
        require(stat.S_ISDIR(info.st_mode),"scratch_inside_case")
        if windows:
            windows["reject_reparse"](info)
            return folder
        fd = os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
        stack.callback(os.close,fd)
        require(os.path.samestat(info,os.fstat(fd)))
        return fd

    def names(handle, folder, info):
        nonlocal scope
        # Check names once in our directories. HOME, TEMP and their ancestors
        # can all contain scratch or mixed-case signs of another case.
        if folder!=Path(path.anchor) and (windows or info.st_uid==os.getuid()):
            with os.scandir(handle) as entries:
                for entry in entries:
                    name = entry.name
                    folded = name.casefold()
                    if folded in markers or folded=="registers":
                        yield name
                    if folder==path or not folded.startswith(MARKER):
                        continue
                    match = PACKETS.fullmatch(name)
                    require(for_packets and folder==path.parent and scope is None and match
                            and name==coordinator_marker(r,r.workspace_id(),folder,info,match[1]),
                            "destination_inside_scratch")
                    seal = child(handle,name)
                    require(stat.S_ISDIR(seal.st_mode) and seal.st_dev==info.st_dev)
                    with pinned(folder/name,seal,windows) as marker:
                        require(not os.listdir(marker) and stamp(child(handle,name))==stamp(seal))
                    scope = (name,stamp(seal))
            return
        # Do not enumerate unrelated names at the root or in shared directories.
        for key in (*markers,"registers"):
            try:
                child(handle,key)
            except FileNotFoundError:
                continue
            yield key

    with ExitStack() as stack:
        if windows:
            stack.enter_context(windows["locked_directory"](path.parent))
            if os.path.lexists(path):
                stack.enter_context(windows["locked_directory"](path))
        parent = Path(path.anchor) if windows else None
        for folder in reversed((path,*path.parents)):
            part = folder.name or folder.anchor
            try:
                info = child(parent,part)
            except FileNotFoundError:
                if folder==path:
                    return scope
                raise
            current = open_directory(stack,parent,part,folder,info)
            for name in names(current,folder,info):
                require(name.casefold()=="registers","scratch_inside_case")
                sub = child(current,name)
                require(sub.st_dev==info.st_dev,"scratch_inside_case")
                with ExitStack() as nested:
                    registers = open_directory(nested,current,name,folder/name,sub)
                    if windows:
                        nested.enter_context(windows["locked_directory"](folder/name))
                    require(not any(k.casefold() in markers for k in names(registers,folder/name,sub)),
                            "scratch_inside_case")
                    require(os.path.samestat(sub,child(current,name)))
            require(os.path.samestat(info,child(parent,part)))
            parent = current
    return scope


def create(parent, name):
    if isinstance(parent,Path):
        (parent/name).mkdir(mode=0o700)
    else:
        os.mkdir(name,mode=0o700,dir_fd=parent)
    return child(parent,name)


def remove_empty(parent, name, expected):
    require(os.path.samestat(expected,child(parent,name)))
    if isinstance(parent,Path):
        (parent/name).rmdir()
    else:
        os.rmdir(name,dir_fd=parent)


def inventory(path, folder, names, device, windows, observed=None):
    """Count regular files without reading their content or traversing a link."""
    files = size = 0
    for name in names:
        info = child(folder,name)
        if windows:
            windows["reject_reparse"](info)
        require(info.st_dev==device,"unsafe_scratch_entry")
        if observed is not None:
            observed[path/name] = stamp(info)
        if stat.S_ISDIR(info.st_mode):
            with pinned(path/name,info,windows) as sub:
                children = set(os.listdir(sub))
                count, total = inventory(path/name,sub,children,device,windows,observed)
                require(children==set(os.listdir(sub)))
            files += count
            size += total
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_nlink==1,"unsafe_scratch_entry")
            files += 1
            size += info.st_size
    return files, size


def stamp(info):
    return (info.st_dev,info.st_ino,info.st_mode,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


@contextmanager
def checked_file(r, parent, name, expected):
    """Keep the exact single-link file open for the duration of a byte check."""
    windows = r.boundary["windows"]
    if windows:
        stream = windows["locked_file"](parent/name)
    else:
        r.boundary["restricted"](expected)
        stream = os.fdopen(os.open(name,os.O_NOFOLLOW|os.O_RDONLY|os.O_NONBLOCK,dir_fd=parent),"rb")
    with stream as src:
        opened = os.fstat(src.fileno())
        if windows:
            identity = windows["input_identity"]
            require(expected.st_nlink==1 and identity(opened)==identity(expected))
            require(stamp(child(parent,name))==stamp(expected))
        else:
            require(stamp(opened)==stamp(expected))
        yield src
        current = child(parent,name)
        require(stamp(current)==stamp(expected) and current.st_nlink==1)
        if windows:
            after = os.fstat(src.fileno())
            require(stamp(after)==stamp(opened) and identity(after)==identity(current)==identity(expected))


def snapshots(r, pins):
    """Compare standalone archive bytes. Never open SQLite or propose snapshot deletion."""
    require(all(re.fullmatch(HASH,h) for h in pins),"invalid_snapshot_digest")
    trusted = set(pins)
    archive = r.ARCH.lstat()
    require(archive.st_dev==r.ROOT.lstat().st_dev)
    groups, seen = {}, {}
    with pinned(r.ARCH,archive,r.boundary["windows"]) as folder:
        names = set(os.listdir(folder))
        folded = {name.casefold() for name in names}
        for key in sorted(names):
            if not (key.startswith("snapshot-") and key.endswith(".sqlite")):
                continue
            require(not any(key.casefold()+s in folded for s in ("-wal","-shm","-journal")),
                    "standalone_snapshots_required")
            info = child(folder,key)
            require(info.st_dev==archive.st_dev)
            with checked_file(r,folder,key,info) as stream:
                require(stream.read(16)==b"SQLite format 3\x00","invalid_snapshot_header")
                stream.seek(0)
                digest = hashlib.file_digest(stream,"sha256").hexdigest()
            seen[key] = stamp(info)
            group = groups.setdefault(digest,dict(sha256=digest,bytes_each=info.st_size,
                                                  copies=0,verified=digest in trusted))
            group["copies"] += 1
        require(names==set(os.listdir(folder)) and stamp(archive)==stamp(r.ARCH.lstat())
                and all(stamp(child(folder,k))==s for k,s in seen.items()),"snapshot_inventory_changed")
    duplicates = [g for g in groups.values() if g["copies"]>1]
    verified = [g for g in duplicates if g["verified"]]
    return dict(files=len(seen),bytes=sum(g["copies"]*g["bytes_each"] for g in groups.values()),
                measurement="logical_bytes",
                verification="sha256_against_supplied_pins",deletion_allowed=False,
                unmatched_pins=len(trusted-groups.keys()),duplicate_groups=duplicates,
                unverified_duplicate_groups=len(duplicates)-len(verified),verified_duplicate_groups=len(verified),
                verified_duplicate_bytes=sum((g["copies"]-1)*g["bytes_each"] for g in verified))


def source(r, app, key_hash):
    """Only a live, scoped document is eligible. A ledger, archive or tree never is."""
    keys = app.load("intake",r.ROOT).scope(r,app)["documents"]
    matches = [k for k in keys if r.sha(k.encode())==key_hash]
    require(len(matches)==1,"document_outside_scope")
    key = matches[0]
    path = Path(key)
    allowed = app.load("dispatch",r.ROOT).MEDIA | {".md",".markdown",".txt",".csv",".tsv",".json",
                                                   ".jsonl",".xml",".rtf",".log",".yaml",".yml"}
    require(path.suffix.casefold() in allowed and not any(
        re.search(r"(^|[._-])(backups?|snapshots?|bak|ged|gedcom|sqlite|zip|gz)([._-]|$)",p,re.I)
        for p in path.parts),"protected_document")
    info = (r.ROOT/key).lstat()
    r.boundary["restricted"](info)
    require(info.st_size and not info.st_mode & 0o111,"unsafe_document")
    return key,info


def checked_source(r, key, info, digest):
    raw = r.read(key,exact=True,limit=info.st_size)
    require(stamp((r.ROOT/key).lstat())==stamp(info) and r.sha(raw)==digest,"source_changed")
    require(not raw.startswith((b"SQLite format 3\x00",b"PK\x03\x04",b"\x1f\x8b",b"\x7fELF",b"#!",b"MZ"))
            and not raw.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"0 HEAD"),"protected_document")
    return raw


def write_copy(r, app, job, directory, source_path, info, data):
    """Use the migration adapter's checked clone interface when available."""
    move = app.load("onboard_move",r.ROOT)
    api = move.clone_api()
    if api and len(data)>=32768 and info.st_dev==directory.st_dev:
        import ctypes
        import errno
        clone, attributes = api
        with os.fdopen(os.open(source_path,os.O_RDONLY|os.O_NOFOLLOW_ANY|os.O_NONBLOCK),"rb") as stream:
            require(stamp(os.fstat(stream.fileno()))==stamp(info))
            if move.cloneable(stream,attributes):
                if clone(stream.fileno(),job,os.fsencode(PAYLOAD),2)==0:
                    with checked_file(r,job,PAYLOAD,child(job,PAYLOAD)) as output:
                        require(move.cloneable(output,attributes))
                        os.fsync(output.fileno())
                        created = os.fstat(output.fileno())
                    return "clone",created
                require(ctypes.get_errno() in (errno.EXDEV,errno.ENOTSUP,errno.ENOSYS),"clone_failed")
    flags = os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW
    with os.fdopen(os.open(PAYLOAD,flags,0o600,dir_fd=job),"wb") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
        created = os.fstat(output.fileno())
        require(os.path.samestat(created,child(job,PAYLOAD)))
    return "copy",created


def copy_receipt(r, directory_pin, name, directory, original, staged):
    """Return a receipt at creation only. An inventory cannot register existing files."""
    return r.sha(json.dumps(["scratch_copy_v1",directory_pin,name,stamp(directory),
                             stamp(original),stamp(staged)]).encode())


def check_copy(r, job, expected, digest):
    require(os.listdir(job)==[PAYLOAD] and stamp(child(job,PAYLOAD))==stamp(expected))
    with checked_file(r,job,PAYLOAD,expected) as stream:
        require(hashlib.file_digest(stream,"sha256").hexdigest()==digest,"copy_changed")


def stage(a, r, app, path, folder, marker, directory_pin, guard):
    supplied, digest = a.stage_copy
    require(a.receipt==directory_pin and re.fullmatch(HASH,digest),"invalid_stage_receipt")
    require(set(os.listdir(folder))=={marker},"dedicated_empty_scratch_required")
    key_hash = r.sha(supplied.encode())
    key, info = source(r,app,key_hash)
    require(key==supplied)
    require(shutil.disk_usage(path).free>=5*1024**3+info.st_size,"disk_reserve")
    raw = checked_source(r,key,info,digest)
    guard()
    name = "copy-"+secrets.token_hex(16)+"-"+key_hash+"-"+digest
    directory = create(folder,name)
    with pinned(path/name,directory,None) as job:
        require(not os.listdir(job))
        method, staged = write_copy(r,app,job,directory,r.ROOT/key,info,raw)
        del raw
        require(not os.path.samestat(info,staged) and staged.st_dev==directory.st_dev)
        check_copy(r,job,staged,digest)
        guard()
        require(set(os.listdir(folder))=={marker,name} and stamp(source(r,app,key_hash)[1])==stamp(info))
        checked_source(r,key,info,digest)
        current = child(folder,name)
        require(os.path.samestat(current,directory) and stamp(child(job,PAYLOAD))==stamp(staged))
        receipt = copy_receipt(r,directory_pin,name,current,info,staged)
    return dict(state="staged",copy=name+"/"+PAYLOAD,method=method,bytes=info.st_size,sha256=digest,
                copy_receipt_sha256=receipt,independent_backup=False),0


def review_copy(a, r, app, path, folder, marker, directory_pin, guard):
    """Reconstruct only the single staged document the caller has pinned."""
    names = set(os.listdir(folder))
    require(len(names)==2 and marker in names,"dedicated_scratch_required")
    name, = names-{marker}
    match = COPY.fullmatch(name)
    require(match,"unregistered_copy")
    key_hash,digest = match.groups()
    root = os.fstat(folder)
    directory = child(folder,name)
    require(directory.st_dev==root.st_dev and stat.S_ISDIR(directory.st_mode))
    key, info = source(r,app,key_hash)
    with pinned(path/name,directory,None) as job:
        staged = child(job,PAYLOAD)
        require(staged.st_dev==directory.st_dev and not os.path.samestat(info,staged))
        require(copy_receipt(r,directory_pin,name,directory,info,staged)==a.receipt,
                "copy_receipt_mismatch")
        plan = r.sha(json.dumps(["discard_staged_copy_v1",a.receipt,stamp(root)]).encode())
        if not a.inspect:
            require(a.discard==plan,"unapproved_copy_disposal")
        guard()
        checked_source(r,key,info,digest)
        check_copy(r,job,staged,digest)
        outside_cases(path,r)
        require(stamp(child(folder,name))==stamp(directory) and stamp(os.fstat(folder))==stamp(root))
        if a.inspect:
            return dict(state="inspected",files=1,bytes=info.st_size,sha256=digest,discard_sha256=plan,
                        action="discard_one_unchanged_copy",independent_backup=False),0

    # Atomically take this one private directory out of service without replacing
    # anything. A racing writer cannot redirect an unlink through the published
    # name. Leave a failed handoff in place for manual inspection, never recurse.
    held = ".krk-review-"+secrets.token_hex(16)
    r.case_format["publish"](path/name,path/held,parent=root,expected=directory)
    try:
        with pinned(path/held,directory,None) as job:
            guard()
            require(stamp(source(r,app,key_hash)[1])==stamp(info))
            checked_source(r,key,info,digest)
            check_copy(r,job,staged,digest)
            outside_cases(path,r)
            require(set(os.listdir(folder))=={marker,held} and os.listdir(job)==[PAYLOAD]
                    and os.path.samestat(directory,child(folder,held))
                    and stamp((r.ROOT/key).lstat())==stamp(info)
                    and stamp(child(job,PAYLOAD))==stamp(staged))
            os.unlink(PAYLOAD,dir_fd=job)
        remove_empty(folder,held,directory)
    except (OSError,ValueError):
        raise Refused("inspect_interrupted_copy_disposal") from None
    return dict(state="discarded",files=1,bytes=staged.st_size,measurement="logical_bytes",
                physical_bytes_freed=None),0


def media_review(path,observed,r,app,*,catalog=None):
    """Match reviewed bytes only. No path, filename or extension can authorize disposal."""
    load=app.load("intake",r.ROOT).catalog
    live=load(r,app) if catalog is None else catalog
    known=set(live["documents"].values())|set(live["trees"].values())
    extensions=app.load("dispatch",r.ROOT).MEDIA | {".ged",".txt",".md",".csv",".tsv",".docx",
        ".odt",".rtf",".xml",".json",".jsonl",".log",".zip",".xlsx",".djvu",".heic",".html"}
    items=[]
    for name,pin in sorted(observed.items()):
        if not stat.S_ISREG(pin[2]) or name.suffix.casefold() not in extensions:
            continue
        rel=name.relative_to(path)
        # Reopen each component without following a symlink.
        with ExitStack() as stack:
            folder=path
            handle=stack.enter_context(pinned(path,path.lstat(),r.boundary["windows"]))
            for part in rel.parts[:-1]:
                folder=folder/part
                info=child(handle,part)
                require(stamp(info)==observed[folder])
                handle=stack.enter_context(pinned(folder,info,r.boundary["windows"]))
            info=child(handle,rel.name)
            require(stamp(info)==pin)
            with checked_file(r,handle,rel.name,info) as stream:
                digest=hashlib.file_digest(stream,"sha256").hexdigest()
        items.append(dict(relative_path=rel.as_posix(),sha256=digest,bytes=info.st_size,
                          status="matching_bytes" if digest in known else "unregistered"))
    if catalog is None:
        require(live==load(r,app),"catalog_changed")
    matching=sum(row["status"]=="matching_bytes" for row in items)
    entries=[(key.relative_to(path).as_posix(),pin) for key,pin in sorted(observed.items())]
    return dict(items=items,matching_bytes=matching,unregistered=len(items)-matching,
                deletion_allowed=False,backed_up=False,
                inventory_sha256=r.sha(json.dumps([entries,items],sort_keys=True).encode()))


def operate(a, r, app, recheck, *, directory_only=False, catalog=None):
    inspect = getattr(a,"inspect",False)
    copying = getattr(a,"stage_copy",None) is not None
    discarding = getattr(a,"discard",None) is not None
    managed = inspect or copying or discarding
    media=getattr(a,"review_media",False)
    require(not media or inspect,"media_review_requires_inspection")
    receipt = getattr(a,"receipt",None)
    require(not getattr(a,"snapshot_sha256",None) or inspect,"snapshot_pins_require_inspection")
    require((managed and re.fullmatch(HASH,receipt or "")) or (not managed and receipt is None),
            "check_scratch_receipt")
    windows = r.boundary["windows"]
    external = app.load("materials",r.ROOT).external
    protected = app.load("skill_changes",r.ROOT).protected_output

    def destination():
        path = external(a.path,r,app)
        require(path.name and not path.name.startswith(".") and not protected(path,app),
                "use_separate_scratch_path")
        outside_cases(path,r)
        return path, path.parent.lstat()

    path, parent = destination()
    creating = a.cleanup is None and not managed
    if creating:
        require(not os.path.lexists(path),"new_scratch_required")
        require(shutil.disk_usage(path.parent).free>3*1024**3,"disk_reserve")
    reader = getattr(a,"reader",None)
    require(reader is None or re.fullmatch(r"[\w.-]{1,64}",reader),"invalid_reader")
    binding = "" if reader is None else "-"+r.sha(reader.encode())
    workspace = r.workspace_id()

    def guard():
        recheck()
        current, info = destination()
        require(current==path and os.path.samestat(parent,info) and r.workspace_id()==workspace)

    def identity(info):
        return [info.st_dev,info.st_ino]

    with pinned(path.parent,parent,windows) as base:
        guard()
        target = create(base,path.name) if creating else child(base,path.name)
        require(target.st_dev==parent.st_dev and stat.S_ISDIR(target.st_mode))
        with pinned(path,target,windows) as folder:
            if not windows:
                # Serialize cooperating writers without polling or a stale lock file.
                import fcntl
                try:
                    fcntl.flock(folder,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:
                    raise Refused("scratch_busy") from None
            if creating:
                require(not os.listdir(folder))
                nonce = secrets.token_hex(16)
                name = (coordinator_marker(r,workspace,path,target,nonce) if reader is None
                        else MARKER+nonce+binding)
                marker = create(folder,name)
            else:
                markers = [key for key in os.listdir(folder) if key.casefold().startswith(MARKER)]
                require(len(markers)==1,"scratch_marker_required")
                name = markers[0]
                match = PACKETS.fullmatch(name)
                if match:
                    require(reader is None and name==coordinator_marker(r,workspace,path,target,match[1]),
                            "scratch_reader_mismatch")
                else:
                    # Keep pre-existing unbound receipts valid for their original operations.
                    require(re.fullmatch(re.escape(MARKER)+"[0-9a-f]{32}"+binding,name),
                            "scratch_reader_mismatch")
                marker = child(folder,name)
            require(marker.st_dev==target.st_dev and stat.S_ISDIR(marker.st_mode))
            with pinned(path/name,marker,windows) as seal:
                require(not os.listdir(seal),"scratch_marker_changed")
                plan = ["remove_empty_scratch_v1",workspace,str(path),identity(parent),
                        identity(target),name,identity(marker),marker.st_ctime_ns,marker.st_mtime_ns]
                digest = r.sha(json.dumps(plan).encode())
                names = set(os.listdir(folder))
                require(name in names)
                if creating:
                    guard()
                    require(names=={name} and set(os.listdir(folder))==names)
                    return dict(state="created",cleanup_sha256=digest,backed_up=False),0
                if managed:
                    def check_scratch():
                        guard()
                        require(os.path.samestat(target,child(base,path.name))
                                and stamp(child(folder,name))==stamp(marker) and not os.listdir(seal))
                    if inspect and receipt==digest:
                        before, after = {}, {}
                        files, size = inventory(path,folder,names-{name},target.st_dev,windows,before)
                        report = None if directory_only else snapshots(r,a.snapshot_sha256)
                        extra={"media":media_review(path,before,r,app,catalog=catalog)} if media else {}
                        check_scratch()
                        inventory(path,folder,names-{name},target.st_dev,windows,after)
                        require(set(os.listdir(folder))==names and before==after)
                        return dict(state="inspected",files=files,bytes=size,discard_sha256=None,
                                    measurement="logical_bytes",snapshots=report,independent_backup=False,**extra),0
                    require(not directory_only and not media,"check_scratch_receipt")
                    require(not windows,"scratch_copy_platform_unavailable")
                    if copying:
                        return stage(a,r,app,path,folder,name,digest,check_scratch)
                    report = snapshots(r,a.snapshot_sha256) if inspect else None
                    result,code = review_copy(a,r,app,path,folder,name,digest,check_scratch)
                    if inspect:
                        result["snapshots"] = report
                        result["measurement"] = "logical_bytes"
                    return result,code
                require(a.cleanup==digest,"unapproved_scratch_cleanup")
                if names!={name}:
                    files, size = inventory(path,folder,names-{name},target.st_dev,windows)
                    guard()
                    require(set(os.listdir(folder))==names)
                    return dict(state="not_empty",files=files,bytes=size,
                                next_action="review_and_preserve_remaining_entries"),2
                guard()
                require(set(os.listdir(folder))=={name} and not os.listdir(seal))
            # Empty-directory cleanup never unlinks a file, even after a late write.
            remove_empty(folder,name,marker)
        remove_empty(base,path.name,target)
    return dict(state="removed"),0


def run(a, r, app, recheck):
    try:
        result, code = operate(a,r,app,recheck)
    except (OSError,ValueError,RecursionError) as exc:
        error = str(exc) if isinstance(exc,Refused) else getattr(exc,"code","check_private_scratch_path")
        result, code = dict(state="refused",error=error,next_action="review_workspace_and_scratch"),1
    print(json.dumps(dict(schema=1,network_authorized=False,**result),sort_keys=True))
    return code
