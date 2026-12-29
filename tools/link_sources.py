"""Private, read-only leads from an isolated intake catalog. No locator I/O."""
from collections import deque
from functools import lru_cache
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


def archival_numbers(text):
    """Keep fund, inventory and case numbers distinct, including conflicts."""
    text = text.casefold().replace("_"," ")
    labels = (r"ф(?:онд[а]?)?|fond",r"оп(?:ись|иси)?|opis",r"дел[оа]|д|case|delo")
    sep = r"[\s.№:–—-]*"
    number = r"([0-9]{1,10})\b"
    result = [set(re.findall(r"\b(?:"+label+r")"+sep+number,text)) for label in labels]
    triple = r"\s*[-–—/]+\s*".join([number]*3)
    compact = r"\b(?:"+labels[0]+r")"+sep+triple
    codes = re.findall(compact,text)
    if not any(result):
        codes = re.findall(r"\b"+triple,text)
    for code in codes:
        for values,value in zip(result,code):
            values.add(value)
    return result


def same_log_scope(q,name,observed):
    expected = q["archive"]
    for left,right in zip(expected,observed):
        if len(left)>1 or len(right)>1 or (left and right and left!=right):
            return False
    if expected[2]:
        if any(observed):
            return bool(observed[2])
        return bool(expected[2].intersection(re.findall(r"\d+",name)))
    return bool(q["scope"] & fragment_words(name))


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
    archive = archival_numbers(context)
    if not any(archive):
        archive[2].update(re.findall(r"№\s*([0-9]{1,10})\b",context))
    return dict(posts=posts, terms=terms, screens=screens,
                count=int(count[1]) if count else None, years=years,
                archive=archive, scope=fragment_words(title+" "+get("place_as_written")))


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
    # structured_text has already checked syntax, duplicate keys and input bounds.
    # Only use numeric locations. Never copy hits, errors or other field values.
    years, pages = {}, set()
    count = unknown = ignored = 0
    for line_no,line in enumerate(io.StringIO(reader.decode(raw)),1):
        if not line.strip():
            continue
        count += 1
        row = json.loads(line, parse_int=str, parse_float=str)
        page = row.get("n")
        if (not {"yr","month","part","hits"} <= row.keys() or not isinstance(page,str)
                or not re.fullmatch(r"[0-9]{1,9}", page)):
            ignored += 1
            continue
        pages.add(int(page))
        year = row["yr"]
        if isinstance(year,str) and re.fullmatch(r"[12][0-9]{3}", year):
            years.setdefault(int(year),line_no)
        else:
            unknown += 1
    matched = count-ignored
    return dict(rows=count, matched_rows=matched, ignored_rows=ignored,
                first_year=min(years,default=None), last_year=max(years,default=None),
                distinct_pages=len(pages), repeated_pages=matched-len(pages),
                unknown_years=unknown, first_page=min(pages,default=None),
                last_page=max(pages,default=None), years=years)


# Total bytes read sequentially, not a simultaneous allocation. The independent
# tree/citation reader retains MAX_INPUT. PDFKit receives a single verified copy.
FRAGMENT_INPUT = 384*MIB


def fragment_limit(ext):
    return (128 if ext==".pdf" else 32)*MIB


PDF_HELPER = Path(__file__).absolute().with_name("pdf_text.swift")
SWIFT = ("/usr/bin/sandbox-exec","-p","(version 1)(allow default)(deny network*)","/usr/bin/swift")


@lru_cache(maxsize=1)
def prepare_pdfkit():
    """Compile SDK imports once per loaded adapter. This process never receives case data."""
    try:
        job = subprocess.run([*SWIFT,"-e","import Foundation; import PDFKit; import Darwin"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             timeout=240, cwd=PDF_HELPER.parent)
    except subprocess.TimeoutExpired:
        return "pdfkit_prepare_timeout"
    except OSError:
        return "pdfkit_prepare_failed"
    return None if not job.returncode else "pdfkit_prepare_failed"


def pdf_pages(raw, timeout, reader, unsafe, stats):
    """Prepare eagerly, before any file or batch reading deadline starts."""
    if (sys.platform!="darwin" or not raw or len(raw)>fragment_limit(".pdf") or not raw.startswith(b"%PDF-")
            or PDF_HELPER.is_symlink() or not PDF_HELPER.is_file()):
        return iter(())
    if timeout<=0:
        stats["limits_reached"] = True
        return iter(())
    try:
        before = PDF_HELPER.lstat()
    except OSError:
        return iter(())
    error = prepare_pdfkit()
    if error:
        stats[error] = stats.get(error,0)+1
        if error=="pdfkit_prepare_timeout":
            stats["limits_reached"] = True
        return iter(())
    return _pdf_blocks(raw,timeout,reader,unsafe,stats,before)


def _pdf_blocks(raw, timeout, reader, unsafe, stats, before):
    """Yield only checked pages. Never join across skipped pages or decoder blocks."""
    deadline = time.monotonic()+timeout
    start, total = 0, None
    try:
        # Keep the original bounds per invocation. A shared deadline and a cap
        # on invocations also bound hostile inputs that force tiny batches.
        for _ in range(16):
            current = PDF_HELPER.lstat()
            if (PDF_HELPER.is_symlink() or not os.path.samestat(before,current) or
                    (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=
                    (current.st_size,current.st_mtime_ns,current.st_ctime_ns)):
                return
            remaining = deadline-time.monotonic()
            if remaining<=0:
                raise Limit
            job = subprocess.run([*SWIFT,str(PDF_HELPER),str(start)], input=raw, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, timeout=remaining, cwd=PDF_HELPER.parent)
            if job.returncode or len(job.stdout)>4*MIB:
                return
            block = json.loads(job.stdout)
            if (not isinstance(block,dict) or type(block.get("start")) is not int or block["start"]!=start
                    or type(block.get("total")) is not int or not 1<=block["total"]<=2**31-1
                    or (total is not None and block["total"]!=total)):
                return
            pages = block.get("pages")
            if (not isinstance(pages,list) or not 1<=len(pages)<=min(512,block["total"]-start)
                    or not all(p is None or isinstance(p,str) for p in pages)
                    or sum(len(p.encode()) for p in pages if p)>2*MIB):
                return
            if total is None:
                total = block["total"]
                stats["pdf_pages_total"] += total
            for text in pages:
                start += 1
                if text is None:
                    stats["pdf_pages_unread"] += 1
                    stats["limits_reached"] = True
                    continue
                text = text.replace("\f","\n")
                if not text.strip():
                    stats["pdf_pages_empty"] += 1
                    continue
                if re.search(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]",text) or not reader.safe_value(text,unsafe):
                    stats["pdf_pages_unsafe"] += 1
                    continue
                try:
                    yield start,text
                except GeneratorExit:
                    stats["pdf_pages_partial"] += 1
                    raise
                stats["pdf_pages_read"] += 1
            if start==total:
                return
        raise Limit
    except (Limit,subprocess.TimeoutExpired):
        stats["limits_reached"] = True
    except (OSError,ValueError,RecursionError):
        return
    finally:
        if total is not None:
            stats["pdf_pages_unread"] += total-start


def text_lines(text):
    page = 1
    for line,value in enumerate(io.StringIO(text,newline=None),1):
        for i,part in enumerate(value.split("\f")):
            page += bool(i)
            yield line,page,part


def pdf_lines(pages):
    for page,text in pages:
        for line,value in enumerate(io.StringIO(text,newline=None),1):
            yield line,page,value


def fragments(artifacts, documents, reader, unsafe):
    """Scan selected (path, bytes) pairs once. No external I/O, excerpts or inferred coverage."""
    stats = dict(documents=0, input_bytes=0, skipped=0, limits_reached=False,
                 coverage_complete=False, pdf_text_layers=0, pdf_gaps=0,
                 pdf_pages_total=0, pdf_pages_read=0, pdf_pages_empty=0, pdf_pages_unsafe=0,
                 pdf_pages_unread=0, pdf_pages_partial=0, log_rows=0, log_ignored_rows=0, log_unknown_years=0,
                 log_gaps=0)
    queries, hits = {}, {}
    for row in artifacts:
        if len(queries)>=1024:
            stats["limits_reached"] = True
            break
        aid = row["artifact_id"].strip()
        queries[aid] = fragment_query(row)
        hits[aid] = []
    # Compare windows only against queries that share a term. Otherwise an
    # unrelated long document could exhaust the budget before a later PDF.
    vocab, thresholds = {}, {}
    for aid,q in queries.items():
        if not q["posts"] and len(q["terms"])>=2:
            thresholds[aid] = min(5,max(2,len(q["terms"])//4))
            for term in q["terms"]:
                vocab.setdefault(term,[]).append(aid)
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
            if len(raw)>min(fragment_limit(ext),FRAGMENT_INPUT-stats["input_bytes"]):
                stats["limits_reached"] = True
                stats["skipped"] += 1
                stats["pdf_gaps"] += ext==".pdf"
                stats["log_gaps"] += ext==".jsonl"
                continue
            stats["input_bytes"] += len(raw)
        anchors, matches, log = {}, {}, None
        windows = 0
        name = Path(original).name.casefold()
        image = ext in {".png",".jpg",".jpeg"}
        lines = ()
        if ext==".pdf":
            previous = stats["pdf_pages_total"],stats["pdf_pages_read"]
            lines = pdf_lines(pdf_pages(raw,min(pdf_seconds,30),reader,unsafe,stats))
            start_time = time.monotonic()
        elif not image:
            text, status = reader.extract(original, raw or b"", unsafe=unsafe, search=True)
            if not text or not reader.safe_value(text, unsafe):
                stats["log_gaps"] += ext==".jsonl"
                stats["skipped"] += 1
                stats["limits_reached"] |= status=="limit"
                continue
            try:
                if ext==".jsonl":
                    log = search_log(raw, reader)
                    stats["log_rows"] += log["rows"]
                    stats["log_ignored_rows"] += log["ignored_rows"]
                    stats["log_unknown_years"] += log["unknown_years"]
                    observed = archival_numbers(name)
                    log["missing_years"] = (log["last_year"]-log["first_year"]+1-len(log["years"])
                                            if log["years"] else None)
                    stats["log_gaps"] += bool(log["ignored_rows"] or log["unknown_years"]
                                              or log["missing_years"] or log["repeated_pages"])
                    if not log["years"]:
                        stats["skipped"] += 1
                        continue
                else:
                    if ext in {".html",".htm"}:
                        anchors = html_anchors(raw, reader)
                    if ext==".txt":
                        text = reader.plain_document(original, raw)[0]
                    lines = text_lines(text)
            except (ValueError,TypeError,AttributeError,RecursionError,reader.Refused):
                stats["skipped"] += 1
                stats["log_gaps"] += ext==".jsonl"
                continue
        for number,(line,page,part) in enumerate(lines,1):
            if number>250000:
                stats["limits_reached"] = True
                lines.close()
                break
            if wanted and ext in reader.PLAIN:
                for m in POST.finditer(part):
                    if m[1] in wanted:
                        anchors.setdefault(m[1], line)
            if not vocab:
                continue
            for start in range(0,len(part),448):
                # Clip only at complete word boundaries. A cut surname must
                # never be mistaken for an exact match to a shorter one.
                window = part[start:start+512]
                if start and part[start-1].isalnum():
                    window = re.sub(r"^[^\W_]+","",window)
                if start+512<len(part) and part[start+512].isalnum():
                    window = re.sub(r"(?<![^\W_])[^\W_]+$","",window)
                terms = fragment_words(window) & vocab.keys()
                if len(terms)<2:
                    continue
                windows += 1
                if windows>10000 or budget<=0:
                    stats["limits_reached"] = True
                    break
                counts = {}
                for term in sorted(terms):
                    budget -= len(vocab[term])
                    if budget<0:
                        stats["limits_reached"] = True
                        break
                    for aid in vocab[term]:
                        counts[aid] = counts.get(aid,0)+1
                for aid,count in counts.items():
                    if count>=thresholds[aid] and (aid not in matches or count>matches[aid]["shared_terms"]):
                        matches[aid] = dict(basis="query_terms",line=line,page=page,shared_terms=count)
            if (windows>10000 or budget<=0) and ext==".pdf":
                stats["limits_reached"] = True
                lines.close()
                break
        if ext==".pdf":
            pdf_seconds -= time.monotonic()-start_time
            total = stats["pdf_pages_total"]-previous[0]
            read = stats["pdf_pages_read"]-previous[1]
            stats["pdf_gaps"] += not read or read<total
            if not read and not matches:
                stats["skipped"] += 1
                continue
            stats["pdf_text_layers"] += 1
            for match in matches.values():
                match.update(pages_total=total,pages_read=read,partial_layer=read<total)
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
            elif log and q["count"] in (log["rows"],log["matched_rows"]) and q["years"]:
                span = min(q["years"]),max(q["years"])
                if same_log_scope(q,name,observed) and set(span)<=log["years"].keys():
                    exact = (span==(log["first_year"],log["last_year"]) and not log["unknown_years"]
                             and not log["ignored_rows"] and not log["missing_years"] and not log["repeated_pages"])
                    detail = dict(basis="log_scope_date_pages" if exact else "log_scope_partial_dates",
                                  line=log["years"][span[0]], **{k:v for k,v in log.items() if k!="years"})
            elif aid in matches:
                detail = matches[aid]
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
