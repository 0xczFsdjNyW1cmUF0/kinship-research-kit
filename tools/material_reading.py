"""Material-specific readings. No card verdict or automated kinship decision is implied."""
from collections import defaultdict
import json
from pathlib import Path
import re


READING={"read","unclear","unreadable"}
VERDICTS=READING|{"reuse","correct"}
HASH=re.compile("[0-9a-f]{64}")
UNCERTAIN=re.compile(r"[?…]|\[(?:неразб|unclear)|\b(?:возможно|вероятно|предположительно|не уверен\w*|"
                     r"похоже|кажется|maybe|probably|possibly|illegible|uncertain)\b",re.I)
PLACE=re.compile(r"\b(?:деревня|село|пос[её]лок|город|станица|хутор|сельсовет|village|town)\s+"
                 r"[\w-]+(?:\s+[А-ЯЁA-Z][\w-]+)?|(?<!\w)[А-ЯЁA-Z][\w-]+\s+"
                 r"(?:област[ьи]|район[ае]?|волост[ьи]|уезд[ае]?|губерни[ия]|county|district)\b",re.I)
ROLE=re.compile(r"\b(?:мать|матери|отец|отца|сын|дочь|жена|муж|сестра|брат|mother|father|son|daughter|wife|husband)\b",re.I)


def require(ok):
    if not ok:
        raise ValueError("review material reading and file selection")


def validate_text(r,text):
    require(isinstance(text,str) and 0<len(text.encode())<=8192)
    # Keep CR/LF in the verbatim reading, but inspect the entire normalized text together.
    r.events["text"](text.replace("\r"," ").replace("\n"," "),r.UNSAFE_CARD)


def observations(bio,reading,decision):
    if decision not in ("read","unclear"):
        return []
    entries=[]
    for number,line in enumerate(reading.splitlines(),1):
        if line.strip():
            entries.append(dict(line=number,uncertain=decision=="unclear" or bool(UNCERTAIN.search(line)),
                name_candidates=bio.LITERAL_NAME.findall(line),date_mentions=bio.DATE.findall(line),
                place_candidates=PLACE.findall(line),event_hints=sorted(bio.events(line)),
                roles=ROLE.findall(line),identity_verified=False))
    return entries


def dependencies(r,app,files,model):
    """Include actual reverse claim and person links, not just artifact.related_claim_ids."""
    context=app.load("biography",r.ROOT).from_files(r,files)
    claims={row["claim_id"].strip():model.identity(r,{k:v for k,v in row.items() if v})
            for _,row in r.boundary["register_records"]("claims",files["claims-register.csv"])}
    links={}
    for aid in context.artifacts:
        ids={cid for role,cid,_ in context.edges(aid)
             if role in {"related_claim","claim_support","claim_against"}}
        links[aid]={cid:claims[cid] for cid in sorted(ids)}
    return context,links


def people_input(row,context):
    people=context.people_for(row["artifact_id"].strip())
    return {p:{k:v for k,v in context.people[p].items() if v}
            for p in set.union(*people) if p in context.people}


def dependency(r,model,row,record,claims,context):
    return model.identity(r,["reading-v1",{k:v for k,v in row.items() if v and k!="krk_review"},
                             {k:v for k,v in record.items() if k!="dependency"},claims,people_input(row,context)])


def parse(r,row):
    if not row.get("krk_review"):
        return None
    try:
        e=json.loads(row["krk_review"],object_pairs_hook=r.unique_object)
        require(isinstance(e,dict) and e["schema"]==1 and e["artifact_id"]==row["artifact_id"].strip()
                and e["choice"] in VERDICTS and HASH.fullmatch(e["dependency"])
                and HASH.fullmatch(e["review_sha256"]) and isinstance(e["claims"],dict))
        r.check_author(e["reviewer"])
        validate_text(r,e["reading"])
        require(isinstance(e["files"],list) and bool(e["files"])==(e["choice"] in READING))
        require(isinstance(e.get("offered_sha256",[]),list)
                and all(HASH.fullmatch(h) for h in e.get("offered_sha256",[])))
        for pair in e["files"]:
            require(isinstance(pair,list) and len(pair)==2)
            key,pin=pair
            r.events["text"](key,r.UNSAFE_CARD)
            require(not Path(key).is_absolute() and not key.startswith("~") and Path(key).as_posix()==key
                    and not set("\\:") & set(key) and not any(p.startswith(".") for p in Path(key).parts)
                    and HASH.fullmatch(pin))
        require(len(e["files"])==len({v[1] for v in e["files"]}))
        return e
    except (ValueError,TypeError,KeyError,RecursionError):
        return None


def declared(r,rows):
    return {key for row in rows.values() if (entry:=parse(r,row)) for key,_ in entry["files"]}


def state(r,model,row,claims,verified,context,intake,holds):
    e=parse(r,row)
    if not e:
        return None if not row.get("krk_review") else dict(status="invalid_review_record",files=[])
    pins=e["files"]+[[k,h] for k,h in intake.artifact_pins(r,row) if k and h]
    changed=[key for key,pin in pins if verified.get(key)!=pin or key in holds or pin in holds]
    if changed or e["dependency"]!=dependency(r,model,row,e,claims,context):
        return dict(status="stale_reading",files=[],changed_files=len(changed),
                    previous_review_sha256=e["review_sha256"],previous_verdict=e["choice"])
    return dict(status=e["choice"],files=e["files"],reviewer=e["reviewer"],review_sha256=e["review_sha256"],
                claim_review=sorted(claims),identity_authenticated=False,kinship_verified=False)


def record(r,app,model,decision,row,pairs,claims,context):
    verdict=decision["choice"]
    note=dict(schema=1,**decision,
              files=sorted(pairs),claims=claims,identity_authenticated=False,kinship_verified=False,
              observations=observations(app.load("biography",r.ROOT),decision["reading"],verdict))
    note["dependency"]=dependency(r,model,row,note,claims,context)
    return json.dumps(note,ensure_ascii=False,sort_keys=True,separators=(",",":"))


def queue(db,r,app,*,files=None,scan=None,retired=(),known=None):
    files=r.case_format["stored"](db) if files is None else files
    if not r.case_format["REQUIRED"].issubset(files):
        return []
    rows={v["artifact_id"].strip():v for _,v in
          r.boundary["register_records"]("artifacts",files["artifact-register.csv"]) if v.get("krk_review")}
    if not rows:
        return []
    model=app.load("migration_catalog",r.ROOT)
    intake=app.load("intake",r.ROOT)
    context,links=dependencies(r,app,files,model)
    wanted=declared(r,rows)
    scan=scan or intake._scan(r)
    allowed=intake.scope(r,app,scan=scan,reviewed_copies=wanted)["documents"]
    records=list(r.boundary["register_records"]("artifacts",files["artifact-register.csv"]))
    pinned=intake._pinned(r,app,scan,records,None,None)
    wanted.update(k for row in rows.values() for k,h in intake.artifact_pins(r,row) if k and h)
    wanted=(wanted & (allowed|pinned))-set(retired)
    known=known or {}
    digests={k:known[k] for k in wanted & known.keys()}
    digests.update(r.verified_digests(wanted-known.keys()))
    holds={v for x in r.review["scan_rows"](db) if x["status"]!="possible" for v in (x["file"],x["sha256"])}
    return [dict(artifact_id=aid,**state(r,model,row,links[aid],digests,context,intake,holds))
            for aid,row in rows.items()]
