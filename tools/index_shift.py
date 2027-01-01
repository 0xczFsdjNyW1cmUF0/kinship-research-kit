"""A single, supervised GWAR shift. No collector, network client or automatic approvals."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import re
import runpy

_client=runpy.run_path(str(Path(__file__).resolve().with_name("shift_client.py")))
Shift,Stopped=_client["Shift"],_client["Stopped"]
_digest=_client["_digest"]
_NEEDS_REPLY={"collect","findings","reuse"}
_EMPTY=object()


def _check(ok,reason):
    if not ok:
        raise Stopped(reason)


def _identifier(value):
    return type(value) is str and re.fullmatch(r"[\w.-]+",value)


def _schedule(tasks,previous):
    """Reject the entire malformed schedule before opening the case or allocating scratch."""
    _check(type(tasks) is list and tasks,"check_tasks")
    ids=set()
    ranges={}
    owners={}
    started=False
    for task in tasks:
        _check(type(task) is dict and _identifier(task.get("id")) and task["id"] not in ids
               and _identifier(task.get("claim")),"check_task_identity")
        ids.add(task["id"])
        flags=task.keys()-{"id","claim"}
        if flags=={"blocked"}:
            _check(type(task["blocked"]) is str and task["blocked"].strip(),"check_blocker")
            continue
        _check(type(task.get("kind")) is str and task["kind"] in _client["KINDS"],"check_collection")
        key=(task["claim"],task["kind"])
        # One checkpoint belongs to a surname, collection and edition.
        _check(owners.setdefault(task["kind"],task["claim"])==task["claim"],"mixed_checkpoint_claims")
        if flags=={"kind","reuse"}:
            _check(task["reuse"] is True and previous is not None and not started
                   and key not in ranges,"check_prior_tasks")
            ranges[key]=0
        else:
            _check(flags=={"kind","through"} and type(task["through"]) is int
                   and ranges.get(key,0)<task["through"]<2**63,"check_limits")
            ranges[key]=task["through"]
            started=True
    return deepcopy(tasks)


class _Step:
    """One explicit, single-use decision bound to the exact displayed data."""
    def __init__(self,kind,data):
        self._kind=kind
        self.data=deepcopy(data)
        self._pin=_digest(data)
        self._value=_EMPTY
        self._open=True

    @property
    def kind(self):
        return self._kind

    def _check_display(self):
        try:
            same=_digest(self.data)==self._pin
        except (ValueError,TypeError,OverflowError,RecursionError):
            same=False
        _check(same,"step_changed")

    def _respond(self,reply,value):
        valid=self._open and self._value is _EMPTY and (self.kind in _NEEDS_REPLY)==reply
        if not valid:
            self._open=False
            raise Stopped("check_step_response")
        # A caller cannot review altered evidence and restore it before next().
        self._open=False
        self._check_display()
        self._value=deepcopy(value)
        self._open=True

    def approve(self):
        """Approve this visit, scope, page, record, saved receipt or close only."""
        self._respond(False,None)

    def reply(self,value):
        """Supply a collector exit code, interpretation or reuse reason."""
        self._respond(True,value)


def _ask(kind,data):
    step=_Step(kind,data)
    try:
        yield step
        _check(step._open and step._value is not _EMPTY,"step_not_reviewed")
        step._check_display()
        return step._value
    finally:
        step._open=False


class IndexShift:
    """Iterate once in a with-block. An omitted answer stops the shift, including on early exit."""
    def __init__(self,*,tasks,id,author,reader,branch,scratch,people,surname,period,edition,access=None,
                 workspace=None,profile=None,previous=None,export=None,registered=False,fresh_since=None):
        self._tasks=_schedule(tasks,previous)
        self._collecting=any("through" in task for task in self._tasks)
        _check(not self._collecting or access=="allowed","review_source_access")
        _check(type(people) is list and people and all(map(_identifier,people))
               and len(set(people))==len(people) and all(type(v) is str and v.strip()==v and v
               for v in (surname,period,edition)) and not surname.startswith("-"),"check_index_scope")
        self._scope=dict(people=list(people),surname=surname,period=period,edition=edition)
        self._opening=dict(id=id,author=author,reader=reader,branch=branch,scratch=scratch,
                           previous=deepcopy(previous))
        self._collector=dict(access=access,fresh_since=fresh_since,registered=registered)
        self._export=export
        self._shift=Shift(workspace=workspace,profile=profile,registered=registered)
        self._iteration=None

    @property
    def handoff(self):
        return deepcopy(self._shift.handoff)

    @property
    def last_receipt(self):
        return self._shift.last_receipt

    @property
    def receipts(self):
        return self._shift.receipts

    def __enter__(self):
        self._shift.__enter__()
        return self

    def __iter__(self):
        _check(self._shift.active and self._iteration is None,"new_shift_required")
        self._iteration=self._run()
        return self._iteration

    def __exit__(self,*args):
        # A bad operator response raises in the caller, outside the generator.
        exc=args[1]
        if isinstance(exc,Stopped) and not exc.reply:
            exc.reply=deepcopy(self._shift.last)
        try:
            if self._iteration is not None:
                self._iteration.close()
        finally:
            self._shift.__exit__(*args)

    def _run(self):
        try:
            yield from self._conduct()
        except Stopped as exc:
            if not exc.reply:
                exc.reply=deepcopy(self._shift.last)
            raise
        except (ValueError,TypeError,KeyError,IndexError,OverflowError,RecursionError,OSError) as exc:
            raise Stopped("check_index_shift",self._shift.last) from exc

    def _conduct(self):
        s=self._shift
        visit=s.open(**self._opening)
        mode=visit["compatibility"]["mode"]
        _check(mode in ("compatible","data_compatible","standalone"),"review_skill_compatibility")
        if self._collecting and mode!="standalone":
            _check(visit["checkpoint_adapter"]["collector_matches"] is True,"check_collector")
        _check(visit["material_status"]["complete"] is True,"review_materials")
        # Shift.open has already collected and validated the entire delta.
        summary={k:v for k,v in visit.items() if k not in ("delta","deltas")}
        summary["changes"]=[row for page in visit["deltas"] for row in page["rows"]]
        yield from _ask("visit",summary)
        completed=[]
        saved={}
        for task in self._tasks:
            row=dict(id=task["id"],claim=task["claim"],reader=self._opening["reader"],events=[])
            if "blocked" in task:
                row.update(status="blocked",reason=task["blocked"])
            else:
                key=task["claim"],task["kind"]
                if "reuse" in task:
                    old=s.review_saved_range(task["claim"],kind=task["kind"],**self._scope)
                    reason=yield from _ask("reuse",dict(old,task=task))
                    _check(type(reason) is str and reason.strip(),"check_reuse_reason")
                    row.update(status="reused",reason=reason,reuse=old["reuse"])
                    saved[key]=old["next"],old["file"]
                else:
                    first,previous=saved.get(key,(1,None))
                    if first is None:
                        row.update(status="cancelled",reason="Saved index exhausted. Check originals separately.")
                    else:
                        _check(task["through"]>=first,"review_saved_range")
                        receipt=yield from self._collect(task,first,previous)
                        row.update(status="reported",events=[receipt["event"]])
                        end=receipt["saved"]
                        saved[key]=(end+1 if end<receipt["total"] else None),receipt["file"]
            completed.append(row)
        end=s.close(completed,export=self._export,strict=True)
        yield from _ask("close",end["handoff"])
        s.confirm(end)

    def _collect(self,task,first,previous):
        s=self._shift
        plan=s.index_plan(task["claim"],kind=task["kind"],first=first,last=task["through"],
                          **self._scope,**self._collector)
        yield from _ask("plan",dict({k:v for k,v in plan.items() if k!="pages"},task=task,
                                    page_count=len(plan["pages"])))
        seen=[]
        for page in plan["pages"]:
            yield from _ask("page",dict(page,task=task))
            seen.append(page["sha256"])
        target=s.index_target(plan,seen=seen,previous_file=previous)
        code=yield from _ask("collect",dict(task=task,first=first,path=str(target["path"]),args=target["args"]))
        when=datetime.now().astimezone().isoformat()
        _check(type(code) is int and code in (0,3),"check_collector_exit")
        batch=s.index_rows(exit_code=code)
        description=yield from _ask("findings",dict(batch,task=task))
        _check(type(description) is dict,"check_interpretation")
        if "questions" in description:
            _check(type(description["questions"]) is list,"check_reading_batch")
            if not description["questions"]:
                del description["questions"]
        description.setdefault("timestamp",when)
        description.setdefault("id","gwar-"+_digest([self._opening["id"],self._opening["reader"],task["id"]])[:32])
        draft=s.index_record(description)
        # Keep the optional wire field and the original draft intact. Callers
        # can inspect the same list on a preview and its saved receipt.
        yield from _ask("record",dict(draft,task=task,frames=draft.get("frames",[])))
        s.confirm(draft)
        receipt=s.last_receipt
        yield from _ask("receipt",receipt)
        return receipt
