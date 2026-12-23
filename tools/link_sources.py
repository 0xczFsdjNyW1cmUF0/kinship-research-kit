"""Private, read-only leads from an isolated intake catalog. No locator I/O."""
from collections import deque
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


MIB = 1024**2
MAX_INPUT = 192*MIB
MAX_TEXT = 64*MIB
MAX_TREE = 16*MIB
MAX_PEOPLE = 50000
MAX_CITATIONS = 16*MIB
MAX_PER_PERSON = 16384
MAX_LINKS = 128
CITATION_FIELDS = {"SOUR","PAGE","FILE","TITL","TEXT"}
EVENTS = {"BIRT","CHR","BAPM","DEAT","BURI","CREM","ADOP","RESI","CENS","OCCU","EVEN",
          "EMIG","IMMI","NATU","EDUC","GRAD","MARR","DIV","CONF","BARM","BASM"}


class Limit(Exception):
    pass


def checked(r,key,digest,limit):
    if limit<=0:
        raise Limit
    # Keep research.read's descriptor-relative traversal and exact spelling check.
    parts = Path(key).parts
    def check_name(fd,depth,part):
        if part not in os.listdir(fd):
            raise ValueError
        info = os.stat(part,dir_fd=fd,follow_symlinks=False)
        if depth==len(parts)-1 and info.st_size>limit:
            raise Limit
        return info
    try:
        raw = r.read(key,exact=True,_check_name=check_name)
    except (OSError,ValueError):
        raise ValueError("unavailable link source") from None
    if r.sha(raw)!=digest:
        raise ValueError("changed link source")
    if len(raw)>limit:
        raise Limit
    return raw


def tree_records(fields,reader,r,stats):
    records = {}
    people = {}
    families = []
    for depth,xid,tag,value,line in fields:
        if depth==0:
            kind,owner,parent,event = tag,xid,None,None
            if kind in {"INDI","SOUR","OBJE"}:
                records[owner] = ([],[])
            if kind=="INDI":
                people[owner] = dict(name="",years=[],names=[],events=[],refs=[])
            if kind=="FAM":
                families.append((set(),[]))
            continue
        if kind in {"INDI","FAM"}:
            if depth==1:
                event = None
                if kind=="FAM" and tag in {"HUSB","WIFE"} and re.fullmatch(r"@[^@\s]+@",value):
                    families[-1][0].add(value[1:-1])
                if tag in (EVENTS if kind=="INDI" else {"MARR","DIV"}):
                    events = people[owner]["events"] if kind=="INDI" else families[-1][1]
                    if len(events)<256:
                        event = dict(tag=tag,line=line)
                        events.append(event)
                    else:
                        stats["limits_reached"] = True
            elif depth==2 and event is not None and tag in {"DATE","PLAC","TYPE"} and value:
                # Never assemble a date and a place across events.
                if tag in event or len(value)>512 or not reader.safe_value(value,r.UNSAFE_CARD):
                    stats["skipped_fields"] += 1
                    event[tag] = ""
                else:
                    event[tag] = value
        if kind not in {"INDI","SOUR","OBJE"}:
            continue
        if depth==1:
            parent = tag
        if not value:
            continue
        if kind=="INDI" and depth==1 and tag=="NAME":
            if len(people[owner]["names"])<32 and len(value)<=512 and reader.safe_value(value,r.UNSAFE_CARD):
                people[owner]["names"].append(value)
                if not people[owner]["name"]:
                    people[owner]["name"] = value
            else:
                stats["skipped_fields"] += 1
        elif kind=="INDI" and depth==1 and tag=="REFN":
            if len(people[owner]["refs"])<64 and len(value)<=256 and reader.safe_value(value,r.UNSAFE_CARD):
                people[owner]["refs"].append(value)
            else:
                stats["skipped_fields"] += 1
        elif kind=="INDI" and depth==2 and tag=="DATE" and parent in EVENTS:
            if len(value)<=256 and reader.safe_value(value,r.UNSAFE_CARD):
                people[owner]["years"].extend(re.findall(r"(?<!\d)[0-9]{4}(?!\d)",value))
            else:
                stats["skipped_fields"] += 1
        elif tag in CITATION_FIELDS or tag=="OBJE":
            values,links = records[owner]
            ref = re.fullmatch(r"@([^@\s]+)@",value) if tag in {"SOUR","OBJE"} else None
            if ref:
                links.append(ref[1])
            elif tag in CITATION_FIELDS:
                if len(value)<=4096 and reader.safe_value(value,r.UNSAFE_CARD):
                    values.append(value)
                else:
                    stats["skipped_fields"] += 1
    for members, events in families:
        for owner in members:
            if owner in people:
                room = 256-len(people[owner]["events"])
                if len(events)>room:
                    stats["limits_reached"] = True
                people[owner]["events"].extend(events[:room])
    return people,records


def citations(person,records,reader,r,stats):
    # Only SOUR and OBJE pointers in this tree. Never traverse family links.
    queue = deque([person])
    seen = {person}
    rows = []
    remaining = min(MAX_PER_PERSON,MAX_CITATIONS-stats["citation_bytes"])
    truncated = False
    edges = 0
    while queue:
        values,links = records[queue.popleft()]
        for value in values:
            size = len(value.encode())+bool(rows)
            if size>remaining:
                truncated = True
                break
            rows.append(value)
            remaining -= size
        if truncated:
            break
        for link in links:
            edges += 1
            if edges>MAX_LINKS:
                truncated = True
                break
            if link in seen:
                continue
            seen.add(link)
            queue.append(link)
        if truncated:
            break
    if truncated:
        stats["limits_reached"] = True
        stats["partial_citations"] += 1
    result = "\n".join(rows)
    if not reader.safe_value(result,r.UNSAFE_CARD):
        stats["skipped_fields"] += 1
        return ""
    stats["citation_bytes"] += len(result.encode())
    return result


def sources(r,app,catalog,statuses=None):
    """Return texts keyed by physical copy, person rows and anonymous scope counters."""
    reader = app.load("onboard_text",r.ROOT)
    validator = app.load("validate_gedcom",r.ROOT)
    texts,trees = {},[]
    stats = dict(documents=len(catalog["documents"]),trees=len(catalog["trees"]),
                 input_bytes=0,text_bytes=0,citation_bytes=0,partial_texts=0,
                 skipped_fields=0,partial_citations=0,invalid_trees=0,limited_trees=0,
                 limited_documents=0,unsupported_documents=0,unsafe_documents=0,
                 unreadable_documents=0,skipped_people=0,limits_reached=False,
                 redacted=catalog.get("redacted",0),foreign_cases=catalog.get("foreign_cases",0),
                 coverage_complete=False)
    for key,digest in sorted(catalog["trees"].items()):
        try:
            if len(trees)>=MAX_PEOPLE:
                raise Limit
            raw = checked(r,key,digest,min(MAX_TREE,MAX_INPUT-stats["input_bytes"]))
            stats["input_bytes"] += len(raw)
            if raw.count(b"\n")+raw.count(b"\r")-raw.count(b"\r\n")>250000:
                raise Limit
        except Limit:
            stats["limited_trees"] += 1
            stats["limits_reached"] = True
            continue
        try:
            fields = validator.validated_fields(raw,numbered=True)
        except (ValueError,RecursionError,OverflowError):
            stats["invalid_trees"] += 1
            continue
        people,records = tree_records(fields,reader,r,stats)
        for person,info in people.items():
            if len(trees)>=MAX_PEOPLE:
                stats["limits_reached"] = True
                stats["skipped_people"] += 1
                continue
            if not person or len(person)>256 or not reader.safe_value(person,r.UNSAFE_CARD):
                stats["skipped_people"] += 1
                continue
            trees.append(dict(tree=key,person=person,name=info["name"],names=info["names"],
                              events=info["events"],refs=info["refs"],
                              years=list(dict.fromkeys(info["years"])),
                              citations=citations(person,records,reader,r,stats)))
    if statuses is None:
        statuses = {}
    supported = reader.SUPPORTED
    for key,digest in sorted(catalog["documents"].items()):
        original = key.removesuffix(".data") if key.startswith("imported-documents/") else key
        ext = Path(original).suffix.casefold()
        if ext not in supported or "krk-extracts" in Path(key).parts:
            statuses[key] = "unsupported"
            stats["unsupported_documents"] += 1
            continue
        try:
            limit = reader.input_limit(ext,search=True)
            raw = checked(r,key,digest,min(limit,MAX_INPUT-stats["input_bytes"]))
            stats["input_bytes"] += len(raw)
            text,status = reader.extract(original,raw,unsafe=r.UNSAFE_CARD,search=True)
            if status=="limit":
                raise Limit
            if not text:
                statuses[key] = "unsafe" if status=="unsafe" else "unreadable"
                stats["unsafe_documents" if status=="unsafe" else "unreadable_documents"] += 1
                continue
            if not reader.safe_value(text,r.UNSAFE_CARD):
                statuses[key] = "unsafe"
                stats["unsafe_documents"] += 1
                continue
            size = len(text.encode())
            if stats["text_bytes"]+size>MAX_TEXT:
                raise Limit
        except Limit:
            statuses[key] = "limited"
            stats["limited_documents"] += 1
            stats["limits_reached"] = True
            continue
        statuses[key] = "extracted" if status=="ok" else "partial"
        texts[key] = text
        stats["text_bytes"] += size
        stats["partial_texts"] += status!="ok"
    stats.update(texts=len(texts),people=len(trees),skipped_documents=stats["documents"]-len(texts),
                 skipped_trees=stats["limited_trees"]+stats["invalid_trees"])
    return texts,trees,stats


# Local fragment candidates are not replacements for missing originals.
POST = re.compile(r"(?<!\w)(?:post[-_]?|pp?|msg)([0-9]{1,20})(?!\w)", re.I)
STOP_WORDS = set("""
search archive record results forum message source query document page pages screenshot
поиск запроса запрос архив архива записи запись форум форума сообщение страницы страница
результаты скриншот скриншоты документ источник метрическая книга журнал строк строки
сплошное листание сканов свип записей страниц выписка данных проверка поиска найдено
""".split())


def fragment_words(text):
    return set(re.findall(r"(?<![^\W_])[^\W\d_]{5,64}(?![^\W_])", text.casefold())) - STOP_WORDS


def fragment_query(row):
    def get(key):
        return (row.get(key) or "")[:2048]
    locator = get("source_url_or_path")
    title = get("source_title")
    description = " ".join((title, get("archival_reference"), get("summary"), get("access_notes")))
    context = description+" "+locator
    posts = {m[1] for m in POST.finditer(context)
             if not re.fullmatch(r"p{1,2}\d+",m[0],re.I) or (m.start() and context[m.start()-1] in "/#")}
    terms = fragment_words(get("query") or get("query_description") or description)
    screens = re.findall(r"([\w.-]{4,96}?)(?:…|\.\.\.)\.?((?:png|jpe?g))\b", context.casefold())
    count = re.search(r"(?<!\d)([0-9]{1,6})\s*(?:строк\w*|запис\w*|rows?|lines?|records?)\b", locator, re.I)
    span = re.search(r"(?<!\d)([12]\d{3})\s*[-–—]\s*([12]\d{3})(?!\d)", title)
    years = [int(y) for y in span.groups()] if span else [int(y) for y in re.findall(r"(?<!\d)([12]\d{3})(?!\d)", title)]
    case = re.search(r"(?i)(?:\bдел[оа]|\bд\.|№|\bcase)\s*№?\s*([0-9]{1,10})\b", context)
    if not case:
        case = re.search(r"(?i)\bф\.?\s*\d+[-–/]\d+[-–/]([0-9]{1,10})\b", context)
    return dict(posts=posts, terms=terms, screens=screens,
                count=int(count[1]) if count else None, years=years,
                case=case[1] if case else None, scope=fragment_words(title+" "+get("place_as_written")))


def html_anchors(raw, reader):
    # Only id/name on a visible element. A hyperlink or quoted URL is not the post.
    class Anchors(reader.Visible):
        def handle_starttag(self, tag, attrs):
            if any(k=="style" and re.search(r"(?i)display\s*:\s*none|visibility\s*:\s*hidden",v or "")
                   for k,v in attrs) or (self.skip and tag==self.skip[-1]):
                attrs = [*attrs,("hidden",None)]
            super().handle_starttag(tag, attrs)
            if not self.skip:
                for key, value in attrs:
                    match = POST.fullmatch(value or "") if key in {"id","name"} else None
                    if match:
                        found.setdefault(match[1], self.getpos()[0])

    found = {}
    try:
        text = reader.decode(raw)
        encoding = "utf16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf8"
    except UnicodeDecodeError:
        text, encoding = raw.decode("cp1251"), "cp1251"
    parser = Anchors(encoding)
    parser.feed(text)
    parser.close()
    return found


def search_log(raw, reader):
    # Called only after structured_text validated all rows, keys and input bounds.
    years = set()
    pages = set()
    count = unknown = 0
    for line in io.StringIO(reader.decode(raw)):
        if not line.strip():
            continue
        row = json.loads(line, parse_int=str, parse_float=str)
        if not {"yr","month","part","n","hits"} <= row.keys():
            return None
        year, page = str(row["yr"]), str(row["n"])
        if not re.fullmatch(r"[0-9]{1,9}", page):
            return None
        if re.fullmatch(r"[12]\d{3}", year):
            years.add(int(year))
        else:
            unknown += 1
        pages.add(int(page))
        count += 1
    if years:
        return dict(rows=count, first_year=min(years), last_year=max(years), distinct_pages=len(pages),
                    unknown_years=unknown, first_page=min(pages), last_page=max(pages),years=years)


def pdf_text(raw, timeout):
    """Read the embedded text layer under the system network deny rule or return a gap."""
    helper = Path(__file__).absolute().with_name("pdf_text.swift")
    if (sys.platform!="darwin" or not raw or len(raw)>32*MIB or not raw.startswith(b"%PDF-")
            or helper.is_symlink() or not helper.is_file() or timeout<=0):
        return None
    try:
        job = subprocess.run(["/usr/bin/sandbox-exec","-p","(version 1)(allow default)(deny network*)",
                              "/usr/bin/swift",str(helper)], input=raw, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=timeout, cwd=helper.parent)
        if job.returncode or len(job.stdout)>4*MIB:
            return None
        pages = json.loads(job.stdout)
        if (not isinstance(pages,list) or not 1<=len(pages)<=512
                or not all(isinstance(p,str) for p in pages)
                or sum(len(p.encode()) for p in pages)>2*MIB):
            return None
        # Page separators come exclusively from the decoder's ordered array.
        return "\f".join(p.replace("\f","\n") for p in pages)
    except (OSError,ValueError,RecursionError,subprocess.TimeoutExpired):
        return None


def fragments(artifacts, documents, reader, unsafe):
    """Scan selected (path, bytes) pairs once. No external I/O, excerpts or inferred coverage."""
    stats = dict(documents=0, input_bytes=0, skipped=0, limits_reached=False,
                 coverage_complete=False, pdf_text_layers=0, pdf_gaps=0)
    queries, hits = {}, {}
    for row in artifacts:
        if len(queries)>=1024:
            stats["limits_reached"] = True
            break
        aid = row["artifact_id"].strip()
        queries[aid] = fragment_query(row)
        hits[aid] = []
    vocab = set().union(*(q["terms"] for q in queries.values()))
    wanted = set().union(*(q["posts"] for q in queries.values()))
    priority = {"post_anchor":0,"log_scope_date_pages":0,"log_scope_partial_dates":1,
                "screenshot_prefix":1,"post_mention":2,"query_terms":3}
    def rank(hit):
        return (priority[hit["basis"]],-hit.get("shared_terms",0),hit["file"].casefold(),hit["file"])
    pdf_seconds = 90
    budget = 2000000
    for path, raw in documents:
        key = str(path)
        original = reader.original_path(key)
        ext = Path(original).suffix.casefold()
        if stats["documents"]>=20000 or budget<len(queries):
            stats["limits_reached"] = True
            break
        stats["documents"] += 1
        budget -= len(queries)
        if ext not in reader.PLAIN | {".html",".htm",".log",".jsonl",".pdf",".png",".jpg",".jpeg"}:
            stats["skipped"] += 1
            continue
        if raw is not None:
            if len(raw)>MAX_INPUT-stats["input_bytes"]:
                stats["limits_reached"] = True
                stats["skipped"] += 1
                continue
            stats["input_bytes"] += len(raw)
        anchors, windows, log = {}, {}, None
        name = Path(original).name.casefold()
        image = ext in {".png",".jpg",".jpeg"}
        if not image:
            if ext==".pdf":
                start_time = time.monotonic()
                text = pdf_text(raw, min(pdf_seconds,30))
                pdf_seconds -= time.monotonic()-start_time
                status = "limit" if pdf_seconds<=0 or len(raw or b"")>32*MIB else "partial"
                if text and (not text.strip() or re.search(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]",text)):
                    text = None
            else:
                text, status = reader.extract(original, raw or b"", unsafe=unsafe, search=True)
            if not text or not reader.safe_value(text, unsafe):
                stats["pdf_gaps"] += ext==".pdf"
                stats["skipped"] += 1
                stats["limits_reached"] |= status=="limit"
                continue
            stats["pdf_text_layers"] += ext==".pdf"
            if ext in {".jsonl",".html",".htm"}:
                try:
                    if ext==".jsonl":
                        log = search_log(raw, reader)
                    else:
                        anchors = html_anchors(raw, reader)
                except (ValueError,TypeError,AttributeError,RecursionError,reader.Refused):
                    stats["skipped"] += 1
                    continue
            if ext!=".jsonl":
                if ext==".txt":
                    text = reader.plain_document(original, raw)[0]
                page = 1
                if text.count("\f")+text.count("\n")+text.count("\r")>250000:
                    stats["limits_reached"] = True
                    stats["skipped"] += 1
                    continue
                for line, value in enumerate(io.StringIO(text,newline=None),1):
                    for i, part in enumerate(value.split("\f")):
                        page += bool(i)
                        if wanted and ext in reader.PLAIN:
                            for m in POST.finditer(part):
                                if m[1] in wanted:
                                    anchors.setdefault(m[1], line)
                        if not vocab:
                            continue
                        for start in range(0,len(part),480):
                            window = part[start:start+512]
                            terms = fragment_words(window) & vocab
                            if len(terms)>=2:
                                if len(windows)>=10000:
                                    stats["limits_reached"] = True
                                    break
                                windows[line,page,start] = terms
        digest = hashlib.sha256(raw).hexdigest() if raw is not None else None
        for aid,q in queries.items():
            detail = None
            shared = q["posts"] & anchors.keys()
            if shared:
                detail = dict(basis="post_anchor" if ext in {".htm",".html"} else "post_mention",
                              line=min(anchors[p] for p in shared))
            elif image and any(name.startswith(prefix) and name.endswith("."+suffix)
                               for prefix,suffix in q["screens"]):
                detail = dict(basis="screenshot_prefix", line=None)
            elif log and q["count"]==log["rows"] and q["years"]:
                scope = (q["case"] in re.findall(r"\d+",name) if q["case"] else
                         bool(q["scope"] & fragment_words(name)))
                span = min(q["years"]),max(q["years"])
                if scope and set(span)<=log["years"]:
                    exact = span==(log["first_year"],log["last_year"]) and not log["unknown_years"]
                    detail = dict(basis="log_scope_date_pages" if exact else "log_scope_partial_dates",
                                  line=1, **{k:v for k,v in log.items() if k!="years"})
            elif not q["posts"] and len(q["terms"])>=2:
                for (line,page,_),terms in windows.items():
                    budget -= 1
                    if budget<0:
                        stats["limits_reached"] = True
                        break
                    common = q["terms"] & terms
                    threshold = min(5,max(2,len(q["terms"])//4))
                    if len(common)>=threshold:
                        detail = dict(basis="query_terms", line=line, page=page, shared_terms=len(common))
                        break
            if detail:
                candidates = hits[aid]
                candidate = dict(file=key, sha256=digest, **detail)
                if digest and detail["basis"]=="query_terms" and any(
                        prev["sha256"]==digest for prev in candidates):
                    continue
                candidates.append(candidate)
                candidates.sort(key=rank)
                if len(candidates)>16:
                    candidates.pop()
                    stats["limits_reached"] = True
    return hits, stats
