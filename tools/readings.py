"""Group workers' exact questions by shelf mark. Only a verified original can enter scan-review."""
import json


def stored_questions(v,s,notes,missing):
    """Match only questions already attached to these immutable search cards.
    Recovery deliberately omits those cards, to avoid suggesting another event.
    """
    r,db=v.r,v.db
    def scope(row):
        return row["resource"],row["locator"],row["range"]
    verified={}
    allowed=set()
    for frame in r.review["reading_groups"](db):
        for question in frame["questions"]:
            ref=question["source"]
            origin=ref["origin"]
            if origin not in missing or not ref["key"].startswith("@index-"):
                continue
            if origin not in verified:
                identity={k:ref[k] for k in ("key","version","line","sha256")}
                s.require(r.sha(s.encode(identity).encode())==origin and
                          r.head(db,ref["key"])==(ref["version"],ref["sha256"]),"recheck_reading_source")
                raw,=db.execute("select body from versions where id=?",(ref["version"],)).fetchone()
                card=json.loads(raw,object_pairs_hook=r.unique_object)
                s.require(r.sha(raw)==ref["sha256"] and card.get("searches")
                          and r.review["active"](card) and any(
                              n==ref["line"] and row.startswith(' "summary":')
                              for n,row in enumerate(raw.decode().splitlines(),1)),"recheck_reading_source")
                verified[origin]=(dict(ref,current=True),card["summary"])
            allowed.add((origin,scope(frame),question["worker"],question["text"]))
    for note in notes:
        if note["origin"] in verified:
            s.require((note["origin"],scope(note),note["worker"],note["question"]) in allowed,
                      "recheck_reading_source")
    return verified


def process(v,s):
    r,a,db=v.r,v.a,v.db
    notes=s.stdin(r)
    s.require(isinstance(notes,list) and 1<=len(notes)<=256,"check_reading_batch")
    wanted=set()
    for note in notes:
        fields={"worker","question","origin","resource","locator","range"}
        s.require(type(note) is dict and fields<=note.keys()<=fields|{"media","supersedes"})
        for key in fields:
            r.events["text"](note[key],r.UNSAFE_CARD)
        for key in ("worker","resource"):
            r.events["identifier"](note[key],r.UNSAFE_CARD)
        s.require(all(note[k]==note[k].strip() for k in fields),"check_reading_fields")
        wanted.add(note["origin"])
    recovery=v.app.load("search_recovery",r.ROOT)
    found={row["origin"]:(row,text) for row,text in recovery.sources(v,s,0) if row["origin"] in wanted}
    if wanted-found.keys():
        found.update(stored_questions(v,s,notes,wanted-found.keys()))
    s.require(wanted==found.keys(),"missing_reading_origin")
    return group(v,s,notes,found)


def group(v,s,notes,found,*,controls=None):
    r,a,db=v.r,v.a,v.db
    scan=v.app.load("scan_review",r.ROOT)
    frames={}
    mapping=[]
    def verify(media):
        s.require(type(media) is dict and set(media)=={"kind","file","sha256"}
                  and media["kind"] in ("original","copy","screenshot","crop"),"check_media_kind")
        r.events["text"](media["file"],r.UNSAFE_CARD)
        scan.verify(media,r,v.app)
    for i,note in enumerate(notes,1):
        row,text=found[note["origin"]]
        s.require(row["current"] and note["question"] in text,"recheck_reading_source")
        scope={k:note[k] for k in ("resource","locator","range")}
        name="krk-shift-frame-"+r.sha(s.encode(scope).encode())
        if name not in frames:
            version,prior=s.current(db,r,name)
            frame=dict(schema=1,**scope,task=None,questions=[],media=[])
            if prior:
                s.require(all(prior[k]==val for k,val in scope.items()),"frame_identity_changed")
                frame=json.loads(s.encode(prior))
            frames[name]=(version,prior,frame)
        _,prior,frame=frames[name]
        if "supersedes" in note:
            old=note["supersedes"]
            replacement=note.get("media")
            s.require(prior and type(old) is dict and old.get("kind") in ("screenshot","crop","copy")
                      and type(replacement) is dict and replacement.get("kind")=="original"
                      and replacement.get("sha256")!=old.get("sha256"),"check_superseded_derivative")
            retired=frame.setdefault("superseded_media",[])
            if old in prior["media"] and old in frame["media"]:
                # Preserve the old reference and every question, even if the
                # derivative was lost. Never credit those bytes as an original.
                frame["media"].remove(old)
                retired.append(old)
            else:
                s.require(old in retired and replacement in frame["media"],"check_superseded_derivative")
        ref={k:row[k] for k in ("key","version","line","sha256","origin")}
        question=dict(text=note["question"],worker=note["worker"],source=ref)
        if question not in frame["questions"]:
            frame["questions"].append(question)
        if "media" in note and note["media"] not in frame["media"]:
            s.require(note["media"] not in frame.get("superseded_media",[]),"review_superseded_media")
            verify(note["media"])
            frame["media"].append(note["media"])
        mapping.append(dict(input=i,frame="@"+name,question=frame["questions"].index(question)+1))
    rows=list(r.review["scan_rows"](db))
    cards=[]
    result=[]
    for name,(version,prior,frame) in sorted(frames.items()):
        for media in frame["media"]:
            verify(media)
            v.extra.append(lambda media=media:verify(media))
        originals=[m for m in frame["media"] if m["kind"]=="original"]
        derivatives={m["sha256"] for m in frame["media"]+frame.get("superseded_media",[])
                     if m["kind"] in ("screenshot","crop")}
        s.require(not any(m["sha256"] in derivatives for m in originals),"review_derivative_identity")
        s.require(len({m["sha256"] for m in originals})<=1,"review_frame_identity")
        state="needs_original"
        if originals:
            media=originals[0]
            same=[x for x in rows if all(x[k]==frame[k] for k in ("resource","locator","range"))
                  and x["sha256"]==media["sha256"]]
            s.require(len(same)<=1,"review_existing_flags")
            if same:
                old=same[0]
                s.require(old["status"]!="stale" and frame["task"] in (None,old["key"]),"review_changed_original")
                item={k:old[k] for k in ("schema","author","reason","file","sha256","resource","locator","range")}
                key,base=old["key"],old["version"]
                state=old["status"]
            else:
                s.require(not frame["task"],"review_missing_task")
                item=dict(schema=1,author=a.author,file=media["file"],sha256=media["sha256"],
                          reason="Review all linked questions on this original",
                          **{k:frame[k] for k in ("resource","locator","range")})
                key,base=scan.task_id(r,item),0
            frame["task"]=key
            if not prior or frame["questions"]!=prior["questions"] or not prior["task"]:
                s.require(item["author"]==a.author,"original_writer_required")
                cards.append(scan.flag_card(item,key,base))
                state="pending"
        if frame!=prior:
            cards.append(s.control(name,version,frame,"linked" if frame["task"] else "needs_original",
                                   "Use scan-review queue" if frame["task"] else "Locate the original"))
        result.append(dict(frame="@"+name,task=frame["task"],status=state,questions=len(frame["questions"]),
                           superseded_media=frame.get("superseded_media",[])))
    v.report.update(mapping=mapping,frames=result,changes=len(cards),external_files_backed_up=False)
    if controls is not None:
        controls.extend(cards)
        return "review_combined_questions"
    if not cards:
        s.require(a.apply is None,"already_recorded")
        return "review_existing_questions"
    return v.write(cards)
