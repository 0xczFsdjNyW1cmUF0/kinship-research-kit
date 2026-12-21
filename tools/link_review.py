"""Read-only, explainable document and GEDCOM suggestions for one verified case."""
from collections import defaultdict
import io
import re
import unicodedata


MAX_POSTINGS = 600000
MAX_QUERY_WORDS = 100000


def words(value):
    text = unicodedata.normalize("NFC",value).casefold().replace("ё","е")
    return set(re.findall(r"[^\W_]{3,64}",text))


def vocabulary_for(labels,rows):
    """Fall back to the bounded full index for very large registers."""
    vocabulary = {}
    for group in labels.values():
        vocabulary.update((word,word) for word in group)
        if len(vocabulary)>MAX_QUERY_WORDS:
            return None
    for _,row,_ in rows:
        for field in ("source_title","archival_reference","names_as_written","place_as_written","summary"):
            vocabulary.update((word,word) for word in words(row.get(field,"")))
        for year in re.findall(r"(?<!\d)[12]\d{3}(?!\d)",row.get("record_date","")):
            vocabulary[year] = year
        if len(vocabulary)>MAX_QUERY_WORDS:
            return None
    return vocabulary


def review(r,app,catalog,files,rows,resolved,offset,limit,artifact,cursor,document_offset=None,compared=None,candidate_limit=3):
    statuses = {}
    texts,people,stats = app.load("link_sources",r.ROOT).sources(r,app,catalog,statuses)
    bio = app.load("biography",r.ROOT)
    context = bio.from_files(r,files)
    matcher = bio.Matcher(people)
    if matcher.partial:
        stats["limits_reached"] = True
    labels = {pid:words(" ".join(row.get(k,"") for k in ("preferred_label","normalized_name_variants",
              "names_as_written"))) for pid,row in context.people.items()}
    terms = defaultdict(set)
    citations = defaultdict(set)
    # Bound postings independently from input bytes. A file can contain millions of tiny lines.
    budget = 300000
    for i,person in enumerate(people):
        b = words(person["citations"])
        budget -= len(b)
        if budget<0:
            stats["limits_reached"] = True
            break
        for token in b:
            citations[token].add(i)
    # Only query words can affect document frequency or a window's score.
    # Keep one copy of each spelling even when a term occurs on every page.
    vocabulary = vocabulary_for(labels,rows)
    chunks = {}
    # Input bytes bound the scan. Count retained terms against the memory
    # budget so blank or unrelated lines cannot crowd out later documents.
    indexed_windows = 0
    stats.update(window_index_truncated=False, fully_indexed_texts=0)
    budget = MAX_POSTINGS
    for key,text in texts.items():
        chunks[key] = []
        for n,line in enumerate(io.StringIO(text,newline=None),1):
            for i in range(0,len(line),280):
                tokens = words(line[i:i+320]) if len(line)-i>=3 else set()
                if vocabulary is not None:
                    tokens = {vocabulary[t] for t in tokens if t in vocabulary}
                if len(tokens)>budget:
                    stats.update(limits_reached=True, window_index_truncated=True)
                    break
                indexed_windows += 1
                if not tokens:
                    continue
                budget -= len(tokens)
                if len(tokens)>=2:
                    chunks[key].append((n,tokens))
                for token in tokens:
                    terms[token].add(key)
            if stats["window_index_truncated"]:
                break
        if stats["window_index_truncated"]:
            break
        stats["fully_indexed_texts"] += 1
    stats.update(indexed_windows=indexed_windows, retained_terms=MAX_POSTINGS-budget)
    if document_offset is not None:
        end = document_offset+limit
        indexed = set(list(texts)[:stats["fully_indexed_texts"]])
        stats["document_page"] = [dict(file=k,status=statuses[k],windows_complete=k in indexed)
                                  for k in sorted(statuses)[document_offset:end]]
        stats["next_document_offset"] = end if end<len(statuses) else None
    hashes = catalog["documents"]
    links = app.load("relink",r.ROOT)
    paths = links.aliases(hashes)
    outcomes = defaultdict(int)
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
        if aid not in resolved and state in ("exact","relocated","by_hash"):
            outcomes["verified_file"] += 1
            if not artifact:
                continue
        index = totals["queued"]
        totals["queued"] += 1
        q = bio.query(context,row)
        if not q["complete"]:
            stats["limits_reached"] = True
        person_sets = [x for x in q["names"] if len(x)>=2]
        document_query = {"names":{x:q["names"][x] for x in person_sets}}
        tokens = set().union(*person_sets)
        source = words(row.get("source_title","")+" "+row.get("archival_reference",""))
        source = {x for x in source if len(x)>=4 and not x.isdecimal()} - tokens
        source = set(sorted(source,key=lambda x:(len(terms.get(x,())),x))[:64])
        years = set(re.findall(r"(?<!\d)[12]\d{3}(?!\d)",row.get("record_date","")))
        cited = best(citations,source)
        primary = matcher.candidates(q)
        trees = []
        for i in primary.keys() | cited.keys():
            person = people[i]
            ref = len(cited[i])
            if i in primary:
                rank,lead = primary[i]
                rank = (1,*rank,min(ref,6))
                lead.update(citation_words=ref)
            elif ref>=3:
                rank = (0,min(ref,6))
                lead = dict(tree=person["tree"],person=person["person"],name_words=0,
                            citation_words=ref,event_year=False,place_words=0,event_type=False,
                            basis="citation_only",identity_verified=False)
            else:
                continue
            trees.append((rank,i,lead))
        trees.sort(key=lambda x:(x[0],-x[1]),reverse=True)
        docs = []
        for key,hit in best(terms,source|tokens|years|q["places"]).items():
            overlap = max((len(group & hit) for group in person_sets),default=0)
            unique = {x for x in hit & source if len(terms[x])<=max(2,len(texts)//4)}
            date = bool(hit & years)
            if len(unique)<2 and overlap<2 and not (unique and date):
                continue
            def window(item):
                position,(line,local) = item
                same_name = max((len(group & local) for group in person_sets),default=0)
                rare = len(unique & local)
                year = bool(years & local)
                place = len(q["places"] & local)
                return (int(same_name>=2),int(bool(place))+int(year),same_name,rare,year,place,-line,-position)
            eligible = (x for x in map(window,enumerate(chunks[key])) if x[3]>=2 or (x[2]>=2 and (x[3] or x[1])))
            winner = max(eligible,default=None)
            if winner is None:
                continue
            name_hit,context_hits,overlap,distinctive,date,place,neg,position = winner
            score = 100*name_hit+20*context_hits+3*overlap+2*min(distinctive,8)
            _,basis = bio.name_match(document_query,[chunks[key][-position][1]])
            digest = row.get("sha256","").strip().lower()
            match = hashes[key]==digest if digest else None
            reason = dict(file=key,sha256=hashes[key],name_words=overlap,distinctive_source_words=distinctive,extracted_line=-neg,
                          record_year=date,place_words=place,digest_matches=match,original_verified=False,
                          relation="different_bytes" if match is False else "same_bytes" if match else "text_lead",
                          **basis)
            docs.append((score,key,reason))
        docs.sort(key=lambda x:(x[2]["digest_matches"] is not True,-x[0],x[1]))
        totals["with_documents"] += bool(docs)
        totals["with_people"] += bool(trees)
        totals["with_citations"] += any(t[2]["citation_words"]>=3 for t in trees)
        totals["without_candidates"] += not (docs or trees)
        conflict = state in ("conflict","invalid_digest")
        totals["conflicts"] += conflict
        manual = aid in resolved
        totals["manual_scan_review"] += manual
        reference,locations = links.resolve(row,paths,hashes)
        digest = row.get("sha256","").strip().lower()
        identical = set(paths.get(("digest",digest),())) if digest else set()
        if compared and aid==artifact:
            identical.update(k for k,d in compared if d==digest)
        copies = len(identical)
        if manual:
            outcome = "human_scan_review"
        elif conflict:
            outcome = "digest_conflict"
        elif state in ("exact","relocated","by_hash"):
            outcome = "verified_file"
        elif copies>1:
            outcome = "identical_copies"
        elif reference in ("partial","ambiguous") or state=="ambiguous":
            outcome = "check_composite_or_ambiguous_link"
        elif docs or trees or locations or state=="hints_only":
            outcome = "review_candidates"
        elif reference=="external" and re.match(r"(?i)^https?://",row.get("source_url_or_path","").strip()):
            outcome = "external_reference"
        elif reference=="missing":
            outcome = "not_found_in_scope"
        else:
            outcome = "review_locator"
        if outcome!="verified_file":
            outcomes[outcome] += 1
        if not offset<=index<offset+limit:
            continue
        r.events["text"](aid,r.UNSAFE_CARD)
        more = cursor+candidate_limit if max(len(docs),len(trees))>cursor+candidate_limit else None
        step = ("human_scan_review" if manual else "check_digest_and_original" if conflict else
                "compare_original_and_citation" if docs else "review_tree_sources" if trees else
                "review_locator_and_missing_materials")
        if not manual and not conflict:
            step = {"identical_copies":"compare_copy_provenance",
                    "verified_file":"verify_original_and_locator",
                    "check_composite_or_ambiguous_link":"review_all_components",
                    "not_found_in_scope":"check_other_local_collections",
                    "external_reference":"check_local_export_before_external_access"}.get(outcome,step)
        results.append(dict(artifact_id=aid,line=line,state=state,next_action=step,
             register_people=context.describe(aid,r),
             biographical_candidates=sum(v[1]["basis"]=="biographical_candidate" for v in primary.values()),
             refn_only_candidates=sum(v[1]["basis"]=="refn_only" for v in primary.values()),
             outcome=outcome,reference_state=reference,identical_files=copies,
             candidate_digest_mismatches=sum(x[2]["digest_matches"] is False for x in docs),
             documents=[d[2] for d in docs[cursor:cursor+candidate_limit]],people=[t[2] for t in trees[cursor:cursor+candidate_limit]],
             document_candidates=len(docs),person_candidates=len(trees),
             incomplete=more is not None,next_candidate_offset=more,human_review_required=True))
    if artifact and not totals["queued"]:
        raise ValueError("unknown artifact")
    return dict(inventory=stats,summary=totals,outcomes=dict(outcomes),items=results,
                next_offset=offset+limit if limit and offset+limit<totals["queued"] else None,
                suggestions_only=True,links_modified=False)
