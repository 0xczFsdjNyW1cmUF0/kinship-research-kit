"""Render a new GEDCOM draft from isolated questionnaire mentions, in memory."""
from datetime import date
import re
import unicodedata


MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
WARNING = "Draft hypothesis from local text. Verify the original and identity before use."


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
