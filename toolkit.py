"""Private offline research workspace. Run with python3 -IB toolkit.py."""
import argparse
from contextlib import ExitStack, closing, redirect_stderr
from types import SimpleNamespace
import hashlib
import io
from functools import lru_cache
import importlib.machinery
import importlib.util
import json
import os
if os.name == 'posix':
    import pwd
from pathlib import Path
import runpy
import shutil
import secrets
import sqlite3
import stat
import sys
import subprocess
import zipfile


def offline(event, args):
    if event.startswith("socket."):
        raise PermissionError("network disabled")
    if event=="krk.offline_guard" and len(args)==2 and args[0] is offline:
        args[1].append(True)


sys.addaudithook(offline)
os.umask(0o077)
CODE = Path(__file__).resolve().parent
TOOLS = CODE / "tools"
KIT_VERSION = "0.1.0-rc.6"
CASE_FORMATS = tuple(f"1.{minor}.0" for minor in range(79,94))
RESEARCH_SKILL = "ex-ussr-kinship-research"
MARK = ".toolkit-v1"
GUARD = ".research-ui-guard"


@lru_cache(maxsize=24)
def _program(path,source):
    # No module globals, case bytes or decisions are shared. Re-read the
    # trusted source itself on every load instead of trusting pyc metadata.
    return compile(source,path,"exec",dont_inherit=True)


class ToolLoader(importlib.machinery.SourceFileLoader):
    def get_code(self,fullname):
        path=self.get_filename(fullname)
        return _program(path,self.get_data(path))


def load(name, root):
    if not name.isidentifier():
        raise ValueError("invalid toolkit module")
    path=TOOLS / (name + ".py")
    spec = importlib.util.spec_from_file_location(name,path,loader=ToolLoader(name,str(path)))
    module = importlib.util.module_from_spec(spec)
    module.WORKSPACE = root
    if name in ("research","local_index"):
        module._guarded_dependencies=_guarded_dependencies
    spec.loader.exec_module(module)
    return module


def _guarded_dependencies():
    # A Python audit hook remains attached for the interpreter's lifetime.
    # Require the CLI's actual live hook, never a flag carried in workspace data.
    proof=[]
    sys.audit("krk.offline_guard",offline,proof)
    if proof!=[True]:
        raise PermissionError("offline guard unavailable")
    return vars(load("private_sqlite",CODE)),vars(load("boundary",CODE))


boundary = {} if sys.argv[1:2] in (["doctor"], ["versions"]) else vars(load("boundary",CODE))


def checked_path(text):
    if os.name == "nt" and Path(text).drive and not Path(text).is_absolute():
        raise ValueError("ambiguous drive-relative path")
    p = Path(text).absolute()
    if boundary["windows"]:
        boundary["windows"]["local_path"](p)
    for item in (p,*p.parents):
        if not item.exists():
            continue
        if item.samefile(CODE) or (item.name and item.name not in os.listdir(item.parent)):
            raise ValueError("use exact component names outside the software")
    if p != p.resolve() or p == CODE or CODE in p.parents:
        raise ValueError("use a separate, canonical location outside the software")
    return p


def check_folder(p):
    if boundary["windows"]:
        return boundary["windows"]["private"](p, directory=True)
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
    importing = files is not None
    files = files or {}
    templates(r.ROOT, files)
    original = files.get(r.case_format["RELATIONS"])
    if original is not None:
        corrected,_ = r.case_format["relationships"](original,r.boundary)
        files = {**files,r.case_format["RELATIONS"]:corrected}
        r.case_format["audit"](files,r.boundary)
    if importing:
        write_new(r.ROOT/"AGENTS.md", load("agent_link",r.ROOT).block(r,KIT_VERSION))
    for name, data in files.items():
        target = r.ROOT / ("registers" if name in r.case_format["TABLES"] else "") / name
        target.parent.mkdir(parents=True, exist_ok=True)
        write_new(target, data)
    write_new(r.ROOT / "WORKLOG.md", ("<!-- workspace " + secrets.token_hex(16) + " -->\n").encode())
    for name in ("CHECKPOINT-DETAILS.md", "RESEARCH-PLAN.md"):
        write_new(r.ROOT / name, b"")
    r.private(r.HOME)
    r.private(r.ARCH)
    r.init(original_relations=original)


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
    stream = (boundary["windows"]["locked_file"](source) if boundary["windows"] else
              os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"))
    with stream as src:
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


def archive_manifest(r, z):
    items = sorted((name, r.sha(z.read(name))) for name in z.namelist())
    return hashlib.sha256(json.dumps(items).encode()).hexdigest().encode()


def manifest(r):
    with r.archive_reader() as z:
        return archive_manifest(r, z)


def verified_archive(r, limit=64 * 1024**2):
    """Bind the session pin to the exact bytes parsed, without a persistent cache."""
    with r.archive_stream() as stream:
        size = os.fstat(stream.fileno()).st_size
        if size > limit:
            # Bound additional RAM. Keep the original full checks for large ZIPs.
            with zipfile.ZipFile(stream) as archive:
                return archive_manifest(r, archive), None
        data = stream.read(size + 1)
        if len(data) != size:
            raise ValueError("archive changed")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return archive_manifest(r, archive), hashlib.sha256(data).digest()


def archive_digest(r):
    with r.archive_stream() as stream:
        return hashlib.file_digest(stream, "sha256").digest()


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


class VersionParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid_arguments")


def versions(args):
    """Local supply information only. No package discovery, updates or Git calls."""
    parser = VersionParser(prog="versions",allow_abbrev=False)
    parser.add_argument("--offline",action="store_true",help="offline is the only mode")
    parser.add_argument("--json",action="store_true",help="JSON is the default output")
    parser.add_argument("--expected")
    parser.add_argument("roots",nargs="*",type=Path)
    result = dict(schema=1,kit_version=KIT_VERSION,tested_case_formats=CASE_FORMATS,
                  remote_freshness="unknown",network_authorized=False,skills={},
                  trust="unchecked",problems=[])
    try:
        opt = parser.parse_intermixed_args(args)
    except ValueError:
        result["problems"].append("invalid_arguments")
        print(json.dumps(result,sort_keys=True))
        return 2
    try:
        payload = runpy.run_path(str(CODE/"release.py"))["collect"](CODE)
        manifest = {key:hashlib.sha256(data).hexdigest() for key,data in payload.items()}
        result["payload_sha256"] = hashlib.sha256(json.dumps(
            manifest,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    except (ValueError,OSError):
        result["problems"].append("invalid_distribution")
    if opt.roots:
        try:
            for root in opt.roots:
                if not root.is_absolute():
                    raise ValueError("absolute root required")
            digest,skills = load("preflight",CODE).inspect_skills(opt.roots)
        except SystemExit:
            result.update(trust="unavailable")
            result["problems"].append("missing_platform_controls")
        except (ValueError,OSError,RuntimeError):
            result.update(trust="unavailable")
            result["problems"].append("skill_check_failed")
        else:
            declared = skills[RESEARCH_SKILL]["version"]
            skills[RESEARCH_SKILL]["tested_case_format"] = None if declared is None else declared in CASE_FORMATS
            # A version label is never a trust decision or a schema check.
            result["case_compatibility"] = dict(
                status="tested" if declared in CASE_FORMATS else "unverified",
                inspect_required=True, automatic_migration=False,
                local_store_independent=True, review_exclusions=True)
            result.update(skills=skills,skill_set_sha256=digest)
            if opt.expected is not None:
                result["trust"] = "matched" if digest == opt.expected else "mismatch"
                if digest != opt.expected:
                    result["problems"].append("skill_digest_mismatch")
    elif opt.expected is not None:
        result["problems"].append("missing_skill_root")
    print(json.dumps(result,sort_keys=True))
    return int(bool(result["problems"]))


def probe_passed(stderr,code,test,group):
    """A skip, a different test, or a partial report cannot establish readiness."""
    import re
    lines=[line for line in stderr.splitlines() if line]
    return (code==0 and len(lines)==4
            and lines[0]==f"{test} ({group}.{test}) ... ok".encode("ascii")
            and re.fullmatch(rb"-+",lines[1]) is not None
            and re.fullmatch(rb"Ran 1 test in [0-9]+(?:\.[0-9]+)?s",lines[2]) is not None
            and lines[3]==b"OK")


def probe_installation():
    """Run both original CLI exercises in fresh, independent interpreters."""
    import tempfile
    running=[]
    failures=[]
    with ExitStack() as stack:
        try:
            for group,test in (("test_platforms.Platforms","test_core"),("test_case.Exchange","test_roundtrip")):
                home=stack.enter_context(tempfile.TemporaryDirectory())
                env=dict(os.environ,HOME=home,USERPROFILE=home,NO_COLOR="1")
                env.pop("KRK_SKILL_ROOT",None)
                env.pop("FORCE_COLOR",None)
                # Pipes can stall a failing second probe while the first is running.
                stream=stack.enter_context(tempfile.TemporaryFile(dir=home))
                proc=subprocess.Popen([sys.executable,"-IB","-X","utf8","-m","unittest","discover",
                                       "-s","tools","-p",group.split(".")[0]+".py","-v","-k",test],
                                      cwd=CODE,env=env,stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL,stderr=stream)
                running.append((proc,test,group,stream))
            for proc,test,group,stream in running:
                code=proc.wait()
                stream.seek(0)
                if not probe_passed(stream.read(),code,test,group):
                    failures.append(test)
        finally:
            for proc,*_ in running:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
    return failures


def doctor(args):
    """Report runtime capabilities without reading a private workspace."""
    parser = argparse.ArgumentParser(prog="doctor")
    parser.add_argument("--self-test", action="store_true")
    options = parser.parse_args(args)
    windows = os.name == "nt"
    problems = []
    if runtime_problem(sys.version_info,windows):
        problems.append("python-version")
    if sys.platform not in {"darwin", "linux", "win32"}:
        problems.append("unsupported-platform")
    if windows:
        try:
            import win32security, win32api, win32event, win32file, pywintypes
        except ImportError:
            problems.append("pywin32")
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE VIRTUAL TABLE probe USING fts5(body)")
    except sqlite3.Error:
        problems.append("fts5")
    available = ["shift", "investigate", "lookup", "project", "research", "start", "local-first", "onboard", "sync-registers", "skill-db", "search-once", "case", "init", "restore", "store", "index", "gedcom", "catalog", "identity", "materials", "decisions", "branch", "scan-review", "fact", "duplicates", "draft", "mcp", "normalize-search", "preflight", "versions"]
    if not windows:
        available += ["pace", "library", "transfer", "disk"]
    report = dict(schema=1, platform=sys.platform, python=sys.version.split()[0],
                  sqlite=sqlite3.sqlite_version, fts5="fts5" not in problems,
                  kit_version=KIT_VERSION,case_format=RESEARCH_SKILL+"@"+CASE_FORMATS[-1], experimental=windows,
                  network_authorized=False, skill_reviewed=False, problems=problems,
                  self_test="not-run", ocr=load("print_ocr",CODE).probe())
    contracts=load("skill_changes",CODE)
    skill = contracts.inspect(None,load("research",CODE),sys.modules[__name__])
    report["skill_contract"] = {key:skill[key] for key in ("version","baseline","version_relation",
        "required_revision","required_tag","mode","full_integration","next_action","update_required",
        "compatibility_basis","observed_sha256","agent_action") if key in skill}
    if options.self_test and not problems:
        try:
            problems.extend(probe_installation())
        except OSError:
            problems.append("self-test-unavailable")
        report["self_test"] = "failed" if problems else "passed"
    report["commands"] = [] if problems else available
    if "store" in report["commands"]:
        report["scratch"] = ["store","scratch","NEW_DIRECTORY","--json"]
        report["checkpoint_adapter"]=contracts.checkpoint_adapter(skill)
        report["shift"] = dict(schema=1,scratch_reader="--reader",search_continuation="--continuation",
            delta=["store","delta","REV","--json"],handoff=["project","handoff","--since","REV","--json"],
            close_check=["project","handoff","--closed-with","SHA256","--json"],
            recover=["research","recover","--since","REV","--json"],readings="research readings",
            journal_append=sys.platform in ("darwin","linux"),tree_check="project helpers --tree-check",
            local_checks_only=True,coverage_inferred=False)
        report["migration"] = dict(preview=["project","migrate","--json","--brief"],
                                   selection="artifact_id", apply=sys.platform in ("darwin","linux"),
                                   rollback="project repair --rollback", network=False)
        report["search_session"] = "store search-session"
        report["search_session_options"] = ["--max-scratch-mib", "--ready", "--brief"]
        report["search_session_batch"] = True
        report["search_session_read"] = ["key","version","line"]
        report["search_brief"] = dict(schema=1,reply_bytes=4096,terms=32,excerpts_only=True,
                                      locators_option="--locators",session_field="locators")
        report["recovery_review"] = dict(argv=["project","relink","--recover","--json"],
                                         brief="--brief",session="--session",selectors=["lines","artifacts","case","frame","visual"],
                                         cache_options=["--save-cache","--reuse-cache"],visual_scan="--visual-scan")
        report["log_migration"] = ["research","migrate-log","--revision","REV","--author","LOCAL","--json"]
        report["lookup"] = dict(terms="batch",follow="jsonl",session="lookup --session",investigate="investigate",visit="lookup --session --visit --registered",typed=["claim","person","file","event"])
        report["search_coverage_brief"] = True
        report["dispatch"] = 1
        report["catalog"] = 1
        report["catalog_capture"] = True
        report["shift"]["session"] = ["shift","--jsonl"]
        report["shift"]["python_caller"] = "tools/shift_client.py"
        report["shift"]["index_caller"] = "tools/index_shift.py"
        report["project_open_argv"] = ["project","open","--json"]
        report["match_preview_argv"] = ["project","reconcile","--json","--brief"]
        report["places_argv"] = ["project","places","--discover","--brief","--json"]
        report["optional_skills_argv"] = ["project","helpers","--json"]
        report["skill_update_check"] = ["project","compat","--json"]
        report["first_run"] = "project open --json"
        report["first_run_argv"] = ["project","open","--json"]
        report["isolated_migration_argv"] = ["project","open","--json","--into","NEW_DIRECTORY"]
        report["private_summary"] = {"start":"--brief","local-first":"--brief",
                                     "project places":"--brief","project reconcile":"--brief",
                                     "sync-registers --all":"--brief"}
        report["before_external_search"] = ["research","prepare","--claim","CLAIM_ID","--plan-stdin","--json"]
        report["research_session"] = dict(schema=1,max_readers=32,network_authorized=False,
            compare=["research","prepare","--plans-stdin","--json"],compare_fields=["id","claim","plan"],
            prepare=["research","prepare","--session","--into","NEW_DIRECTORY","--json"],
            preview=["research","record","--batch","--revision","REV","--author","LOCAL","--json"],
            questions=["research","questions","--json"],continuation="next_page_argv",all_receipts=True)
        report["case_columns"] = True
        report["import_preview"] = True
        report["evidence_reports"] = ["store claim", "store impact"]
    print(json.dumps(report, sort_keys=True))
    return int(bool(problems))


def lookup(argv):
    """Select a read-only operation from the evidence supplied, never infer an identity."""
    p = argparse.ArgumentParser(prog="lookup",allow_abbrev=False,
        description="Compact local JSON. Supply terms together, or --follow for JSONL.")
    p.add_argument("terms",nargs="*")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--person")
    mode.add_argument("--claim",action="append",help="repeat for up to 32 distinct claim IDs")
    mode.add_argument("--file",nargs=2,metavar=("FILE","SHA256"))
    mode.add_argument("--event",action="append",nargs=2,metavar=("XREF","TAG"))
    mode.add_argument("--follow",action="store_true")
    p.add_argument("--catalog",nargs=2,metavar=("CATALOG","SHA256"))
    p.add_argument("--literal",action="store_true")
    p.add_argument("--locators",action="store_true",help="return paths, versions and line numbers without excerpts")
    p.add_argument("--registered",action="store_true",help="check only the selected claims' explicit file pins as well")
    p.add_argument("--reply-bytes")
    p.add_argument("--offset")
    p.add_argument("--reader")
    p.add_argument("--continuation")
    p.add_argument("--limit")
    p.add_argument("--json",action="store_true",help="JSON is the default")
    a = p.parse_args(argv)
    if bool(a.catalog)!=bool(a.event or a.file):
        p.error("use --catalog with --event or --file")
    if a.registered and not a.claim:
        p.error("--registered requires --claim")
    if a.terms and (a.person is not None or a.claim or a.file or a.event or a.follow):
        p.error("keep text terms separate from typed lookups")
    if not a.terms and (a.literal or a.locators or any(v is not None for v in (a.reply_bytes,a.offset,a.limit,a.reader,a.continuation))):
        p.error("text options require terms; for follow-ups supply them in each request")
    brief = ["--json","--brief"]
    if a.claim:
        if a.registered:
            brief.append("--registered")
        return "research",["prepare","--claim",a.claim[0],*brief,
                           *(v for key in a.claim[1:] for v in ("--also",key))]
    if a.person is not None:
        if not a.person.strip():
            p.error("missing person ID")
        return "store",["person",a.person,"--counts",*brief]
    if a.file:
        return "duplicates",[*a.catalog,*a.file,*brief]
    if a.event:
        return "fact",[*a.catalog,*a.event[0],*brief,
                       *(v for pair in a.event[1:] for v in ("--also",*pair))]
    if a.follow:
        return "store",["search-session","--brief"]
    if not a.terms or any(term.startswith("-") for term in a.terms):
        p.error("supply text terms or a typed lookup")
    args = ["search",a.terms[0],*brief]
    for term in a.terms[1:]:
        args.extend(["--also",term])
    if a.literal:
        args.append("--literal")
    if a.locators:
        args.append("--locators")
    for key in ("reply_bytes","offset","limit","reader","continuation"):
        if getattr(a,key) is not None:
            args.extend(["--"+key.replace("_","-"),getattr(a,key)])
    return "store",args


def runtime_problem(version,windows):
    minimum = (3,13) if windows else (3,11)
    if version<minimum:
        return dict(schema=1,ready=False,error="unsupported_python",network_authorized=False,
                    minimum_python="%d.%d"%minimum,next_step="use_verified_doctor_interpreter")


def main():
    parser = argparse.ArgumentParser(description=__doc__,epilog=(
        "Prepared case: --workspace CASE investigate < questions.json for family, relationship "
        "or inventory audits. For one claim use investigate --registered with a claim object. Use investigate --schema for the compact contract. "
        "Compare planned searches with research prepare --plans-stdin --json < plans.json. "
        "For a new case start with doctor --self-test and project open --json."))
    location=parser.add_mutually_exclusive_group()
    location.add_argument("--workspace", type=checked_path)
    location.add_argument("--profile", type=checked_path)
    parser.add_argument("command", choices=["shift","investigate","lookup", "doctor", "versions", "project", "research", "start", "local-first", "onboard", "sync-registers", "skill-db", "search-once", "case", "init", "restore", "store", "index", "pace", "gedcom", "catalog", "identity", "materials", "decisions", "branch", "scan-review", "fact", "duplicates", "draft", "mcp", "preflight", "transfer", "disk", "library", "normalize-search"])
    parser.add_argument("args", nargs=argparse.REMAINDER)
    a = parser.parse_args()
    investigation = a.command=="investigate"
    if investigation:
        if a.args in (["--help"],["--schema"]):
            print(json.dumps(dict(schema=1,stdin="one object or list of up to 100",
                examples=[{"scope":"relations"},{"scope":"inventory"},
                          {"tree":"tree.ged","tree_sha256":"SHA256","family":"F1"}],
                connected=dict(example={"claims":["C1","C2"]},requires="--registered",
                    shortcut="investigate --registered --claims C1 C2",
                    rollup="--ids-only --rollup replaces claims/documents with rows, grouped claim_checks and file_checks",
                    backlinks="selected_backlink_gaps covers direct documents. unlisted_sources_per_claim counts other unchecked documents per claim, null if unavailable",
                    backlink_pairs="counts forward_only and reverse_only pairs. reverse_only_by_claim already includes unlisted sources. null if unavailable",
                    private_summary="--ids-only rejects nonstandard IDs and suppresses free-form statuses",
                    visit="add --visit for doctor, project open and close preview in an established case",
                    returns="claims, documents, reused, log.by_person, log.total, log.unassigned, scan_holds",
                    page="log.next_offset, limit 1..100, applies to matching CSV rows only",
                    scope="total/unassigned: whole log. unique/last_by_row/same_timestamp: matched subjects. "
                          "Search counts are context, not proof for a claim."),
                claim=dict(example={"claim":"C1"},requires="--registered, single object only",
                           optional="check_search, offset, limit (default 10, max 100)",
                           returns="subjects, evidence, searches, scan_queue, repeat_decision, gaps, next_step",
                           exits="2 human review, 10 repeat, 11 review plan"),
                inventory_requires="--registered",output="private JSON",
                batch="results unique, order maps input to zero-based result indices",
                family="members, reciprocal links, BIRT/DEAT, direct citations, missing, reused",
                cross="one tree per list: shared people, sources across people, uncovered people",
                holds="exit 2 requires review",authorized=False)))
            return
        a.command = "lookup_session"
    if a.command == "lookup":
        if a.args[:1]==["--session"]:
            a.command,a.args = "lookup_session",a.args[1:]
        else:
            a.command,a.args = lookup(a.args)
    if a.command in ("doctor","versions"):
        if a.workspace or a.profile:
            parser.error(a.command+" does not use a workspace")
        return doctor(a.args) if a.command=="doctor" else versions(a.args)
    problem = runtime_problem(sys.version_info,os.name=="nt")
    if problem:
        print(json.dumps(problem))
        return 2
    if os.name == "nt" and a.command in {"pace", "library", "transfer", "disk"}:
        print(json.dumps(dict(error="platform_unavailable",command=a.command,network_authorized=False)))
        return 2
    if a.command in ("pace","preflight") and (a.workspace or a.profile):
        parser.error("this command is independent of workspaces")
    if a.command == "pace":
        return pace(a.args)
    if a.command == "preflight":
        return load("preflight", CODE).check(a.args)
    append_log=a.command=="store" and a.args[:1]==["append"]
    if append_log and a.args[-1] in ("-h","--help"):
        load("project_flow",CODE).options("append",a.args[1:],None)
    if a.command=="research" and a.args and a.args[-1] in ("--help","-h"):
        flow=load("project_flow",CODE)
        if len(a.args)==1:
            return flow.main("research",a.args,None,None,None)
        if a.args[0] in flow.RESEARCH_ACTIONS and set(a.args[1:-1])<={"--session","--plans-stdin","--batch"}:
            flow.options(a.args[0],a.args[1:],None)
    if not (a.workspace or a.profile) and a.args in (["--help"],["-h"]) and a.command in ("start","local-first","case","onboard","sync-registers"):
        app = sys.modules[__name__]
        if a.command=="case":
            return load("case_format",CODE).run(a.args,None,app)
        if a.command=="local-first":
            return load("local_first",CODE).main(a.args,None,app)
        return load({"start":"intake","onboard":"onboard","sync-registers":"register_sync"}[a.command],CODE).main(a.args,None,app,None)
    if a.command=="shift" and a.args in (["--help"],["-h"],["--schema"]):
        return load("shift_session",CODE).run(a,sys.modules[__name__])
    if not (a.workspace or a.profile):
        parser.error("--workspace or --profile required")
    if a.command=="shift":
        return load("shift_session",CODE).run(a,sys.modules[__name__])
    connected_visit = investigation and "--visit" in a.args
    if connected_visit:
        if "--claims" not in a.args or "--registered" not in a.args:
            parser.error("--visit requires --registered --claims ID ...")
        flow = load("project_flow",CODE)
        code,health = flow.capture(doctor,["--self-test"])
        if (code or health["schema"]!=1 or health["problems"] or health["self_test"]!="passed"
                or health["network_authorized"] or not {"project","investigate"}<=set(health["commands"])):
            print(json.dumps(dict(schema=1,ready=False,network_authorized=False,next_action="check_doctor")))
            return 2
    if (a.command=="research" and a.args[:1]==["prepare"] and "--json" in a.args
            and any(arg.partition("=")[0]=="--also" for arg in a.args)):
        flow=load("project_flow",CODE)
        invalid=flow.check_claim_batch(flow.options("prepare",a.args[1:],None))
        if invalid:
            return invalid
    root,pin=profile(a.profile) if a.profile else (a.workspace,None)
    r=plan=None
    if (a.command=="research" and "--json" in a.args and not {"-h","--help"}.intersection(a.args)
            and (a.args[:1]==["prepare"] and {"--session","--plan-stdin","--plans-stdin"}.intersection(a.args)
                 or a.args[:1]==["record"] and "--batch" in a.args)):
        # Only trusted modules and request validation run before workspace checks.
        flow=load("project_flow",CODE)
        opts=flow.options(a.args[0],a.args[1:],None)
        r=load("research",root)
        if {"--session","--plans-stdin","--batch"}.intersection(a.args):
            plan=load("research_session",CODE).read_input(opts,r,load)
            if plan is None:
                return 2
        else:
            plan,problems=flow.read_plan(r)
            if plan is None:
                return flow.stopped("invalid_plan",**problems)
            if not plan["people"] or not (opts.claim or "").strip():
                return flow.stopped("manual_claim_link_required")
    scan = None
    if a.command == "store" and (a.args[:1] == ["drift"] or
                                 (a.args[:1] in (["status"], ["verify"]) and "--live" in a.args)):
        check_folder(root)
        scan = {"files": set(), "issues": {}, "directories": {}}
    try:
        boundary["workspace"](root, scan)
    except boundary["ScanChanged"] as error:
        if "--json" in a.args and (a.command=="project" and a.args[:1]==["close"] or
                                   a.command=="research" and (a.args[:1] in (["prepare"],["questions"])
                                                                or a.args[:1]==["record"] and "--batch" in a.args)):
            return load("project_flow",CODE).conflict(error)
        if not (a.command=="store" and a.args==["drift","--json"] or
                a.command=="project" and a.args[:1] in (["open"],["migrate"]) and "--json" in a.args):
            raise
        report=error.report()
        if a.command=="project":
            report.update(ready=False,network_authorized=False)
        print(json.dumps(report,sort_keys=True))
        return 2
    if r is None:
        r = load("research", root)
    if pin:
        if a.command=="init":
            parser.error("an archive pin requires a matching snapshot")
        r.ARCHIVE_SIGNATURE=pin
    compatibility = None
    def guard_skill():
        if compatibility is not None:
            compat.recheck_contract(compatibility,None,r,sys.modules[__name__])
    if (a.command in ("init","start","sync-registers","skill-db","search-once")
            or a.command=="case" and a.args[:1] in (["import"],["export"])
            or a.command=="onboard" and any(k in a.args for k in ("--migrate","--start","--auto","--collect","--draft"))
            or a.command=="project" and a.args[:1]==["link"] and not any(k in a.args for k in ("--remove","--restore"))):
        compat = load("skill_changes",root)
        compatibility = compat.inspect(None,r,sys.modules[__name__])
        if not compat.allows_local(compatibility):
            print(json.dumps(dict(schema=1,ready=False,network_authorized=False,
                        developer_alert=compatibility["developer_alert"],agent_action=compatibility.get("agent_action"),next_action=compatibility["next_action"])))
            return 2
    if append_log or a.command in ("project","research","start","onboard","sync-registers"):
        if pin and not os.path.lexists(root/MARK):
            parser.error("restore a pinned workspace before use")
        def check_source():
            guard_skill()
            if a.profile and profile(checked_path(str(a.profile))) != (root,pin):
                raise ValueError("profile changed")
            check_folder(checked_path(str(root)))
        if append_log:
            check_source()
            return load("project_flow",root).lifecycle("append",a.args[1:],r,sys.modules[__name__],check_source)
        if a.command in ("project","research"):
            check_source()
            return load("project_flow",root).main(a.command,a.args,r,sys.modules[__name__],check_source,plan=plan)
        module = load({"onboard":"onboard","start":"intake","sync-registers":"register_sync"}[a.command], root)
        if a.command=="onboard":
            return module.main(a.args,r,sys.modules[__name__],check_source)
        return module.main(a.args,r,sys.modules[__name__],check_source,
                           policy_sha256=r.sha(json.dumps(compatibility,sort_keys=True).encode()))
    if a.command == "case":
        if pin and a.args[:1] == ["import"]:
            parser.error("restore a pinned workspace before use")
        def check_exchange():
            if a.profile and profile(checked_path(str(a.profile)))!=(root,pin):
                raise ValueError("profile changed")
            guard_skill()
        return r.case_format["run"](a.args, r, sys.modules[__name__],recheck=check_exchange)
    if a.command in ("init", "restore"):
        if shutil.disk_usage(root.parent).free <= 3 * 1024**3:
            raise ValueError("insufficient free disk")
        cards_v2 = a.args[-1:] == ["--cards-v2"]
        if cards_v2:
            a.args.pop()
        if a.command == "init" and not a.args:
            guard_skill()
            initialize(r)
        elif a.command == "restore" and len(a.args) == 2:
            restore(r, checked_path(a.args[0]), a.args[1])
        else:
            parser.error("init [--cards-v2] or restore SNAPSHOT SHA256 [--cards-v2]")
        if cards_v2:
            r.enable_search_cards()
        write_new(root / MARK, manifest(r))
        if a.command == "restore":
            print("Restored database and tracked Markdown and registers. Restore external materials separately.")
        if cards_v2:
            print("Card format 2 enabled. Requires a compatible writer.")
        return
    check_folder(root)
    archive_pin = None
    if a.command in ("lookup_session","mcp") or (a.command == "store" and a.args[:1] in (["search"], ["search-session"])):
        baseline, archive_pin = verified_archive(r)
    else:
        baseline = manifest(r)
    if r.read(MARK, exact=True) != baseline:
        raise ValueError("baseline changed")
    if archive_pin is not None:
        r.SEARCH_ARCHIVE = (baseline, archive_pin)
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
    def recheck():
        guard_skill()
        if a.profile and profile(checked_path(str(a.profile))) != (root,pin):
            raise ValueError("profile changed")
        checked_path(str(root))
        check_folder(root)
        boundary["workspace"](root)
        if r.read(MARK, exact=True) != baseline:
            raise ValueError("baseline changed")
        if archive_pin is not None:
            if archive_digest(r) != archive_pin:
                raise ValueError("archive changed")
        elif manifest(r) != baseline:
            raise ValueError("baseline changed")
    app = SimpleNamespace(load=load,version=KIT_VERSION,RESEARCH_SKILL=RESEARCH_SKILL,recheck=recheck,checked_path=checked_path,check_folder=check_folder,write_new=write_new)
    if a.command=="lookup_session":
        app.KIT_VERSION = KIT_VERSION
        app.MARK = MARK
        if connected_visit:
            def preview(action):
                return flow.capture(flow.lifecycle,action,["--brief","--json"],r,sys.modules[__name__],recheck)
            app.preview = preview
        return load("lookup_session",root).main(a.args,r,app,investigation=investigation)
    if a.command in ("skill-db","search-once"):
        return load(a.command.replace("-","_"),root).main(a.args,r,app,recheck)
    extensions = {"local-first":"local_first","scan-review":"scan_review","branch":"branch_plan","mcp":"local_mcp"}
    if a.command in ("local-first","catalog","identity","materials","decisions","branch","scan-review","fact","duplicates","draft","mcp"):
        return load(extensions.get(a.command,a.command),root).main(a.args,r,app)
    if a.command == "gedcom":
        if len(a.args) != 1 or Path(a.args[0]).suffix.lower() != ".ged":
            parser.error("gedcom requires one relative .ged file")
        reader = load("local_index", root)
        data = reader.read(a.args[0], explicit_gedcom=True)
        return load("validate_gedcom", root).validate(data)
    sys.argv = [a.command, *a.args]
    if a.command == "store":
        return r.main(scan, recheck=recheck, app=app)
    else:
        return load("local_index", root).main()


if __name__ == "__main__":
    if os.name == "nt":
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8")
    if boundary:
        boundary["protect_output"]()
    private_summary = ("shift" in sys.argv or "investigate" in sys.argv or "--parent-at" in sys.argv
                       or ("project" in sys.argv and any(k in sys.argv for k in ("places","reconcile","migrate")))
                       or ("lookup" in sys.argv and any(arg.partition("=")[0] in ("--claim","--person","--file","--event","--session") for arg in sys.argv))
                       or ("--session" in sys.argv and "relink" in sys.argv)
                       or "--counts" in sys.argv
                       or ("--brief" in sys.argv and any(cmd in sys.argv for cmd in
                           ("project","research","start","local-first","fact","duplicates","sync-registers"))))
    try:
        if private_summary:
            try:
                with redirect_stderr(io.StringIO()):
                    result = main()
            except SystemExit as error:
                if error.code:
                    print(json.dumps(dict(schema=1,ready=False,error="check_arguments_or_workspace")))
                raise SystemExit(error.code if isinstance(error.code,int) else 1) from None
            sys.exit(result)
        sys.exit(main())
    except MemoryError:
        sys.exit("STOP: insufficient memory")
    except (OSError, sqlite3.Error, ValueError, zipfile.BadZipFile, KeyError, TypeError) as error:
        if getattr(error,"archived_profile_required",False) and (private_summary or "--json" in sys.argv):
            print(json.dumps(dict(schema=1,ready=False,error="archived_profile_required",
                                  next_action="use_original_profile_with_trusted_archived_paths_sha256",
                                  network_authorized=False)))
            sys.exit(1)
        if private_summary:
            print(json.dumps(dict(schema=1,ready=False,error="check_private_inputs_and_permissions")))
            sys.exit(1)
        sys.exit("STOP: " + str(error))
    except Exception:
        if not private_summary:
            raise
        print(json.dumps(dict(schema=1,ready=False,error="private_operation_failed",
                              next_action="verify_workspace_before_continuing")))
        sys.exit(1)
