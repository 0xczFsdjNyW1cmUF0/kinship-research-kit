"""One private, read-only snapshot for mixed JSONL lookups."""
import argparse
from contextlib import closing, redirect_stdout
import io
import json
import os
import sys
from types import SimpleNamespace


def require(ok):
    if not ok:
        raise ValueError("invalid or stale lookup session")


def token(value):
    require(isinstance(value,str) and value.strip())
    value.encode("utf-8")
    return value


def request(line,options,r,app,db,retired,header):
    obj = json.loads(line,object_pairs_hook=r.unique_object)
    require(isinstance(obj,dict))
    if "term" in obj or "read" in obj:
        q = r.session_query(line,brief=True)
        if hasattr(q,"read"):
            return r.session_line(db,q,header,retired)
        return r.brief_search(db,q,header,retired)

    def flag(name):
        value = obj.get(name,False)
        require(type(value) is bool)
        return value

    if "person" in obj or "check_search" in obj:
        if "person" in obj:
            require(not obj.keys()-{"person","logs","detail"})
            logs,detail = flag("logs"),flag("detail")
            require(not (logs and detail))
            person = token(obj["person"])
            counts = not (logs or detail)
            if not counts:
                reg = r.review["registers"](db,r.boundary,r.REGISTERS)
                counts = person not in r.review["persons"](reg)
            query = SimpleNamespace(cmd="person",term=person,brief=True,
                                    biography=False,counts=counts,json=True)
        else:
            require(set(obj)=={"check_search"} and isinstance(obj["check_search"],dict))
            logs = False
            query = SimpleNamespace(cmd="check-search",brief=True,json=True)
        with redirect_stdout(io.StringIO()) as out:
            code = r.project_verified(db,query,search_plan=obj.get("check_search"))
        result = json.loads(out.getvalue())
        if code:
            result["status_code"] = code
        if logs and not code:
            result = {k:result[k] for k in ("schema","revision","live","scope","authorized",
                      "gaps","logs") if k in result}
            result.update(details_omitted=True,coverage_complete=False)
        return r.search_json(result)

    offset = obj.get("offset",0)
    require(type(offset) is int and 0<=offset<2**63)
    params = SimpleNamespace(offset=offset,limit=5,brief=not flag("detail"))
    root = r.ROOT.lstat()
    with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
        require(os.path.samestat(root,r.ROOT.lstat()))
        if "claim" in obj:
            require(not obj.keys()-{"claim","registered","detail","offset"})
            params.claim = token(obj["claim"])
            params.registered = flag("registered")
            local = app.load("local_first",r.ROOT)
            r.verify_documents(db,retired,True)
            result = local.verified_claims(params,r,app,db,retired)
            r.verify_documents(db,retired,True)
            if params.brief:
                result = local.brief(result)
        else:
            require(options.catalog)
            params.catalog,params.digest = options.catalog
            if "event" in obj:
                require(not obj.keys()-{"event","detail","offset"})
                pair = obj["event"]
                require(isinstance(pair,list) and len(pair)==2)
                params.xref,params.event = map(token,pair)
                params.also = []
                result = app.load("fact",r.ROOT).locked(params,r,app,db,snapshot_retired=retired)
            else:
                require(not obj.keys()-{"file","offset"} and obj.get("file") is True and options.file)
                params.download,params.sha256 = options.file
                result = app.load("duplicates",r.ROOT).lookup(params,r,app)
                del result["matches"],result["sha256"]
                result.update(details_omitted=True,revision=header["revision"])
        if result.get("next_step")=="human_scan_review":
            result["status_code"] = 2
        return r.search_json(result)


def main(args,r,app):
    p = argparse.ArgumentParser(prog="lookup --session",allow_abbrev=False)
    p.add_argument("--catalog",nargs=2,metavar=("CATALOG","SHA256"))
    p.add_argument("--file",nargs=2,metavar=("FILE","SHA256"))
    options = p.parse_args(args)
    require(not options.file or options.catalog)
    compat = app.load("skill_changes",r.ROOT)
    policy = app.load("agent_link",r.ROOT)
    skill = compat.inspect(None,r,app)
    instructions = policy.inspect_instructions(r,app)
    require(skill["mode"] in ("compatible","standalone") and not instructions["conflict"])
    workspace = r.workspace_id()
    r.private(r.HOME)
    with closing(r.connect(r.DB)) as source:
        initial = r.session_stamp(source)

        def guard():
            app.recheck()
            policy.recheck_instructions(r,app,instructions["review_sha256"])
            require(compat.inspect(None,r,app)==skill and r.workspace_id()==workspace)
            require(r.session_stamp(source)==initial)

        with r.session_snapshot(source,r.SESSION_SHARED_MIB) as (db,retired):
            require(db.execute("pragma integrity_check").fetchall()==[("ok",)])
            require(not db.execute("pragma foreign_key_check").fetchall())
            header = dict(schema=1,revision=r.revision(db),scope="verified memory snapshot")
            guard()
            print(r.search_json(dict(**header,ready=True,network_authorized=False)),flush=True)
            while True:
                raw = sys.stdin.buffer.readline(65537)
                if not raw:
                    return
                require(len(raw)<=65536)
                guard()
                try:
                    line = raw.decode("utf-8")
                    with redirect_stdout(io.StringIO()) as noise:
                        reply = request(line,options,r,app,db,retired,header)
                    require(not noise.getvalue())
                    reply.encode("utf-8")
                except (AttributeError,IndexError,RecursionError,OverflowError) as exc:
                    raise ValueError("invalid lookup request") from exc
                guard()
                print(reply,flush=True)
