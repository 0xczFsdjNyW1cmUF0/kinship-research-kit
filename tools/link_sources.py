"""Private, read-only leads from an isolated intake catalog. No locator I/O."""
from collections import deque
import os
from pathlib import Path
import re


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
    supported = reader.PLAIN | reader.OFFICE | {".json",".htm",".html",".eml"}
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
