"""Conservative cleanup for genealogy. Dry run by default."""
import argparse, fcntl, os, shutil, stat, subprocess, time
from pathlib import Path
from importlib.util import source_from_cache


GIB = 1024**3

def candidates(base, now):
    if base.is_symlink() or not base.is_dir():
        return
    for folder, dirs, names in os.walk(base, followlinks=False):
        root = Path(folder)
        dirs[:] = [d for d in dirs if not d.startswith('.') and d not in
                   ('originals', 'backups', 'gedcom-working', 'documents-download')]
        for name in names:
            p = root / name
            if root.name == '__pycache__' and name.endswith('.pyc'):
                try:
                    src = Path(source_from_cache(str(p)))
                except ValueError:
                    continue
                if not src.is_file() or src.is_symlink():
                    continue
                age = 86400
            elif root == base / 'discard' and name.endswith('.ready'):
                age = 3600
            else:
                continue
            try:
                s = p.lstat()
            except FileNotFoundError:
                continue
            if (stat.S_ISREG(s.st_mode) and s.st_uid == os.getuid() and s.st_nlink == 1
                    and now - max(s.st_mtime,s.st_ctime) >= age):
                yield p, s

def clean(base, apply):
    count = size = 0
    for p,s in candidates(base, time.time()):
        if apply:
            binary=next((x for x in ('/usr/sbin/lsof','/usr/bin/lsof') if Path(x).is_file()),None)
            if not binary:raise ValueError("lsof unavailable")
            check = subprocess.run([binary,'-nP','-t',str(p)],capture_output=True,timeout=10)
            if check.returncode != 1 or check.stderr or check.stdout:
                continue
            try:
                t = p.lstat()
                if (p.resolve()!=p or not os.path.samestat(s,t)
                        or t.st_ctime_ns!=s.st_ctime_ns or t.st_size!=s.st_size):
                    continue
                p.unlink()
            except FileNotFoundError:
                continue
        count += 1
        size += s.st_size
    return count, size

def run(root,args):
    if args not in ([],["--apply"]):
        raise ValueError("disk [--apply]")
    base=root/"work-tmp"
    if base.is_symlink() or base.resolve()!=base or (base.exists() and base.stat().st_dev!=root.stat().st_dev):
        raise ValueError("unsafe temporary directory")
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
        count,size=clean(base,bool(args))
        free=shutil.disk_usage(root).free
        print("removed" if args else "eligible",count,"bytes",size,"free_GiB",round(free/GIB,2),
              "TEXT_ONLY" if free<3*GIB else "SMALL_BATCH" if free<5*GIB else "OK")
    finally:
        os.close(fd)
