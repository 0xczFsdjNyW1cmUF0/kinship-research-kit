"""Private offline research workspace. Run with python3 -IB toolkit.py."""
import argparse
from contextlib import closing
import hashlib
import importlib.util
import json
import os
import pwd
from pathlib import Path
import runpy
import shutil
import secrets
import sqlite3
import stat
import sys
import zipfile


def offline(event, args):
    if event.startswith("socket."):
        raise PermissionError("network disabled")


sys.addaudithook(offline)
os.umask(0o077)
CODE = Path(__file__).resolve().parent
TOOLS = CODE / "tools"
boundary = runpy.run_path(str(TOOLS / "boundary.py"))
MARK = ".toolkit-v1"
GUARD = ".research-ui-guard"


def load(name, root):
    spec = importlib.util.spec_from_file_location(name, TOOLS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    module.WORKSPACE = root
    spec.loader.exec_module(module)
    return module


def checked_path(text):
    p = Path(text).absolute()
    for item in (p,*p.parents):
        if not item.exists():
            continue
        if item.samefile(CODE) or (item.name and item.name not in os.listdir(item.parent)):
            raise ValueError("use exact component names outside the software")
    if p != p.resolve() or p == CODE or CODE in p.parents:
        raise ValueError("use a separate, canonical location outside the software")
    return p


def check_folder(p):
    info = p.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("owner-only directory required")


def write_new(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def profile(path):
    """External data-only configuration. It cannot change security policy."""
    boundary["location"](path.parent)
    check_folder(path.parent)
    def unique(pairs):
        obj=dict(pairs)
        if len(pairs)!=len(obj):
            raise ValueError("duplicate profile field")
        return obj
    obj=json.loads(boundary["read_private"](path),object_pairs_hook=unique)
    if not isinstance(obj,dict) or set(obj) not in ({"workspace"},{"workspace","archived_paths_sha256"}):
        raise ValueError("unsupported profile settings")
    raw=obj["workspace"]
    if not isinstance(raw,str) or not Path(raw).is_absolute():
        raise ValueError("absolute workspace required")
    root=checked_path(raw)
    if root in path.parents or (root.exists() and any(parent.samefile(root) for parent in path.parents)):
        raise ValueError("keep profile outside workspace")
    digest=obj.get("archived_paths_sha256")
    if "archived_paths_sha256" in obj and (not isinstance(digest,str) or len(digest)!=64
                                         or set(digest)-set("0123456789abcdef")):
        raise ValueError("invalid archive pin")
    return root,digest


def fresh(root):
    boundary["location"](root)
    for parent in root.parents:
        if any((parent / item).exists() for item in (MARK, ".research-store")):
            raise ValueError("use a separate directory outside other repositories and workspaces")
    root.mkdir(mode=0o700)
    check_folder(root)


def templates(root, files):
    idx = load("local_index", root)
    (root / "registers").mkdir()
    for kind, key in idx.DOCS.items():
        if kind in idx.FIELDS and Path(key).name not in files:
            write_new(root / key, (",".join(idx.FIELDS[kind].split()) + "\n").encode())


def initialize(r, files=None):
    fresh(r.ROOT)
    files = files or {}
    templates(r.ROOT, files)
    for name, data in files.items():
        target = r.ROOT / ("registers" if name in r.case_format["TABLES"] else "") / name
        target.parent.mkdir(parents=True, exist_ok=True)
        write_new(target, data)
    write_new(r.ROOT / "WORKLOG.md", ("<!-- workspace " + secrets.token_hex(16) + " -->\n").encode())
    for name in ("CHECKPOINT-DETAILS.md", "RESEARCH-PLAN.md"):
        write_new(r.ROOT / name, b"")
    r.private(r.HOME)
    r.private(r.ARCH)
    r.init()


def restore(r, source, digest):
    # A snapshot is trusted only with a separately retained, owner-verified hash.
    if not r.re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("SHA-256 required")
    r._sqlite_guard["check_family"](source)
    if any(Path(str(source) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("expected a standalone snapshot")
    fresh(r.ROOT)
    r.private(r.HOME)
    r.private(r.ARCH)
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
        with r.DB.open("xb") as dst:
            shutil.copyfileobj(src, dst)
    if r.sha(r.DB.read_bytes()) != digest:
        raise ValueError("snapshot digest mismatch")
    with closing(r.connect(r.DB)) as db:
        r.schema_contract(db)
        with zipfile.ZipFile(r.ZIP, "x", zipfile.ZIP_DEFLATED) as z:
            for name, body in db.execute("select b.path,v.body from baseline b join versions v using(id)"):
                if not (r.eligible(name) or r.historical(name)):
                    raise ValueError('unsafe baseline path')
                z.writestr(name, body)
        r.verify(db)
        retired=r.validate_state(db)
        for key, body in db.execute("select c.path,v.body from current c join versions v using(id) where kind='markdown'"):
            if key in retired:
                continue
            if not r.eligible(key):
                raise ValueError("unsafe restore target")
            target = r.ROOT / key
            target.parent.mkdir(parents=True, exist_ok=True)
            write_new(target, body)
        r.verify(db, True)
    if retired:
        print("Database-only documents:",len(retired))
    print("Restored database and tracked Markdown and registers. Restore external materials separately.")


def manifest(r):
    with r.archive_reader() as z:
        items = sorted((name, r.sha(z.read(name))) for name in z.namelist())
    return hashlib.sha256(json.dumps(items).encode()).hexdigest().encode()


def pace(args):
    home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve(strict=True)
    if Path.home().resolve(strict=True)!=home:
        raise ValueError("use the OS account home for the shared journal")
    folder = home / GUARD
    if args == ["init"]:
        folder.mkdir(mode=0o700)
        write_new(folder / "state.json", b'{"mode":"STOP","events":[],"active":null,"blocked":false}')
        print("STOP")
        return
    check_folder(folder)
    sys.argv = ["pace", *args]
    runpy.run_path(str(TOOLS / "sector_pace.py"), init_globals={"WORKSPACE": home}, run_name="__main__")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    location=parser.add_mutually_exclusive_group()
    location.add_argument("--workspace", type=checked_path)
    location.add_argument("--profile", type=checked_path)
    parser.add_argument("command", choices=["case", "init", "restore", "store", "index", "pace", "gedcom", "preflight", "transfer", "disk", "library", "normalize-search"])
    parser.add_argument("args", nargs=argparse.REMAINDER)
    a = parser.parse_args()
    if a.command in ("pace","preflight") and (a.workspace or a.profile):
        parser.error("this command is independent of workspaces")
    if a.command == "pace":
        return pace(a.args)
    if a.command == "preflight":
        return load("preflight", CODE).check(a.args)
    if not (a.workspace or a.profile):
        parser.error("--workspace or --profile required")
    root,pin=profile(a.profile) if a.profile else (a.workspace,None)
    boundary["workspace"](root)
    r = load("research", root)
    if pin:
        if a.command=="init":
            parser.error("an archive pin requires a matching snapshot")
        r.ARCHIVE_SIGNATURE=pin
    if a.command == "case":
        if pin and a.args[:1] == ["import"]:
            parser.error("restore a pinned workspace before use")
        return r.case_format["run"](a.args, r, sys.modules[__name__])
    if a.command in ("init", "restore"):
        if shutil.disk_usage(root.parent).free <= 3 * 1024**3:
            raise ValueError("insufficient free disk")
        if a.command == "init" and not a.args:
            initialize(r)
        elif a.command == "restore" and len(a.args) == 2:
            restore(r, checked_path(a.args[0]), a.args[1])
        else:
            parser.error("init takes no arguments, restore takes SNAPSHOT SHA256")
        write_new(root / MARK, manifest(r))
        return
    check_folder(root)
    if r.read(MARK, exact=True) != manifest(r):
        raise ValueError("baseline changed")
    if a.command == "normalize-search":
        data = r.read("legacy-search.csv", exact=True)
        if a.args != [hashlib.sha256(data).hexdigest()]:
            raise ValueError("expected approved legacy-search.csv SHA256")
        result = boundary["normalize_search"](data)
        write_new(root / "normalized-search.csv", result)
        print("normalized-search.csv", hashlib.sha256(result).hexdigest())
        return
    if a.command == "disk":
        return load("disk",root).run(root,a.args)
    if a.command == "transfer":
        if len(a.args)!=2:
            parser.error("transfer DIRECTORY MANIFEST_SHA256")
        source=checked_path(a.args[0])
        boundary["location"](source)
        check_folder(source)
        report=load("transfer",root).verify(source,a.args[1])
        print(json.dumps(report,ensure_ascii=True))
        return int(report["result"]!="PASS")
    if a.command == "library":
        if len(a.args)==2:
            collection = "library"
        elif len(a.args)==4 and a.args[2]=="--collection":
            collection = a.args[3]
        else:
            parser.error("library ACTION RULES_JSON [--collection RELATIVE_DIRECTORY]")
        rel = Path(collection)
        if not rel.parts or rel.is_absolute() or str(rel)!=collection:
            raise ValueError("invalid collection path")
        folder = root
        for part in rel.parts:
            if (part.startswith(".") or part.casefold() in
                    {"originals","registers","gedcom-working","work-tmp","discard"}
                    or part not in os.listdir(folder)):
                raise ValueError("unsafe collection component")
            folder = folder / part
            check_folder(folder)
        boundary["location"](folder)
        rules=checked_path(a.args[1])
        boundary["location"](rules.parent)
        check_folder(rules.parent)
        cfg=json.loads(boundary["read_private"](rules),object_pairs_hook=r.unique_object)
        load("local_index",root).check_disk()
        return load("library",root).run(folder,a.args[0],cfg)
    if a.command == "gedcom":
        if len(a.args) != 1 or Path(a.args[0]).suffix.lower() != ".ged":
            parser.error("gedcom requires one relative .ged file")
        reader = load("local_index", root)
        # Explicit validation only. Keep working trees excluded from the catalog.
        if Path(a.args[0]).parent.name == "gedcom-working":
            reader.SKIP = reader.SKIP - {"gedcom-working"}
        data = reader.read(a.args[0])
        return load("validate_gedcom", root).validate(data)
    sys.argv = [a.command, *a.args]
    if a.command == "store":
        r.main()
    else:
        return load("local_index", root).main()


if __name__ == "__main__":
    boundary["protect_output"]()
    try:
        sys.exit(main())
    except (OSError, sqlite3.Error, ValueError, zipfile.BadZipFile, KeyError, TypeError) as error:
        sys.exit("STOP: " + str(error))
