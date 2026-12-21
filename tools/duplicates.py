"""Look up a private download by exact bytes. Never open record locators."""
import argparse
from collections import defaultdict
import json
import os
import re
from pathlib import Path


def require(ok, message="invalid duplicate lookup"):
    if not ok:
        raise ValueError(message)


def live(r, app, key):
    """Distinguish a missing name from an unsafe file or directory."""
    folder = r.ROOT
    for part in key.split("/"):
        app.check_folder(folder)
        names = os.listdir(folder)
        if part not in names:
            require(not os.path.lexists(folder/part) and
                    not any(r.canonical(name) == r.canonical(part) for name in names),
                    "noncanonical material name, rebuild catalog")
            return None
        folder = folder/part
    return r.read(key, exact=True)


def links(cat, rows, catalog, capture, tree_current, people):
    # A GEDCOM FILE reference, a basename hint and an editorial label have
    # different meanings. Preserve the distinction even when bytes coincide.
    for label, paths in cat["links"].items():
        for key in rows.keys() & set(paths):
            rows[key]["labels"].append(label)
    records = cat["records"]
    for owner, node in records.items():
        kind = node["kind"]
        if kind not in capture.TAGS:
            continue
        for part in node["parts"]:
            tag = part["tag"]
            if tag not in capture.TAGS[kind] | {"OBJE","SOUR","NOTE","SNOTE"}:
                continue
            view = catalog.event_view(records, owner, part)
            direct, hints = set(), set()
            for item in view["records"]:
                direct.update(item["files"])
                hints.update(item["hints"])
            for key in rows.keys() & (direct | hints):
                rows[key]["events"].append(dict(
                    xref=owner, kind=kind, event=tag if tag in capture.TAGS[kind] else None,
                    line=part["line"], link="file" if key in direct else "basename_hint",
                    tree_current=tree_current, person_ids=people.get(owner, [])))


def register_links(r, app, cat, rows):
    """Report person IDs only for explicit paths in a current register."""
    path = "registers/artifact-register.csv"
    if path not in cat["documents"]:
        return None
    data = live(r, app, path)
    if data is None or r.sha(data) != cat["documents"][path]:
        return False
    for line, item in r.boundary["register_records"]("artifacts", data):
        artifact = r.events["text"](item["artifact_id"].strip(), r.UNSAFE_CARD)
        for key in rows.keys() & {item.get("local_path"), item.get("source_url_or_path")}:
            if key not in cat["links"].get(artifact, []):
                continue
            people = [r.events["text"](pid.strip(), r.UNSAFE_CARD)
                      for pid in re.split("[,;]", item["person_ids"]) if pid.strip()]
            declared = item.get("sha256", "").strip().lower()
            agrees = declared == cat["documents"][key] if declared else None
            rows[key]["artifacts"].append(dict(artifact=artifact, line=line, person_ids=people,
                                                declared_hash_matches_catalog=agrees))
    return True


def lookup(a, r, app):
    require(1 <= a.limit <= 100 and a.offset >= 0)
    for path in (a.catalog, a.download):
        require(Path(path).is_absolute())
        app.checked_path(path)
    capture = app.load("capture", r.ROOT)
    catalog = app.load("catalog", r.ROOT)
    gate = app.load("dispatch", r.ROOT)
    index = app.load("local_index", r.ROOT)
    identity = app.load("identity", r.ROOT)
    raw = r.reviewed_input(a.catalog, a.digest, "catalog")
    cat = json.loads(raw, object_pairs_hook=r.unique_object)
    require(type(cat["schema"]) is int and cat["schema"] == 1 and
            cat["workspace"] == r.workspace_id(), "wrong catalog or workspace")
    catalog.check_scope(cat,r,index)
    data = r.reviewed_input(a.download, a.sha256, "download", limit=capture.LIMIT)
    ext = capture.suffix(data)
    tree = gate.selected_file(cat["tree"], {".ged"}, index, tree=True)
    tree_data = live(r, app, tree)
    current = tree_data is not None and r.sha(tree_data) == cat["sha256"]
    people = defaultdict(list)
    history = identity.history(r, app)
    if current and history:
        for (xref,pid), status in identity.live_states(tree, r, app, history).items():
            if status == "confirm":
                people[xref].append(pid)

    keys = set()
    controls = catalog.check_policy_origins(cat,r)
    for key, digest in cat["documents"].items():
        if digest == a.sha256 and key not in controls:
            gate.selected_file(key, gate.MEDIA | catalog.TEXT, index)
            r.events["text"](key, r.UNSAFE_CARD)
            keys.add(key)
    receipts = defaultdict(list)
    trees = {}
    bindings = {}
    for name, key, item in capture.entries(r, app, gate, index):
        if item["sha256"] != a.sha256:
            continue
        require(key.endswith(ext), "capture extension mismatch")
        path = item["tree"]
        if path not in trees:
            body = live(r, app, path)
            trees[path] = (r.sha(body) if body is not None else None, body)
        digest, body = trees[path]
        linked = digest == item["tree_sha256"]
        if linked:
            if path not in bindings:
                bindings[path] = capture.bindings(app, r, body)
            require(capture.valid_event(item, bindings[path]))
        receipts[key].append(dict(item, receipt=name, tree_current=linked,
                                  event_linked=linked and item["line"] > 0,
                                  person_ids=people.get(item["xref"], []) if linked and path == tree else []))

    paths = sorted(keys | receipts.keys())
    rows = {}
    verified = 0
    end = a.offset+a.limit
    # Recheck all byte candidates so totals describe the same population on each page.
    for i, key in enumerate(paths):
        body = live(r, app, key)
        status = "missing" if body is None else "verified" if body == data else "changed"
        verified += status == "verified"
        if a.offset <= i < end:
            rows[key] = dict(file=key, status=status, cataloged=key in keys, events=[],
                             labels=[], artifacts=[], receipts=receipts.get(key, []))
    register_current = register_links(r, app, cat, rows) if rows else None
    if rows:
        links(cat, rows, catalog, capture, current, people)
    require(live(r, app, tree) == tree_data, "tree changed during lookup")
    require(r.reviewed_input(a.download, a.sha256, "download", limit=capture.LIMIT) == data)
    app.recheck()
    return dict(schema=1, sha256=a.sha256, bytes=len(data), tree_current=current,
                matches=list(rows.values()), total=len(paths), verified_count=verified,
                stale_count=len(paths)-verified, next_offset=end if end<len(paths) else None,
                scope="catalog hash candidates and current capture receipts", register_current=register_current,
                gaps=dict(excluded_unsafe=cat["excluded_unsafe"], undecodable=cat["undecodable"],
                          partial_decodes=cat.get("partial_decodes"),other_new_files_checked=False, other_changed_files_checked=False,
                          visual_similarity_checked=False, labels_rechecked=False),
                verified_fact=False, coverage_complete=False, authorized=False)


def main(args, r, app):
    parser = argparse.ArgumentParser(prog="duplicates", allow_abbrev=False)
    for name in ("catalog", "digest", "download", "sha256"):
        parser.add_argument(name)
    parser.add_argument("--json", action="store_true", required=True)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--brief",action="store_true")
    a = parser.parse_args(args)
    try:
        with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1", r.ROOT.lstat()):
            result = lookup(a, r, app)
    except (TypeError, KeyError, IndexError, AttributeError, RecursionError):
        raise ValueError("invalid catalog or receipt") from None
    if a.brief:
        for field in ("sha256","matches","next_offset"):
            del result[field]
        result["details_omitted"] = True
    print(json.dumps(result, sort_keys=True, separators=(",",":")))
