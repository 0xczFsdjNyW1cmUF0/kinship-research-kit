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


def inspect(r, app, target, recheck, include):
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
    return result


def write_groups(r, app, parent, plan):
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
    plan = inspect(r, app, target, guard, a.include_group)
    pin = r.sha(encode(plan))
    manual = sum(not x["references_valid"] for x in plan["groups"])
    report = dict(plan, plan_sha256=pin, review_groups=manual, ready=False, written=False,
                  registers_verified=False, next_action="review_group_boundaries_and_apply")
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
            require(inspect(r, app, target, guard, a.include_group) == plan)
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
        report.update(registers_verified=True, receipt_sha256=receipt_pin, ready=not manual,
                      next_action="review_inert_groups" if manual else "select_one_case")
    print(json.dumps(report, sort_keys=True))
    return 2 if report["registers_verified"] and manual else 0
