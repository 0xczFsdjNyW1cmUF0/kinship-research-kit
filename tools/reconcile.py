"""Propose byte-pinned local copies, with explicit cross-case scope and line review."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing, redirect_stdout
import html
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
from types import SimpleNamespace
import unicodedata


TEXT = {".html",".htm",".txt",".json",".jsonl"}
MAX_FILE = 8*1024**2
BAD_SCAN = {"partial","poor","unclear","illegible","unreadable"}
ADDRESS = re.compile(r"""(?<![\w+.-])https?://[^\s<>"'\\]+""",re.I)


def require(ok):
    if not ok:
        raise ValueError("review the source selection, approval and workspace state")


def context(r,app):
    skill = app.load("skill_changes",r.ROOT)
    info = skill.inspect(None,r,app)
    rules = app.load("agent_link",r.ROOT).inspect_instructions(r,app)
    require(skill.allows_local(info) and not rules["conflict"])
    return r.sha(app.load("link_repair",r.ROOT).encode([info,rules["review_sha256"]]))


def eligible_files(r,app,scan,groups,retired,selected):
    """Offer opaque IDs. Do not follow a locator or enter another case by default."""
    intake = app.load("intake",r.ROOT)
    move = app.load("onboard_move",r.ROOT)
    allowed = intake.document_filter(r,app,app.load("local_index",r.ROOT),move)
    owners = defaultdict(list)
    for group in app.load("register_sync",r.ROOT).groups_from_scan(r,scan):
        if group!="registers":
            owners[move.root_of(group)].append(group)
    require(Path(".") not in owners)
    stops = r.case_format["other_roots"](scan["files"])
    noncanonical = {move.root_of(group) for group in scan["held_groups"]}
    scope = intake.scope(r,app,scan=scan)["documents"]
    buckets = defaultdict(list)
    keys = {}
    skipped = 0
    for key in sorted(scan["files"]):
        path = Path(key)
        ext = path.suffix.casefold()
        if (ext not in TEXT or key in retired or not allowed(key)
                or r.boundary["RECOVERY_BUNDLE"].fullmatch(path.parts[0])):
            continue
        try:
            r.events["text"](key,r.UNSAFE_CARD)
        except ValueError:
            skipped += 1
            continue
        if key in scope and stops.isdisjoint(path.parents):
            keys[key] = None
            continue
        parents = [p for p in path.parents if p in owners]
        if len(parents)!=1 or len(owners[parents[0]])!=1:
            continue
        root = parents[0]
        if root in noncanonical or any(p in stops and p!=root and p.is_relative_to(root) for p in path.parents):
            continue
        group = owners[root][0]
        if group in groups:
            buckets[group].append(key)
    sources = []
    for group,names in sorted(buckets.items()):
        token = "g-"+r.sha(group.encode("utf-8"))[:16]
        sources.append(dict(id=token,group=group,files=len(names),
                            selected=token in selected,types=dict(Counter(Path(k).suffix.lower() for k in names))))
        if token in selected:
            keys.update(dict.fromkeys(names,token))
    require(len({x["id"] for x in sources})==len(sources)
            and len(selected)==len(set(selected))==sum(x["selected"] for x in sources))
    return sources,keys,skipped


def tokens(text):
    return set(re.findall(r"[^\W\d_]{4,}|[0-9]{2,}",unicodedata.normalize("NFC",text).casefold()))


def read_text(raw,ext,r):
    if b"\0" in raw:
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        if ext not in {".htm",".html"} or not re.search(
                br"""charset\s*=\s*['"]?(?:windows-1251|cp1251)\b""",raw[:8192],re.I):
            return None
        text = raw.decode("cp1251")
    if ext==".json":
        json.loads(text,object_pairs_hook=r.unique_object)
    return html.unescape(text) if ext in {".htm",".html"} else text


def safe_copy(text,r,ext):
    normalized = unicodedata.normalize("NFKC",text)
    if ext in {".htm",".html"}:
        # A quoted JSON-LD property name isn't the @ separator of URL userinfo.
        # Never exempt any of its values or any actual userinfo.
        normalized = re.sub(r'([{,]\s*")@(?=(?:type|context|id|list|value|language)"\s*:)',r'\1',normalized)
    if r.UNSAFE_CREDENTIAL.search(normalized):
        return False
    if ext in {".json",".jsonl"}:
        # A JSON key can spell a credential entirely with Unicode escapes.
        entries = text.splitlines() if ext==".jsonl" else [text]
        for line in entries:
            if line.strip():
                obj = json.loads(line,object_pairs_hook=r.unique_object)
                decoded = unicodedata.normalize("NFKC",json.dumps(obj,ensure_ascii=False))
                if r.UNSAFE_CREDENTIAL.search(decoded):
                    return False
    # This is an inert local document, not a card. HTML protocol-relative links
    # and www. are normal. Reject credential markers, including URL userinfo.
    return not re.search(
        r"""(?ix)\b(?:token|secret|passwd|password|api[ _-]?key|access[ _-]?token|authorization|
        cookie|session[ _-]?id|jsessionid|phpsessid|private[ _-]?key|aws_secret_access_key)
        \b["']?\s*[:=]|\bbearer\s+|-----BEGIN\s+[^\n]*PRIVATE\s+KEY-----|
        (?:https?:)?//[^/\s<>"']+@|[?&](?:key=(?![0-9]{1,10}(?![\w.-]))|(?:auth|signature|sid)=)|
        \b(?:gh[pousr]_|github_pat_)[a-z0-9_]{12,}""",normalized)


def scan_frames(r,app,scan,records):
    """Retain the same case-and-frame human gate as full media recovery."""
    coordinates = app.load("link_media",r.ROOT).coordinates
    intake = app.load("intake",r.ROOT)
    scope = intake.scope(r,app,scan=scan)["documents"]
    def frame(text):
        cases,frames,many = coordinates(text)
        if len(cases)==len(frames)==1 and not many:
            return next(iter(cases)),next(iter(frames))
    extensions = {".jpg",".jpeg",".png",".tif",".tiff",".pdf"}
    pairs = {frame(Path(k).stem) for k in scope if Path(k).suffix.casefold() in extensions}
    pairs.discard(None)
    def reference(row):
        return frame(row.get("archival_reference","")+" "+row.get("source_url_or_path",""))
    # A registered image may be an exact exception in another case. Never
    # enumerate siblings of the registered image or open an unpinned locator.
    missing = {reference(row) for _,row in records} - pairs - {None}
    if missing:
        requested = intake._pinned(r,app,scan,records,None,None)-scope
        wanted = {k for k in requested if Path(k).suffix.casefold() in extensions and frame(Path(k).stem) in missing}
        pins = {(k,h) for _,row in records for k,h in intake.artifact_pins(r,row) if k in wanted}
        pairs.update(frame(Path(k).stem) for k,h in r.verified_digests(wanted).items() if (k,h) in pins)
    return lambda row: reference(row) in pairs


def log_match(text,key,queries,r):
    """Exact date, title reference, filename stem and row count. Never credit pages."""
    name = Path(key).stem.casefold()
    possible = []
    for line,row in queries:
        locator = row["source_url_or_path"].casefold()
        captured = re.match(r"(\d{4})-(\d\d)-(\d\d)(?:[tT ]|$)",row.get("captured_at",""))
        count = re.search(r"(?<!\d)([0-9]{1,6})\s*(?:строк\w*|запис\w*|rows?|lines?|records?)\b",locator)
        stem = re.findall(r"([\w.-]{4,120})\.jsonl\b",locator)
        if (not captured or not count or len(stem)!=1 or
                not set(re.findall(r"[^\W_]{3,}",stem[0])).issubset(re.findall(r"[^\W_]{3,}",name)) or
                not re.search(r"(?<!\d)"+"[_.-]?".join(captured.groups())+r"(?!\d)",name)):
            continue
        possible.append((line,int(count[1]),set(re.findall(r"\b\d{2,}\b",row["source_title"]))))
    if not possible:
        return
    numbers = set()
    rows = 0
    layout = None
    for item in text.splitlines():
        if not item.strip():
            continue
        entry = json.loads(item,object_pairs_hook=r.unique_object)
        if not isinstance(entry,dict) or not entry or layout is not None and layout!=entry.keys():
            return
        layout = entry.keys()
        numbers.update(str(v) for k,v in entry.items() if k in ("n","page","frame","number")
                       and type(v) in (str,int) and str(v).isdigit())
        rows += 1
    for line,count,mentions in possible:
        common = len(numbers.intersection(mentions))
        if count==rows and rows and common:
            yield line,dict(basis="log_identity",records=rows,distinct_numbers=len(numbers),
                            matching_numbers=common,lead_only=True)


def candidates(r,app,records,keys,holds,frame_review):
    components = app.load("intake",r.ROOT).components
    seen_pins = set()
    component_pins = defaultdict(set)
    by_url = defaultdict(list)
    logs = []
    held = 0
    for line,row in records:
        parts = components(row)
        for component,pin in parts or ():
            component_pins[pin].add(component)
        if row.get("sha256"):
            seen_pins.add(row["sha256"].strip().lower())
        if row.get("local_path") or row.get("sha256") or parts!=[] or r.case_format["source_snapshot"](row):
            continue
        if (row.get("legibility","").strip().casefold() in BAD_SCAN
                or row.get("source_url_or_path") in holds or frame_review(row)):
            held += 1
            continue
        locator = row.get("source_url_or_path","")
        urls = set(ADDRESS.findall(locator))
        if len(urls)==1:
            by_url[next(iter(urls))].append((line,row))
        if ".jsonl" in locator.casefold():
            logs.append((line,row))
    hits = defaultdict(dict)
    skipped = Counter()
    inputs = []
    for key,group in sorted(keys.items()):
        ext = Path(key).suffix.casefold()
        if not (logs if ext==".jsonl" else by_url):
            continue
        info = (r.ROOT/key).lstat()
        if not stat.S_ISREG(info.st_mode):
            skipped["not_regular"] += 1
            continue
        if not r.boundary["windows"]:
            try:
                r.boundary["restricted"](info)
            except ValueError:
                skipped["not_private"] += 1
                continue
        if info.st_size>MAX_FILE:
            skipped["oversize"] += 1
            continue
        inputs.append(key)

    def inspect(key,raw,digest):
        ext,group = Path(key).suffix.casefold(),keys[key]
        def offer(line,why):
            if digest in seen_pins or key in holds or digest in holds:
                return
            if digest in component_pins:
                # Only expose an exact, previously pinned component for separate
                # review. The same bytes must never count as a second original.
                if key not in component_pins[digest] or why["basis"]!="source_and_content":
                    return
                why.update(shared_component=True,lead_only=True)
            candidate = dict(line=line,source=key,sha256=digest,group=group,copy=bool(group),**why)
            # Multiple physical copies of one digest confer no extra weight.
            current = hits[line].get(digest)
            if current is None or group is None and current["copy"]:
                hits[line][digest] = candidate
        if not raw or digest in seen_pins:
            return
        if ext!=".jsonl" and b"http" not in raw:
            return
        try:
            text = read_text(raw,ext,r)
            if text is None:
                skipped["unreadable"] += 1
                return
            if ext==".jsonl":
                results = list(log_match(text,key,logs,r))
                if results and safe_copy(text,r,ext):
                    for line,why in results:
                        offer(line,why)
                return
            addresses = set(ADDRESS.findall(text))
            matches = by_url.keys() & addresses
            anchors = set()
            if ext in {".htm",".html"}:
                # Never drop a fragment specified in the register. A different
                # anchor on the same page cannot satisfy a post-level citation.
                anchors = {u.partition("#")[0] for u in addresses if "#" in u} & by_url.keys()
                matches.update(anchors)
            if not matches:
                return
            if not safe_copy(text,r,ext):
                skipped["unsafe"] += 1
                return
            prose = text
            if ext in {".htm",".html"}:
                # Attributes, scripts and navigation labels aren't document content.
                prose = re.sub(r"(?is)<(script|style|a|nav)\b[^<>]{0,4096}>.*?</\1\s*>"," ",text)
                prose = re.sub(r"<[^<>]{0,4096}>"," ",prose)
            visible = set(ADDRESS.findall(prose))
            body = tokens(ADDRESS.sub(" ",prose))
            for address in matches:
                if len(by_url[address])!=1:
                    continue
                line,row = by_url[address][0]
                title = tokens(row["source_title"])
                title_words = {word for word in title if not word.isdigit()}
                numbers = {v for v in tokens(row["archival_reference"]) if v.isdigit()}
                words = title_words & body
                numeric = numbers & body
                # A hyperlink in an unrelated page is insufficient.
                if (len(words)>=2 or (words and numeric) or len(numeric)>=3
                        and len(body & tokens(row.get("summary","")))>=2):
                    # Prefer an explicit citation of the source over a passing
                    # link in an index or a search hit. Ties stay unresolved.
                    label = bool(re.search(r"(?:^|\b|\\[rn])(?:url|source|источник|ссылка)\s*[:=]\s*"
                                           +re.escape(address)+r"""(?=[\s"'\\]|$)""",text,re.I))
                    if ext==".json" and not label:
                        continue  # Search result lists frequently quote dozens of unrelated pages.
                    page_only = address not in addresses
                    outbound = address not in visible and ext in {".htm",".html"}
                    # A URL in a link, without independent locator corroboration,
                    # points elsewhere. It isn't a copy of the destination.
                    if outbound and (not numeric or len(title & body)<2):
                        skipped["link_only"] += 1
                        continue
                    if page_only and (digest not in component_pins or len(title & body)<3):
                        continue
                    offer(line,dict(basis="source_and_content",title_words=len(words),
                        standalone_label=label and ext==".txt" and text.find(address)<1024,
                        review_numeric_query=bool(re.search(r"[?&]key=[0-9]",text,re.I)),
                        locator_numbers=len(numeric),source_label=label,page_only=page_only,
                        lead_only=outbound or page_only or r.case_format["lead_only"](row)))
        except (UnicodeError,ValueError,RecursionError):
            skipped["unreadable"] += 1
    fingerprints = r.verified_digests(inputs,limit=MAX_FILE,consume=inspect)
    preferred = {}
    for line,items in hits.items():
        direct = [hit for hit in items.values() if hit.get("source_label")]
        standalone = [hit for hit in direct if hit.get("standalone_label")]
        choices = standalone or direct or list(items.values())
        if len(choices)==1:
            preferred[line] = dict(choices[0],other_candidates=len(items)-1)
    reuse = Counter(i["sha256"] for i in preferred.values())
    accepted = {line:item for line,item in preferred.items() if reuse[item["sha256"]]==1}
    return accepted,len(hits)-len(accepted),held,dict(skipped),fingerprints


def selected_plan(r,app,records,db,repair,rows,policy,original,selection):
    expected = r.revision(db)
    request = dict(schema=1,author="source-review",revision=expected,changes=[])
    folder = "recovered-"+r.sha(repair.encode([r.workspace_id(),expected,selection]))
    for item in selection:
        key = item["source"]
        if item["copy"]:
            key = folder+"/"+item["sha256"]+Path(key).suffix.casefold()
        row = rows[item["line"]]
        lead = item["lead_only"] and not r.case_format["lead_only"](row)
        request["changes"].append(dict(artifact_id=row["artifact_id"].strip(),
            file=key,sha256=item["sha256"],basis="reviewed_lead" if lead else "reviewed_source"))
    record,_ = repair.plan(r,app,original,request,r.head(db,repair.KEY)[0],policy)
    return request,r.sha(repair.encode(record)),folder


def copy_selected(r,app,folder,selection,guard):
    """Only copy reviewed bytes to a new case-local directory. Safe to resume."""
    wanted = {item["sha256"]+Path(item["source"]).suffix.casefold():item
              for item in selection if item["copy"]}
    if not wanted:
        return
    require(len(wanted)==sum(x["copy"] for x in selection))
    dest = r.ROOT/folder
    def verify():
        app.check_folder(dest)
        require(set(os.listdir(dest))==wanted.keys())
        for name,item in wanted.items():
            require(r.sha(r.read(folder+"/"+name,exact=True,limit=MAX_FILE))==item["sha256"])
    if not os.path.lexists(dest):
        with tempfile.TemporaryDirectory(prefix=".krk-transfer-",dir=r.ROOT) as temp:
            stage = Path(temp)/"files"
            stage.mkdir(mode=0o700)
            app.check_folder(stage)
            for name,item in wanted.items():
                raw = r.read(item["source"],exact=True,limit=MAX_FILE)
                require(r.sha(raw)==item["sha256"])
                require(shutil.disk_usage(r.ROOT).free>=5*1024**3+len(raw))
                app.write_new(stage/name,raw)
            sync = app.load("link_repair",r.ROOT).sync_directory
            sync(stage)
            guard()
            r.case_format["publish"](stage,dest)
            sync(r.ROOT)
    verify()


def run(a,r,app,recheck,db):
    sync = app.load("register_sync",r.ROOT)
    repair = app.load("link_repair",r.ROOT)
    workspace = r.workspace_id()
    policy = context(r,app)
    selection = []
    def guard():
        recheck()
        require(workspace==r.workspace_id() and policy==context(r,app))
        require(r.read(app.MARK,exact=True)==app.manifest(r))
        db.check_paths()
        for item in selection:
            require(r.sha(r.read(item["source"],exact=True,limit=MAX_FILE))==item["sha256"])
    guard()
    scan,existing,groups = sync.discover(r,app)
    require(existing)
    db.execute("begin")
    with redirect_stdout(io.StringIO()):
        _,retired = r.verify_snapshot(db,True)
    files = r.case_format["stored"](db)
    r.case_format["audit"](files,r.boundary)
    original = files[repair.NAME]
    records = list(r.boundary["register_records"]("artifacts",original))
    rows = dict(records)
    holds = {value for hold in r.review["scan_rows"](db) if hold["status"]!="possible"
             for value in (hold["file"],hold["sha256"])}
    sources,keys,redacted = eligible_files(r,app,scan,groups,retired,a.from_group)
    found,conflicts,blocked,skipped,hashes = candidates(r,app,records,keys,holds,scan_frames(r,app,scan,records))
    require(len(set(a.line))==len(a.line) and set(a.line)<=found.keys())
    selection.extend(found[i] for i in sorted(a.line))
    require(len(set(a.shared_component))==len(a.shared_component) and
            set(a.shared_component)=={i["line"] for i in selection if i.get("shared_component")})
    if a.brief:
        for item in sources:
            del item["group"]
    report = dict(schema=1,revision=r.revision(db),network_authorized=False,kinship_verified=False,
        sources=sources,scanned=len(hashes),skipped=skipped,redacted=redacted,scan_holds=blocked,
        ambiguous=conflicts,coverage_inferred=False,ready=False,proposals=[],plan_sha256=None,
        selected=len(selection),changed=0,written=False,backup_verified=False,
        next_action="review_sources_and_select_lines" if found or sources else "review_local_references")
    for line,details in sorted(found.items()):
        proposal = dict(details)
        if a.brief:
            del proposal["source"]
        else:
            proposal["artifact_id"] = r.events["text"](rows[line]["artifact_id"],r.UNSAFE_CARD)
        report["proposals"].append(proposal)
    guard()
    if not selection:
        require(a.apply is None)
        return report
    request,operation,folder = selected_plan(r,app,records,db,repair,rows,policy,original,selection)
    pin = r.sha(repair.encode([operation,selection,sorted(a.from_group),hashes,skipped,redacted]))
    report.update(operation_sha256=operation,plan_sha256=pin,next_action="review_copy_and_apply",
                  copied_files_planned=sum(x["copy"] for x in selection))
    if a.apply is None:
        return report
    require(a.apply==pin and sys.platform in ("darwin","linux"))
    db.rollback()
    guard()
    # Re-check all scope boundaries before bringing only selected bytes across.
    scan,existing,groups = sync.discover(r,app)
    require(existing and eligible_files(r,app,scan,groups,retired,a.from_group)[1]==keys)
    copy_selected(r,app,folder,selection,guard)
    opt = SimpleNamespace(rollback=None,apply=operation,resume=None,request=True)
    actual = repair.run(opt,r,app,guard,db,prepared=repair.encode(request))
    require(actual["written"] and actual["operation_sha256"]==operation)
    report.update(written=True,revision=actual["revision"],changed=len(actual["changes"]),
                  backup_verified=actual["backup_verified"],ready=True,
                  next_action="verify_registered_materials_and_refresh_skill_sqlite")
    return report


def main(args,r,app,recheck):
    p = argparse.ArgumentParser(prog="project reconcile",allow_abbrev=False)
    p.add_argument("--json",required=True,action="store_true")
    p.add_argument("--brief",action="store_true",help="omit file names, source text and artifact IDs")
    p.add_argument("--from-group",action="append",default=[],metavar="ID",
                   help="also review eligible saved text from this approved isolated group")
    p.add_argument("--line",type=int,action="append",default=[],help="select a reviewed proposal by register line")
    p.add_argument("--shared-component",type=int,action="append",default=[],metavar="LINE",
                   help="acknowledge a separately reviewed shared component on one selected line")
    p.add_argument("--apply",help="apply the pinned selection via the ordinary repair journal")
    a = p.parse_args(args)
    if a.apply is not None and not a.line:
        p.error("review and select lines before applying")
    root = r.ROOT.lstat()
    with closing(r.connect(r.DB,write=a.apply is not None)) as db:
        with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
            require(os.path.samestat(root,r.ROOT.lstat()))
            report = run(a,r,app,recheck,db)
    code = 0
    if report["written"] and not app.load("project_flow",r.ROOT).after_write(r,app,recheck,report):
        code = 2
    print(json.dumps(report,sort_keys=True))
    return code
