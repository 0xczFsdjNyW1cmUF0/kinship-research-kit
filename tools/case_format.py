"""Offline case exchange. The source directory is data only."""
import argparse
import io
from contextlib import closing, redirect_stdout
import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

TABLES = {
    "person-register.csv": "people",
    "artifact-register.csv": "artifacts",
    "claims-register.csv": "claims",
    "relationship-register.csv": "relations",
    "search-log.csv": "log",
    "claims-history.csv": "history",
}
REQUIRED = set(TABLES) - {"claims-history.csv"}
EXTRA = {"case-intake.yaml", "sources/index.csv"}
LINKS = {
    "people": {"source_artifact_ids": "artifacts"},
    "artifacts": {"person_ids": "people", "related_claim_ids": "claims"},
    "claims": {"subject_person_ids": "people", "artifact_ids": "artifacts",
               "contradicting_artifact_ids": "artifacts"},
    "relations": {"person_a_id": "people", "person_b_id": "people",
                  "claim_ids": "claims", "supporting_artifact_ids": "artifacts",
                  "contradicting_artifact_ids": "artifacts"},
    "log": {"target_person_ids": "people", "artifact_ids": "artifacts"},
    "history": {"claim_id": "claims"},
}


def document(name):
    # Fixed paths only. Never copy agent policies, hooks or executable files.
    return (name in EXTRA or name in {"research-state.md", "final-report.md", "photos/README.md"}
            or bool(re.fullmatch(r"(?:sources/[\w-]+|previous-draft-[\d-]+|interview-note)\.md", name)))


def history_key(key, row):
    seq = row["seq"].strip()
    if not re.fullmatch(r"[0-9]+", seq):
        raise ValueError("invalid history seq")
    try:
        return key, int(seq)
    except ValueError:
        raise ValueError("invalid history seq") from None


def register_delta(kind, prior, data, boundary):
    """Report lost keys even if the total row count is unchanged."""
    from collections import Counter, defaultdict

    def rows(raw):
        result = defaultdict(list)
        primary = boundary["FIELDS"][kind].split()[0]
        if raw is not None:
            for _, row in boundary["register_records"](kind, raw):
                key = row[primary].strip()
                if kind == "history":
                    key = history_key(key, row)
                result[key].append(row)
        counts = Counter({k:len(v) for k,v in result.items()})
        return counts, result

    previous, old = rows(prior)
    updated, new = rows(data)
    before = set(headers(prior)) if prior is not None else set()
    after = set(headers(data))
    changed = []
    ambiguous = []
    for key in sorted(old.keys() & new.keys()):
        if previous[key] != 1 or updated[key] != 1:
            ambiguous.append(key)
            continue
        a, b = old[key][0], new[key][0]
        fields = sorted(f for f in before & after if a[f] != b[f])
        if fields:
            changed.append(dict(id=key, fields=fields,
                                cleared=[f for f in fields if a[f].strip() and not b[f].strip()]))
    return dict(removed_ids=sorted((previous-updated).elements()),
                added_ids=sorted((updated-previous).elements()),
                removed_columns=sorted(before-after), added_columns=sorted(after-before),
                changed_rows=changed, ambiguous_ids=ambiguous)


def headers(data):
    import csv
    try:
        return next(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True), [])
    except csv.Error as error:
        raise ValueError("invalid CSV header") from error


def column_report(files, boundary):
    result = {}
    for name, kind in TABLES.items():
        required = set(boundary["FIELDS"][kind].split())
        if name in files or name in REQUIRED:
            found = set(headers(files[name])) if name in files else set()
            result[name] = dict(missing=sorted(required-found), additional=sorted(found-required))
    return result


def audit(files, boundary):
    """Check identifiers across the entire revision, including forward references."""
    missing = REQUIRED.difference(files)
    if missing:
        raise ValueError("missing case registers: " + ", ".join(sorted(missing)))
    ids = {kind: set() for kind in TABLES.values()}
    refs = []
    for name, kind in TABLES.items():
        if name not in files:
            continue
        data = files[name]
        primary = boundary["FIELDS"][kind].split()[0]
        for line, row in boundary["register_records"](kind, data):
            loc = f"{name}:{line}"
            key = row[primary].strip()
            if not key or re.search(r"[;,\x00-\x1f]", key):
                raise ValueError(f"{loc} invalid {primary}")
            if kind == "history":
                key = history_key(key, row)
            if key in ids[kind]:
                raise ValueError(f"{loc} duplicate identifier")
            ids[kind].add(key)
            for column, target in LINKS[kind].items():
                values = [part.strip() for part in re.split("[;,]", row.get(column, "")) if part.strip()]
                if column in ("person_a_id", "person_b_id") and len(values) != 1:
                    raise ValueError(f"{loc} expected one {column}")
                refs.extend((loc, column, target, value) for value in values)
    for loc, column, target, value in refs:
        if value not in ids[target]:
            raise ValueError(f"{loc} unknown reference in {column}")
    return {name: len(ids[kind]) for name, kind in TABLES.items() if name in files}


def stored(db):
    result = {}
    for key, body in db.execute("select v.path,v.body from current c join versions v using(id) "
                                "where v.kind='markdown'"):
        if key.startswith("registers/") and key.removeprefix("registers/") in TABLES:
            result[key.removeprefix("registers/")] = body
        elif document(key):
            result[key] = body
    return result


def inventory(source):
    names = set()
    def fail(error):
        raise error
    for base, dirs, files in os.walk(source, onerror=fail):
        for name in dirs + files:
            p = Path(base)/name
            info = p.lstat()
            if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise ValueError("links and special files are not allowed in a case")
            if stat.S_ISREG(info.st_mode):
                names.add(p.relative_to(source).as_posix())
    return names


def scan(source, load, boundary, check_folder, *, inspect_json=False):
    check_folder(source)
    boundary["workspace"](source)
    names = inventory(source)
    if ".toolkit-v1" in names:
        raise ValueError("use case export for a KRK workspace")
    nested = any("registers/"+key in names for key in TABLES)
    if nested and names.intersection(TABLES):
        raise ValueError("ambiguous register layout")
    prefix = "registers/" if nested else ""
    mapping = {prefix+name: name for name in TABLES if prefix+name in names}
    mapping.update({name: name for name in names if document(name)})
    reader = load("research", source)
    files = {key: reader.read(name, exact=True) for name, key in mapping.items()}
    for data in files.values():
        if b"\0" in data:
            raise ValueError("binary case input")
        data.decode("utf-8-sig")
    if inspect_json:
        columns = column_report(files, boundary)
        if any(c["missing"] for c in columns.values()):
            print(json.dumps(dict(schema=1, error="missing_required_fields", importable=False, columns=columns)))
            raise SystemExit(2)
    counts = audit(files, boundary)
    excluded = sorted(names.difference(mapping))
    hashes = {key: reader.sha(data) for key, data in files.items()}
    pin = reader.sha(json.dumps([prefix, hashes, excluded], sort_keys=True).encode())
    return files, counts, excluded, pin


def publish(stage, target):
    """Atomic directory rename, refusing even an empty existing destination."""
    if os.name == "nt":
        # Windows rename refuses an existing destination, including directories.
        os.rename(stage, target)
        return
    api = {"darwin": ("renameatx_np", 4), "linux": ("renameat2", 1)}
    name, flags = api.get(sys.platform, ("", 0))
    rename = getattr(ctypes.CDLL(None, use_errno=True), name, None)
    if rename is None:
        raise ValueError("atomic no-replace rename unavailable")
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if rename(fd, os.fsencode(stage.relative_to(target.parent)), fd, os.fsencode(target.name), flags):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
    finally:
        os.close(fd)


def readiness(opt, db, r, app):
    """Report separate register groups. Only the verified store is active."""
    scan = dict(files=set(), issues={}, directories={})
    r.boundary["workspace"](r.ROOT, scan)
    live = r.drift(db, scan)
    files = stored(db)
    groups = {"registers": {name: files[name] for name in TABLES if name in files}}
    issues = scan["issues"]
    if opt.discover:
        for key in sorted(scan["files"]):
            path = Path(key)
            if (path.name not in TABLES or path.parent.as_posix() == "registers"
                    or any(p.startswith(".") or p.casefold() in
                           {"work-tmp", "discard", "originals", "gedcom-working", "__pycache__"}
                           for p in path.parts)):
                continue
            group = groups.setdefault(path.parent.as_posix(), {})
            try:
                group[path.name] = r.read(key, exact=True)
            except (OSError, ValueError):
                issues[key] = "unreadable"
                group[path.name] = None
    results = []
    for directory, data in groups.items():
        matches, invalid = [], []
        for name, raw in data.items():
            kind = TABLES[name]
            primary = r.boundary["FIELDS"][kind].split()[0]
            try:
                if raw is None:
                    raise ValueError
                rows = r.boundary["register_records"](kind, raw)
                found = False
                for _, row in rows:
                    if row[primary].strip() == opt.id:
                        found = True
                if found:
                    matches.append(kind)
            except ValueError:
                invalid.append(name)
        missing = sorted(REQUIRED.difference(data))
        valid = None
        if not missing and not invalid:
            try:
                audit(data, r.boundary)
                valid = True
            except ValueError:
                valid = False
        results.append(dict(directory=directory, active=directory=="registers",
                            missing=missing, invalid=invalid, matches=sorted(matches),
                            references_valid=valid, sha256={k:r.sha(v) for k,v in data.items() if v is not None}))
    ready = results[0]["references_valid"] is True and live["state"] == "clean"
    if ready:
        with redirect_stdout(io.StringIO()):
            r.verify_snapshot(db, True)
    registers_ready = ready
    cards = r.extended_format(db)
    if ready and cards:
        app.load("search_once",r.ROOT).project(db,r,stored(db))
    ready = ready and cards
    action = "case_audit" if ready else "backup_then_inspect_one_case"
    if registers_ready and not cards:
        action = "backup_then_restore_cards_v2"
    if live["state"] != "clean":
        action = "review_store_drift"
    history = dict(db.execute("select kind,count(*) from versions group by kind"))
    print(json.dumps(dict(schema=1, revision=r.revision(db), ready=ready, registers_ready=registers_ready, cards_v2=cards, groups=results,
                          discovery_requested=opt.discover, discovery_issues=len(issues),
                          versions=history, kinship_verified=False,
                          live_state=live["state"], drift=live["counts"], next_action=action,
                          import_preserves_store_history=False)))
    if not ready or issues:
        raise SystemExit(2)


def run(args, r, app, *, cards_v2=True):
    parser = argparse.ArgumentParser(prog="case")
    sub = parser.add_subparsers(dest="action", required=True)
    for cmd in ("inspect", "import", "export"):
        p = sub.add_parser(cmd)
        p.add_argument("directory", type=app.checked_path)
        if cmd == "inspect":
            p.add_argument("--json", action="store_true")
        if cmd == "import":
            p.add_argument("sha256")
    sub.add_parser("audit").add_argument("--json", action="store_true")
    check = sub.add_parser("readiness", allow_abbrev=False)
    check.add_argument("--json", action="store_true", required=True)
    check.add_argument("--discover", action="store_true")
    check.add_argument("--id")
    opt = parser.parse_args(args)
    root = r.ROOT
    boundary = r.boundary
    if opt.action not in ("audit", "readiness"):
        other = opt.directory
        if root == other or root in other.parents or other in root.parents:
            raise ValueError("use separate case directories")
    if opt.action in ("audit", "export", "readiness"):
        app.check_folder(root)
        if r.read(app.MARK, exact=True) != app.manifest(r):
            raise ValueError("baseline changed")
        with closing(r.connect(r.DB)) as db:
            if opt.action == "readiness":
                return readiness(opt, db, r, app)
            db.execute("begin")
            with redirect_stdout(io.StringIO()):
                r.verify_snapshot(db, True)
            files = stored(db)
            if opt.action=="export" and r.extended_format(db) and "search-log.csv" in files:
                files["search-log.csv"] = app.load("search_once",root).project(db,r,files)[0]
            counts = audit(files, boundary)
            if opt.action == "audit" and opt.json:
                print(json.dumps(dict(schema=1, revision=r.revision(db), rows=counts,
                                      references_valid=True, kinship_verified=False)))
            else:
                print("revision", r.revision(db), "references checked", counts)
        if opt.action == "audit":
            return
        target = other
    else:
        def read_source():
            return scan(other, app.load, boundary, app.check_folder,
                        inspect_json=opt.action == "inspect" and opt.json)
        files, counts, excluded, digest = read_source()
        if opt.action == "inspect":
            if opt.json:
                print(json.dumps(dict(schema=1, sha256=digest, rows=counts, excluded=excluded,
                                      columns=column_report(files,boundary),importable=True,
                                      scope="recognized_files_only", first_run_argv=["start","--json","--into","NEW_DIRECTORY"],review_exclusions=bool(excluded),
                                      included={key:r.sha(data) for key,data in files.items()}),
                                 sort_keys=True))
                return
            for key in sorted(files):
                print("include", key, counts.get(key, "document"), r.sha(files[key]))
            for name in excluded:
                print("exclude", name)
            print("SHA256", digest)
            return
        if digest != opt.sha256:
            raise ValueError("case changed or digest not approved")
        target = root
    if shutil.disk_usage(target.parent).free <= 3 * 1024**3:
        raise ValueError("insufficient free disk")
    boundary["location"](target)
    if os.path.lexists(target) or any((p/app.MARK).exists() or (p/".research-store").exists()
                                     for p in target.parents):
        raise ValueError("use a new destination outside existing workspaces")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp)/"data"
        if opt.action == "import":
            new = app.load("research", stage)
            app.initialize(new, files)
            if cards_v2:
                new.enable_search_cards()
            app.write_new(stage/app.MARK, app.manifest(new))
            if read_source()[-1] != digest:
                raise ValueError("case changed during import")
        else:
            app.fresh(stage)
            for key, data in files.items():
                dest = stage/key
                dest.parent.mkdir(parents=True, exist_ok=True)
                app.write_new(dest, data)
        publish(stage, target)
    print(opt.action, "case files", len(files), "external materials require separate backup")
