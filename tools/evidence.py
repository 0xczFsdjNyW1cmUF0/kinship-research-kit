"""Read-only projections over an already verified store transaction."""
from collections import defaultdict
import hashlib
import json
import re


def ids(row, field):
    return list(dict.fromkeys(x.strip() for x in re.split("[;,]", row.get(field, "")) if x.strip()))


def digest(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()


class Snapshot:
    def __init__(self, db, cutoff, case, boundary):
        # Older stores have version IDs, not a transaction-boundary journal.
        if not db.execute("select 1 from versions where id=?", (cutoff,)).fetchone():
            raise ValueError("unavailable version cutoff")
        self.cutoff = cutoff
        self.rows = defaultdict(dict)
        self.links = defaultdict(lambda: defaultdict(list))
        self.docs = {}
        self.leads = set()
        self.physical_groups = case["physical_groups"]
        files = {}
        for path, vid, checksum in db.execute("""
                select v.path,v.id,v.digest from versions v join
                (select path,max(id) id from versions where id<=? and kind='markdown'
                 group by path) x using(id)""", (cutoff,)):
            self.docs[path] = dict(version=vid, sha256=checksum)
            name = path.removeprefix("registers/")
            if name == path or name not in case["TABLES"]:
                continue
            data, = db.execute("select body from versions where id=?", (vid,)).fetchone()
            files[name] = data
            kind = case["TABLES"][name]
            primary = boundary["FIELDS"][kind].split()[0]
            for line, row in boundary["register_records"](kind, data):
                key = row[primary].strip()
                if kind == "history":
                    entry = case["history_key"](key, row)
                    self.links[key]["history"].append(entry)
                    key = entry
                if kind=="artifacts" and case["lead_only"](row):
                    self.leads.add(key)
                self.rows[kind][key] = dict(fields=row, key=path, line=line, version=vid,
                                            row_sha256=digest(row), file_sha256=checksum)
                if kind=="relations":
                    projected = case["relationship"](row)
                    if projected is not row:
                        self.rows[kind][key]["normalized"] = projected
                field = {"relations":"claim_ids", "artifacts":"related_claim_ids"}.get(kind)
                if field:
                    for claim in ids(row, field):
                        self.links[claim][kind].append(key)
        case["audit"](files, boundary)

    def claim(self, key, *, brief=False):
        report = dict(claim_id=key, cutoff=self.cutoff, kinship_verified=False,
                      independence_verified=False, reviewer=None, gaps=[])
        if key not in self.rows["claims"]:
            return dict(report, state="missing")
        claim = self.rows["claims"][key]
        fields = claim["fields"]
        links = self.links[key]
        artifacts = self.rows["artifacts"]
        support = ids(fields, "artifact_ids")
        against = ids(fields, "contradicting_artifact_ids")
        groups = defaultdict(list)
        for aid in support:
            if aid in self.leads:
                report["gaps"].append(dict(artifact_id=aid,reason="search lead only"))
                continue
            group = artifacts[aid]["fields"].get("independence_group", "").strip()
            if group and not re.search("[;,]", group):
                groups[group].append(aid)
            else:
                report["gaps"].append(dict(artifact_id=aid, reason="unknown or ambiguous group"))
        physical=self.physical_groups(artifacts[aid]["fields"] for aids in groups.values() for aid in aids)
        report["distinct_source_sets"]=len(physical)
        report["overlapping_groups"]=[labels for labels in physical if len(labels)>1]
        if report["overlapping_groups"]:
            report["gaps"].append("different declared groups share a file digest")
        if not support:
            report["gaps"].append("no listed support")
        if set(support).intersection(against):
            report["gaps"].append("same artifact on both sides")

        def source(aid):
            record = artifacts[aid]
            # No filesystem access. Resolve literal stored keys only.
            path = record["fields"].get("source_url_or_path", "")
            if aid in self.leads:
                return dict(record,document=None,lead_only=True)
            return dict(record, document=self.docs.get(path))

        related = sorted(set(links["artifacts"]).difference(support, against))
        people = self.rows["people"]
        relations = [self.rows["relations"][i] for i in links["relations"]]
        subjects = ids(fields, "subject_person_ids")
        participants = {pid for r in relations for f in ("person_a_id","person_b_id")
                        for pid in ids(r["fields"], f)}
        relation_ids = {aid for r in relations for f in
                        ("supporting_artifact_ids","contradicting_artifact_ids")
                        for aid in ids(r["fields"], f)}
        for aid in sorted(set(support + against + related) | relation_ids):
            if source(aid)["document"] is None:
                report["gaps"].append(dict(artifact_id=aid, reason="no exact stored document"))
        if brief:
            return dict(report, state="present", text=fields["claim_text"], status=fields["status"],
                        confidence=fields["confidence"], next_action=fields.get("next_action"),
                        subjects=ids(fields,"subject_person_ids"), relationships=links["relations"],
                        support=support, against=against, groups=dict(groups),
                        origin={k:v for k,v in claim.items() if k != "fields"},
                        detail_omitted=True)

        return dict(report, state="present", claim=claim,
                    subjects=[people[i] for i in subjects],
                    other_participants=[people[i] for i in sorted(participants.difference(subjects))],
                    relationships=relations, support=[source(i) for i in support],
                    against=[source(i) for i in against], groups=dict(groups),
                    related=[source(i) for i in related],
                    relationship_sources=[source(i) for i in sorted(relation_ids.difference(
                        support, against, related))],
                    history=[self.rows["history"][i] for i in sorted(links["history"])])

    def dependencies(self):
        for claim, record in self.rows["claims"].items():
            deps = {("claim", claim):record}
            links = self.links[claim]
            fields = record["fields"]
            people = set(ids(fields, "subject_person_ids"))
            sources = set(ids(fields, "artifact_ids") + ids(fields, "contradicting_artifact_ids"))
            sources.update(links["artifacts"])
            for rid in links["relations"]:
                rel = self.rows["relations"][rid]
                deps["relationship", rid] = rel
                for field in ("person_a_id","person_b_id"):
                    people.update(ids(rel["fields"], field))
                for field in ("supporting_artifact_ids","contradicting_artifact_ids"):
                    sources.update(ids(rel["fields"], field))
            for pid in people:
                deps["person", pid] = self.rows["people"][pid]
            for aid in sources:
                artifact = self.rows["artifacts"][aid]
                deps["artifact", aid] = artifact
                path = artifact["fields"].get("source_url_or_path", "")
                if path in self.docs:
                    deps["document", path] = self.docs[path]
            for item in links["history"]:
                deps["history", item] = self.rows["history"][item]
            yield claim, deps


def impact(before, after):
    left = dict(before.dependencies())
    right = dict(after.dependencies())
    affected = []
    for key in sorted(left.keys() | right.keys()):
        old, new = left.get(key, {}), right.get(key, {})
        changes = []
        for dependency in sorted(old.keys() | new.keys()):
            kind, identifier = dependency
            def values(side):
                row = side.get(dependency)
                if row is None:
                    return {}
                return {"sha256": row["sha256"]} if kind == "document" else row["fields"]
            a, b = values(old), values(new)
            if a == b:
                continue
            fields = {f:dict(before=a.get(f), after=b.get(f))
                      for f in sorted(a.keys() | b.keys()) if a.get(f) != b.get(f)}
            changes.append(dict(kind=kind, id=identifier, fields=fields,
                                before_version=old.get(dependency, {}).get("version"),
                                after_version=new.get(dependency, {}).get("version")))
        if changes:
            state = "added" if key not in left else "removed" if key not in right else "changed"
            affected.append(dict(claim_id=key, state=state, changes=changes))
    def unmatched(snapshot):
        unresolved = set()
        for aid, row in snapshot.rows["artifacts"].items():
            if row["fields"].get("source_url_or_path", "") not in snapshot.docs:
                unresolved.add(aid)
        return sorted(unresolved)
    return dict(since=before.cutoff, cutoff=after.cutoff, affected=affected,
                unmatched_artifacts=dict(before=unmatched(before), after=unmatched(after)), kinship_verified=False,
                scope_note="Endpoint differences only. External files and implicit links unchecked.")
