"""Derived, case-local material catalog. Locators are data, never paths to open."""
from collections import defaultdict, Counter
import json
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata


MEDIA = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".pdf", ".webp"}
NOTES = {".md", ".markdown", ".txt"}
MISSING = {"", "-", "?", "unknown", "none", "n/a", "неизвестно", "нет"}
HASH = re.compile("[0-9a-f]{64}")
TEMP_LOG = re.compile(
    r"(?i)^agent-capture:\s*[^/\\:\r\n]{0,80}(?:/tmp/|/private/tmp/|%TEMP%[\\/])"
    r"([\w.-]{1,160}\.jsonl)(?:\s+.*)?$")
NAME = re.compile(r"(?i)(?:^|[/\\\s(])([\w.-]+\.(?:md|markdown|txt|png|jpe?g|tiff?|pdf|webp|jsonl))(?=$|[\s);,])")
PREFIX = re.compile(r"(?i)(?<![\w-])([\w-]{6,})(?:…|\.{3})\.?(png|jpg|jpeg|tif|tiff|pdf|webp)\b")
UNREADABLE = {"partial", "poor", "unclear", "illegible", "unreadable"}
LONG_ID = re.compile(r"(?<!\d)[1-9]\d{6,18}(?!\d)")
SERIES = re.compile(r"(?<!\d)(\d{1,9})([-/])(\d{1,9})\2(\d{1,9})(?!\d)")
SHEET = re.compile(r"(?i)(?<![^\W_])(?:лист|изобр(?:ажение)?|sheet|frame|кадр|scan|л|l|f)[. =_-]*0*(\d{1,7})(?!\d)")


def require(ok, message="invalid material catalog"):
    if not ok:
        raise ValueError(message)


def norm(value):
    return unicodedata.normalize("NFC", value).casefold().replace("ё","е").strip()


def identity(r, value):
    return r.sha(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",",":")).encode())


def ids(text):
    return {i.strip() for i in re.split("[;,]", text) if i.strip()}


def origin_id(r, directory):
    return "g-"+r.sha(directory.encode("utf-8"))[:16]


def promised(row):
    """Classify by the declared purpose first. Never discard an existing pin."""
    value = row.get("source_url_or_path","").strip()
    if row.get("local_path") or row.get("sha256","").strip():
        return "pinned"
    kind = norm(row.get("source_type","")).replace("_","-")
    if kind=="search-log" and TEMP_LOG.fullmatch(value) and len(NAME.findall(value))==1:
        return "temporary_search_log"
    if kind in {"search-log","negative","negative-search","negative-result","search-result"}:
        return "search_history"
    if kind in {"ocr","print-ocr","recognized-text"}:
        return "derived_ocr"
    if kind in {"transcript","transcription","web-extract","text-extract","excerpt","extract"}:
        return "transcript"
    if kind in {"agent-report","worklog","checkpoint","research-report"}:
        return "research_note"
    if kind in {"family-testimony","oral","testimony","hypothesis","family-memory","user-hypothesis"}:
        return "narrative"
    if PREFIX.search(value):
        return "collection"
    if kind in {"screenshot","archival-record-image","image-of-original","scan-download"}:
        return "image"
    return "citation"


def document_ids(row):
    return {v for field in ("source_url_or_path","archival_reference","source_title")
            for v in LONG_ID.findall(row.get(field,""))}


def material_type(row,origins):
    category=promised({**row,"sha256":"","local_path":""})
    kind,_=origins.classification(row)
    if category=="citation" and kind in {"testimony","hypothesis","negative_search","extract"}:
        category=kind
    return category


def physical(r,rows,verified,intake,focus=None,*,context=None,readings=None):
    """One verified byte identity can serve many facts. Copies do not add support."""
    data = defaultdict(lambda:dict(paths=set(),artifacts=set(),people=set(),claims=set(),
                                   groups=set(),roles=set(),components=set(),related_sha256=set(),
                                   counterclaims=set(),reading_artifacts=set(),related_artifacts=set()))
    linked=defaultdict(set)
    source_groups=defaultdict(set)
    for aid,row in rows.items():
        group=norm(row.get("independence_group",""))
        if group not in MISSING:
            source_groups[group].add(aid)
        parts = intake.components(row) or []
        pins=list(intake.artifact_pins(r,row))
        review=(readings or {}).get(aid)
        if review and review["status"] in {"read","unclear","unreadable"}:
            for key,pin in review["files"]:
                data[pin]["reading_artifacts"].add(aid)
                pins.append((key,pin))
        for key,pin in pins:
            if not key or not pin or verified.get(key)!=pin:
                continue
            item = data[pin]
            item["paths"].add(key)
            item["artifacts"].add(aid)
            item["people"].update(ids(row.get("person_ids","")))
            item["claims"].update(ids(row.get("related_claim_ids","")))
            if context:
                for role,cid,people in context.edges(aid):
                    if role=="search_target":
                        continue
                    item["people"].update(people)
                    if role in {"related_claim","claim_support","claim_against"}:
                        item["claims"].add(cid)
                    if role=="claim_against":
                        item["counterclaims"].add(cid)
            linked[aid].add(pin)
            group = row.get("independence_group","").strip()
            if norm(group) not in MISSING:
                item["groups"].add(group)
            item["roles"].add(row.get("source_type","") or "unspecified")
            if (key,pin) in parts:
                item["components"].add(aid)
    # Keep page and crops separately identifiable. Collection membership is
    # a navigation edge, never a new independent source or a confidence vote.
    for pin,item in data.items():
        item["same_group_artifacts"]=set()
        item["reading_versions"]=set()
        for aid in item["artifacts"]:
            item["related_sha256"].update(linked[aid]-{pin})
            group=norm(rows[aid].get("independence_group",""))
            item["same_group_artifacts"].update(source_groups[group]-item["artifacts"])
            review=(readings or {}).get(aid)
            if review and review["status"] in {"read","unclear","unreadable"}:
                item["reading_versions"].add(identity(r,rows[aid]["krk_review"]))
        for related in item["related_sha256"]:
            item["related_artifacts"].update(data[related]["artifacts"]-item["artifacts"])
    visible=set(data) if not focus else linked[focus]
    return [dict(sha256=pin, independent_copies=False,
                 **{k:sorted(v) for k,v in item.items()})
            for pin,item in sorted(data.items()) if pin in visible]


def existing_ocr(r,app):
    """Consult local print caches only. No OCR process, writes or fallback recognizer."""
    index=app.load("local_index",r.ROOT)
    folder=index.CACHE/"vision"
    if not os.path.lexists(index.CACHE):
        return lambda pin: (None,None)
    app.check_folder(index.CACHE)
    if not os.path.lexists(folder):
        return lambda pin: (None,None)
    app.check_folder(folder)
    if sys.platform=="darwin":
        helper=Path(__file__).with_name("vision_local.swift")
        require(not helper.is_symlink() and helper.is_file(),"untrusted OCR helper")
        engine=r.sha(helper.read_bytes()+os.uname().release.encode())
    else:
        if index.ocr["probe"]()["status"]=="unavailable":
            return lambda pin: (dict(state="engine_unavailable"),None)
        engine=index.ocr["setup"]()[2]

    def cached(pin):
        key=r.sha((engine+pin).encode())
        path=folder/(key+".json")
        app.check_folder(index.CACHE)
        app.check_folder(folder)
        if not os.path.lexists(path):
            return None,None
        try:
            raw=r.boundary["read_private"](path,limit=16*1024**2)
            lines=index.vision_data(raw)["lines"]
        except (ValueError,OSError,RecursionError,TypeError):
            return dict(state="invalid_cache",key=key),None
        return (dict(state="cached_lead",key=key,cache_sha256=r.sha(raw),lines=len(lines),
                     human_review_required=True),"\n".join(item["text"] for item in lines))
    return cached


def add_ocr(r,app,catalog,documents):
    available=0
    for item in documents:
        if not any(Path(key).suffix.casefold() in {".jpg",".jpeg",".png"} for key in item["paths"]):
            continue
        summary,_=catalog["cached_ocr"](item["sha256"])
        if summary:
            item["print_ocr"]=summary
            available+=int(summary["state"]=="cached_lead")
    return available


def content_signals(bio,context,row,text):
    """Small, reproducible hints. One name span at a time, never an identity verdict."""
    query=bio.query(context,row)
    signals=Counter()
    years=query["years"]
    terms=query["places"]
    types=query["events"]|query["event_hints"]
    sample=text[:256*1024]
    for line in sample.splitlines():
        words=bio.tokens(line)
        if any(len(name)>=2 and name<=words for name in query["names"]):
            signals["name_lines"]+=1
        if terms & words:
            signals["place_lines"]+=1
        if years and years & bio.years(line):
            signals["year_lines"]+=1
    return dict(**signals,event_types=sorted(types & bio.events(sample)) if types else [],
                incomplete=len(text)>len(sample) or not query["complete"],identity_verified=False)


def compare_file(r,app,catalog,row,item,db,archives):
    result={k:item[k] for k in ("source","sha256","origin","version")}
    ext=Path(item["source"]).suffix.lower()
    text=None
    if ext in NOTES:
        raw=app.load("migration_actions",r.ROOT).source_bytes(item,db,r,app,archives)
        text=raw.decode("utf-8-sig")
    elif ext in {".jpg",".jpeg",".png"}:
        result["print_ocr"],text=catalog["cached_ocr"](item["sha256"])
    if text:
        result["content"]=content_signals(app.load("biography",r.ROOT),catalog["context"],row,text)
    return result


def scope(r,app,scan,groups,retired,selected):
    """Select indexed names only. Reuse an existing pin without opening its siblings."""
    intake = app.load("intake",r.ROOT)
    move = app.load("onboard_move",r.ROOT)
    allowed = intake.document_filter(r,app,app.load("local_index",r.ROOT),move)
    owners = defaultdict(list)
    for group in app.load("register_sync",r.ROOT).groups_from_scan(r,scan):
        if group!="registers":
            owners[move.root_of(group)].append(group)
    require(Path(".") not in owners,"ambiguous active root")
    protected = r.case_format["protected_roots"](scan["files"])
    stops = r.case_format["other_roots"](scan["files"])
    blocked = {move.root_of(g) for g in scan["held_groups"]}
    selected_roots = {}
    manifest = {}
    for folder,siblings in owners.items():
        if len(siblings)!=1 or folder in blocked or not protected.isdisjoint((folder,*folder.parents)):
            continue
        directory = siblings[0]
        if directory not in groups:
            continue
        token = origin_id(r,directory)
        require(token not in manifest)
        manifest[token] = directory
        if selected is None or token in selected:
            selected_roots[folder] = token
    if selected is not None:
        require(set(selected)<=manifest.keys(),"review current group IDs")
    def owner(key,*,historical=False):
        p = Path(key)
        if (key in retired and not historical) or not allowed(key) or r.boundary["RECOVERY_BUNDLE"].fullmatch(p.parts[0]):
            return False
        try:
            r.events["text"](key,r.UNSAFE_CARD)
        except ValueError:
            return False
        parents = [d for d in p.parents if d in owners]
        if not parents and stops.isdisjoint(p.parents):
            return "active"
        if len(parents)==1 and parents[0] in selected_roots and not any(
                d in stops and d!=parents[0] for d in p.parents):
            return selected_roots[parents[0]]
        return False
    return manifest,owner


def readable(r, key, limit):
    st = (r.ROOT/key).lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_size>limit:
        return False
    try:
        if not r.boundary["windows"]:
            r.boundary["restricted"](st)
        return True
    except ValueError:
        return False


def scanned_names(rows):
    names=set()
    prefixes=set()
    for row in rows.values():
        value = row.get("source_url_or_path","")
        names.update(norm(k) for k in NAME.findall(value))
        prefixes.update((norm(k),norm(ext)) for k,ext in PREFIX.findall(value))
    return names,prefixes


def inspect(r, app, db, scan, groups, records, retired, selected, archives, *, catalog_only=False):
    """Bound comparison to an explicit scope and a single verified database revision."""
    intake=app.load("intake",r.ROOT)
    reconcile=app.load("reconcile",r.ROOT)
    archive=app.load("link_archive",r.ROOT)
    links=app.load("relink",r.ROOT)
    manifest,owner=scope(r,app,scan,groups,retired,selected)
    rows={row["artifact_id"].strip():row for _,row in records}
    requested=intake._pinned(r,app,scan,records,None,None)
    registered=set()
    defects=[]
    for aid,row in rows.items():
        snapshot=r.case_format["source_snapshot"](row)
        if intake.components(row) is None or snapshot and snapshot["state"]=="invalid":
            defects.append(aid)
        for key,pin in intake.artifact_pins(r,row):
            if key:
                if key not in requested or not HASH.fullmatch(pin) or key in retired:
                    defects.append(aid)
                else:
                    registered.add(key)
    reviews=list(r.review["scan_rows"](db))
    holds={v for x in reviews if x["status"]!="possible" for v in (x["file"],x["sha256"])}
    names,prefixes=scanned_names(rows)
    interests={token for row in rows.values() if norm(row.get("legibility","")) in UNREADABLE
               for token in document_ids(row)}
    by_id=defaultdict(dict)
    def named(key):
        p=Path(key)
        return (norm(p.name) in names
                or any(norm(p.name).startswith(s) and norm(p.suffix)=='.'+ext for s,ext in prefixes)
                or (p.suffix.casefold() in MEDIA and interests.intersection(LONG_ID.findall(p.stem))))
    sources={}
    withheld=set()
    for key in (() if catalog_only else sorted(scan["files"])):
        if not named(key):
            continue
        token=owner(key)
        if not token:
            continue
        if not readable(r,key,archive.MEMBER_LIMIT):
            withheld.add(norm(Path(key).name))
            continue
        sources[key]=token
    reading=app.load("material_reading",r.ROOT)
    stored=reading.declared(r,rows)
    read_scope=intake.scope(r,app,scan=scan,reviewed_copies=stored|registered)["documents"]-set(retired)
    extra={k for k in stored if k not in retired and k in read_scope and readable(r,k,archive.MEMBER_LIMIT)}
    # Include every active alias of a cited locator even if it is not a
    # candidate for discovery. A correct pin cannot hide contradictory bytes.
    locators=set()
    for row in rows.values():
        value=r.case_format["artifact_source"](row).get("source_url_or_path","")
        locators.add(value)
        locators.update(links.references(value))
    cited={k for k in read_scope if k in locators or links.previous_name(k) in locators}
    capture=app.load("capture",r.ROOT)
    invalid_media=set()
    def check_media(key,raw,pin):
        ext=Path(key).suffix.casefold()
        if ext not in MEDIA:
            return
        if ext==".webp":
            valid=raw[:4]==b"RIFF" and raw[8:12]==b"WEBP" and int.from_bytes(raw[4:8],"little")==len(raw)-8
        else:
            try:
                valid=capture.suffix(raw)=={".jpeg":".jpg",".tiff":".tif"}.get(ext,ext)
            except ValueError:
                valid=False
        if not valid:
            invalid_media.add(key)
    hashes=r.verified_digests(registered|sources.keys()|extra|cited,consume=check_media)
    for aid,row in rows.items():
        for key,pin in intake.artifact_pins(r,row):
            if key and hashes.get(key)!=pin:
                defects.append(aid)
    verified={k:hashes[k] for k in registered|extra}
    active={k:hashes[k] for k in cited|registered|extra}
    paths=links.aliases(active)
    conflicts={}
    for aid,row in rows.items():
        if aid in defects or r.case_format["source_snapshot"](row):
            continue
        parts=intake.components(row)
        if row.get("local_path") or parts:
            state,_=links.binding(row,paths,active,parts,verified)
            if state in {"digest_review","partial","ambiguous","missing","invalid_digest"}:
                conflicts[aid]=state
    by_name=defaultdict(dict)
    def offer(key,pin,source,version=None,raw=None):
        ext=Path(key).suffix.casefold()
        if raw is not None and ext in MEDIA:
            check_media(key,raw,pin)
        if pin in holds or key in holds or key in invalid_media:
            withheld.add(norm(Path(key).name))
            return
        description=False
        if ext in NOTES:
            data=raw if raw is not None else r.read(key,exact=True,limit=archive.MEMBER_LIMIT)
            require(r.sha(data)==pin)
            try:
                text=data.decode('utf-8-sig')
                if not text or '\0' in text:
                    raise ValueError
                if not reconcile.safe_copy(text,r,ext):
                    # Restrict the exception to inert descriptions, without a
                    # header delimiter, token, or any other unsafe content.
                    masked,n=re.subn(r"(?i)(?<=— )Authorization Bearer JWT(?= (?:из|для|from|for) )",
                                     "authentication scheme",text)
                    if not n or not reconcile.safe_copy(masked,r,ext):
                        raise ValueError
                    description=True
            except (UnicodeError, ValueError):
                withheld.add(norm(Path(key).name))
                return
        if ext not in NOTES|MEDIA:
            return
        entry=dict(source=key,sha256=pin,origin=source,version=version)
        if description:
            entry["manual_text_review"]=True
        if ext in MEDIA:
            for token in interests.intersection(LONG_ID.findall(Path(key).stem)):
                if source=="active" or pin not in by_id[token]:
                    by_id[token][pin]=entry
        bucket=by_name[norm(Path(key).name)]
        if pin not in bucket or source=="active":
            bucket[pin]=entry
    for key,source in sources.items():
        offer(key,hashes[key],source)
    history_count=0
    missing={}
    assigned=Counter(h for row in rows.values() for _,h in intake.artifact_pins(r,row) if h)
    if not catalog_only:
        for aid,row in rows.items():
            pin=row.get("sha256","").strip().lower()
            wanted={norm(k) for k in NAME.findall(row.get("source_url_or_path",""))}
            if (not row.get("local_path") and HASH.fullmatch(pin) and assigned[pin]==1
                    and not wanted.intersection(set(by_name)|withheld) and not intake.components(row)):
                missing[pin]=aid
    renamed={}
    def candidate(key,pin,source,version=None,raw=None):
        offer(key,pin,source,version,raw)
        item=by_name.get(norm(Path(key).name),{}).get(pin)
        if pin in missing and item and not item.get("manual_text_review"):
            renamed.setdefault(missing[pin],item)
    if missing:
        keys=[key for key in sorted(scan["files"]) if Path(key).suffix.casefold() in NOTES|MEDIA
              and owner(key) and readable(r,key,archive.MEMBER_LIMIT)]
        # A digest alone may not settle a collision between differently named sources.
        untested=set(keys)-hashes.keys()
        hashes.update(r.verified_digests(untested,limit=archive.MEMBER_LIMIT,consume=check_media))
        for key in keys:
            if hashes[key] in missing:
                candidate(key,hashes[key],owner(key))
    if not catalog_only:
        for vid,key,pin,size in db.execute(
                "select id,path,digest,length(body) from versions where kind='markdown' order by id desc"):
            if Path(key).suffix.casefold() not in NOTES or not (named(key) or pin in missing):
                continue
            token=owner(key,historical=True)
            if not token or size>archive.MEMBER_LIMIT or pin in by_name[norm(Path(key).name)]:
                continue
            raw,=db.execute("select body from versions where id=?",(vid,)).fetchone()
            require(r.sha(raw)==pin)
            history_count+=1
            candidate(key,pin,"version:"+token,vid,raw)
        for name,expected in archives:
            with archive.archive(r,app,name,expected) as (entries,stats):
                for key,raw,vid in entries:
                    if named(key) or r.sha(raw) in missing:
                        candidate(key,r.sha(raw),"archive:"+expected,vid,raw)
    return dict(rows=rows,registered=verified,hashes=hashes,by_name=by_name,manifest=manifest,
                withheld=withheld,defects=sorted(set(defects)),reviews=reviews,holds=holds,
                history_count=history_count,owner=owner,by_id=by_id,renamed=renamed,invalid_media=invalid_media,
                active=active,conflicts=conflicts)


def members(r, app, catalog, row):
    """Unique filename expansion only. Prose and paths are never used as instructions."""
    value = row.get("source_url_or_path","")
    prefixes = PREFIX.findall(value)
    if len(prefixes)<2 or len(set(prefixes))!=len(prefixes):
        return []
    parts=[]
    for prefix,ext in prefixes:
        matches=[name for name in catalog["by_name"] if name.startswith(norm(prefix)) and name.endswith("."+norm(ext))]
        if len(matches)!=1 or matches[0] in catalog["withheld"]:
            return []
        bucket=catalog["by_name"][matches[0]]
        if len(bucket)!=1:
            return []
        parts.extend(bucket.values())
    if (len({v["sha256"] for v in parts})!=len(parts)
            or len({(v["origin"],str(Path(v["source"]).parent)) for v in parts})!=1):
        return []
    return parts


def series(text):
    """Dates, encoded URLs and long record numbers aren't archival coordinates."""
    for a,_,b,c in SERIES.findall(text):
        x,y,z=map(int,(a,b,c))
        if (1000<=x<=2999 and y<=12 and z<=31) or (x<=31 and y<=12 and 1000<=z<=2999):
            continue
        yield x,y,z


def match_sheet(row, other):
    """A real common source ID plus archive and frame, never a surname alone."""
    group=norm(row.get("independence_group",""))
    if group in MISSING or len(group)<8 or group!=norm(other.get("independence_group","")):
        return False
    if not re.search(r"\d",group):
        return False
    def signals(item):
        metadata=item.get("archival_reference","")+" "+item.get("source_title","")
        clean=re.sub(r"(?i)%[0-9a-f]{2}"," ",metadata+" "+item.get("source_url_or_path",""))
        frames=set()
        framed=clean+" "+group
        if re.search(r"(?i)(?<![^\W_])(?:обор(?:от\w*)?|лицев\w*|"
                     r"recto|verso|reverse|vers\.)(?![^\W_])",framed):
            return set(),set(),set()
        for m in SHEET.finditer(framed):
            # A page suffix, side or range needs a human. Do not equate 20,
            # 20a, 20 verso, 20 об. and a list beginning at 20.
            if re.match(r"(?i)(?:[^\W\d_]|[\W_]*(?:на[\W_]+)?(?:об|лиц\w*|rev|ob|back|[^\W\d_])(?=$|[\W_])|"
                        r"\s*(?:[-–—…/+,;(\[]|\.{2,3}|(?:to|по|до|и|and)\b)\s*\d)",framed[m.end():]):
                return set(),set(),set()
            frames.add(int(m[1]))
        return (set(re.findall(r"(?<!\d)[1-9]\d{5,}(?!\d)",clean)),frames,set(series(metadata)))
    left,lf,ls=signals(row)
    right,rf,rs=signals(other)
    unit=set(series(group))
    return (len(left)==1 and left==right and len(lf)==1 and lf==rf and len(ls)==1 and ls==rs
            and (not unit or unit==ls))


def sheet_candidates(r,app,catalog,aid):
    row=catalog["rows"][aid]
    intake=app.load("intake",r.ROOT)
    hits={}
    for other,v in catalog["rows"].items():
        if (aid==other or other in catalog["conflicts"] or other in catalog["defects"]
                or not match_sheet(row,v) or r.case_format["lead_only"](v)):
            continue
        if norm(v.get("status","")) in {"rejected","disputed","refuted","false","contradicted"}:
            continue
        pages=[(key,pin) for key,pin in intake.artifact_pins(r,v)
               if key and key not in catalog["invalid_media"] and Path(key).suffix.casefold() in MEDIA
               and catalog["registered"].get(key)==pin
               and not re.search(r"(?i)(?:^|[-_ .])(crop|clip|detail|фрагмент|кроп)(?:[-_ .]|$)",Path(key).stem)]
        if len(pages)!=1:
            continue
        key,pin=pages[0]
        if key not in catalog["holds"] and pin not in catalog["holds"]:
            hits[pin]=dict(source=key,sha256=pin,origin="registered",version=None,related=other)
    return list(hits.values())
