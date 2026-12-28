"""Reviewed material pins, one register version per batch, recoverable file exchange."""
import argparse
from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile


NAME = "artifact-register.csv"
KEY = "registers/" + NAME
HASH = re.compile("[0-9a-f]{64}")
LIMIT = 4 * 1024**2
BOM = b"\xef\xbb\xbf"


def require(ok, message="invalid repair request"):
    if not ok:
        raise ValueError(message)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def shared(rows,*,sheet_match=None):
    """Report reuse across distinct descriptions. A shared file can be legitimate."""
    digests = {}
    for _, row in rows:
        digest = row.get("sha256", "").strip().lower()
        if HASH.fullmatch(digest):
            digests.setdefault(digest, []).append(row)
    result = []
    for digest, entries in digests.items():
        if len(entries) < 2:
            continue
        fields = [k for k in ("source_title", "source_url_or_path", "archival_reference",
                              "repository_or_archive", "local_path", "independence_group")
                  if len({v for row in entries if (v := row.get(k, "").strip())}) > 1]
        # A local copy and its citation can use different URLs. Do not treat
        # a URL alone as proof that the register contains a copied digest.
        same_file = len({v.get("local_path") for v in entries}) == 1 and bool(entries[0].get("local_path"))
        conflict = bool(fields) and not (same_file and fields == ["source_url_or_path"])
        if conflict and same_file and sheet_match:
            roots=[e for e in entries if not e.get("krk_source_artifact")]
            if len(roots)==1:
                root,=roots
                conflict=not all(e is root or (
                    e.get("krk_source_artifact")==root["artifact_id"].strip() and sheet_match(e,root)
                ) for e in entries)
        result.append(dict(sha256=digest, artifact_ids=[e["artifact_id"].strip() for e in entries],
                           differing_fields=fields, review_source=conflict))
    return result


def public_groups(r, groups, page):
    results = []
    for group in groups:
        visible = []
        for aid in group["artifact_ids"]:
            if aid in page:
                visible.append(r.events["text"](aid, r.UNSAFE_CARD))
        if visible:
            results.append(dict(group, artifact_ids=visible, total=len(group["artifact_ids"])))
    return results


def previous(r, row):
    path = row.get("local_path", "")
    value = row.get("sha256", "")
    digest = value.strip().lower()
    if digest and not HASH.fullmatch(digest):
        digest = "invalid-" + r.sha(value.encode())
    if path:
        try:
            r.events["text"](path, r.UNSAFE_CARD)
            require(path == Path(path).as_posix() and not path.startswith(("/", "~"))
                    and not set("\\:") & set(path) and not any(p.startswith(".") for p in Path(path).parts))
        except ValueError:
            path = "redacted-" + r.sha(path.encode())
    return path, digest


def rewrite(r, original, changes, *, fields_to_update=None):
    records = list(r.boundary["register_records"]("artifacts", original))
    require(records, "empty artifact register")
    fields = list(records[0][1])
    columns = ["local_path","sha256"]
    if any(item["basis"]=="reviewed_lead" for item in changes.values()):
        columns.append("krk_copy_role")
    if fields_to_update is not None:
        columns = sorted(fields_to_update)
    add = [k for k in columns if k not in fields]
    indices = {k: (fields + add).index(k) for k in columns}
    result = bytearray(BOM if original.startswith(BOM) else b"")
    expected = []
    number = -1
    for parts, ending in r.boundary["csv_cells"](original.removeprefix(BOM)):
        if parts != [b""]:
            require(len(parts) == len(fields), "unexpected CSV layout")
            if number == -1:
                parts.extend(k.encode() for k in add)
            else:
                require(number < len(records))
                row = dict(records[number][1])
                row.update(dict.fromkeys(add, ""))
                parts.extend([b""] * len(add))
                item = changes.get(row["artifact_id"].strip())
                if item:
                    updates = (list(item["updates"].items()) if fields_to_update is not None else
                               [("local_path", item["file"]), ("sha256", item["sha256"])])
                    if fields_to_update is None and item["basis"]=="reviewed_lead":
                        require(not row["krk_copy_role"] or row["krk_copy_role"]=="lead-only")
                        updates.append(("krk_copy_role","lead-only"))
                    for k, value in updates:
                        if row[k] != value:
                            row[k] = value
                            parts[indices[k]] = b'"' + value.encode().replace(b'"', b'""') + b'"'
                expected.append(row)
            number += 1
        result.extend(b",".join(parts) + ending)
    data = bytes(result)
    require(number == len(records) and expected == [
        row for _, row in r.boundary["register_records"]("artifacts", data)], "CSV round trip failed")
    return data


def validate_request(r, request, records):
    require(isinstance(request, dict) and set(request) == {"schema", "revision", "author", "changes"}
            and type(request["schema"]) is int and request["schema"] == 1
            and type(request["revision"]) is int and request["revision"] > 0
            and isinstance(request["changes"], list) and 0 < len(request["changes"]) <= len(records))
    r.check_author(request["author"])
    rows = {row["artifact_id"].strip(): row for _, row in records}
    require(len(rows) == len(records))
    changes = {}
    for item in request["changes"]:
        require(isinstance(item, dict) and all(isinstance(v, str) and v for v in item.values()))
        fields = {"artifact_id", "file", "sha256", "basis"}
        require(set(item) in (fields, fields | {"reviewer", "reason", "previous_sha256"}))
        aid, key, digest = item["artifact_id"], item["file"], item["sha256"]
        require(aid in rows and aid not in changes and HASH.fullmatch(digest))
        r.events["text"](aid, r.UNSAFE_CARD)
        r.events["text"](key, r.UNSAFE_CARD)
        require(not key.startswith(("/", "~", "=", "+", "-", "@")) and not set("\\:\r\n") & set(key)
                and key == Path(key).as_posix() and not any(p.startswith(".") for p in Path(key).parts)
                and Path(key).suffix.casefold() != ".ged", "unsafe material path")
        prior = rows[aid]
        require(not r.case_format["source_snapshot"](prior),"search result is not an original document")
        _, old = previous(r, prior)
        require(prior.get("local_path") != key or old != digest, "unchanged material pin")
        if item["basis"] == "human_correction":
            require("reviewer" in item and item["previous_sha256"].lower() == (old or "none"),
                    "acknowledge the previous digest")
            r.check_author(item["reviewer"])
            require(item["reviewer"].casefold() != request["author"].casefold(), "separate reviewer required")
            r.events["text"](item["reason"], r.UNSAFE_CARD)
        else:
            require(set(item) == fields and ((item["basis"] == "same_digest" and old == digest)
                    or (item["basis"] in ("reviewed_source","reviewed_lead")
                        and not old and not prior.get("local_path"))),
                    "changed digest needs an explicit human correction")
        changes[aid] = item
    return changes


def plan(r, app, original, request, predecessor, policy, *, rollback=False, generated=False):
    if generated and isinstance(request,dict) and request.get("schema")==2:
        return app.load("migration_actions",r.ROOT).transaction(
            r,app,original,request,predecessor,policy)
    records = list(r.boundary["register_records"]("artifacts", original))
    changes = validate_request(r, request, records)
    updated = rewrite(r, original, changes)
    modified = list(r.boundary["register_records"]("artifacts", updated))
    # A formerly implicit local path may be named by sha256_of. Moving its
    # digest would invalidate the snapshot contract. Keep older journals
    # reproducible for undo only, never for a new write or a forward resume.
    if not rollback:
        for _, row in modified:
            if row["artifact_id"].strip() in changes:
                require(not r.case_format["source_snapshot"](row),
                        "snapshot metadata does not describe the proposed local copy")
    groups = shared(records) + shared(modified)
    suspect = {aid for group in groups if group["review_source"] for aid in group["artifact_ids"]}
    preview = []
    for line, row in records:
        aid = row["artifact_id"].strip()
        if aid not in changes:
            continue
        item = changes[aid]
        if aid in suspect:
            require(item["basis"] == "human_correction", "shared digest across different sources requires human review")
        old_path, old_hash = previous(r, row)
        preview.append(dict(line=line, artifact_id=aid, previous_path=old_path,
                            previous_sha256=old_hash, file=item["file"], sha256=item["sha256"],
                            basis=item["basis"], shared_across_sources=aid in suspect))
    record = dict(schema=1, workspace=r.workspace_id(), request=request, prior_version=predecessor,
                  before=r.sha(original), after=r.sha(updated), policy=policy, preview=preview)
    require(len(encode(record)) <= 8 * LIMIT, "repair plan too large, split the batch")
    return record, updated


def verify_materials(r, app, db, record, original, retired):
    request = record["request"]
    if request.get("schema")==2:
        return app.load("migration_actions",r.ROOT).verify(r,app,db,request,original,retired)
    items = request["changes"]
    pins = [(x["file"], x["sha256"]) for x in items]
    intake = app.load("intake", r.ROOT)
    wanted = {k for k, _ in pins}
    scope = intake.scope(r, app, reviewed_copies=wanted)["documents"]
    require(wanted <= scope, "use documents from the selected case")
    selected = intake.registered(r, app, [], compare=pins)
    require(all(key not in retired and selected.get(key) == h for key, h in pins),
            "missing, retired or changed material")
    reviews = list(r.review["scan_rows"](db))
    rows = {row["artifact_id"].strip(): row for _, row in
            r.boundary["register_records"]("artifacts", original)}
    owners = None
    for item in items:
        row = rows[item["artifact_id"]]
        key, digest = item["file"], item["sha256"]
        if item["basis"]=="same_digest" and not row.get("local_path"):
            if owners is None:
                links = app.load("relink",r.ROOT)
                owners = links.media_owners(rows.values(),intake.components)
                named = links.named_media(owners,scope)
            require(not links.media_conflicts(owners,named,item["artifact_id"],key),
                    "competing media locator requires a reviewed human correction")
        parts = intake.components(row)
        require(parts is not None, "malformed component list")
        require(all(k != key or h == digest for k, h in parts), "component conflict")
        paths = {key, row.get("local_path"), row.get("source_url_or_path")} | {k for k, _ in parts}
        digests = {digest, row.get("sha256", "").strip().lower()} | {h for _, h in parts}
        relevant = [x for x in reviews if x["file"] in paths or x["sha256"] in digests]
        require(all(x["status"] == "possible" for x in relevant), "unresolved or excluded scan")
        if row.get("legibility", "").strip().casefold() in {"partial", "poor", "unclear", "illegible", "unreadable"}:
            require(any(x["file"] == key and x["sha256"] == digest for x in relevant),
                    "human scan review required")


def journal(r, app, pin, record=None, original=None, updated=None):
    """Persist only the exact affected register and review, before any mutation."""
    require(isinstance(pin, str) and HASH.fullmatch(pin), "invalid repair pin")
    folder = r.ARCH / ("repair-" + pin)
    app.check_folder(r.ARCH)
    if record is not None and not os.path.lexists(folder):
        require(shutil.disk_usage(r.ARCH).free > 5 * 1024**3 + len(original) + 2 * len(updated) + len(encode(record)),
                "insufficient space for repair backup")
        with tempfile.TemporaryDirectory(dir=r.ARCH) as tmp:
            stage = Path(tmp) / "backup"
            r.private(stage)
            app.write_new(stage / "plan.json", encode(record))
            app.write_new(stage / "before.csv", original)
            app.write_new(stage / "after.csv", updated)
            sync_directory(stage)
            r.case_format["publish"](stage, folder)
            sync_directory(r.ARCH)
    app.check_folder(folder)
    identities = [p.lstat() for p in (r.ARCH, folder)]
    require(folder.resolve(strict=True) == folder and folder.name in os.listdir(r.ARCH))
    read = r.boundary["read_private"]
    raw = read(folder / "plan.json", limit=8 * LIMIT)
    require(r.sha(raw) == pin, "repair journal changed")
    backup = json.loads(raw, object_pairs_hook=r.unique_object)
    before = read(folder / "before.csv")
    after = read(folder / "after.csv")
    require(all(os.path.samestat(old, p.lstat()) for old, p in zip(identities, (r.ARCH, folder))),
            "repair journal directory changed")
    require(backup["workspace"] == r.workspace_id() and backup["before"] == r.sha(before)
            and backup["after"] == r.sha(after), "repair backup mismatch")
    if record is not None:
        require(record == backup and before == original and after == updated, "conflicting repair backup")
    return backup, before, after


def interrupted(r, db):
    """Hint only. Recovery still needs the operator's separately saved plan digest."""
    if not os.path.lexists(r.ARCH):
        return False
    def private(directory):
        require(directory.resolve(strict=True) == directory)
        if r.boundary["windows"]:
            r.boundary["windows"]["private"](directory, directory=True)
        else:
            info = directory.lstat()
            require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077)
    private(r.ARCH)
    head = r.head(db, KEY)
    if not head:
        return False
    for folder in r.ARCH.iterdir():
        if not re.fullmatch("repair-[0-9a-f]{64}", folder.name):
            continue
        private(folder)
        raw = r.boundary["read_private"](folder / "plan.json", limit=8 * LIMIT)
        require(r.sha(raw) == folder.name[7:], "repair journal changed")
        record = json.loads(raw, object_pairs_hook=r.unique_object)
        if head[0] not in (record["prior_version"], record["request"]["revision"] + 1):
            continue
        disk = r.sha(r.read(KEY, exact=True))
        if disk != head[1] and {disk, head[1]} == {record["before"], record["after"]}:
            return True
    return False


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace(r, app, old, new, guard, *, key=KEY):
    require(key==KEY or re.fullmatch(r"sources/place-[A-Za-z][A-Za-z0-9_-]{0,47}[.]md",key))
    directory,name = key.split("/")
    parent = r.ROOT / directory
    app.check_folder(parent)
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        src = os.stat(name, dir_fd=fd, follow_symlinks=False)
        r.boundary["restricted"](src)
        require(os.path.samestat(info, parent.lstat()) and r.read(key, exact=True) == old,
                "register changed before exchange")
        stage = ".krk-" + os.urandom(16).hex() + ".pending"
        with os.fdopen(os.open(stage, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                               0o600, dir_fd=fd), "wb") as stream:
            stream.write(new)
            stream.flush()
            os.fsync(stream.fileno())
            dest = os.fstat(stream.fileno())
        swap = app.load("agent_link", r.ROOT).exchange
        def matches(filename, expected, data):
            return (os.path.samestat(info, parent.lstat())
                    and os.path.samestat(expected, os.stat(filename, dir_fd=fd, follow_symlinks=False))
                    and r.read(directory+"/"+filename, exact=True) == data
                    and os.path.samestat(expected, os.stat(filename, dir_fd=fd, follow_symlinks=False)))
        guard()
        require(matches(stage, dest, new) and matches(name, src, old),
                "register or staging file replaced")
        swap(fd, stage, name)
        try:
            require(matches(stage, src, old) and matches(name, dest, new),
                    "register replaced during exchange")
            os.fsync(fd)
        except (ValueError, OSError):
            if matches(stage, src, old) and matches(name, dest, new):
                swap(fd, stage, name)
                os.fsync(fd)
            raise
        # The pre-image is already durable in the verified journal or snapshot.
        require(matches(name, dest, new) and matches(stage, src, old))
        os.unlink(stage, dir_fd=fd)
        os.fsync(fd)
    finally:
        os.close(fd)


def state(r, db, record, disk):
    base = record["request"]["revision"]
    old, new = record["before"], record["after"]
    rev = r.revision(db)
    head = r.head(db, KEY)
    require(disk in (old, new), "unrelated register edit")
    if rev == base and head == (record["prior_version"], old):
        return "pending" if disk == new else "prepared"
    if rev in (base + 1, base + 2):
        versions = db.execute("select id, digest, author from versions where path=? and id>? order by id",
                              (KEY, base)).fetchall()
        expected = [(base + 1, new, record["request"]["author"])]
        if rev == base + 1 and versions == expected:
            return "applied" if disk == new else "rollback_pending"
        if rev == base + 2 and disk == old and versions == expected + [(base + 2, old, "repair-rollback")]:
            return "rolled_back"
    raise ValueError("repair revision changed, inspect history")


def check_store(r, db, writing):
    if writing:
        # Never back up an active write transaction to check FTS.
        retired = r.validate_state(db, writing=True)
        r.check_fts(db, writing=True, verify_digests=True)
        if db.execute("pragma integrity_check").fetchall() != [("ok",)] or db.execute("pragma foreign_key_check").fetchall():
            raise ValueError("SQLite integrity")
    else:
        with redirect_stdout(io.StringIO()):
            _, retired = r.verify_snapshot(db, False)
    r.case_format["audit"](r.case_format["stored"](db), r.boundary)
    return retired


def run(a, r, app, recheck, db, *, prepared=None):
    rollback = a.rollback is not None
    writing = a.apply is not None or a.resume is not None
    require(not writing or sys.platform in ("darwin", "linux"), "atomic register exchange unavailable")
    compat = app.load("skill_changes", r.ROOT)
    link = app.load("agent_link", r.ROOT)
    def policy():
        info = compat.inspect(None, r, app)
        review = link.inspect_instructions(r, app)
        if not rollback:
            require(compat.allows_local(info) and not review["conflict"],
                    "review skill compatibility and local instructions")
        return r.sha(encode([info, review["review_sha256"]]))
    initial = policy()
    root = r.workspace_id()

    def guard():
        recheck()
        require(root == r.workspace_id() and initial == policy() and
                r.read(app.MARK, exact=True) == app.manifest(r), "repair context changed")
        db.check_paths()

    guard()
    db.execute("begin immediate" if writing else "begin")
    retired = check_store(r, db, writing)
    require(KEY not in retired, "retired register")
    disk = r.read(KEY, exact=True)
    current = r.case_format["stored"](db)[NAME]
    if a.request:
        # A reviewed project reconciliation can supply the exact in-memory request.
        # It must reproduce the same operation pin and pass all normal checks.
        raw = r.reviewed_input(*a.request, "repair", limit=LIMIT) if prepared is None else prepared
        require(len(raw)<=LIMIT)
        request = json.loads(raw, object_pairs_hook=r.unique_object)
        require(current == disk, "register drift, use the reviewed repair pin to recover")
        original = current
        record, updated = plan(r, app, original, request, r.head(db, KEY)[0], initial,
                               generated=prepared is not None)
        pin = r.sha(encode(record))
    else:
        pin = a.rollback if rollback else a.resume
        record, original, updated = journal(r, app, pin)
        request = record["request"]
        if not rollback:
            require(record["policy"] == initial, "policy changed, review before recovery")
        check, body = plan(r, app, original, request, record["prior_version"], record["policy"],
                           rollback=rollback,generated=True)
        require(record == check and updated == body, "repair journal is not reproducible")
    status = state(r, db, record, r.sha(disk))
    cancel = r.ARCH / ("repair-" + pin) / "cancelled"
    if os.path.lexists(cancel):
        require(rollback and r.boundary["read_private"](cancel, limit=64) == pin.encode(),
                "repair was cancelled")
        if status == "prepared":
            status = "cancelled"
    require(not a.request or status == "prepared", "stale repair request")
    require(rollback or status not in ("rollback_pending", "rolled_back"), "rollback has started")
    r.verify_documents(db, retired, pending_artifacts=(r.sha(current), r.sha(disk)))
    if not rollback:
        verify_materials(r, app, db, record, original, retired)
        r.validate_case(db, {NAME: updated})
    approval = r.sha(encode(["rollback", pin, status, initial])) if rollback else pin
    report = dict(schema=1, revision=r.revision(db), operation_sha256=pin, plan_sha256=approval,
                  state=status, written=False, changes=record["preview"], before_sha256=record["before"],
                  after_sha256=record["after"], backup_scope="artifact_register_and_review",
                  backup_verified=not a.request, rollback=rollback, kinship_verified=False,
                  identity_authenticated=False, network_authorized=False, next_action="review_then_apply")
    if any(r.boundary["RECOVERY_BUNDLE"].fullmatch(Path(x["file"]).parts[0])
           for x in request["changes"] if x.get("file")) or request.get("detached_copies"):
        report["rollback_scope"] = "restore_register_keep_detached_verified_copies_outside_discovery"
    guard()
    if not writing:
        return report
    require(a.resume or a.apply == approval, "stale repair approval")
    if a.request and prepared is None:
        require(r.reviewed_input(*a.request, "repair", limit=LIMIT) == raw, "request changed")
    journal(r, app, pin, record, original, updated)
    report["backup_verified"] = True
    if rollback and not os.path.lexists(cancel):
        # A crash while returning the old CSV must never re-enable resume.
        app.write_new(cancel, pin.encode())
        sync_directory(cancel.parent)
    target = original if rollback else updated
    if current != target:
        r.add(db, KEY, target, "repair-rollback" if rollback else request["author"])
        r.validate_case(db)
        r.check_fts(db, writing=True, verify_digests=True)
    if disk != target:
        replace(r, app, disk, target, guard)
    require(r.read(KEY, exact=True) == target and r.head(db, KEY)[1] == r.sha(target))
    r.verify_documents(db, retired)
    if not rollback:
        verify_materials(r, app, db, record, original, retired)
    journal(r, app, pin)
    guard()
    require(r.read(KEY, exact=True) == target, "concurrent register change")
    report.update(revision=r.revision(db), written=current != target or disk != target,
                  state="rolled_back" if rollback else "applied", next_action="project_open_and_refresh_skill_sqlite")
    db.commit()
    return report


def main(args, r, app, recheck):
    p = argparse.ArgumentParser(prog="project repair", allow_abbrev=False)
    p.add_argument("--json", action="store_true", required=True)
    action = p.add_mutually_exclusive_group(required=True)
    action.add_argument("--request", nargs=2, metavar=("FILE", "SHA256"))
    action.add_argument("--resume", metavar="PLAN")
    action.add_argument("--rollback", metavar="PLAN")
    p.add_argument("--apply", metavar="REVIEW_SHA256")
    a = p.parse_args(args)
    if a.resume is not None and a.apply is not None:
        p.error("resume uses the original reviewed plan")
    _, existing, _ = app.load("register_sync", r.ROOT).discover(r, app)
    require(existing, "active workspace required")
    root = r.ROOT.lstat()
    with closing(r.connect(r.DB, write=a.apply is not None or a.resume is not None)) as db:
        with r._sqlite_guard["directory_lock"](r.ROOT / "evidence-v1", root):
            require(os.path.samestat(root, r.ROOT.lstat()))
            report = run(a, r, app, recheck, db)
    if report["written"] and not app.load("project_flow",r.ROOT).after_write(r,app,recheck,report):
        print(json.dumps(report, sort_keys=True))
        return 2
    print(json.dumps(report, sort_keys=True))
