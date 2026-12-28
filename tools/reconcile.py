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
HTTP = re.compile(br"http",re.I)


def require(ok):
    if not ok:
        raise ValueError("review the source selection, approval and workspace state")


def context(r,app):
    skill = app.load("skill_changes",r.ROOT)
    info = skill.inspect(None,r,app)
    rules = app.load("agent_link",r.ROOT).inspect_instructions(r,app)
    require(skill.allows_local(info) and not rules["conflict"])
    return r.sha(app.load("link_repair",r.ROOT).encode([info,rules["review_sha256"]]))


def eligible_files(r,app,scan,groups,retired,selected,*,registered_groups=False):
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
    protected = r.case_format["protected_roots"](scan["files"])
    blocked = {move.root_of(group) for group in scan["held_groups"]}
    for group in groups:
        directory = Path(group)
        if not protected.isdisjoint((directory,*directory.parents)):
            blocked.add(move.root_of(group))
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
        if root in blocked or any(p in stops and p!=root for p in path.parents):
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
    require(len({x["id"] for x in sources})==len(sources) and len(selected)==len(set(selected)))
    if registered_groups:
        # A caller that has already selected register groups may include ones
        # containing only scans. No text from an unselected group is opened.
        require(set(selected)<={"g-"+r.sha(g.encode("utf-8"))[:16] for g in groups if g!="registers"})
    else:
        require(len(selected)==sum(x["selected"] for x in sources))
    withheld = sum(move.root_of(k) in blocked for k in groups if k!="registers")
    return sources,keys,skipped,withheld


def text_scope(sources,groups,scan,brief,hashed,withheld):
    """Describe the selection without opening any unselected group's documents."""
    remaining = [entry for entry in sources if not entry["selected"]]
    scope = dict(eligible_groups=len(sources),selected_groups=len(sources)-len(remaining),
                 unselected_groups=len(remaining),unselected_files=sum(entry["files"] for entry in remaining),
                 selected_files=sum(entry["files"] for entry in sources if entry["selected"]),
                 selected_hashed_files=sum(entry["hashed_files"] for entry in sources),
                 active_hashed_files=hashed[None],
                 protected_groups=withheld,
                 groups_without_eligible_text=len(set(groups)-{"registers"})-len(sources)-withheld,
                 excluded_register_groups=scan["excluded_groups"],same_case_required=False,
                 cross_group_leads_only=True)
    if remaining and not brief:
        # A fresh read-only comparison. Never carry a row, prior plan, or approval
        # into a different search scope. New groups require a fresh selection.
        scope["if_all_authorized_preview_argv"] = ["project","reconcile","--json"] + [
            arg for entry in sources for arg in ("--from-group",entry["id"])]
    return scope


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


def address_spans(text):
    """Same boundaries as ADDRESS.finditer, skip prose without a URL prefix."""
    # str.lower() can expand a Unicode character. Never reuse shifted offsets.
    search=text.lower() if any(prefix in text for prefix in ("H","hT","htT","httP")) else text
    if len(search)!=len(text):
        yield from ADDRESS.finditer(text)
        return
    at=0
    while (at:=search.find("http",at))>=0:
        hit=ADDRESS.match(text,at)
        if hit:
            yield hit
        at=hit.end() if hit else at+4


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
            if group:
                # The text search does not establish that two register sets describe
                # the same case. Never confer the target's evidentiary status on a copy.
                why["lead_only"] = True
            candidate = dict(line=line,source=key,sha256=digest,group=group,copy=bool(group),**why)
            # Multiple physical copies of one digest confer no extra weight.
            current = hits[line].get(digest)
            if current is None or group is None and current["copy"]:
                hits[line][digest] = candidate
        if not raw or digest in seen_pins:
            return
        if ext!=".jsonl" and b"http" not in raw and not HTTP.search(raw):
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
            addresses = {hit[0] for hit in address_spans(text)}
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
            visible=set()
            stripped=[]
            last=0
            for hit in address_spans(prose):
                visible.add(hit[0])
                stripped.append(prose[last:hit.start()])
                last=hit.end()
            stripped.append(prose[last:])
            body=tokens(" ".join(stripped))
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


def media_inventory(r,app,scan,directory):
    """Check competing names in the two authorized cases without reading other media."""
    intake = app.load("intake",r.ROOT)
    yield from intake.scope(r,app,scan=scan)["documents"]
    move = app.load("onboard_move",r.ROOT)
    root = move.root_of(directory)
    other = r.case_format["other_roots"](scan["files"],directory)
    allowed = intake.document_filter(r,app,app.load("local_index",r.ROOT),move)
    for key in scan["files"]:
        if not key.startswith(root.as_posix()+"/") or not allowed(key):
            continue
        if not any(parent in other and parent.is_relative_to(root) for parent in Path(key).parents):
            yield key


def pinned_media(r,app,db,scan,groups,records,retired,holds,key,digest):
    """Propose one reviewed media file only when both cases already pin the same bytes."""
    fmt = r.case_format
    require(re.fullmatch("[0-9a-f]{64}",digest) and key not in retired and key not in holds and digest not in holds)
    intake = app.load("intake",r.ROOT)
    def unique(rows):
        require(not any(pin==digest for row in rows for _,pin in intake.components(row) or ()))
        return [row for row in rows if row.get("sha256","").strip().lower()==digest]
    matches = unique([row for _,row in records])
    require(len(matches)==1 and not matches[0].get("local_path"))
    row, = matches
    line = next(n for n,entry in records if entry is row)
    require(not scan_frames(r,app,scan,records)(row))
    registers = app.load("register_groups",r.ROOT)
    witness,previous = registers.matching_case(r,app,db,scan,groups,key,tree=False)
    old = previous[row["artifact_id"].strip()]
    require(unique(previous.values())==[old] and
            all(row.get(k,"")==old.get(k,"") for k in ("archival_reference","source_url_or_path")))
    for item in (row,old):
        require(intake.components(item)==[] and not fmt["source_snapshot"](item)
                and item.get("legibility","").strip().casefold() not in BAD_SCAN
                and item.get("source_url_or_path") not in holds and item.get("local_path") not in holds)
    links = app.load("relink",r.ROOT)
    refs = links.references(row.get("source_url_or_path",""))
    require(len(refs)<=1 and None not in refs)
    claims = links.media_owners([*(v for _,v in records),*previous.values()],intake.components)
    def conflicts(current):
        named = links.named_media(claims,media_inventory(r,app,current,witness[0]))
        return links.media_conflicts(claims,named,row["artifact_id"].strip(),key)
    raw = r.read(key,exact=True,limit=registers.MAX_GROUP)
    ext = Path(key).suffix.casefold()
    require(r.sha(raw)==digest and app.load("capture",r.ROOT).suffix(raw)==
            {".jpeg":".jpg",".tiff":".tif"}.get(ext,ext))
    proposal = dict(line=line,source=key,sha256=digest,group="g-"+r.sha(witness[0].encode("utf-8"))[:16],
                    copy=True,basis="same_digest",lead_only=fmt["lead_only"](row),other_candidates=0)
    return proposal,witness,conflicts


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
        basis = "same_digest" if item["basis"]=="same_digest" else "reviewed_lead" if lead else "reviewed_source"
        request["changes"].append(dict(artifact_id=row["artifact_id"].strip(),
            file=key,sha256=item["sha256"],basis=basis))
    record,_ = repair.plan(r,app,original,request,r.head(db,repair.KEY)[0],policy)
    return request,r.sha(repair.encode(record)),folder


def copy_selected(r,app,folder,selection,guard,limit):
    """Only copy reviewed bytes to a new case-local directory. Safe to resume."""
    wanted = {item["sha256"]+Path(item["source"]).suffix.casefold():item
              for item in selection if item["copy"]}
    if not wanted:
        return
    require(len(wanted)==sum(x["copy"] for x in selection))
    dest = r.ROOT/folder
    parent = r.ROOT.lstat()
    def verify(path,identity):
        require(os.path.samestat(parent,r.ROOT.lstat()) and os.path.samestat(identity,path.lstat()))
        app.check_folder(r.ROOT)
        app.check_folder(path)
        state = path.lstat()
        require(set(os.listdir(path))==wanted.keys())
        for name,item in wanted.items():
            require(r.sha(r.read(path.name+"/"+name,exact=True,limit=limit))==item["sha256"])
        after = path.lstat()
        require(os.path.samestat(identity,after) and state.st_ctime_ns==after.st_ctime_ns
                and os.path.samestat(parent,r.ROOT.lstat()))
        return state
    if not os.path.lexists(dest):
        # A failed or replaced directory must never be recursively removed.
        stage = Path(tempfile.mkdtemp(prefix=".krk-transfer-",dir=r.ROOT))
        identity = stage.lstat()
        app.check_folder(stage)
        for name,item in wanted.items():
            raw = r.read(item["source"],exact=True,limit=limit)
            require(r.sha(raw)==item["sha256"])
            require(shutil.disk_usage(r.ROOT).free>=5*1024**3+len(raw))
            r.boundary["write_child"](stage,identity,name,raw)
        sync = app.load("link_repair",r.ROOT).sync_directory
        sync(stage)
        guard()
        state = verify(stage,identity)
        r.case_format["publish"](stage,dest,parent=parent,expected=state)
        sync(r.ROOT)
    else:
        identity = dest.lstat()
    verify(dest,identity)


def run(a,r,app,recheck,db):
    sync = app.load("register_sync",r.ROOT)
    repair = app.load("link_repair",r.ROOT)
    workspace = r.workspace_id()
    policy = context(r,app)
    selection = []
    witness = None
    writing = False
    registers = app.load("register_groups",r.ROOT)
    limit = registers.MAX_GROUP if a.pinned_copy else MAX_FILE
    def guard(*,repairing=False):
        recheck()
        require(workspace==r.workspace_id() and policy==context(r,app))
        require(r.read(app.MARK,exact=True)==app.manifest(r))
        db.check_paths()
        if witness:
            current,existing,sets = sync.discover(r,app)
            directory,active,prior = witness
            require(existing and registers.peer_group(r,app,current,sets,a.pinned_copy[0],tree=False)==directory)
            require(set(sets[directory])==prior.keys() and set(sets["registers"])==active.keys())
            registers.checked_files(r,dict(directory=directory,files=prior))
            # Repair verifies the active artifact register on both sides of its
            # atomic replacement. Keep every other active CSV bound too.
            registers.checked_files(r,dict(directory="registers",files={
                k:v for k,v in active.items() if not repairing or k!=repair.NAME}))
            require(not locator_conflicts(current))
            require(not scan_frames(r,app,current,records)(rows[item_line]))
            require(r.sha(r.read(a.pinned_copy[0],exact=True,limit=limit))==a.pinned_copy[1])
        elif selection:
            if writing:
                # The selected bytes may still match after their folder has
                # become a separate collection. Recheck before publication too.
                current,existing,sets = sync.discover(r,app)
                require(existing and eligible_files(r,app,current,sets,retired,a.from_group)[1]==keys)
            for item in selection:
                require(r.sha(r.read(item["source"],exact=True,limit=limit))==item["sha256"])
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
    if a.pinned_copy:
        item,witness,locator_conflicts = pinned_media(r,app,db,scan,groups,records,retired,holds,*a.pinned_copy)
        reasons = locator_conflicts(scan)
        if reasons:
            recheck()
            action = ("compare_named_and_hashed_files_before_human_correction" if "named_copy_present" in reasons
                      else "compare_records_and_verify_file_origin")
            return dict(schema=1,revision=r.revision(db),ready=False,network_authorized=False,
                        kinship_verified=False,written=False,selected=0,changed=0,proposals=[],
                        plan_sha256=None,error="pinned_copy_locator_conflict",line=item["line"],
                        locator_conflicts=reasons,next_action=action)
        if not a.line:
            # Also validate the exact destination when only listing a pinned proposal.
            selected_plan(r,app,records,db,repair,rows,policy,original,[item])
        item_line = item["line"]
        found = {item_line:item}
        sources,conflicts,blocked,skipped,redacted = [],0,0,{},0
        hashes = {item["source"]:item["sha256"]}
    else:
        sources,keys,redacted,withheld = eligible_files(r,app,scan,groups,retired,a.from_group)
        found,conflicts,blocked,skipped,hashes = candidates(r,app,records,keys,holds,scan_frames(r,app,scan,records))
        hashed = Counter(keys[k] for k in hashes)
    require(len(set(a.line))==len(a.line) and set(a.line)<=found.keys())
    selection.extend(found[i] for i in sorted(a.line))
    require(len(set(a.shared_component))==len(a.shared_component) and
            set(a.shared_component)=={i["line"] for i in selection if i.get("shared_component")})
    for item in sources:
        item["hashed_files"] = hashed[item["id"]]
        if a.brief:
            del item["group"]
        else:
            names = groups[item["group"]]
            item["text_root"] = r.case_format["group_root"](item["group"]).as_posix()
            item["register_names"] = "complete" if r.case_format["REQUIRED"].issubset(names) else "partial"
    report = dict(schema=1,revision=r.revision(db),network_authorized=False,kinship_verified=False,
        sources=sources,scanned=len(hashes),skipped=skipped,redacted=redacted,scan_holds=blocked,
        ambiguous=conflicts,coverage_inferred=False,ready=False,proposals=[],plan_sha256=None,
        selected=len(selection),changed=0,written=False,backup_verified=False,
        next_action="review_sources_and_select_lines" if found or sources else "review_local_references")
    if not witness:
        report["text_scope"] = text_scope(sources,groups,scan,a.brief,hashed,withheld)
        if report["text_scope"]["unselected_groups"] and not selection:
            report["next_action"] = "review_authorized_text_groups_together"
    report["pins_without_path"] = sum(not row.get("local_path") and bool(repair.HASH.fullmatch(
        row.get("sha256","").strip().lower())) for _,row in records)
    if report["pins_without_path"] and not witness:
        report["reviewed_media_argv"] = ["project","reconcile","--pinned-copy","RELATIVE_PATH","SHA256","--json"]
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
    inputs = [operation,selection,sorted(a.from_group),hashes,skipped,redacted]
    if witness:
        inputs.append(witness)
    pin = r.sha(repair.encode(inputs))
    report.update(operation_sha256=operation,plan_sha256=pin,next_action="review_copy_and_apply",
                  copied_files_planned=sum(x["copy"] for x in selection))
    if a.apply is None:
        return report
    require(a.apply==pin and sys.platform in ("darwin","linux"))
    db.rollback()
    writing = True
    guard()
    copy_selected(r,app,folder,selection,guard,limit)
    opt = SimpleNamespace(rollback=None,apply=operation,resume=None,request=True)
    actual = repair.run(opt,r,app,lambda:guard(repairing=True),db,prepared=repair.encode(request))
    require(actual["written"] and actual["operation_sha256"]==operation)
    report.update(written=True,revision=actual["revision"],changed=len(actual["changes"]),
                  backup_verified=actual["backup_verified"],ready=True,
                  next_action="verify_registered_materials_and_refresh_skill_sqlite")
    report["pins_without_path"] -= int(bool(witness))
    return report


def main(args,r,app,recheck):
    p = argparse.ArgumentParser(prog="project reconcile",allow_abbrev=False)
    p.add_argument("--json",required=True,action="store_true")
    p.add_argument("--brief",action="store_true",help="omit file names, source text and artifact IDs")
    p.add_argument("--from-group",action="append",default=[],metavar="ID",
                   help="repeat for each authorized group in one text comparison, including partial sets. "
                        "Cross-group text is a lead only. Pinned media require a matching earlier case")
    p.add_argument("--pinned-copy",nargs=2,metavar=("PATH","SHA256"),
                   help="review one missing media path with the same prior digest in both register sets")
    p.add_argument("--line",type=int,action="append",default=[],help="select a reviewed proposal by register line")
    p.add_argument("--shared-component",type=int,action="append",default=[],metavar="LINE",
                   help="acknowledge a separately reviewed shared component on one selected line")
    p.add_argument("--apply",help="apply the pinned selection via the ordinary repair journal")
    a = p.parse_args(args)
    if a.pinned_copy and (a.from_group or a.shared_component):
        p.error("review pinned media separately from text or shared components")
    if a.apply is not None and not a.line:
        p.error("review and select lines before applying")
    root = r.ROOT.lstat()
    with closing(r.connect(r.DB,write=a.apply is not None)) as db:
        with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
            require(os.path.samestat(root,r.ROOT.lstat()))
            report = run(a,r,app,recheck,db)
    code = 2 if report.get("error") else 0
    if report["written"] and not app.load("project_flow",r.ROOT).after_write(r,app,recheck,report):
        code = 2
    print(json.dumps(report,sort_keys=True))
    return code
