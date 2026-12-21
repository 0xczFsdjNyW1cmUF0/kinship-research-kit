"""Offline compatibility decisions. Never import or execute a discovered skill."""
import argparse
import csv
import hashlib
import io
from itertools import zip_longest
import json
import os
from pathlib import Path
import stat


def contract():
    return json.loads(Path(__file__).with_name("skill_contract.json").read_bytes())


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


def area(name):
    if name.startswith("assets/") and name.endswith(".csv"):
        return "registers"
    if name.endswith(("build_register_db.py","register-sqlite.md")):
        return "sqlite"
    if name.endswith(("coverage_view.py","coverage_checklist.py")):
        return "coverage"
    if "gedcom" in name:
        return "tree"
    if name.endswith("audit_evidence.py"):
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


def inspect(root,r,app):
    known = contract()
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
            # Select one complete manifest before comparing any other files.
            # Never accept a mix of individually known hashes across releases.
            files = known["files"]
            for name in sorted(files,key=lambda name:name!="SKILL.md"):
                try:
                    raw = read(root/name)
                except FileNotFoundError:
                    missing.append(name)
                    affected.add(area(name))
                    if name in known["columns"] or name=="SKILL.md":
                        mode = "disabled"
                    continue
                if name=="SKILL.md":
                    declared = app.load("preflight",r.ROOT).declared_version(raw)
                    alternate = known["alternatives"].get(declared)
                    if alternate:
                        known.update(version=declared,revision=alternate["revision"])
                        files.update(alternate["overrides"])
                if hashlib.sha256(raw).hexdigest()==files[name]:
                    continue
                changed.append(name)
                affected.add(area(name))
                if name in known["columns"]:
                    header = next(csv.reader(io.StringIO(raw.decode("utf-8-sig")),strict=True),[])
                    kind = r.case_format["TABLES"][Path(name).name]
                    required = set(r.boundary["FIELDS"][kind].split())
                    previous = set(known["columns"][name])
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
                mode = "review"
        except (ValueError,OSError,RuntimeError,csv.Error,OverflowError):
            mode = "disabled"
            affected.add("installation")
    report = dict(schema=1,kit_version=app.KIT_VERSION,version=declared,baseline=known["version"],
                  mode=mode,full_integration=mode=="compatible",affected=sorted(affected),columns=columns,
                  changed=changed,missing=missing,added_files=added,network_authorized=False,
                  remote_freshness="unknown",trust_granted=False,
                  next_action={"standalone":"use_local_tools","compatible":"check_case",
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
    return 0 if (report["full_integration"]
                 and (a.candidate is None or report["candidate"]["contract_matches"])
                 and (not a.roundtrip or report["roundtrip"]["verified"])) else 2
