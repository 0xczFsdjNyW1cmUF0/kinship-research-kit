"""Read-only archival coordinates and explicit print-only OCR for recovery."""
from collections import defaultdict
from pathlib import Path
import heapq
import re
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
        entries.append((key,digest,words))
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
        for key,h,terms in printed:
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
