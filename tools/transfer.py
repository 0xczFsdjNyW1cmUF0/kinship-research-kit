"""Offline standalone verification of the frozen historical transfer, never a launch flag."""
from pathlib import Path, PurePosixPath
import hashlib,json,os,re,stat,sys,unicodedata

REQUIRED={'CONTINUE-PROMPT.txt','START-HERE.md','HANDOFF.md','verify-package.py'}

def unique(items):
    result=dict(items)
    if len(result)!=len(items):raise ValueError('duplicate key')
    return result

def stamp(info):
    return (info.st_dev,info.st_ino,info.st_mode,info.st_nlink,info.st_size,
            info.st_mtime_ns,info.st_ctime_ns)

def inventory(fd):
    found={}
    device=os.fstat(fd).st_dev
    def visit(directory,prefix):
        before=stamp(os.fstat(directory))
        found[prefix]=before
        for name in os.listdir(directory):
            rel=prefix+name
            info=os.stat(name,dir_fd=directory,follow_symlinks=False)
            if info.st_dev!=device:raise ValueError('mount')
            if stat.S_ISDIR(info.st_mode):
                child=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=directory)
                try:
                    if stamp(info)!=stamp(os.fstat(child)):raise ValueError('directory changed')
                    visit(child,rel+'/')
                finally:os.close(child)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink==1:
                found[rel]=stamp(info)
            else:raise ValueError('unsafe package entry')
        if stamp(os.fstat(directory))!=before:raise ValueError('unstable directory')
    visit(fd,'')
    return found

def checked_read(root_fd,entries,name,manifest=False):
    from contextlib import ExitStack
    with ExitStack() as stack:
        directory=root_fd
        prefix=''
        for part in name.split('/')[:-1]:
            directory=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=directory)
            stack.callback(os.close,directory)
            prefix+=part+'/'
            if stamp(os.fstat(directory))!=entries[prefix]:raise ValueError('directory changed')
        leaf=name.split('/')[-1]
        fd=os.open(leaf,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
        with os.fdopen(fd,'rb') as f:
            if stamp(os.fstat(fd))!=entries[name]:raise ValueError('file changed before read')
            result=f.read() if manifest else hashlib.file_digest(f,'sha256').hexdigest()
            if (stamp(os.fstat(fd))!=entries[name] or
                    stamp(os.stat(leaf,dir_fd=directory,follow_symlinks=False))!=entries[name]):
                raise ValueError('file changed during read')
            return result

def verify(root,pin):
    if root.is_symlink():raise ValueError('unsafe package root')
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        entries=inventory(fd)
        result=check_manifest(fd,entries,pin)
        if inventory(fd)!=entries or stamp(root.lstat())!=entries['']:
            raise ValueError('package changed during verification')
        return result
    finally:os.close(fd)

def check_manifest(fd,entries,pin):
    if 'MANIFEST.json' not in entries:raise ValueError('missing manifest')
    raw=checked_read(fd,entries,'MANIFEST.json',manifest=True)
    if hashlib.sha256(raw).hexdigest()!=pin:raise ValueError('unknown manifest digest')
    manifest=json.loads(raw,object_pairs_hook=unique)
    rows=manifest.get('files') if isinstance(manifest,dict) else None
    if not isinstance(rows,list) or not rows:raise ValueError('empty manifest')
    expected={}
    keys=set()
    for item in rows:
        if not isinstance(item,dict):raise ValueError('invalid record')
        name=item.get('path')
        if not isinstance(name,str) or not name or '\\' in name or ':' in name or '\0' in name:raise ValueError('invalid path')
        rel=PurePosixPath(name)
        key=unicodedata.normalize('NFD',name).casefold()
        if (not rel.parts or rel.is_absolute() or '..' in rel.parts or str(rel)!=name
                or key in keys or key=='manifest.json'):raise ValueError('unsafe or duplicate path')
        if type(item.get('bytes'))!=int or item['bytes']<0 or not re.fullmatch('[a-f0-9]{64}',str(item.get('sha256',''))):
            raise ValueError('invalid metadata')
        keys.add(key)
        expected[name]=item
    if not REQUIRED.issubset(expected):raise ValueError('incomplete package')
    actual={k for k in entries if k and not k.endswith('/') and k!='MANIFEST.json'}
    bad=[{'path':x,'error':'unexpected' if x in actual else 'missing'} for x in sorted(actual.symmetric_difference(expected))]
    checked=0
    for k in sorted(actual.intersection(expected)):
        item=expected[k]
        digest=checked_read(fd,entries,k)
        checked+=1
        if entries[k][4]!=item['bytes'] or digest!=item['sha256']:
            bad.append({'path':k,'error':'size_or_hash_mismatch'})
    return dict(checked=checked,errors=bad,result='FAIL' if bad else 'PASS')

