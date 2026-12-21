"""Generate a separate, disposable review database and a new hypothesis file."""
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import shutil
import tempfile


def database(files,rows):
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            PRAGMA foreign_keys=ON;
            PRAGMA user_version=1;
            CREATE TABLE files(path TEXT PRIMARY KEY, sha256 TEXT NOT NULL, state TEXT NOT NULL);
            CREATE TABLE mentions(id INTEGER PRIMARY KEY, path TEXT REFERENCES files,
                line INTEGER, end_line INTEGER, name TEXT, review INTEGER, ged_id TEXT UNIQUE);
            CREATE INDEX by_name ON mentions(name);
            CREATE TABLE events(subject INTEGER REFERENCES mentions, kind TEXT, value TEXT);
            CREATE TABLE pending_events(subject INTEGER REFERENCES mentions, kind TEXT, value TEXT);
            CREATE TABLE mention_details(subject INTEGER REFERENCES mentions, field TEXT, value TEXT);
            CREATE INDEX by_detail ON mention_details(field,value);
            CREATE TABLE links(subject INTEGER REFERENCES mentions, role TEXT, relative INTEGER REFERENCES mentions);
            CREATE VIEW review_queue AS SELECT * FROM mentions WHERE review=1;
        """)
        db.executemany("INSERT INTO files VALUES (?,?,?)",files)
        offset = 0
        for row in rows:
            def mention(key,i):
                ged_id = None if row["review"] else f"I{offset+i}"
                return db.execute("INSERT INTO mentions(path,line,end_line,name,review,ged_id) VALUES(?,?,?,?,?,?)",
                                  (row["path"],row["line"],row.get("end_line",row["line"]),row[key],row["review"],ged_id)).lastrowid
            subject = mention("name",1)
            for field in ("place","birth_place","death_place","event_type","event_date"):
                if row.get(field):
                    db.execute("INSERT INTO mention_details VALUES (?,?,?)",(subject,field,row[field]))
            for i,key in enumerate(("father","mother","spouse"),2):
                if row[key]:
                    db.execute("INSERT INTO links VALUES (?,?,?)",(subject,key,mention(key,i)))
            for key in ("birth","death"):
                if row[key]:
                    statement = ("INSERT INTO pending_events VALUES (?,?,?)" if row["review"]
                                 else "INSERT INTO events VALUES (?,?,?)")
                    db.execute(statement,(subject,key,row[key]))
            if not row["review"]:
                offset += 4
        db.commit()
        if db.execute("pragma integrity_check").fetchall()!=[("ok",)] or db.execute("pragma foreign_key_check").fetchone():
            raise ValueError("invalid derived database")
        if not hasattr(db,"serialize"):
            raise ValueError("SQLite serialization required for draft")
        return db.serialize()


def prepare(r,app,data,*,supplement=False):
    reader = app.load("onboard_text",r.ROOT)
    people = app.load("onboard_people",r.ROOT)
    ged = app.load("onboard_ged",r.ROOT)
    files,rows,seen = [],[],set()
    def priority(item):
        suffix = Path(item["path"]).suffix.lower()
        order = {".csv":0,".tsv":1,".md":2,".markdown":2,".txt":3}
        return order.get(suffix,4),item["path"]
    for item in sorted(data["routing"]["copy"],key=priority):
        path,digest = item["path"],item["sha256"]
        suffix = Path(path).suffix.lower()
        state = "human_reading"
        if item["kind"] not in {"document","note","media"}:
            state = "outside_scope"
        elif digest in seen:
            state = "duplicate"
        elif suffix in {".txt",".md",".markdown",".csv",".tsv"}:
            raw = r.read(path,exact=True)
            if r.sha(raw)!=digest:
                raise ValueError("changed draft source")
            text,status = reader.extract(path,raw)
            if status=="ok":
                state = "no_pattern"
                for row in people.extract(text,suffix):
                    row.update(path=path,sha256=digest)
                    if len(rows)>=50000:
                        raise ValueError("select a smaller set for review")
                    rows.append(row)
                    state = "candidates"
                    seen.add(digest)
        files.append((path,digest,state))
    if supplement:
        # Never allocate identifiers that could be mistaken for the supplied tree.
        for row in rows:
            row["review"] = True
    active = [row for row in rows if not row["review"]]
    states = Counter(state for _,_,state in files)
    payload = {"review.sqlite":database(files,rows)}
    counts = Counter()
    if active:
        raw = ged.render(active)
        for level,xid,tag,value in app.load("validate_gedcom",r.ROOT).validated_fields(raw):
            if level==0:
                counts[tag]+=1
        if counts["SOUR"]!=len(active):
            raise ValueError("draft source count mismatch")
        payload["draft.ged"] = raw
    report = dict(schema=1,plan_sha256=data["sha256"],kinship_verified=False,ready=False,
                  status="draft" if active else "review_only",files=len(files),states=dict(states),
                  excluded=len(data["excluded"])+len(data["routing"]["excluded"]),ignored=data["ignored"],
                  duplicate_files=states["duplicate"],human_reading=states["human_reading"],
                  review_rows=len(rows)-len(active),draft_rows=len(active),individuals=counts["INDI"],
                  families=counts["FAM"],links={k:sum(bool(row[k]) for row in active) for k in ("father","mother","spouse")},
                  pending_events=sum(bool(row[k]) for row in rows if row["review"] for k in ("birth","death")),
                  events={k:sum(bool(row[k]) for row in active) for k in ("birth","death")},
                  outputs={k:r.sha(v) for k,v in payload.items()}, next_action="verify_originals_and_identities")
    return report,payload


def generate(r,app,data,destination,rescan,recheck):
    onboard = app.load("onboard",r.ROOT)
    target,parent = onboard.checked_output(destination,r,app)
    report,payload = prepare(r,app,data)
    active = report["draft_rows"]
    payload["review.json"] = onboard.encode(report)
    publish(r,app,data,destination,rescan,recheck,onboard,target,parent,payload)
    print(json.dumps(report))
    return 0 if active else 2


def publish(r,app,data,destination,rescan,recheck,onboard,target,parent,payload):
    def check_target():
        recheck()
        current,info = onboard.checked_output(destination,r,app)
        if current!=target or not os.path.samestat(info,parent):
            raise ValueError("changed draft destination")
    check_target()
    reserve = app.load("onboard_move",r.ROOT).RESERVE
    if shutil.disk_usage(target.parent).free < reserve+sum(map(len,payload.values())):
        raise ValueError("draft disk reserve")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        app.check_folder(Path(tmp))
        stage = Path(tmp)/"draft"
        stage.mkdir(mode=0o700)
        app.check_folder(stage)
        original = stage.lstat()
        for key,body in payload.items():
            app.write_new(stage/key,body)
            if r.boundary["read_private"](stage/key)!=body:
                raise ValueError("draft verification failed")
        if rescan()["sha256"]!=data["sha256"]:
            raise ValueError("changed draft plan")
        check_target()
        app.check_folder(stage)
        if (not os.path.samestat(stage.lstat(),original) or set(os.listdir(stage))!=set(payload)
                or any(r.boundary["read_private"](stage/k)!=v for k,v in payload.items())):
            raise ValueError("changed draft files")
        r.case_format["publish"](stage,target)
