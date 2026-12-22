"""Read-only archival coordinates and explicit print-only OCR for recovery."""
from collections import defaultdict
from pathlib import Path
import heapq
import math
import json
import os
import re
import stat
import sys
import unicodedata


LABELS = re.compile(
    r"(?<![а-яa-z0-9])(?:фонд|ф)\.?\s*№?\s*([0-9]{1,9})[,;\s]+"
    r"(?:опись|оп)\.?\s*№?\s*([0-9]{1,9})[,;\s]+"
    r"(?:дело|д)\.?\s*№?\s*([0-9]{1,9})(?![а-яa-z0-9/]|\s*[-–—/]|\.[0-9])")
TRIPLE = re.compile(r"(?<![а-яa-z0-9])([0-9]{1,9})-([0-9]{1,9})-([0-9]{1,9})(?=[-_ ](?:scan|frame|кадр))")
DEED = re.compile(r"\bдело\s+([0-9]{1,9})-([0-9]{1,9})-([0-9]{1,9})(?=\s*[,;)]|$)")
FRAME = re.compile(r"(?<![а-яa-z0-9])(?:кадр(?:ы|а|е)?|frame|scan)\s*[-_.№ ]*f?([0-9]{1,7})(?![а-яa-z0-9])")
FNUM = re.compile(r"(?<![а-яa-z0-9])f([0-9]{3,7})(?![а-яa-z0-9])")


def coordinates(value):
    text = unicodedata.normalize("NFC",value).casefold()
    cases = {tuple(map(int,m.groups())) for m in LABELS.finditer(text)}
    for pattern in (TRIPLE,DEED):
        for m in pattern.finditer(text):
            a,b,c = map(int,m.groups())
            if (1000<=a<=2999 and b<=12 and c<=31) or (a<=31 and b<=12 and 1000<=c<=2999):
                continue
            cases.add((a,b,c))
    frames = {int(m[1]) for pattern in (FRAME,FNUM) for m in pattern.finditer(text)}
    multiple = len(frames)<2 and bool(re.search(r"\b(?:кадры|frames|scans)\b",text))
    for pattern in (FRAME,FNUM):
        for match in pattern.finditer(text):
            # Comma-separated fNNNN tokens were already parsed individually.
            # An interval or an unlabelled list may include unparsed frames.
            if re.match(r"\s*(?:(?:[-–—…]|\.{2,3}|(?:to|по|до)\b)\s*f?\d|(?:[,;]|и\b)\s*(?!f[0-9]{3,7}\b)f?\d)",
                        text[match.end():match.end()+64]):
                multiple = True
    return cases,frames,multiple


def print_index(r,app,pins):
    if not pins:
        return [],[]
    index = app.load("local_index",r.ROOT)
    if index.ocr["probe"]()["status"]=="unavailable":
        raise ValueError("local print OCR unavailable")
    engine = None if sys.platform=="darwin" else index.ocr["setup"]()
    index.private(index.CACHE)
    tokenize = app.load("link_review",r.ROOT).words
    entries,reports = [],[]
    for key,digest in pins:
        summary,lines = index.vision(key,tesseract=engine,expected=digest,include_lines=True)
        words = defaultdict(list)
        for number,line in enumerate(lines,1):
            for word in tokenize(line["text"]):
                if len(word)>=4 and not word.isdecimal():
                    words[word].append(number)
        # Cache filename binds engine and source. Bind all decoded lines too,
        # including confidence and layout, even if the word index is unchanged.
        proof = r.sha(json.dumps([summary["cache"],lines],sort_keys=True).encode())
        entries.append((key,digest,words,proof))
        reports.append(dict(file=key,sha256=digest,lines=len(lines),weak=len(summary["weak"]),
                            reused=summary["reused"],human_review_required=True))
    return entries,reports


def enrich(result,queue,media,printed,db,r,app,held_files,held_digests):
    rows = {row["artifact_id"].strip():row for _,row,_ in queue}
    tokenize = app.load("link_review",r.ROOT).words
    by_case = defaultdict(list)
    for key,digest in sorted(media.items()):
        if Path(key).suffix.casefold() not in {".jpg",".jpeg",".png",".tif",".tiff",".pdf",".djvu"}:
            continue
        cases,frames,multiple = coordinates(Path(key).stem)
        if len(cases)==1:
            by_case[next(iter(cases))].append((key,digest,frames,multiple))
    materials = app.load("materials",r.ROOT)
    archive = materials.archived_notes(
        db,r,app,{entry["registered_sha256"] for entry in result["items"] if entry["registered_sha256"]})
    for entry in result["items"]:
        row = rows[entry["artifact_id"]]
        digest = entry["registered_sha256"]
        versions = archive.get(digest,[])
        entry["stored_versions"] = versions[:32]
        entry["incomplete"] |= len(versions)>32
        cases,frames,multiple = coordinates(row.get("archival_reference","")+" "+row.get("source_url_or_path",""))
        hits = []
        entry["archive_hints"] = hits
        entry["multiple_case_codes"] = len(cases)>1
        entry["archive_candidates"] = 0
        if len(cases)==1:
            case = next(iter(cases))
            candidates = by_case[case]
            entry["archive_candidates"] = len(candidates)
            entry["incomplete"] |= len(candidates)>32

            def rank():
                for key,h,found,grouped in candidates:
                    common = frames & found
                    relation = ("partial_frames" if multiple or grouped else
                                "case_only" if not frames or not found else
                                "different_frame" if not common else
                                "case_and_frame" if frames==found and len(found)==1 else "partial_frames")
                    if relation!="different_frame" and (key in held_files or h in held_digests):
                        entry["scan_review"] = True
                    priority = (0 if relation=="case_and_frame" else 1 if common else
                                3 if relation=="different_frame" else 2)
                    yield priority,key,dict(file=key,sha256=h,relation=relation,case=case,
                                            shared_frames=sorted(common)[:32],missing_frames=len(frames-found))

            hits.extend(item for _,_,item in heapq.nsmallest(32,rank()))
        words = tokenize(" ".join(row.get(k,"") for k in ("summary","source_title","names_as_written","archival_reference")))
        entry["print_hints"] = []
        for key,h,terms,_ in printed:
            overlap = words.intersection(terms)
            if len(overlap)>=3:
                numbers = sorted({n for w in overlap for n in terms[w]})
                entry["print_hints"].append(dict(file=key,sha256=h,shared_words=len(overlap),
                                                 lines=numbers[:12],line_count=len(numbers)))
        if any(m["file"] in held_files or m["sha256"] in held_digests for m in entry["print_hints"]+versions):
            entry["scan_review"] = True
        if entry["scan_review"]:
            entry["decision"] = "human_scan_review"
        elif entry["decision"]=="unresolved" and any(t["relation"]=="case_and_frame" for t in hits):
            entry["decision"] = "review_frame"
        if versions and 0<versions[0]["bytes"]<=materials.MAX_JSON:
            if entry["decision"]=="digest_missing":
                entry["decision"] = "review_stored_version"
            entry["restore_preview"] = ["materials","rescue",entry["artifact_id"],"NEW_DIRECTORY","--json"]


def comparison_version(r):
    """Pin the same local helper for a comparison and every reuse of its result."""
    helper = Path(__file__).with_name("image_compare.swift")
    before = helper.lstat()
    if not stat.S_ISREG(before.st_mode) or helper.resolve(strict=True)!=helper:
        raise ValueError("untrusted image comparison helper")
    with helper.open("rb") as stream:
        if not os.path.samestat(before,os.fstat(stream.fileno())):
            raise ValueError("changed image comparison helper")
        version = r.sha(stream.read())
    after = helper.lstat()
    if (not os.path.samestat(before,after) or before.st_size!=after.st_size
            or before.st_mtime_ns!=after.st_mtime_ns or before.st_ctime_ns!=after.st_ctime_ns):
        raise ValueError("changed image comparison helper")
    return version


def valid_comparison(item):
    if not isinstance(item,dict):
        return False
    relation = item.get("relation")
    fields = {"first_size","second_size","full_score","relation"}
    if relation!="same_layout":
        fields.add("region_score")
    if relation=="fragment_or_screenshot":
        fields.update(("contains_region","region"))
        if item.get("contains_region") not in ("first","second"):
            return False
        box = item.get("region")
        if (not isinstance(box,list) or len(box)!=4 or
                not all(type(v) in (float,int) and 0<=v<=1 for v in box) or min(box[2:])<=0
                or box[0]+box[2]>1.000001 or box[1]+box[3]>1.000001):
            return False
    if set(item)!=fields:
        return False
    for side in ("first_size","second_size"):
        size = item[side]
        if (not isinstance(size,list) or len(size)!=2 or
                not all(type(v) is int and 32<=v<=65536 for v in size) or size[0]*size[1]>96000000):
            return False
    if not all(type(item[k]) in (int,float) and 0<=item[k]<=1 for k in fields if k.endswith("_score")):
        return False
    w,h = item["first_size"]
    x,y = item["second_size"]
    if item["full_score"]>=0.90 and abs(math.log((w*y)/(h*x)))<=0.08:
        return relation=="same_layout"
    if relation=="same_layout":
        return False
    return relation==("fragment_or_screenshot" if item["region_score"]>=0.84 else "no_strong_match")


def visual(r,app,pairs,cache):
    """Match only explicitly reviewed bytes, never load paths in the decoder."""
    import subprocess
    helper = Path(__file__).with_name("image_compare.swift")
    if (sys.platform!="darwin" or not all(Path(x).is_file() and os.access(x,os.X_OK)
            for x in ("/usr/bin/sandbox-exec","/usr/bin/swift"))):
        return dict(available=False,complete=False,reason="isolated_macos_decoder_unavailable",pairs=[])
    if helper.is_symlink() or not helper.is_file():
        raise ValueError("untrusted image comparison helper")
    data = bytearray()
    inputs = []
    reader = app.load("link_sources",r.ROOT)
    for first,a,second,b in pairs:
        for key,digest in ((first,a),(second,b)):
            try:
                raw = reader.checked(r,key,digest,min(32*1024**2,96*1024**2-len(data)))
            except reader.Limit:
                raise ValueError("split this image selection or use smaller reviewed copies") from None
            if not raw.startswith((b"\xff\xd8\xff",b"\x89PNG\r\n\x1a\n")):
                raise ValueError("invalid comparison image")
            data.extend(len(raw).to_bytes(4,"big"))
            data.extend(raw)
        inputs.append(dict(first=first,first_sha256=a,second=second,second_sha256=b,
                           identical_bytes=a==b,human_review_required=True,original_verified=False))
    def compare():
        job = subprocess.run(["/usr/bin/sandbox-exec","-p","(version 1)(allow default)(deny network*)",
                              "/usr/bin/swift","-O",str(helper)],input=data,stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL,timeout=180,cwd=helper.parent)
        if job.returncode:
            raise ValueError("isolated image comparison failed, check local Swift and image limits")
        values = json.loads(job.stdout)
        if not isinstance(values,list) or len(values)!=len(inputs):
            raise ValueError("incomplete image comparison")
        return values
    try:
        # Bytes were just re-read with exact path, permissions and SHA checks.
        # Preserve order: contains_region is directional.
        version = comparison_version(r)
        if cache.visual_sha256 not in (None,version):
            raise ValueError("comparison helper changed")
        values = cache.derive("visual",(version,tuple((a,b) for _,a,_,b in pairs)),compare)
        if comparison_version(r)!=version:
            raise ValueError("comparison helper changed")
        cache.visual_sha256 = version
        if not isinstance(values,list) or len(values)!=len(inputs):
            raise ValueError("invalid comparison count")
        for item,report in zip(inputs,values):
            if not valid_comparison(report):
                raise ValueError("invalid comparison record")
            if report["relation"] not in ("same_layout","fragment_or_screenshot","no_strong_match"):
                raise ValueError("invalid image similarity")
            for key in ("first_size","second_size","full_score","region_score","region","contains_region","relation"):
                if key in report:
                    item[key] = report[key]
    except subprocess.TimeoutExpired as exc:
        raise ValueError("image comparison incomplete") from exc
    return dict(available=True,complete=True,method="grayscale_region_correlation",pairs=inputs)


def review_links(result,queue,media,origins,r,app,db):
    """Keep archival, visual and text associations separate from byte verification."""
    index = app.load("local_index",r.ROOT)
    gate = app.load("dispatch",r.ROOT)
    reader = app.load("link_sources",r.ROOT)
    rows = {row["artifact_id"].strip():row for _,row,_ in queue}
    images = {key:h for key,h in media.items()
              if Path(key).suffix.casefold() in {".jpg",".jpeg",".png",".tif",".tiff",".pdf"}}
    labels = defaultdict(set)
    def repository(row):
        value = " ".join(unicodedata.normalize("NFC",row.get("repository_or_archive","")).casefold().split())
        return r.sha(value.encode()) if value and value not in {"unknown","n/a","-","?"} else None
    for row in rows.values():
        key = row.get("local_path","")
        label = repository(row)
        if key in images and images[key]==row.get("sha256","").strip().lower() and label:
            labels[images[key]].add(label)
    flagged,grouping = [],defaultdict(list)
    by_file,by_digest = defaultdict(set),defaultdict(set)
    for review in r.review["scan_rows"](db):
        by_file[review["file"]].add(review["status"])
        by_digest[review["sha256"]].add(review["status"])
    for entry in result["items"]:
        aid = entry["artifact_id"]
        row = rows[aid]
        label = repository(row)
        cases,frames,many = coordinates(row.get("archival_reference","")+" "+row.get("source_url_or_path",""))
        if label and len(cases)==len(frames)==1 and not many:
            grouping[(label,next(iter(cases)),next(iter(frames)))].append(aid)
        for hit in entry["archive_hints"]:
            known = labels[hit["sha256"]]
            hit["repository"] = ("unknown" if not label or not known else "same_label" if known=={label}
                                 else "conflicting_labels" if label in known else "different_label")
            hit["repository_verified"] = False
        if entry["decision"]=="review_frame" and not any(
                h["relation"]=="case_and_frame" and h["repository"] in ("unknown","same_label")
                for h in entry["archive_hints"]):
            entry["decision"] = "review_repository"
        candidates = set()
        # A few words in common with a print do not attach that page to a
        # different research question. Keep weak OCR as a separate hint.
        for field in ("files","number_hints","same_origin","archive_hints"):
            for hit in entry.get(field,[]):
                if (hit.get("relation")!="different_frame" and hit["file"] in images
                        and hit["sha256"]==images[hit["file"]]):
                    candidates.add(hit["file"])
        direct = frozenset(candidates)
        for comparison in result.get("visual_comparisons",{}).get("pairs",[]):
            if comparison["relation"]!="no_strong_match" and direct.intersection(
                    {comparison["first"],comparison["second"]}):
                candidates.update((comparison["first"],comparison["second"]))
        def verdicts(key):
            return sorted(by_file[key] | by_digest[images[key]])
        held = any(any(s!="possible" for s in verdicts(key)) for key in candidates)
        weak_print = any(item["file"] in candidates and (not item["lines"] or item["weak"])
                         for item in result["ocr"])
        difficult = row.get("legibility","").strip().casefold() in {"partial","poor","unclear","illegible","unreadable"}
        if entry["scan_review"] or held or weak_print or difficult or any(
                hit["relation"]=="case_and_frame" for hit in entry["archive_hints"]):
            scans = []
            for key in sorted(candidates):
                # One reviewed region never clears a different locator or range.
                prior = verdicts(key)
                try:
                    gate.selected_file(key,{".jpg",".jpeg",".png",".tif",".tiff",".pdf"},index)
                except ValueError:
                    continue
                scans.append(dict(file=key,sha256=images[key],prior_status=prior,
                                  direct=key in direct,review_scope_required=True))
            if not candidates or scans or entry["scan_review"]:
                entry.update(scan_review=True,decision="human_scan_review")
                flagged.append(dict(artifact_id=aid,reason="weak_print" if weak_print else
                                    "legibility" if difficult else "check_original",
                                    candidates=scans[:16],incomplete=len(scans)>16,
                                    next_action="flag_scan_and_request_human_reading" if scans else "locate_original_for_human"))
    result["archive_groups"] = [dict(repository_sha256=label,case=case,frame=frame,artifacts=ids)
                                for (label,case,frame),ids in sorted(grouping.items())]
    result["human_review_queue"] = flagged

    # Only read selected local text and compare against selected images or
    # images already mentioned by a lead. Never follow a locator in the text.
    chosen = {key:images[key] for key in origins if key in images}
    for entry in result["items"]:
        for hint in entry["archive_hints"] + entry["number_hints"]:
            if hint["file"] in images:
                chosen[hint["file"]] = hint["sha256"]
    for item in result.get("visual_comparisons",{}).get("pairs",[]):
        for side in ("first","second"):
            chosen[item[side]] = item[side+"_sha256"]
    unique,by_frame = defaultdict(list),defaultdict(set)
    for key in chosen:
        unique[Path(key).name].append(key)
        codes,numbers,plural = coordinates(Path(key).stem)
        if not plural and len(codes)==len(numbers)==1:
            by_frame[next(iter(codes)),next(iter(numbers))].add(key)
    matches = []
    remaining = reader.MAX_INPUT
    clipped = False
    for note,digest in sorted(origins.items()):
        if Path(note).suffix.casefold() not in {".txt",".md",".markdown"}:
            continue
        try:
            raw = reader.checked(r,note,digest,min(8*1024**2,remaining))
            remaining -= len(raw)
            text = raw.decode("utf-8-sig")
        except (reader.Limit, UnicodeError):
            clipped = True
            continue
        if len(text)>131072:
            text = text[:131072]
            clipped = True
        cases,frames,many = coordinates(text)
        exact = (by_frame.get((next(iter(cases)),next(iter(frames))),())
                 if not many and len(cases)==len(frames)==1 else ())
        mentioned = set(re.findall(r"(?<![a-fA-F0-9])[a-f0-9]{64}(?![a-fA-F0-9])",text))
        for key,h in chosen.items():
            name = Path(key).name
            reason = None
            if h in mentioned:
                reason = "digest_in_extract"
            elif key in text and re.search(r"(?<![\w./-])"+re.escape(key)+r"(?![\w./-])",text):
                reason = "path_in_extract"
            elif (len(unique[name])==1 and name in text and len(Path(name).stem)>=5
                  and re.search(r"(?<![\w.-])"+re.escape(name)+r"(?![\w.-])",text)):
                reason = "basename_in_extract"
            elif key in exact:
                reason = "case_and_frame_in_extract"
            if reason:
                if len(matches)<64:
                    matches.append(dict(extract=note,extract_sha256=digest,scan=key,scan_sha256=h,
                                        basis=reason,original_verified=False,human_review_required=True))
                else:
                    clipped = True
    result.update(extract_scan_links=matches,extract_scan_links_incomplete=clipped)
