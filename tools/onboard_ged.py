"""Render a new GEDCOM draft from isolated questionnaire mentions, in memory."""
from datetime import date
import io
import re
import unicodedata


MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
WARNING = "Draft hypothesis from local text. Verify the original and identity before use."


def check_salvage_date(value):
    match = re.fullmatch(r"(?:(?:ABT|BEF|AFT|CAL|EST) +)?(?:(?:([0-9]{1,2}) +)?"
                         r"([A-Z]{3}) +)?([1-9][0-9]{2,3})",value)
    require(match)
    day,month,year = match.groups()
    date(int(year),MONTHS.index(month)+1 if month else 1,int(day or 1))


def salvage(raw):
    """Return isolated review leads, never a repaired tree or resolved links."""
    if not isinstance(raw,bytes) or len(raw)>128*1024**2:
        return []
    seen,found = set(),{}
    current = None
    # Split only on physical GEDCOM boundaries. Unicode separators are data
    # errors, never opportunities to introduce a new record.
    stream = io.BytesIO(raw.removeprefix(b"\xef\xbb\xbf").replace(b"\r\n",b"\n").replace(b"\r",b"\n"))
    for number,body in enumerate(stream,1):
        if number>2_000_000:
            return []
        if re.fullmatch(rb"0 +TRLR *\n?",body):
            break
        if body.startswith(b"0 "):
            current = None
            match = re.match(rb"0 +@([A-Za-z0-9_][A-Za-z0-9_.-]{0,63})@",body)
            if not match:
                continue
            key = match[1].decode("ascii")
            if key in seen:
                found.pop(key,None)
                continue
            seen.add(key)
            if len(seen)>250000:
                return []
            if not re.fullmatch(rb" +INDI *\n?",body[match.end():]):
                continue
            current = dict(xref=key,name="",birth="",death="",place="",line=number)
            found[key] = current
            events,event,stack = set(),None,["INDI"]
            continue
        if current is None:
            continue
        try:
            require(len(body)<=4096)
            line = body.removesuffix(b"\n").decode("utf-8")
            literal(line)
            match = re.fullmatch(r"([1-9][0-9]?) +([A-Z_0-9]+)(?: (.*))?",line)
            require(match and int(match[1])<=len(stack))
            depth,tag,value = int(match[1]),match[2],(match[3] or "").strip(" ")
            del stack[depth:]
            require(tag not in ("CONC","CONT") or stack[-1]=="NOTE")
            stack.append(tag)
            field = None
            if depth==1:
                event = None
                if tag in ("BIRT","DEAT"):
                    require(tag not in events and value in ("","Y"))
                    events.add(tag)
                    event = tag
                elif tag=="NAME":
                    field = "name"
            elif depth==2 and event:
                if tag=="DATE":
                    field = "birth" if event=="BIRT" else "death"
                elif tag=="PLAC" and event=="BIRT":
                    field = "place"
            if field:
                require(not current[field] and 0<len(value)<=240 and value[0]!="-")
                require(all(c.isalpha() or c in "0123456789 /,.'’()-–" or
                            unicodedata.category(c)=="Mn" for c in value))
                if field in ("birth","death"):
                    check_salvage_date(value)
                else:
                    require(any(c.isalpha() for c in value))
                current[field] = value
        except ValueError:
            del found[current["xref"]]
            current = None
    return [row for row in found.values() if row["name"]]


def require(ok):
    if not ok:
        raise ValueError("invalid questionnaire for GEDCOM draft")


def literal(value):
    # No user input may supply a line boundary, pointer or escape sequence.
    require(isinstance(value,str) and not any(
        unicodedata.category(c) in {"Cc","Cf","Cs","Zl","Zp"} for c in value))
    return value.replace("@","@@")


def note(lines,value):
    # Keep UTF-8 characters and escaped literal at signs together. CONC
    # continues the same note, never a GEDCOM pointer or a structural tag.
    prefix, part, length = "1 NOTE ", [], 0
    for char in value:
        encoded = "@@" if char=="@" else char
        size = len(encoded.encode("utf-8"))
        if length+size>240:
            lines.append(prefix+"".join(part))
            prefix,part,length = "2 CONC ",[],0
        part.append(encoded)
        length += size
    lines.append(prefix+"".join(part))


def calendar(value):
    if re.fullmatch("[1-9][0-9]{3}",value):
        return value,date(int(value),1,1),date(int(value),12,31)
    if re.fullmatch("[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}",value):
        try:
            d = date.fromisoformat(value)
        except ValueError:
            return None
        return f"{d.day} {MONTHS[d.month-1]} {d.year}",d,d
    return None


def render(rows):
    """No linking across rows, including identical names or repeated sources."""
    lines = ["0 HEAD","1 SOUR KRK","2 NAME Kinship Research Kit","1 SUBM @SUB1@",
             "1 GEDC","2 VERS 5.5.1","2 FORM LINEAGE-LINKED","1 CHAR UTF-8",
             "1 NOTE "+WARNING,"0 @SUB1@ SUBM","1 NAME Kinship Research Kit draft"]
    count = 0
    for row in rows:
        require(isinstance(row,dict) and type(row.get("review")) is bool)
        if row["review"]:
            continue
        for key in ("name","birth","death","father","mother","spouse","path"):
            literal(row.get(key))
        require(row["name"].strip() and type(row.get("line")) is int and 0<row["line"]<2**63)
        require(isinstance(row.get("sha256"),str) and re.fullmatch("[0-9a-fA-F]{64}",row["sha256"]))
        path = row["path"]
        require(path.strip() and ":" not in path and "\\" not in path and
                all(part and not part.startswith(".") for part in path.split("/")))
        count += 1
        source,family = f"@S{count}@",f"@F{count}@"
        page = f'line {row["line"]}'
        end = row.get("end_line",row["line"])
        require(type(end) is int and row["line"]<=end<2**63)
        if end!=row["line"]:
            page = f'lines {row["line"]}-{end}'
        couple = f"@W{count}@" if row.get("explicit_wife") is True and row["spouse"] else None
        roles = ("name","father","mother","spouse")
        ids = {role:f"@I{4*(count-1)+i}@" for i,role in enumerate(roles,1) if row[role].strip()}
        parents = [("father","HUSB"),("mother","WIFE")]
        has_parents = any(role in ids for role,_ in parents)

        def cite(level):
            lines.extend([f"{level} SOUR {source}",f"{level+1} PAGE {page}",f"{level+1} QUAY 0"])

        for role,ref in ids.items():
            lines.append(f"0 {ref} INDI")
            name = literal(row[role].strip())
            # Slashes imply a surname in GEDCOM. Do not assign one by guess.
            if "/" in name or len(name.encode("utf-8"))>240:
                note(lines,"Name as supplied: "+row[role])
            else:
                lines.append("1 NAME "+name)
            if role=="name":
                birth,death = calendar(row["birth"]),calendar(row["death"])
                conflict = birth and death and death[2]<birth[1]
                if conflict:
                    note(lines,"Conflicting dates. Check the original chronology.")
                for tag,field,parsed in (("BIRT","birth",birth),("DEAT","death",death)):
                    if parsed and not conflict:
                        lines.extend(["1 "+tag,"2 DATE "+parsed[0]])
                        cite(2)
                    elif row[field]:
                        note(lines,"Reported "+field+" for review: "+row[field])
                if has_parents:
                    lines.append("1 FAMC "+family)
            elif role in ("father","mother"):
                lines.append("1 FAMS "+family)
            # GEDCOM 5.5.1 spouse slots require roles the form does not give.
            if "spouse" in ids and role in ("name","spouse"):
                if couple:
                    lines.append("1 FAMS "+couple)
                else:
                    other = ids["spouse" if role=="name" else "name"]
                    lines.extend(["1 ASSO "+other,"2 RELA Reported spouse (hypothesis)"])
                    cite(2)
            note(lines,WARNING)
            cite(1)

        if couple:
            lines.extend([f"0 {couple} FAM","1 HUSB "+ids["name"],"1 WIFE "+ids["spouse"]])
            note(lines,WARNING)
            cite(1)
        if has_parents:
            lines.append(f"0 {family} FAM")
            for role,tag in parents:
                if role in ids:
                    lines.append("1 "+tag+" "+ids[role])
            lines.append("1 CHIL "+ids["name"])
            note(lines,"Reported parent roles only. No marriage or biological relationship verified.")
            cite(1)
        lines.extend([f"0 {source} SOUR","1 TITL Local text, "+page])
        note(lines,"Path: "+path)
        note(lines,"SHA-256: "+row["sha256"])
    require(count)
    lines.append("0 TRLR")
    return ("\r\n".join(lines)+"\r\n").encode("utf-8")


def name_key(value):
    # Allow surname-first rendering, but no transliteration, initials or fuzzy spelling.
    parts = value.replace("/"," ").casefold().split()
    if not 2<=len(parts)<=5 or any(len(p)<2 or not p.replace("-","").isalpha() for p in parts):
        return ()
    return tuple(sorted(parts))


def day_key(value):
    match = re.fullmatch(r"(\d{1,2}) +([A-Z]{3}) +(\d{4})",value)
    try:
        if match:
            return date(int(match[3]),MONTHS.index(match[2])+1,int(match[1])).isoformat()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}",value):
            return date.fromisoformat(value).isoformat()
    except ValueError:
        pass
    return ""


def export_stamp(raw):
    """Use only the single HEAD.DATE and its own valid TIME subordinate."""
    import datetime
    if not raw:
        return "",""
    lines = raw.decode("utf-8-sig",errors="replace").replace("\r\n","\n").replace("\r","\n").split("\n")
    if not lines or lines[0].rstrip()!="0 HEAD":
        return "",""
    dates,times = [],[]
    under_date = False
    for line in lines[1:]:
        if line.startswith("0 "):
            break
        if line.startswith("1 "):
            under_date = line.startswith("1 DATE ")
            if under_date:
                dates.append(day_key(line[7:].strip()))
        elif under_date and line.startswith("2 TIME "):
            value = line[7:].strip()
            if not re.fullmatch(r"\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?",value):
                return "",""
            try:
                times.append(datetime.time.fromisoformat(value).isoformat(timespec="microseconds"))
            except ValueError:
                return "",""
    if len(dates)!=1 or not dates[0] or len(times)>1:
        return "",""
    return dates[0],times[0] if times else ""


def compare_dates(current,current_ns,source,source_ns):
    left,left_time = export_stamp(current)
    right,right_time = export_stamp(source)
    def order(a,b):
        if not a or not b:
            return "unknown"
        return "older" if b<a else "newer" if b>a else "same"
    dates = order(left,right)
    if dates=="same" and left_time and right_time:
        dates = order(left_time,right_time)
    times = order(current_ns,source_ns)
    chronology = "conflicting" if {dates,times}=={"older","newer"} else dates
    return dict(export_order=dates,working_date=left,source_date=right,working_time=left_time,source_time=right_time,
                working_mtime_ns=current_ns,
                source_mtime_ns=source_ns,file_order=times,chronology=chronology)


def enrich(raw,rows,validator):
    """Add source-backed review notes to a separate copy. Never create an identity by name."""
    from collections import defaultdict
    fields = validator.validated_fields(raw)
    names = defaultdict(set)
    dates = defaultdict(lambda:defaultdict(list))
    notes = defaultdict(set)
    surnames = defaultdict(set)
    places = defaultdict(lambda:defaultdict(set))
    owner = event = None
    for level,xref,tag,value in fields:
        if level==0:
            owner = xref if tag=="INDI" else None
        elif owner and level==1:
            event = {"BIRT":"birth","DEAT":"death"}.get(tag)
            if tag=="NAME" and name_key(value):
                names[name_key(value)].add(owner)
                if value.count("/")==2:
                    surnames[owner].add(value.split("/")[1].strip().casefold())
            if tag=="NOTE":
                notes[owner].add(value.partition(" | ")[0])
        elif owner and level==2 and event and tag=="PLAC":
            places[owner][event].add(value.casefold())
        elif owner and level==2 and event and tag=="DATE":
            dates[owner][event].append(value)
    added = defaultdict(list)
    for row in rows:
        possible = names.get(name_key(row["name"]),())
        if len(possible)!=1 or row.get("uncertain"):
            continue
        person, = possible
        if "/" in row["name"] and (row["name"].count("/")!=2 or
                surnames[person]!={row["name"].split("/")[1].strip().casefold()}):
            continue
        location = row.get("birth_place") or row.get("place")
        if location and places[person]["birth"] and places[person]["birth"]!={location.casefold()}:
            continue
        born,died = (row.get(k) or next(iter(dates[person][k]),"") for k in ("birth","death"))
        byear = day_key(born)[:4] or born[-4:]
        dyear = day_key(died)[:4] or died[-4:]
        if born and died and ((day_key(born) and day_key(died) and day_key(born)>day_key(died))
                             or byear.isdigit() and dyear.isdigit() and int(byear)>int(dyear)):
            continue
        match = False
        for key in ("birth","death"):
            local = dates[person][key]
            other = row.get(key,"")
            if not local or not other:
                continue
            if len(local)!=1:
                break
            day = day_key(other)
            if day and day==day_key(local[0]):
                match = True
            elif local[0]!=other:
                break
        else:
            if not match:
                continue
            row["matched_xref"] = person
            if "chronology" in row and row["chronology"]!="newer":
                row["historical_only"] = True
                continue
            values = "; ".join(k+"="+row[k] for k in ("birth","death","birth_place","place")
                               if row.get(k))
            if "chronology" in row:
                values = "Matching name and date in another export. Verify the source independently."
            unit = "record" if row.get("locator")=="structured_record" else "line"
            marker = f'KRK lead (unverified) SHA256 {row["sha256"]} {unit} {row["line"]}'
            value = marker+" | "+values
            if marker not in notes[person]:
                literal(value)
                note(added[person],value)
                notes[person].add(marker)
    if not added:
        return raw,0
    # Keep every original line byte-for-byte, including BOM and CRLF.
    output = bytearray()
    owner = None
    count = 0
    for line in raw.splitlines(keepends=True):
        if line.startswith(b"0 "):
            if owner in added:
                ending = b"\r\n" if line.endswith(b"\r\n") else b"\r" if line.endswith(b"\r") else b"\n"
                for part in added[owner]:
                    output.extend(part.encode("utf-8")+ending)
                    count += part.startswith("1 NOTE ")
            record = re.fullmatch(rb"0 +@([^@\s]+)@ +INDI *",line.rstrip(b"\r\n"))
            owner = record[1].decode("utf-8") if record else None
        output.extend(line)
    result = bytes(output)
    require(count==sum(s.startswith("1 NOTE ") for parts in added.values() for s in parts))
    validator.validated_fields(result)
    return result,count


def repair_reciprocals(raw,validator):
    """Complete explicit child pointers in a separate copy, or return the input intact."""
    from collections import defaultdict
    from contextlib import redirect_stdout

    fields,issues = [],{}
    with redirect_stdout(io.StringIO()):
        invalid = validator.validate(raw,records=fields,diagnostics=issues)
    if (not invalid or not issues.get("asymmetric_links") or issues["duplicate_ids"]
            or issues["broken_references"] or issues.get("invalid_records",1)):
        return raw,0

    # Diagnostics list only the first few asymmetries. Reconstruct the full set
    # from parsed level-one pointers, never from an event or a spouse role.
    lines = raw.splitlines(keepends=True)
    if len(fields)!=len(lines):
        return raw,0
    families = defaultdict(set)
    forward,reverse = set(),set()
    ends = {}
    qualified = set()
    owner = None
    for index,(level,xref,tag,value) in enumerate(fields):
        if level==0:
            if owner:
                ends[owner] = index
            owner = xref
        elif level==1 and tag in ("FAMC","CHIL"):
            target = value[1:-1]
            child,family = (owner,target) if tag=="FAMC" else (target,owner)
            if index+1<len(fields) and fields[index+1][0]>1:
                # A typed pedigree remains on the original child pointer.
                depth,_,subtype,detail = fields[index+1]
                if not (tag=="FAMC" and depth==2 and subtype=="PEDI"
                        and detail.casefold() in {"birth","adopted","foster","sealing"}
                        and (index+2==len(fields) or fields[index+2][0]<=1)):
                    qualified.add((child,family))
            families[child].add(family)
            (forward if tag=="FAMC" else reverse).add((child,family))
    missing = forward ^ reverse
    if missing & qualified or len(missing)!=issues["asymmetric_links"]:
        return raw,0
    additions = defaultdict(list)
    for child,family in sorted(missing):
        if len(families[child])!=1 or not all(
                re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}",key) for key in (child,family)):
            return raw,0
        if (child,family) in forward:
            additions[ends[family]].append(f"1 CHIL @{child}@")
        else:
            additions[ends[child]].append(f"1 FAMC @{family}@")

    output = bytearray()
    for index,line in enumerate(lines):
        if index in additions:
            previous = lines[index-1]
            ending = previous[len(previous.rstrip(b"\r\n")):]
            for pointer in additions[index]:
                output.extend(pointer.encode("ascii")+ending)
        output.extend(line)
    candidate = bytes(output)
    try:
        validator.validated_fields(candidate)
    except ValueError:
        return raw,0
    return candidate,len(missing)
