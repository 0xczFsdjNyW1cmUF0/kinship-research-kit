"""Private cross-tree leads from verified GEDCOM syntax. No identity decisions."""
from collections import Counter, defaultdict
from datetime import date
import heapq
from itertools import combinations
from pathlib import Path
import re
import unicodedata

MAX_RESULTS = 200
MAX_COMPARISONS = 60000
MAX_ATTEMPTS = 4 * MAX_COMPARISONS
MAX_BUCKET = 128
MAX_POSTINGS = 500000
EVENTS = {"BIRT":"birth","DEAT":"death","CHR":"christening","BAPM":"baptism","BURI":"burial"}
ROLES = ("parent_husb","parent_wife","spouse","child")
MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()


def normal(value):
    return " ".join(unicodedata.normalize("NFC",value).casefold().split())


def calendar(value):
    match = re.fullmatch(r"(\d{1,2}) ([A-Z]{3}) ([12]\d{3})",value.upper())
    try:
        if match:
            return date(int(match[3]),MONTHS.index(match[2])+1,int(match[1]))
        if re.fullmatch(r"[12]\d{3}-\d\d-\d\d",value):
            return date.fromisoformat(value)
    except ValueError:
        pass
    return None


def stable(value):
    # Only canonicalize case and punctuation for UUID/hex forms.
    uid = value.strip()
    if not uid or normal(uid) in {"0","-","?","unknown","null","none"}:
        return None
    if re.fullmatch(r"\{?[0-9a-fA-F]{8}(?:-?[0-9a-fA-F]{4}){3}-?[0-9a-fA-F]{12}\}?|[a-fA-F0-9]{32,64}",uid):
        uid = uid.strip("{}").replace("-","").lower()
        if not uid.strip("0"):
            return None
    return uid


def parse(path,raw,validate):
    people = {}
    families = defaultdict(lambda:defaultdict(set))
    counts = Counter()
    for depth,xref,tag,value in validate.validated_fields(raw):
        if depth==0:
            owner,kind = xref,tag
            if kind=="INDI":
                people[owner] = defaultdict(set)
        elif kind=="FAM" and depth==1 and tag in {"HUSB","WIFE","CHIL"}:
            families[owner][tag].add(value[1:-1])
        elif kind=="INDI":
            row = people[owner]
            if depth==1:
                event = EVENTS.get(tag)
                if tag=="NAME":
                    words = normal(value.replace("/"," ")).split()
                    if len(words)>=2 and all(w.isalpha() or w.replace("-","").isalpha() for w in words):
                        if not set(words).intersection({"nn","unknown","неизвестно","неизвестный","неизвестная"}):
                            row["name"].add(" ".join(words))
                            row["name_order"].add(tuple(sorted(words)))
                elif tag in {"_UID","UID"}:
                    uid = stable(value)
                    if uid:
                        counts[uid] += 1
                        row["_uid"].add(uid)
            elif depth==2 and event:
                if tag=="PLAC" and value and normal(value) not in {"?","unknown","неизвестно","-"}:
                    row[event+"_place"].add(normal(value))
                if tag=="DATE":
                    exact = calendar(value)
                    if exact:
                        row[event+"_date"].add(exact)
                        row[event+"_year"].add(exact.year)
                    elif re.fullmatch(r"[12]\d{3}",value):
                        row[event+"_year"].add(int(value))
    for family in families.values():
        for role in ("HUSB","WIFE"):
            for parent in family[role]:
                for spouse in family["WIFE" if role=="HUSB" else "HUSB"]:
                    people[parent]["spouse"].update(people[spouse].get("name",()))
                for child in family["CHIL"]:
                    people[child]["parent_"+role.lower()].update(people[parent].get("name",()))
                    people[parent]["child"].update(people[child].get("name",()))
    ambiguous = set()
    for row in people.values():
        values = row.pop("_uid",set())
        if len(values)==1 and counts[next(iter(values))]==1:
            row["unique_uid"] = values
        elif values:
            ambiguous.update(values)
            row["ambiguous_uid"] = True
    return {(path,key):row for key,row in people.items()},len(ambiguous)


def signals(left,right,a,b):
    reasons,conflicts = [],[]
    def both(key):
        return a.get(key) and b.get(key)
    def common(key):
        return both(key) and not a[key].isdisjoint(b[key])
    if a.get("ambiguous_uid") or b.get("ambiguous_uid"):
        conflicts.append("ambiguous_uid")
    elif common("unique_uid"):
        reasons.append("unique_uid")
    elif both("unique_uid"):
        conflicts.append("different_uid")
    if common("name"):
        reasons.append("name")
    elif common("name_order"):
        reasons.append("name_order")
    elif both("name"):
        conflicts.append("name")
    for event in EVENTS.values():
        exact,year,place = (event+s for s in ("_date","_year","_place"))
        if both(exact):
            (reasons if common(exact) else conflicts).append(exact)
        elif both(year):
            (reasons if common(year) else conflicts).append(year)
        if both(place):
            (reasons if common(place) else conflicts).append(place)
        if any(len(row.get(key,()))>1 for row in (a,b) for key in (exact,year,place)):
            conflicts.append(event+"_alternatives")
    for key in ROLES:
        if common(key):
            reasons.append(key)
        elif key.startswith("parent_") and both(key):
            conflicts.append(key)
    if left[1]==right[1]:
        reasons.append("same_xref")
    # Local XREF equality never counts as independent corroboration.
    count = len(reasons)-int("same_xref" in reasons)
    status = "disputed" if conflicts else "multiple_signals" if count>=2 else "partial"
    return reasons,conflicts,status


def compare(inputs,validate):
    people = {}
    trees = set()
    ambiguous = 0
    for path,raw in inputs:
        path = str(path)
        if (not path or path in trees or path!=Path(path).as_posix() or Path(path).is_absolute()
                or ".." in Path(path).parts or "\\" in path or ":" in path):
            raise ValueError("invalid or duplicate tree path")
        trees.add(path)
        rows,count = parse(path,raw,validate)
        people.update(rows)
        ambiguous += count

    ordered = sorted(people)
    uids = defaultdict(list)
    for person in ordered:
        for uid in people[person].get("unique_uid",()):
            uids[uid].append(person)
    shared = [rows for rows in uids.values() if len(rows)>1]
    uid_pairs = sum(len(rows)*(len(rows)-1)//2 for rows in shared)
    seen = set()
    best = []
    truncated = False
    attempts = 0

    def offer(left,right):
        nonlocal truncated,attempts
        attempts += 1
        if attempts>MAX_ATTEMPTS:
            truncated = True
            return False
        if left[0]==right[0] or (left,right) in seen:
            return True
        if len(seen)>=MAX_COMPARISONS:
            truncated = True
            return False
        seen.add((left,right))
        reasons,conflicts,status = signals(left,right,people[left],people[right])
        score = ("unique_uid" in reasons,status=="multiple_signals",
                 sum(k!="same_xref" for k in reasons),-len(conflicts))
        entry = (score,left,right,reasons,conflicts,status)
        if len(best)<MAX_RESULTS:
            heapq.heappush(best,entry)
        elif score>best[0][0]:
            heapq.heapreplace(best,entry)
        return True

    for rows in shared:
        if not all(offer(x,y) for x,y in combinations(rows,2)):
            break
    # Index one blocking key at a time. Never enumerate all pairs of trees'
    # populations or a quadratic number of namesakes in a single large file.
    postings = 0
    for key in ("name_order",*(e+"_date" for e in EVENTS.values()),"same_xref"):
        if attempts>=MAX_ATTEMPTS or len(seen)>=MAX_COMPARISONS or postings>=MAX_POSTINGS:
            truncated = True
            break
        buckets = defaultdict(lambda:defaultdict(list))
        for person in ordered:
            values = [person[1]] if key=="same_xref" else sorted(people[person].get(key,()))
            for value in values:
                group = buckets[value][person[0]]
                if len(group)<MAX_BUCKET:
                    group.append(person)
                else:
                    truncated = True
                postings += 1
                if postings>=MAX_POSTINGS:
                    break
            if postings>=MAX_POSTINGS:
                truncated = True
                break
        for group in buckets.values():
            if not all(offer(x,y) for a,b in combinations(group.values(),2) for x in a for y in b):
                break

    def reference(pair):
        return dict(path=pair[0],xref=pair[1])
    candidates = [dict(left=reference(left),right=reference(right),reasons=reasons,
                       conflicts=conflicts,status=status,review=True)
                  for _,left,right,reasons,conflicts,status in sorted(best,reverse=True)]
    return dict(schema=1,trees=len(trees),people=len(people),comparisons=len(seen),
                shared_unique_uids=len(shared),uid_pairs=uid_pairs,ambiguous_uids=ambiguous,
                candidates=candidates,candidate_count=len(seen),truncated=truncated or len(seen)>len(best),
                coverage_complete=False,automatic_merge=False)
