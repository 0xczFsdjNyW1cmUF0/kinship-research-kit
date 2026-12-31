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


def _module(name):
    return SimpleNamespace(**runpy.run_path(str(TOOLS/(name+".py"))))


def _reader_file(folder,stamp,name,*,identity=None,log=False):
    """Read one bounded, private child of the same CLI-verified reader directory."""
    _require(type(name) is str and re.fullmatch(r"[\w-][\w .-]{0,148}[\w-]",name)
             and (name=="search-log.csv" if log else name.endswith(".json"))
             and folder.resolve(strict=True)==folder,"check_reader_file")
    scratch=_module("scratch")
    r=SimpleNamespace(boundary=vars(_module("boundary")))
    limit=128*1024*1024
    with scratch.pinned(folder,stamp,r.boundary["windows"]) as parent:
        info=scratch.child(parent,name)
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and (log or info.st_size<=limit)
                 and info.st_dev==stamp.st_dev)
        if identity is not None:
            _require(identity==_digest(scratch.stamp(info),ascii=False),"checkpoint_changed")
        with scratch.checked_file(r,parent,name,info) as stream:
            raw=file_digest(stream,"sha256").hexdigest() if log else stream.read(limit+1)
        _require(log or len(raw)==info.st_size)
    _require(folder.resolve(strict=True)==folder)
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
        self.active=False
        self.last={}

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
        _require(self._resumed and self.revision==self._initial and not self._pending and not self._review,
                 "check_at_resumption")
        identity=dict(source="gwar",query=dict(last_name=surname),entities=[locator])
        fp=_digest(identity,ascii=False)
        reply=self._ask("inspect_index",("index_checked",),identity=identity,edition=edition)
        item=reply["checkpoint"]
        _require(item["reader"]==self._reader and item["scratch"]==self._receipt
                 and item["edition"]==edition and item["fingerprint"]==fp
                 and _pin(item["identity"]) and _pin(item["sha256"]))
        raw=_reader_file(self.folder,self._folder,item["name"],identity=item["identity"])
        _require(sha256(raw).hexdigest()==item["sha256"],"checkpoint_changed")
        data=_module("checkpoints").parse(raw,identity,fp,SimpleNamespace(unique_object=_unique),_module("shift"))
        _require(item["records"]==len(data["hits"]) and item["limit"]==data["coverage"]["limit"]
                 and all(item[k]==data[k] for k in ("next_offset","updated_at","total")))
        return dict(file=[item["name"],item["sha256"]],data=data)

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
        self._review=_digest(reply)
        self._packet=reply["packet_sha256"]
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
                 and (self._copy==name if cp["state"]=="extend" else self._copy is None))
        raw=_reader_file(self.folder,self._folder,name)
        file=[name,sha256(raw).hexdigest()]
        reply=self._ask("inspect_index",("index_checked",),file=file,packet_sha256=self._packet)
        item=reply["checkpoint"]
        _require(item["reader"]==self._reader and item["scratch"]==self._receipt
                 and [item["name"],item["sha256"]]==file and item["fingerprint"]==cp["fingerprint"])
        data=json.loads(raw.decode("utf-8-sig"),object_pairs_hook=_unique)
        lo,hi=cp["previous"]+1,item["next_offset"]
        _require(hi==data["next_offset"] and item["limit"]==cp["limit"] and hi>=lo)
        _require(exit_code==(0 if data["coverage"]["complete"] else 3),"check_collector_exit")
        reviewed=f"{lo}-{hi}"
        self._observed=_digest([file,reviewed])
        return dict(file=file,reviewed=reviewed,data=data)

    @_operation
    def record(self,review,*,seen,entry=None,request=None):
        """Return the preview. Neither page acknowledgement nor approval is inferred."""
        _require(not self._pending and self._review==_digest(review) and (entry is None)!=(request is None))
        packet=review["packet"]
        _require(seen==[p["page_sha256"] for p in packet["pages"]],"review_all_pages")
        if entry is not None:
            _require(self._observed==_digest([entry["file"],entry["reviewed"]]),"check_reviewed_file")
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
            cp=reply["checkpoint"]
            _require([cp["name"],cp["sha256"]]==entry["file"] and event["id"]==entry["id"]
                     and event["coverage"]==event["result"]=="partial" and event["method"]=="index"
                     and event["reviewed"]==entry["reviewed"]==f'{cp["first"]}-{cp["next_offset"]}')
        else:
            _require(_encode(body)==_encode(request))
        return self._preview(reply)

    @_operation
    def close(self,tasks,*,export=None,pages=None,planned_end=None):
        _require(self.revision is not None and not self._review and not self._pending)
        opts={k:v for k,v in (("pages",pages),("planned_end",planned_end)) if v is not None}
        self._export=export is not None
        if self._export:
            self._export_path=Path(export).absolute()
            opts["export"]=str(self._export_path)
        reply=self._ask("close",("review_close",),tasks=tasks,**opts)
        _require(_pin(reply["handoff_sha256"]) and reply["handoff"]["revision"]==self.revision)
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
            raw=_reader_file(self.folder,self._folder,self._copy)
            _require(sha256(raw).hexdigest()==cp["copy_sha256"])
        elif op=="review_record":
            _require(reply["written"] is True and reply["backup"]["verified"] is True
                     and all(reply[k]==preview[k] for k in ("receipt","event","expected_revision",
                             "live_csv_changed","export_sha256","pending_search_exports"))
                     and all(reply.get(k)==preview.get(k) for k in ("checkpoint","frames")))
            self._projected=reply["export_sha256"]
            self._review=None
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
            self.carry=dict(revision=self.revision,reader=self._reader,receipt=self._receipt,
                            resume=json.loads(_encode(reply["resume"])))
        self.last=reply
        return reply
