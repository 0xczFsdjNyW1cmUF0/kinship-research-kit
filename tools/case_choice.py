"""Read-only comparison of discovered register sets for one isolated import."""
from pathlib import Path


def layout(r, groups, directory, scan):
    """Use the same document boundary for comparison and import."""
    folder = r.ROOT / directory
    if ".toolkit-v1" in scan["names"][r.ROOT]:
        return folder, True

    def group(path):
        return path.relative_to(r.ROOT).as_posix() in groups

    if folder.name == "registers" and folder != r.ROOT:
        if group(folder.parent):
            return folder, True
        source = folder.parent
    else:
        if group(folder / "registers"):
            return folder, True
        source = folder
    # Recognized document subfolders may themselves contain a different case.
    for name in ("sources", "photos"):
        child = source / name
        if group(child) or group(child / "registers"):
            return folder, True
    return source, False


def _candidate(r, groups, directory, scan):
    fmt = r.case_format
    missing = sorted(fmt["REQUIRED"].difference(groups[directory]))
    files = {name: r.read((Path(directory) / name).as_posix(), exact=True)
             for name in sorted(groups[directory])}
    item = dict(directory=directory, missing=missing, rows={}, documents={}, copies=[],
                csv_sha256={k: r.sha(v) for k, v in files.items()},
                references_valid=None, eligible=False)
    if missing:
        return item
    try:
        item["rows"] = fmt["audit"](files, r.boundary)
    except ValueError:
        item["references_valid"] = False
        return item
    item["references_valid"] = True
    source, csv_only = layout(r, groups, directory, scan)
    if not csv_only:
        for folder in (source, source / "sources", source / "photos"):
            for name in sorted(scan["names"].get(folder, ())):
                path = folder / name
                key = path.relative_to(source).as_posix()
                relative = path.relative_to(r.ROOT).as_posix()
                if relative in scan["files"] and fmt["document"](key):
                    data = r.read(relative, exact=True)
                    item["documents"][key] = r.sha(data)
                    if b"\0" in data:
                        return item
                    try:
                        data.decode("utf-8-sig")
                    except UnicodeError:
                        return item
    item["eligible"] = True
    return item


def choose(r, groups, scan, *, selected=None, boundaries=None):
    """Prefer a complete audited set reaching every maximum. Never infer recency."""
    if scan["issues"]:
        raise ValueError("incomplete scan")
    candidates = [_candidate(r, boundaries or groups, key, scan) for key in sorted(groups)
                  if selected is None or key==selected]
    valid = [item for item in candidates if item["eligible"]]
    result = dict(candidates=candidates, selected_group=None, selection_reason="no_valid_group")
    if not valid:
        return result
    for item in valid:
        item["copies"] = [other["directory"] for other in valid
                          if other is not item and item["csv_sha256"] == other["csv_sha256"]]

    def coverage(item):
        rows = item["rows"]
        return tuple(rows.get(name, -1) for name in r.case_format["TABLES"]) + (len(item["documents"]),)

    maxima = tuple(map(max, zip(*(coverage(item) for item in valid))))
    best = [item for item in valid if coverage(item) == maxima]
    if not best or any(item["csv_sha256"] != best[0]["csv_sha256"]
                       or item["documents"] != best[0]["documents"] for item in best):
        result["selection_reason"] = "ambiguous"
        return result
    result.update(selected_group=best[0]["directory"],
                  selection_reason="identical_copies" if len(best) > 1 else
                  "only_valid_group" if len(valid) == 1 else "most_complete")
    return result
