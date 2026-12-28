"""Opt-in local copies of selected working trees, scans and capture receipts."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import tempfile


RESERVE = 5 * 1024**3
MAX_JSON = 16 * 1024**2
EXCLUDED = ["unselected files", "originals", "hidden files", "database and registers",
            "profiles", "indexes", "external references"]
HASH = r"[0-9a-f]{64}"


def require(ok, message="invalid materials package or plan"):
    if not ok:
        raise ValueError(message)


def parse(raw, r):
    try:
        obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=r.unique_object)
    except RecursionError as exc:
        raise ValueError("JSON too deep") from exc
    require(isinstance(obj, dict) and type(obj.get("schema")) is int and obj["schema"] == 1
            and isinstance(obj.get("files"), list) and obj["files"])
    return obj


def external(path, r, app, *, new=False):
    require(Path(path).is_absolute(), "absolute external path required")
    p = app.checked_path(path)
    r.boundary["location"](p.parent)
    app.check_folder(p.parent)
    require(not p.is_relative_to(r.ROOT) and not any(
        os.path.lexists(d/name) for d in p.parents for name in (".toolkit-v1", ".research-store")),
        "keep plans and packages outside workspaces")
    if new:
        require(not os.path.lexists(p), "new destination required")
    return p


class Materials:
    def __init__(self, r, app):
        self.r = r
        self.app = app
        self.index = app.load("local_index", r.ROOT)
        self.gate = app.load("dispatch", r.ROOT)
        self.capture = app.load("capture", r.ROOT)
        self.check_key = (r.boundary["windows"]["check_key"] if os.name == "nt"
                          else app.load("windows_fs", r.ROOT).check_key)

    def validate_paths(self, paths, *, plan=False):
        known = {}
        for key in paths:
            require(isinstance(key, str) and key.isprintable() and len(key) <= 4096)
            parts = self.check_key(key)
            require(len(parts) <= 128 and all(not p.startswith(".") and p.casefold() not in
                        {"registers", "profiles", "identity-v1", "decisions-v1"} for p in parts))
            # Compare every path component, including file/directory conflicts.
            for i in range(1, len(parts)+1):
                prefix = "/".join(parts[:i])
                normalized = self.r.canonical(prefix)
                if i == len(parts):
                    require(normalized not in known, "duplicate or ambiguous name")
                    known[normalized] = None
                else:
                    require(known.setdefault(normalized, prefix) == prefix, "path collision")
            if self.capture.FOLDER in (p.casefold() for p in parts):
                require(len(parts) == 3 and parts[0] == self.capture.FOLDER and
                        re.fullmatch(HASH, parts[1]) and
                        (re.fullmatch(r"source[.](pdf|png|jpg|tif)", parts[2]) or
                         (not plan and re.fullmatch(HASH+r"[.]json", parts[2]))))
            else:
                tree = key.lower().endswith(".ged")
                self.gate.selected_file(key, {".ged"} if tree else self.gate.MEDIA,
                                        self.index, tree=tree)

    def inventory(self, paths, read):
        self.validate_paths(paths)
        files = []
        sources, receipts, trees = {}, set(), {}
        artifacts = {}
        for key in paths:
            raw = read(key)
            digest = self.r.sha(raw)
            files.append(dict(path=key, bytes=len(raw), sha256=digest))
            if not key.startswith(self.capture.FOLDER+"/"):
                continue
            _, group, name = key.split("/")
            if name.startswith("source."):
                require(group == digest and name == "source"+self.capture.suffix(raw))
                sources[group] = key
            else:
                require(name == digest+".json" and len(raw) <= 65536)
                try:
                    item = json.loads(raw, object_pairs_hook=self.r.unique_object)
                except RecursionError as exc:
                    raise ValueError("receipt too deep") from exc
                self.capture.validate(item, self.r, self.gate, self.index)
                require(item["sha256"] == group and
                        artifacts.setdefault(item["artifact"], group) == group)
                receipts.add(group)
                trees.setdefault(item["tree"], []).append(item)
        require(receipts == sources.keys(), "each capture needs its source and receipt")
        hashes = {f["path"]: f["sha256"] for f in files}
        require(trees.keys() <= hashes.keys(), "include each referenced working tree explicitly")
        historical = set()
        for key, items in trees.items():
            raw = read(key)
            require(self.r.sha(raw) == hashes[key], "tree changed")
            allowed = self.capture.bindings(self.app, self.r, raw)
            for item in items:
                if item["tree_sha256"] != hashes[key]:
                    historical.add(key)
                else:
                    require(self.capture.valid_event(item, allowed), "invalid receipt event")
        return dict(schema=1, files=files, excluded=EXCLUDED,
                    historical_tree_refs=sorted(historical),
                    bytes=sum(f["bytes"] for f in files))

    def preview(self, path, target):
        raw = self.r.boundary["read_private"](path, limit=MAX_JSON)
        plan = parse(raw, self.r)
        require(set(plan) == {"schema", "files"})
        paths = plan["files"]
        self.validate_paths(paths, plan=True)
        for key in tuple(paths):
            if key.startswith(self.capture.FOLDER+"/"):
                parent = (self.r.ROOT/key).parent
                self.app.check_folder(parent.parent)
                self.app.check_folder(parent)
                for name in os.listdir(parent):
                    if name != Path(key).name:
                        require(re.fullmatch(HASH+r"[.]json", name), "unexpected capture file")
                        paths.append((Path(key).parent/name).as_posix())
        manifest = self.inventory(sorted(paths), lambda k: self.r.read(k, exact=True))
        encoded = self.gate.encode(manifest)
        require(len(encoded) <= MAX_JSON, "split large manifest")
        pin = self.r.sha(self.gate.encode([self.r.workspace_id(), self.r.sha(raw), str(target), manifest]))
        return manifest, pin

    def verify(self, folder, digest, *, max_member=None):
        self.app.check_folder(folder)
        self.app.check_folder(folder/"files")
        require(set(os.listdir(folder)) == {"manifest.json", "files"})
        raw = self.r.boundary["read_private"](folder/"manifest.json", limit=MAX_JSON)
        require(self.r.sha(raw) == digest, "manifest hash mismatch")
        manifest = parse(raw, self.r)
        sizes = {}
        for entry in manifest["files"]:
            require(isinstance(entry, dict) and isinstance(entry["path"], str)
                    and type(entry["bytes"]) is int and 0 <= entry["bytes"] < 2**63-1)
            require(max_member is None or entry["bytes"]<=max_member,"package member exceeds recovery limit")
            sizes[entry["path"]] = entry["bytes"]
        paths = [entry["path"] for entry in manifest["files"]]
        self.validate_paths(paths)
        slots = {key: f"{i:08d}" for i, key in enumerate(paths)}
        require(set(os.listdir(folder/"files")) == set(slots.values()), "unexpected package contents")

        def read(key):
            return self.r.boundary["read_private"](folder/"files"/slots[key], limit=sizes[key])

        checked = self.inventory(paths, read)
        require(self.gate.encode(checked) == raw, "material bytes or manifest changed")
        return checked, read

    def create(self, target, manifest, read, recheck, *, pack):
        app, r = self.app, self.r
        parent = target.parent.lstat()
        digest = r.sha(self.gate.encode(manifest))
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            stage = Path(tmp)/"data"
            r.private(stage)
            if pack:
                r.private(stage/"files")
                app.write_new(stage/"manifest.json", self.gate.encode(manifest))
            for i, entry in enumerate(manifest["files"]):
                key = entry["path"]
                data = read(key)
                require(r.sha(data) == entry["sha256"], "material changed")
                require(shutil.disk_usage(stage).free >= RESERVE + len(data), "disk reserve")
                dest = stage/"files"/f"{i:08d}" if pack else stage/key
                dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                app.check_folder(dest.parent)
                app.write_new(dest, data)
                require(r.boundary["read_private"](dest) == data, "copy verification failed")
            recheck()
            if pack:
                self.verify(stage, digest)
            else:
                restored = app.load("research", stage)
                for entry in manifest["files"]:
                    require(r.sha(restored.read(entry["path"], exact=True)) == entry["sha256"],
                            "restored bytes changed")
            external(target, r, app, new=True)
            require(os.path.samestat(parent, target.parent.lstat()), "destination changed")
            require(shutil.disk_usage(stage).free >= RESERVE, "disk reserve")
            r.case_format["publish"](stage, target)
        return digest


def main(args, r, app):
    parser = argparse.ArgumentParser(prog="materials")
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("inspect", "pack", "verify", "restore"):
        p = sub.add_parser(name)
        p.add_argument("input")
        if name != "inspect":
            p.add_argument("sha256")
        if name != "verify":
            p.add_argument("target")
        p.add_argument("--json", action="store_true")
    p = sub.add_parser("rescue",allow_abbrev=False)
    p.add_argument("artifact")
    p.add_argument("target")
    p.add_argument("--approve")
    p.add_argument("--unassigned",action="store_true")
    source = p.add_mutually_exclusive_group()
    source.add_argument("--package",nargs=2,metavar=("FOLDER","MANIFEST_SHA256"))
    source.add_argument("--archive",nargs=2,metavar=("ZIP_OR_SNAPSHOT","SHA256"))
    p.add_argument("--json",action="store_true",required=True)
    a = parser.parse_args(args)
    if a.action=="rescue":
        return rescue(a,r,app)
    api = Materials(r, app)
    source = external(a.input, r, app)
    pack = a.action in ("inspect", "pack")
    if a.action != "verify":
        target = external(a.target, r, app, new=True)
        require(not target.is_relative_to(source), "keep destination separate")
    if pack:
        manifest, pin = api.preview(source, target)
        def read(key):
            return r.read(key, exact=True)
        def recheck():
            require(api.preview(source, target)[1] == pin, "selection changed")
    else:
        manifest, read = api.verify(source, a.sha256)
        def recheck():
            api.verify(source, a.sha256)
    result = dict(manifest, action=a.action)
    if a.action != "verify":
        free = shutil.disk_usage(target.parent).free
        needed = manifest["bytes"] + len(api.gate.encode(manifest)) + RESERVE
        result.update(free_bytes=free, required_bytes=needed, space_available=free >= needed)
    if a.action == "inspect":
        result.update(review_sha256=pin)
    elif a.action == "verify":
        result.update(sha256=a.sha256)
    else:
        require(not pack or pin == a.sha256, "repeat inspection after changes")
        require(result["space_available"], "disk reserve")
        result.update(sha256=api.create(target, manifest, read, recheck, pack=pack))
    print(json.dumps(result, sort_keys=True))


def archived_notes(db,r,app,digests):
    """Only indexed, hash-verified text versions. Never traverse a locator."""
    intake = app.load("intake",r.ROOT)
    allowed = intake.document_filter(r,app,app.load("local_index",r.ROOT),app.load("onboard_move",r.ROOT))
    found = {}
    for version,key,digest,initial,size in db.execute(
            "select v.id,v.path,v.digest,b.id is not null,length(v.body) from versions v "
            "left join baseline b on b.id=v.id where v.kind='markdown' order by v.id"):
        if (digest not in digests or Path(key).suffix.casefold() not in {".md",".txt",".markdown"}
                or not allowed(key) or Path(key).name.casefold()=="continue-prompt.txt"
                or "profiles" in {p.casefold() for p in Path(key).parts}
                or Path(key).name.casefold() in r.boundary["POLICY_NAMES"]):
            continue
        r.events["text"](key,r.UNSAFE_CARD)
        rows = found.setdefault(digest,[])
        if len(rows)<33:
            rows.append(dict(file=key,sha256=digest,version=version,bytes=size,initial_archive=bool(initial)))
    return found


def rescue(a,r,app):
    """Restore a reviewed digest into a new private folder, with no executable filename."""
    from contextlib import closing, redirect_stdout
    import io
    target = external(a.target,r,app,new=True)
    require(not app.load("skill_changes",r.ROOT).protected_output(target,app))
    parent = target.parent.lstat()
    workspace = r.workspace_id()
    with closing(r.connect(r.DB)) as db:
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            r.verify_snapshot(db,True)
        files = r.case_format["stored"](db)
        r.case_format["audit"](files,r.boundary)
        rows = list(r.boundary["register_records"]("artifacts",files["artifact-register.csv"]))
        selected = [row for _,row in rows if row["artifact_id"].strip()==a.artifact]
        require(len(selected)==1,"unknown artifact")
        r.events["text"](a.artifact,r.UNSAFE_CARD)
        digest = selected[0].get("sha256","").strip().lower()
        require(re.fullmatch(HASH,digest),"registered digest required")
        conflicts = app.load("link_repair",r.ROOT).shared(rows,sheet_match=app.load("migration_catalog",r.ROOT).match_sheet)
        disputed = any(x["sha256"]==digest and x["review_source"] for x in conflicts)
        history = app.load("link_archive",r.ROOT)
        review = dict(artifact_id=a.artifact)
        history.enrich_versions(r,app,db,[review],{row["artifact_id"].strip():row for _,row in rows})
        foreign = review["foreign_digest_conflict"]
        def conflict():
            if disputed or review.get("digest_conflict"):
                return True
            inventory,pins = app.load("intake",r.ROOT).catalog_and_pins(r,app,rows)
            return app.load("link_origins",r.ROOT).material_conflict(
                selected[0],digest,{**inventory["documents"],**pins},app.load("relink",r.ROOT),review["version_matches"])
        mismatch = conflict()
        require(a.unassigned or not mismatch,
                "conflicting sources, use --unassigned for a neutral review copy")
        if a.archive:
            item,body,extension = history.rescue(r,app,a.archive,digest)
        elif a.package:
            api = Materials(r,app)
            folder = external(a.package[0],r,app)
            require(not target.is_relative_to(folder),"keep recovery outside the backup")
            manifest,read = api.verify(folder,a.package[1],max_member=api.capture.LIMIT)
            copies = [m for m in manifest["files"] if m["sha256"]==digest
                      and Path(m["path"]).suffix.casefold() in api.gate.MEDIA]
            require(copies,"no matching media in verified package")
            entry = copies[0]
            r.events["text"](entry["path"],r.UNSAFE_CARD)
            require(0<entry["bytes"]<=api.capture.LIMIT,"unsupported recovery size")
            item = dict(file=entry["path"],bytes=entry["bytes"],sha256=digest,manifest_sha256=a.package[1])
            body = read(entry["path"])
            require(r.sha(body)==digest,"backup file changed")
            try:
                extension = api.capture.suffix(body)
            except ValueError:
                raise ValueError("selective media recovery requires PNG, JPEG, PDF or TIFF") from None
        else:
            copies = archived_notes(db,r,app,{digest}).get(digest,[])
            require(copies,"no matching stored text version")
            item = copies[0]
            require(0<item["bytes"]<=MAX_JSON,"unsupported recovery size")
            body, = db.execute("select body from versions where id=?",(item["version"],)).fetchone()
            require(r.sha(body)==digest,"version changed")
            extension = ".txt"
        shared = sum(row.get("sha256","").strip().lower()==digest for _,row in rows)
        result = dict(schema=1,workspace=workspace,revision=r.revision(db),artifact_id=None if a.unassigned else a.artifact,
                      unassigned=a.unassigned,shared_source_review=disputed,foreign_digest_conflict=foreign,
                      digest_conflict=mismatch,
                      sha256=digest,source=item,shared_digest_rows=shared,output=digest+extension,
                      human_review_required=True,original_verified=False,register_changed=False)
        plan = r.sha(app.load("dispatch",r.ROOT).encode([result,str(target),a.package,a.archive,a.artifact]))
        result.update(review_sha256=plan,restored=False)
        if a.approve is not None:
            require(plan==a.approve,"stale recovery plan")
            require(shutil.disk_usage(target.parent).free>=RESERVE+len(body),"disk reserve")
            with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                stage = Path(tmp)/"data"
                r.private(stage)
                output = stage/result["output"]
                app.write_new(output,body)
                require(r.boundary["read_private"](output,limit=len(body))==body)
                with redirect_stdout(io.StringIO()):
                    r.verify_snapshot(db,True)
                if a.package:
                    api.verify(folder,a.package[1],max_member=api.capture.LIMIT)
                if a.archive:
                    require(history.rescue(r,app,a.archive,digest)==(item,body,extension),
                            "archive changed during rescue")
                require(conflict()==mismatch,"material conflict changed")
                external(a.target,r,app,new=True)
                app.recheck()
                require(workspace==r.workspace_id() and os.path.samestat(parent,target.parent.lstat()))
                r.case_format["publish"](stage,target)
            result["restored"] = True
        app.recheck()
        print(json.dumps(result,sort_keys=True))
