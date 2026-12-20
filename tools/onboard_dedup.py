"""Conservative second pass over one in-memory combined GEDCOM draft."""
from collections import Counter, defaultdict
import re


LINKS = {"FAMS","FAMC"}
PRIVATE = re.compile(r"(?i)\b(private|privacy|unknown|living|nn|redacted|неизвест\w*|скрыт\w*|живой|живая)\b")


def identity(record,union,require_uid=True):
    """Return a strictly comparable profile, plus eligibility for actual collapse."""
    groups = union.branches(record)
    counts = Counter(row[1] for row in record if row[0]==1)
    if (counts["NAME"]!=1 or not int(require_uid)<=counts["_UID"]+counts["UID"]<=1 or
            any(counts[tag]>1 for tag in ("SEX","BIRT","DEAT","BAPM","CHR","BURI","FAMC"))):
        return None
    for d,tag,value,ref in record:
        if (tag in {"RESN","ALIA","ASSO","ADOP"} or tag.startswith(("_PRIV","_LIV","_HID","_CONF"))
                or (tag.startswith("_") and ref) or (tag in LINKS and d!=1)):
            return None
    eligible = False
    life = {}
    for branch in groups:
        _,tag,value,_ = branch[0]
        if tag in {"_UID","UID"} and (len(branch)!=1 or not union.UID.fullmatch((value or "").strip().removeprefix("{").removesuffix("}"))):
            return None
        if tag=="NAME":
            words = (value or "").replace("/"," ").split()
            if (len(words)<2 or PRIVATE.search(value) or not all(any(c.isalpha() for c in w) for w in words)
                    or any(t in {"CONC","CONT"} for _,t,_,_ in branch)):
                return None
        if tag in LINKS and len(branch)!=1:
            return None
        if tag in {"BIRT","DEAT","BAPM","CHR","BURI"}:
            dates = [v for d,t,v,_ in branch if d==2 and t=="DATE"]
            if (len(dates)>1 or sum(d==2 and t=="PLAC" for d,t,_,_ in branch)>1
                    or any(t in {"CONT","CONC"} for _,t,_,_ in branch)):
                return None
            if dates:
                stamp = union.calendar_date(dates[0] or "",strict=True)
                if stamp:
                    day,month,year = stamp.split()
                    life[tag] = (int(year),"JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split().index(month),int(day))
                elif not re.fullmatch("[12][0-9]{3}",dates[0] or ""):
                    return None
                if tag=="BIRT":
                    eligible = bool(stamp)
                if tag=="BIRT" and not stamp:
                    life[tag] = (int(dates[0]),0,1)
                if tag=="DEAT" and not stamp:
                    life[tag] = (int(dates[0]),11,31)
    if "BIRT" in life and "DEAT" in life and life["BIRT"]>life["DEAT"]:
        return None
    scalars = Counter({b:n for b,n in groups.items() if b[0][1] not in LINKS|{"SOUR"}})
    return scalars,eligible


def relatives(key,records,anchors,union,dependencies):
    result = Counter()
    for depth,tag,_,family in records[key]:
        if depth!=1 or tag not in LINKS:
            continue
        rows = records[family]
        if any(t=="RESN" or t.startswith(("_PRIV","_LIV","_HID")) for _,t,_,_ in rows):
            return None
        members = union.members(rows)
        role = next(t for t,x in members if x==key)
        dependencies.update(x for t,x in members if t!="CHIL" and x!=key and x in anchors)
        partners = tuple(sorted((t,anchors.get(x,x)) for t,x in members if t!="CHIL" and x!=key))
        if tag=="FAMC" and not partners:
            return None
        result[tag,role,partners] += 1
    return result


def safe_graph(records,mapping,union):
    """Check the proposed quotient, including marriages among descendants."""
    parents,children = defaultdict(set),defaultdict(set)
    couples = []
    for record in records.values():
        if record[0][1]!="FAM":
            continue
        roles = union.members(record)
        if len({mapping[x] for _,x in roles})!=len(roles):
            return False
        adults = [mapping[x] for t,x in roles if t!="CHIL"]
        if len(adults)==2:
            couples.append(adults)
        for tag,x in roles:
            if tag=="CHIL":
                parents[mapping[x]].update(adults)
                for adult in adults:
                    children[adult].add(mapping[x])

    def reach(start,edges):
        seen = set()
        todo = list(start)
        while todo:
            x = todo.pop()
            if x not in seen:
                seen.add(x)
                todo.extend(edges.get(x,()))
        return seen

    changed = reach((y for x,y in mapping.items() if x!=y),children)
    for a,b in couples:
        if (a in changed or b in changed) and reach([a],parents) & reach([b],parents):
            return False
    # Structural validation also rejects directed ancestry cycles.
    return True


def render(header,records,mapping,union):
    # Reuse the one existing header, never nest a second copy of the draft.
    lines = ["0 HEAD"]
    for key,rows in [(None,header),*records.items()]:
        if key and key!=mapping[key]:
            continue
        for depth,tag,value,_ in union.remap(rows,mapping):
            prefix = f"0 @{key}@ " if depth==0 else f"{depth} "
            lines.append(prefix+tag+(" "+value if value is not None else ""))
    lines.append("0 TRLR")
    return ("\r\n".join(lines)+"\r\n").encode()


def deduplicate(raw,union,validate,allowed=None):
    header,records = union.parse(raw,validate)
    mapping = {key:key for key in records}
    report = dict(schema=1,verified_fact=False,redirects={},mapping=mapping,
                  merged_individuals=0,merged_families=0,rejected=[])
    def reject(keys,reason):
        report["rejected"].append(dict(xrefs=list(keys),reason=reason))

    candidates,anchors = [],{}
    for keys in union.stable_ids(records).values():
        if len(keys)<2:
            continue
        if len(keys)!=2 or keys[0]==keys[1]:
            reject(keys,"ambiguous_uid")
            continue
        a,b = keys
        if allowed is not None and frozenset(keys) not in allowed:
            reject(keys,"incomplete_or_disputed_comparison")
            continue
        profile = identity(records[a],union)
        if not profile or profile!=identity(records[b],union):
            reject(keys,"incompatible_or_restricted_profile")
            continue
        anchors[b] = a
        if profile[1]:
            candidates.append((a,b))
        else:
            reject(keys,"exact_birth_required")

    # A relative with conflicting parents or spouses cannot anchor another
    # match, even if its own scalar fields agree. Propagate through cycles.
    reverse = defaultdict(set)
    failed = set()
    for b,a in anchors.items():
        dependencies = set()
        left = relatives(a,records,anchors,union,dependencies)
        right = relatives(b,records,anchors,union,dependencies)
        if left is None or left!=right:
            failed.add(b)
        for key in dependencies:
            reverse[key].add(b)
    todo = list(failed)
    while todo:
        for b in reverse[todo.pop()]:
            if b not in failed:
                failed.add(b)
                todo.append(b)

    for a,b in candidates:
        if b in failed:
            reject([a,b],"different_or_unknown_family")
            continue
        mapping[b] = a
    redirects = {k:v for k,v in mapping.items() if k!=v}
    if not redirects:
        return raw,report

    # No family is inferred to be a duplicate. Keep all original FAM events,
    # member links and citations. Only identical branches may collapse.
    for b,a in redirects.items():
        extra = union.branches(records[b])-union.branches(records[a])
        merged = records[a].copy()
        for branch in extra.elements():
            union.require(branch[0][1] in LINKS|{"SOUR"},"unexpected branch difference")
            merged.extend(branch)
        records[a] = merged
    try:
        union.require(safe_graph(records,mapping,union),"unsafe family graph")
        out = render(header,records,mapping,union)
        union.parse(out,validate)
    except ValueError:
        for b,a in redirects.items():
            reject([a,b],"unsafe_graph_or_invalid_output")
            mapping[b] = b
        return raw,report
    report.update(redirects=redirects,merged_individuals=len(redirects))
    return out,report


def structural(raw,union,validate,origins):
    """Independently verify a whole names-only graph against one dated tree."""
    header,records = union.parse(raw,validate)
    groups = {frozenset(ids.values()) for ids in origins.values()}
    if len(groups)<2:
        return
    def dated(key):
        return records[key][0][1]=="INDI" and any(
            branch[0][1] in {"BIRT","DEAT"} and any(d==2 and t=="DATE" and
            (union.calendar_date(v or "",strict=True) or re.fullmatch("[12][0-9]{3}",v or ""))
            for d,t,v,_ in branch) for branch in union.branches(records[key]))
    detailed = [group for group in groups if any(map(dated,group))]
    if len(detailed)!=1:
        return
    target = detailed[0]
    def fields(key,tag):
        return [v for d,t,v,_ in records[key] if d==1 and t==tag]

    def name(key):
        values = fields(key,"NAME")
        if len(values)!=1 or not values[0] or PRIVATE.search(values[0]):
            return
        words = values[0].casefold().replace("/"," ").split()
        if len(words)>=2 and all(w.replace("-","").isalpha() for w in words):
            return tuple(words)

    def safe(key):
        return not any(t in {"RESN","ALIA","ASSO","ADOP"} or t.startswith(("_PRIV","_LIV","_HID","_CONF"))
                       or (t in LINKS and d!=1) for d,t,_,_ in records[key])

    def signature(key):
        return tuple(sorted((role,name(x)) for role,x in union.members(records[key])
                            if name(x)))

    by_family = defaultdict(set)
    for key in target:
        kind = records[key][0][1]
        if kind=="FAM":
            sig = signature(key)
            if len(sig)==len(union.members(records[key])):
                by_family[sig].add(key)

    uid_index = union.stable_ids({key:records[key] for key in target})
    unique = {ids[0] for ids in uid_index.values() if len(ids)==1}

    def match(group):
        people = {k for k in group if records[k][0][1]=="INDI"}
        families = {k for k in group if records[k][0][1]=="FAM"}
        if not families or len(people)<2:
            return
        pairs = {}
        supported = set()
        for key in sorted(families):
            members = union.members(records[key])
            sig = signature(key)
            if (len(members)<2 or not any(role!="CHIL" for role,_ in members)
                    or len(sig)!=len(members) or len(by_family[sig])!=1):
                return
            family, = by_family[sig]
            pairs[key] = family
            indexed = defaultdict(list)
            for role,x in union.members(records[family]):
                indexed[role,name(x)].append(x)
            for role,x in members:
                options = indexed[role,name(x)]
                if len(options)==1:
                    if pairs.setdefault(x,options[0])!=options[0]:
                        return
                supported.add(x)
        if supported!=people or not people<=pairs.keys() or len(set(pairs.values()))!=len(pairs):
            return
        # A date elsewhere in the input cannot qualify an unrelated branch.
        seen = set()
        todo = [key for key in people if dated(pairs[key])]
        while todo:
            key = todo.pop()
            if key not in seen:
                seen.add(key)
                todo.extend(ref for d,t,_,ref in records[key] if d==1 and t in LINKS|union.ROLES)
        if not people<=seen:
            return
        for key,other in pairs.items():
            if not safe(key) or not safe(other):
                return
            if key in people:
                if not all(identity(records[k],union,require_uid=False) for k in (key,other)):
                    return
                if (fields(other,"UID") or fields(other,"_UID")) and other not in unique:
                    return
                if fields(key,"NAME")!=fields(other,"NAME"):
                    return
            for branch in union.branches(records[key]):
                tag = branch[0][1]
                if tag in {"SOUR","NOTE"}:
                    continue
                if tag in LINKS|union.ROLES:
                    if len(branch)!=1 or branch[0][3] not in pairs:
                        return
                elif tag in {"NAME","SEX"} and key in people:
                    if tag=="NAME" and len(branch)==1:
                        continue
                    if branch not in union.branches(records[other]):
                        return
                else:
                    return
        return pairs

    redirects = {}
    for group in sorted(groups-{target},key=lambda g:sorted(g)):
        pairs = match(group)
        if not pairs:
            return
        redirects.update(pairs)
    mapping = {key:redirects.get(key,key) for key in records}
    for key,other in sorted(redirects.items()):
        branches = union.branches(union.remap(records[key],mapping))
        for branch in (branches-union.branches(records[other])).elements():
            if branch[0][1]=="NAME" and len(branch)==1:
                continue
            if branch[0][1] not in {"SOUR","NOTE"}:
                return
            records[other].extend(branch)
    try:
        out = render(header,records,mapping,union)
        union.parse(out,validate)
    except ValueError:
        return
    count = sum(records[k][0][1]=="INDI" for k in redirects)
    return out,dict(schema=1,verified_fact=False,method="names_and_family_graph",mapping=mapping,
                    redirects=redirects,merged_individuals=count,merged_families=len(redirects)-count,
                    rejected=[])
