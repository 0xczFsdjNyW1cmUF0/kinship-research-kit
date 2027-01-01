"""Offline case exchange. The source directory is data only."""
import argparse
import io
from contextlib import ExitStack, closing, redirect_stdout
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
REQUESTS = "requests/request-register.csv"
# A separate optional journal. It does not belong in registers/ or the skill's SQLite schema.
EXCHANGE = {**TABLES, REQUESTS:"requests"}
# The optional book ledger describes copies, not people or confirmed searches.
BOOK_FILES = frozenset(("book-coverage.csv","registers/book-coverage.csv","sources/book-coverage.csv"))
BOOK_COLUMNS = frozenset(("reference copy_or_link office_or_title years record_types entries_range entries_read "
                          "frames_total frames_read illegible to_recheck missing_face_count missing_face_list "
                          "missing_entries certification status notes").split())
EXTRA = {"case-intake.yaml", "sources/index.csv", REQUESTS} | BOOK_FILES
REQUEST_STATUSES = frozenset(("planned drafted awaiting_approval sending_unconfirmed sent "
    "delivery_failed registered awaiting_reply review_pending clarification_needed documents_needed "
    "awaiting_cost_approval partial_reply full_reply not_found refused referred paused closed").split())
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
    "requests": {"person_ids":"people", "artifact_ids":"artifacts", "related_request_id":"questions"},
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
    for name, kind in EXCHANGE.items():
        required = set(boundary["FIELDS"][kind].split())
        if name in files or name in REQUIRED:
            found = set(headers(files[name])) if name in files else set()
            result[name] = dict(missing=sorted(required-found), additional=sorted(found-required))
    return result


RELATIONS = "relationship-register.csv"
RELATION_PATH = "registers/" + RELATIONS


def relationship(row):
    """Translate explicit A-to-B roles only. Never infer a relationship or its status."""
    raw = row["relationship_type"]
    if raw in ("parent-of","spouse-of","spouse") or "\n" in raw or "\r" in raw:
        return row
    kind = re.sub(r"[-_\s]+","-",raw.strip().casefold())
    reverse = kind in {"child-of","son-of","daughter-of"}
    if reverse or kind in {"parent-of","father-of","mother-of","parents-of"}:
        target = "parent-of"
    elif kind in {"spouse","spouses","spouse-of","husband","wife","husband-of","wife-of","married-to"}:
        target = "spouse-of"
    else:
        return row
    a,b = row["person_a_id"],row["person_b_id"]
    # Do not silently turn a malformed or self-referential row into a usable edge.
    if not a.strip() or not b.strip() or a.strip()==b.strip() or re.search(r"[;,]",a+b):
        return row
    return dict(row,relationship_type=target,person_a_id=b if reverse else a,person_b_id=a if reverse else b)


BARE_ROLE = {"parent","father","mother","child","son","daughter"}


def parent_context(files,boundary):
    """Return eligible rows for a reviewed direction, never infer which person is the parent."""
    records = boundary["register_records"]
    claims = {r["claim_id"].strip():r for _,r in records("claims",files["claims-register.csv"])}
    def ids(row,column):
        return {s.strip() for s in re.split("[;,]",row.get(column,"")) if s.strip()}
    def disputed(row):
        return bool(ids(row,"contradicting_artifact_ids")) or row.get("status","").casefold().strip() in {
            "rejected","refuted","disproved","contradicted","disputed","false"}
    sources = {r["artifact_id"].strip() for _,r in records("artifacts",files["artifact-register.csv"])
               if not lead_only(r) and not disputed(r)}
    for line,row in records("relations",files[RELATIONS]):
        if row["relationship_type"].strip().casefold() not in BARE_ROLE or disputed(row):
            continue
        people = {row["person_a_id"].strip(),row["person_b_id"].strip()}
        supporting = ids(row,"supporting_artifact_ids") & sources
        links = [claims[i] for i in ids(row,"claim_ids")]
        if (len(people)==2 and "" not in people and not any(disputed(c) for c in links)
                and any(people==ids(c,"subject_person_ids") and supporting & ids(c,"artifact_ids")
                        and c.get("claim_text","").strip() for c in links)):
            yield line


def reviewed_parents(files,boundary,choices):
    eligible = set(parent_context(files,boundary))
    result = {}
    for number,side in choices:
        if (side not in {"A","B"} or not re.fullmatch("[1-9][0-9]{0,8}",number)
                or int(number) in result or int(number) not in eligible):
            raise ValueError("review a bare role with a joint claim and linked source")
        result[int(number)] = side
    return result


def relationships(raw,boundary,*,parents=None):
    """Keep the original byte layout outside the corrected CSV cells."""
    changes = {}
    tasks = []
    summary = dict(corrected=0,reversed=0,agent_tasks=tasks)
    records = boundary["register_records"]
    if parents:
        summary.update(reviewed=[dict(line=k,parent=v) for k,v in sorted(parents.items())],
                       kinship_verified=False,live_csv_changed=False)
    def convert(line,row):
        if not parents or line not in parents:
            return relationship(row)
        return relationship(dict(row,relationship_type="parent_of" if parents[line]=="A" else "child_of"))
    for index,(line,row) in enumerate(records("relations",raw)):
        result = convert(line,row)
        if result is not row:
            reverse = row["person_a_id"]!=result["person_a_id"]
            changes[index] = (result["relationship_type"].encode(),reverse)
            summary["reversed"] += int(reverse)
        elif (not row["relationship_type"].strip() or re.search(r"[\r\n]",row["relationship_type"]) or
              row["relationship_type"].strip().casefold() in BARE_ROLE or
              row["person_a_id"].strip()==row["person_b_id"].strip()):
            tasks.append(dict(line=line,action="resolve_direction_from_claims_and_sources"))
    if not changes:
        return raw,summary
    summary["corrected"] = len(changes)
    fields = headers(raw)
    a,b,t = (fields.index(k) for k in ("person_a_id","person_b_id","relationship_type"))
    bom = b"\xef\xbb\xbf"
    out = bytearray(bom if raw.startswith(bom) else b"")
    number = -1
    for parts,ending in boundary["csv_cells"](raw.removeprefix(bom)):
        if parts!=[b""]:
            if len(parts)!=len(fields):
                raise ValueError("unexpected relationship layout")
            if number in changes:
                parts[t],reverse = changes[number]
                if reverse:
                    parts[a],parts[b] = parts[b],parts[a]
            number += 1
        out.extend(b",".join(parts)+ending)
    updated = bytes(out)
    # Reparse and compare every cell. Additional columns, claims and confidence
    # survive direction changes, including multiline and quoted fields.
    expected = ((line,convert(line,row)) for line,row in records("relations",raw))
    for before,after in zip(expected,records("relations",updated),strict=True):
        if before!=after:
            raise ValueError("relationship conversion mismatch")
    return updated,summary


def original_relations(db,current,boundary,*,strict=False):
    """Return a reversible pair only while the whole current file equals the conversion."""
    result = db.execute("select v.body from baseline b join versions v using(id) where b.path=?",
                        (RELATION_PATH,)).fetchone()
    if result and (result[0]==current or relationships(result[0],boundary)[0]==current):
        return result[0]
    if strict:
        raise ValueError("relationship register changed since import, inspect store history before rollback")
    return current


def audit(files, boundary):
    """Check identifiers across the entire revision, including forward references."""
    missing = REQUIRED.difference(files)
    if missing:
        raise ValueError("missing case registers: " + ", ".join(sorted(missing)))
    ids = {kind: set() for kind in EXCHANGE.values()}
    ids["questions"] = set()
    refs = []
    for name, kind in EXCHANGE.items():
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
            if kind == "requests":
                question = row["request_id"].strip()
                if (any(not row[f].strip() for f in boundary["FIELDS"][kind].split())
                        or re.search(r"[;,\x00-\x1f]",question)):
                    raise ValueError(f"{loc} invalid request event")
                ids["questions"].add(question)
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
    return {name: len(ids[kind]) for name, kind in EXCHANGE.items() if name in files}


def book_summary(files):
    """Report what each copy's register says. Frame counts never confer page coverage."""
    import csv
    from collections import Counter
    paths=BOOK_FILES.intersection(files)
    if not paths:
        return {}
    totals=Counter()
    review=unparsed=0
    for name in paths:
        try:
            stream=io.StringIO(files[name].decode("utf-8-sig"),newline="")
            rows=csv.reader(stream,strict=True)
            header=next(rows,[])
            if (not BOOK_COLUMNS<=set(header) or len(set(k.casefold() for k in header))!=len(header)
                    or any(not k or k!=k.strip() or "\0" in k for k in header)):
                raise ValueError("unrecognized book register")
            counts=Counter()
            flagged=0
            for values in rows:
                if not values:
                    continue
                if len(values)!=len(header) or any("\0" in v for v in values):
                    raise ValueError("inconsistent book row")
                row=dict(zip(header,values))
                status=row["status"].strip()
                counts[status if status in ("not-started","partial","read") else "unknown"]+=1
                flagged+=any(row[field].strip() not in ("","0") for field in
                             ("illegible","to_recheck","missing_face_count","missing_face_list","missing_entries"))
            totals.update(counts)
            review+=flagged
        except (ValueError,csv.Error):
            # Preserve even an unrecognized sheet byte-for-byte, never count a prefix.
            unparsed+=1
    return dict(book_coverage=dict(files=len(paths),unparsed_files=unparsed,copies=sum(totals.values()),
                                   by_status=dict(totals),with_review_notes=review,verified_search=False))


def request_summary(files,boundary):
    """Count current questions, never correspondence, costs, or implied search coverage."""
    if REQUESTS not in files:
        return {}
    from collections import Counter
    latest,unclear = {},set()
    events = 0
    for _,row in boundary["register_records"]("requests",files[REQUESTS]):
        events += 1
        key = row["request_id"].strip()
        suffix = re.search(r"[0-9]+$",row["event_id"].strip())
        if not suffix:
            unclear.add(key)
            continue
        # Numeric order without converting arbitrarily large user values to int.
        digits = suffix[0].lstrip("0") or "0"
        rank = len(digits),digits
        previous = latest.get(key)
        if previous is None or rank>previous[0]:
            status = row["status"].strip()
            latest[key] = rank,status if status in REQUEST_STATUSES else "other"
        elif rank==previous[0]:
            latest[key] = rank,"ambiguous"
    counts = Counter(status for key,(_,status) in latest.items() if key not in unclear)
    if unclear:
        counts["ambiguous"] += len(unclear)
    return dict(requests=dict(events=events,questions=sum(counts.values()),current_statuses=dict(counts),
                              network_authorized=False,payment_authorized=False))


def claim_status(files,boundary):
    """Count only declared labels. Missing or unfamiliar labels do not imply confirmation."""
    total=hypotheses=disputed=0
    for _,row in boundary["register_records"]("claims",files["claims-register.csv"]):
        state=row.get("status","").strip().casefold()
        total+=1
        hypotheses+=state in {"hypothesis","гипотеза"}
        disputed+=state in {"disputed","contradicted","оспаривается","противоречие"}
    return dict(total=total,labeled_hypotheses=hypotheses,labeled_disputed=disputed,kinship_verified=False)


def stored(db):
    result = {}
    for key, body in db.execute("select v.path,v.body from current c join versions v using(id) "
                                "where v.kind='markdown'"):
        if key.startswith("registers/") and key.removeprefix("registers/") in TABLES:
            result[key.removeprefix("registers/")] = body
        elif document(key):
            result[key] = body
    return result


def group_root(directory):
    p = Path(directory)
    return p.parent if p.name.casefold()=="registers" else p


PROTECTED_MARKERS = frozenset({".krk-collection.json",".toolkit-v1",".research-store",
                               ".local-index",".research-archive"})


def protected_roots(names):
    """Nested collections stay separate even if their own registers are selected."""
    roots = set()
    for key in names:
        parent,_,name = key.rpartition("/")
        if parent and name.casefold() in PROTECTED_MARKERS:
            roots.add(Path(parent))
    return roots


def other_roots(names, selected="registers", *, trees=True):
    """Conservative boundaries even for a partial, noncanonical or otherwise unreadable case.

    An exact CSV layout is needed for import. A case-insensitive marker already
    suffices to keep the surrounding documents out of another case.
    """
    own = group_root(selected)
    roots = set()
    for key in names:
        parent,_,name = key.rpartition("/")
        lower = name.casefold()
        if lower in TABLES:
            if (parent or ".")!=selected or name not in TABLES:
                roots.add(group_root(parent))
        elif lower in PROTECTED_MARKERS or (
                trees and lower.endswith((".ged",".gedcom",".gedz"))):
            folder = Path(parent)
            if folder!=own:
                roots.add(folder)
    return roots


def private_request(key):
    """Only the fixed case journal can migrate. Never mine a correspondence folder."""
    parts = Path(key).parts
    return bool(parts) and (parts[-1].casefold()=="request-register.csv" or
                            any(part.casefold()=="requests" for part in parts[:-1]))


EXCERPT_PREFIX = 65536


def searchable_excerpt(raw):
    """Earlier migrations could make a search note from a letter. Never open its locator."""
    header = raw[:EXCERPT_PREFIX].split(b"\n",2)
    if len(header)!=3 or header[0]!=b"Untrusted search excerpt. Check the original.":
        return False
    try:
        meta = json.loads(header[1].decode("utf-8"))
        # The generator emits exactly these fields and canonical JSON. A
        # truncated or ambiguous header cannot authorize a general excerpt.
        return (isinstance(meta,dict) and set(meta)=={"source","sha256","status"}
                and isinstance(meta["source"],str) and bool(meta["source"])
                and isinstance(meta["status"],str) and isinstance(meta["sha256"],str)
                and bool(re.fullmatch("[0-9a-f]{64}",meta["sha256"]))
                and json.dumps(meta,ensure_ascii=False).encode()==header[1]
                and not private_request(meta["source"]))
    except (ValueError,RecursionError):
        return False


def request_path(names,directory):
    """Resolve the one journal belonging to a flat or nested register group."""
    root = group_root(directory)
    key = root/REQUESTS
    if key.as_posix() not in names:
        return None
    if {root,key.parent} & other_roots(names,directory):
        raise ValueError("ambiguous request journal, separate the case folders")
    return key.as_posix()


def inventory(source, *, package=False):
    names = set()
    def fail(error):
        raise error
    for base, dirs, files in os.walk(source, onerror=fail):
        for name in dirs + files:
            if package and name.casefold() in {".research-store", ".research-archive", ".toolkit-v1", ".local-index"}:
                raise ValueError("nested workspace in case package")
            p = Path(base)/name
            info = p.lstat()
            if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise ValueError("links and special files are not allowed in a case")
            if stat.S_ISREG(info.st_mode):
                names.add(p.relative_to(source).as_posix())
    return names


def scan(source, load, boundary, check_folder, *, inspect_json=False, package=False):
    check_folder(source)
    boundary["workspace"](source)
    names = inventory(source, package=package)
    if package:
        # Only flat exports. Refuse foreign roots before reading even a case document.
        markers = {".research-store", ".research-archive", ".toolkit-v1", ".local-index"}
        if (any(os.path.lexists(parent/name) for parent in source.parents for name in markers)
                or any("/" in key and Path(key).name.casefold() in TABLES for key in names)):
            raise ValueError("use a standalone flat case export")
    if ".toolkit-v1" in names:
        raise ValueError("use case export for a KRK workspace")
    nested = any("registers/"+key in names for key in TABLES)
    if nested and names.intersection(TABLES):
        raise ValueError("ambiguous register layout")
    prefix = "registers/" if nested else ""
    request_path(names,"registers" if nested else ".")
    roots = other_roots(names,"registers" if nested else ".")
    if Path(".") in roots:
        raise ValueError("ambiguous register spelling or layout")
    mapping = {prefix+name: name for name in TABLES if prefix+name in names}
    mapping.update({name: name for name in names if document(name)
                    and roots.isdisjoint(Path(name).parents)})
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


def publish(stage, target, *, parent=None, expected=None):
    """Atomic directory rename, refusing even an empty existing destination."""
    def check(folder,source):
        if parent is not None and not os.path.samestat(parent,folder):
            raise ValueError("destination changed")
        if expected is not None and (not os.path.samestat(expected,source)
                or (source.st_mode,source.st_ctime_ns)!=(expected.st_mode,expected.st_ctime_ns)):
            raise ValueError("staged input changed")
    if os.name == "nt":
        # Windows rename refuses an existing destination, including directories.
        if parent is not None or expected is not None:
            check(target.parent.lstat(),stage.lstat())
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
        relative = stage.relative_to(target.parent)
        if parent is not None or expected is not None:
            if len(relative.parts)!=1:
                raise ValueError("expected adjacent staging path")
            check(os.fstat(fd),os.stat(relative,dir_fd=fd,follow_symlinks=False))
        if rename(fd, os.fsencode(relative), fd, os.fsencode(target.name), flags):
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


def checked_material(source, item):
    raw = source.read(item["path"], exact=True)
    if source.sha(raw) != item["sha256"]:
        raise ValueError("material changed during exchange")
    return raw


def copy_materials(source, staged, app, plan, initial):
    for item in plan["materials"]:
        key = item["path"]
        if key not in initial:
            if shutil.disk_usage(staged.ROOT).free < 5*1024**3 + item["bytes"]:
                raise ValueError("insufficient free disk for material copy")
            dest = staged.ROOT/key
            dest.parent.mkdir(parents=True, exist_ok=True)
            app.write_new(dest, checked_material(source, item))
        checked_material(staged, item)


def source_snapshot(row,inventory=None,retired=()):
    """Separate the saved result of a search from the original it describes.

    Return None only for ordinary artifacts or explicitly scoped local-copy
    digests. A malformed snapshot marker must never fall back to digest search.
    """
    notes = row.get("access_notes","").strip()
    if not re.search(r"(?:^|[;\s])(?:source_key|snapshot|sha256_of)\s*=",notes,re.I):
        return None
    invalid = dict(state="invalid",lead_only=True)
    parsed = re.fullmatch(r"source_key=([a-f0-9]{64}); snapshot=(sources/(?:manual|familysearch|gwar)/"
                          r"\1\.json); (?:sha256_of=([^;\r\n]+)|local_copy_hash=unavailable)"
                          r"(?:; source_key=[a-f0-9]{64}; reindexed_as=[^;\r\n]+)*",notes)
    if not parsed:
        return invalid
    _,key,scope = parsed.groups()
    local = row.get("local_path","")
    locator = row.get("source_url_or_path","")
    named = locator if not re.match(r"(?i)^[a-z][a-z0-9+.-]*://",locator) else ""
    if local and named and local!=named:
        return invalid
    path = local or named
    digest = row.get("sha256","").strip().lower()
    if path and path!=key:
        # A true local copy may have its own digest. The JSON is then unpinned.
        if (scope==path and scope!="snapshot" and re.fullmatch("[a-f0-9]{64}",digest)
                or scope is None and not digest):
            return None
        return invalid
    if scope not in ("snapshot",key) or not re.fullmatch("[a-f0-9]{64}",digest):
        return invalid
    state = "unverified"
    if inventory is not None:
        actual = inventory.get(key) if key not in retired else None
        state = "missing" if actual is None else "verified" if actual==digest else "changed"
    return dict(state=state,lead_only=True,file=key,sha256=digest)


def lead_only(row):
    return bool(source_snapshot(row)) or any(row.get(k,"").strip().casefold()=="lead-only"
                                           for k in ("status","directness","krk_copy_role"))


def artifact_source(row):
    """Exclude search-result digests and paths from original-document matching."""
    if source_snapshot(row):
        return dict(row,local_path="",source_url_or_path="",sha256="")
    return row


def physical_groups(rows):
    """Keep the original group labels; count overlapping copies only once for triage.

    Declared file digests can reduce the number of potential sources. They
    cannot validate independence, prove an identity or certify file contents.
    """
    owner={}
    parent={}
    def root(label):
        while parent[label]!=label:
            parent[label]=parent[parent[label]]
            label=parent[label]
        return label
    for row in rows:
        group=row.get("independence_group","").strip()
        if not group or re.search("[;,]",group) or lead_only(row):
            continue
        parent.setdefault(group,group)
        pins=[row.get("sha256","").strip().lower()]
        if row.get("krk_review"):
            try:
                reading=json.loads(row["krk_review"])
                if (isinstance(reading,dict) and reading.get("schema")==1
                        and reading.get("artifact_id")==row.get("artifact_id","").strip()
                        and reading.get("choice") in ("read","unclear","unreadable")
                        and isinstance(reading.get("files"),list)):
                    for pair in reading["files"]:
                        if (isinstance(pair,list) and len(pair)==2 and isinstance(pair[0],str)
                                and pair[0] and isinstance(pair[1],str)):
                            pins.append(pair[1].lower())
            except (ValueError,TypeError,RecursionError):
                # The reading queue reports invalid reviews. Never infer a
                # new source identity from a malformed optional column.
                pass
        # A digest written at the end of a component entry can show that
        # differently labelled sets share a file. Never open a path from prose.
        notes=row.get("access_notes","")
        pins.extend(v.lower() for v in re.findall(r" \[([0-9a-fA-F]{64})\](?= \| |$)",notes.strip()))
        for pin in pins:
            if re.fullmatch("[0-9a-f]{64}",pin):
                previous=owner.setdefault(pin,group)
                left,right=root(group),root(previous)
                if left!=right:
                    parent[max(left,right)]=min(left,right)
    buckets={}
    for group in sorted(parent):
        buckets.setdefault(root(group),[]).append(group)
    return list(buckets.values())


def place_references(r,app,files,standard,incoming,plan):
    """Resolve only explicitly requested, digest-pinned, same-case place sources."""
    cards = app.load("place_cards",r.ROOT)
    intake = app.load("intake",r.ROOT)
    scan = intake._scan(r)
    layout = "registers" if incoming is None or any(k.startswith("registers/") and
             k.removeprefix("registers/") in TABLES for k in scan["files"]) else "."
    discovery = app.load("place_discovery",r.ROOT)
    copies,nested = {},{}
    if incoming is not None or plan.get("registered"):
        copies = discovery.registered_recoveries(r,app,scan,files["artifact-register.csv"])
        nested = discovery.nested_pins(r,app,scan,files["artifact-register.csv"],active=layout)
    allowed = discovery.safe_scope(r,app,scan,layout,reviewed_copies=copies)
    local = intake.document_filter(r,app,app.load("local_index",r.ROOT),app.load("onboard_move",r.ROOT))
    for path,raw in sorted(files.items()):
        if not cards.CARD.fullmatch(path) or cards.OPEN.encode() not in raw:
            continue
        if not allowed(path):
            raise ValueError("review nested case before exporting place cards")
        card = cards.decode_card(path,raw,r)
        for src in card["sources"].values():
            if "path" not in src:
                continue
            key = src["path"]
            if key in r.REGISTERS and key.removeprefix("registers/") in standard:
                key = key.removeprefix("registers/")
            if key in standard:
                if standard[key]!=src["sha256"]:
                    plan["gaps"].append(dict(reason="changed_place_source"))
                continue
            if not ((allowed(key) or nested.get(key)==src["sha256"]) and local(key) and key in scan["files"]
                    and (key not in copies or copies[key]==src["sha256"])):
                plan["gaps"].append(dict(reason="place_source_outside_inventory"))
                continue
            yield "place",dict(local_path=key,sha256=src["sha256"])


def material_gaps(gaps, references, standard, selected, candidates, bundles, links, intake):
    """Review only unresolved primary locators. Never use free text to select files."""
    verified = {**standard, **{key:item["sha256"] for key,item in selected.items()}}
    # Unread candidates can prevent a match, but can never count as a verified copy.
    known = dict.fromkeys(candidates)
    known.update(verified)
    paths = links.aliases(known)
    def resolved(row):
        parts = intake.components(row)
        if parts == []:
            return links.resolve(row,paths,known)[0] in ("external","review_locator")
        if not (bundles and parts and all(verified.get(p)==pin for p,pin in parts)):
            return False
        return links.binding(row,paths,known,parts,verified)[0]=="components"
    # A primary and multiple components can share a line number. Keep each
    # component's own error, including when a different row selected the file.
    return [gap for i,gap in enumerate(gaps) if i not in references or not resolved(references[i])]


def material_plan(opt, r, app, files, revision, *, incoming=None, conversion=None):
    """Join register values to independent, scoped inventory keys. Never open a locator."""
    rows = r.boundary["register_records"]("artifacts", files["artifact-register.csv"])
    standard = {key:r.sha(data) for key,data in files.items()}
    plan = dict(schema=1, revision=revision, standard=standard, materials=[], gaps=[],
                warnings=[], scope="standard_case", material_bytes=0)
    plan["relationships"] = conversion if conversion is not None else relationships(files[RELATIONS],r.boundary)[1]
    candidates = {}
    intake = app.load("intake", r.ROOT)
    reading = app.load("material_reading", r.ROOT)
    rows = list(rows)
    reviews = {v["artifact_id"].strip():v for _,v in rows if v.get("krk_review")}
    if opt.with_materials:
        plan["scope"] = "registered_local_materials"
        if getattr(opt,"place_sources",False):
            plan["place_sources"] = True
        if incoming is None:
            extra = reading.declared(r,reviews) if opt.registered else set()
            scoped = intake.scope(r, app,reviewed_copies=extra)
            candidates = {key:key for key in scoped["documents"] | scoped["trees"]}
            plan["registered"] = opt.registered
            if opt.registered:
                candidates.update({key:key for key in intake.registered(r, app, rows)})
        else:
            allowed = intake.document_filter(r, app, app.load("local_index", r.ROOT),
                                             app.load("onboard_move", r.ROOT))
            for key in incoming:
                r.events["text"](key, r.UNSAFE_CARD)
                if allowed(key, tree=Path(key).suffix.casefold()==".ged", registered_tree=True):
                    candidates[key] = key
        check_key = app.load("windows_fs", r.ROOT).check_key
    bundles = opt.with_materials and (incoming is not None or opt.registered)
    def material_rows():
        for line,row in rows:
            if row.get("krk_review"):
                decision=reading.parse(r,row)
                if not decision:
                    plan["gaps"].append(dict(line=line,reason="review_invalid_reading"))
                elif decision["files"] and not bundles:
                    plan["gaps"].append(dict(line=line,reason="reading_materials_not_requested"))
                else:
                    for key,digest in decision["files"]:
                        yield line,dict(local_path=key,sha256=digest)
            snapshot = source_snapshot(row)
            if snapshot and snapshot["state"]=="invalid":
                if opt.with_materials:
                    raise ValueError(f"invalid source snapshot metadata at line {line}")
                plan["gaps"].append(dict(line=line,reason="resolve_snapshot_scope"))
            elif snapshot:
                yield line,dict(local_path=snapshot["file"],sha256=snapshot["sha256"])
            else:
                yield line,row
            parts = intake.components(row)
            if parts is None:
                plan["gaps"].append(dict(line=line,reason="review_component_list"))
            elif parts and not bundles:
                plan["gaps"].append(dict(line=line,reason="components_not_requested"))
            elif parts:
                for key,digest in parts:
                    yield line,dict(local_path=key,sha256=digest)
        if plan.get("place_sources"):
            yield from place_references(r,app,files,standard,incoming,plan)
    selected, references = {}, {}
    def omission(line,row,reason):
        if not row.get("local_path") and not row.get("sha256","").strip():
            references[len(plan["gaps"])] = row
        plan["gaps"].append(dict(line=line,reason=reason))
    for line,row in material_rows():
        local = row.get("local_path", "")
        digest = row.get("sha256", "").strip().lower()
        locator = local or row.get("source_url_or_path", "")
        if not locator or (not local and "://" in locator):
            if locator or digest:
                omission(line,row,"review_local_reference")
            continue
        if not local and "originals" in Path(locator).parts:
            plan["gaps"].append(dict(line=line, reason="unregistered_original"))
            continue
        if locator in standard:
            if digest and standard[locator] != digest:
                plan["gaps"].append(dict(line=line, reason="standard_file_digest_conflict"))
            continue
        if not opt.with_materials:
            omission(line,row,"materials_not_requested")
            continue
        key = candidates.get(locator)
        if key is None:
            omission(line,row,"outside_inventory")
            continue
        if not re.fullmatch("[a-f0-9]{64}", digest):
            omission(line,row,"missing_or_invalid_sha256")
            continue
        parts = check_key(key)
        if (not key.isprintable() or key.startswith("~") or document(key)
                or Path(key).name.casefold() in TABLES or len(parts)>128):
            raise ValueError("unsafe or ambiguous material name")
        if key not in selected:
            raw = r.read(key, exact=True)
            selected[key] = dict(path=key, sha256=r.sha(raw), bytes=len(raw))
        if selected[key]["sha256"] != digest:
            raise ValueError(f"registered material digest mismatch at line {line}")
    if references:
        plan["gaps"] = material_gaps(plan["gaps"],references,standard,selected,candidates,
                                     bundles,app.load("relink",r.ROOT),intake)
    if plan["gaps"]:
        plan["warnings"].append("local_materials_incomplete")
    if opt.with_materials:
        # Prevent cross-platform aliases, including file/directory conflicts.
        known = {}
        for key in sorted(set(standard) | set(selected)):
            parts = key.split("/")
            for n in range(1,len(parts)+1):
                prefix = "/".join(parts[:n])
                entry = (prefix, n==len(parts))
                if known.setdefault(r.canonical(prefix), entry) != entry:
                    raise ValueError("ambiguous material destination")
        plan["materials"] = [selected[key] for key in sorted(selected)]
        plan["material_bytes"] = sum(item["bytes"] for item in selected.values())
        if incoming is not None:
            if set(incoming) != set(selected):
                raise ValueError("unregistered or unverified material in case package")
        else:
            plan["sha256"] = r.sha(json.dumps([str(r.ROOT),str(opt.directory),plan],sort_keys=True).encode())
    return plan


def run(args, r, app, *, cards_v2=True, recheck=None, on_publish=None):
    with ExitStack() as resources:
        return exchange(args,r,app,cards_v2,recheck,resources,on_publish)


def exchange(args,r,app,cards_v2,recheck,resources,on_publish):
    parser = argparse.ArgumentParser(prog="case")
    sub = parser.add_subparsers(dest="action", required=True)
    for cmd in ("inspect", "import", "export"):
        p = sub.add_parser(cmd, allow_abbrev=False)
        p.add_argument("directory", type=app.checked_path)
        p.add_argument("--json", action="store_true")
        p.add_argument("--with-materials", action="store_true",
                       help="include registered local copies with --json")
        p.add_argument("--place-sources", action="store_true",
                       help="also review local attachments pinned by place cards with --with-materials")
        if cmd == "export":
            p.add_argument("--parent-at",nargs=2,action="append",default=[],metavar=("LINE","A_OR_B"),
                           help="after reviewing the claim and source, identify the parent for a bare role in this export only")
            p.add_argument("--original-relations", action="store_true",
                           help="preserve the source direction and spelling in a separate export")
            p.add_argument("--registered", action="store_true",
                           help="also review digest-verified local_path files in nested groups")
            p.add_argument("--approve", metavar="SHA256", help="apply the reviewed materials or direction plan")
        if cmd == "import":
            p.add_argument("sha256")
    sub.add_parser("audit").add_argument("--json", action="store_true")
    check = sub.add_parser("readiness", allow_abbrev=False)
    check.add_argument("--json", action="store_true", required=True)
    check.add_argument("--discover", action="store_true")
    check.add_argument("--id")
    opt = parser.parse_args(args)
    if getattr(opt, "with_materials", False) and not opt.json:
        parser.error("--with-materials requires --json")
    if getattr(opt,"place_sources",False) and not opt.with_materials:
        parser.error("--place-sources requires --with-materials")
    if opt.action == "export":
        if opt.parent_at and (opt.original_relations or not opt.json):
            parser.error("use --parent-at only with --json and without --original-relations")
        if (opt.approve is not None and not opt.parent_at or opt.registered) and not opt.with_materials:
            parser.error("--approve requires a plan, --registered requires --with-materials")
    root = r.ROOT
    boundary = r.boundary
    if opt.action not in ("audit", "readiness"):
        other = opt.directory
        if root == other or root in other.parents or other in root.parents:
            raise ValueError("use separate case directories")
    def guard_output():
        if recheck is not None:
            recheck()
        target = other if opt.action=="export" else root
        if opt.action=="export":
            app.load("scratch",root).outside_cases(target,r)
        if app.load("skill_changes",root).protected_output(target,app):
            raise ValueError("keep output outside skill installation")
    if opt.action in ("import","export"):
        guard_output()
    if opt.action in ("audit", "export", "readiness"):
        app.check_folder(root)
        if r.read(app.MARK, exact=True) != app.manifest(r):
            raise ValueError("baseline changed")
        # End the read transaction before staging. Retain the same idle
        # connection through the final data_version and file identity checks.
        with resources.enter_context(closing(r.connect(r.DB))) as db:
            if opt.action == "readiness":
                return readiness(opt, db, r, app)
            if opt.action=="export":
                search=app.load("search_once",root)
                observations,unchanged=search.watch_export(db,r)
            db.execute("begin")
            with redirect_stdout(io.StringIO()):
                r.verify_snapshot(db, True)
            files = stored(db)
            if opt.action=="export" and any(document(k) for k in files):
                inventory_state = app.load("intake",root)._scan(r)
                foreign = other_roots(inventory_state["files"])
                if any(not foreign.isdisjoint(Path(k).parents) for k in files if document(k)):
                    raise ValueError("review overlapping cases before exporting documents")
            if opt.action=="export" and r.extended_format(db) and "search-log.csv" in files:
                files["search-log.csv"] = search.project(db,r,files,observations=observations)[0]
            counts = audit(files, boundary)
            if opt.action == "export":
                initial_relation = r.sha(files[RELATIONS])
                if opt.original_relations:
                    files[RELATIONS] = original_relations(db,files[RELATIONS],boundary,strict=True)
                    conversion = dict(original=True,corrected=0,reversed=0,agent_tasks=[])
                else:
                    parents = reviewed_parents(files,boundary,opt.parent_at) if opt.parent_at else None
                    files[RELATIONS],conversion = relationships(files[RELATIONS],boundary,parents=parents)
                audit(files,boundary)
                plan = material_plan(opt, r, app, files, r.revision(db),conversion=conversion)
                if opt.parent_at:
                    plan["source_relation_sha256"] = initial_relation
                    plan["sha256"] = r.sha(json.dumps(["reviewed-parent-v1",r.workspace_id(),str(other),plan],
                                                     sort_keys=True).encode())
            if opt.action == "audit" and opt.json:
                _,projection = relationships(files[RELATIONS],boundary)
                projection.update(projected=projection["corrected"],corrected=0,live_csv_changed=False)
                print(json.dumps(dict(schema=1, revision=r.revision(db), rows=counts,
                                      relationships=projection, **request_summary(files,boundary), **book_summary(files),
                                      references_valid=True, kinship_verified=False)))
            elif not opt.json:
                print("revision", r.revision(db), "references checked", counts)
            db.rollback()
        if opt.action == "audit":
            return
        target = other
    else:
        def read_source():
            files, counts, excluded, digest = scan(
                other, app.load, boundary, app.check_folder,
                inspect_json=opt.action == "inspect" and opt.json, package=opt.with_materials)
            if opt.with_materials:
                source = app.load("research", other)
                plan = material_plan(opt, source, app, files, None, incoming=excluded)
                excluded = []
                digest = r.sha(json.dumps(["case-import-materials-v1", str(other), str(root),
                                           digest, plan], sort_keys=True).encode())
            else:
                plan = material_plan(opt, r, app, files, None)
                if excluded:
                    plan["warnings"].append("excluded_files_not_imported")
            return files, counts, excluded, plan, digest
        files, counts, excluded, plan, digest = read_source()
        if opt.action == "inspect":
            if opt.json:
                print(json.dumps(dict(schema=1, sha256=digest, rows=counts, excluded=excluded,
                                      **request_summary(files,boundary), **book_summary(files),
                                      columns=column_report(files,boundary),importable=True,
                                      scope=plan["scope"] if opt.with_materials else "recognized_files_only",
                                      first_run_argv=(["case","import",str(other),digest,"--with-materials","--json",
                                                       *(["--place-sources"] if opt.place_sources else [])]
                                                      if opt.with_materials else ["start","--json","--into","NEW_DIRECTORY"]),
                                      review_exclusions=bool(excluded), warnings=plan["warnings"],
                                      relationships=plan["relationships"],
                                      gaps=plan["gaps"], materials=plan["materials"],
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
    guard_output()
    if shutil.disk_usage(target.parent).free <= 3 * 1024**3:
        raise ValueError("insufficient free disk")
    boundary["location"](target)
    if os.path.lexists(target) or any((p/app.MARK).exists() or (p/".research-store").exists()
                                     for p in target.parents):
        raise ValueError("use a new destination outside existing workspaces")
    if opt.with_materials or (opt.action=="export" and opt.parent_at):
        app.check_folder(target.parent)
        if opt.action == "export" and opt.approve is None:
            print(json.dumps(dict(plan, published=False), sort_keys=True))
            return
        if opt.action == "export" and opt.approve != plan["sha256"]:
            raise ValueError("export plan changed or digest not approved")
        if shutil.disk_usage(target.parent).free < 5*1024**3 + plan["material_bytes"] + sum(map(len,files.values())):
            raise ValueError("insufficient free disk for material exchange")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp)/"data"
        if opt.action == "import":
            new = app.load("research", stage)
            initial = files.copy()
            if opt.with_materials:
                source = app.load("research", other)
                for item in plan["materials"]:
                    key = item["path"]
                    if new.eligible(key):
                        initial[key] = checked_material(source, item)
            with redirect_stdout(io.StringIO() if opt.json else sys.stdout):
                app.initialize(new, initial)
                if cards_v2:
                    new.enable_search_cards()
            app.write_new(stage/app.MARK, app.manifest(new))
            if opt.with_materials:
                copy_materials(source, new, app, plan, initial)
                boundary["workspace"](stage)
                with closing(new.connect(new.DB)) as db, redirect_stdout(io.StringIO()):
                    new.verify(db, True)
                    plan["revision"] = new.revision(db)
            if read_source()[-1] != digest:
                raise ValueError("case changed during import")
        else:
            app.fresh(stage)
            for key, data in files.items():
                dest = stage/key
                dest.parent.mkdir(parents=True, exist_ok=True)
                app.write_new(dest, data)
            if plan["materials"]:
                copy_materials(r, app.load("research", stage), app, plan, files)
            if opt.parent_at:
                with closing(r.connect(r.DB)) as db, redirect_stdout(io.StringIO()):
                    db.execute("begin")
                    r.verify_snapshot(db,True)
                    if r.revision(db)!=plan["revision"] or r.sha(stored(db)[RELATIONS])!=initial_relation:
                        raise ValueError("review a fresh export")
                    db.check_paths()
        guard_output()
        boundary["location"](target)
        if opt.action=="export":
            if "search-log.csv" in files and boundary["read_private"](stage/"search-log.csv")!=files["search-log.csv"]:
                raise ValueError("export_verification_failed")
            unchanged()
        publish(stage, target)
        if on_publish is not None:
            on_publish(r.sha(files["search-log.csv"]) if "search-log.csv" in files else None)
    if opt.json:
        if opt.action == "import":
            plan.update(sha256=digest, excluded=excluded)
        print(json.dumps(dict(plan, published=True, rows=counts), sort_keys=True))
        return
    for warning in plan["warnings"]:
        print("warning:", warning)
    print(opt.action, "case files", len(files), "external materials require separate backup")
