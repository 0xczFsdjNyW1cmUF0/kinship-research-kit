"""Offline optional capability discovery. The host owns consent and installation."""
import argparse
import json
import os
from pathlib import Path
import re
import sys


HELPERS = {
    "genealogy-analyzer": ({".ged",".gedcom"}, "check_tree_anomalies_on_copy", "skill-installer"),
    "pdf": ({".pdf"}, "inspect_page_layout_and_scans_locally", "host_catalog"),
    "spreadsheets": ({".xlsx",".xls",".ods"}, "inspect_nonregister_workbooks", "host_catalog"),
    "documents": ({".docx",".doc",".odt"}, "inspect_document_layout_locally", "host_catalog"),
}


# The host runs its reviewed installation. Only process outcomes are accepted here.
ANALYZER_MODULES = frozenset("""
analyze_births analyze_marriages brick_walls cause_of_death check_first_child
check_nameday data_quality epidemic_detection find_namesakes generation_stats
godparent_network inbreeding longevity marriage_patterns migration_analysis
multiple_marriages name_trends occupation_analysis orphan_analysis patronymic_check
replacement_names sibling_analysis surname_analysis timeline_export tree_statistics
twin_detection validate_dates war_impact witness_analysis
""".split())


def analyzer_summary(unique_object):
    report=dict(schema=1,skill="genealogy-analyzer",complete=False,verified_by_kit=False,
                network_authorized=False,executed_by_kit=False)
    try:
        raw=sys.stdin.read(16385)
        if len(raw)>16384:
            raise ValueError
        data=json.loads(raw,object_pairs_hook=unique_object)
        if (not isinstance(data,dict) or data.keys()!={"schema","modules"}
                or type(data["schema"]) is not int or data["schema"]!=1):
            raise ValueError
        codes=data["modules"]
        if (not isinstance(codes,dict) or not codes.keys()<=ANALYZER_MODULES
                or not all(type(code) is int for code in codes.values())):
            raise ValueError
    except (ValueError,RecursionError):
        report.update(error="invalid_analyzer_report",next_action="check_module_names_and_exit_codes")
    else:
        missing=sorted(ANALYZER_MODULES-codes.keys())
        failed=sorted(key for key,code in codes.items() if code)
        report.update(missing=missing,failed=failed,passed=len(codes)-len(failed),
                      complete=not (missing or failed),
                      next_action="review_analyzer_failures" if missing or failed else "review_analyzer_findings")
    print(json.dumps(report,sort_keys=True))
    return 0 if report["complete"] else 2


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
        if name=="genealogy-analyzer":
            row.update(executed_by_kit=False,report_argv=["project","helpers","--analyzer-results-stdin","--json"])
        if action=="offer_after_source_review" and name=="genealogy-analyzer":
            row["source_to_review"] = "tamvodopad/claude-code-skill-genealogy-analyzer"
        rows.append(row)
    return dict(optional=True,skills=rows,network_authorized=False,installation_authorized=False,
                trust_granted=False,requires_explicit_consent=True,installed_by_kit=False)


def tree_check(a,r,app,recheck):
    """Match a host's reviewed evidence to the same working tree. Never run or attest the host."""
    from types import SimpleNamespace
    s=app.load("shift",r.ROOT)
    out=dict(schema=1,scope="working_tree_only",network_authorized=False,reused=False,
             executed_by_kit=False,verified_by_kit=False,identity_authenticated=False,
             complete=False,tree_write_authorized=False,external_report_in_backup=False)
    try:
        data=s.stdin(r,65536)
        keys={"schema","tree_sha256","method_sha256","conditions_sha256","modules","report"}
        s.require(type(data) is dict and data.keys()==keys and type(data["schema"]) is int and data["schema"]==2)
        path,digest=a.tree_check
        for key,pin in (("tree_sha256",digest),("method_sha256",a.method_sha256),
                        ("conditions_sha256",a.conditions_sha256)):
            s.require(re.fullmatch("[a-f0-9]{64}",pin) and data[key]==pin)
        codes=data["modules"]
        s.require(type(codes) is dict and codes.keys()==ANALYZER_MODULES
                  and all(type(n) is int and n==0 for n in codes.values()))
        evidence=data["report"]
        s.require(type(evidence) is dict and evidence.keys()=={"name","sha256"})
        r.events["text"](path,r.UNSAFE_CARD)
        s.require(path.startswith("gedcom-working/") and path.lower().endswith((".ged",".gedcom")))
        policy=app.load("agent_link",r.ROOT)
        skill=app.load("skill_changes",r.ROOT)
        context=skill.inspect(None,r,app)
        s.require(skill.allows_local(context))
        rules=policy.inspect_instructions(r,app)
        workspace=r.workspace_id()
        intake=app.load("intake",r.ROOT)
        def guard():
            recheck()
            s.require(workspace==r.workspace_id())
            policy.recheck_instructions(r,app,rules["review_sha256"])
            skill.recheck_contract(context,None,r,app)
        def tree():
            guard()
            s.require(path in intake.scope(r,app)["trees"])
            raw=r.read(path,exact=True)
            s.require(r.sha(raw)==digest)
            return raw
        fields=app.load("validate_gedcom",r.ROOT).validated_fields(tree())
        s.require(any(depth==0 and tag=="INDI" for depth,_,tag,_ in fields))
        visitor=SimpleNamespace(a=a,r=r,app=app,check=guard,extra=[])
        raw,stamp=s.Scratch(visitor).read(evidence["name"],evidence["sha256"])
        s.require(raw.strip())
        pin=r.sha(s.encode(["tree-check-v1",workspace,context,rules["review_sha256"],path,
                            a.reader,a.receipt,stamp,data]).encode())
        s.require(a.reuse_check is None or pin==a.reuse_check)
        for validate in visitor.extra:
            validate()
        tree()
        guard()
        out.update(complete=True,check_sha256=pin,reused=a.reuse_check is not None,passed=len(codes),
                   source="host_report",next_action="review_analyzer_findings")
        code=0
    except (OSError,ValueError,TypeError,KeyError,RecursionError):
        out.update(error="tree_check_not_reusable",next_action="review_inputs_and_run_analyzer_on_working_copy")
        code=2
    print(json.dumps(out,sort_keys=True))
    return code


def main(args,r,app,recheck):
    p = argparse.ArgumentParser(prog="project helpers",allow_abbrev=False)
    p.add_argument("--json",required=True,action="store_true")
    p.add_argument("--group")
    p.add_argument("--available",nargs="*",choices=tuple(HELPERS))
    p.add_argument("--analyzer-results-stdin",action="store_true",
                   help='summarize host exit codes only, e.g. {"schema":1,"modules":{"data_quality":0}}')
    p.add_argument("--tree-check",nargs=2,metavar=("WORKING_GEDCOM","SHA256"),
                   help="match a reviewed schema 2 host report from stdin to an exact working copy")
    p.add_argument("--method-sha256")
    p.add_argument("--conditions-sha256")
    p.add_argument("--scratch")
    p.add_argument("--receipt")
    p.add_argument("--reader")
    p.add_argument("--reuse-check",metavar="CHECK_SHA256")
    a = p.parse_args(args)
    recheck()
    required=(a.method_sha256,a.conditions_sha256,a.scratch,a.receipt,a.reader)
    if a.tree_check:
        if a.analyzer_results_stdin or a.group is not None or a.available is not None or not all(required):
            p.error("specify method, conditions and a reader scratch receipt for the tree check")
        return tree_check(a,r,app,recheck)
    if any(v is not None for v in (*required,a.reuse_check)):
        p.error("use --tree-check with host evidence")
    if a.analyzer_results_stdin:
        if a.group is not None or a.available is not None:
            p.error("keep analyzer results separate from discovery")
        return analyzer_summary(r.unique_object)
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
