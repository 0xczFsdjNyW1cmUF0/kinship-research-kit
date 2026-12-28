"""Read-only review of evidence within one isolated register set."""
from collections import Counter
import csv
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import runpy
from types import SimpleNamespace
import unicodedata


def _module(name):
    return runpy.run_path(str(Path(__file__).with_name(name+".py")))


_BOUNDARY = _module("boundary")
_CASE = _module("case_format")
_GROUPS = _module("register_groups")
_LOG = "search-log.csv"
_DATE = re.compile(r"(?<!\d)[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
                   r"(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-][0-9]{2}:?[0-5][0-9])(?![\d:+-])")
_SESSION = re.compile(r"(?<![\w-])(?:[RР][0-9]+-[0-9]+|S-?[0-9]+|session[-_][a-z0-9_-]+)(?![\w-])",re.I)
_DIGEST = re.compile(r"(?:sha256[:= ]+)?([0-9a-f]{64})[ \t]+\*?(.+)",re.I)
_METRICS = re.compile(r"(?:HTTP\s+)?([0-9]{3})\s+[0-9]{1,10}\.[0-9]{1,10}\s+([0-9]{1,18})",re.I)
_NEGATIVE = re.compile(r"negative|(?:no|0) (?:search )?(?:hits|matches|results|records)(?: found)?|nothing found|"
                       r"не найден[оы]?|ничего не найдено|(?:нет|0) (?:совпадений|результатов)|"
                       r"(?:совпадений|результатов) нет|отрицательный результат",re.I)
_DNS = re.compile(r"\b(?:NXDOMAIN|ENOTFOUND|EAI_AGAIN)\b|could not resolve|не удалось разрешить|"
                  r"\bDNS\b(?: resolution| lookup)?(?:$|[ :_-]+(?:fail|error|issue|unavailable|timeout|ошиб|сбой))|"
                  r"(?:ошибка|сбой|отказ) DNS\b",re.I)
_REQUEST = re.compile(r"(GET|POST|HEAD|PUT|PATCH|DELETE|OPTIONS)\s+(https?://\S+)",re.I)
_HTTP = re.compile(r"\bHTTP(?:/[0-9.]+)?[ :=]+([0-9]{3})\b",re.I)
_FAILURE_CODE = re.compile(r"(?<!\w)([45]\d\d|000)(?=$|\s*(?:forbidden|not found|unauthorized|too many requests|"
                           r"service unavailable|bad gateway|error|ошибк\w*|доступ\w*|огранич\w*)\b)",re.I)
_BLOCK = re.compile(r"\b(?:CAPTCHA|reCAPTCHA|challenge|rate.?limit\w*|too many requests|forbidden|"
                    r"access denied|connection (?:error|failed|reset|refused)|ка[пт]ч\w*|"
                    r"(?:отказ|ограничение|запрет) доступа|доступ (?:ограничен|запрещ[её]н)|"
                    r"(?:ошибка|обрыв|сбой) (?:сети|соединения|загрузки)|нет соединения)\b",re.I)


def _signature(event,resource,query,*scope):
    """A repeated query is a review lead. Even identical metadata cannot establish coverage."""
    def normalized(value):
        return " ".join(unicodedata.normalize("NFC",value).split())

    def pin(fields):
        return sha256(json.dumps(fields,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

    resource,query = normalized(resource),normalized(query)
    if resource and query:
        # Fold the host only. Paths and URL parameters can be case-sensitive.
        resource = re.sub(r"^(?:https?://)?[^/?#\s]+",lambda m:m[0].casefold(),resource,flags=re.I)
        key = [resource,query.casefold()]
        event.update(query_sha256=pin(key),scope_sha256=pin([*key,*(normalized(x) for x in scope)]))


def _outcome(text):
    if _DNS.search(text):
        return dict(kind="technical_failure",reason="dns")
    if re.search(r"\b(?:timed? out|timeout|таймаут)\b",text,re.I):
        return dict(kind="technical_failure",reason="timeout")
    metrics = _METRICS.fullmatch(text)
    codes=_HTTP.findall(text)
    failure=next((v for v in codes if v=="000" or v[0] in "45"),None)
    if not failure and (match:=_FAILURE_CODE.search(text)):
        failure=match[1]
    if failure and not metrics:
        return dict(kind="technical_failure",reason="http_"+failure,http_status=failure)
    if _BLOCK.search(text):
        return dict(kind="technical_failure",reason="transport_or_access")
    http = metrics or _HTTP.search(text)
    if http:
        code = http[1]
        event = dict(kind="http_response",http_status=code)
        if metrics:
            event["bytes"] = int(metrics[2])
        if code=="000" or code[0] in "45":
            event.update(kind="technical_failure",reason="http_"+code)
        elif len(set(codes))>1 or code[0]!="2":
            event.update(kind="indeterminate",reason="check_response")
        return event
    if _NEGATIVE.fullmatch(text.strip(" .")):
        return dict(kind="negative")
    return {}


def _fragment(line, text, activity=None):
    """Classify fields by position. Query text is never a transport or outcome signal."""
    text = text.strip()
    clocks = list(_DATE.finditer(text))
    try:
        row = next(csv.reader([text],strict=True))
    except (csv.Error,StopIteration):
        return None
    summary = (len(clocks)==2 and clocks[0].start()==0 and
               re.fullmatch(r"\s+(?:UTC\s+)?\(?",text[clocks[0].end():clocks[1].start()]))
    dated = bool(row and _DATE.fullmatch(row[0].strip()))
    if summary or dated:
        try:
            when = datetime.fromisoformat(clocks[0][0])
            local = datetime.fromisoformat(clocks[1][0]) if summary else when
            utc = when.astimezone(timezone.utc)
        except (ValueError,OverflowError):
            return None
        consistent = not summary or (when==local and (not when.utcoffset() or not local.utcoffset()))
        if summary and not local.utcoffset():
            local = when
        # A localized closing summary can use Cyrillic er for a Latin R marker.
        # Only the closing timestamp pair permits this alias. Never fold case IDs.
        codes = set(_SESSION.findall(text if summary else row[1] if len(row)>1 else ""))
        if len(codes)>1:
            return None
        code = next(iter(codes),None)
        if code and summary and code.startswith("Р"):
            code="R"+code[1:]
        event = dict(kind="summary" if summary else activity or "entry")
        mixed = False
        if dated and not summary and not activity:
            if len(row)==4 and code:
                # The ID-prefixed layout describes an action, not a result count.
                event = _outcome(row[3].strip()) or _outcome(row[2].strip())
                if event.get("kind")!="technical_failure":
                    event = dict(kind="action_note")
            elif len(row) in (4,5) and not code:
                request = _REQUEST.fullmatch(row[2].strip())
                if request:
                    event = dict(kind="http_request")
                    _signature(event,request[2],row[3],request[1],*row[4:])
                elif len(row)==4 or "." in row[1] or _outcome(row[3].strip()):
                    event = _outcome(row[3].strip()) or dict(kind="query")
                    if len(row)==5:
                        note = _outcome(row[4].strip())
                        if note.get("kind")=="technical_failure" or (
                                note.get("kind")=="indeterminate" and event.get("kind")!="technical_failure"):
                            event = note
                    event["query"] = True
                    _signature(event,row[1],row[2],*row[4:])
                mixed = len(row)==5 and event["kind"]!="entry"
        return dict(line=line,event=event,when=local,utc=utc,consistent=consistent,session=code,mixed=mixed)
    if match:=_DIGEST.fullmatch(text):
        path = match[2]
        if (len(path)>1024 or not path.isprintable() or re.search(r"[:\\?#]",path)
                or any(part in ("",".","..") for part in path.split("/"))):
            path = None
        expected = dict(line=line,sha256=match[1].lower(),path=path,verified=False)
        return dict(line=line,event=dict(kind="response_digest"),expected=expected)
    if len(row)!=1:
        return None
    event = _outcome(text)
    if event and event["kind"]!="negative":
        return dict(line=line,event=event)
    return None


def _fragments(raw):
    # Reuse the migration parser's actual record boundaries, including multiline CSV.
    converted = _GROUPS["convert_search"](SimpleNamespace(boundary=_BOUNDARY),raw)
    if not converted:
        return
    report,body,left = converted
    fragments = {}
    if {"action","download"} & report["formats"].keys():
        for row in csv.DictReader(io.StringIO(body.decode(),newline=""),strict=True):
            kind = row["legacy_format"]
            if kind in ("action","download"):
                line = int(row["legacy_line"])
                event = _fragment(line,row["timestamp"]+","+row["action_id"],kind)
                if event:
                    if kind=="action":
                        _signature(event["event"],row["url"],row["query"],row["lang"],row["method"],row["action"])
                    embedded = sum(len(re.findall(r"\r\n?|\n",row[k])) for k in _GROUPS[kind.upper()])
                    fragments[line] = dict(event,first=line-embedded)
    for item in left.splitlines():
        obj = json.loads(item)
        line = obj["line"]
        event = _fragment(line,obj["raw"])
        if event:
            fragments[line] = dict(event,first=line+1-len(obj["raw"].encode().splitlines()))
    for line in sorted(fragments):
        yield fragments[line]


def _anchored(block):
    """Unidentified activity at the same clock reading can belong to distinct sessions."""
    if any(p.get("mixed") for p in block):
        # A five-column continuation is provisional until the same action ID closes it.
        opening,closing = block[0],block[-1]
        joined = (opening["event"]["kind"] in ("entry","action") and opening.get("session")
                  and closing["event"]["kind"]=="summary" and opening["session"]==closing.get("session"))
    else:
        joined = any(p.get("session") for p in block)
    if joined:
        yield block
        return
    start = 0
    for i,part in enumerate(block):
        if i and part.get("when"):
            yield block[start:i]
            start = i
    yield block[start:]


def _blocks(raw):
    block = []
    code = last = None
    for part in _fragments(raw):
        when,session = part.get("when"),part.get("session")
        kind = part["event"]["kind"]
        if block and (block[-1]["line"]+1!=part["first"] or not last or not part.get("consistent",True)
                      or session and code and session!=code or kind in ("entry","action","download")
                      or when and (when<last or when.date()!=last.date() or when.utcoffset()!=last.utcoffset())
                      or when and not code and when!=last and kind!="summary"):
            yield from _anchored(block)
            block = []
            code = last = None
        block.append(part)
        last,code = when or last,session or code
        if kind=="summary":
            yield from _anchored(block)
            block = []
            code = last = None
    if block:
        yield from _anchored(block)


def _sessions(raw):
    if not raw:
        return
    try:
        # A regular register remains the authority for its own structured search rows.
        for _ in _BOUNDARY["register_records"]("log",raw):
            pass
        return
    except ValueError:
        pass
    physical = raw.splitlines(keepends=True)
    pin = sha256(raw).hexdigest()
    for block in _blocks(raw):
        start,end = block[0],block[-1]
        lines = list(range(start["first"],end["line"]+1))
        stamp = start.get("when")
        summary = end["event"]["kind"]=="summary"
        events = [dict(p["event"],line=p["line"]) for p in block]
        report = dict(id="session-%d"%lines[0],lines=lines,input_sha256=pin,
                      sha256=sha256(b"".join(physical[n-1] for n in lines)).hexdigest(),
                      started_at=stamp.isoformat() if stamp and start["event"]["kind"]!="summary" else None,
                      timezone=stamp.isoformat()[-6:] if stamp else None,
                      ended_at=end["when"].isoformat() if summary else None,
                      ended_utc=end["utc"].isoformat().replace("+00:00","Z") if summary else None,
                      time_consistent=all(p.get("consistent",True) for p in block) if stamp else None,
                      events=events,negative_lines=[e["line"] for e in events if e["kind"]=="negative"],
                      technical_failure_lines=[e["line"] for e in events if e["kind"]=="technical_failure"],
                      coverage_inferred=False)
        private = dict(session_id=next((p["session"] for p in block if p.get("session")),None),
                       expected_responses=[p["expected"] for p in block if "expected" in p])
        yield report,private


def _ids(row,field):
    return {s.strip() for s in re.split("[;,]",row.get(field,"")) if s.strip()}


def _disputed(row):
    return bool(_ids(row,"contradicting_artifact_ids")) or row.get("status","").casefold().strip() in {
        "rejected","refuted","disproved","contradicted","disputed","false","опровергнуто","оспаривается"}


def _directions(text, aliases):
    """Match complete assertions only. The order of IDs and the bare role carry no direction."""
    result = set()
    parent = r"(?P<parent>отец|отцом|мать|матерью|родитель|родителем|father|mother|parent)"
    child = r"(?P<child>сын|сыном|дочь|дочерью|реб[её]нок|реб[её]нком|son|daughter|child)"
    roles = {"отец":"father","отцом":"father","мать":"mother","матерью":"mother",
             "сын":"son","сыном":"son","дочь":"daughter","дочерью":"daughter"}
    link = r"(?:\s*[-:—–]\s*|\s+(?:(?:is(?: the)?|является|указана?|записана?)\s+)?)"
    for side,other in (("A","B"),("B","A")):
        x,y = aliases[side],aliases[other]
        for sentence in re.split(r"[;\n]|\.\s+",text.casefold()):
            value = " ".join(sentence.strip(" .").split())
            value,denied = re.subn(r"\b(?:не|not)\s+","",value)
            for pattern in (x+link+parent+r"(?: of)?\s+"+y, y+link+child+r"(?: of)?\s+"+x,
                            parent+r"(?: of)?\s+"+y+link+x, child+r"(?: of)?\s+"+x+link+y,
                            parent+r":?\s+"+x+r",\s*"+child+r":?\s+"+y,
                            child+r":?\s+"+y+r",\s*"+parent+r":?\s+"+x):
                matched=re.fullmatch(pattern,value)
                if matched:
                    result.add((side,bool(denied),tuple(roles.get(v,v) for v in matched.groups())))
                    break
    return result


_NAME = r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?"
_ONE_PARENT = re.compile(
    rf"({_NAME}(?: {_NAME})+) (не )?(?:указан|записан)(а?) (отцом|матерью) {_NAME}(?:[12][0-9]{{3}})?"
    r"(?: в (?:(?:записи|акте)(?: о (?:рождении|крещении|браке|смерти))?(?: (?:№ ?)?[0-9][0-9./-]*)?"
    r"|(?:исходной )?семейной (?:цепочке|истории|записи)|родословной))?")


def _partial_parent(text,names,role):
    """Only the fully named parent is identified. Never stem or assign the other name."""
    match = _ONE_PARENT.fullmatch(" ".join(text.strip(" .…").split()))
    if not match or match[1] not in names:
        return None
    expected = "father" if match[4]=="отцом" else "mother"
    if role not in ("parent",expected) or bool(match[3])!=(expected=="mother"):
        return None
    return names[match[1]],bool(match[2])


def _index(files,kind):
    name = next(k for k,v in _CASE["TABLES"].items() if v==kind)
    if name not in files:
        return {}
    primary = _BOUNDARY["FIELDS"][kind].split()[0]
    rows = {}
    for line,row in _BOUNDARY["register_records"](kind,files[name]):
        key = row[primary].strip()
        if not key or key in rows or re.search(r"[;,\x00-\x1f]",key):
            raise ValueError("ambiguous register identifier")
        rows[key] = (line,row)
    return rows


def _relationships(files):
    if "relationship-register.csv" not in files:
        return
    relations = _index(files,"relations")
    people,claims,sources = (_index(files,k) for k in ("people","claims","artifacts"))
    labels = Counter(v for key,(_,r) in people.items()
                     for v in {key.casefold(),r["preferred_label"].strip().casefold()} if v)
    for rid,(line,row) in relations.items():
        role = row["relationship_type"].strip().casefold()
        sides = {"A":row["person_a_id"].strip(),"B":row["person_b_id"].strip()}
        pair = set(sides.values())
        if (role and role not in _CASE["BARE_ROLE"] and len(pair)==2
                and not re.search(r"[\n\r]",row["relationship_type"])):
            continue
        claim_ids = _ids(row,"claim_ids")
        source_ids = _ids(row,"supporting_artifact_ids")
        reasons,readings,suggestions,basis = set(),set(),set(),[]
        if _disputed(row):
            reasons.add("disputed_relationship")
        if role not in _CASE["BARE_ROLE"] or re.search(r"[\n\r]",row["relationship_type"]):
            reasons.add("unsupported_role")
        if len(pair)!=2 or not pair<=people.keys():
            reasons.add("invalid_endpoints")
        if not claim_ids or not claim_ids<=claims.keys():
            reasons.add("missing_claim")
        if not source_ids or not source_ids<=sources.keys():
            reasons.add("missing_artifact")
        manual=set()
        stated_roles={role}
        if not reasons:
            aliases,full_names = {},{}
            for side,key in sides.items():
                label = people[key][1]["preferred_label"].strip()
                if labels[label.casefold()]==1:
                    full_names[label] = side
                values = {key,label}
                names = [re.escape(v.casefold()) for v in sorted(values) if v and labels[v.casefold()]==1]
                aliases[side] = "(?:"+"|".join(names)+")" if names else "(?!)"

            def read(field,number,value,anchored):
                for parent,denied,words in sorted(_directions(value,aliases)):
                    if denied:
                        reasons.add("negated_role")
                    else:
                        readings.add(parent)
                        stated_roles.update(words)
                    basis.append(dict(field=field,line=number,parent=parent,negated=denied))
                if anchored and (partial:=_partial_parent(value,full_names,role)):
                    parent,denied = partial
                    if denied:
                        reasons.add("negated_role")
                    else:
                        suggestions.add(parent)
                    basis.append(dict(field=field,line=number,parent=parent,negated=denied,
                                      explicit_endpoints=1,needs_explicit_confirmation=True))

            linked = set()
            for cid in sorted(claim_ids):
                at,claim = claims[cid]
                if _disputed(claim):
                    reasons.add("disputed_claim")
                    continue
                if _ids(claim,"subject_person_ids")!=pair or not claim["claim_text"].strip():
                    reasons.add("missing_joint_claim")
                    continue
                joint = source_ids & _ids(claim,"artifact_ids")
                if not joint:
                    reasons.add("missing_joint_artifact")
                    continue
                linked.update(joint)
                anchored = all(_ids(sources[aid][1],"person_ids")==pair for aid in joint)
                for aid in sorted(joint):
                    loc,source = sources[aid]
                    related = _ids(source,"related_claim_ids")
                    subjects = _ids(source,"person_ids")
                    if _disputed(source):
                        reasons.add("disputed_artifact")
                        continue
                    if (_CASE["lead_only"](source) or related and cid not in related
                            or subjects and not pair<=subjects):
                        reasons.add("ineligible_artifact")
                        continue
                    # The appended part of an older preview is an observation,
                    # not a durable relationship assertion. It can span lines.
                    summary=source.get("summary","").partition("Human reading (check uncertainty in krk_review):")[0]
                    read("summary",loc,summary,anchored)
                read("claim_text",at,claim["claim_text"],anchored)
                if (not anchored and joint and all(not _ids(sources[k][1],"person_ids") for k in joint)
                        and (partial:=_partial_parent(claim["claim_text"],full_names,role))):
                    if partial[1]:
                        reasons.add("negated_role")
                    else:
                        manual.add(partial[0])
            if source_ids-linked:
                reasons.add("unlinked_artifact")
        directions = readings | suggestions
        if {"father","mother"}<=stated_roles or {"son","daughter"}<=stated_roles:
            reasons.add("inconsistent_role")
        if len(directions | manual)>1:
            reasons.add("opposite_directions")
        if len(directions)>1:
            reasons.add("opposite_directions")
        elif not directions:
            reasons.add("no_explicit_direction")
        conflict = "inconsistent_role" in reasons or len(directions | manual)>1 or bool(directions and "negated_role" in reasons) or any(
            r.startswith("disputed_") for r in reasons)
        weak = not reasons and not readings and bool(suggestions)
        decision = "conflict" if conflict else "open" if reasons else "suggestion" if weak else "candidate"
        report = dict(id="relationship-%d"%line,relationship_id=rid,line=line,
                      claim_lines=sorted(claims[k][0] for k in claim_ids & claims.keys()),
                      artifact_lines=sorted(sources[k][0] for k in source_ids & sources.keys()),
                      parent=next(iter(readings)) if decision=="candidate" else None,
                      suggested_parent=next(iter(suggestions)) if weak else None,
                      needs_explicit_confirmation=weak,decision=decision,
                      reasons=sorted(reasons) or ["joint_claim_and_source",
                                                  "one_explicit_endpoint" if weak else "explicit_role"],
                      basis=basis,confidence_changed=False,kinship_verified=False)
        if reasons=={"no_explicit_direction"} and len(manual)==1:
            report.update(needs_explicit_confirmation=True,claim_parent_wording=next(iter(manual)),
                          reasons=["unattributed_artifact","check_joint_claim"])
        yield report,dict(people=sides,claim_ids=sorted(claim_ids),artifact_ids=sorted(source_ids))


def analyze_with_responses(files):
    """Return one report and a separate, private map of recorded response pins in a single pass."""
    sessions,responses = [],{}
    for session,private in _sessions(files.get(_LOG)):
        sessions.append(session)
        responses[session["id"]] = private["expected_responses"]
    return (dict(schema=1,sessions=sessions,relationships=[r for r,_ in _relationships(files)],
                 coverage_inferred=False,kinship_verified=False),responses)


def analyze(files):
    """Project line references and decisions. Never open a path supplied by a register."""
    return analyze_with_responses(files)[0]


def detail(files,identifier):
    """Resolve one unambiguous ID inside this group. Recorded hashes are expectations only."""
    matches = [dict(report,**private) for rows in (_sessions(files.get(_LOG)),_relationships(files))
               for report,private in rows if identifier==report["id"] or
               identifier is not None and identifier==report.get("relationship_id")]
    if len(matches)!=1:
        raise ValueError("expected one historical review identifier in the selected group")
    return matches[0]
