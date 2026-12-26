"""Join one pinned skill snapshot to a verified Kit revision, read-only."""
import argparse
from contextlib import closing, redirect_stdout
import csv
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile

TABLES = {"people":"persons","claims":"claims","relations":"relationships",
          "artifacts":"artifacts","log":"searches","history":"claim_history"}


def require(ok, message="unsupported skill snapshot"):
    if not ok:
        raise ValueError(message)


def read_snapshot(path,pin,r,app):
    path = app.load("materials",r.ROOT).external(path,r,app)
    require(path.suffix==".sqlite")
    require(not any(os.path.lexists(p/key) for p in path.parents
                    for key in (".local-index",".research-archive")),"nested snapshot")
    def check():
        require(not any(os.path.lexists(str(path)+suffix) for suffix in
                        ("-wal","-shm","-journal")), "close snapshot sidecars before use")
    check()
    raw = r.reviewed_input(path,pin,"skill snapshot",limit=256*1024**2)
    check()
    require(raw.startswith(b"SQLite format 3\0") and raw[18:20]==b"\x01\x01")
    return raw


def compare(db,case,files,r):
    require(db.execute("pragma skill.application_id").fetchone()==(0x4B524442,))
    objects = {name:kind for _,name,kind,*_ in db.execute("pragma skill.table_list")}
    require(all(objects.get(t)=="table" for t in TABLES.values()))
    require(db.execute("pragma skill.integrity_check(1)").fetchall()==[("ok",)])
    counts = {}
    relation_format = "current"
    for filename,kind in r.case_format["TABLES"].items():
        table = TABLES[kind]
        columns = list(db.execute(f"pragma skill.table_xinfo({table})"))
        require(columns and not any(row[-1] for row in columns))
        names = [row[1] for row in columns]
        require("case_id" in names)
        expected = {}
        primary = r.boundary["FIELDS"][kind].split()[0]
        if filename in files:
            raw = files[filename]
            header = next(csv.reader(io.StringIO(raw.decode("utf-8-sig"),newline="")))
            require(set(header)<=set(names) and "case_id" not in header)
            for _,row in r.boundary["register_records"](kind,raw):
                row[primary] = key = row[primary].strip()
                if kind=="history":
                    row["seq"] = int(row["seq"])
                    key = (key,row["seq"])
                expected[key] = dict(row,case_id=case)
        counts[table] = len(expected)
        variants = {"current":expected}
        if kind=="relations" and filename in files:
            # One complete source or normalized register is admissible. Never
            # mix cells or directions from different projections of the case.
            original = r.case_format["original_relations"](db,raw,r.boundary)
            alternative = original if original!=raw else r.case_format["relationships"](raw,r.boundary)[0]
            if alternative!=raw:
                other = {}
                for _,item in r.boundary["register_records"](kind,alternative):
                    item[primary] = key = item[primary].strip()
                    other[key] = dict(item,case_id=case)
                variants["source" if original!=raw else "normalized"] = other
        # Compare *all* cells, including extra columns from newer skill versions.
        # Columns only present in another case must be NULL here.
        for values in db.execute(f"select * from skill.{table} not indexed where case_id collate binary=?",(case,)):
            row = dict(zip(names,values))
            key = (row[primary],row["seq"]) if kind=="history" else row[primary]
            for label,records in list(variants.items()):
                record = records.pop(key,None)
                if record is None or any(record.get(k)!=v for k,v in row.items()):
                    del variants[label]
            require(variants,"skill register mismatch, reconcile CSV and rebuild snapshot")
        require(all(not rest for rest in variants.values()),"skill register mismatch, reconcile CSV and rebuild snapshot")
        if kind=="relations":
            relation_format = next(iter(variants))
    require(any(counts.values()),"empty case has no verifiable case ID")
    return counts,relation_format


def query(db,path,a,r,app):
    db.execute("pragma query_only=on")
    db.execute("begin")
    with redirect_stdout(io.StringIO()):
        r.verify_snapshot(db,True)
    files = r.case_format["stored"](db)
    r.case_format["audit"](files,r.boundary)
    if r.extended_format(db):
        files["search-log.csv"] = app.load("search_once",r.ROOT).project(db,r,files)[0]
    db.execute("attach database ? as skill",(path.as_uri()+"?mode=ro&immutable=1",))
    rows,relation_format = compare(db,a.case,files,r)
    rev = r.revision(db)
    report = dict(schema=1,case=a.case,revision=rev,rows=rows,sha256=a.sha256,relationship_format=relation_format,
                  scope="selected case register rows only",read_only=True,kinship_verified=False)
    if a.claim:
        result = db.execute("""select s.claim_text,v.id,v.digest from skill.claims s
            join main.current c on c.path='registers/claims-register.csv'
            join main.versions v on c.id=v.id
            where s.case_id collate binary=? and s.claim_id collate binary=?""",(a.case,a.claim)).fetchone()
        require(result,"claim unavailable")
        view = app.load("evidence",r.ROOT).Snapshot(db,rev,r.case_format,r.boundary)
        report["claim"] = view.claim(a.claim,brief=True)
        require(report["claim"].get("text")==result[0],"claim mismatch")
        report.update(register_version=result[1],register_sha256=result[2])
    return report


def main(args,r,app,recheck):
    p = argparse.ArgumentParser(prog="skill-db",allow_abbrev=False)
    p.add_argument("snapshot")
    p.add_argument("sha256")
    p.add_argument("--case",required=True)
    p.add_argument("--claim")
    p.add_argument("--json",required=True,action="store_true")
    a = p.parse_args(args)
    raw = read_snapshot(a.snapshot,a.sha256,r,app)
    app.load("local_index",r.ROOT).check_disk()
    # Never attach the live file. A rebuild can replace its pages at any moment.
    with tempfile.TemporaryDirectory(dir=Path(a.snapshot).parent) as tmp:
        app.check_folder(Path(tmp))
        path = Path(tmp)/"snapshot.sqlite"
        app.write_new(path,raw)
        del raw
        try:
            with closing(r.connect(r.DB)) as db:
                report = query(db,path,a,r,app)
                recheck()
                read_snapshot(a.snapshot,a.sha256,r,app)
        except (sqlite3.Error,KeyError,OverflowError,csv.Error) as exc:
            raise ValueError("unsupported or inconsistent skill snapshot") from exc
    print(json.dumps(report))
