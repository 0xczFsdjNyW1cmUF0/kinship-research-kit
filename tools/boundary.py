"""Common checks for local data paths, registers and terminal output."""
import csv
import io
import json
import re
import os
from pathlib import Path
import stat
import runpy
import sys
import unicodedata

windows = runpy.run_path(str(Path(__file__).with_name("windows_fs.py"))) if os.name == "nt" else None

# These are sealed cross-case copies. Only a current register pin grants access.
RECOVERY_BUNDLE = re.compile(r"recovered-[0-9a-f]{64}",re.I)

POLICIES = ("AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "CLAUDE.local.md", "GEMINI.md",
            "AGENT.md", "INSTRUCTIONS.md", "COPILOT-INSTRUCTIONS.md", "SKILL.md", "SECURITY.md",
            "SYSTEM.md", "PROMPT.md", ".cursorrules", ".windsurfrules",
            ".github/copilot-instructions.md", ".claude/CLAUDE.md")
POLICY_NAMES = frozenset(key.rsplit("/",1)[-1].casefold() for key in POLICIES) | {
    "network-control.md", "autonomous-research.md"}

FIELDS = {"people":"person_id preferred_label",
          "relations":"relationship_id person_a_id person_b_id relationship_type",
          "history":"claim_id seq text",
          "requests":"event_id request_id institution question event_type status",
          "log":"search_id timestamp target_person_ids research_goal result_status artifact_ids",
          "search":"search_id performed_at topic relevant_ids result_summary",
          "claims":"claim_id subject_person_ids claim_text status confidence artifact_ids contradicting_artifact_ids",
          "artifacts":"artifact_id source_title archival_reference record_date person_ids status"}


def location(root):
    root=Path(root)
    if windows:
        windows["local_path"](root)
    if root.resolve()!=root:
        raise ValueError("use a canonical data path")
    for p in (root,*root.parents):
        if p.name.casefold() in (".research-ui-guard",".sector-pace",".git"):
            raise ValueError("reserved control directory")
        try:
            (p/".git").lstat()
        except FileNotFoundError:
            continue
        raise ValueError("keep private data outside Git")


def restricted(info):
    if (info.st_uid!=os.getuid() or info.st_mode & 0o077
            or not stat.S_ISREG(info.st_mode) or info.st_nlink!=1):
        raise ValueError("private owner-only regular file required")


def write_child(parent,identity,name,data):
    """Create one new basename in a previously checked private directory."""
    if not name or Path(name).name!=name or name in (".","..") or "\\" in name or ":" in name:
        raise ValueError("invalid output name")
    if windows:
        with windows["locked_directory"](parent) as state:
            if not os.path.samestat(identity,state):
                raise ValueError("changed destination")
            with (parent/name).open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            return windows["private"](parent/name)
    directory = os.open(parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        state = os.fstat(directory)
        if (not os.path.samestat(identity,state) or state.st_uid!=os.getuid()
                or state.st_mode & 0o077 or not stat.S_ISDIR(state.st_mode)):
            raise ValueError("changed destination")
        flags = os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW
        with os.fdopen(os.open(name,flags,0o600,dir_fd=directory),"wb") as stream:
            restricted(os.fstat(stream.fileno()))
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            current = os.stat(name,dir_fd=directory,follow_symlinks=False)
            restricted(current)
            if not os.path.samestat(current,os.fstat(stream.fileno())):
                raise ValueError("changed output")
            return current
    finally:
        os.close(directory)


def check_quotes(text):
    # The standard reader permits a literal quote inside an unquoted field.
    state="start"
    for char in text:
        if state=="quoted":
            if char=='"':
                state="closed"
        elif char in ",\r\n":
            state="start"
        elif char=='"':
            if state=="plain":
                raise ValueError("quote inside unquoted field")
            state="quoted"
        elif state=="closed":
            raise ValueError("data after closing quote")
        else:
            state="plain"
    if state=="quoted":
        raise ValueError("unterminated quoted field")


def read_private(path, *, limit=None):
    def bounded(stream):
        if limit is None:
            return stream.read()
        if os.fstat(stream.fileno()).st_size>limit:
            raise ValueError("input too large")
        data = stream.read(limit+1)
        if len(data)>limit:
            raise ValueError("input too large")
        return data

    if windows:
        with windows["locked_file"](path) as stream:
            return bounded(stream)
    before=path.lstat()
    restricted(before)
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as stream:
        info=os.fstat(stream.fileno())
        restricted(info)
        if not os.path.samestat(before,info):
            raise ValueError("input replaced")
        data=bounded(stream)
        after=path.lstat()
        restricted(after)
        if not os.path.samestat(after,info) or after.st_ctime_ns!=info.st_ctime_ns:
            raise ValueError("input changed")
        return data


def csv_cells(raw):
    """Split validated CSV without changing BOM, quoting, blank lines or line endings."""
    start = i = 0
    quoted = False
    row = []
    while i < len(raw):
        b = raw[i]
        if b == 34:
            quoted = not quoted
        if not quoted and b in (44, 13, 10):
            row.append(raw[start:i])
            if b != 44:
                end = i + 1 + (raw[i:i+2] == b"\r\n")
                yield row, raw[i:end]
                row = []
                i = end - 1
            start = i + 1
        i += 1
    if row or start < len(raw):
        yield row + [raw[start:]], b""


def register_records(kind,data):
    fields=FIELDS[kind].split()
    try:
        text=data.decode("utf-8-sig")
        check_quotes(text)
        reader=csv.DictReader(io.StringIO(text,newline=""),strict=True)
        headers=reader.fieldnames or []
        names=[x.strip().casefold() for x in headers]
        if (not set(fields).issubset(headers) or len(names)!=len(set(names))
                or not all(names) or any("\0" in name for name in names)):
            raise ValueError(kind+" invalid header")
        for row in reader:
            if None in row or any(v is None or "\0" in v for v in row.values()):
                raise ValueError(f"{kind} malformed row {reader.line_num}")
            yield reader.line_num, row
    except (csv.Error,UnicodeError) as exc:
        raise ValueError(kind+" invalid CSV") from exc


def register_rows(kind, data):
    fields = FIELDS[kind].split()
    for number, row in register_records(kind, data):
        yield number, row[fields[0]], " ".join(row[k] for k in fields)


def safe(text, *, json_output=False):
    if text.isprintable():
        return text
    # Long search replies repeat the same characters across many lines.
    # Classify each distinct character once, then replace only controls.
    controls = {c for c in set(text) if unicodedata.category(c) in ("Cc","Cf","Cs")}
    if not json_output:
        controls.difference_update("\n\t")
    if not controls:
        return text
    encode = json.dumps if json_output else ascii
    escapes = {c:encode(c)[1:-1] for c in controls}
    return re.sub("[" + re.escape("".join(sorted(controls))) + "]",
                  lambda match: escapes[match[0]], text)


class Terminal:
    def __init__(self, stream):
        self.stream=stream

    def write(self, text):
        self.stream.write(safe(text))
        return len(text)

    def __getattr__(self,key):
        return getattr(self.stream,key)


def protect_output():
    sys.stdout=Terminal(sys.stdout)
    sys.stderr=Terminal(sys.stderr)


def _check_name(name, reserved, expected):
    key = name.casefold()
    if key == ".git":
        raise ValueError("nested repository in private workspace")
    if key in reserved and name != key:
        raise ValueError("noncanonical managed filename")
    if expected and key in expected and name != expected[key]:
        raise ValueError("noncanonical workspace directory")


class ScanChanged(ValueError):
    """A membership change is a stop, even in a nominally temporary directory."""
    code = "workspace_changed_during_scan"

    def __init__(self, work_tmp=False):
        self.area = "work_tmp" if work_tmp else "workspace"
        self.next_action = "pause_writers_and_review_changes"
        hint = "pause writers and review changes"
        if work_tmp:
            hint += ". For new disposable files outside the workspace use store scratch NEW --json"
        super().__init__(f"directory changed during scan ({self.code} area={self.area}). {hint}")

    def report(self, revision=None):
        failure = dict(schema=1, revision=revision, state="incomplete", manifest=None,
                       error=self.code, area=self.area, next_action=self.next_action)
        if self.area=="work_tmp":
            failure["scratch_argv"] = ["store","scratch","NEW","--json"]
        return failure


def _check_tree(root, expected, managed, root_info):
    """Stream every entry on POSIX. Pin ancestors and never follow a child link."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    by_name = {path.name: names for path, names in managed.items()}

    def visit(parent, name, inode, reserved, top, work_tmp=False):
        try:
            fd = os.open(name, flags, dir_fd=parent)
        except FileNotFoundError:
            raise ScanChanged(work_tmp) from None
        try:
            info = os.fstat(fd)
            if info.st_dev != root_info.st_dev:
                raise ValueError("nested mount in private workspace")
            if info.st_ino != inode:
                raise ValueError("directory replaced during scan")
            # Close the iterator before descent. Only the pinned directory
            # descriptor and child names are retained for each ancestor.
            children = []
            with os.scandir(fd) as entries:
                for entry in entries:
                    _check_name(entry.name, reserved, top)
                    if entry.is_dir(follow_symlinks=False):
                        children.append((entry.name, entry.inode()))
            for child, child_inode in children:
                child_names = by_name.get(child, ()) if top else ()
                visit(fd, child, child_inode, child_names, None,
                      work_tmp or (top is not None and child.casefold()=="work-tmp"))
            current = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if not os.path.samestat(info, current):
                raise ValueError("directory replaced during scan")
            if info.st_mtime_ns != current.st_mtime_ns or info.st_ctime_ns != current.st_ctime_ns:
                raise ScanChanged(work_tmp)
        except FileNotFoundError:
            raise ScanChanged(work_tmp) from None
        finally:
            os.close(fd)

    try:
        visit(None, root, root_info.st_ino, (), expected)
    except RecursionError as exc:
        raise ValueError("workspace nesting too deep") from exc


def workspace(root, scan=None):
    """Refuse nested repositories as well as a workspace inside a repository."""
    try:
        return _workspace(root,scan)
    except FileNotFoundError as error:
        if not error.filename or not Path(error.filename).is_relative_to(root):
            raise
        parts = Path(error.filename).relative_to(root).parts
        raise ScanChanged(bool(parts and parts[0].casefold()=="work-tmp")) from None


def _workspace(root, scan):
    location(root)
    if not root.exists():
        return
    expected={n.casefold():n for n in (".research-archive",".research-store",
                                        ".local-index",".toolkit-v1","registers","library")}
    managed={root/".research-archive":{"markdown-initial.zip"},
             root/".research-store":{"research.sqlite"},
             root/".local-index":{"catalog.sqlite"}}
    for parent,names in managed.items():
        names.update(n+s for n in tuple(names) if n.endswith(".sqlite")
                     for s in ("-wal","-shm","-journal"))
    root_info = root.stat()
    if scan is None and not windows:
        return _check_tree(root, expected, managed, root_info)
    device = root_info.st_dev
    def fail(err):
        if (scan is None or isinstance(err,FileNotFoundError)
                or not err.filename or not Path(err.filename).is_relative_to(root)):
            raise err
        scan["issues"][Path(err.filename).relative_to(root).as_posix()] = "unreadable"

    for parent,dirs,files in os.walk(root,onerror=fail,followlinks=False):
        base=Path(parent)
        if scan is not None:
            current = base.lstat()
            previous = scan["directories"].setdefault(base, current)
            if not os.path.samestat(previous, current) or not stat.S_ISDIR(current.st_mode):
                raise ValueError("directory replaced during scan")
            # os.walk supplies one component at a time. Compute the common
            # relative prefix once, retaining the exact on-disk spellings.
            prefix = "" if base == root else base.relative_to(root).as_posix()+"/"
            scan["files"].update(prefix+name for name in files)
            if base != root/".research-store":
                scan.setdefault("names", {})[base] = set(dirs + files)
        reserved = managed.get(base, ())
        top = expected if base == root else None
        for name in (*dirs,*files):
            if windows:
                windows["check_key"](name)
                try:
                    windows["reject_reparse"]((base/name).lstat())
                except ValueError:
                    if scan is None or base/name in managed or base in managed:
                        raise
                    key = (base/name).relative_to(root).as_posix()
                    scan["issues"][key] = "unsafe"
                    scan["files"].discard(key)
                    if name in dirs:
                        dirs.remove(name)
            _check_name(name, reserved, top)
        for name in tuple(dirs):
            child=base/name
            if scan is not None:
                key = child.relative_to(root).as_posix()
                try:
                    info = child.lstat()
                    if windows:
                        windows["private"](child, directory=True)
                    elif (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                          or info.st_mode & 0o077):
                        raise ValueError("unsafe directory")
                    scan["directories"][child] = info
                except (ValueError, OSError) as exc:
                    if child in managed or isinstance(exc,FileNotFoundError):
                        raise
                    dirs.remove(name)
                    scan["issues"][key] = "unsafe" if isinstance(exc, ValueError) else "unreadable"
                    continue
            if not child.is_symlink() and child.stat().st_dev!=device:
                raise ValueError("nested mount in private workspace")


SEARCH_HEADER = ("search_id performed_at topic databases query_description hits "
                 "relevant_ids result_summary next_action files").split()


def normalize_search(data):
    """Opt-in conversion only. Never infer a new relationship or change a source ID."""
    import json
    text = data.decode("utf-8-sig")
    check_quotes(text)
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(SEARCH_HEADER + ["migration_row", "migration_status", "legacy_status",
                                     "capture_note", "original_columns_json"])
    try:
        if next(reader, None) != SEARCH_HEADER:
            raise ValueError("unexpected legacy search header")
        for i, row in enumerate(reader, 1):
            if not row or not row[0].strip() or any("\0" in x for x in row):
                raise ValueError(f"invalid search row {i}")
            status = note = ""
            if len(row) == 10:
                shape, values = "standard", row
            elif (len(row) == 6 and row[4] in {"closed-negative", "closed-positive",
                    "closed-partial", "closed-no-access", "awaiting-owner", "awaiting-retry"}
                    and row[5].startswith(("https://", "http://"))):
                shape, status = "summary_status_url", row[4]
                values = row[:3] + [row[5], "", "", "", row[3], "", ""]
            elif (len(row) == 9 and row[3] and row[4].isascii() and row[4].isdigit()
                  and not row[5] and row[6] and row[8]):
                shape = "inferred_missing_query"
                values = row[:4] + [""] + row[4:]
            elif (len(row) == 12 and "(" in row[9] and ")" in row[11]
                  and all(x.startswith(" ") for x in row[10:])):
                shape = "file_list"
                values = row[:9] + [",".join(row[9:])]
            elif (len(row) == 22 and row[4] == "search-log" and row[5] and row[12]
                  and row[13:16] == ["agent-capture", "direct", "ocr-sweep"]
                  and row[21] == "reviewed"):
                shape, status, note = "capture_metadata", row[21], row[3]
                values = row[:3] + [row[5], "", "", "", row[12], "", ""]
            else:
                raise ValueError(f"unknown search layout at row {i}")
            writer.writerow(values + [i, shape, status, note, json.dumps(row, ensure_ascii=False)])
    except csv.Error as exc:
        raise ValueError("invalid legacy CSV") from exc
    result = stream.getvalue().encode()
    if not sum(1 for _ in register_rows("search", result)):
        raise ValueError("empty legacy search register")
    return result
