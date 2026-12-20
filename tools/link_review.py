"""Read-only, explainable document and GEDCOM suggestions for one verified case."""
from collections import defaultdict
import io
import re
import unicodedata


def words(value):
    text = unicodedata.normalize("NFC",value).casefold().replace("ё","е")
    return set(re.findall(r"[^\W_]{3,64}",text))


def review(r,app,catalog,files,rows,resolved,offset,limit,artifact,cursor):
    texts,people,stats = app.load("link_sources",r.ROOT).sources(r,app,catalog)
    labels = {p["person_id"].strip():words(p["preferred_label"]) for _,p in
              r.boundary["register_records"]("people",files["person-register.csv"])}
    terms = defaultdict(set)
    names = defaultdict(set)
    citations = defaultdict(set)
    # Bound postings independently from input bytes. A file can contain millions of tiny lines.
    budget = 300000
    for i,person in enumerate(people):
        a,b = words(person["name"]),words(person["citations"])
        budget -= len(a)+len(b)
        if budget<0:
            stats["limits_reached"] = True
            break
        for token in a:
            names[token].add(i)
        for token in b:
            citations[token].add(i)
    chunks = {}
    remaining = 50000
    budget = 300000
    for key,text in texts.items():
        chunks[key] = []
        for n,line in enumerate(io.StringIO(text,newline=None),1):
            for i in range(0,len(line),280):
                if not remaining or budget<=0:
                    break
                remaining -= 1
                tokens = words(line[i:i+320])
                if not tokens:
                    continue
                budget -= len(tokens)
                chunks[key].append((n,tokens))
                for token in tokens:
                    terms[token].add(key)
            if not remaining or budget<=0:
                break
        if not remaining or budget<=0:
            stats["limits_reached"] = True
            break
    stats["indexed_windows"] = 50000-remaining
    hashes = catalog["documents"]
    totals = dict(queued=0,with_documents=0,with_people=0,with_citations=0,
                  conflicts=0,manual_scan_review=0,without_candidates=0)
    results = []
    def best(table,query):
        hits = defaultdict(set)
        for term in sorted(query):
            for key in table.get(term,()):
                hits[key].add(term)
        return hits
    for line,row,state in rows:
        aid = row["artifact_id"].strip()
        if artifact and aid!=artifact:
            continue
        if not artifact and aid not in resolved and state in ("exact","relocated","by_hash"):
            continue
        index = totals["queued"]
        totals["queued"] += 1
        subjects = r.review["split_ids"](row,"person_ids")
        person_sets = [labels[pid] for pid in subjects if pid in labels]
        person_sets = [{x for x in group if x.isalpha()} for group in person_sets]
        person_sets = [x for x in person_sets if len(x)>=2]
        tokens = set().union(*person_sets)
        source = words(row.get("source_title","")+" "+row.get("archival_reference",""))
        source = {x for x in source if len(x)>=4 and not x.isdecimal()} - tokens
        source = set(sorted(source,key=lambda x:(len(terms.get(x,())),x))[:64])
        years = set(re.findall(r"(?<!\d)[12]\d{3}(?!\d)",row.get("record_date","")))
        cited = best(citations,source)
        people_hits = best(names,tokens)
        trees = []
        for i in people_hits.keys() | cited.keys():
            person = people[i]
            overlap = max((len(group & people_hits[i]) for group in person_sets),default=0)
            ref = len(cited[i])
            date = bool(years.intersection(person["years"]))
            if (overlap<2 or not (date or ref>=2)) and ref<3:
                continue
            trees.append((overlap*3+min(ref,6)+date,i,dict(tree=person["tree"],person=person["person"],
                name_words=overlap,citation_words=ref,event_year=date,identity_verified=False)))
        trees.sort(key=lambda x:(-x[0],x[1]))
        docs = []
        for key,hit in best(terms,source|tokens|years).items():
            overlap = max((len(group & hit) for group in person_sets),default=0)
            unique = {x for x in hit & source if len(terms[x])<=max(2,len(texts)//4)}
            date = bool(hit & years)
            if len(unique)<2 and overlap<2 and not (unique and date):
                continue
            def window(item):
                line,local = item
                same_name = max((len(group & local) for group in person_sets),default=0)
                rare = len(unique & local)
                year = bool(years & local)
                return (3*same_name+2*min(rare,8)+year,-line,same_name,rare,year)
            eligible = (x for x in map(window,chunks[key]) if x[3]>=2 or (x[2]>=2 and (x[3] or x[4])))
            winner = max(eligible,default=None)
            if winner is None:
                continue
            score,neg,overlap,distinctive,date = winner
            digest = row.get("sha256","").strip().lower()
            match = hashes[key]==digest if digest else None
            reason = dict(file=key,sha256=hashes[key],name_words=overlap,distinctive_source_words=distinctive,extracted_line=-neg,
                          record_year=date,digest_matches=match,original_verified=False)
            docs.append((score,key,reason))
        docs.sort(key=lambda x:(-x[0],x[1]))
        totals["with_documents"] += bool(docs)
        totals["with_people"] += bool(trees)
        totals["with_citations"] += any(t[2]["citation_words"]>=3 for t in trees)
        totals["without_candidates"] += not (docs or trees)
        conflict = state in ("conflict","invalid_digest")
        totals["conflicts"] += conflict
        manual = aid in resolved
        totals["manual_scan_review"] += manual
        if not offset<=index<offset+limit:
            continue
        r.events["text"](aid,r.UNSAFE_CARD)
        more = cursor+3 if max(len(docs),len(trees))>cursor+3 else None
        step = ("human_scan_review" if manual else "check_digest_and_original" if conflict else
                "compare_original_and_citation" if docs else "review_tree_sources" if trees else
                "review_locator_and_missing_materials")
        results.append(dict(artifact_id=aid,line=line,state=state,next_action=step,
             documents=[d[2] for d in docs[cursor:cursor+3]],people=[t[2] for t in trees[cursor:cursor+3]],
             document_candidates=len(docs),person_candidates=len(trees),
             incomplete=more is not None,next_candidate_offset=more,human_review_required=True))
    if artifact and not totals["queued"]:
        raise ValueError("unknown artifact")
    return dict(inventory=stats,summary=totals,items=results,
                next_offset=offset+limit if limit and offset+limit<totals["queued"] else None,
                suggestions_only=True,links_modified=False)
