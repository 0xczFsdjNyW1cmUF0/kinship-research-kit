"""Private, derived provenance links. Never follow a locator or change an artifact."""
from collections import Counter, defaultdict
import io
import json
from pathlib import Path
import re


MAX_LINKS = 32
HEX = re.compile("[a-f0-9]{64}")


def reuse(r,path,digest):
    """Reuse only reviewed selection, never an old result or revision."""
    raw = r.reviewed_input(path,digest,"origin report",limit=16*1024**2)
    try:
        report = json.loads(raw.decode("utf-8"),object_pairs_hook=r.unique_object)
        recovery = report["recovery"]
        origins = recovery["origin_pins"]
        if (type(report["schema"]) is int and report["schema"]==1
                and recovery["workspace"]==r.workspace_id()
                and isinstance(origins,dict)
                and all(isinstance(d,str) for d in origins.values())):
            return list(origins.items()),recovery["workspace"]
    except (ValueError,TypeError,KeyError,RecursionError):
        pass
    raise ValueError("invalid origin report or different workspace")


def locator(row):
    # Preserve query, fragment, case and trailing slash. Do not equate multi-source fields.
    value = row.get("source_url_or_path","").strip()
    match = re.fullmatch(r"(https?://[^\s;]+)(?: \([^()]*\))?",value)
    return match[1] if match else None


def collect(raw,original,ext,selected,r,plain,queries,digests,tokenize,hits,history,stats,omitted):
    try:
        if ext==".txt":
            text,legacy = plain.plain_document(original,raw)
            if legacy:
                stats["partial_decode"] += 1
        else:
            text = plain.decode(raw)
    except (plain.Refused,UnicodeError):
        stats["encoding"] += 1
        return
    card = ext==".json"
    if card:
        if text.count(",")+text.count("{")+text.count("[")>100000:
            stats["limited"] += 1
            return
        try:
            obj = json.loads(text,object_pairs_hook=r.unique_object)
        except (ValueError,RecursionError):
            stats["invalid_json"] += 1
            return
        if not isinstance(obj,dict):
            return
        if selected and obj and all(isinstance(v,str) and HEX.fullmatch(v) for v in obj.values()):
            # A manifest is a historical assertion, never a path to open.
            for path,h in obj.items():
                if h in digests:
                    for aid,names in digests[h]:
                        if any(path==n or path.endswith("/"+n) for n in names):
                            if len(history[aid])<MAX_LINKS:
                                history[aid].append(None)
                            else:
                                omitted.add(aid)
            return
        if not isinstance(obj.get("text"),str):
            return
        lines = iter([obj.get("url")])
    else:
        lines = io.StringIO(text,newline="")
    seen = set()
    for number,value in enumerate(lines,1):
        if not isinstance(value,str):
            continue
        url = value if card else value.strip()
        if url not in queries or url in seen:
            continue
        seen.add(url)
        stats["hits"] += 1
        kind = "json_card" if card else "source_header" if number==1 else "citation"
        # Inspect only the bounded passage following the exact citation.
        if card:
            body = obj["text"][:4096]
        else:
            start = lines.tell()
            passage = text[start:start+4096]
            body = re.split(r"(?m)^\s*https?://",passage,maxsplit=1)[0]
        terms = tokenize(re.sub(r"\S*://\S+"," ",body))
        for aid,query in queries[url]:
            if len(hits[aid])<MAX_LINKS:
                hits[aid].append(dict(line=None if card else number,
                                      kind=kind,shared_words=len(query & terms),characters=len(body)))
            else:
                omitted.add(aid)


def checked_citations(value,ids,limit):
    def number(n,maximum):
        return type(n) is int and 0<=n<=maximum
    def valid(item):
        if not isinstance(item,dict) or set(item)!={"kind","line","shared_words","characters"}:
            return False
        kind,line = item["kind"],item["line"]
        return ((kind=="json_card" and line is None or
                 kind in ("citation","source_header") and number(line,limit+1) and line>0)
                and number(item["shared_words"],4096) and number(item["characters"],4096))
    if isinstance(value,(list,tuple)) and len(value)==4:
        found,manifests,counts,clipped = value
        if (all(isinstance(t,dict) and t.keys()<=ids and all(isinstance(v,list) and len(v)<=MAX_LINKS
                for v in t.values()) for t in (found,manifests)) and
                all(valid(i) for batch in found.values() for i in batch) and
                all(i is None for batch in manifests.values() for i in batch) and
                isinstance(counts,dict) and counts.keys()<={"hits","partial_decode","encoding","limited","invalid_json"}
                and all(number(n,limit+1) for n in counts.values()) and isinstance(clipped,list)
                and all(isinstance(v,str) and v in ids for v in clipped)):
            return value
    raise ValueError("invalid citation cache")


def metadata(r,app,documents,queries,digests,tokenize,extra,cache):
    """Reuse only content derivations with the same exact lookup vocabulary."""
    reader = app.load("link_sources",r.ROOT)
    plain = app.load("onboard_text",r.ROOT)
    hits,history = defaultdict(list),defaultdict(list)
    stats = Counter()
    omitted = set()
    budget = reader.MAX_INPUT
    ids = {aid for lookup in (queries,digests) for collection in lookup.values() for aid,_ in collection}
    query_pin = r.sha(json.dumps([queries,digests],default=sorted,sort_keys=True).encode())
    for key,digest in sorted(documents.items(),key=lambda x:(x[0] not in extra,x[0])):
        original = key.removesuffix(".data") if key.startswith("imported-documents/") else key
        ext = Path(original).suffix.casefold()
        if ext not in {".json",".txt",".md",".tsv"}:
            continue
        try:
            raw = reader.checked(r,key,digest,min(plain.input_limit(ext,search=True),budget))
            budget -= len(raw)
        except reader.Limit:
            stats["limited"] += 1
            continue
        def compute():
            links,manifests = defaultdict(list),defaultdict(list)
            counters,clipped = Counter(),set()
            collect(raw,original,ext,key in extra,r,plain,queries,digests,tokenize,
                    links,manifests,counters,clipped)
            return links,manifests,counters,sorted(clipped)
        value = cache.derive("citations",(query_pin,digest,ext,key in extra),compute)
        found,manifests,counters,clipped = checked_citations(value,ids,len(raw))
        stats.update(counters)
        omitted.update(clipped)
        for table,values in ((hits,found),(history,manifests)):
            for aid,batch in values.items():
                space = MAX_LINKS-len(table[aid])
                if len(batch)>space:
                    omitted.add(aid)
                table[aid].extend(dict(item or {},file=key,sha256=digest) for item in batch[:space])
    stats["input_bytes"] = reader.MAX_INPUT-budget
    stats["incomplete"] = bool(omitted or stats["partial_decode"] or stats["limited"] or stats["encoding"] or stats["invalid_json"])
    return hits,history,dict(stats),omitted


def recover(r,app,rows,documents,selected,extra,categories,holds,retired,offset,limit,artifact,
            held_files,held_digests,cache):
    links = app.load("relink",r.ROOT)
    tokenize = app.load("link_review",r.ROOT).words
    pool = dict(documents)
    pool.update(extra)
    groups = defaultdict(list)
    targets = []
    for line,row,state in rows:
        aid = row["artifact_id"].strip()
        group = row.get("independence_group","").strip()
        path = row.get("local_path","")
        digest = row.get("sha256","").strip().lower()
        if (group and group.casefold() not in {"unknown","none","n/a","-","?"}
                and path and path not in retired and selected.get(path)==digest
                and aid not in holds and state not in {"conflict","invalid_digest"}):
            groups[group].append((aid,path,digest,row))
        if categories[aid]=="no_complete_pins" and (artifact is None or artifact==aid):
            targets.append((line,aid,row,state))
    if artifact and not targets:
        raise ValueError("expected an artifact without complete pins")
    page = targets[offset:offset+limit]
    queries,digests = defaultdict(list),defaultdict(list)
    names = {}
    for _,aid,row,_ in page:
        r.events["text"](aid,r.UNSAFE_CARD)
        url = locator(row)
        if url:
            terms = tokenize(row.get("summary","")+" "+row.get("archival_reference",""))
            queries[url].append((aid,{w for w in terms if len(w)>=4 and not w.isdecimal()}))
        names[aid] = {n for n in links.references(row.get("source_url_or_path","")) if n}
        if row.get("local_path"):
            names[aid].add(row["local_path"])
        h = row.get("sha256","").strip().lower()
        if HEX.fullmatch(h):
            digests[h].append((aid,names[aid]))
    citations,history,stats,omitted = metadata(r,app,pool,queries,digests,tokenize,extra,cache)
    aliases = links.aliases(pool)
    result = []
    counts = Counter()
    for line,aid,row,state in page:
        raw = row.get("sha256","").strip().lower()
        digest = raw if HEX.fullmatch(raw) else None
        ref = row.get("source_url_or_path","").strip()
        group = row.get("independence_group","").strip()
        related = []
        truncated = aid in omitted
        for other,path,h,peer in groups.get(group,[]):
            r.events["text"](other,r.UNSAFE_CARD)
            common = [field for field in ("archival_reference","record_date","person_ids","related_claim_ids")
                      if row.get(field,"").strip() and row[field]==peer.get(field)]
            if common:
                if len(related)>=MAX_LINKS:
                    truncated = True
                    break
                related.append(dict(artifact_id=other,file=path,sha256=h,shared_fields=common))
        sources = citations[aid]
        reference,locations = links.resolve(row,aliases,pool)
        identical = aliases.get(("digest",digest),set()) if digest else set()
        # A suffix is only a warning, never authority to infer a replacement.
        exact = names[aid].intersection(pool)
        suffix = {key for key in extra if any(key.endswith("/"+n) for n in names[aid])}-exact
        found = set(identical).union(exact,locations,suffix)
        truncated |= len(found)>MAX_LINKS
        matches = [dict(file=k,sha256=pool[k],hash_matches=pool[k]==digest if digest else None,
                        basis="exact_path" if k in exact else "path_suffix" if k in suffix else
                              "digest" if k in identical else "migration_alias")
                   for k in sorted(found,key=lambda k:(k not in exact,k not in identical,k))[:MAX_LINKS]]
        bad = bool(digest and (any(pool[k]!=digest for k in exact) or reference=="digest_review"))
        disputed = bool(digest and any(pool[k]!=digest for k in suffix))
        numbers = set(re.findall(r"(?<!\d)\d{7,18}(?!\d)",ref))
        media = [dict(file=k,sha256=h) for k,h in sorted(extra.items())
                 if Path(k).suffix.lower() in {".jpg",".jpeg",".png",".pdf",".tif",".tiff"}
                 and numbers.intersection(re.findall(r"\d+",Path(k).stem))]
        truncated |= len(media)>MAX_LINKS
        manual = (aid in holds or any(k in held_files or pool[k] in held_digests for k in found)
                  or any(m["file"] in held_files or m["sha256"] in held_digests for m in sources+media+history[aid]))
        if manual:
            decision = "human_scan_review"
        elif raw and not digest:
            decision = "invalid_digest"
        elif state in {"conflict","invalid_digest"} or bad:
            decision = "digest_conflict"
        elif disputed and not exact:
            decision = "review_historical_path"
        elif truncated:
            decision = "incomplete"
        elif digest:
            decision = ("digest_missing" if not identical else
                        "byte_match" if len(identical)==1 and reference not in {"partial","ambiguous"}
                        and state!="ambiguous" else "review_copies")
        elif state=="ambiguous" or reference in {"partial","ambiguous"}:
            decision = "review_components"
        elif sources:
            decision = "source_context"
        elif related:
            decision = "related_material"
        elif matches or media:
            decision = "review_path"
        else:
            decision = "unresolved"
        counts[decision] += 1
        result.append(dict(artifact_id=aid,line=line,decision=decision,state=state,reference_state=reference,
                           digest_conflict=bad or state=="conflict",suffix_mismatch=disputed,
                           invalid_digest=bool(raw and not digest),scan_review=manual,
                           registered_sha256=digest,files=matches,source_links=sources,manifest_links=history[aid],
                           same_origin=related,number_hints=media[:MAX_LINKS],incomplete=truncated,
                           original_verified=False,independence_verified=False,human_review_required=True))
    end = offset+limit
    return dict(workspace=r.workspace_id(),origin_pins=extra,items=result,total=len(targets),page_counts=dict(counts),metadata=stats,
                next_offset=end if end<len(targets) else None,links_modified=False)


# Prefer the declared type. Descriptions can mention many other documents.
KINDS = (
    ("negative_search", r"negative (?:search|result)|no results?|отрицательн\w+ (?:поиск|результат)|не найден\w*"),
    ("hypothesis", r"hypothesis|hypotheses|гипотез\w*|предположени\w*"),
    ("review_result", r"review(?: result)?|(?:итог|результат) проверк\w*|рецензи\w*"),
    ("testimony", r"testimony|oral history|interview|воспоминани\w*|интервью|семейный рассказ|устн\w+ свидетельств\w*"),
    ("extract", r"extract|excerpt|transcript(?:ion)?|abstract|выписк\w*|расшифровк\w*|транскрипци\w*"),
    ("document", r"document|record|scan|image|certificate|документ\w*|скан|метрическ\w+ книг\w*|актовая запись"),
)
MISSING = {"","?","-","—","unknown","n/a","none","неизвестно","нет данных"}
SOURCE_KINDS = {"family report":"testimony","archival finding aid":"extract","forum post":"document",
                "user tree":"document","user tree export":"document","screenshot":"document",
                "published source":"document"}
NEGATIVE = re.compile(r"\b(?:no (?:results?|matches?|hits)|not found|не найден[аоы]?|"
                      r"не обнаружен[аоы]?|(?:совпадений|результатов|записей) нет|"
                      r"отрицательный (?:результат|поиск)|не зафиксирован[аоы]?)\b",re.I)


def classification(row):
    for field in ("artifact_type","source_type","status","source_title"):
        text = re.sub(r"[-_\s]+"," ",row.get(field,"")[:4096].casefold()).strip()
        if field in {"artifact_type","source_type"}:
            if text in SOURCE_KINDS:
                return SOURCE_KINDS[text],field
            if text=="search log":
                if NEGATIVE.search(row.get("summary","")[:16384]):
                    return "negative_search","summary"
                return "review_result",field
        for kind,pattern in KINDS:
            if re.search(r"\b(?:"+pattern+r")\b",text):
                return kind,field
    return "unknown",None


def frame_keys(media,ref,path,archive):
    """Translate locator spellings only for suggestions. Never resolve a supplied path."""
    text = (ref+" "+path).casefold()
    labels = set(re.findall(r"(?<!\w)(цгамо|цамо|camo)(?!\w)",text+" "+archive))
    labels = {"цамо" if name=="camo" else name for name in labels}
    if len(labels)>1:
        return {},archive,True
    if labels:
        archive = next(iter(labels))
    elif "архивы московской области" in archive:
        archive = "цгамо"
    # Keep the file convention scoped to a labelled archival triple. An isolated
    # lNNN can be a sheet number, so it must never authorize a file repair.
    text = re.sub(r"\bcamo-([0-9]{1,9}-[0-9]{1,9}-[0-9]{1,9})-l([0-9]{1,7})\b",
                  r"camo-\1-frame\2",text)
    text = re.sub(r"\b(?:скан|изобр(?:ажение)?)\b\.?\s*0*(?=[0-9])","frame ",text)
    codes,frames,many = media.coordinates(text)
    if many or len(codes)>1 or len(frames)>1:
        return {},archive,True
    keys = {}
    if codes and frames:
        keys["archive_case"] = codes
        keys["frame"] = {(next(iter(codes)),next(iter(frames)))}
    elif ref and not frames and codes:
        keys["archival_reference"] = {ref}
    return keys,archive,False


def signals(row,media,bio):
    """Produce typed comparison keys, never use a bare frame number as a key."""
    clipped = False
    def read(field):
        nonlocal clipped
        value = row.get(field,"")
        if len(value)>16384:
            clipped = True
            return ""
        return "" if value.strip().casefold() in MISSING else value.strip()

    values = {}
    for field in ("person_ids","related_claim_ids"):
        values[field] = {i for i in bio.ids({field:read(field)},field) if i.casefold() not in MISSING}
    values["names_as_written"] = {g for g in bio.name_groups(read("names_as_written")) if len(g)>=2}
    values["place_as_written"] = bio.places(read("place_as_written"))
    date = read("record_date") or read("event_date")
    exact = bio.exact_date(date)
    values["record_date"] = {exact} if exact else set()
    values["record_year"] = bio.years(date) if not exact else set()
    values["event_type"] = (bio.event_codes(read("event_type")) or
                            bio.events(read("source_title")+" "+read("summary")))
    archive = " ".join(read("repository_or_archive").casefold().split())
    paths = read("source_url_or_path")+" "+read("local_path")
    keys,archive,many = frame_keys(media,read("archival_reference"),paths,archive)
    values.update(keys)
    for key,items in values.items():
        if len(items)>128:
            clipped = True
            values[key] = set()
    return values,archive,clipped or many


def semantics(rows, targets=None, *, media, bio):
    """Compare validated rows of one register. Output contains no copied excerpts."""
    records = {}
    index = defaultdict(list)
    anchors = ("person_ids","names_as_written","frame","archival_reference","record_date")
    for row in rows:
        aid = row["artifact_id"].strip()
        if not aid or aid in records:
            raise ValueError("expected unique artifact identifiers")
        values,archive,partial = signals(row,media,bio)
        records[aid] = row,values,archive,partial
        for field in anchors:
            for value in values.get(field,()):
                index[field,value].append(aid)

    result = {}
    for aid,(row,values,archive,partial) in records.items():
        if targets is not None and aid not in targets:
            continue
        kind,basis = classification(row)
        candidates = set()
        for field in anchors:
            for value in values.get(field,()):
                bucket = index[field,value]
                # Bound work for common dates and prolific people.
                if len(bucket)>1024:
                    partial = True
                    continue
                candidates.update(bucket)
        matches = []
        for other in candidates-{aid}:
            _,peer,label,limited = records[other]
            shared = {k for k in values.keys() & peer.keys() if values[k] & peer[k]}
            if archive and label and archive!=label:
                shared -= {"archive_case","frame","archival_reference"}
            contextual = {"record_date","place_as_written","event_type"} <= shared
            personal = shared & {"person_ids","names_as_written"} and len(shared)>=2
            if contextual or personal or shared & {"frame","archival_reference"}:
                matches.append(dict(artifact_id=other,shared_fields=sorted(shared),incomplete=limited))
        matches.sort(key=lambda hit:("frame" not in hit["shared_fields"],-len(hit["shared_fields"]),hit["artifact_id"]))
        result[aid] = dict(kind=kind,kind_basis=basis,matches=matches[:MAX_LINKS],
                           incomplete=partial or len(matches)>MAX_LINKS,human_review_required=True,
                           original_verified=False,independence_verified=False)
    return result
