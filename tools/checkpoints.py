"""Offline adapter for reviewed GWAR Heroes and Documents checkpoints. No source client."""
import json
import re


HEROES={"chelovek_donesenie","chelovek_gospital","chelovek_nagrazhdenie","chelovek_plen"}
FIELDS={"last_name","first_name","middle_name","event_place","military_unit_name",
        "birth_place","birth_place_gubernia","birth_place_volost"}
COVERAGE="returned-source-records-not-population-census"
PREFIX="krk-shift-gwar-"


def query(obj,s):
    s.require(isinstance(obj,dict) and obj.get("source")=="gwar"
              and {"query","entities"}<=obj.keys()<= {"source","query","entities","builder"},
              "invalid_checkpoint_query")
    fields,entities=obj["query"],obj["entities"]
    docs=obj.get("builder")=="Documents"
    s.require((docs or "builder" not in obj) and isinstance(fields,dict) and fields
              and isinstance(entities,list) and entities and all(isinstance(x,str) for x in entities)
              and len(entities)==len(set(entities)) and all(isinstance(x,str) and x.strip() for x in fields.values())
              and (entities==["document"] and fields.keys()<={"document_name","fund","opis","box"}
                   if docs else set(entities)<=HEROES and fields.keys()<=FIELDS),"invalid_checkpoint_query")


def parse(raw,identity,fingerprint,r,s):
    data=json.loads(raw.decode("utf-8-sig"),object_pairs_hook=r.unique_object)
    s.require(isinstance(data,dict) and data.keys()==identity.keys()|{
        "hits","total","next_offset","started_at","captured_at","updated_at","coverage","blocked","fingerprint"},
        "unknown_checkpoint_shape")
    s.require(data["fingerprint"]==fingerprint and all(data[k]==v for k,v in identity.items()),
              "checkpoint_query_changed")
    s.require(data["blocked"] is None,"source_hold")
    hits,total,cov=data["hits"],data["total"],data["coverage"]
    s.require(isinstance(hits,list) and type(total) is int and 0<=len(hits)<=total
              and type(data["next_offset"]) is int and data["next_offset"]==len(hits)
              and isinstance(cov,dict) and type(cov.get("limit")) is int and cov["limit"]>0,
              "unknown_checkpoint_coverage")
    expected=dict(complete=len(hits)==total,retrieved_records=len(hits),reported_total=total,
                  limit=cov["limit"],reason="" if len(hits)==total else "limit-reached",scope=COVERAGE)
    s.require(len(hits)==min(cov["limit"],total) and s.encode(cov)==s.encode(expected),
              "unknown_checkpoint_coverage")
    s.require(s.moment(data["started_at"])<=s.moment(data["captured_at"])<=s.moment(data["updated_at"]),
              "invalid_event_time")
    seen=set()
    for hit in hits:
        s.require(isinstance(hit,dict) and isinstance(hit.get("_source"),dict) and hit.get("_id") and str(hit["_id"]).strip()
                  and isinstance(hit.get("_index"),str) and hit["_index"].strip()
                  and isinstance(hit.get("_type",""),str)
                  and all(type(hit.get(k,"")) in (str,int) and "|" not in str(hit.get(k,""))
                          for k in ("_index","_type","_id")),"invalid_checkpoint_row")
        key=tuple(str(hit.get(k,"")) for k in ("_index","_type","_id"))
        index=key[0]
        if index:
            base="gwar_document" if "builder" in identity else "gwar"
            s.require((index==base or index.startswith(base+"_"))
                      and ("builder" in identity or not index.startswith("gwar_document")),"wrong_checkpoint_index")
        s.require(key not in seen,"duplicate_checkpoint_id")
        seen.add(key)
    s.encode(data).encode()
    return data


def verified_history(v,s,key,head,latest,data,load,scope,indexes):
    """Match the whole contiguous prefix to the writer's verified receipts."""
    fail="review_index_history"
    r=v.r
    s.require(type(scope) is dict and scope.keys()=={"claim","period","people"}
              and type(scope["claim"]) is str and type(scope["period"]) is str
              and type(scope["people"]) is list and scope["people"] and indexes is not None,fail)
    rows=[]
    previous=covered=0
    for vid,raw in v.db.execute("select id,body from versions where path=? order by id",("@"+key,)):
        s.require(len(rows)<32,"split_saved_queries")
        card=json.loads(raw,object_pairs_hook=r.unique_object)
        s.require(card["id"]==key and card["kind"]=="handoff" and card["base"]==previous and vid in indexes,fail)
        claim,event,ref=indexes[vid]
        meta=json.loads(card["summary"],object_pairs_hook=r.unique_object)
        end=meta["next_offset"]
        if data["total"]==0:
            # One zero-hit observation, never a page range or an extension.
            s.require(not rows and vid==head and end==0 and event["coverage"]=="unknown"
                      and event["reviewed"] is None,fail)
        else:
            s.require(covered<end<=latest["next_offset"] and event["coverage"]=="partial"
                      and event["reviewed"]==f"{covered+1}-{end}",fail)
        s.require(claim==scope["claim"] and event["operator"]==v.a.reader
                  and event["people"]==scope["people"] and event["period"]==scope["period"]
                  and event["query"]==data["query"]["last_name"] and not event["variants"]
                  and not ({"filters","fonds","inventory","sampling_step"} & event.keys())
                  and event.get("resource_version")==v.a.edition and data["entities"]==[event["locator"]]
                  and event["range"]==f'{covered+1}-{meta["limit"]}',fail)
        # A regular saved file can share the same query. Only accept the
        # exact file cited by the search card preceding this receipt.
        body,=v.db.execute("select body from versions where id=?",(vid-2,)).fetchone()
        source=json.loads(body,object_pairs_hook=r.unique_object)
        s.require(source["source"]==meta["name"]+" SHA-256 "+meta["sha256"],fail)
        if vid==head:
            s.require(meta==latest,fail)
        else:
            old,_,actual=load(meta["name"],meta["sha256"])
            s.require(actual==meta and old["total"]==data["total"]
                      and old["started_at"]==data["started_at"]
                      and s.encode(old["hits"])==s.encode(data["hits"][:end]),fail)
        rows.append(dict(meta,event=event["id"],reviewed=event["reviewed"],reuse_sha256=ref))
        previous,covered=vid,end
    s.require(previous==head and rows,fail)
    return rows


def process(v,s):
    return review(v,s,s.stdin(v.r))


def review(v,s,identity,*,start=False,collect=None,saved_only=False,history=None):
    """The interactive writer may stage one checkpoint inside its event transaction."""
    a,r,report=v.a,v.r,v.report
    query(identity,s)
    fp=r.sha(s.encode(identity).encode())
    s.require(re.fullmatch(r"[\w.+-]{1,100}",a.edition),"source_edition_required")
    report.update(adapter="gwar-v1",fingerprint=fp,external_files_backed_up=False,
                  scope=COVERAGE,network_authorized=False)
    key=PREFIX+fp+"-"+r.sha(a.edition.encode())
    version,prior=s.current(v.db,r,key)
    scratch=getattr(v,"scratch",None) or s.Scratch(v)
    owner=dict(schema=1,reader=a.reader,scratch=a.receipt,edition=a.edition,fingerprint=fp,adapter="gwar-v1")
    def load(name,pin):
        s.require(isinstance(name,str) and name.endswith(".json"),"checkpoint_json_required")
        if saved_only:
            raw,stamp=scratch.read(name,pin,limit=v.remaining_index_bytes)
            v.remaining_index_bytes-=len(raw)
            s.require(v.remaining_index_bytes>=0,"split_saved_queries")
        else:
            raw,stamp=scratch.read(name,pin)
        data=parse(raw,identity,fp,r,s)
        meta=dict(owner,name=name,sha256=pin,records=len(data["hits"]),limit=data["coverage"]["limit"],
                  updated_at=data["updated_at"],next_offset=data["next_offset"],total=data["total"],
                  identity=r.sha(s.encode(stamp).encode()))
        return data,raw,meta
    if prior:
        s.require(all(prior.get(k)==val for k,val in owner.items()),"checkpoint_reader_changed")
        previous,original,stored=load(prior["name"],prior["sha256"])
        s.require(stored==prior,"checkpoint_changed")
        report.update(previous=prior["records"],next_offset=prior["next_offset"],
                      total=prior["total"],updated_at=prior["updated_at"],indexed_version=version)
    if saved_only:
        s.require(prior and not start and collect is None and a.apply is None,"no_matching_checkpoint")
        if history is not None:
            return verified_history(v,s,key,version,stored,previous,load,*history)
        return stored
    if a.remember:
        s.require(not a.inspect_extension,"check_checkpoint_mode")
        current,_,meta=load(*a.remember)
        s.require(a.fresh_since is None or s.moment(meta["updated_at"])>=s.moment(a.fresh_since),"checkpoint_too_old")
        if meta==prior:
            s.require(a.apply is None,"already_indexed")
            report.update(state="already_indexed",additional=0)
            return "use_saved_checkpoint"
        if prior:
            n=prior["records"]
            s.require(meta["total"]==prior["total"] and meta["records"]>n
                      and current["started_at"]==previous["started_at"]
                      and s.moment(current["captured_at"])>=s.moment(previous["captured_at"])
                      and s.moment(meta["updated_at"])>=s.moment(prior["updated_at"])
                      and s.encode(current["hits"][:n])==s.encode(previous["hits"]),
                      "checkpoint_prefix_changed")
        report.update(state="index",additional=meta["records"]-report.get("previous",0),
                      next_offset=meta["next_offset"],total=meta["total"],sha256=meta["sha256"])
        status="complete" if current["coverage"]["complete"] else "partial"
        card=s.control(key,version,meta,status,"Review source access and saved positions")
        if collect is not None:
            collect.append(card)
            return "review_combined_checkpoint"
        return v.write([card])
    if not prior:
        other=v.db.execute("select 1 from current where path glob ?",("@"+PREFIX+fp+"-*",)).fetchone()
        if not other and start:
            report.update(state="new",previous=0,next_offset=0)
            return "review_source_before_first_query"
        raise s.Refused("source_edition_changed" if other else "no_matching_checkpoint")
    s.require(0<a.limit<=2**63-1,"invalid_limit")
    s.require(a.fresh_since is None or s.moment(prior["updated_at"])>=s.moment(a.fresh_since),"checkpoint_too_old")
    if prior["records"]==prior["total"] or a.limit<=prior["records"]:
        s.require(a.apply is None and not a.inspect_extension,"no_extension")
        report.update(state="complete" if prior["records"]==prior["total"] else "repeat",additional=0)
        return "reuse_local_results"
    # A standalone user can hand off a verified file to a separately
    # reviewed collector. Never suggest an incompatible installed writer.
    s.require(report["compatibility"]["mode"]=="standalone" or
              report["checkpoint_adapter"]["collector_matches"],"review_checkpoint_collector")
    names=r.review["resource_scope"](v.db,"gwar")
    s.require(a.access=="allowed" and not any(r.review["access_holds"](v.db,names)),"source_hold")
    # Exclusive name per saved predecessor, independent of the requested extension.
    # A second reader/limit cannot create another working copy of the same position.
    name="extension-"+r.sha(s.encode([key,version,prior]).encode())[:32]+".json"
    if start:
        report["previous_file"]=[prior["name"],prior["sha256"]]
    if a.inspect_extension:
        s.require(a.apply is None,"check_checkpoint_mode")
        scratch.read(name,prior["sha256"])
        report.update(copy=name,copy_created=False,copy_verified=False,copy_sha256=prior["sha256"])
        return "review_existing_extension"
    s.require(not (scratch.path/name).exists(),"review_existing_extension")
    report.update(state="extend",requested_limit=a.limit,remaining=min(a.limit,prior["total"])-prior["records"])
    if not v.plan(["copy",prior,a.limit,name,a.access,a.fresh_since]):
        return "review_extension_then_apply"
    r.boundary["write_child"](scratch.path,scratch.folder,name,original)
    report.update(copy_created=True,copy_verified=False,unverified_copy=name)
    scratch.read(name,prior["sha256"])
    report.update(copy=name,copy_sha256=prior["sha256"])
    return "review_access_before_skill_resume"
