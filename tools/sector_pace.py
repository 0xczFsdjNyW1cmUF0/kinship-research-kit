"""Offline interlock for supervised UI actions. No browser, URL, DNS or network access."""
import argparse
import contextlib
import datetime
import fcntl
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

def update(folder, operation, actor, browser=None, action=None, now=None, *, owner_approved=False, incident=None, reason=None, source_class=None):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', actor):
        raise ValueError('Use an anonymous actor ID')
    directory=folder.lstat()
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid!=os.getuid() or directory.st_mode&0o077:
        raise ValueError('unsafe state directory')
    dir_fd=os.open(folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        if not os.path.samestat(directory,os.fstat(dir_fd)):
            raise ValueError('state directory changed')
        return _locked_update(folder,operation,actor,browser,action,now,directory,dir_fd,owner_approved,incident,reason,source_class)
    finally:
        os.close(dir_fd)

def _locked_update(folder,operation,actor,browser,action,now,directory,dir_fd,owner_approved,incident,reason,source_class):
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
        with os.fdopen(os.open('state.json',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=dir_fd),'r') as src:
            check_regular(path,os.fstat(src.fileno()))
            original_text=src.read()
            data=json.loads(original_text,object_pairs_hook=unique_keys)
        def unchanged(expected):
            if not os.path.samestat(directory,folder.lstat()):
                raise ValueError('state directory changed')
            check_regular(lock_path,lock_info)
            current=check_regular(path,expected)
            if (current.st_size,current.st_mtime_ns)!=(expected.st_size,expected.st_mtime_ns):
                raise ValueError('state changed')
            if expected is original and current.st_ctime_ns!=original.st_ctime_ns:
                raise ValueError('concurrent state update')
        unchanged(original)
        if not isinstance(data['events'], list) or not isinstance(data['blocked'], bool):
            raise ValueError('Invalid journal')
        active, history = data['active'], data['events']
        if operation not in ('block','stop'):
            validate_timeline(data,clock)
        if operation == 'status':
            return 'Mode %s blocked %s active %s' % (data['mode'], data['blocked'], bool(active))
        if operation == "incidents":
            return json.dumps(incident_report(data, clock),sort_keys=True)
        if operation == 'block':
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
                        with os.fdopen(os.open(candidate,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=dir_fd),'r') as prior:
                            if not os.path.samestat(os.fstat(prior.fileno()),previous) or prior.read()!=original_text:
                                raise ValueError('concurrent state edit')
                        tmp.seek(0)
                        if tmp.read()!=payload:
                            raise ValueError('invalid published state')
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
                                with os.fdopen(os.open(candidate,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=dir_fd),'r') as prior:
                                    if os.path.samestat(os.fstat(prior.fileno()),previous) and prior.read()==original_text:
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
    parser.add_argument('operation', choices=['status','begin','end','block','stop','supervise','incidents','review-block'])
    parser.add_argument('actor', nargs='?', default='-')
    parser.add_argument('browser', nargs='?', choices=BROWSERS)
    parser.add_argument('action', nargs='?', choices=ACTIONS)
    parser.add_argument('--owner-approved',action='store_true')
    parser.add_argument("--incident",type=int)
    parser.add_argument("--reason",choices=REASONS)
    parser.add_argument("--source-class",choices=CLASSES)
    args = parser.parse_args()
    if args.operation != "review-block" and any(v is not None for v in (args.incident,args.reason,args.source_class)):
        parser.error("details are only valid for review-block")
    if args.operation=='supervise' and (not args.owner_approved or args.actor=='-'):
        parser.error('Owner approval and ID required')
    if args.owner_approved and args.operation not in ('supervise','review-block'):
        parser.error('Invalid option')
    if args.operation in ('begin','end') and args.actor == '-':
        parser.error('Unique session ID required')
    try:
        print(update(ROOT/'.research-ui-guard', **vars(args)))
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as error:
        parser.exit(1, f'STOP. {error}')
