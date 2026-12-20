"""Offline compatibility decisions. Never import or execute a discovered skill."""
import argparse
import csv
import hashlib
import io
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
        if not os.path.samestat(before,opened):
            raise ValueError("changed skill input")
        raw = stream.read(before.st_size+1)
        if len(raw)!=before.st_size or before.st_ctime_ns!=os.fstat(stream.fileno()).st_ctime_ns:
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


def inspect(root,r,app):
    known = contract()
    declared = None
    changed,missing,columns = [],[],{}
    affected = set()
    added = 0
    mode = "standalone"
    explicit = root is not None or "KRK_SKILL_ROOT" in os.environ
    if root is None:
        root = os.environ.get("KRK_SKILL_ROOT",Path.home()/".codex"/"skills"/app.RESEARCH_SKILL)
    root = Path(root)
    if explicit or os.path.lexists(root):
        try:
            if not root.is_absolute() or root!=root.resolve(strict=True) or not root.is_dir() or root.is_relative_to(r.ROOT):
                raise ValueError("invalid installation")
            mode = "compatible"
            for name,digest in known["files"].items():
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
                if hashlib.sha256(raw).hexdigest()==digest:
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
                    if (not required<=current or len(header)!=len(current) or "case_id" in current
                            or any(not h.strip() or h!=h.strip() for h in header)):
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
    if mode in ("disabled","review"):
        report["developer_alert"] = dict(urgent=mode=="disabled",code="KRK_SKILL_"+mode.upper(),
            kit=app.KIT_VERSION,skill=declared,baseline=known["version"],affected=sorted(affected),
            changed=len(changed),missing=len(missing),added=added,sent=False,
            issue_url="https://github.com/0xczFsdjNyW1cmUF0/kinship-research-kit/issues/new?template=compatibility.yml",
            requires_user_authorization=True)
    return report


def main(args,r,app,recheck):
    p = argparse.ArgumentParser(prog="project compat",allow_abbrev=False)
    p.add_argument("--json",required=True,action="store_true")
    p.add_argument("--skill-root")
    p.add_argument("--alert-out")
    p.add_argument("--brief",action="store_true")
    a = p.parse_args(args)
    report = inspect(a.skill_root,r,app)
    recheck()
    if a.alert_out and "developer_alert" in report:
        dest,_ = app.load("onboard",r.ROOT).checked_output(a.alert_out,r,app)
        app.write_new(dest,json.dumps(report["developer_alert"],sort_keys=True).encode())
    if a.brief:
        for key in ("changed","missing","columns"):
            report[key] = len(report[key])
    print(json.dumps(report,sort_keys=True))
    return 0 if report["full_integration"] else 2
