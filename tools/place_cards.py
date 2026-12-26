"""Case-local, versioned historical place cards. All text here is untrusted data."""
from collections import defaultdict
from datetime import date
import json
from pathlib import Path
import re
import unicodedata


OPEN = "```krk-place-v1"
CARD = re.compile(r"sources/place-([A-Za-z][A-Za-z0-9_-]{0,47})[.]md")
IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,47}")
LIMIT = 1024**2
KINDS = {"name","rename","civil","province","district","volost","parish","registry","archive",
         "book","settlement","merged_into","split_from","abolished","moved","neighbour","coordinates"}
STATUS = {"documented","hypothesis","disputed","rejected","unclear"}
QUESTIONS = {"id","name","area","person","year","faith","event","series","edition","pages","question","kind"}
LEADS = {"index","lead","ocr"}


def require(ok):
    if not ok:
        raise ValueError("invalid place evidence or query")


def fold(text):
    """Match spellings only. Never merge by this key."""
    value = unicodedata.normalize("NFC",text).casefold().translate(str.maketrans("ѣіёѳ","еиеф"))
    return " ".join(re.sub(r"ъ\b","",value).split())


def number(value,maximum=9999):
    require(type(value) is int and 1<=value<=maximum)


def validate_strings(record,unsafe):
    if isinstance(record,dict):
        for k,v in record.items():
            validate_strings(k,unsafe)
            validate_strings(v,unsafe)
    elif isinstance(record,list):
        for v in record:
            validate_strings(v,unsafe)
    elif isinstance(record,str):
        require(0<len(record)<=1024 and record.strip()==record and record.isprintable()
                and "```" not in record and not unsafe.search(unicodedata.normalize("NFKC",record)))


def fields(obj,required,optional=(),numbers=()):
    require(isinstance(obj,dict) and set(required)<=obj.keys()<=set(required)|set(optional)
            and all(type(v) is (int if k in numbers else str) for k,v in obj.items()))


def validate(card,unsafe):
    required = {"schema","id","label","sources","statements"}
    require(isinstance(card,dict) and required<=card.keys()<=
            required|{"area","people","checks","type","landmarks","question"})
    require(type(card["schema"]) is int and card["schema"]==1 and
            isinstance(card["id"],str) and IDENTIFIER.fullmatch(card["id"]))
    require(all(isinstance(card[k],str) for k in ("label","area","type","landmarks","question") if k in card))
    validate_strings(card,unsafe)
    sources = card["sources"]
    require(isinstance(sources,dict) and sources)
    for sid,source in sources.items():
        require(IDENTIFIER.fullmatch(sid))
        fields(source,{"locator","group","checked"},{"path","sha256","published","citation","line","field","role","reviewer"},
               {"published","line"})
        if "role" in source:
            require(source["role"] in LEADS|{"original","copy","extract","reference","testimony"})
        require("field" not in source or "line" in source)
        require(date.fromisoformat(source["checked"]).isoformat()==source["checked"])
        if "published" in source:
            number(source["published"])
        if "path" in source:
            path = source["path"]
            require(re.fullmatch("[0-9a-f]{64}",source.get("sha256","")) and "\\" not in path
                    and ":" not in path and not path.startswith(("/","~","@")) and path==Path(path).as_posix()
                    and not any(p.startswith(".") for p in path.split("/")))
            if "line" in source:
                number(source["line"],10**9)
        else:
            require("citation" in source and "sha256" not in source and "line" not in source)
    people = card.get("people",[])
    require(isinstance(people,list) and all(isinstance(p,str) for p in people)
            and len(people)==len(set(people)))
    statements = card["statements"]
    checks = card.get("checks",[])
    require(isinstance(statements,list) and isinstance(checks,list) and (statements or checks))
    for row in statements:
        fields(row,{"kind","value","status","source"},
               {"year","start","end","faith","event","related","note","language","as_written","authority",
                "series","edition","reason","datum","precision_m"},
               {"year","start","end","precision_m"})
        require(row["kind"] in KINDS and row["status"] in STATUS and row["source"] in sources)
        if row["kind"]=="coordinates":
            require(row.get("datum")=="WGS84" and re.fullmatch(
                    r"-?[0-9]{1,2}(?:[.][0-9]+)?, ?-?[0-9]{1,3}(?:[.][0-9]+)?",row["value"]))
            lat,lon = map(float,row["value"].split(","))
            require(abs(lat)<=90 and abs(lon)<=180)
            number(row.get("precision_m"),10**8)
        else:
            require("datum" not in row and "precision_m" not in row)
        if "series" in row or "edition" in row:
            require(row["kind"]=="book" and "series" in row and "edition" in row)
        require(not ("year" in row and ("start" in row or "end" in row)))
        for key in ("year","start","end"):
            if key in row:
                number(row[key])
        require(row.get("start",1)<=row.get("end",9999))
        if "related" in row:
            require(IDENTIFIER.fullmatch(row["related"]) and row["related"]!=card["id"])
    for row in checks:
        fields(row,{"series","edition","year","event","faith","first","last","result","source"},
               {"person","question","note"},{"year","first","last"})
        number(row["year"])
        number(row["first"],10**9)
        number(row["last"],10**9)
        require(row["last"]>=row["first"] and row["source"] in sources and
                row["result"] in {"read","found","negative","inaccessible","unknown","index_only","unclear"})
        if row["result"] in {"negative","found"}:
            require("person" in row)
    return card


def parse(raw,r):
    require(len(raw)<=LIMIT)
    return validate(json.loads(raw.decode("utf-8-sig"),object_pairs_hook=r.unique_object),r.UNSAFE_CARD)


def render(card):
    title = re.sub(r"[<>*_`\\\[\]#]"," ",card["label"])
    text = "# "+title+"\n\n"+OPEN+"\n"+json.dumps(card,ensure_ascii=False,indent=2,sort_keys=True)+"\n```\n"
    data = text.encode("utf-8")
    require(len(data)<=LIMIT)
    return data


def decode_card(path,raw,r):
    matched = CARD.fullmatch(path)
    require(matched and len(raw)<=LIMIT)
    text = raw.decode("utf-8-sig").replace("\r\n","\n")
    lines = text.split("\n")
    require(lines.count(OPEN)==1)
    first = lines.index(OPEN)+1
    end = lines.index("```",first)
    card = parse("\n".join(lines[first:end]).encode(),r)
    require(card["id"]==matched[1])
    return card


def cards(db,r,scan=None):
    result,invalid = {},0
    rows = list(db.execute(
            "select v.path,v.id,v.digest from current c join versions v using(id) "
            "where v.kind='markdown' and v.path glob 'sources/place-*.md' order by v.path"))
    if not rows:
        return result,invalid
    if scan is None:
        scan = dict(files=set(),issues={},directories={})
        r.boundary["workspace"](r.ROOT,scan)
    require(not scan["issues"])
    roots = r.case_format["other_roots"](scan["files"])
    for path,vid,digest in rows:
        if not roots.isdisjoint(Path(path).parents):
            continue
        body, = db.execute("select body from versions where id=?",(vid,)).fetchone()
        if OPEN.encode() not in body:
            continue  # Ordinary notes have no machine contract.
        try:
            card = decode_card(path,body,r)
            result[card["id"]] = dict(card=card,version=vid,sha256=digest)
        except (ValueError,TypeError,KeyError,RecursionError):
            invalid += 1
    return result,invalid


def question(data,r):
    require(isinstance(data,dict) and data.keys()<=QUESTIONS)
    validate_strings(data,r.UNSAFE_CARD)
    for k,v in data.items():
        if k not in ("year","pages"):
            require(isinstance(v,str))
    if "year" in data:
        number(data["year"])
    if "id" in data:
        require(IDENTIFIER.fullmatch(data["id"]))
    if "kind" in data:
        require(data["kind"] in KINDS)
    if "pages" in data:
        require({"year","faith","event","series","edition"}<=data.keys())
        pages = data["pages"]
        require(isinstance(pages,list) and len(pages)==2)
        for n in pages:
            number(n,10**9)
        require(pages[0]<=pages[1])
    return data


def related(card,person,places):
    if person in card.get("people",()) or any(c.get("person")==person for c in card.get("checks",())):
        return True
    return bool(places.intersection(names(card)))


def names(card):
    words = {fold(card["label"])}
    for row in card["statements"]:
        if row["kind"] in ("name","rename") and row["status"]!="rejected":
            words.add(fold(row["value"]))
            if "as_written" in row:
                words.add(fold(row["as_written"]))
    return words


def person_index(people,artifacts,split):
    result = defaultdict(set)
    for row in people:
        pid = row["person_id"].strip()
        result[pid].update(fold(v) for v in re.split("[;|]",row.get("places","")) if v.strip())
    for row in artifacts:
        for pid in split(row,"person_ids"):
            if pid in result and row.get("place_as_written","").strip():
                result[pid].add(fold(row["place_as_written"]))
    return dict(result)


def person_hint(db,r,reg,person):
    found,invalid = cards(db,r)
    if found or invalid:
        people = person_index((row for *_,row in reg.get("people",())),
                              (row for *_,row in reg.get("artifacts",())),r.review["split_ids"])
        matches = sum(related(x["card"],person,people.get(person,set())) for x in found.values())
        return dict(matches=matches,invalid=invalid,source_check_required=True,
                    argv=["project","places","--person","PERSON_ID","--json"])


def remaining(pages,ranges):
    first,last = pages
    gaps = []
    for left,right in sorted(ranges):
        if left>last:
            break
        if left>first:
            gaps.append([first,left-1])
        first = max(first,right+1)
    if first<=last:
        gaps.append([first,last])
    return gaps


def time_match(row,year):
    if "year" in row:
        return year is None or year==row["year"]
    return year is None or row.get("start",1)<=year<=row.get("end",9999)


def interval_known(row):
    return "year" in row or ("start" in row and "end" in row)


def lifestage(row):
    return (row.get("start",row.get("year",1)),row.get("end",row.get("year",9999)))


def conflicts(rows):
    by_key = defaultdict(list)
    result = set()
    for row in rows:
        kind = row["kind"]
        if not row["current"] or kind not in {"civil","district","province","volost","parish","registry"}:
            continue
        scope = kind,row.get("event"),row.get("faith"),row.get("authority")
        first,last = lifestage(row)
        value = row["value"]
        by_key[scope].append((first,last,value))
    for scope,entries in by_key.items():
        end = 0
        previous = None
        for first,last,value in sorted(entries):
            if first<=end and value!=previous:
                result.add(scope[0])
                break
            if last>end:
                end,previous = last,value
    return sorted(result)


def covered(checks,query):
    shared,own = [],[]
    for row in checks:
        if not row["usable"]:
            continue
        pair = (row["first"],row["last"])
        if not row.get("person"):
            shared.append(pair)
        elif row["person"]==query.get("person"):
            own.append(pair)
    # Work on a book can locate the relevant pages for any branch.
    # A previous search for a different person cannot close this question.
    gaps = remaining(query["pages"],own if "person" in query else shared)
    return dict(shared_remaining=remaining(query["pages"],shared),remaining=gaps,
                personal_range_complete=bool("person" in query and not gaps),
                shared_ranges=len(shared),personal_ranges=len(own),absence_established=False)


def lead_only(source):
    return source.get("role") in LEADS or source.get("register_lead_only",False)


def usable(source):
    return source["state"]=="verified" and not lead_only(source)


def origins(sources):
    """Same bytes must not add another origin even under a different label."""
    roots = {}
    def find(group):
        while group in roots:
            roots[group] = roots.get(roots[group],roots[group])
            group = roots[group]
        return group
    seen = {}
    for src in sources:
        if not usable(src):
            continue
        prior = seen.setdefault(src["sha256"],src["group"])
        first,second = find(prior),find(src["group"])
        if first!=second:
            roots[second] = first
    return len({find(group) for group in seen.values()})


def answer(found,invalid,query,people,resolve,offset,limit,brief,restricted):
    results = []
    person = query.get("person")
    if person:
        require(person in people)
    for entry in found.values():
        card = entry["card"]
        if (query.get("id",card["id"])!=card["id"] or
                "name" in query and fold(query["name"]) not in names(card) or
                "area" in query and fold(query["area"])!=fold(card.get("area","")) or
                person and not related(card,person,people[person])):
            continue
        results.append(entry)
    start = offset
    page = results[start:start+limit]
    report = dict(total=len(results),ambiguous=len(results)>1,places=[],invalid=invalid,
                  next_offset=start+limit if start+limit<len(results) else None,
                  ready=bool(results) and not invalid and len(results)==1 and len(page)==1)
    def fits(row,keys):
        return all(k not in row or k not in query or row[k]==query[k] for k in keys)
    for entry in page:
        card = entry["card"]
        sources = {key:dict(src,state=resolve(src)) for key,src in card["sources"].items()}
        for src in sources.values():
            if restricted(src):
                src["register_lead_only"] = True
        statements = []
        checks = []
        for row in card["statements"]:
            if not time_match(row,query.get("year")) or not fits(row,("event","faith","series","edition")):
                continue
            incomplete = (row["kind"] in {"parish","registry","book"} and
                          any(k in query and k not in row for k in ("faith","event")
                              if k!="faith" or row["kind"]!="registry"))
            if row["kind"]=="book" and not ("series" in row and "edition" in row):
                incomplete = True
            missing = "related" in row and row["related"] not in found
            current = (row["status"]=="documented" and usable(sources[row["source"]])
                       and interval_known(row) and not incomplete and not missing)
            statements.append(dict(row,current=current,incomplete_scope=incomplete,unresolved_link=missing))
        for check in card.get("checks",[]):
            if not fits(check,("series","edition","year","faith","event","person")):
                continue
            if "person" in check and not person:
                continue
            counts = (check["result"] in {"read","found","negative"} and
                      usable(sources[check["source"]]) and
                      ("person" not in check or check["person"] in people) and
                      check.get("question")==query.get("question"))
            checks.append(dict(check,usable=counts))
        supported = None
        if "name" in query and "year" in query:
            supported = any(x["kind"] in ("name","rename") and x["current"] and
                            fold(query["name"]) in {fold(x["value"]),fold(x.get("as_written",""))}
                            for x in statements)
        if "kind" in query:
            statements = [s for s in statements if s["kind"]==query["kind"]]
        present = {row["source"] for row in statements+checks}
        selected = {k:v for k,v in sources.items() if k in present}
        problems = sum(x["state"]!="verified" for x in selected.values())
        disputed = conflicts(statements)
        missing = sum(s["unresolved_link"] for s in statements)
        if (problems or disputed or missing or supported is False or
                not (any(x["current"] for x in statements) or
                     "kind" not in query and any(x["usable"] for x in checks)) or
                any(x["status"] in ("unclear","disputed") or x["incomplete_scope"] for x in statements)):
            report["ready"] = False
        obj = dict(version=entry["version"],sha256=entry["sha256"],
                   unresolved_links=missing,
                   parish_supported="parish" not in disputed and any(
                       x["kind"]=="parish" and x["current"] for x in statements),
                   book_located=any(x["kind"]=="book" and x["current"] for x in statements),
                   name_supported=supported,origin_groups=origins(selected.values()),
                   lead_only_sources=sum(lead_only(s) for s in selected.values()),
                   declared_groups=len({s["group"] for s in selected.values()}),
                   source_gaps=problems,conflicts=disputed,statement_count=len(statements),
                   time_supported=sum(x["current"] for x in statements),check_count=len(checks),
                   needs_reading=sum(x["status"]=="unclear" for x in statements)
                      +sum(x["result"]=="unclear" for x in checks))
        if "pages" in query:
            obj["coverage"] = covered(checks,query)
            if obj["coverage"]["remaining"]:
                report["ready"] = False
        elif "kind" not in query:
            if ("series" in query or "edition" in query) and not obj["book_located"]:
                report["ready"] = False
            if "faith" in query and not (obj["parish_supported"] or obj["book_located"]):
                report["ready"] = False
            if "event" in query and not any(s["current"] and s.get("event")==query["event"] for s in statements):
                report["ready"] = False
        if not brief:
            obj.update({k:card[k] for k in ("id","label","area","type","landmarks","question") if k in card})
            obj.update(sources=selected,statements=statements,checks=checks)
        report["places"].append(obj)
    return report
