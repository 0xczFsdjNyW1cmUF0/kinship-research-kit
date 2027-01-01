"""Checked Python caller for a single authorized toolkit.py shift. No source client."""
from functools import wraps
from hashlib import file_digest,sha256
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
from types import SimpleNamespace


TOOLS=Path(__file__).resolve().parent
KINDS={"reports":"chelovek_donesenie","hospitals":"chelovek_gospital",
       "awards":"chelovek_nagrazhdenie","pows":"chelovek_plen"}


class Stopped(RuntimeError):
    """Retain the last reply privately, including any effects of a confirmed step."""
    def __init__(self,reason,reply=None):
        super().__init__(reason)
        self.reply=reply or {}


class _Invalid(ValueError):
    """Fixed local reason, never an exception message from a case or OS path."""


def _require(ok,reason="inconsistent_reply"):
    if not ok:
        raise _Invalid(reason)


def _unique(items):
    result=dict(items)
    _require(len(result)==len(items))
    return result


def _encode(value,*,compact=True,ascii=True):
    return json.dumps(value,sort_keys=True,allow_nan=False,ensure_ascii=ascii,
                      separators=(",",":") if compact else None).encode()


def _digest(value,**options):
    return sha256(_encode(value,**options)).hexdigest()


def _pin(value):
    return type(value) is str and bool(re.fullmatch("[0-9a-f]{64}",value))


def _operation(fn):
    @wraps(fn)
    def checked(self,*args,**kwargs):
        try:
            _require(self.active,"shift_not_active")
            return fn(self,*args,**kwargs)
        except (OSError,ValueError,TypeError,KeyError,IndexError,OverflowError,RecursionError) as exc:
            self.active=False
            reason=str(exc) if isinstance(exc,_Invalid) else "stop_and_reconcile"
            if self.last.get("state")=="outcome_unknown":
                reason="outcome_unknown"
            raise Stopped(self.last.get("error",reason),self.last) from exc
    return checked


def _pages(packet):
    """Verify every page independently. Only the caller can acknowledge reading it."""
    local=packet["local_evidence"]
    pages=packet["pages"]
    review=packet["review_sha256"]
    _require(_pin(review) and pages and local["revision"]==packet["revision"]
             and local["claim_id"]==packet["claim"] and local["kinship_verified"] is False)
    merged={key:[] for key in local["counts"]}
    for i,page in enumerate(pages,1):
        block=page["local_evidence"]
        _require(page["page"]==i and page["pages"]==len(pages)
                 and page["revision"]==packet["revision"] and page["review_sha256"]==review
                 and page["network_authorized"] is False and page["repeat_check"]["decision"]=="new"
                 and page["page_sha256"]==_digest([review,i,_digest(block,compact=False)])
                 and block.keys()==merged.keys())
        for key,rows in block.items():
            _require(type(rows) is list)
            merged[key].extend(rows)
    _require({k:len(rows) for k,rows in merged.items()}==local["counts"]
             and _digest(merged,compact=False)==local["evidence_sha256"])


def _check_description(reply,plan,entry):
    """Check the interpretation against the approved scope, not just its internal hashes."""
    body=reply["request"]
    card=body["card"]
    event,=card["searches"]
    questions=entry.get("questions",[])
    text=entry["summary"]+"".join(" | "+q["locator"]+" "+q["range"]+" "+q["question"] for q in questions)
    frames=reply.get("frames",[])
    required={}
    for q in questions:
        scope=dict(resource="gwar",locator=q["locator"],range=q["range"])
        key="@krk-shift-frame-"+_digest(scope,ascii=False)
        required.setdefault(key,set()).add(q["question"])
    _require(_encode({k:event[k] for k in plan})==_encode(plan)
             and card["people"]==plan["people"] and card["status"]=="unverified"
             and card["summary"]==text and card["next"]==entry["next"]
             and card["source"]==" SHA-256 ".join(entry["file"])
             and body["research_goal"]==entry["goal"] and body["language_locale"]==entry.get("locale","ru")
             and not body["artifact_ids"] and not body["blocker"]
             and event["timestamp"]==entry["timestamp"] and event["gaps"]==entry["gaps"]
             and event["link"]=="confirmed" and not event["evidence"]
             and type(frames) is list and len(frames)==len(required)
             and {f["frame"] for f in frames}==required.keys()
             and all(f["status"]=="needs_original" and type(f["questions"]) is int
                     and f["questions"]>=len(required[f["frame"]]) for f in frames),
             "review_index_description")


def _match_handoff(reply,tasks,receipts,start,reader,shift,pages,planned_end):
    """Reconcile the submitted tasks and each observed write. Leave real gaps visible."""
    h=reply["handoff"]
    _require(h["since"]==start and h["pending_search_exports"]==reply["pending_search_exports"]
             and h["coverage_complete"] is False and h["complete"] is False
             and len(h["tasks"])==len(tasks) and len(h["events"])==len(receipts),"check_handoff")
    _require(h["planned_end"]==planned_end and len(h["pages"])==len(pages),"check_continuations")
    for page,row in zip(pages,h["pages"]):
        _require(row["state"] in ("pending","restart")
                 and _encode(page)==_encode({k:row[k] for k in page}),"check_continuations")
    for task,row in zip(tasks,h["tasks"]):
        _require(_encode(task)==_encode({k:row[k] for k in task}),"check_task")
    indexed={row["id"]:row for row in h["events"]}
    _require(len(indexed)==len(receipts),"duplicate_handoff_event")
    for log in receipts:
        row=indexed[log["event"]]
        _require(row["operator"]==row["reader"]==reader and row["shift"]==shift
                 and row["claim"]==log["claim"] and row["card"]=="@"+log["card"]
                 and row["receipt"]=="@krk-search-receipt-"+sha256(log["card"].encode()).hexdigest()
                 and row["receipt_version"]==row["version"]+1<=log["revision"]
                 and row["binding_current"] is True and row["occurred_at"]==log["timestamp"]
                 and all(row[k]==log[k] for k in ("reviewed","coverage","result","gaps"))
                 and all(row[k]==log["plan"][k] for k in ("resource","locator","people")),
                 "check_event_receipt")


def _module(name):
    return SimpleNamespace(**runpy.run_path(str(TOOLS/(name+".py"))))


def _reader_controls():
    return _module("scratch"),SimpleNamespace(boundary=vars(_module("boundary")))


def _reader_file(folder,stamp,name,*,identity=None,log=False,controls=None,
                 limit=128*1024*1024,digest_only=False,with_identity=False):
    """Read one bounded, private child of the same CLI-verified reader directory."""
    _require(type(name) is str and re.fullmatch(r"[\w-][\w .-]{0,148}[\w-]",name)
             and (name=="search-log.csv" if log else name.endswith(".json"))
             and folder.resolve(strict=True)==folder,"check_reader_file")
    scratch,r=controls or _reader_controls()
    with scratch.pinned(folder,stamp,r.boundary["windows"]) as parent:
        info=scratch.child(parent,name)
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_dev==stamp.st_dev)
        _require(log or info.st_size<=limit,"split_saved_queries")
        if identity is not None:
            _require(identity==_digest(scratch.stamp(info),ascii=False),"checkpoint_changed")
        with scratch.checked_file(r,parent,name,info) as stream:
            raw=file_digest(stream,"sha256").hexdigest() if log or digest_only else stream.read(limit+1)
        _require(log or digest_only or len(raw)==info.st_size)
    _require(folder.resolve(strict=True)==folder)
    if with_identity:
        return raw,_digest(scratch.stamp(info),ascii=False)
    return raw


class Shift:
    """One reader, one writer, one process. No implicit confirmations or retries."""

    def __init__(self,*,workspace=None,profile=None,registered=False):
        _require((workspace is None)!=(profile is None) and type(registered) is bool,
                 "select_workspace_or_profile")
        selector=("--workspace",workspace) if profile is None else ("--profile",profile)
        self._argv=[sys.executable,"-IB","-X","utf8",str(TOOLS.parent/"toolkit.py"),
                    *selector,"shift","--jsonl"]+(["--registered"] if registered else [])
        self.proc=None
        self.step=0
        self.revision=self.carry=self._pending=self._review=None
        self._initial=self._checkpoint=self._projected=self.export_sha256=None
        self._resumed=False
        self._job=None
        self._references={}
        self._ranges={}
        self.active=False
        self.last={}
        self.handoff=None
        self._receipts=[]

    @property
    def receipts(self):
        """Independent copies of confirmed events only. Save privately after each write."""
        return json.loads(_encode(self._receipts))

    @property
    def last_receipt(self):
        """One detached confirmed record without copying the entire history."""
        return json.loads(_encode(self._receipts[-1])) if self._receipts else None

    def __enter__(self):
        _require(self.proc is None,"new_shift_required")
        self.proc=subprocess.Popen(self._argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE)
        self.active=True
        return self

    def _finish(self,expected):
        self.active=False
        proc=self.proc
        try:
            proc.stdin.close()
        finally:
            try:
                tail=proc.stdout.read()
            finally:
                proc.stdout.close()
                code=proc.wait()
        if expected is not None:
            _require(not tail and code==expected,"check_shift_exit")

    def __exit__(self,kind,*_):
        if not self.proc.stdout.closed:
            try:
                self._finish(None)
            except OSError:
                if kind is None:
                    raise Stopped("check_shift_exit",self.last) from None
        if kind is None and self.carry is None:
            raise Stopped("incomplete_shift",self.last)

    def _ask(self,op,states,*,revision=None,**fields):
        raw=_encode(dict(op=op,**fields))+b"\n"
        _require(len(raw)<=4*1024**2,"request_too_large")
        self.step+=1
        self.proc.stdin.write(raw)
        self.proc.stdin.flush()
        line=self.proc.stdout.readline()
        _require(line.endswith(b"\n"),"lost_reply")
        reply=json.loads(line.decode(),object_pairs_hook=_unique)
        _require(type(reply) is dict)
        _encode(reply)
        code=2 if reply["state"] in ("reconcile_export","stopped") else 0
        _require(all(type(reply[k]) is int and reply[k]==n
                         for k,n in (("schema",1),("code",code),("step",self.step)))
                 and all(reply[k] is False for k in ("network_authorized","kinship_verified","coverage_complete"))
                 and reply["state"] in (*states,"stopped"))
        if reply["state"]=="stopped":
            self.last=reply
            raise ValueError("stopped")
        if op=="confirm":
            # Keep the no-retry marker until every receipt and the process exit
            # have checked out. Positive evidence of an effect must survive.
            for field in ("written","export_created","backup_created"):
                if reply.get(field) is True:
                    self.last[field]=True
            if reply.get("export_created") is True:
                self.last["recheck_export"]=True
            if reply["state"]=="copy_ready":
                self.last["copy_created"]=True
            for field in ("backup","backup_sha256","resume","export_sha256","close_receipt"):
                if field in reply:
                    self.last[field]=reply[field]
        _require(type(reply["revision"]) is int and reply["revision"]>=0
                 and reply.get("written",False) is (reply["state"]=="recorded"))
        expected=self.revision if revision is None else revision
        _require(expected is None or expected==reply["revision"],"revision_changed")
        if op!="confirm":
            self.last=reply
        self.revision=reply["revision"]
        return reply

    def _preview(self,reply):
        _require(_pin(reply["plan_sha256"]))
        self._pending=_digest(reply)
        return reply

    @_operation
    def open(self,*,id,author,reader,branch,scratch,since=None,previous=None):
        """Pass a trusted scratch path explicitly even on resumption."""
        _require(not self.step)
        path=Path(scratch).absolute()
        opts={}
        if previous is not None:
            _require(since is None and previous["reader"]==reader and _pin(previous["receipt"]))
            since=previous["revision"]
            opts=dict(receipt=previous["receipt"],resume=previous["resume"])
        if since is None:
            since=0
        _require(type(since) is int and since>=0)
        reply=self._ask("open",("open",),id=id,author=author,reader=reader,branch=branch,
                        since=since,scratch=str(path),**opts)
        _require(all(reply[k] is True for k in ("doctor_passed","live_verified","references_valid",
                                                "index_verified","cards_v2"))
                 and reply["queue"]["revision"]==self.revision
                 and reply["scratch"]["reader"]==reader and reply["scratch"]["path"]==str(path)
                 and _pin(reply["scratch"]["receipt"])
                 and (reply["project_open_code"]==0 or (reply["project_open_code"]==2
                      and previous is not None and reply["next_action"]=="reconcile_export"
                      and reply["pending_search_exports"]>0)))
        self._receipt=reply["scratch"]["receipt"]
        if previous is not None:
            _require(self._receipt==opts["receipt"] and since==self.revision and "previous" in reply)
            self._references={e["reuse_sha256"]:e["id"] for e in reply["previous"]["events"]
                              if e.get("reuse_sha256") and e["reader"]==reader and e["binding_current"]}
        self._initial=self.revision
        self._resumed=previous is not None
        self._reader,self._branch,self._id=reader,branch,id
        self.folder=path
        self._folder=path.lstat()
        delta=reply["delta"]
        reply["deltas"]=[]
        offset=0
        while True:
            _require(delta["since"]==since and delta["offset"]==offset and type(delta["rows"]) is list
                     and type(delta["incomplete"]) is bool)
            reply["deltas"].append(delta)
            if not delta["incomplete"]:
                return reply
            _require(delta["rows"],"empty_delta")
            offset+=len(delta["rows"])
            delta=self._ask("more",("changes",))["delta"]

    @_operation
    def saved_index(self,surname,locator,edition):
        """Read a specific prior result at the resumed revision without a new search."""
        return self._saved([(surname,locator,edition)])[0]

    @_operation
    def saved_indexes(self,queries):
        """Check multiple results together. Return nothing until the last file checks out."""
        return self._saved(queries)

    def _saved(self,queries,*,scope=None):
        _require(self._resumed and self.revision==self._initial and not self._pending and not self._review,
                 "check_at_resumption")
        _require(type(queries) in (tuple,list) and 1<=len(queries)<=32,"check_saved_queries")
        requests=[]
        for key in queries:
            _require(type(key) in (tuple,list) and len(key)==3 and
                     all(type(x) is str and x.strip() for x in key),"check_saved_queries")
            surname,locator,edition=key
            identity=dict(source="gwar",query=dict(last_name=surname),entities=[locator])
            requests.append(dict(identity=identity,edition=edition))
        _require(len({_digest(q) for q in requests})==len(requests),"duplicate_saved_query")
        if scope is not None:
            request,=requests
            reply=self._ask("inspect_index",("index_checked",),scope=scope,**request)
            items=reply["checkpoints"]
            _require(reply["scope"]==scope and type(items) is list and 1<=len(items)<=32,"review_index_history")
            requests=[request]*len(items)
        elif len(requests)==1:
            reply=self._ask("inspect_index",("index_checked",),**requests[0])
            items=[reply["checkpoint"]]
        else:
            reply=self._ask("inspect_index",("index_checked",),queries=requests)
            items=reply["checkpoints"]
            _require(type(items) is list and len(items)==len(requests),"check_saved_count")
        paths=_reader_controls()
        parser,guards=_module("checkpoints"),_module("shift")
        unique=SimpleNamespace(unique_object=_unique)
        answers=[]
        parts=[]
        covered=0
        remaining=128*1024*1024
        for request,item in zip(requests,items):
            identity=request["identity"]
            fp=_digest(identity,ascii=False)
            _require(item["reader"]==self._reader and item["scratch"]==self._receipt
                     and item["edition"]==request["edition"] and item["fingerprint"]==fp
                     and _pin(item["identity"]) and _pin(item["sha256"]))
            raw=_reader_file(self.folder,self._folder,item["name"],identity=item["identity"],
                             controls=paths,limit=remaining)
            _require(sha256(raw).hexdigest()==item["sha256"],"checkpoint_changed")
            remaining-=len(raw)
            data=parser.parse(raw,identity,fp,unique,guards)
            del raw
            _require(item["records"]==len(data["hits"]) and item["limit"]==data["coverage"]["limit"]
                     and all(item[k]==data[k] for k in ("next_offset","updated_at","total")))
            file=[item["name"],item["sha256"]]
            if scope is None:
                answers.append(dict(file=file,data=data))
            else:
                end=item["next_offset"]
                if data["total"]==0:
                    _require(len(items)==1 and end==0 and item["reviewed"] is None,"review_index_history")
                else:
                    _require(end>covered and item["reviewed"]==f"{covered+1}-{end}","review_index_history")
                _require(_pin(item["reuse_sha256"]) and type(item["event"]) is str,"review_index_history")
                parts.append(dict(event=item["event"],reviewed=item["reviewed"],
                                  file=file,reuse_sha256=item["reuse_sha256"]))
                covered=end
        if len(items)>1:
            # One file may have changed while a later one was being decoded.
            for item in items:
                actual=_reader_file(self.folder,self._folder,item["name"],identity=item["identity"],
                                    controls=paths,digest_only=True)
                _require(actual==item["sha256"],"checkpoint_changed")
        end=self._ask("verify_reader",("reader_checked",),reader=self._reader,receipt=self._receipt)
        _require(end["reader"]==self._reader and end["receipt"]==self._receipt,"check_reader")
        scratch,r=paths
        with scratch.pinned(self.folder,self._folder,r.boundary["windows"]) as parent:
            for item in items:
                info=scratch.child(parent,item["name"])
                _require(info.st_nlink==1 and _digest(scratch.stamp(info),ascii=False)==item["identity"],
                         "checkpoint_changed")
        _require(self.folder.resolve(strict=True)==self.folder,"check_reader_file")
        if scope is not None:
            refs={x["reuse_sha256"]:x["event"] for x in parts}
            _require(len(refs)==len(set(refs.values()))==len(parts)
                     and all(self._references.get(k,v)==v for k,v in refs.items()),"review_index_history")
            self._references.update(refs)
            return dict(file=list(file),hits=data["hits"],parts=parts,reuse=list(refs),saved=covered,
                        total=data["total"],next=covered+1 if covered<data["total"] else None)
        return answers

    @_operation
    def review_saved_range(self,claim,*,people,surname,period,kind,edition):
        """Revalidate originals and contiguous, receipt-backed prior index results."""
        scope=dict(claim=claim,people=people,period=period)
        answer=self._saved([(surname,KINDS[kind],edition)],scope=scope)
        key=_digest([claim,people,surname,period,kind,edition])
        self._ranges[key]=(answer["next"],list(answer["file"]))
        return answer

    @_operation
    def index_plan(self,claim,*,people,surname,period,kind,edition,first,last,access,fresh_since=None,registered=False):
        """Prepare a reviewed single-collection surname search. No copy or external action."""
        _require(type(first) is int and type(last) is int and 1<=first<=last<2**63
                 and type(surname) is str and surname.strip()==surname and not surname.startswith("-")
                 and kind in KINDS and access=="allowed","check_index_scope")
        key=_digest([claim,people,surname,period,kind,edition])
        if first>1:
            if key not in self._ranges and self._resumed and self.revision==self._initial:
                self.review_saved_range(claim,people=people,surname=surname,period=period,kind=kind,edition=edition)
            _require(key in self._ranges and self._ranges[key][0]==first,"review_index_history")
        plan=dict(people=people,period=period,query=surname,variants=[],range=f"{first}-{last}",
                  resource="gwar",resource_version=edition,locator=KINDS[kind])
        options={"access":access}
        if fresh_since is not None:
            options["fresh_since"]=fresh_since
        raw=self.prepare(claim,plan,gwar=options,registered=registered)
        cp=raw["checkpoint"]
        pages=[dict(sha256=x["page_sha256"],evidence=x["local_evidence"]) for x in raw["packet"]["pages"]]
        packet=raw["packet"]
        view=dict(claim=claim,plan=plan,kind=kind,registered=packet["registered"],people=raw["people"],pages=pages,
                  local=packet["local_evidence"],repeat=packet["repeat_check"],
                  previous=cp["previous"],previous_file=cp.get("previous_file"),total=cp.get("total"),
                  limit=last,revision=self.revision,extend=raw["state"]=="extend")
        if first>1:
            _require(view["previous_file"]==self._ranges[key][1],"check_previous_file")
        self._job=dict(view=_digest(view),raw=raw,key=key)
        return view

    @_operation
    def index_target(self,view,*,seen,previous_file=None):
        """Explicitly approve a reviewed copy, or select an unused name. Never run a collector."""
        job=self._job
        _require(job and "name" not in job and job["view"]==_digest(view)
                 and self._review==_digest(job["raw"]),"review_exact_preview")
        _require(seen==[p["sha256"] for p in view["pages"]],"review_all_pages")
        _require(previous_file==view["previous_file"],"check_previous_file")
        if view["extend"]:
            cp=self.confirm(job["raw"])["checkpoint"]
            name=cp["copy"]
        else:
            target=self._ask("index_target",("target_checked",),packet_sha256=self._packet,seen=seen)
            name=target["name"]
            _require(target["packet_sha256"]==self._packet and target["reader"]==self._reader
                     and target["receipt"]==self._receipt and type(name) is str
                     and re.fullmatch(r"index-[0-9a-f]{32}\.json",name),"review_index_target")
            self._copy=name
            scratch,r=_reader_controls()
            _require(self.folder.resolve(strict=True)==self.folder,"check_reader_file")
            with scratch.pinned(self.folder,self._folder,r.boundary["windows"]) as parent:
                try:
                    scratch.child(parent,name)
                except FileNotFoundError:
                    pass
                else:
                    raise _Invalid("select_new_output")
        job.update(name=name,seen=list(seen))
        path=self.folder/name
        return dict(path=path,args=["search","--surname",view["plan"]["query"],"--kind",view["kind"],
                                    "--max-records",str(view["limit"]),"--out",str(path)])

    @_operation
    def index_rows(self,*,exit_code):
        """Only newly returned hits. Planned and observed ranges can differ."""
        job=self._job
        _require(job and "name" in job and "file" not in job,"review_index_target")
        batch=self.checkpoint(job["name"],exit_code=exit_code)
        data=batch["data"]
        job.update(file=list(batch["file"]),reviewed=batch["reviewed"])
        return dict(file=batch["file"],reviewed=batch["reviewed"],saved=data["next_offset"],
                    total=data["total"],hits=data["hits"][self._checkpoint["previous"]:])

    @_operation
    def index_record(self,description):
        """Bind an interpretation to the reviewed pages, verified file and actual interval."""
        job=self._job
        _require(job and "file" in job and type(description) is dict
                 and not ({"file","reviewed"} & description.keys()),"review_index_result")
        entry=dict(description,file=job["file"],reviewed=job["reviewed"])
        return self.record(job["raw"],seen=job["seen"],entry=entry)

    @_operation
    def prepare(self,claim,plan,*,gwar=None,registered=False):
        _require(self.revision is not None and not self._pending and not self._review)
        options={} if gwar is None else dict(gwar=gwar)
        reply=self._ask("prepare",("review","extend"),claim=claim,plan=plan,
                        registered=registered,**options)
        packet=reply["packet"]
        check=packet["repeat_check"]
        _require(reply["packet_sha256"]==_digest(packet) and packet["ready"] is True
                 and packet["revision"]==self.revision and packet["claim"]==claim
                 and packet["reader"]==self._reader and packet["registered"] is registered
                 and _encode(packet["plan"])==_encode(plan) and packet["next_action"]=="review_all_pages"
                 and not packet["assignment_overlap"] and not packet["repeat_reason_required"]
                 and check["decision"]=="new" and not check["restrictions"]
                 and not (check["numeric_coverage"] or {}).get("reviewed")
                 and packet["network_authorized"] is False and packet["kinship_verified"] is False
                 and len(reply["people"])==len(plan["people"]))
        _pages(packet)
        self._job=None
        self._review=_digest(reply)
        self._packet=reply["packet_sha256"]
        self._scope=json.loads(_encode(dict(claim=claim,plan=plan)))
        self._checkpoint=self._copy=self._observed=None
        if gwar is not None:
            cp=reply["checkpoint"]
            identity=dict(source="gwar",query=dict(last_name=plan["query"]),entities=[plan["locator"]])
            start,end=map(int,plan["range"].split("-"))
            _require(cp["identity"]==identity and cp["fingerprint"]==_digest(identity,ascii=False)
                     and cp["limit"]==end and cp["previous"]==cp["next_offset"]==start-1)
            self._checkpoint=json.loads(_encode(cp))
            if reply["state"]=="extend":
                _require(cp["state"]=="extend" and cp["remaining"]==min(end,cp["total"])-start+1>0)
                previous=cp["previous_file"]
                _require(type(previous) is list and len(previous)==2 and type(previous[0]) is str
                         and _pin(previous[1]),"check_previous_file")
                return self._preview(reply)
            _require(cp["state"]=="new" and cp["previous"]==0)
        _require(reply["state"]=="review")
        return reply

    @_operation
    def checkpoint(self,name,*,exit_code):
        """Check the collector output before interpreting it. The writer verifies it again."""
        cp=self._checkpoint
        _require(type(exit_code) is int and exit_code in (0,3),"check_collector_exit")
        _require(self._review and not self._pending and cp
                 and (self._copy==name if self._copy is not None else cp["state"]=="new"))
        raw,identity=_reader_file(self.folder,self._folder,name,with_identity=True)
        file=[name,sha256(raw).hexdigest()]
        reply=self._ask("inspect_index",("index_checked",),file=file,packet_sha256=self._packet)
        item=reply["checkpoint"]
        _require(item["identity"]==identity,"checkpoint_changed")
        _require(item["reader"]==self._reader and item["scratch"]==self._receipt
                 and [item["name"],item["sha256"]]==file and item["fingerprint"]==cp["fingerprint"])
        data=json.loads(raw.decode("utf-8-sig"),object_pairs_hook=_unique)
        lo,hi=cp["previous"]+1,item["next_offset"]
        total=item["total"]
        empty=lo==1 and hi==total==0 and cp["state"]=="new"
        _require(type(hi) is int and type(total) is int and type(cp["previous"]) is int
                 and total==data["total"] and hi==data["next_offset"]==len(data["hits"])
                 and item["limit"]==cp["limit"] and (lo<=hi<=total or empty))
        _require(exit_code==(0 if data["coverage"]["complete"] else 3),"check_collector_exit")
        reviewed=None if empty else f"{lo}-{hi}"
        self._observed=(_digest([file,reviewed]),_encode([lo,hi,total]))
        return dict(file=file,reviewed=reviewed,data=data)

    @_operation
    def record(self,review,*,seen,entry=None,request=None):
        """Return the preview. Neither page acknowledgement nor approval is inferred."""
        _require(not self._pending and self._review==_digest(review) and (entry is None)!=(request is None))
        packet=review["packet"]
        _require(seen==[p["page_sha256"] for p in packet["pages"]],"review_all_pages")
        if entry is not None:
            _require(self._observed and self._observed[0]==_digest([entry["file"],entry["reviewed"]]),
                     "check_reviewed_file")
        opts=dict(request=request) if entry is None else dict(entry=entry)
        reply=self._ask("record",("review_record",),packet_sha256=review["packet_sha256"],seen=seen,**opts)
        body=reply["request"]
        card=body["card"]
        event,=card["searches"]
        proof=reply["receipt"]
        _require(reply["written"] is False and reply["live_csv_changed"] is False
                 and event["id"]==reply["event"] and event["operator"]==self._reader
                 and event["shift"]==self._id and card["branch"]==self._branch
                 and proof["packet_sha256"]==review["packet_sha256"] and proof["item"]==1
                 and proof["request_sha256"]==_digest(body) and proof["card_sha256"]==_digest(card)
                 and _pin(proof["receipt_sha256"]) and _pin(reply["export_sha256"])
                 and type(reply["expected_revision"]) is int and reply["expected_revision"]>self.revision)
        if entry is not None:
            _check_description(reply,packet["plan"],entry)
            cp=reply["checkpoint"]
            _require([cp["name"],cp["sha256"]]==entry["file"] and event["id"]==entry["id"]
                     and _encode([cp["first"],cp["next_offset"],cp["total"]])==self._observed[1]
                     and event["coverage"]==("unknown" if cp["total"]==0 else "partial")
                     and event["result"]=="partial" and event["method"]=="index"
                     and event["reviewed"]==entry["reviewed"])
        else:
            _require(_encode(body)==_encode(request))
        return self._preview(reply)

    @_operation
    def close(self,tasks,*,export=None,pages=None,planned_end=None,strict=False):
        _require(type(strict) is bool)
        _require(self.revision is not None and not self._review and not self._pending)
        opts={k:v for k,v in (("pages",pages),("planned_end",planned_end)) if v is not None}
        self._export=export is not None
        if self._export:
            self._export_path=Path(export).absolute()
            opts["export"]=str(self._export_path)
        reply=self._ask("close",("review_close",),tasks=tasks,**opts)
        _require(_pin(reply["handoff_sha256"]) and reply["handoff"]["revision"]==self.revision)
        _match_handoff(reply,tasks,self._receipts,self._initial,self._reader,self._id,pages or [],planned_end)
        if strict:
            h=reply["handoff"]
            _require(not (h["unassigned_events"] or h["unlinked_events"]),"check_task_receipts")
            for row in h["tasks"]:
                if row["status"]=="reused":
                    expected=[self._references.get(ref) for ref in row["reuse"]]
                    _require(row["receipt_state"]=="reused" and all(expected) and row["matched"]==expected
                             and row["gap"] is None,"check_task_receipts")
                elif row["events"]:
                    _require(row["receipt_state"]=="recorded" and row["matched"]==row["events"],
                             "check_task_receipts")
                else:
                    _require(row["status"]!="reported" and row["gap"] and row["receipt_state"]=="missing",
                             "check_task_receipts")
        return self._preview(reply)

    @_operation
    def confirm(self,preview):
        """Authorize only the exact pending copy, write or handoff. Never resubmit."""
        _require(self._pending==_digest(preview),"review_exact_preview")
        self._pending=None
        op=preview["state"]
        states={"extend":("copy_ready",),"review_record":("recorded",),
                "review_close":("closed","reconcile_export")}[op]
        # A missing acknowledgement can follow a durable write or a published copy.
        # Never pass the earlier written=False preview off as the result.
        self.last=dict(state="outcome_unknown",action=op,revision_before=self.revision,
                       reconcile_required=True,retry=False)
        if op=="review_record":
            self.last.update(event=preview["event"],expected_revision=preview["expected_revision"])
        reply=self._ask("confirm",states,plan_sha256=preview["plan_sha256"],
                        revision=preview.get("expected_revision"))
        if op=="extend":
            cp=reply["checkpoint"]
            _require(all(cp[k]==v for k,v in self._checkpoint.items()))
            self._copy=cp["copy"]
            _require(self._copy!=cp["previous_file"][0] and cp["copy_sha256"]==cp["previous_file"][1],
                     "check_previous_file")
            raw=_reader_file(self.folder,self._folder,self._copy)
            _require(sha256(raw).hexdigest()==cp["copy_sha256"])
        elif op=="review_record":
            _require(reply["written"] is True and reply["backup"]["verified"] is True
                     and all(reply[k]==preview[k] for k in ("receipt","event","expected_revision",
                             "live_csv_changed","export_sha256","pending_search_exports"))
                     and all(_encode(reply.get(k))==_encode(preview.get(k)) for k in ("checkpoint","frames")))
            card=preview["request"]["card"]
            event,=card["searches"]
            item=dict(self._scope,card=card["id"],event=reply["event"],revision=self.revision,
                      receipt=reply["receipt"],backup_sha256=reply["backup"]["sha256"],
                      timestamp=event["timestamp"],gaps=event.get("gaps",[]),frames=reply.get("frames",[]),
                      reviewed=event["reviewed"],coverage=event["coverage"],result=event["result"])
            if "checkpoint" in reply:
                cp=reply["checkpoint"]
                item.update(file=[cp["name"],cp["sha256"]],saved=cp["next_offset"],total=cp["total"])
            if self._job is not None:
                following=item["saved"]+1 if item["saved"]<item["total"] else None
                self._ranges[self._job["key"]]=(following,list(item["file"]))
            self._receipts.append(json.loads(_encode(item)))
            self._projected=reply["export_sha256"]
            self._review=self._job=None
        else:
            pending=reply["pending_search_exports"]
            _require(reply["handoff_sha256"]==preview["handoff_sha256"]
                     and pending==preview["pending_search_exports"]
                     and reply["backup_verified"] is True and reply["index_verified"] is True
                     and reply.get("export_created",False) is self._export
                     and reply["closed"] is (not pending) and (reply["code"]==2)==bool(pending)
                     and _pin(reply["resume"]["receipt_sha256"])
                     and reply["resume"]["backup_sha256"]==reply["backup_sha256"]
                     and _pin(reply["backup_sha256"]))
            self._finish(reply["code"])
            if self._export:
                observed=_reader_file(self._export_path,self._export_path.lstat(),"search-log.csv",log=True)
                _require(observed==reply["export_sha256"] and self._projected in (None,observed),"check_export")
                self.export_sha256=observed
            carry=dict(revision=self.revision,reader=self._reader,receipt=self._receipt,
                       resume=json.loads(_encode(reply["resume"])))
            h=preview["handoff"]
            note={k:h[k] for k in ("since","tasks","task_gaps","unassigned_events","unlinked_events",
                                  "queues","pages","checkpoints","planned_end","verified_ranges",
                                  "coverage_complete","pending_search_exports")}
            note.update(carry=carry,state=reply["state"],receipts=self._receipts,
                        export_sha256=self.export_sha256,handoff_sha256=reply["handoff_sha256"])
            self.handoff=json.loads(_encode(note))
            self.carry=carry
        self.last=reply
        return reply
