"""Explicit, read-only discovery in closed Kit snapshots and local ZIPs."""
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import struct
import zipfile
import zlib


MIB = 1024**2
ZIP_LIMIT = 128 * MIB
MEMBER_LIMIT = 32 * MIB
TOTAL_LIMIT = 384 * MIB
SNAPSHOT_LIMIT = 384 * MIB
TEXT = {".md", ".markdown", ".txt"}
MEDIA = {".pdf", ".jpg", ".jpeg", ".tif", ".tiff", ".png"}
HASH = re.compile("[0-9a-f]{64}")
NAME_START = re.compile(r"(?<![\w.\u0300-\u036f-])")


def require(ok, message="invalid or incomplete recovery source"):
    if not ok:
        raise ValueError(message)


def source(r, app, name, pin):
    """No discovery by path from CSV or archive metadata."""
    require(isinstance(pin, str) and HASH.fullmatch(pin), "review the archive digest first")
    path = Path(name)
    if path.is_absolute():
        path = app.load("materials", r.ROOT).external(name, r, app)
        require(not app.load("skill_changes", r.ROOT).protected_output(path, app))
    else:
        require(path.as_posix() == name and len(path.parts) == 2 and path.parent.name == r.ARCH.name
                and not path.name.startswith(".") and "\\" not in name and ":" not in name)
        app.check_folder(r.ARCH)
        require(path.name in os.listdir(r.ARCH))
        path = r.ROOT / path
    require(path.suffix.casefold() in {".zip", ".sqlite"} and path.resolve(strict=True) == path)
    return path


def allowed_member(r, app):
    intake = app.load("intake", r.ROOT)
    allowed = intake.document_filter(r, app, app.load("local_index", r.ROOT), app.load("onboard_move", r.ROOT))

    def eligible(key):
        path = Path(key)
        if (not key or key != path.as_posix() or path.is_absolute() or len(key) > 4096
                or "\\" in key or ":" in key or not key.isprintable()
                or path.name.casefold() == "continue-prompt.txt"
                or path.suffix.casefold() not in TEXT | MEDIA or not allowed(key)):
            return False
        try:
            r.events["text"](key, r.UNSAFE_CARD)
            return True
        except ValueError:
            return False
    return eligible


def zip_entries(raw, r, eligible, stats):
    # Bound central-directory allocation before ZipFile parses member names.
    pos = raw.rfind(b"PK\x05\x06", max(0, len(raw)-65557))
    require(pos >= 0 and pos+22 <= len(raw))
    disk, start, here, total, length, offset, comment = struct.unpack_from("<4H2LH", raw, pos+4)
    require(not disk and not start and here == total <= 32768 and length <= 16*MIB
            and offset+length == pos and pos+22+comment == len(raw), "unsupported ZIP directory")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        require(len(z.infolist()) == total)
        known = set()
        remaining = TOTAL_LIMIT
        for info in z.infolist():
            name = info.orig_filename
            key = name.removesuffix("/")
            path = Path(key)
            mode = info.external_attr >> 16
            require(key and name == info.filename and not path.is_absolute() and path.as_posix() == key
                    and ".." not in path.parts and "\\" not in key and ":" not in key
                    and stat.S_IFMT(mode) in (0, stat.S_IFREG, stat.S_IFDIR)
                    and not info.flag_bits & 1 and r.canonical(key) not in known, "unsafe ZIP member")
            known.add(r.canonical(key))
            if info.is_dir():
                continue
            stats["members"] += 1
            if (not eligible(key) or not info.file_size or info.file_size > MEMBER_LIMIT
                    or info.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)
                    or info.file_size > max(65536, 300 * info.compress_size)):
                stats["skipped"] += 1
                continue
            require(info.file_size <= remaining, "ZIP expansion limit")
            remaining -= info.file_size
            with z.open(info) as stream:
                raw_member = stream.read(info.file_size+1)
            require(len(raw_member) == info.file_size and zlib.crc32(raw_member) == info.CRC)
            yield key, raw_member, None


def snapshot_stamp(path, pin, r):
    # SQLite must never create a WAL or make a partial backup look current.
    _, info = r._sqlite_guard["check_family"](path)
    require(info.st_size <= SNAPSHOT_LIMIT, "snapshot exceeds the local recovery budget")
    require(not any(os.path.lexists(str(path)+suffix) for suffix in ("-wal", "-shm", "-journal")),
            "select a closed standalone snapshot")
    with (r.boundary["windows"]["locked_file"](path) if r.boundary["windows"] else
          os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb")) as source:
        require(os.path.samestat(info, os.fstat(source.fileno())))
        require(hashlib.file_digest(source, "sha256").hexdigest() == pin, "snapshot digest mismatch")
    require(os.path.samestat(info, path.lstat()))
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def archive(r, app, name, pin):
    try:
        with checked_archive(r, app, name, pin) as result:
            yield result
    except (ValueError, KeyError, TypeError, AttributeError, OSError, sqlite3.Error,
            RuntimeError, EOFError, zlib.error, zipfile.BadZipFile, struct.error):
        # A damaged member name, SQLite row or parser error can contain private text.
        raise ValueError("archive unavailable, changed, unsupported or outside recovery limits") from None


@contextmanager
def checked_archive(r, app, name, pin):
    path = source(r, app, name, pin)
    eligible = allowed_member(r, app)
    stats = Counter()
    if path.suffix.casefold() == ".zip":
        raw = r.boundary["read_private"](path, limit=ZIP_LIMIT)
        require(r.sha(raw) == pin, "ZIP digest mismatch")
        try:
            yield zip_entries(raw, r, eligible, stats), stats
        except (zipfile.BadZipFile, RuntimeError, EOFError, zlib.error, NotImplementedError, struct.error) as exc:
            raise ValueError("unreadable ZIP") from exc
        require(source(r, app, name, pin) == path and
                r.sha(r.boundary["read_private"](path, limit=ZIP_LIMIT)) == pin, "ZIP changed")
        return
    initial = snapshot_stamp(path, pin, r)
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MEMBER_LIMIT + MIB)
        db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, MIB)
        db.execute("pragma trusted_schema=off")
        db.execute("pragma query_only=on")
        db.execute("begin")
        pages = db.execute("pragma page_count").fetchone()[0]
        size = db.execute("pragma page_size").fetchone()[0]
        require(0 < pages*size <= min(initial[2], SNAPSHOT_LIMIT))
        objects = {row[0] for row in db.execute("select name from sqlite_master where type='table'")}
        if {"files","revisions","changes","entries","sources"} <= objects and "versions" not in objects:
            # A historical search catalog is never a byte source. Report the
            # distinction without consulting any unverified catalog rows.
            stats["catalog_not_document_snapshot"] = 1
            stats["skipped"] = 1
            yield iter(()), stats
            require(source(r, app, name, pin) == path and initial == snapshot_stamp(path, pin, r),
                    "catalog changed")
            return
        r.schema_contract(db)
        require(db.execute("select coalesce(max(length(body)),0) from versions").fetchone()[0] <= MEMBER_LIMIT)
        require(db.execute("pragma integrity_check").fetchall() == [("ok",)]
                and not db.execute("pragma foreign_key_check").fetchall(), "invalid SQLite snapshot")
        with closing(sqlite3.connect(":memory:")) as scratch:
            scratch.execute("pragma trusted_schema=off")
            db.backup(scratch)
            r.native_fts(scratch)
        stats["versions_verified"] = r.check_rows(db, verify_digests=True)
        stats["revision"] = r.revision(db)

        def entries():
            for vid, key, size, digest in db.execute(
                    "select id,path,length(body),digest from versions where kind='markdown' order by id"):
                stats["members"] += 1
                if not eligible(key) or not 0 < size <= MEMBER_LIMIT:
                    stats["skipped"] += 1
                    continue
                body, = db.execute("select body from versions where id=?", (vid,)).fetchone()
                require(r.sha(body) == digest, "snapshot document changed")
                yield key, body, vid
        yield entries(), stats
    require(source(r, app, name, pin) == path and initial == snapshot_stamp(path, pin, r),
            "snapshot changed")


def rescue(r, app, selection, digest):
    candidate = None
    with archive(r, app, *selection) as (entries, stats):
        for key, raw, vid in entries:
            if candidate is not None or r.sha(raw) != digest:
                continue
            if Path(key).suffix.casefold() in TEXT:
                require(b"\x00" not in raw)
                raw.decode("utf-8-sig")
                extension = ".txt"
            else:
                extension = app.load("capture", r.ROOT).suffix(raw)
            item = dict(file=key, sha256=digest, version=vid, bytes=len(raw), archive_sha256=selection[1])
            candidate = item, raw, extension
    require(candidate is not None, "no matching eligible bytes in archive")
    return candidate


def mentioned_names(r, row, names, lengths):
    """Look up literal basenames in arbitrary CSV prose without opening paths."""
    for value in row.values():
        if not value or "." not in value:
            continue
        text = r.canonical(value)
        for end in re.finditer(r"\.(?:md|markdown|txt)(?![\w-]|\.\w)", text):
            # Include spaces inside names, but never a suffix of old-note.md.
            for length in lengths:
                start = end.end()-length
                if start<0:
                    continue
                name = text[start:end.end()]
                if name in names:
                    if NAME_START.match(text,start):
                        yield name
                    break  # prefer "Report 1.md" over the suffix "1.md"


def enrich_versions(r, app, db, items, rows):
    """Use only the transaction already checked by verify_snapshot, including its ZIP manifest."""
    if not items:
        return
    eligible = allowed_member(r, app)
    paths = {key:r.canonical(Path(key).name) for key, in db.execute(
        "select v.path from current c join versions v using(id) where v.kind='markdown'")
        if eligible(key)}
    names = set(paths.values())
    lengths = sorted(set(map(len,names)),reverse=True)
    page = {item["artifact_id"]:item for item in items}
    by_name, by_digest = defaultdict(set), defaultdict(set)
    mentioned = set()
    pins = {}
    for aid,item in page.items():
        item.update(version_matches=[],foreign_digest_conflict=False)
        digest = rows[aid].get("sha256","").strip().lower()
        if HASH.fullmatch(digest):
            pins[aid] = digest
            by_digest[digest].add(aid)
    for aid,row in rows.items():
        if not names:
            break
        for name in mentioned_names(r,row,names,lengths):
            mentioned.add(name)
            if aid in page:
                by_name[name].add(aid)

    named, aligned, foreign = set(), set(), set()
    for vid,key,digest,current,baseline in db.execute("""
            select v.id,v.path,v.digest,c.id,b.id from versions v
            left join current c using(id) left join baseline b using(id)
            where v.kind='markdown' and length(v.body)>0 order by v.id desc"""):
        name = paths.get(key)
        if not name:
            continue
        owners = by_name.get(name,set())
        for aid in owners | by_digest.get(digest,set()):
            item = page[aid]
            exact = pins[aid]==digest if aid in pins else None
            elsewhere = aid not in owners and name in mentioned
            if aid in owners:
                named.add(aid)
                if exact:
                    aligned.add(aid)
            elif elsewhere:
                foreign.add(aid)
            match = dict(path=key,sha256=digest,basis="digest" if exact else "name",
                         hash_matches=exact,named_by_other_artifact=elsewhere)
            hits = item["version_matches"]
            hits.append(dict(match,origin="current" if current else "history",version=vid))
            if baseline:
                hits.append(dict(match,origin="markdown-initial.zip"))
            hits.sort(key=lambda hit: (hit["basis"]!="digest",hit["origin"]!="current"))
            if len(hits)>16:
                del hits[16:]
                item["incomplete"] = True
    for aid in (foreign | (named & pins.keys()))-aligned:
        item = page[aid]
        item.update(foreign_digest_conflict=aid in foreign,digest_conflict=True,state="conflict",
                    decision="human_scan_review" if item.get("scan_review") else "digest_conflict")
        for field in ("restore_preview","stored_rescue_argv"):
            command = item.get(field)
            if command and "--unassigned" not in command:
                command.append("--unassigned")


def evidence(r, app, page, records, sources, origins, cache):
    """Match approved text by contents even after a rename. Emit counts, never quotations."""
    by_id = {row["artifact_id"].strip(): row for _, row, _ in records}
    words = app.load("link_review", r.ROOT).words
    targets = []
    for item in page:
        row = by_id[item["artifact_id"]]
        names = {Path(v).name for v in (row.get("local_path"), row.get("source_url_or_path"))
                 if v and "://" not in v}
        terms = words(row.get("summary", ""))
        title = words(row.get("source_title", ""))
        targets.append((item, terms, title, names))
        item.update(archive_copies=[], content_hints=[])
    if not targets:
        return []
    reports = []
    vocabulary = set().union(*(terms | title for _,terms,title,_ in targets))
    vocabulary_pin = r.sha(json.dumps(sorted(vocabulary)).encode())

    def compare(key, raw, version, stats, pin=None):
        digest = r.sha(raw)
        location = dict(file=key, sha256=digest, version=version, archive_sha256=pin)
        stats["read"] += 1
        stats["bytes"] += len(raw)
        tokens = set()
        if Path(key).suffix.casefold() in TEXT:
            def index():
                # A word score is a lead. Never infer absence beyond the scanned prefix.
                part = raw[:131072]
                if len(raw) > len(part):
                    part = part.rsplit(b"\n", 1)[0]
                try:
                    text = part.decode("utf-8-sig")
                except UnicodeError:
                    return None
                return None if "\0" in text else sorted(vocabulary.intersection(words(text)))
            if len(raw)>131072:
                stats["partial_text"] += 1
            relevant = cache.derive("archive_text",(digest,vocabulary_pin),index)
            if relevant is None:
                stats["unreadable_text"] += 1
            else:
                if not isinstance(relevant,list) or not all(isinstance(t,str) and t in vocabulary for t in relevant):
                    raise ValueError("invalid archive text cache")
                tokens = set(relevant)
        basename = Path(key).name
        for item, terms, title, names in targets:
            matches = item["registered_sha256"] == digest
            title_count = len(tokens & title)
            shared = len(tokens & terms)
            name = basename in names
            if matches and pin:
                if len(item["archive_copies"]) < 16:
                    item["archive_copies"].append(dict(location, bytes=len(raw)))
                else:
                    item["incomplete"] = True
                stats["digest_hits"] += 1
            if not (matches or name or shared >= 6 and shared*2 >= len(terms)
                    or title_count >= 4 and title_count*4 >= len(title)*3 and shared >= 3):
                continue
            hint = dict(location, matches_registered_bytes=matches if item["registered_sha256"] else None,
                        same_basename=name, title_words=title_count, title_total=len(title),
                        summary_words=shared, summary_total=len(terms))
            hints = item["content_hints"]
            hints.append(hint)
            hints.sort(key=lambda x: (not x["same_basename"],
                                       -x["summary_words"], -x["title_words"], x["file"]))
            if len(hints) > 8:
                hints.pop()
                item["incomplete"] = True

    if origins:
        stats = Counter()
        reader = app.load("link_sources", r.ROOT)
        for key, digest in sorted(origins.items()):
            if Path(key).suffix.casefold() not in TEXT:
                continue
            try:
                raw = reader.checked(r, key, digest, min(MEMBER_LIMIT, TOTAL_LIMIT-stats["bytes"]))
            except reader.Limit:
                stats["skipped"] += 1
                continue
            compare(key, raw, None, stats)
        reports.append(dict(kind="selected_documents", counts=dict(stats)))
    for name, pin in sources:
        with archive(r, app, name, pin) as (entries, stats):
            for key, raw, vid in entries:
                compare(key, raw, vid, stats, pin)
        reports.append(dict(kind=Path(name).suffix.casefold()[1:], sha256=pin, counts=dict(stats)))
    for item in page:
        if item["archive_copies"] and item["decision"] == "digest_missing":
            item["decision"] = "review_archive_copy"
        if item["content_hints"] and item["decision"] == "unresolved":
            item["decision"] = "review_content"
        if any(rep["counts"].get(k) for rep in reports for k in ("skipped", "partial_text", "unreadable_text")):
            item["incomplete"] = True
    return reports
