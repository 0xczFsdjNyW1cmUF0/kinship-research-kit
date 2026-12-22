"""Case-local person references. A citation or a search target is not an identity decision."""
from collections import Counter, defaultdict
from pathlib import Path
from datetime import date
import io
import re
import unicodedata


def ids(row, field):
    return {s.strip() for s in re.split("[;,]",row.get(field,"")) if s.strip()}


class Context:
    """Index edges once. Never infer that every subject of a claim is named in every source."""

    def __init__(self, reg):
        self.people = {row["person_id"].strip():row for _,_,_,row in reg.get("people",())}
        self.claims = {}
        self.claim_status = {}
        self.links = defaultdict(list)
        self.artifacts = {}
        for path,version,line,row in reg.get("artifacts",()):
            self.artifacts[row["artifact_id"].strip()] = (path,version,line,row)
        for pid,row in self.people.items():
            for aid in ids(row,"source_artifact_ids"):
                self.links[aid].append(("person_source",None,{pid}))
        for _,_,_,row in reg.get("claims",()):
            cid = row["claim_id"].strip()
            pids = ids(row,"subject_person_ids")
            self.claims[cid] = pids
            self.claim_status[cid] = row.get("status","")
            for field,role in (("artifact_ids","claim_support"),("contradicting_artifact_ids","claim_against")):
                for aid in ids(row,field):
                    self.links[aid].append((role,cid,pids))
        for _,_,_,row in reg.get("relations",()):
            pids = {row["person_a_id"].strip(),row["person_b_id"].strip()}
            for field,role in (("supporting_artifact_ids","relation_support"),
                               ("contradicting_artifact_ids","relation_against")):
                for aid in ids(row,field):
                    self.links[aid].append((role,row["relationship_id"].strip(),pids))
        for _,_,_,row in reg.get("log",()):
            pids = ids(row,"target_person_ids")
            for aid in ids(row,"artifact_ids"):
                self.links[aid].append(("search_target",row["search_id"].strip(),pids))

    def edges(self, aid):
        row = self.artifacts[aid][3]
        yield "named_in_register",None,ids(row,"person_ids")
        yield from self.links.get(aid,())
        for cid in sorted(ids(row,"related_claim_ids")):
            yield "related_claim",cid,self.claims.get(cid,set())

    def people_for(self, aid):
        direct,context,targets = set(),set(),set()
        for role,_,pids in self.edges(aid):
            group = (direct if role=="named_in_register" else
                     targets if role=="search_target" else context)
            group.update(pids)
        return direct,context-direct,targets-direct-context

    def describe(self, aid, r):
        direct,context,targets = self.people_for(aid)
        def checked(pids):
            return [r.events["text"](pid,r.UNSAFE_CARD) for pid in sorted(pids)[:128]]
        return dict(registered=checked(direct),related=checked(context),search_targets=checked(targets),
                    incomplete=max(len(direct),len(context),len(targets))>128,identity_verified=False)

    def biography(self, pid, *, offset=0, limit=0):
        result, total = [], 0
        for aid,(path,version,line,row) in self.artifacts.items():
            reasons = {(role,key) for role,key,pids in self.edges(aid) if pid in pids}
            if not reasons or all(role=="search_target" for role,_ in reasons):
                continue
            total += 1
            if not offset < total <= offset+limit:
                continue
            item = {key:row.get(key,"") for key in ("artifact_id","status","source_type","source_title",
                    "names_as_written","record_date","place_as_written","summary","provenance_level",
                    "directness","independence_group","legibility","archival_reference")}
            def describe(role, key):
                result = dict(role=role,id=key)
                if role in {"related_claim","claim_support","claim_against"}:
                    result["claim_status"] = self.claim_status.get(key)
                return result
            item.update(origin=dict(key=path,version=version,line=line),
                        direct_person_link=("named_in_register",None) in reasons,
                        reasons=[describe(role,key) for role,key in sorted(reasons)],
                        local_path_declared=bool(row.get("local_path","").strip()),file_checked=False,
                        identity_verified=False)
            result.append(item)
        return dict(total=total,items=result,next_offset=offset+limit if offset+limit<total else None,
                    kinship_verified=False,untrusted_content=True)


def from_files(r, files):
    def rows(name, kind):
        for line,row in r.boundary["register_records"](kind,files[name]):
            yield name,None,line,row
    reg = {kind:rows(name,kind) for name,kind in r.case_format["TABLES"].items() if name in files}
    return Context(reg)


# These are lookup keys only. Keep the original text, dates and status in the registers.
PLACE_STOP = set("город село деревня хутор волость округ область район край губерния уезд поселок "
                 "посёлок россия ссср империя county district region village city russia".split())
EVENT_WORDS = {
    "BIRT":r"родил[аи]?с[ья]|рожден\w*|рождени\w*|born|birth",
    "CHR":r"крещени\w*|крещен\w*|baptis\w*|christen\w*",
    "DEAT":r"умер(?:ла)?|смерт\w*|скончал\w*|погиб(?:ла)?|death|died",
    "BURI":r"похорон\w*|захорон\w*|погреб\w*|burial|buried",
    "MARR":r"брак\w*|венчан\w*|женил\w*|замуж\w*|marriage|married",
    "DIV":r"развод\w*|divorc\w*",
    "RESI":r"прожива\w*|житель\w*|проживани\w*|residen\w*",
    "CENS":r"перепис\w*|census",
    "OCCU":r"професси\w*|заняти\w*|occupation",
}
MONTHS = dict(zip("jan feb mar apr may jun jul aug sep oct nov dec".split(),range(1,13)))
MONTHS.update(zip("января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(),range(1,13)))


def normalized(text):
    return unicodedata.normalize("NFC",text).casefold().replace("ё","е")


def tokens(text):
    return frozenset(re.findall(r"(?<!\w)[^\W\d_]{2,64}(?!\w)",normalized(text)))


def places(text):
    return {t for t in tokens(text) if len(t)>=3 and t not in PLACE_STOP}


def years(text):
    return set(re.findall(r"(?<!\d)[12]\d{3}(?!\d)",text))


def exact_date(value):
    """No calendar conversion, approximate dates and ranges stay approximate."""
    value = normalized(value).strip()
    iso = re.fullmatch(r"([12]\d{3})-(\d\d)-(\d\d)",value)
    parts = re.fullmatch(r"(\d{1,2})[./ ](\d{1,2}|[a-zа-я]+)[./ ]([12]\d{3})",value)
    try:
        if iso:
            return date(*map(int,iso.groups()))
        if parts:
            month = MONTHS.get(parts[2],parts[2])
            return date(int(parts[3]),int(month),int(parts[1]))
    except ValueError:
        pass
    return None


def events(value):
    text = normalized(value)
    return {tag for tag,pattern in EVENT_WORDS.items() if re.search(r"\b(?:"+pattern+r")\b",text)}


def event_codes(value):
    code = value.strip().upper()
    return {code} if code in EVENT_WORDS else events(value)


def name_groups(text):
    for part in re.split(r"[,;\n|]",text):
        group = tokens(part)
        if 1<=len(group)<=6:
            yield group


def query(context, row):
    """Use one spelling from one mention at a time, never a union of relatives' names."""
    aid = row["artifact_id"].strip()
    direct,related,_ = context.people_for(aid)
    roles = defaultdict(set)
    for role,_,pids in context.edges(aid):
        for pid in pids:
            roles[pid].add(role)
    groups = {}
    remaining = 128
    def put(value,source,pid=""):
        nonlocal remaining
        for group in name_groups(value):
            if not remaining:
                return False
            entry = (source,pid,tuple(sorted(roles[pid])))
            bases = groups.setdefault(group,[])
            if entry not in bases:
                bases.append(entry)
                remaining -= 1
        return True
    complete = put(row.get("names_as_written",""),"artifact_name")
    for pids,source in ((direct,"person_register"),(related,"related_person")):
        for pid in sorted(pids):
            person = context.people.get(pid,{})
            for field in ("preferred_label","names_as_written","normalized_name_variants"):
                if not put(person.get(field,""),source,pid):
                    complete = False
                    break
            if not complete:
                break
    # Preserve separate spans in free text. Treat them as hints, even when unique.
    for item in re.finditer(r"(?<!\w)[А-ЯЁA-Z][а-яёa-z]{1,39}(?:[ \t]+[А-ЯЁA-Z][а-яёa-z]{1,39}){1,3}(?!\w)",
                             row.get("summary","")[:16384]):
        if not put(item[0],"summary_span"):
            complete = False
            break
    value = row.get("record_date","")
    explicit = row.get("event_type","").strip()
    declared = event_codes(explicit)
    hints = events(row.get("source_title","")+" "+row.get("summary",""))
    return dict(names=groups,people=direct,related=related,places=places(row.get("place_as_written","")),
                years=years(value),date=exact_date(value),complete=complete,
                events=declared,event_hints=hints-declared)


def name_match(q, variants, refs=()):
    best = (0,False,False,False)
    reason = ("none","",())
    for label in variants:
        for spelling,origins in q["names"].items():
            overlap = len(label & spelling)
            if overlap<best[0] or not overlap:
                continue
            for source,pid,roles in origins:
                rank = (overlap,label==spelling and len(label)>=2,bool(pid and pid in refs),
                        source in {"person_register","artifact_name","local_mention"})
                if rank>best:
                    best,reason = rank,(source,pid,roles)
    return best,dict(name_basis=reason[0],name_person_id=reason[1] or None,name_roles=list(reason[2]))


def event_match(q, event):
    value = event.get("DATE","")
    tag = event["tag"]
    tag = "CHR" if tag=="BAPM" else tag
    kinds = events(event.get("TYPE","")) if tag=="EVEN" else {tag}
    parsed = exact_date(value)
    exact = bool(q["date"] and q["date"]==parsed)
    differs = bool(q["date"] and parsed and q["date"]!=parsed)
    year = bool(q["years"] & years(value)) and not differs
    place = len(q["places"] & places(event.get("PLAC","")))
    kind = bool(q["events"] & kinds)
    hint = bool(q.get("event_hints",set()) & kinds)
    # The event, place and date need to belong to the same GEDCOM record.
    score = (int(bool(place))+int(year)+int(kind),int(bool(place)),int(exact),int(kind),min(place,4))
    return score,dict(place_words=place,event_year=year,exact_date=exact,date_differs=differs,
                      event_type=kind,event_text_hint=hint,
                      event_tag=event["tag"],event_line=event["line"])


class Matcher:
    def __init__(self, people):
        self.people = people
        self.names = []
        self.postings = defaultdict(set)
        self.refs = defaultdict(set)
        self.partial = False
        remaining = 300000
        for i,person in enumerate(people):
            variants = [tokens(label) for label in person.get("names",[person["name"]])]
            refs = person.get("refs",[])
            remaining -= sum(map(len,variants))+len(refs)
            if remaining<0:
                self.partial = True
                break
            self.names.append(variants)
            for name in variants:
                for word in name:
                    self.postings[word].add(i)
            for ref in refs:
                self.refs[ref].add(i)

    def candidates(self, q):
        possible = set()
        for spelling in q["names"]:
            for word in spelling:
                possible.update(self.postings.get(word,()))
        for pid in q["people"] | q["related"]:
            possible.update(self.refs.get(pid,()))
        result = {}
        for i in sorted(possible):
            person = self.people[i]
            refs = set(person.get("refs",())) & (q["people"] | q["related"])
            (overlap,full,ref,priority),basis = name_match(q,self.names[i],refs)
            default = (0,0,0,0,0),dict(place_words=0,event_year=False,exact_date=False,event_type=False,
                                       date_differs=False,event_text_hint=False,event_tag=None,event_line=None)
            score,ev = max((event_match(q,event) for event in person.get("events",())),
                           default=default,key=lambda pair:pair[0])
            if not score[0]:
                ev = default[1]
            if not (full or (overlap>=2 and (score[0] or ref)) or
                    (overlap==1 and score[0]==3 and ev["exact_date"])):
                if not refs:
                    continue
                overlap,full,ref,priority = 0,False,False,False
                basis = dict(name_basis="none",name_person_id=None,name_roles=[])
                score,ev = default
            rank = (int(overlap>=2),score[0],int(full),int(ref),min(overlap,4),int(priority),*score[1:])
            result[i] = (rank,dict(tree=person["tree"],person=person["person"],
                          basis="biographical_candidate" if overlap else "refn_only",
                          name_words=overlap,full_name_words=bool(full),refn_match=ref,
                          related_refn_ids=sorted(refs)[:64],identity_verified=False,**basis,**ev))
        return result


def observations(row):
    """Keep distinct biographical events on distinct review lines."""
    if "text_hints" in row:
        # A nearby event word cannot identify the subject of that event.
        yield row.get("event_date",""),row.get("place",""),[]
        return
    for field,tag in (("birth","BIRT"),("death","DEAT")):
        if row.get(field) or row.get(field+"_place"):
            yield row.get(field,""),row.get(field+"_place",""),[tag]
    if any(row.get(k) for k in ("place","event_date","event_type")):
        yield row.get("event_date",""),row.get("place",""),sorted(event_codes(row.get("event_type","")))
    elif not any(row.get(k) for k in ("birth","death","birth_place","death_place")):
        yield "","",[]


LITERAL_NAME = re.compile(r"(?<![\w-])[А-ЯЁA-Z][а-яёa-z]{1,39}(?:[ \t]+[А-ЯЁA-Z][а-яёa-z]{1,39}){1,3}(?![\w-])")
DATE = re.compile(r"(?<!\d)(?:[12]\d{3}-\d\d-\d\d|\d{1,2}[./]\d{1,2}[./][12]\d{3}|"
                  r"\d{1,2}\s+(?:"+"|".join(MONTHS)+r")\s+[12]\d{3}|[12]\d{3})(?!\d)",re.I)


def local_terms(context, people):
    """Names and place words support text discovery only, never automatic assignment."""
    names = {tokens(value) for person in people for value in person["names"]}
    labels = set()
    for pid, row in context.people.items():
        for field in ("preferred_label","normalized_name_variants","names_as_written"):
            names.update(name_groups(row.get(field,"")))
        labels.update(places(row.get("places","")))
    for _,_,_,row in context.artifacts.values():
        labels.update(places(row.get("place_as_written","")))
    for person in people:
        for event in person["events"]:
            labels.update(places(event.get("PLAC","")))
    return {n for n in names if 2<=len(n)<=4},{t for t in labels if len(t)>=4}


def text_observations(text, vocabulary, parser, plain, unsafe, counts, withheld):
    """Each result points to a single local passage. Never make a GEDCOM assertion."""
    names, labels = vocabulary
    spans_to_skip = iter(withheld)
    span = next(spans_to_skip,None)
    for n,line in enumerate(io.StringIO(text,newline=None),1):
        while span and n>span[1]:
            span = next(spans_to_skip,None)
        if span and n>=span[0]:
            continue
        if not DATE.search(line):
            continue
        if len(line)>4096:
            counts["long_lines"] += 1
            continue
        if (parser.INSTRUCTION.search(line) or parser.DOUBT.search(line)
                or line.lstrip().startswith((">","<")) or line.startswith("    ")):
            continue
        for part in re.split(r";\s+|(?<=[.!?])\s+(?=[А-ЯЁA-Z])",line):
            if len(part)>640 or not plain.safe_value(part,unsafe):
                continue
            dates = list(DATE.finditer(part))
            if len(dates)!=1:
                continue
            spans = []
            for hit in LITERAL_NAME.finditer(part):
                if tokens(hit[0]) in names:
                    spans.append(hit)
                elif (parser.name(hit[0]) and re.search(r"(?:вич|вна|ична)\b",hit[0],re.I)
                      and events(part)):
                    spans.append(hit)
            if len(spans)!=1:
                continue
            label = spans[0]
            remaining = part[:label.start()]+" "+part[label.end():]
            matched = [m[0] for m in re.finditer(r"(?<!\w)[А-ЯЁA-Z][а-яёa-z]{3,63}(?!\w)",remaining)
                       if normalized(m[0]) in labels]
            kinds = events(remaining)
            if not (matched or kinds):
                continue
            yield dict(line=n,end_line=n,name=label[0],event_date=dates[0][0],place=" ".join(dict.fromkeys(matched)),
                       event_type=" ".join(sorted(kinds)),text_hints=sorted(kinds),review=True)


def intake(r, app, registers, routing, *, legacy_text=False):
    """Derive a disposable, untrusted index of names, places, dates and events."""
    path_type = app.load("onboard_move",r.ROOT)
    plain = app.load("onboard_text",r.ROOT)
    parser = app.load("onboard_people",r.ROOT)
    candidates = routing["copy"]
    trees = {x["path"]:x["sha256"] for x in candidates if x["kind"]=="tree"}
    _,people,stats = app.load("link_sources",r.ROOT).sources(r,app,{"trees":trees,"documents":{}})
    matcher = Matcher(people)
    context = from_files(r,registers) if routing["complete_registers"] else Context({})
    vocabulary = local_terms(context,people)
    counts = Counter(tree_people=len(people),register_people=len(context.people),
                     sources=len(context.artifacts),limited_trees=stats["limited_trees"],
                     skipped_fields=stats["skipped_fields"],invalid_trees=stats["invalid_trees"])
    limited = bool(stats["limits_reached"] or matcher.partial)
    items = []
    remaining = 32 * 1024**2

    def append(item):
        nonlocal remaining, limited
        cost = len(str(item).encode())
        if cost>remaining or len(items)>=50000:
            limited = True
            return False
        remaining -= cost
        items.append(item)
        return True

    def checked(value):
        if not value:
            return ""
        if len(value)>1024 or not plain.safe_value(value,r.UNSAFE_CARD):
            counts["skipped_fields"] += 1
            return ""
        return value

    def match(item, q):
        nonlocal limited
        if not q["complete"]:
            limited = True
        hits = matcher.candidates(q)
        rank = sorted(hits,key=lambda i:(hits[i][0],-i),reverse=True)
        item["candidates"] = [hits[i][1] for i in rank[:8]]
        item["total_candidates"] = len(rank)
        if rank:
            counts["with_tree_candidates"] += 1
        if len(rank)>8:
            counts["truncated_candidates"] += 1

    source = next((x["path"] for x in candidates if x["destination"]=="registers/artifact-register.csv"),None)
    for aid,(_,_,line,row) in context.artifacts.items():
        q = query(context,row)
        scope = context.describe(aid,r)
        counts["linked_directly" if scope["registered"] else "linked_by_context" if scope["related"]
               else "no_person_link"] += 1
        names = [checked(row.get("names_as_written",""))]
        names.extend(checked(context.people[pid]["preferred_label"]) for pid in scope["registered"])
        if scope["incomplete"]:
            limited = True
        item = dict(path=source,line=line,kind="artifact",artifact_id=r.events["text"](aid,r.UNSAFE_CARD),
                    register_people=scope,names=[s for s in names if s],place=checked(row.get("place_as_written","")),
                    date=checked(row.get("record_date","")),events=sorted(q["events"]),
                    event_hints=sorted(q["event_hints"]),review=True)
        match(item,q)
        if not append(item):
            break
    # Analyze only the selected case, never neighboring registers or archived trees.
    seen = set()
    budget = 192 * 1024**2
    coverage = plain.Coverage()
    supported = plain.LEGACY if legacy_text else plain.SUPPORTED
    for row in candidates:
        if row["kind"] not in ("note","document"):
            continue
        key = row["path"]
        if not legacy_text and (len(items)>=50000 or remaining<=0):
            coverage.add(key,"budget",False)
            limited = True
            counts["limited_texts"] += 1
            continue
        original = key if legacy_text else plain.original_path(key)
        if row.get("recovered_text"):
            original = plain.BACKUP.sub("",key)
            if Path(original).suffix.casefold() not in plain.SUPPORTED:
                original += ".txt"
        suffix = original.rsplit(".",1)[-1].lower()
        if "."+suffix not in supported:
            coverage.add(key,"unsupported",False)
            counts["other_formats"] += 1
            continue
        if row["sha256"] in seen:
            coverage.add(key,"duplicate",False)
            counts["duplicate_texts"] += 1
            continue
        if row["bytes"]>budget:
            coverage.add(key,"budget",False)
            limited = True
            counts["limited_texts"] += 1
            continue
        if not legacy_text and row["bytes"]>plain.input_limit("."+suffix,search=True):
            coverage.add(key,"limit",False)
            counts["unparsed_texts"] += 1
            limited = True
            continue
        budget -= row["bytes"]
        raw = path_type.checked_bytes(r,row)
        text,status = plain.extract(original,raw,unsafe=r.UNSAFE_CARD,search=True)
        coverage.add(key,status,bool(text))
        if status not in {"ok","partial"} or not text:
            counts["unparsed_texts"] += 1
            continue
        if status=="partial":
            counts["partial_texts"] += 1
        seen.add(row["sha256"])
        counts["texts_checked"] += 1
        def mentions():
            # A correction can follow several fields. Preserve the entire rejected
            # range so the passage scan cannot resurrect the first line alone.
            withheld = []
            # HTML, mail and office inputs are already extracted plain text.
            # Use their layout only to suppress corrected passages.
            layout = "."+suffix if status=="ok" else ".txt"
            for record in parser.extract(text,layout):
                if record.get("withheld"):
                    start,end = record["line"],record["end_line"]
                    if withheld and start<=withheld[-1][1]+1:
                        withheld[-1] = (withheld[-1][0],max(withheld[-1][1],end))
                    else:
                        withheld.append((start,end))
                if status=="ok" or record.get("withheld"):
                    yield record
            passages = text_observations(text,vocabulary,parser,plain,r.UNSAFE_CARD,counts,withheld)
            yield from parser.contextual(passages,text)
        captured = set()
        for mention in mentions():
            if mention.get("withheld"):
                counts["withheld_contexts"] += 1
                continue
            name = checked(mention["name"])
            if not name:
                continue
            for when,where,kinds in observations(mention):
                hints = mention.get("text_hints",[])
                key_fields = (mention["line"],name,when,where,tuple(kinds or hints))
                if key_fields in captured:
                    continue
                captured.add(key_fields)
                item = dict(path=key,line=mention["line"],end_line=mention.get("end_line",mention["line"]),
                            kind="mention",names=[name],place=checked(where),date=checked(when),
                            events=kinds,event_hints=hints,review=True,uncertain=mention["review"],
                            basis="same_passage" if "text_hints" in mention else "structured_mention",
                            locator="extracted_line" if status=="partial" else "source_line")
                q = dict(names={tokens(name):[("local_mention","",())]},places=places(where),
                         years=years(when),date=exact_date(when),events=set(kinds),
                         event_hints=set(hints),complete=True,people=set(),related=set())
                match(item,q)
                if not append(item):
                    break
                counts["loose_mentions"] += 1
            if len(items)>=50000 or remaining<=0:
                break
        if legacy_text and (len(items)>=50000 or remaining<=0):
            limited = True
            break
    counts.update(with_names=sum(bool(x["names"]) for x in items),
                  with_places=sum(bool(x["place"]) for x in items),with_dates=sum(bool(x["date"]) for x in items),
                  with_events=sum(bool(x["events"]) for x in items),
                  with_event_hints=sum(bool(x.get("event_hints")) for x in items))
    limited |= bool(counts["long_lines"] or counts["skipped_fields"] or counts["truncated_candidates"])
    summary = dict(counts=dict(counts),limited=limited,coverage_complete=False,
                   links_modified=False,kinship_verified=False)
    if not legacy_text:
        summary["text_summary"] = coverage.report()
    return dict(summary=summary,items=items)


def matching(saved, options):
    name = tokens(options.person or "")
    place = tokens(options.place or "")
    if (options.person is not None and not name) or (options.place is not None and not place):
        raise ValueError("use full words for names and places")
    if options.year is not None and not re.fullmatch(r"[12]\d{3}",options.year):
        raise ValueError("use a four-digit year")
    if options.event is not None and options.event not in EVENT_WORDS:
        raise ValueError("use a supported GEDCOM event tag")
    return [entry for entry in saved["items"]
            if (not name or any(name<=group for s in entry["names"] for group in name_groups(s)))
            and (not place or place<=tokens(entry["place"]))
            and (not options.year or options.year in years(entry["date"]))
            and (not options.event or options.event in entry["events"] or options.event in entry.get("event_hints",()))]
