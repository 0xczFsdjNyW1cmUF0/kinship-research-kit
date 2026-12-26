"""Explicit claim reviews, scoped to versioned documents and register rows."""
import argparse
from collections import defaultdict
from contextlib import closing, redirect_stdout
import io
import json
import re


def require(ok):
    if not ok:
        raise ValueError("invalid or stale decision")


def dependencies(snapshot,db,r,api,mappings):
    # Track content transitions per row. Restoring a previous reading after a
    # correction must not resurrect its approval. Unrelated rows stay independent.
    since = {}
    for filename,kind in r.case_format["TABLES"].items():
        path = "registers/"+filename
        field = r.boundary["FIELDS"][kind].split()[0]
        prior = {}
        for vid,body in db.execute("select id,body from versions where path=? order by id",(path,)):
            current = {}
            for _,row in r.boundary["register_records"](kind,body):
                key = row[field].strip()
                if kind=="history":
                    key = r.case_format["history_key"](key,row)
                digest = api.digest(row)
                current[key] = digest
                if prior.get(key)!=digest:
                    since[path,key] = vid
            prior = current
    result = {}
    for claim,deps in snapshot.dependencies():
        items = []
        for (kind,key),value in sorted(deps.items()):
            if kind=="document":
                stamp = value["version"]
                checksum = value["sha256"]
            else:
                stamp = since[value["key"],key]
                checksum = value["row_sha256"]
            items.append([kind,key,checksum,stamp])
            if kind=="person" and key in mappings:
                # The journal is append-only. A later revocation cannot restore
                # an old approval, even when the original pair is confirmed again.
                items.append(["identity",key,mappings[key],stamp])
        result[claim] = items
    return result


def origin_groups(snapshot,key,api):
    # A declared group or shared bytes may join copies. Neither proves independence.
    fields = snapshot.rows["claims"][key]["fields"]
    support = api.ids(fields,"artifact_ids")
    groups = []
    for aid in support:
        if aid in snapshot.leads:
            continue
        row = snapshot.rows["artifacts"][aid]["fields"]
        path = row.get("source_url_or_path","")
        group = row.get("independence_group","").strip()
        digest = snapshot.docs.get(path,{}).get("sha256")
        labels = set()
        if group and not re.search("[;,]",group):
            labels.add(("group",group))
        if digest:
            labels.add(("content",digest))
        ids = {aid}
        for existing in groups[:]:
            if labels & existing[0]:
                labels.update(existing[0])
                ids.update(existing[1])
                groups.remove(existing)
        groups.append((labels,ids))
    # Do not expose arbitrary group values or external URLs.
    return [dict(artifacts=sorted(ids),basis=sorted({kind for kind,_ in labels}) or ["unknown"])
            for labels,ids in groups]


def history(db,r):
    records = defaultdict(list)
    collisions = set()
    for k,v,card,_ in r.review["cards"](db,history=True):
        if not k.startswith("@krk-decision-"):
            continue
        try:
            require(card["branch"]=="review" and card["kind"]=="handoff")
            data = json.loads(card["source"],object_pairs_hook=r.unique_object)
            r.events["fields"](data,"schema workspace claim reviewed_revision author reviewer mode verdict dependencies")
            require(type(data["schema"]) is int and data["schema"]==1 and isinstance(data["claim"],str)
                    and k=="@krk-decision-"+r.sha(data["claim"].encode()))
            require(re.fullmatch("[0-9a-f]{64}",data["workspace"]))
            require(type(data["reviewed_revision"]) is int and data["reviewed_revision"]==v-1)
            require(data["mode"] in ("human","independent") and data["verdict"]==card["status"]
                    and card["status"] in ("approve","reject","revise","withdraw"))
            for field in ("author","reviewer"):
                r.check_author(data[field])
            require(data["mode"]=="human" or data["author"].casefold()!=data["reviewer"].casefold())
            require(db.execute("select author from versions where id=?",(v,)).fetchone()==(data["reviewer"],))
            require(isinstance(data["dependencies"],list) and data["dependencies"])
            claim_found = False
            for kind,key,checksum,stamp in data["dependencies"]:
                require(kind in ("claim","history","document","artifact","relationship","person","identity"))
                require(type(stamp) is int and 0<stamp<v and re.fullmatch("[0-9a-f]{64}",checksum))
                if kind=="history":
                    require(isinstance(key,list) and len(key)==2 and key[0]==data["claim"] and type(key[1]) is int)
                else:
                    require(isinstance(key,str))
                if kind=="claim":
                    require(key==data["claim"])
                    claim_found = True
            require(claim_found)
        except (ValueError,TypeError,KeyError,RecursionError):
            collisions.add(k)
            continue
        records[data["claim"]].append(dict(data,version=v,reason=card["summary"]))
    return records,collisions


def inspect(r,key,rev,deps,records,groups):
    current = {}
    seen = set()
    rows = []
    def index(rows):
        return {(k,tuple(i) if isinstance(i,list) else i):(h,v) for k,i,h,v in rows}
    live = index(deps)
    for record in records:
        prior = index(record["dependencies"])
        changed = sorted(k for k in prior.keys() | live.keys() if prior.get(k)!=live.get(k))
        if record["workspace"]!=r.workspace_id():
            changed.append(("workspace","restored"))
        mode = record["mode"]
        row = dict(record,stale=bool(changed),changed=changed,superseded=mode in seen)
        del row["dependencies"]
        if mode not in seen and not changed and record["verdict"]!="withdraw":
            current[mode] = row
        rows.append(row)
        seen.add(mode)
    review = r.sha(json.dumps([r.workspace_id(),key,rev,deps,records],sort_keys=True).encode())
    return dict(schema=1,claim=key,revision=rev,review_sha256=review,history=rows,current=current,
                dependencies=deps,groups=groups,kinship_verified=False,identity_authenticated=False,
                scope="stored rows, linked documents and recorded mapping decisions only; independence not verified")


def main(args,r,app):
    parser = argparse.ArgumentParser(prog="decisions",allow_abbrev=False)
    sub = parser.add_subparsers(dest="action",required=True)
    for action in ("inspect","queue","record"):
        p = sub.add_parser(action,allow_abbrev=False)
        p.add_argument("--json",action="store_true",required=True)
        if action!="queue":
            p.add_argument("claim")
    p.add_argument("--review",required=True)
    p.add_argument("--author",required=True)
    p.add_argument("--reviewer",required=True)
    p.add_argument("--verdict",required=True,choices=["approve","reject","revise","withdraw"])
    p.add_argument("--reason",required=True)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--human",action="store_true")
    mode.add_argument("--independent",action="store_true")
    a = parser.parse_args(args)
    writing = a.action=="record"
    with closing(r.connect(r.DB,writing)) as db, r._sqlite_guard["directory_lock"](
            r.ROOT/"identity-v1",r.ROOT.lstat()):
        db.execute("begin")
        with redirect_stdout(io.StringIO()):
            r.verify_snapshot(db,True)
        rev = r.revision(db)
        api = app.load("evidence",r.ROOT)
        snapshot = api.Snapshot(db,rev,r.case_format,r.boundary)
        def mappings():
            identity = app.load("identity",r.ROOT)
            journal = identity.history(r,app)
            grouped = defaultdict(list)
            for item in journal:
                grouped[item["person_id"]].append(item["sha256"])
            for tree in sorted({item["tree"] for item in journal}):
                states = identity.live_states(tree,r,app,journal,with_dependencies=True)
                for (xref,pid),state in sorted(states.items()):
                    grouped[pid].append((tree,xref,state))
            return {pid:api.digest(values) for pid,values in grouped.items()}
        before = mappings()
        deps = dependencies(snapshot,db,r,api,before)
        past,collisions = history(db,r)
        if a.action=="queue":
            pending = []
            for key in sorted(deps.keys() | past.keys()):
                report = inspect(r,key,rev,deps.get(key,[]),past[key],[])
                if "@krk-decision-"+r.sha(key.encode()) in collisions:
                    pending.append(dict(claim=key,state="legacy_collision"))
                elif key not in deps or "independent" not in report["current"]:
                    pending.append(dict(claim=key,state="removed" if key not in deps else
                                        "recheck" if past[key] else "unreviewed"))
            print(json.dumps(dict(schema=1,revision=rev,pending=pending,legacy_collisions=len(collisions),kinship_verified=False)))
            return
        key = a.claim
        require("@krk-decision-"+r.sha(key.encode()) not in collisions)
        require(key in deps or (not writing and key in past))
        report = inspect(r,key,rev,deps.get(key,[]),past[key],
                         origin_groups(snapshot,key,api) if key in deps else [])
        if writing:
            require(report["review_sha256"]==a.review)
            r.check_author(a.author)
            r.check_author(a.reviewer)
            require(a.human or a.reviewer.casefold()!=a.author.casefold())
            r.events["text"](a.reason,r.UNSAFE_CARD)
            mode = "human" if a.human else "independent"
            if a.verdict=="withdraw":
                require(mode in report["current"] and report["current"][mode]["reviewer"]==a.reviewer)
            data = dict(schema=1,workspace=r.workspace_id(),claim=key,reviewed_revision=rev,author=a.author,
                        reviewer=a.reviewer,mode=mode,verdict=a.verdict,dependencies=deps[key])
            card = dict(id="krk-decision-"+r.sha(key.encode()),branch="review",kind="handoff",
                        status=a.verdict,summary=a.reason,source=json.dumps(data,sort_keys=True),
                        next="Check original and method before using this decision",
                        base=past[key][0]["version"] if past[key] else 0)
            db.rollback()
            def recheck():
                app.recheck()
                require(mappings()==before)
            version = r.write_cards(db,a.reviewer,[card],expected=rev,decision=True,recheck=recheck)
            report = dict(schema=1,revision=version,claim=key,verdict=a.verdict,kinship_verified=False)
        print(json.dumps(report,sort_keys=True))
