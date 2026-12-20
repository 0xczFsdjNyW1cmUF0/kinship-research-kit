"""Conservative in-memory union of structurally checked GEDCOM 5.5.1 trees."""
from collections import Counter, defaultdict
from contextlib import redirect_stdout
from datetime import date
from hashlib import sha256
import io
import re


LINE = re.compile(r"([0-9]+) +(?:@([^@\s]+)@ +)?([A-Z_0-9]+)(?: (.*))?")
POINTER = re.compile(r"@([^@\s]+)@")
UID = re.compile(r"(?:[a-f0-9]{32,64}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})",re.I)
ROLES = {"HUSB","WIFE","CHIL"}


def require(ok, message="invalid union input"):
    if not ok:
        raise ValueError(message)


def verify(raw,validate):
    with redirect_stdout(io.StringIO()):
        require(validate.validate(raw)==0,"GEDCOM did not pass validation")


def parse(raw,validate):
    verify(raw,validate)
    text = raw.decode("utf-8-sig")
    records,header = {},[]
    pointer_risk = []
    for line in text.replace("\r\n","\n").replace("\r","\n").splitlines():
        fields = LINE.fullmatch(line)
        require(fields,"unsupported line syntax")
        depth,key,tag,value = fields.groups()
        depth = int(depth)
        del pointer_risk[depth:]
        risk = "@" in (value or "").replace("@@","")
        if tag in {"CONT","CONC"}:
            require(pointer_risk and not pointer_risk[-1] and not risk,
                    "possible continued pointer")
        pointer_risk.append(risk)
        if depth==0:
            if tag=="TRLR":
                break
            if tag=="HEAD":
                part = header
                continue
            part = records[key] = []
        # Escape sequences and literal @@ signs are text. Only a complete
        # pointer value is a reference. Never substitute arbitrary substrings.
        match = POINTER.fullmatch((value or "").strip())
        ref = match[1] if match else None
        if not ref and value:
            require(not re.search(r"@[^@#\s][^@\s]*@",value.replace("@@","")),
                    "ambiguous embedded pointer")
        part.append((depth,tag,value,ref))
    versions,forms,chars = [],[],[]
    owner = None
    for depth,tag,value,ref in header:
        value = (value or "").strip()
        if depth==1:
            owner = tag
            if tag=="CHAR":
                chars.append(value.upper())
        elif depth==2 and owner=="GEDC":
            if tag=="VERS":
                versions.append(value)
            if tag=="FORM":
                forms.append(value)
        if tag in {"CONT","CONC"} and owner in {"GEDC","CHAR"}:
            raise ValueError("continued GEDCOM header declaration")
    require(sum(d==1 and t=="GEDC" for d,t,_,_ in header)==1 and
            versions==["5.5.1"] and forms in ([],["LINEAGE-LINKED"]) and
            (chars==["UTF-8"] or (not chars and text.isascii())),
            "expected GEDCOM 5.5.1 UTF-8")
    for group in [header,*records.values()]:
        for _,_,_,ref in group:
            require(ref is None or ref in records,"unresolved source pointer")
    return header,records


def stable_ids(records):
    by_uid = defaultdict(list)
    for key,record in records.items():
        if record[0][1]!="INDI":
            continue
        values = []
        for d,t,v,_ in record:
            if d==1:
                uid_field = t in {"UID","_UID"}
                if uid_field:
                    values.append(v or "")
            elif d==2 and t in {"CONC","CONT"} and uid_field:
                # A continued identifier could collide after logical joins.
                # Preserve all records instead of deciding its identity here.
                return {}
        for value in values:
            value = value.strip().strip("{}").replace("-","")
            if not UID.fullmatch(value):
                continue
            uid = value.lower().replace("-","")
            if len(set(uid))>1:
                by_uid[uid].append(key)
    return by_uid


def remap(record,mapping):
    rows = []
    for depth,tag,value,ref in record:
        if ref:
            ref = mapping[ref]
            value = "@"+ref+"@"
        rows.append((depth,tag,value,ref))
    return rows


def branches(record):
    # Compare complete level-one subtrees including nested notes, role
    # qualifiers and repetitions. A field never matches across two events.
    groups = []
    for row in record[1:]:
        if row[0]==1:
            groups.append([])
        groups[-1].append(row)
    return Counter(map(tuple,groups))


def members(record):
    return {(tag,ref) for depth,tag,_,ref in record if depth==1 and tag in ROLES}


def calendar_date(value,strict=False):
    if not strict and re.fullmatch(r" *(?:ABT|CAL|EST|BEF|AFT) +(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC) +[12][0-9]{3} *",value):
        return " ".join(value.split())
    match = re.fullmatch(r" *([0-9]{1,2}) +([A-Z]{3}) +([0-9]{4}) *",value)
    if match:
        day,month,year = match.groups()
        try:
            number = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split().index(month)+1
            date(int(year),number,int(day))
        except ValueError:
            return None if strict else value
        return " ".join(match.groups())
    return None if strict else value


def wrap_text(prefix,value,continuation):
    # Reserve two characters for CRLF. Readers may trim whitespace on either
    # side of a CONC boundary. Never divide a literal escaped at-sign.
    lines,parts = [],[]
    start = 0
    while start<len(value):
        end = min(start+253-len(prefix),len(value))
        if end<len(value):
            while end>start and (value[end-1].isspace() or value[end].isspace()
                                 or value[end-1:end+1]=="@@"):
                end -= 1
        require(end>start,"no lossless CONC boundary")
        parts.append(value[start:end])
        lines.append(prefix+parts[-1])
        prefix = continuation
        start = end
    require("".join(parts)==value,"CONC text changed")
    return lines


def emit(record,report,key=None):
    for i,(depth,tag,value,ref) in enumerate(record):
        if tag=="FILE":
            tag = "_KRK_INACTIVE_FILE"
        level = depth if key else depth+1
        prefix = (f"0 @{key}@ " if depth==0 else f"{level} ")+tag
        if tag=="DATE" and value and not ref:
            j = i+1
            while j<len(record) and record[j][0]>depth and record[j][1] not in {"CONC","CONT"}:
                j += 1
            if j==len(record) or record[j][0]<=depth:
                normalized = calendar_date(value)
                report["normalized_dates"] += int(normalized!=value)
                value = normalized
        line = prefix+(" "+value if value is not None else "")
        if len(line)<=253:
            yield line
            continue
        require(tag in {"NOTE","CONT","CONC","TITL","PAGE","AUTH","AUTHOR"} and value and not ref,
                "unsupported long GEDCOM field")
        child = level if tag in {"CONT","CONC"} else level+1
        lines = wrap_text(prefix+" ",value,f"{child} CONC ")
        report["added_conc"] += len(lines)-1
        yield from lines


def combine(inputs,validate):
    records,headers,seen = {},[],{}
    report = dict(schema=1,inputs=0,unique_trees=0,records=0,mapping={},duplicates=[],
                  merged_individuals=0,merged_families=0,uid_conflicts=[],inactive_files=0,
                  normalized_dates=0,added_conc=0,
                  verified_fact=False,caveats=["draft_review_required","original_headers_nested",
                    "file_locators_inactive","unresolved_identity_kept_separate"])
    for path,raw in inputs:
        require(isinstance(path,str) and path.isprintable() and ":" not in path and "\\" not in path
                and all(part not in ("",".","..") for part in path.split("/"))
                and path not in report["mapping"] and isinstance(raw,bytes))
        report["inputs"] += 1
        digest = sha256(raw).hexdigest()
        if digest in seen:
            first,original = seen[digest]
            require(raw==original,"digest collision")
            report["mapping"][path] = report["mapping"][first].copy()
            report["duplicates"].append(dict(path=path,duplicate_of=first,sha256=digest))
            continue
        header,source = parse(raw,validate)
        seen[digest] = path,raw
        # Preserve every record in its own namespace until comparison and
        # privacy checks have been applied to the complete set of trees.
        old = stable_ids(records)
        for uid,keys in stable_ids(source).items():
            if uid in old:
                report["uid_conflicts"].extend(dict(path=path,xref=x) for x in keys)
        mapping = {key:"K"+str(len(records)+i) for i,key in enumerate(source,1)}
        for key in source:
            records[mapping[key]] = remap(source[key],mapping)
        report["mapping"][path] = mapping
        headers.append((digest,remap(header,mapping)))
    require(headers,"no GEDCOM inputs")
    lines = ["0 HEAD","1 SOUR KRK","2 NAME Kinship Research Kit","1 SUBM @KRKSUB@",
             "1 GEDC","2 VERS 5.5.1","2 FORM LINEAGE-LINKED","1 CHAR UTF-8",
             "1 NOTE Draft union. Review identities, citations and inactive file references."]
    for digest,header in headers:
        lines.append("1 _KRK_HEAD "+digest)
        lines.extend(emit(header,report))
    lines.extend(["0 @KRKSUB@ SUBM","1 NAME Kinship Research Kit draft"])
    for key,record in records.items():
        lines.extend(emit(record,report,key))
    lines.append("0 TRLR")
    result = ("\r\n".join(lines)+"\r\n").encode()
    verify(result,validate)
    report.update(unique_trees=len(headers),records=len(records),
                  inactive_files=sum(t=="FILE" for group in [*(h for _,h in headers),*records.values()]
                                     for _,t,_,_ in group))
    return result,report
