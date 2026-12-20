"""Offline optional capability discovery. The host owns consent and installation."""
import argparse
import json
import os
from pathlib import Path
import re


HELPERS = {
    "genealogy-analyzer": ({".ged",".gedcom"}, "check_tree_anomalies_on_copy", "skill-installer"),
    "pdf": ({".pdf"}, "inspect_page_layout_and_scans_locally", "host_catalog"),
    "spreadsheets": ({".xlsx",".xls",".ods"}, "inspect_nonregister_workbooks", "host_catalog"),
    "documents": ({".docx",".doc",".odt"}, "inspect_document_layout_locally", "host_catalog"),
}


def local(name,root,reader):
    home = Path(os.environ.get("CODEX_HOME",Path.home()/".codex"))
    for directory in (home/"skills",Path.home()/".agents"/"skills"):
        path = directory/name/"SKILL.md"
        if not directory.is_absolute() or path.is_relative_to(root):
            return "unknown"
        try:
            if not os.path.lexists(path):
                continue
            raw = reader.read(path).decode("utf-8-sig")
            if re.search(r"(?m)^name: *"+re.escape(name)+r" *\r?$",raw):
                return "installed"
            return "review_installation"
        except (ValueError,OSError,RuntimeError):
            return "review_installation"
    return "not_detected"


def inventory(suffixes,root,reader,available=None):
    rows = []
    for name,(extensions,reason,provider) in HELPERS.items():
        if not extensions.intersection(suffixes):
            continue
        status = "available" if available is not None and name in available else local(name,root,reader)
        if status=="not_detected":
            action = "verify_host_inventory" if available is None else "offer_after_source_review"
        elif status in ("installed","available"):
            action = "verify_before_use"
        else:
            action = "review_installation"
        row = dict(skill=name,purpose=reason,status=status,action=action,provider=provider)
        if action=="offer_after_source_review" and name=="genealogy-analyzer":
            row["source_to_review"] = "tamvodopad/claude-code-skill-genealogy-analyzer"
        rows.append(row)
    return dict(optional=True,skills=rows,network_authorized=False,installation_authorized=False,
                trust_granted=False,requires_explicit_consent=True,installed_by_kit=False)


def main(args,r,app,recheck):
    p = argparse.ArgumentParser(prog="project helpers",allow_abbrev=False)
    p.add_argument("--json",required=True,action="store_true")
    p.add_argument("--group")
    p.add_argument("--available",nargs="*",choices=tuple(HELPERS))
    a = p.parse_args(args)
    recheck()
    scan,existing,groups = app.load("register_sync",r.ROOT).discover(r,app)
    intake = app.load("intake",r.ROOT)
    if a.group is not None and not r.case_format["REQUIRED"].issubset(groups.get(a.group,())):
        raise ValueError("select a complete register group")
    if existing and a.group in (None,"registers"):
        scope = intake.scope(r,app)
        keys = scope["documents"] | scope["trees"]
    elif a.group is not None:
        intake.restrict(r,app,scan,a.group,existing)
        keys = scan["files"]
    elif len(groups)>1:
        print(json.dumps(dict(schema=1,skills=[],next_action="select_register_group",
                              network_authorized=False,installation_authorized=False)))
        return 2
    elif groups:
        intake.restrict(r,app,scan,next(iter(groups)),existing)
        keys = scan["files"]
    else:
        keys = {key for key in scan["files"] if "/" not in key}
    suffixes = {Path(key.removesuffix(".data") if key.startswith("imported-documents/") else key).suffix.casefold()
                for key in keys if not any(k.startswith(".") for k in Path(key).parts)}
    result = inventory(suffixes,r.ROOT,app.load("skill_changes",r.ROOT),a.available)
    recheck()
    print(json.dumps(dict(schema=1,**result),sort_keys=True))
    return 0
