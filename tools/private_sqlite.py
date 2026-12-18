"""Filesystem boundary shared by isolated (-I) offline tools."""
import os
if os.name == "posix":
    import fcntl
import runpy
from contextlib import contextmanager
import sqlite3
import stat
from pathlib import Path

windows = runpy.run_path(str(Path(__file__).with_name("windows_fs.py"))) if os.name == "nt" else None


def check_family(path, creating=False):
    """Reject ambiguous files before SQLite can open a journal, even for mode=ro."""
    if not path.is_absolute() or path.parent.resolve(strict=True)!=path.parent:
        raise ValueError('unsafe SQLite directory path')
    directory=path.parent.lstat()
    if windows:
        windows["private"](path.parent, directory=True)
    elif (not stat.S_ISDIR(directory.st_mode) or directory.st_uid!=os.getuid()
            or directory.st_mode&0o077):
        raise ValueError('private SQLite directory required')
    main=None
    for suffix in ('','-wal','-shm','-journal'):
        item=Path(str(path)+suffix)
        try:
            info=item.lstat()
        except FileNotFoundError:
            continue
        if windows:
            windows["private"](item)
        elif (not stat.S_ISREG(info.st_mode) or info.st_dev!=directory.st_dev
                or info.st_uid!=os.getuid() or info.st_nlink!=1 or info.st_mode&0o077):
            raise ValueError('unsafe SQLite file '+item.name)
        if suffix and main is None:
            raise ValueError('orphan SQLite sidecar')
        if not suffix:
            main=info
    if main is None and not creating:
        raise ValueError('missing SQLite database')
    return directory,main

class PrivateCursor(sqlite3.Cursor):
    def execute(self,*args,**kwargs):
        self.connection.before_statement()
        return super().execute(*args,**kwargs)
    def executemany(self,*args,**kwargs):
        self.connection.before_statement()
        return super().executemany(*args,**kwargs)
    def executescript(self,*args,**kwargs):
        self.connection.check_paths()
        return super().executescript(*args,**kwargs)

class PrivateConnection(sqlite3.Connection):
    """Project SQL entry points. SQLite still manages transaction locks."""
    def check_paths(self):
        directory,main=check_family(self.path)
        if not os.path.samestat(directory,self.directory) or not os.path.samestat(main,self.main):
            raise ValueError('SQLite path changed')
        for side,identity in self.pinned.items():
            if not os.path.samestat(side.lstat(),identity):
                raise ValueError('SQLite sidecar replaced')

    def before_statement(self):
        self.check_paths()

    def cursor(self,factory=PrivateCursor):
        if factory is not PrivateCursor:
            raise ValueError('private cursor required')
        return super().cursor(factory)

    def execute(self,*args,**kwargs):
        return self.cursor().execute(*args,**kwargs)

    def executemany(self,*args,**kwargs):
        return self.cursor().executemany(*args,**kwargs)

    def executescript(self,*args,**kwargs):
        return self.cursor().executescript(*args,**kwargs)

    def backup(self,target,**kwargs):
        self.check_paths()
        if hasattr(target,'check_paths'):
            target.check_paths()
        return super().backup(target,**kwargs)

@contextmanager
def directory_lock(path,directory):
    if windows:
        with windows["directory_lock"](path, directory):
            yield
        return
    fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        if not os.path.samestat(directory,os.fstat(fd)):
            raise ValueError('SQLite directory changed')
        fcntl.flock(fd,fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)

def open_private_db(path,mode):
    if mode not in ('ro','rw','rwc'):
        raise ValueError('invalid SQLite access mode')
    directory,main=check_family(path,mode=='rwc')
    with directory_lock(path,directory):
        folder,current=check_family(path,mode=='rwc')
        if not os.path.samestat(directory,folder) or (main and (not current or not os.path.samestat(main,current))):
            raise ValueError('SQLite path changed')
        if current is None:
            fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|(os.O_BINARY if windows else os.O_NOFOLLOW),0o600)
            try:
                current=os.fstat(fd)
            finally:
                os.close(fd)
        if windows:
            windows["private"](path)
        uri=path.as_uri()+('?mode=ro' if mode=='ro' else '?mode=rw')
        db=sqlite3.connect(uri,timeout=30,uri=True,factory=PrivateConnection)
        try:
            db.path,db.directory,db.main,db.pinned=path,directory,current,{}
            db.execute('pragma trusted_schema=off')
            # Force the pager to open the WAL before a connection leaves this boundary.
            db.execute('select count(*) from sqlite_schema').fetchone()
            db.check_paths()
            if db.execute('pragma journal_mode').fetchone()[0]=='wal':
                for suffix in ('-wal','-shm'):
                    side=Path(str(path)+suffix)
                    db.pinned[side]=side.lstat()
            db.check_paths()
            return db
        except BaseException:
            db.close()
            raise
