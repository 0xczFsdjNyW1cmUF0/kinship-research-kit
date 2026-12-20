"""Reviewable five-register proposals from loose CSVs. Never merge rows."""
from collections import defaultdict
from functools import lru_cache
import heapq
import json
import re

MAX_RESULTS = 64
MAX_PER_KIND = 64
MAX_STEPS = 400000
ORDER = ("artifacts","claims","people","relations","log")


def encode(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":")).encode()


def describe(r,kind,raw):
    primary = r.boundary["FIELDS"][kind].split()[0]
    rows = {}
    refs = defaultdict(set)
    edges = defaultdict(set)
    for _,row in r.boundary["register_records"](kind,raw):
        key = row[primary].strip()
        if not key or key in rows or re.search(r"[;,\x00-\x1f]",key):
            raise ValueError("ambiguous identifier")
        rows[key] = r.sha(encode(row))
        for column,target in r.case_format["LINKS"][kind].items():
            values = [x.strip() for x in re.split("[;,]",row.get(column,"")) if x.strip()]
            if column in {"person_a_id","person_b_id"} and len(values)!=1:
                raise ValueError("ambiguous participant")
            if values:
                refs[target].update(values)
                edges[target].update((key,value) for value in values)
    return dict(kind=kind,rows=rows,refs=refs,edges=edges,
                links=sum(map(len,edges.values())),linked=len({x for es in edges.values() for x,_ in es}))


def compare(left,right):
    """Check both directions. Count each reciprocal ID pair only once."""
    a,b = left["kind"],right["kind"]
    if (not left["refs"].get(b,set())<=right["rows"].keys() or
            not right["refs"].get(a,set())<=left["rows"].keys()):
        return None
    reverse = right["edges"].get(a,())
    reciprocal = sum((y,x) in reverse for x,y in left["edges"].get(b,()))
    # Agreement on a third register is a ranking hint, not proof of provenance.
    common = left["refs"].keys() & right["refs"].keys()
    overlap = sum(len(left["refs"][t] & right["refs"][t]) for t in common)
    return reciprocal,overlap


def discover(r,candidates):
    tables = r.case_format["TABLES"]
    names = {kind:name for name,kind in tables.items() if name in r.case_format["REQUIRED"]}
    schemas = {kind:set(r.boundary["FIELDS"][kind].split()) for kind in tables.values()}
    registers,aliases,ambiguous,invalid = {},{},[],[]
    pools = defaultdict(list)
    unique,descriptions = {},{}
    variants = defaultdict(set)
    for path,raw in sorted(candidates.items()):
        try:
            headers = set(r.case_format["headers"](raw))
            fits = [k for k,fields in schemas.items() if fields<=headers]
            if len(fits)>1:
                ambiguous.append(path)
                continue
            if not fits or fits[0] not in names:
                continue
            kind = fits[0]
            digest = r.sha(raw)
            if digest in unique:
                original = unique[digest]
                aliases[path] = original
                registers[path] = registers[original].copy()
                continue
            info = describe(r,kind,raw)
        except ValueError:
            invalid.append(path)
            continue
        unique[digest] = path
        registers[path] = dict(name=names[kind],sha256=digest,rows=len(info["rows"]))
        for key,value in info["rows"].items():
            variants[kind,key].add(value)
        descriptions[path] = info
        pools[kind].append(path)

    truncated = False
    for kind in ORDER:
        # Keep one representative of an empty schema as a possible missing
        # component, never manufacture a proposal solely from empty templates.
        paths = sorted(pools[kind],key=lambda p:(-registers[p]["rows"],-descriptions[p]["links"],p))
        populated = [p for p in paths if registers[p]["rows"]]
        reduced = populated + paths[len(populated):len(populated)+1]
        if len(reduced)>MAX_PER_KIND:
            truncated = True
        pools[kind] = reduced[:MAX_PER_KIND]

    @lru_cache(maxsize=None)
    def pair(x,y):
        return compare(descriptions[x],descriptions[y])

    best = []
    fullest = None
    steps = checked = accepted = 0

    def visit(chosen,mutual,agreement,populated,linked,links,rows):
        nonlocal steps,checked,accepted,truncated,fullest
        if len(chosen)==len(ORDER):
            checked += 1
            if not rows:
                return
            accepted += 1
            score = (mutual,populated,agreement,linked,links,rows)
            # A large coherent revision must remain available for comparison
            # even if many near-identical, smaller alternatives rank higher.
            size = (populated,rows,score)
            if fullest is None or size>fullest[0]:
                fullest = size,(score,chosen)
            if len(best)<MAX_RESULTS:
                heapq.heappush(best,(score,chosen))
            elif score>best[0][0]:
                heapq.heapreplace(best,(score,chosen))
            return
        for path in pools[ORDER[len(chosen)]]:
            if steps>=MAX_STEPS:
                truncated = True
                return
            steps += 1
            m,n = mutual,agreement
            for other in chosen:
                match = pair(path,other)
                if match is None:
                    break
                m += match[0]
                n += match[1]
            else:
                item = descriptions[path]
                visit(chosen+(path,),m,n,populated+bool(item["rows"]),linked+item["linked"],
                      links+item["links"],rows+len(item["rows"]))

    if all(pools[kind] for kind in ORDER):
        visit((),0,0,0,0,0,0)
    if fullest and fullest[1] not in best:
        heapq.heapreplace(best,fullest[1])
    proposals = []
    for score,chosen in sorted(best,reverse=True):
        paths = {registers[key]["name"]:key for key in chosen}
        binding = {name:[key,registers[key]["sha256"]] for name,key in paths.items()}
        try:
            r.case_format["audit"]({name:candidates[key] for name,key in paths.items()},r.boundary)
        except ValueError:
            truncated = True
            continue
        conflicts = sum(len(variants[kind,key])>1 for kind,path in zip(ORDER,chosen)
                        for key in descriptions[path]["rows"])
        mutual,populated,agreement,linked,links,rows = score
        proposals.append(dict(id=r.sha(encode(binding)),paths=paths,rows=rows,
                              reciprocal_links=mutual,shared_targets=agreement,linked_rows=linked,
                              populated=populated,links=links,conflicting_ids=conflicts))
    return dict(registers=registers,sets=proposals,truncated=truncated or accepted>MAX_RESULTS,
                aliases=aliases,ambiguous=ambiguous,invalid=invalid,combinations_checked=checked)
