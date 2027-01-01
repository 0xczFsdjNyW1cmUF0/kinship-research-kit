"""Offline compatibility decisions. Never import or execute a discovered skill."""
import argparse
import csv
from contextlib import ExitStack
import hashlib
import io
from itertools import zip_longest
import json
import os
from pathlib import Path
import re
import stat


# Only these existing, inert references may change in a newer release without
# a new review. Kit neither executes them nor interprets them as instructions.
REFERENCE_DATA = frozenset("references/"+name for name in (
    "changelog.md", "seed-sources.md", "regional-source-routes.md",
    "vgd-places.tsv", "vgd-territories.tsv", "vgd-regional-guides.md",
    "armenia-south-caucasus.md", "bessarabia-moldova.md", "black-sea-germans.md",
    "chechnya-deportation.md", "germany-forced-labour.md", "habsburg-galicia-bukovina.md",
    "kuban-black-sea-cossacks.md", "lithuania-belarus.md", "mennonites-russian-germans.md",
    "nobility-and-18c-press.md", "orenburg-chelyabinsk-verkhneuralsk.md",
    "regional-routes-mari-pavlodar-uzbekistan.md", "saint-petersburg-leningrad.md",
    "uaroots.md", "ww1-search.md", "yizkor-books.md"))


def contract():
    return json.loads(Path(__file__).with_name("skill_contract.json").read_bytes())


def select_contract(known, version):
    """Resolve one whole reviewed release, including files it did not yet have."""
    alternate = known["alternatives"].get(version)
    if not alternate:
        return known
    files = known["files"].copy()
    for key in alternate["absent"]:
        del files[key]
    files.update(alternate["overrides"])
    columns = {key:fields for key,fields in known["columns"].items() if key in files}
    return dict(known,version=version,revision=alternate["revision"],files=files,columns=columns)


def checkpoint_adapter(report):
    """Describe support for external collection separately from parsing a local file."""
    known=contract()
    base=report["baseline"]
    files=select_contract(known,base)["files"]
    required=("scripts/gwar.py","scripts/research_common.py")
    matching=(report["mode"] in ("compatible","data_compatible")
              and base in {known["version"],*known["alternatives"]}
              and all(name in files and files[name]==known["files"].get(name) for name in required))
    return dict(schema=1,adapter="gwar-v1",baseline=base,collector_matches=matching,
                local_validation=allows_local(report),network_authorized=False,
                collector_executed=False,required_collector=known["version"])


def allows_local(report):
    return report["mode"] in ("compatible","data_compatible","standalone")


def recheck_contract(previous,root,r,app):
    if inspect(root,r,app)!=previous:
        raise ValueError("skill changed during operation")


def version_only(raw, declared, known):
    """Changing exactly one version scalar must reproduce the pinned descriptor."""
    if not declared or declared.split(".")[0]!=known["version"].split(".")[0]:
        return False
    if any(len(part)>1 and part.startswith("0") for part in declared.split(".")):
        return False
    if tuple(map(int,declared.split(".")))<=tuple(map(int,known["version"].split("."))):
        return False
    pattern = rb'(?m)^  version: "'+re.escape(declared.encode())+rb'"$'
    replacement = b'  version: "'+known["version"].encode()+b'"'
    normalized,count = re.subn(pattern,replacement,raw,count=1)
    return count==1 and hashlib.sha256(normalized).hexdigest()==known["files"]["SKILL.md"]


def reference(known, raw, declared):
    """Keep earlier patch lines usable only against their own reviewed descriptor."""
    if declared and declared!=known["version"] and declared not in known["alternatives"]:
        base = declared.rsplit(".",1)[0]+".0"
        if base in known["alternatives"]:
            previous = select_contract(known,base)
            if version_only(raw,declared,previous):
                return previous
    return select_contract(known,declared)


def read(path):
    if path.resolve(strict=True)!=path:
        raise ValueError("linked skill input")
    flags = os.O_RDONLY | (os.O_BINARY if os.name=="nt" else os.O_NOFOLLOW | os.O_NONBLOCK)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_size>8*1024**2:
        raise ValueError("unsafe skill input")
    with os.fdopen(os.open(path,flags),"rb") as stream:
        opened = os.fstat(stream.fileno())
        # Path and handle timestamps can have different meanings on Windows.
        # Compare each with its own prior sample, including the path after read.
        def signature(info):
            return (info.st_dev,info.st_ino,info.st_mode,info.st_size,info.st_nlink,
                    info.st_mtime_ns,info.st_ctime_ns)
        if (not os.path.samestat(before,opened) or opened.st_nlink!=1
                or opened.st_size!=before.st_size or not stat.S_ISREG(opened.st_mode)):
            raise ValueError("changed skill input")
        raw = stream.read(before.st_size+1)
        if (len(raw)!=before.st_size or signature(opened)!=signature(os.fstat(stream.fileno()))
                or signature(before)!=signature(path.lstat()) or path.resolve(strict=True)!=path):
            raise ValueError("changed skill input")
    return raw


def read_optional(path):
    try:
        return read(path)
    except FileNotFoundError:
        return None


def area(name):
    if name=="assets/book-coverage.csv":
        return "coverage"
    if name=="scripts/register_edit.py":
        return "registers"
    if name in ("assets/request-register.csv","references/correspondence.md"):
        return "correspondence"
    if name in ("assets/report.template.html","references/reporting.md",
                "scripts/build_pdf.py","scripts/report_maps.py"):
        return "reporting"
    if name.startswith("assets/") and name.endswith(".csv"):
        return "registers"
    if name.endswith(("build_register_db.py","register-sqlite.md")):
        return "sqlite"
    if name.endswith(("coverage_view.py","coverage_checklist.py","coverage_checkpoint.py",
                      "coverage-checkpoint.md")):
        return "coverage"
    if "gedcom" in name:
        return "tree"
    if name.endswith(("audit_evidence.py","chronology.py")):
        return "audit"
    if name.endswith(("browser-and-captcha.md","privacy-and-safety.md","research-coordination.md")):
        return "policy"
    return "method" if not name.startswith("scripts/") else "scripts"


def installation(root, app):
    if root is None:
        root = os.environ.get("KRK_SKILL_ROOT",Path.home()/".codex"/"skills"/app.RESEARCH_SKILL)
    return Path(root)


def overlaps(path, other):
    return path.is_relative_to(other) or other.is_relative_to(path)


def protected_output(path,app,selected=None):
    roots = {installation(selected,app),installation(None,app),
             Path.home()/".codex"/"skills"/app.RESEARCH_SKILL}
    return any(overlaps(path,root) for root in roots)


def _identity(info):
    return (info.st_dev,info.st_ino,info.st_mode,info.st_size,info.st_nlink,
            info.st_mtime_ns,info.st_ctime_ns)


def _tree(files):
    """Compile names only. A check never reuses any observed file metadata or bytes."""
    tree = {"assets":{},"references":{},"scripts":{}}
    for path,pin in files.items():
        parts = path.split("/")
        if (any(p in ("",".","..") or "\\" in p for p in parts)
                or path!="SKILL.md" and (len(parts)<2 or parts[0] not in ("assets","references","scripts"))):
            raise ValueError("invalid skill manifest")
        branch = tree
        for part in parts[:-1]:
            branch = branch.setdefault(part,{})
        branch[parts[-1]] = pin
    return tree


class _UnlistedDirectory(Exception):
    """Delegate unusual layouts to the general, bounded-handle inspector."""


def _matches_tree(path,tree,check_version):
    """Read the whole approved release through pinned directories on POSIX."""
    if not path.is_absolute() or path.resolve(strict=True)!=path:
        return False
    flags = os.O_RDONLY|os.O_NOFOLLOW
    nodes = []
    with ExitStack() as stack:
        def entry(parent,key):
            return os.stat(key,dir_fd=parent,follow_symlinks=False)

        def directory(parent,key,expected,before):
            if not stat.S_ISDIR(before.st_mode):
                raise ValueError("changed skill directory")
            access = (getattr(os,"O_PATH",0) or getattr(os,"O_SEARCH",0)) if parent is None else 0
            fd = os.open(key,flags|os.O_DIRECTORY|access,dir_fd=parent)
            stack.callback(os.close,fd)
            if _identity(os.fstat(fd))!=_identity(before):
                raise ValueError("changed skill directory")
            nodes.append((parent,key,_identity(before)))
            # The root can contain unrelated docs and VCS files. The three
            # contract directories must also be checked for new entries.
            if parent is not None:
                for name in set(os.listdir(fd))-expected.keys():
                    info = entry(fd,name)
                    if not stat.S_ISDIR(info.st_mode):
                        raise ValueError("added skill input")
                    if name!="__pycache__":
                        raise _UnlistedDirectory
                    nodes.append((fd,name,_identity(info)))
            for name,pin in expected.items():
                try:
                    info = entry(fd,name)
                except FileNotFoundError:
                    if pin=={}:
                        continue
                    raise
                if isinstance(pin,dict):
                    directory(fd,name,pin,info)
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>8*1024**2:
                    raise ValueError("unsafe skill input")
                identity = _identity(info)
                src = os.open(name,flags|os.O_NONBLOCK,dir_fd=fd)
                try:
                    if _identity(os.fstat(src))!=identity:
                        raise ValueError("changed skill input")
                    raw = os.read(src,info.st_size+1)
                    if (len(raw)!=info.st_size or hashlib.sha256(raw).hexdigest()!=pin
                            or _identity(os.fstat(src))!=identity):
                        raise ValueError("changed skill input")
                    if parent is None and name=="SKILL.md" and not check_version(raw):
                        raise ValueError("unrecognized skill version")
                finally:
                    os.close(src)
                nodes.append((fd,name,identity))

        directory(None,path,tree,entry(None,path))
        # Catch replacement, relinking and a late edit during a different read.
        return (all(_identity(entry(fd,name))==observed for fd,name,observed in reversed(nodes))
                and path.resolve(strict=True)==path)


def reviewed(root,r,app):
    """One compatibility decision plus a fresh, content-checked comparison for each guard."""
    known = contract()
    location = installation(root,app)
    info = _inspect(root,r,app,known)
    if os.name!="posix" or info["mode"]!="compatible":
        return info,lambda: inspect(root,r,app)==info
    tree = _tree(select_contract(known,info["baseline"])["files"])
    prior = json.loads(json.dumps(info))

    def version(raw):
        return app.load("preflight",r.ROOT).declared_version(raw)==prior["version"]

    def unchanged():
        try:
            return (prior==info and app.KIT_VERSION==prior["kit_version"]
                    and installation(root,app)==location and not overlaps(location,r.ROOT)
                    and contract()==known and _matches_tree(location,tree,version))
        except _UnlistedDirectory:
            return inspect(root,r,app)==prior
        except (OSError,ValueError,RuntimeError,OverflowError):
            return False
    return info,unchanged


def inspect(root,r,app):
    return _inspect(root,r,app,contract())


def _inspect(root,r,app,known):
    declared = None
    changed,missing,columns = [],[],{}
    affected = set()
    added = 0
    mode = "standalone"
    explicit = root is not None or "KRK_SKILL_ROOT" in os.environ
    root = installation(root,app)
    if explicit or os.path.lexists(root):
        try:
            if not root.is_absolute() or root!=root.resolve(strict=True) or not root.is_dir() or overlaps(root,r.ROOT):
                raise ValueError("invalid installation")
            mode = "compatible"
            descriptor = read_optional(root/"SKILL.md")
            if descriptor is not None:
                declared = app.load("preflight",r.ROOT).declared_version(descriptor)
                known = reference(known,descriptor,declared)
            compatible_data = version_only(descriptor,declared,known)
            observed = {}
            for name,expected in known["files"].items():
                raw = descriptor if name=="SKILL.md" else read_optional(root/name)
                if raw is None:
                    missing.append(name)
                    affected.add(area(name))
                    if name=="SKILL.md" or (name in known["columns"] and name!="assets/request-register.csv"):
                        mode = "disabled"
                    continue
                observed[name] = hashlib.sha256(raw).hexdigest()
                if observed[name]==expected:
                    continue
                changed.append(name)
                affected.add(area(name))
                if name!="SKILL.md" and compatible_data:
                    compatible_data = (name in REFERENCE_DATA and b"\0" not in raw
                                       and bool(raw.decode("utf-8-sig").strip()))
                if name in known["columns"]:
                    header = next(csv.reader(io.StringIO(raw.decode("utf-8-sig")),strict=True),[])
                    previous = set(known["columns"][name])
                    if name=="assets/book-coverage.csv":
                        required = previous
                    else:
                        kind = ("requests" if name=="assets/request-register.csv"
                                else r.case_format["TABLES"][Path(name).name])
                        required = set(r.boundary["FIELDS"][kind].split())
                    current = set(header)
                    columns[name] = dict(added=len(current-previous),removed=sorted(previous-current),
                                         missing_required=sorted(required-current))
                    normalized = {h.casefold() for h in header}
                    if (not required<=current or len(header)!=len(normalized) or "case_id" in normalized
                            or any(not h.strip() or h!=h.strip() or "\0" in h for h in header)):
                        mode = "disabled"
            for folder in ("assets","scripts","references"):
                base = root/folder
                pending = [base] if os.path.lexists(base) else []
                while pending:
                    directory = pending.pop()
                    if directory.resolve(strict=True)!=directory:
                        raise ValueError("linked directory")
                    for path in directory.iterdir():
                        name = path.relative_to(root).as_posix()
                        if path.is_symlink() or path.resolve(strict=True)!=path:
                            raise ValueError("linked input")
                        if path.is_dir():
                            if path.name!="__pycache__":
                                pending.append(path)
                        elif name not in known["files"]:
                            added += 1
                            affected.add(area(name))
            if not declared or len(declared)>32:
                declared = None
                mode = "disabled"
            if mode=="compatible" and (changed or missing or added or declared!=known["version"]):
                mode = "data_compatible" if compatible_data and not missing and not added else "review"
        except (ValueError,OSError,RuntimeError,csv.Error,OverflowError):
            mode = "disabled"
            affected.add("installation")
    report = dict(schema=1,kit_version=app.KIT_VERSION,version=declared,baseline=known["version"],
                  mode=mode,full_integration=mode=="compatible",affected=sorted(affected),columns=columns,
                  changed=changed,missing=missing,added_files=added,network_authorized=False,
                  remote_freshness="unknown",trust_granted=False,
                  next_action={"standalone":"use_local_tools","compatible":"check_case","data_compatible":"check_case",
                               "review":"review_changed_skill_before_exchange",
                               "disabled":"stop_integration_notify_owner"}[mode])
    target = known["version"]
    relation = "absent" if mode=="standalone" else "unknown"
    if declared:
        installed = tuple(map(int,declared.split(".")))
        required = tuple(map(int,target.split(".")))
        relation = "exact" if declared==target else "older" if installed<required else "newer" if installed>required else "different"
    report.update(version_relation=relation,required_revision=known["revision"],
                  required_tag="v"+target,update_required=relation=="older")
    if mode=="data_compatible":
        # Include the observed content in every session/review comparison. A
        # second edit to the same filenames must invalidate an earlier visit.
        report.update(integration_paused=False, compatibility_basis="version_and_reference_data_only",
                      observed_sha256=hashlib.sha256(json.dumps(observed,sort_keys=True).encode()).hexdigest(),
                      agent_action=dict(action="continue_local_data_review_skill_separately",
                                        automatic_downgrade=False, network_authorized=False))
        return report
    if relation in {"older","newer","absent"}:
        report["agent_action"] = dict(
            action={"older":"update_to_pinned_skill","newer":"review_newer_skill_contract",
                    "absent":"install_pinned_skill_for_integration"}[relation],
            version=target,revision=known["revision"],automatic_downgrade=False,
            owner_consent_required=True,network_authorized=False,
            before_kit=["preserve_original_installation_and_case","stage_exact_release_outside_workspace",
                        "check_candidate_contract","verify_independent_backup_including_materials",
                        "pin_original_case_export","review_skill_migrations_on_copy",
                        "restore_to_fresh_copy","check_standard_exports_with_roundtrip",
                        "audit_registers_and_rebuild_skill_snapshot_if_used",
                        "select_verified_installation_for_session","repeat_project_open"])
        if relation=="older" and "installation" not in affected:
            report["next_action"] = "update_to_pinned_skill_before_kit"
    if mode in ("disabled","review"):
        report["developer_alert"] = dict(urgent=mode=="disabled",code="KRK_SKILL_"+mode.upper(),
            kit=app.KIT_VERSION,skill=declared,baseline=known["version"],affected=sorted(affected),
            changed=len(changed),missing=len(missing),added=added,sent=False,
            issue_url="https://github.com/0xczFsdjNyW1cmUF0/kinship-research-kit/issues/new?template=compatibility.yml",
            requires_user_authorization=True)
    if relation=="newer":
        critical = mode=="disabled"
        report["integration_paused"] = True
        report["temporary_downgrade"] = dict(
            offer="now" if critical else "if_incompatibility_confirmed",
            choices=["continue_newer_skill_without_kit","use_pinned_skill_temporarily"],
            target=target,revision=known["revision"],owner_consent_required=True,
            automatic=False,replace_in_place=False,original_case_writable=False,
            risks=["newer_fields_may_be_lost","newer_workflows_may_be_unavailable"],
            checks=["preserve_current_installation","verify_independent_backup_including_materials",
                    "verify_separate_pinned_installation","migrate_copy_only_if_lossless",
                    "restore_to_fresh_copy","check_standard_exports_with_roundtrip",
                    "audit_and_compare_roundtrip","rebuild_skill_sqlite","recheck_kit_compatibility"],
            return_when="updated_kit_accepts_original_skill_and_reconciled_case")
        report["next_action"] = "stop_integration_notify_owner" if critical else "review_newer_skill_contract"
        report["agent_action"] = dict(action="pause_kit_continue_skill",automatic_downgrade=False,
            preserve_skill=True,network_authorized=False,diagnostics_available=True,
            issue_required=critical,issue_after_reproduction=True,owner_consent_required=True,
            next_steps=["preserve_case","review_affected_components","notify_owner",
                        "prepare_sanitized_issue_if_incompatible","check_access_and_duplicates_before_filing"])
    return report


def issue(report):
    """Fixed fields only. Never interpolate workspace names, free text or logs."""
    alert = report["developer_alert"]
    return dict(repository="0xczFsdjNyW1cmUF0/kinship-research-kit",
                title="[Compatibility] Kit {} and skill {} ({})".format(
                    alert["kit"],alert["skill"],alert["code"]),
                body="\n".join(["Expected skill: "+alert["baseline"],
                    "Changed components: "+", ".join(alert["affected"]),
                    "Changed / missing / added: {changed} / {missing} / {added}".format(**alert),
                    "Kit integration paused. The skill installation was left unchanged.",
                    "Before filing, add a reproducible example without any private data."]),
                sent=False,requires_user_authorization=True,network_authorized=False)


def roundtrip(args, protected, r, app):
    """Compare standard exports only. Never invoke a migration or grant trust."""
    before, pin, migrated, restored = args
    result = dict(verified=False, scope="standard_case_exports", external_materials_verified=False,
                  skill_migration_executed=False, next_action="use_separate_exports")
    paths = []
    exports = []
    try:
        for value in (before, migrated, restored):
            path = app.checked_path(value)
            if any(overlaps(path, other) for other in protected + paths):
                return result
            paths.append(path)
        for label, path in zip(("original","migrated","rollback"), paths):
            result["next_action"] = "review_"+label+"_export"
            files, _, excluded, digest = r.case_format["scan"](path, app.load, r.boundary, app.check_folder)
            if excluded:
                result.update(next_action="review_excluded_files", export=label, excluded=len(excluded))
                return result
            if label=="original" and digest!=pin:
                result["next_action"] = "review_original_pin"
                return result
            exports.append(files)
            result[label+"_sha256"] = digest
    except (ValueError, OSError, RuntimeError, OverflowError):
        return result
    original, updated, rollback = exports
    result["next_action"] = "review_migration_changes"
    if original.keys()!=updated.keys():
        return result
    for name, raw in original.items():
        if raw==updated[name]:
            continue
        kind = r.case_format["TABLES"].get(name)
        if not kind:
            return result
        if kind=="relations":
            canonical,summary = r.case_format["relationships"](raw,r.boundary)
            if canonical==updated[name]:
                result["relationships"] = summary
                continue
        headers = r.case_format["headers"]
        previous = headers(raw)
        original_fields = set(previous)
        if [key for key in headers(updated[name]) if key in original_fields]!=previous:
            return result
        # Additional fields are allowed. Preserve original values and row order,
        # including repeated claims in the optional history register.
        records = r.boundary["register_records"]
        for old, new in zip_longest(records(kind,raw),records(kind,updated[name])):
            if old is None or new is None or any(old[1][key]!=new[1][key] for key in previous):
                return result
    if original!=rollback or result["rollback_sha256"]!=pin:
        result["next_action"] = "review_rollback_changes"
        return result
    result["next_action"] = "review_changed_exports"
    try:
        for label,path,expected in zip(("original","migrated","rollback"),paths,exports):
            files,_,excluded,digest = r.case_format["scan"](app.checked_path(path),app.load,r.boundary,app.check_folder)
            if excluded or digest!=result[label+"_sha256"] or files!=expected:
                return result
    except (ValueError,OSError,RuntimeError,OverflowError):
        return result
    result.update(verified=True, next_action="review_verified_exports")
    return result


def main(args,r,app,recheck):
    p = argparse.ArgumentParser(prog="project compat",allow_abbrev=False)
    p.add_argument("--json",required=True,action="store_true")
    p.add_argument("--skill-root")
    p.add_argument("--alert-out")
    p.add_argument("--candidate")
    p.add_argument("--roundtrip",nargs=4,metavar=("BEFORE","SHA256","MIGRATED","RESTORED"))
    p.add_argument("--issue-out")
    p.add_argument("--brief",action="store_true")
    a = p.parse_args(args)
    report = inspect(a.skill_root,r,app)
    initial = report.copy()
    staged = None
    protected = [r.ROOT,installation(a.skill_root,app).resolve(),installation(None,app).resolve(),
                 Path.home()/".codex"/"skills"/app.RESEARCH_SKILL]
    if a.candidate is not None:
        candidate = Path(a.candidate).resolve()
        if any(overlaps(candidate,path) for path in protected):
            report["candidate"] = dict(version=None,mode="disabled",contract_matches=False,
                                       active=False,next_action="stage_separate_candidate")
        else:
            staged = inspect(a.candidate,r,app)
            report["candidate"] = dict(version=staged["version"],mode=staged["mode"],
                contract_matches=staged["full_integration"],active=False,
                next_action="review_skill_migrations_on_copy" if staged["full_integration"] else "reject_candidate")
        protected.append(candidate)
    if a.roundtrip:
        if a.alert_out or a.issue_out:
            p.error("--roundtrip is read-only")
        report["roundtrip"] = roundtrip(a.roundtrip,protected,r,app)
        if not report["roundtrip"]["verified"]:
            report["next_action"] = report["roundtrip"]["next_action"]
    destinations = {}
    for output in (a.issue_out,a.alert_out):
        if output is not None:
            dest,_ = app.load("onboard",r.ROOT).checked_output(output,r,app)
            if dest in destinations.values() or any(overlaps(dest,path) for path in protected):
                raise ValueError("use distinct outputs outside installations")
            destinations[output] = dest
    recheck()
    recheck_contract(initial,a.skill_root,r,app)
    if staged is not None:
        recheck_contract(staged,a.candidate,r,app)
    if a.issue_out:
        if report["version_relation"]!="newer" or report["mode"] not in ("review","disabled"):
            raise ValueError("no newer skill compatibility issue")
        dest = destinations[a.issue_out]
        app.write_new(dest,json.dumps(issue(report),sort_keys=True).encode())
        report["issue_draft_created"] = True
    if a.alert_out and "developer_alert" in report:
        dest = destinations[a.alert_out]
        app.write_new(dest,json.dumps(report["developer_alert"],sort_keys=True).encode())
    if a.brief:
        for key in ("changed","missing","columns"):
            report[key] = len(report[key])
    print(json.dumps(report,sort_keys=True))
    return 0 if (report["mode"] in ("compatible","data_compatible")
                 and (a.candidate is None or report["candidate"]["contract_matches"])
                 and (not a.roundtrip or report["roundtrip"]["verified"])) else 2
