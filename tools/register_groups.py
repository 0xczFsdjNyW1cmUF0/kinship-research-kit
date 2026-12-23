"""Migrate register sets without merging cases, guessing missing data or copying scripts."""
from collections import Counter
from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile


RECEIPT = "register-groups.json"
RESERVE = 5 * 1024**3
MAX_GROUP = 128 * 1024**2


def require(ok, message="register migration changed, review a fresh plan"):
    if not ok:
        raise ValueError(message)


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def read_group(r, directory, names):
    remaining = MAX_GROUP
    files = {}
    for name in sorted(names):
        require(name in r.case_format["TABLES"])
        key = (Path(directory) / name).as_posix()
        raw = r.read(key, exact=True, limit=remaining)
        remaining -= len(raw)
        files[name] = raw
    return files


def historical(r, app, scan, entries, directory):
    groups = {g["directory"]:g for g in entries if g["mode"]=="case"}
    require(directory in groups and directory!="registers" and "registers" in groups,
            "select a separate complete historical case")
    active, old = groups["registers"], groups[directory]
    keys = ("person-register.csv","relationship-register.csv","claims-register.csv")
    require(all(active["rows"][k] and active["files"][k]==old["files"][k] for k in keys),
            "person, relationship or claim lineage differs")
    move = app.load("onboard_move",r.ROOT)
    index = app.load("local_index",r.ROOT)
    allowed = app.load("intake",r.ROOT).document_filter(r,app,index,move)
    root = move.root_of(directory)
    all_groups = app.load("register_sync",r.ROOT).groups_from_scan(r,scan)
    other = {move.root_of(group) for group in all_groups if group!=directory}
    # A nested collection remains isolated even if its register files are absent.
    for folder,names_in_folder in scan["names"].items():
        relative = folder.relative_to(r.ROOT)
        if relative==root or not relative.is_relative_to(root):
            continue
        if any(n.casefold()==".krk-collection.json" or n.casefold().endswith((".ged",".gedcom"))
               for n in names_in_folder):
            other.add(relative)
    require(root.parts and root not in other and not any(
        p.startswith(".") or p.casefold() in move.RESERVED | index.SKIP | {"before"} for p in root.parts),
        "ambiguous or protected historical root")

    def records(group):
        name = "artifact-register.csv"
        raw = read_group(r,group["directory"],[name])[name]
        require(r.sha(raw)==group["files"][name])
        return list(r.boundary["register_records"]("artifacts",raw))

    current = records(active)
    previous = {row["artifact_id"].strip():row for _,row in records(old)}
    rows = {row["artifact_id"].strip():row for _,row in current if row["source_title"].strip()
            and previous.get(row["artifact_id"].strip(),{}).get("source_title")==row["source_title"]}
    require(rows,"no common source identity")
    shared = {aid for group in app.load("link_repair",r.ROOT).shared(current)
              if group["review_source"] for aid in group["artifact_ids"]}
    links = app.load("relink",r.ROOT)
    module = app.load("link_sources",r.ROOT)
    names = {}
    screens = []
    for aid,row in rows.items():
        screens.extend(module.fragment_query(row)["screens"])
        for item in (row,previous[aid]):
            for ref in [item.get("local_path",""),*links.references(item.get("source_url_or_path",""))]:
                if ref:
                    names.setdefault(links.normalized(Path(ref).name),set()).add(aid)
    def priority(path):
        name = path.name.casefold()
        if links.normalized(name) in names or any(name.startswith(a) and name.endswith("."+b) for a,b in screens):
            return 0
        return 1 if path.suffix.casefold() in {".jsonl",".html",".htm"} else 2

    unsafe_names = 0
    candidates = []
    for key in scan["files"]:
        path = Path(key)
        if not path.is_relative_to(root) or not allowed(key):
            continue
        if any(parent in other and parent.is_relative_to(root) for parent in path.parents):
            continue
        try:
            r.events["text"](key,r.UNSAFE_CARD)
        except ValueError:
            unsafe_names += 1
            continue
        candidates.append((priority(path),key))
    sizes = {}
    for _,key in candidates:
        info = (r.ROOT/key).lstat()
        if not r.boundary["windows"]:
            try:
                r.boundary["restricted"](info)
            except ValueError:
                continue
        sizes[key] = info.st_size
    # Hash all eligible files independently of text extraction and hit limits.
    hashes = r.verified_digests([k for k,n in sizes.items() if 0<n<=MAX_GROUP],limit=MAX_GROUP)
    def inputs():
        for rank,key in sorted(candidates):
            if key not in hashes or rank>=2:
                continue
            ext = Path(key).suffix.casefold()
            if ext in {".png",".jpg",".jpeg"}:
                yield key,None
            elif ext in {".jsonl",".html",".htm"}:
                raw = r.read(key,exact=True,limit=sizes[key])
                require(r.sha(raw)==hashes[key])
                yield key,raw
    hits,stats = module.fragments(list(rows.values()),inputs(),app.load("onboard_text",r.ROOT),r.UNSAFE_CARD)
    diagnostics = links.digest_diagnostics(list(rows.values()),hashes)
    matched = {}
    def add(key,aid,basis):
        row = rows[aid]
        pin = row.get("sha256","").strip().lower()
        prior = previous[aid].get("sha256","").strip().lower()
        digest = hashes[key]
        conflict = aid in shared or aid in diagnostics or any(v and v!=digest for v in (prior,pin))
        state = "review_conflict" if conflict else "digest_match" if pin==digest else "review_candidate"
        matched.setdefault(key,{})[aid] = dict(basis=basis,state=state)
    pins, prior_pins = {}, {}
    for aid,row in rows.items():
        prior_pins.setdefault(previous[aid].get("sha256","").strip().lower(),[]).append(aid)
        pins.setdefault(row.get("sha256","").strip().lower(),[]).append(aid)
        for hit in hits.get(aid,[]):
            if hit["basis"] not in {"query_terms","post_mention"}:
                add(hit["file"],aid,hit["basis"])
    for key,digest in hashes.items():
        for aid in names.get(links.normalized(Path(key).name),()):
            add(key,aid,"filename")
        for aid in prior_pins.get(digest,()):
            add(key,aid,"historical_sha256")
        for aid in pins.get(digest,()):
            add(key,aid,"sha256")
    materials = [dict(path=k,bytes=sizes[k],sha256=hashes[k],matches=matched[k]) for k in sorted(matched)]
    return dict(directory=directory,common_sources=len(rows),materials=materials,
                unique_files=len({m["sha256"] for m in materials}),
                checked=len(hashes),unsafe_names=unsafe_names,unsafe_files=len(candidates)-len(sizes),
                outside_budget=len(sizes)-len(hashes),scan=stats,
                coverage_complete=False,register_modified=False)


def inspect(r, app, target, recheck, include, recover_from=None):
    recheck()
    sync = app.load("register_sync", r.ROOT)
    scan, existing, groups = sync.discover(r, app, include=include)
    require(groups, "no eligible register groups")
    fmt = r.case_format
    compat = app.load("skill_changes", r.ROOT)
    skill = compat.inspect(None, r, app)
    require(skill["mode"] in ("compatible", "standalone"), "check skill compatibility")
    instructions = app.load("agent_link", r.ROOT).inspect_instructions(r, app)
    require(not instructions["conflict"], "review local instructions")
    source = app.load("onboard", r.ROOT).source_id(r)
    revision = None
    active = None
    if existing:
        with closing(r.connect(r.DB)) as db:
            db.execute("begin")
            with redirect_stdout(io.StringIO()):
                r.verify_snapshot(db, True)
            revision = r.revision(db)
            active = r.case_format["stored"](db)
            if r.extended_format(db) and fmt["REQUIRED"].issubset(active):
                _, pending, _ = app.load("search_once", r.ROOT).project(db, r, active)
                require(not pending, "reconcile active search exports first")
    entries = []
    total = 0
    for ordinal, (directory, names) in enumerate(sorted(groups.items()), 1):
        files = read_group(r, directory, names)
        invalid, counts = [], {}
        for name,raw in files.items():
            total += len(raw)
            try:
                counts[name] = sum(1 for _ in r.boundary["register_records"](fmt["TABLES"][name], raw))
            except ValueError:
                invalid.append(name)
        missing = sorted(fmt["REQUIRED"].difference(files))
        valid = None
        if not invalid and not missing:
            try:
                fmt["audit"](files, r.boundary)
                valid = True
            except ValueError:
                valid = False
        mode = ("nonstandard" if invalid else "incomplete" if missing else
                "invalid_references" if valid is False else "case" if any(counts.values()) else "template")
        current = existing and directory == "registers"
        if current:
            require(files == {k:v for k,v in active.items() if k in fmt["TABLES"]},
                    "active registers differ from the store")
        # No user-controlled output directory names. Even identical sets stay separate.
        folder = "group-%04d" % ordinal
        entries.append(dict(directory=directory, destination=folder, active=current, mode=mode,
                            missing=missing, invalid=invalid, rows=counts, references_valid=valid,
                            files={name:r.sha(raw) for name,raw in files.items()}))
        del files
    recheck()
    result = dict(schema=1, source=source, source_revision=revision, bytes=total, groups=entries,
                  skill_sha256=r.sha(encode(skill)), policy_sha256=instructions["review_sha256"],
                  target_sha256=r.sha(str(target).encode()), counts=dict(Counter(x["mode"] for x in entries)),
                  scope="registers_only", excluded_groups=scan["excluded_groups"],
                  explicitly_included=sorted(include), history_transferred=False, materials_transferred=False,
                  kinship_verified=False, network_authorized=False)
    if recover_from is not None:
        history = historical(r,app,scan,entries,recover_from)
        result.update(historical_recovery=history,scope="registers_and_isolated_candidates",
                      materials_planned=history["unique_files"])
        result["bytes"] += sum(row["bytes"] for row in recovery_files(result).values())
    return result


def recovery_files(plan):
    return {row["sha256"]+".data":row for row in plan["historical_recovery"]["materials"]}


def write_groups(r, app, parent, plan):
    if "historical_recovery" in plan:
        folder = parent/"recovery"
        folder.mkdir(mode=0o700)
        app.check_folder(folder)
        for name,row in recovery_files(plan).items():
            raw = r.read(row["path"],exact=True,limit=row["bytes"])
            require(r.sha(raw)==row["sha256"])
            app.write_new(folder/name,raw)
    for group in plan["groups"]:
        folder = parent / group["destination"]
        files = read_group(r, group["directory"], group["files"])
        require({name:r.sha(raw) for name,raw in files.items()}==group["files"])
        require(shutil.disk_usage(parent).free >= RESERVE + sum(map(len, files.values())), "disk reserve")
        if group["references_valid"]:
            target = app.load("research", folder)
            with redirect_stdout(io.StringIO()):
                app.initialize(target, files)
                target.enable_search_cards()
            app.write_new(folder / app.MARK, app.manifest(target))
        else:
            # Preserve every unknown value as inert data. No fabricated rows or status.
            folder.mkdir(mode=0o700)
            app.check_folder(folder)
            for name, raw in files.items():
                app.write_new(folder / (name + ".data"), raw)
        del files


def identity(path):
    info = path.lstat()
    return [info.st_dev, info.st_ino]


def workspace_seal(target, app, group):
    root = target.ROOT
    metadata = {app.MARK, "AGENTS.md", "WORKLOG.md", "CHECKPOINT-DETAILS.md", "RESEARCH-PLAN.md"}
    require(set(os.listdir(root)) == metadata | {"registers", target.HOME.name, target.ARCH.name})
    for folder in (root/"registers", target.HOME, target.ARCH):
        app.check_folder(folder)
    require(set(os.listdir(root/"registers")) == set(group["files"]) | {"search-register.csv"})
    require(set(os.listdir(target.ARCH)) == {target.ZIP.name})
    family = set(os.listdir(target.HOME))
    require(target.DB.name in family and family <= {target.DB.name + s for s in ("","-shm","-wal")})
    target._sqlite_guard["check_family"](target.DB)
    wal = Path(str(target.DB)+"-wal")
    require(wal.name not in family or wal.lstat().st_size==0, "unfinished database writes")
    markers = {key:target.sha(target.read(key,exact=True,limit=1024**2))
               for key in metadata | {"registers/search-register.csv"}}
    require(target.read(app.MARK, exact=True) == app.manifest(target))
    with closing(target.connect(target.DB)) as db:
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            target.verify_snapshot(db, True)
        stored = target.case_format["stored"](db)
        require(target.extended_format(db) and target.case_format["audit"](stored, target.boundary)==group["rows"])
        require({k:target.sha(v) for k,v in stored.items()} == group["files"])
        require(all(target.read("registers/"+k, exact=True, limit=len(v))==v for k,v in stored.items()))
        revision = target.revision(db)
    return dict(revision=revision, markers=markers, database=identity(target.DB), archive=identity(target.ZIP))


def seal(r, app, parent, plan, *, published):
    app.check_folder(parent)
    names = {g["destination"] for g in plan["groups"]}
    if "historical_recovery" in plan:
        names.add("recovery")
        folder = parent/"recovery"
        app.check_folder(folder)
        expected = recovery_files(plan)
        require(set(os.listdir(folder))==set(expected))
        for name,row in expected.items():
            raw = r.boundary["read_private"](folder/name,limit=row["bytes"])
            require(r.sha(raw)==row["sha256"])
    if published:
        names.add(RECEIPT)
    require(set(os.listdir(parent)) == names)
    bindings = {}
    for group in plan["groups"]:
        folder = parent / group["destination"]
        app.check_folder(folder)
        before = identity(folder)
        target = app.load("research", folder)
        target.boundary["workspace"](folder)
        info = dict(folder=before)
        if group["references_valid"]:
            info.update(workspace_seal(target,app,group))
        else:
            require(set(os.listdir(folder)) == {k+".data" for k in group["files"]})
            for name, digest in group["files"].items():
                require(r.sha(target.read(name+".data", exact=True, limit=MAX_GROUP)) == digest)
        require(identity(folder)==before)
        bindings[group["destination"]] = info
    require(set(os.listdir(parent)) == names)
    return encode(dict(schema=1,plan=plan,container=identity(parent),created=bindings))


class SkillContractChanged(ValueError):
    """A pinned earlier receipt differs solely in the reviewed skill contract."""


def only_skill_changed(stored,expected):
    """Explain a refused receipt without accepting or updating any of its pins."""
    try:
        old = json.loads(stored)["plan"]["skill_sha256"]
    except (ValueError,TypeError,KeyError,RecursionError):
        return False
    if not isinstance(old,str) or not re.fullmatch("[0-9a-f]{64}",old):
        return False
    current = json.loads(expected)
    if current["plan"]["skill_sha256"]==old:
        return False
    current["plan"]["skill_sha256"] = old
    return encode(current)==stored


def verify_groups(r, app, parent, plan, pin):
    expected = seal(r, app, parent, plan, published=True)
    stored = r.boundary["read_private"](parent / RECEIPT, limit=len(expected))
    require(r.sha(stored)==pin,"receipt or isolated register group changed")
    if expected!=stored and only_skill_changed(stored,expected):
        raise SkillContractChanged("register receipt requires the original skill contract")
    require(expected==stored,"receipt or isolated register group changed")


def main(a, r, app, recheck):
    """One publish step, with a plan-bound, independently verifiable receipt."""
    external = app.load("materials", r.ROOT).external
    target = external(str(a.into), r, app, new=a.verify is None)
    require(not r.ROOT.is_relative_to(target)
            and not app.load("skill_changes", r.ROOT).protected_output(target, app))
    parent = target.parent.lstat()

    def guard():
        recheck()
        app.check_folder(target.parent)
        require(os.path.samestat(parent, target.parent.lstat()) and target.parent.resolve()==target.parent)
    plan = inspect(r, app, target, guard, a.include_group, a.recover_from)
    pin = r.sha(encode(plan))
    manual = sum(not x["references_valid"] for x in plan["groups"])
    report = dict(plan, plan_sha256=pin, review_groups=manual, ready=False, written=False,
                  registers_verified=False, next_action="review_group_boundaries_and_apply")
    recovery = plan.get("historical_recovery")
    if recovery:
        report["material_review_required"] = True
    receipt_pin = a.verify
    if a.apply is not None:
        require(pin == a.apply)
        require(shutil.disk_usage(target.parent).free >= RESERVE + plan["bytes"], "disk reserve")
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            stage = Path(tmp)/"groups"
            stage.mkdir(mode=0o700)
            app.check_folder(stage)
            write_groups(r, app, stage, plan)
            receipt = seal(r, app, stage, plan, published=False)
            receipt_pin = r.sha(receipt)
            app.write_new(stage / RECEIPT, receipt)
            verify_groups(r, app, stage, plan, receipt_pin)
            require(inspect(r, app, target, guard, a.include_group, a.recover_from) == plan)
            external(str(target), r, app, new=True)
            require(shutil.disk_usage(stage).free >= RESERVE, "disk reserve")
            guard()
            r.case_format["publish"](stage, target)
        report["written"] = True
    if a.apply is not None or a.verify is not None:
        try:
            verify_groups(r, app, target, plan, receipt_pin)
        except SkillContractChanged:
            if a.verify is None:
                raise
            guard()
            print(json.dumps(dict(schema=1,ready=False,registers_verified=False,written=False,
                error="skill_contract_changed",next_action="verify_with_original_skill_contract",
                network_authorized=False,kinship_verified=False),sort_keys=True))
            return 1
        guard()
        report.update(registers_verified=True, receipt_sha256=receipt_pin, ready=not manual and not recovery,
                      next_action="review_inert_groups" if manual else "select_one_case")
        if recovery:
            report.update(materials_transferred=bool(recovery["unique_files"]),
                          next_action="review_inert_groups_and_materials" if manual else "review_materials")
    print(json.dumps(report, sort_keys=True))
    return 2 if report["registers_verified"] and not report["ready"] else 0
