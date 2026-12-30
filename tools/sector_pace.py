"""Offline interlock for supervised UI actions. No browser, URL, DNS or network access."""
import argparse
import contextlib
import datetime
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import secrets
import time

if __name__ == '__main__' and 'WORKSPACE' not in globals():
    raise SystemExit('Use toolkit.py')
ROOT = globals().get('WORKSPACE', Path(__file__).resolve().parents[1])
MIN_GAP, WINDOW, MAX_ACTIONS = 15, 600, 20
BROWSERS = ('browser-use', 'Safari')
ACTIONS = ('open', 'search', 'next', 'document', 'download', 'other')

REASONS = ("captcha","access_denied","rate_limit","provider_notice","channel_refusal","other")
CLASSES = ("unknown","public","regional_archive","federal_archive","library","other")


def stamps(clock):
    utc = datetime.datetime.fromtimestamp(clock, datetime.timezone.utc)
    return dict(utc=utc.isoformat(), local=utc.astimezone().isoformat())


def incident_report(data, clock):
    entries = data.get("incidents", [])
    legacy = data.get("legacy_unknown", data["blocked"] and not entries)
    if (type(legacy) is not bool or not isinstance(entries,list)
            or bool(entries or legacy) != data["blocked"]):
        raise ValueError("invalid block history")
    previous = 0
    actions = data["events"] + ([] if data["active"] is None else [data["active"]])
    for number, item in enumerate(entries,1):
        if (not isinstance(item,dict) or set(item) != {"id","utc","local","action_id","reason","source_class","review"}
                or type(item["id"]) is not int or item["id"] != number
                or item["source_class"] not in CLASSES
                or item["action_id"] not in (None, f"action-{len(actions)}" if actions else None)
                or item["reason"] not in (None,*REASONS)):
            raise ValueError("invalid incident")
        review = item["review"]
        if review is None:
            if item["reason"] is not None or item["source_class"] != "unknown":
                raise ValueError("unreviewed details")
        elif (not isinstance(review,dict) or set(review) != {"utc","local","decision"}
              or review["decision"] != "retain_block" or item["reason"] is None):
            raise ValueError("invalid review")
        for record in (item,review):
            if record is None:
                continue
            for key in ("utc","local"):
                if not isinstance(record[key],str) or not re.fullmatch(
                        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{6})?[+-][0-9]{2}:[0-9]{2}",record[key]):
                    raise ValueError("invalid incident time")
            if (not record["utc"].endswith("+00:00") or
                    datetime.datetime.fromisoformat(record["utc"]) != datetime.datetime.fromisoformat(record["local"])):
                raise ValueError("inconsistent incident time")
        stamp = datetime.datetime.fromisoformat(item["utc"]).timestamp()
        reviewed = datetime.datetime.fromisoformat(review["utc"]).timestamp() if review else stamp
        if not previous <= stamp <= reviewed <= clock+0.000001:
            raise ValueError("invalid incident chronology")
        if item["action_id"]:
            action = actions[-1]
            if not action["start"]-0.000001 <= stamp <= action.get("end",clock)+0.000001:
                raise ValueError("invalid incident action")
        previous = stamp
    return dict(schema=1, blocked=data["blocked"], incidents=entries, legacy_unknown=legacy)


def validate_timeline(data, clock):
    def valid(t):
        return type(t) in (float, int) and 0 <= t <= clock and math.isfinite(t)
    if type(clock) not in (float, int) or not 0 <= clock < float("inf"):
        raise ValueError("Invalid clock")
    incident_report(data, clock)
    if set(data)-{'session','incidents','legacy_unknown'}!={'mode','events','active','blocked'}:
        raise ValueError('unexpected journal fields')
    if data['mode'] not in ('STOP','SUPERVISED'):
        raise ValueError('Invalid mode')
    history=data['events']
    active=data['active']
    previous=None
    for i, event in enumerate(history + ([] if active is None else [active])):
        if not isinstance(event,dict) or not valid(event.get('start')):
            raise ValueError("Invalid event")
        if event.get('browser') not in BROWSERS or event.get('action') not in ACTIONS or not isinstance(event.get('actor'),str):
            raise ValueError("Invalid actor or channel")
        keys={'actor','browser','action','start'}
        if i<len(history): keys.add('end')
        if set(event)!=keys or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',event['actor']):
            raise ValueError('invalid journal entry')
        start=event['start']
        if previous is not None and start < previous + MIN_GAP:
            raise ValueError("Invalid timeline")
        if i >= MAX_ACTIONS and start-history[i-MAX_ACTIONS]['start'] < WINDOW:
            raise ValueError("Invalid window")
        if i<len(history):
            previous=event.get('end')
            if not valid(previous) or previous<start:
                raise ValueError("Invalid end time")
        elif 'end' in event:
            raise ValueError("Invalid active event")

def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate journal key')
        result[key] = value
    return result

def exchange(dir_fd,left,right):
    # Atomic exchange keeps the displaced state available for verification.
    import ctypes
    import sys
    libc=ctypes.CDLL(None,use_errno=True)
    name={'darwin':'renameatx_np','linux':'renameat2'}.get(sys.platform)
    if not name or not hasattr(libc,name):
        raise ValueError('atomic file exchange unavailable')
    swap=getattr(libc,name)
    swap.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
    swap.restype=ctypes.c_int
    # Darwin RENAME_SWAP and Linux RENAME_EXCHANGE both use bit 1.
    if swap(dir_fd,os.fsencode(left),dir_fd,os.fsencode(right),2):
        error=ctypes.get_errno()
        raise OSError(error,os.strerror(error))

def check_regular(path,expected=None):
    info=path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_uid!=os.getuid() or info.st_mode&0o077
            or (expected is not None and not os.path.samestat(info,expected))):
        raise ValueError('unsafe shared state')
    return info

CORRECTION = "correct-legacy-block"
RECEIPT = "legacy-correction.json"


def correction_plan(data, original_text, directory, original):
    # Only the pre-incident format can represent this particular operator error.
    # Unknown or partially populated modern records are never eligible.
    if (set(data) != {"mode", "active", "events", "blocked"} or data["mode"] != "STOP"
            or data["active"] is not None or data["blocked"] is not True):
        raise ValueError("idle legacy block without recorded incidents required")
    binding = [CORRECTION, "outside_scope", directory.st_dev, directory.st_ino,
               original.st_dev, original.st_ino, original.st_ctime_ns, original.st_mtime_ns,
               original.st_size, hashlib.sha256(original_text.encode()).hexdigest()]
    pin = hashlib.sha256(json.dumps(binding, separators=(",", ":")).encode()).hexdigest()
    return dict(schema=1, decision="outside_scope", plan_sha256=pin, mode="STOP",
                events=len(data["events"]), active=False, blocked=True, written=False,
                network_authorized=False)


def save_review(dir_fd, plan, original_text, clock):
    # Record the approval before publication. This is not a success marker.
    review = dict(schema=1, decision=plan["decision"], plan_sha256=plan["plan_sha256"],
                  owner_approved=True, network_authorized=False, journal=original_text,
                  **stamps(clock))
    review["review_sha256"] = hashlib.sha256(json.dumps(review, sort_keys=True).encode()).hexdigest()
    payload = json.dumps(review, sort_keys=True).encode()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(RECEIPT, flags, 0o600, dir_fd=dir_fd), "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
        info = os.fstat(stream.fileno())
    os.fsync(dir_fd)
    return info, payload


def verify_review(folder, dir_fd, info, payload):
    check_regular(folder / RECEIPT, info)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(RECEIPT, flags, dir_fd=dir_fd), "rb") as stream:
        if (not os.path.samestat(info, os.fstat(stream.fileno()))
                or stream.read(len(payload) + 1) != payload):
            raise ValueError("changed review receipt")
    if check_regular(folder / RECEIPT, info).st_ctime_ns != info.st_ctime_ns:
        raise ValueError("changed review receipt")


def prior_review(folder, dir_fd, data, clock):
    # Older readers accept an explicit legacy_unknown=False. No prior writer
    # emitted that flag without an incidents list. Keep the state readable by
    # those readers and keep the original journal out of diagnostic output.
    required = data.get("legacy_unknown") is False and "incidents" not in data
    if not required and not os.path.lexists(folder / RECEIPT):
        return None, None
    info = check_regular(folder / RECEIPT)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(RECEIPT, flags, dir_fd=dir_fd), "rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("changed review receipt")
        payload = stream.read()
    verify_review(folder, dir_fd, info, payload)
    review = json.loads(payload, object_pairs_hook=unique_keys)
    if not isinstance(review, dict) or set(review) != {
            "schema", "decision", "plan_sha256", "owner_approved", "network_authorized",
            "utc", "local", "journal", "review_sha256"}:
        raise ValueError("invalid legacy review")
    digest = review.pop("review_sha256")
    if (digest != hashlib.sha256(json.dumps(review,sort_keys=True).encode()).hexdigest()
            or review["schema"] != 1 or review["decision"] != "outside_scope"
            or review["owner_approved"] is not True or review["network_authorized"] is not False
            or not re.fullmatch("[a-f0-9]{64}",review["plan_sha256"])):
        raise ValueError("damaged legacy review")
    before = json.loads(review.pop("journal"), object_pairs_hook=unique_keys)
    validate_timeline(before, clock)
    if (not before["blocked"] or before["mode"] != "STOP" or before["active"] is not None
            or set(before) != {"mode", "active", "events", "blocked"}
            or before["events"] != data["events"][:len(before["events"])]):
        raise ValueError("inconsistent legacy review")
    review["receipt_sha256"] = hashlib.sha256(payload).hexdigest()
    return (info, payload), review


def update(folder, operation, actor, browser=None, action=None, now=None, *, owner_approved=False,
           incident=None, reason=None, source_class=None, outside_scope=False, apply=None):
    if operation == CORRECTION:
        if (outside_scope is not True or owner_approved is not (apply is not None)
                or actor != "-" or any(x is not None for x in (browser, action, incident, reason, source_class))):
            raise ValueError("outside-scope review and separate approval required")
    elif outside_scope is not False or apply is not None:
        raise ValueError("unexpected legacy correction options")
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', actor):
        raise ValueError('Use an anonymous actor ID')
    directory=folder.lstat()
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid!=os.getuid() or directory.st_mode&0o077:
        raise ValueError('unsafe state directory')
    dir_fd=os.open(folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        if not os.path.samestat(directory,os.fstat(dir_fd)):
            raise ValueError('state directory changed')
        return _locked_update(folder,operation,actor,browser,action,now,directory,dir_fd,
                              owner_approved,incident,reason,source_class,apply)
    finally:
        os.close(dir_fd)

def _locked_update(folder,operation,actor,browser,action,now,directory,dir_fd,owner_approved,incident,reason,source_class,apply):
    lock_path=folder/'lock'
    with contextlib.suppress(FileNotFoundError):
        check_regular(lock_path)
    flags=os.O_WRONLY|os.O_NOFOLLOW|os.O_NONBLOCK
    try:
        lock_fd=os.open('lock',flags|os.O_CREAT,0o600,dir_fd=dir_fd)
    except FileNotFoundError:
        # A concurrent creator may already have published the lock on Darwin.
        check_regular(lock_path)
        lock_fd=os.open('lock',flags,dir_fd=dir_fd)
    with os.fdopen(lock_fd,'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        lock_info=os.fstat(lock.fileno())
        check_regular(lock_path,lock_info)
        clock = time.time() if now is None else now
        path = folder/'state.json'
        original=check_regular(path)
        receipt = None
        with os.fdopen(os.open('state.json',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=dir_fd),
                       'r', encoding="utf-8", newline="") as src:
            check_regular(path,os.fstat(src.fileno()))
            original_text=src.read()
            data=json.loads(original_text,object_pairs_hook=unique_keys)
        def unchanged(expected):
            current_dir = folder.lstat()
            if (not os.path.samestat(directory, current_dir) or current_dir.st_uid != directory.st_uid
                    or current_dir.st_mode != directory.st_mode):
                raise ValueError('state directory changed')
            check_regular(lock_path,lock_info)
            current=check_regular(path,expected)
            if (current.st_size,current.st_mtime_ns)!=(expected.st_size,expected.st_mtime_ns):
                raise ValueError('state changed')
            if expected is original and current.st_ctime_ns!=original.st_ctime_ns:
                raise ValueError('concurrent state update')
            if receipt is not None:
                verify_review(folder, dir_fd, *receipt)
        unchanged(original)
        if not isinstance(data['events'], list) or not isinstance(data['blocked'], bool):
            raise ValueError('Invalid journal')
        active, history = data['active'], data['events']
        if operation not in ('block','stop'):
            validate_timeline(data,clock)
        if operation == 'status':
            return 'Mode %s blocked %s active %s' % (data['mode'], data['blocked'], bool(active))
        if operation in ("supervise", "begin"):
            receipt, review = prior_review(folder, dir_fd, data, clock)
            unchanged(original)
        if operation == "incidents":
            report = incident_report(data, clock)
            # A damaged approval must not hide a later real incident.
            try:
                receipt, review = prior_review(folder, dir_fd, data, clock)
            except (OSError, ValueError, TypeError, KeyError, OverflowError):
                if not report["blocked"]:
                    raise
                review = {"verified": False}
            unchanged(original)
            if review is not None:
                report["legacy_review"] = review
            return json.dumps(report,sort_keys=True)
        if operation == CORRECTION:
            plan = correction_plan(data, original_text, directory, original)
            if os.path.lexists(folder / RECEIPT):
                raise ValueError("prior legacy review requires manual inspection")
            if apply is None:
                unchanged(original)
                return json.dumps(plan, sort_keys=True)
            if apply != plan["plan_sha256"]:
                raise ValueError("legacy review does not match the current journal")
            unchanged(original)
            receipt = save_review(dir_fd, plan, original_text, clock)
            unchanged(original)
            data["blocked"] = False
            data["legacy_unknown"] = False
            validate_timeline(data, clock)
        elif operation == 'block':
            data["mode"] = "STOP"
            data.pop("session",None)
            entries = data.setdefault("incidents",[])
            data.setdefault("legacy_unknown",data["blocked"] and not entries)
            data["blocked"] = True
            if isinstance(entries,list):
                number = len(entries)+1
                entries.append(dict(id=number,action_id=f"action-{len(history)+1}" if active else None,reason=None,
                                    source_class="unknown",review=None,**stamps(clock)))
        elif operation == "review-block":
            entries = data.get("incidents",[])
            if (owner_approved is not True or not data["blocked"] or active is not None
                    or data["mode"] != "STOP" or type(incident) is not int or not 1 <= incident <= len(entries)
                    or reason not in REASONS or source_class not in CLASSES):
                raise ValueError("idle STOP, owner decision and valid incident details required")
            item = entries[incident-1]
            if item["review"] is not None:
                raise ValueError("incident already reviewed or clock changed")
            item.update(reason=reason,source_class=source_class,
                        review=dict(decision="retain_block",**stamps(clock)))
            incident_report(data, clock)
        elif operation == 'stop':
            data['mode']='STOP'
            data.pop('session',None)
        elif operation == 'supervise':
            if owner_approved is not True or actor=='-' or data['blocked'] or active is not None or data['mode']!='STOP':
                raise ValueError('Owner approval and idle unblocked journal required')
            data['mode']='SUPERVISED'
            data['session']=actor
        elif operation == 'begin':
            if actor=='-' or actor!=data.get('session') or data['mode'] != 'SUPERVISED' or data['blocked'] or active is not None:
                raise ValueError('Stopped, blocked or busy')
            if browser not in BROWSERS or action not in ACTIONS:
                raise ValueError('Invalid channel or action')
            if history and clock < history[-1]['end'] + MIN_GAP:
                raise ValueError('Too early or clock changed. No automatic retries')
            if sum(e['start'] > clock - WINDOW for e in history) >= MAX_ACTIONS:
                raise ValueError('Rolling window exhausted')
            data['active'] = dict(actor=actor, browser=browser, action=action, start=clock)
        elif operation == 'end':
            if not active or active['actor'] != actor or clock < active['start']:
                raise ValueError('No matching action or clock changed')
            history.append(dict(active, end=clock))
            data['active'] = None
        else:
            raise ValueError('Unknown action')
        def publish(data,previous):
            payload=json.dumps(data,ensure_ascii=False,indent=2).encode()
            candidate='.state-'+secrets.token_hex(16)
            flags=os.O_RDWR|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW
            with os.fdopen(os.open(candidate,flags,0o600,dir_fd=dir_fd),'w+b') as tmp:
                try:
                    tmp.write(payload)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    published=os.fstat(tmp.fileno())
                    staged=os.stat(candidate,dir_fd=dir_fd,follow_symlinks=False)
                    if not os.path.samestat(staged,published) or staged.st_nlink!=1:
                        raise ValueError('pending state replaced')
                    tmp.seek(0)
                    if tmp.read()!=payload:
                        raise ValueError('invalid pending state')
                    unchanged(previous)
                    exchange(dir_fd,candidate,path.name)
                    try:
                        unchanged(published)
                        displaced=os.stat(candidate,dir_fd=dir_fd,follow_symlinks=False)
                        if not os.path.samestat(displaced,previous) or displaced.st_nlink!=1:
                            raise ValueError('concurrent state replacement')
                        with os.fdopen(os.open(candidate,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=dir_fd),'rb') as prior:
                            if not os.path.samestat(os.fstat(prior.fileno()),previous) or prior.read()!=original_text.encode():
                                raise ValueError('concurrent state edit')
                        tmp.seek(0)
                        if tmp.read()!=payload:
                            raise ValueError('invalid published state')
                        if receipt is not None:
                            os.fsync(dir_fd)
                        unchanged(published)
                    except BaseException:
                        # Never undo a STOP written into the published inode.
                        live=os.stat(path.name,dir_fd=dir_fd,follow_symlinks=False)
                        tmp.seek(0)
                        if os.path.samestat(live,published) and tmp.read()==payload:
                            exchange(dir_fd,candidate,path.name)
                        else:
                            displaced=os.stat(candidate,dir_fd=dir_fd,follow_symlinks=False)
                            if os.path.samestat(displaced,previous) and displaced.st_nlink==1:
                                with os.fdopen(os.open(candidate,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=dir_fd),'rb') as prior:
                                    if os.path.samestat(os.fstat(prior.fileno()),previous) and prior.read()==original_text.encode():
                                        os.unlink(candidate,dir_fd=dir_fd)
                        raise
                    if not os.path.samestat(os.stat(candidate,dir_fd=dir_fd,follow_symlinks=False),previous):
                        raise ValueError('displaced state replaced')
                    os.unlink(candidate,dir_fd=dir_fd)
                finally:
                    with contextlib.suppress(FileNotFoundError):
                        if os.path.samestat(os.stat(candidate,dir_fd=dir_fd,follow_symlinks=False),os.fstat(tmp.fileno())):
                            os.unlink(candidate,dir_fd=dir_fd)
        publish(data,original)
        os.fsync(dir_fd)
        if operation == CORRECTION:
            plan.update(written=True, blocked=False, receipt_sha256=hashlib.sha256(receipt[1]).hexdigest())
            return json.dumps(plan, sort_keys=True)
        if operation == "block":
            try:
                validate_timeline(data,clock)
            except (TypeError,KeyError,ValueError,OverflowError):
                raise ValueError("STOP retained, incomplete incident history") from None
        return {'stop':'STOP. History and blocks retained.',
                'supervise':'SUPERVISED. Owner presence required.',
                'begin':'Reserved for one supervised action.',
                'end':'Ended. No automatic continuation.',
                'review-block':'Reviewed. STOP and block retained.',
                'block':'Blocked pending manual review.'}[operation]

class PrivateParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "STOP. Invalid journal arguments.\n")


if __name__ == '__main__':
    parser = PrivateParser(description=__doc__,allow_abbrev=False)
    parser.add_argument('operation', choices=['status','begin','end','block','stop','supervise','incidents','review-block',CORRECTION])
    parser.add_argument('actor', nargs='?', default='-')
    parser.add_argument('browser', nargs='?', choices=BROWSERS)
    parser.add_argument('action', nargs='?', choices=ACTIONS)
    parser.add_argument('--owner-approved',action='store_true')
    parser.add_argument("--incident",type=int)
    parser.add_argument("--reason",choices=REASONS)
    parser.add_argument("--source-class",choices=CLASSES)
    parser.add_argument("--outside-scope",action="store_true")
    parser.add_argument("--apply",metavar="PLAN_SHA256")
    args = parser.parse_args()
    if args.operation != "review-block" and any(v is not None for v in (args.incident,args.reason,args.source_class)):
        parser.error("details are only valid for review-block")
    if args.operation=='supervise' and (not args.owner_approved or args.actor=='-'):
        parser.error('Owner approval and ID required')
    if args.owner_approved and args.operation not in ('supervise','review-block',CORRECTION):
        parser.error('Invalid option')
    if args.operation in ('begin','end') and args.actor == '-':
        parser.error('Unique session ID required')
    try:
        print(update(ROOT/'.research-ui-guard', **vars(args)))
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as error:
        parser.exit(1, f'STOP. {error}')
