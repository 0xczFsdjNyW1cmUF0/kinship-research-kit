"""Experimental native Windows boundary. No permission-changing fallback."""
from contextlib import contextmanager, ExitStack
from pathlib import Path
import os
import re
import stat
import sys


def check_key(key):
    """Only unambiguous slash-separated keys can move between platforms."""
    parts = key.split("/")
    for part in parts:
        stem = part.split(".", 1)[0].rstrip(" ").upper()
        if (not part or part.endswith((" ", "."))
                or re.search(r'[<>:"\\|?*\x00-\x1f]', part)
                or re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]", stem)):
            raise ValueError("unsafe Windows file name")
    return tuple(parts)


if os.name == "nt":
    if sys.version_info < (3, 13):
        raise SystemExit("STOP: native Windows requires Python 3.13+ for private directory creation")
    try:
        import ctypes
        import msvcrt
        import pywintypes
        import win32api
        import win32event
        import win32file
        import win32security as security
    except ImportError:
        raise SystemExit("STOP: install pywin32 in the trusted Python environment")
    token = security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    try:
        current = security.ConvertSidToStringSid(
            security.GetTokenInformation(token, security.TokenUser)[0])
    finally:
        token.Close()


def input_identity(info):
    """Use only fields with the same meaning on a Windows path and handle."""
    # CPython 3.13 can report CreationTime as path ctime and ChangeTime
    # as handle ctime. Compare creation across APIs and ctime within each.
    return (info.st_dev,info.st_ino,info.st_mode,info.st_nlink,info.st_size,
            info.st_mtime_ns,info.st_birthtime_ns)


def local_path(path):
    if not re.fullmatch(r"[a-zA-Z]:", path.drive) or not path.is_absolute():
        raise ValueError("local absolute Windows path required")
    if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(path.anchor)) != 3:
        raise ValueError("fixed local drive required")
    if path.parts[1:]:
        check_key("/".join(path.parts[1:]))
    for p in (*reversed(path.parents), path):
        try:
            info = p.lstat()
        except FileNotFoundError:
            break
        reject_reparse(info)


def reject_reparse(info):
    if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("junctions, cloud placeholders and links are unsupported")


def private(path, directory=False):
    """Require the current user as owner; allow only user, SYSTEM and admins."""
    info = path.lstat()
    reject_reparse(info)
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("private directory required")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("single-link regular file required")
    try:
        sd = security.GetFileSecurity(str(path), security.OWNER_SECURITY_INFORMATION |
                                      security.DACL_SECURITY_INFORMATION)
        acl = sd.GetSecurityDescriptorDacl()
        if security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner()) != current or acl is None:
            raise ValueError("private Windows owner and DACL required")
        for idx in range(acl.GetAceCount()):
            (kind, flags), mask, sid = acl.GetAce(idx)
            if kind == 1:  # ACCESS_DENIED_ACE
                continue
            if kind != 0 or security.ConvertSidToStringSid(sid) not in {
                    # OWNER RIGHTS resolves to the current user after the owner check above.
                    current, "S-1-3-4", "S-1-5-18", "S-1-5-32-544"}:
                raise ValueError("private Windows ACL required; use a new local private directory")
    except pywintypes.error as exc:
        raise ValueError("Windows ACL check failed") from exc
    if not os.path.samestat(info, path.lstat()):
        raise ValueError("private path changed")
    return info


@contextmanager
def locked_directory(path):
    """Keep ancestors and a private directory open without delete sharing."""
    local_path(path)
    with ExitStack() as stack:
        try:
            for parent in (*reversed(path.parents),path):
                handle = win32file.CreateFile(str(parent), 0, 3, None, 3,
                                              0x02000000 | 0x00200000, None)
                stack.callback(handle.Close)
                reject_reparse(parent.lstat())
            before = private(path,directory=True)
            yield before
            if not os.path.samestat(before,private(path,directory=True)):
                raise ValueError("private directory replaced")
        except pywintypes.error as exc:
            raise ValueError("cannot pin Windows directory") from exc


@contextmanager
def locked_file(path):
    """Pin each private directory against renames and deny writes while reading."""
    local_path(path)
    with locked_directory(path.parent), ExitStack() as stack:
        try:
            before = private(path)
            handle = win32file.CreateFile(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
            fd = msvcrt.open_osfhandle(handle.Detach(), os.O_RDONLY | os.O_BINARY)
            stream = stack.enter_context(os.fdopen(fd, "rb"))
            if not os.path.samestat(before, os.fstat(fd)):
                raise ValueError("private input replaced")
            yield stream
            after = private(path)
            if (not os.path.samestat(before, after) or before.st_size != after.st_size
                    or before.st_mtime_ns != after.st_mtime_ns):
                raise ValueError("private input changed")
        except pywintypes.error as exc:
            raise ValueError("cannot pin Windows input") from exc


def read(root, key, *, limit=None):
    parts = check_key(key)
    path = root
    for part in parts:
        private(path, directory=True)
        if part not in os.listdir(path):
            raise ValueError("missing or noncanonical input")
        path = path/part
    with locked_file(path) as stream:
        if limit is None:
            return stream.read()
        if os.fstat(stream.fileno()).st_size > limit:
            raise ValueError("input too large")
        raw = stream.read(limit+1)
        if len(raw) > limit:
            raise ValueError("input too large")
        return raw


@contextmanager
def directory_lock(path, expected):
    """Serialize open/create within the directory; SQLite owns database locks."""
    name = f"Local\\KRK-{expected.st_dev}-{expected.st_ino}"
    try:
        mutex = win32event.CreateMutex(None, False, name)
        try:
            status = win32event.WaitForSingleObject(mutex, 30000)
            if status not in (0, 128):
                raise ValueError("database directory busy")
            try:
                if status or not os.path.samestat(private(path.parent, directory=True), expected):
                    raise ValueError("abandoned lock or directory replaced")
                yield
            finally:
                win32event.ReleaseMutex(mutex)
        finally:
            mutex.Close()
    except pywintypes.error as exc:
        raise ValueError("Windows database lock failed") from exc
