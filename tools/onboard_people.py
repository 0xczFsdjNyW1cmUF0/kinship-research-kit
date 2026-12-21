"""Conservative Russian name leads. No inferred family links or automatic identity."""
import csv
from datetime import date
import io
import re

ALIASES = {
    "place": ("место","местность","населенный пункт","населённый пункт","place","place as written","location"),
    "birth_place": ("место рождения","где родился","birth place","place of birth"),
    "death_place": ("место смерти","где умер","death place","place of death"),
    "event_type": ("событие","вид события","тип события","event","event type"),
    "event_date": ("дата события","дата записи","дата","event date","record date","date"),
    "name": ("фио","ф и о","фамилия имя отчество фио","фамилия имя отчество","полное имя","персона","full name","name"),
    "surname": ("фамилия","surname","last name","family name"),
    "given": ("имя","first name","given name"),
    "middle": ("отчество","patronymic","middle name"),
    "birth": ("р","рождение","родился","родилась","род","дата рождения","год рождения","д р",
              "birth","birth date","birth year","date of birth","born","dob"),
    "death": ("смерть","умер","умерла","ум","скончался","скончалась","дата смерти",
              "год смерти","д с","death","death date","death year","date of death","died","dod"),
    "father": ("отец","фио отца","отец фио","father","father name","father full name"),
    "mother": ("мать","фио матери","мать фио","mother","mother name","mother full name"),
    "spouse": ("супруг","супруга","муж","жена","фио супруга","фио супруги",
               "spouse","husband","wife","spouse name","spouse full name"),
}
COLUMNS = {label:key for key,labels in ALIASES.items() for label in labels}
FIELDS = ("birth","death","father","mother","spouse")
DETAILS = {"place","birth_place","death_place","event_type","event_date"}
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
DOUBT = re.compile(r"[?~≈]|\b(?:не|нет|ни|либо|или|возможно|вероятно|ошиб\w*|сомнит\w*|"
                   r"предполож\w*|неизвест\w*|опроверг\w*|исключ\w*|гипотез\w*|"
                   r"недостовер\w*|отклон\w*|отверг\w*|предполага\w*|вероятн\w*|возможн\w*|"
                   r"поправк\w*|исправлен\w*|неподтверж\w*|ложн\w*|оспор\w*|спорн\w*|сомнен\w*|"
                   r"под\s+вопросом|опроверж\w*|непровер\w*|неустанов\w*|сомнени\w*|"
                   r"not|unknown|rejected|uncertain|disputed|unverified|unconfirmed|possible|hypothesis|false)\b",re.I)
INSTRUCTION = re.compile(r"\b(?:инструкци\w*|заполн\w*|вставьте|укажите|замените|шаблон\w*|"
                         r"пример\w*|образец|добавьте|введите|template|example|instructions?)\b",re.I)
NOT_NAMES = {"имя","отчество","фамилия","отец","мать","родители","супруг","супруга","сын","дочь",
             "семья","семьи","история","родословная","таблица","анкета","записи","источники",
             "муж","жена","место","год","дата","рождения","смерти","брак","фио","данные",
             "архив","книга","запись","сведения","родился","родилась","умер","умерла","без","из","для"}
TOKEN = re.compile(r"[А-ЯЁІЇЄҐЎ][а-яёіїєґўА-ЯЁІЇЄҐЎ]+(?:[-‑][А-ЯЁІЇЄҐЎ][а-яёіїєґўА-ЯЁІЇЄҐЎ]+)*")
ID = r"(?:\[(?:[A-Za-zА-Яа-я]{0,8}[-_]?)?\d+\]|@I\d+@|[PIР]\-?\d+)"
PREFIX = re.compile(r"^(?:(?:id|ид)\s*[:=]\s*)?"+ID+r"\s*[.:;|—–-]?\s*",re.I)
LABEL = re.compile(r"^(?:ф\.?\s*и\.?\s*о\.?|полное имя|персона|фамилия имя отчество|full[_ ]name)"
                   r"(?:\s+"+ID+r")?\s*[:=—–-]\s*",re.I)
PAIR = re.compile(r"^([\w. ]{1,32}?)\s*[:=—–-]\s*(.*)$")
VERB = re.compile(r"^(родился|родилась|умерла|умер|скончалась|скончался|род\.|р\.|ум\.)\s+(.+)$",re.I)
LIFE = re.compile(r"(?:\s*[(\[]|\s+)(\d{4})\s*[-–—]\s*(\d{4})(?:\s*гг?\.?)?[)\]]?$",re.I)


def norm(value):
    return " ".join(re.sub(r"[._-]+"," ",value.casefold()).split())


def name(value):
    value = " ".join(value.split())
    parts = value.split()
    if (2<=len(parts)<=4 and not DOUBT.search(value) and not INSTRUCTION.search(value)
            and all(TOKEN.fullmatch(t) and t.casefold() not in NOT_NAMES for t in parts)):
        return value
    return ""


def dated(value):
    value = re.sub(r"\s*(?:г\.?|года?)$","",value.strip(),flags=re.I)
    if re.fullmatch(r"[12]\d{3}",value):
        return value,int(value)
    iso = re.fullmatch(r"([12]\d{3})-(\d\d)-(\d\d)",value)
    local = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.([12]\d{3})",value)
    words = re.fullmatch(r"(\d{1,2})\s+([а-я]+)\s+([12]\d{3})",value.casefold())
    if iso:
        y,m,d = map(int,iso.groups())
    elif local:
        d,m,y = map(int,local.groups())
    elif words and words[2] in MONTHS:
        d,m,y = int(words[1]),MONTHS.index(words[2])+1,int(words[3])
    else:
        return "",None
    try:
        day = date(y,m,d)
    except ValueError:
        return "",None
    return day.isoformat(),y


def finish(line,person,pairs,uncertain=False,end_line=None):
    row = dict.fromkeys(FIELDS,"")
    row.update(line=line,end_line=end_line or line,name=person)
    years = {}
    rejected = set()
    for key,value in pairs:
        if key in DETAILS and value.strip() not in ("","-","—"):
            text = " ".join(value.split())
            if (not text.isprintable() or len(text)>256 or INSTRUCTION.search(text) or
                    (key in row and row[key]!=text)):
                rejected.add(key)
            else:
                row[key] = text
                uncertain = bool(uncertain or DOUBT.search(text))
            continue
        if key not in FIELDS or not value.strip() or value.strip() in {"-","—"}:
            continue
        if key in {"birth","death"}:
            parsed,years[key] = dated(value)
        else:
            parsed = name(value)
            if parsed.casefold()==person.casefold():
                parsed = ""
        if not parsed or (row[key] and row[key]!=parsed):
            rejected.add(key)
        row[key] = parsed
    if years.get("birth") and years.get("death"):
        if (years["birth"]>years["death"] or
                len(row["birth"])==len(row["death"])==10 and row["birth"]>row["death"]):
            rejected.update(("birth","death"))
    if row["father"] and row["father"]==row["mother"]:
        rejected.update(("father","mother"))
    for key in rejected:
        row[key] = ""
    row["review"] = bool(uncertain or rejected or not any(row[k] for k in FIELDS))
    return row


def columns(header):
    keys = [COLUMNS.get(norm(x)) for x in header]
    known = list(filter(None,keys))
    if len(known)!=len(set(known)):
        return None
    if "name" in keys or ("surname" in keys and "given" in keys):
        return keys,any(DOUBT.search(x) or INSTRUCTION.search(x) for x in header)


def table_row(line,columns,values):
    keys,suspect = columns
    if len(keys)!=len(values) or any(INSTRUCTION.search(x) for x in values):
        return None
    cells = {key:value.strip() for key,value in zip(keys,values) if key}
    split = " ".join(cells.get(k,"") for k in ("surname","given","middle")).strip()
    person = name(cells.get("name",split))
    if not person or ("name" in cells and split and name(split)!=person):
        return None
    if suspect or any(DOUBT.search(x) for x in values):
        return finish(line,person,[],True)
    return finish(line,person,cells.items())


def csv_rows(text,suffix):
    headers = []
    for sep in (("\t",) if suffix=="tsv" else (",",";","\t")):
        reader = csv.reader(io.StringIO(text,newline=""),delimiter=sep,strict=True)
        try:
            header = next(reader,[])
        except csv.Error:
            continue
        keys = columns(header)
        if keys:
            headers.append((reader,keys))
    if len(headers)!=1:
        return
    reader,keys = headers[0]
    rows = []
    try:
        line = reader.line_num+1
        for fields in reader:
            if fields:
                values = [cell.strip() for cell in fields if cell.strip()]
                if len(values)==1 and (DOUBT.search(values[0]) or INSTRUCTION.search(values[0])):
                    # No row key identifies which assertion the correction rejects.
                    return
                if len(fields)!=len(keys[0]):
                    return
                row = table_row(line,keys,fields)
                if row:
                    row["end_line"] = reader.line_num
                    rows.append(row)
            line = reader.line_num+1
    except csv.Error:
        return
    yield from rows


def fact(text):
    match = VERB.fullmatch(text) or PAIR.fullmatch(text)
    if match:
        key = COLUMNS.get(norm(match[1]))
        if key in FIELDS or key in DETAILS:
            return key,match[2]


def continuation(text):
    """Consecutive labelled fields can precede a correction to the whole entry."""
    if not text or len(text)>4096 or "|" in text:
        return []
    tail = re.sub(r"^[-*+•]\s+","",text).replace("**","").replace("__","")
    parts = [fact(s.strip()) for s in re.split("[;,]",tail)]
    return parts if all(parts) else []


# Literal parish formula only. Do not infer the child's identity from adjacent text.
WORD = r"[А-ЯЁІѢ][а-яёіѣъ]{1,39}"
COUPLE = re.compile(r"(?<![\w-])("+WORD+r"(?: +"+WORD+r"){1,2}) +и +"
                    r"(?:(?:законная +)?жена +его|законная +его +жена) +"
                    r"("+WORD+r"(?: +"+WORD+r"){1,2})(?=[,.;\t]|$)")


def couple(line,text):
    if len(text)>4096 or "жена" not in text or DOUBT.search(text) or INSTRUCTION.search(text):
        return
    matches = list(COUPLE.finditer(text))
    if len(matches)==1:
        m = matches[0]
        if re.search(r"[А-ЯЁ][а-яё]+ +$",text[:m.start()]):
            return
        person,other = map(name,m.groups())
        if person and other:
            row = finish(line,person,[("spouse",other)])
            if not row["review"]:
                row["explicit_wife"] = True
            return row


BIO = re.compile(r"^("+WORD+r"(?: +"+WORD+r"){1,2})"
                 r"(?: +(родился|родилась|умер|умерла) +(?:в +)?"
                 r"(\d{1,2} +[а-я]+ +[12]\d{3}|\d{1,2}\.\d{1,2}\.[12]\d{3}|[12]\d{3})"
                 r"(?: +(?:году|года|г\.))?| *, +([12]\d{3}) +года рождения)"
                 r"(?=$|[.,;](?: |$)| +(?:в|на|из) )")


def biography(line,value):
    m = BIO.match(value)
    if not m or not name(m[1]):
        return
    key = "death" if m[2] in {"умер","умерла"} else "birth"
    location = re.match(r"\s+(?:в|на)\s+([^.;\n]{1,200})(?:[.;]|$)",value[m.end():])
    fields = [(key,m[3] or m[4])]
    if location:
        fields.append((key+"_place",location[1]))
    doubtful = DOUBT.search(value) or re.search(r"\b(?:около|примерно|ок\.|между|приблизительно|до|после)\b",value)
    if doubtful or re.search(r"\b(?:[12]\d{3}|верси\w*|друг\w* +данн\w*|альтернатив\w*)\b",value[m.end():],re.I):
        return finish(line,m[1],fields,True)
    return finish(line,m[1],fields)


def note_rows(text):
    current = None
    table = None
    fence = blocked = None
    for line,raw in enumerate(io.StringIO(text,newline=None),1):
        clean = raw.strip()
        heading = re.match(r"^(#{1,6})\s+",clean)
        level = len(heading[1]) if heading else 0
        if fence:
            if clean.startswith(fence):
                fence = None
            continue
        if blocked:
            if not level or level>blocked:
                continue
            blocked = None
        if clean.startswith(("\x60\x60\x60","~~~")):
            fence = clean[:3]
        if level and INSTRUCTION.search(clean):
            blocked = level
        if (fence or blocked or not clean or len(clean)>4096 or raw.startswith("    ")
                or clean.startswith((">","<")) or INSTRUCTION.search(clean)):
            clean = ""
        if current and clean and not level and "|" not in clean:
            parts = continuation(clean)
            if parts:
                current[2].extend(parts)
                current[4] = line
                continue
        if current:
            yield finish(*current)
            current = None
        if "|" in clean and not table and PREFIX.match(clean):
            clean = PREFIX.sub("",clean)
        # A quotation in a table cell is not a stand-alone parish formula.
        pair = couple(line,clean) if "|" not in clean else None
        if pair:
            yield pair
            continue
        if "|" in clean:
            fields = [s.strip().replace("**","") for s in clean.strip("|").split("|")]
            if table and all(re.fullmatch(r":?-{3,}:?",s) for s in fields):
                continue
            keys = columns(fields)
            if keys:
                table = keys
            elif table:
                row = table_row(line,table,fields)
                if row:
                    yield row
            continue
        table = None
        if not clean:
            continue
        value = clean[heading.end():] if heading else clean
        value = re.sub(r"^(?:[-*+•]|\d+[.)])\s+","",value)
        bold = value.startswith(("**","__"))
        value = value.replace("**","").replace("__","")
        value = PREFIX.sub("",value)
        bio = biography(line,value)
        if bio:
            current = [line,bio["name"],[(key,bio[key]) for key in ("birth","death","birth_place","death_place")
                                         if key in bio],bio["review"],line]
            continue
        labelled = LABEL.match(value)
        if labelled:
            value = PREFIX.sub("",value[labelled.end():])
        pieces = re.split(r"\s*[;,]\s*|\s+[—–-]\s+(?=[а-яё])",value)
        main = pieces[0].strip()
        years = LIFE.search(main)
        if years:
            main = main[:years.start()].strip()
        single = re.fullmatch(r"(.+?)\s*\(([^()]*)\)",main)
        if single and fact(single[2]):
            main = single[1]
            pieces.append(single[2])
        person = name(main)
        if not person:
            continue
        if not (labelled or years or bold or level or len(pieces)>1 or
                re.search(r"(?:вич|вна|ична)\b",person,re.I)):
            continue
        pairs = [("birth",years[1]),("death",years[2])] if years else []
        extra = [fact(s) for s in pieces[1:] if s]
        if any(DOUBT.search(s) and not fact(s) for s in pieces[1:]):
            pairs = []
            extra = []
            current = [line,person,[],True,line]
        else:
            pairs.extend(x for x in extra if x)
            current = [line,person,pairs,not all(extra),line]
    if current:
        yield finish(*current)


def withhold(row,end):
    row.update(review=True,end_line=end,withheld=True)
    row.pop("text_hints",None)
    row.pop("explicit_wife",None)
    for field in FIELDS:
        row[field] = ""
    for field in DETAILS:
        row.pop(field,None)


def contextual(rows,text):
    # A rejected section includes its subheadings, until a peer/higher heading.
    # Delay release of leads until the next nonempty line has been examined.
    lines = [s.strip() for s in io.StringIO(text,newline=None)]
    blocked = fence = None
    cursor = 0
    table_end = field_end = 0
    rejected_block = False
    for row in rows:
        while cursor<row["line"]:
            value = lines[cursor]
            cursor += 1
            if fence:
                if value.startswith(fence):
                    fence = None
                continue
            if value.startswith(("\x60\x60\x60","~~~")):
                fence = value[:3]
                continue
            heading = re.match(r"^(#{1,6})\s+",value)
            if heading:
                rejected_block = False
                level = len(heading[1])
                if blocked and level<=blocked:
                    blocked = None
                if not blocked and (DOUBT.search(value) or INSTRUCTION.search(value)):
                    blocked = level
            elif value.rstrip("*_ ").endswith(":") and (DOUBT.search(value) or INSTRUCTION.search(value)):
                rejected_block = True
        previous = row["line"]-2
        while previous>=0 and not lines[previous]:
            previous -= 1
        label = lines[previous] if previous>=0 else ""
        if label and len(label)<256 and (DOUBT.search(label) or INSTRUCTION.search(label)):
            withhold(row,row["end_line"])
        end = row["end_line"]
        if "text_hints" in row:
            # A free-text name may not have a corresponding structured record.
            # Look past its fields before deciding whether the passage survives.
            if field_end<=end:
                field_end = end
                while field_end<len(lines) and continuation(lines[field_end]):
                    field_end += 1
            end = field_end
        if "|" in lines[end-1]:
            if table_end<end:
                table_end = end
                while table_end<len(lines) and "|" in lines[table_end]:
                    table_end += 1
            end = table_end
        while end<len(lines) and not lines[end]:
            end += 1
        tail = lines[end] if end<len(lines) else ""
        if (tail and not tail.startswith("#") and not LABEL.match(tail)
                and "|" not in tail and DOUBT.search(tail)):
            withhold(row,end+1)
        elif blocked or fence or rejected_block:
            withhold(row,row["end_line"])
        yield row


def extract(text,suffix):
    if not isinstance(text,str) or "\0" in text:
        return
    suffix = suffix.casefold().lstrip(".")
    text = text.removeprefix("\ufeff")
    if suffix in {"csv","tsv"}:
        rows = list(csv_rows(text,suffix))
        yield from rows
        if suffix=="tsv" and not rows:
            first = next(io.StringIO(text,newline=None),"")
            if "\t" in first and (DOUBT.search(first) or INSTRUCTION.search(first)
                    or any(norm(value) in COLUMNS for value in first.split("\t"))):
                return
            values = io.StringIO(text,newline=None)
            pairs = (couple(line,value.strip()) for line,value in enumerate(values,1))
            yield from contextual(filter(None,pairs),text)
    elif suffix in {"md","markdown","txt"}:
        yield from contextual(note_rows(text),text)
