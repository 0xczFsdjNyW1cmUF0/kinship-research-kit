"""Offline shift benchmark. Build one disposable fictional case, never read a user case."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
KIT=ROOT/"toolkit.py"
PROFILER="""import cProfile,runpy,sys,json,os
report=sys.argv[1]
sys.argv=sys.argv[2:]
prof=cProfile.Profile()
try:
    prof.runcall(runpy.run_path,sys.argv[0],run_name="__main__")
finally:
    # Keep distinct module loads. Flattening stats by filename can lose duplicate code objects.
    with open(report,"x",encoding="utf-8") as f:
        json.dump([(os.path.basename(x.code.co_filename),x.code.co_name,x.callcount-x.reccallcount,x.totaltime)
                   for x in prof.getstats() if hasattr(x.code,"co_name")] +
                  [("builtin",x.code,x.callcount-x.reccallcount,x.totaltime)
                   for x in prof.getstats() if isinstance(x.code,str)],f)
"""
PHASES={"verified_documents":("research.py","verify_documents"),"workspace":("boundary.py","workspace"),"store":("research.py","verify_snapshot"),
        "discovery":("register_sync.py","discover"),"inventory":("local_first.py","inventory_snapshot"),
        "index":("onboard_check.py","index_status"),"links":("relink.py","inspect"),
        "plan":("project_flow.py","review_plan"),"verified_files":("research.py","verified_digests"),
        "skill":("skill_changes.py","inspect"),"archive_members":("toolkit.py","archive_manifest"),
        "archive_pin":("research.py","check_search_archive"),"sqlite":("research.py","_validate_contents"),
        "index_rows":("research.py","check_rows"),"fts":("research.py","native_fts"),
        "write":("research.py","ingest"),"backup":("research.py","backup"),
        "refresh":("project_flow.py","refresh_index"),"close":("project_flow.py","close_project"),
        "indexes":("local_index.py","inventory"),"read_index":("local_index.py","read"),
        "load":("toolkit.py","load"),"compile":("builtin","<built-in method builtins.compile>"),
        "paths":("private_sqlite.py","check_family"),
        "member_lookup":("builtin","<built-in method posix.listdir>")}


def encode(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def runtime():
    files=[KIT,*sorted(path for path in (ROOT/"tools").glob("*.py")
                       if not path.name.startswith(("test_","benchmark")))]
    return sha256(encode([(p.name,sha256(p.read_bytes()).hexdigest()) for p in files])).hexdigest()


def profile(path):
    stats=json.loads(path.read_bytes())
    result={}
    for key,(module,name) in PHASES.items():
        data=[row for row in stats if row[1]==name and row[0]==module]
        # A session shares the transaction and the inventory between readers.
        # Do not count reviewed_question a second time inside legacy review_plan.
        if not data and key in ("inventory","plan"):
            alternate={"inventory":("research_session.py","inventory"),
                       "plan":("project_flow.py","reviewed_question")}[key]
            data=[row for row in stats if tuple(row[:2])==alternate]
        result[key]=[sum(v[2] for v in data),round(sum(v[3] for v in data),6)]
    return result


class Fixture:
    def __init__(self,home,options):
        self.home=home
        self.options=options
        self.env=dict(os.environ,HOME=str(home),USERPROFILE=str(home))
        self.env.pop("KRK_SKILL_ROOT",None)
        self.work=home/"active"
        self.marker=home/"profile.json"
        self.marker.write_bytes(encode({"workspace":str(self.work)}))
        self.selection=["--profile",self.marker] if options.profile else ["--workspace",self.work]

    def call(self,*args,body=None,label=None,selection=None):
        command=[sys.executable,"-IB","-X","utf8"]
        if label and not self.options.no_profile_metrics:
            path=self.home/(label+".prof")
            command+=["-c",PROFILER,path]
        command+=[KIT,*(self.selection if selection is None else selection),*args]
        start=time.perf_counter()
        proc=subprocess.run(command,input=b"" if body is None else encode(body),
                            cwd=self.home,env=self.env,capture_output=True)
        elapsed=time.perf_counter()-start
        if not label:
            require(proc.returncode==0,f"setup failed {args[:2]} {proc.stderr[:180]!r}")
            return proc.stdout
        info={"seconds":round(elapsed,6),"exit":proc.returncode,"response_bytes":len(proc.stdout)}
        if not self.options.no_profile_metrics:
            info["phases"]=profile(path)
        try:
            result=json.loads(proc.stdout)
        except (ValueError,TypeError):
            result={}
        if proc.returncode:
            info["stop"]=result.get("error",result.get("next_action","failed"))
            if not result:
                print(proc.stderr[-180:],file=sys.stderr)
        return result,info

    def setup(self):
        doc=json.loads(self.call("doctor","--self-test",selection=[]))
        require(doc["schema"]==1 and doc["self_test"]=="passed" and not doc["problems"],"doctor failed")
        before=time.perf_counter()
        src=self.home/"source"
        src.mkdir()
        tables=runpy.run_path(str(ROOT/"tools/test_case.py"))["TABLES"]
        for name,value in sorted(tables.items()):
            (src/name).write_bytes(value.encode())
        initial=["--workspace",self.home/"original"]
        pin=json.loads(self.call("case","inspect",src,"--json",selection=initial))["sha256"]
        self.call("case","import",src,pin,selection=initial)
        args=self.call("store","backup",selection=initial).decode().splitlines()[-1].rsplit(" ",1)
        self.call("restore",*args,"--cards-v2")
        rev=json.loads(self.call("store","drift","--json"))["revision"]
        template=json.loads((ROOT/"examples/card.json").read_bytes())
        cards=[dict(template,id="note-"+str(i),summary=f"Research note {i}") for i in range(self.options.notes)]
        base=json.loads((ROOT/"examples/search-card.json").read_bytes())
        event=base["searches"][0]
        events=[dict(event,id=f"event-{i}",link="confirmed",people=["P1"],query=f"Previous {i}",
                     locator=f"sheet {i}",result="not_found",coverage="complete",reviewed=event["range"],
                     timestamp=event["date"]+"T12:00:00+03:00",repeat_reason="different sheet") for i in range(11)]
        cards.append(dict(base,id="previous",people=["P1"],searches=events))
        batch=self.home/"notes.jsonl"
        batch.write_bytes(b"".join(encode(row)+b"\n" for row in cards))
        raw=batch.read_bytes()
        reply=json.loads(self.call("store","record","--author","reader","--revision",str(rev),
                                   "--jsonl",batch,sha256(raw).hexdigest()))
        require(len(reply["records"])==len(cards),"missing cards")
        self.revision=reply["revision"]
        dataset=sha256(encode(tables)+raw)
        for i in range(self.options.documents):
            key=f"records/{i//100:04d}/{i:06d}.txt"
            path=self.work/key
            path.parent.mkdir(exist_ok=True,parents=True)
            data=f"Fictional page {i} of the sample register.\n".encode()
            path.write_bytes(data)
            dataset.update(encode(key)+data)
        prep=time.perf_counter()-before
        started=time.perf_counter()
        self.call("index","refresh","--initialize")
        index=time.perf_counter()-started
        summary=json.loads(self.call("store","summary","--json"))
        require(summary["events"]==11 and summary["research_cards"]==len(cards),"missing event or note")
        counts={key:summary.get(key) for key in ("research_cards","cards_without_searches",
                                                "events","verified_range_events","verified_ranges")}
        if "verified_ranges" in summary:
            require(summary["cards_without_searches"]==self.options.notes and summary["verified_ranges"]==0,
                    "notes or incomplete scopes credited as page coverage")
        return dict(dataset_sha256=dataset.hexdigest(),revision=self.revision,setup_s=round(prep,6),
                    first_index_s=round(index,6),files=self.options.documents,notes=self.options.notes,counts=counts)

    def write_cycle(self,turn):
        """One synthetic append, import, independent live check, preview and confirmed close."""
        steps={}
        def step(name,*args):
            result,stats=self.call(*args,label=f"write-{turn}-{name}")
            require(not stats["exit"],"write measurement failed: "+name+" "+str(stats.get("stop")))
            steps[name]=stats
            return result
        target=self.work/"WORKLOG.md"
        data=target.read_bytes()+f"Fictional search note {turn}.\n".encode()
        target.write_bytes(data)
        step("import","store","import","--base",str(self.revision),"--author","coordinator",
             "--file","WORKLOG.md",sha256(data).hexdigest())
        step("verify","store","verify","--live")
        preview=step("preview","project","close","--json")
        self.revision+=1
        require(preview.get("revision")==self.revision and not preview.get("closed"),"stale close preview")
        receipt=step("close","project","close","--json","--revision",str(self.revision))
        require(receipt.get("closed") and receipt.get("revision")==self.revision and receipt.get("index_verified")
                and receipt.get("backup_verified") and target.read_bytes()==data,"incomplete close")
        return dict(steps=steps,all_s=round(sum(x["seconds"] for x in steps.values()),6),
                    verified=True,revision=self.revision)

    def question(self,reader):
        return dict(reader=f"reader-{reader}",claim="C1",registered=True,
                    plan=dict(people=["P1"],resource="demo",locator="Volume 2",query=f"Question {reader}",
                              variants=[],period="1900",range="1-20",fonds="1",inventory="2",
                              filters="birth",resource_version="edition"))

    def separate(self,label,reader,started):
        req=self.question(reader)
        base=["research","prepare","--registered","--claim",req["claim"],"--json","--plan-stdin"]
        cmd=base
        steps=[]
        pages=[]
        first=None
        for i in range(1,4):
            answer,info=self.call(*cmd,body=req["plan"],label=f"{label}-{reader}-{i}")
            steps.append(info)
            if info["exit"]:
                break
            if first is None:
                first=round(time.perf_counter()-started,6)
            pages.append(answer)
            cmd=answer.get("next_page_argv",[*base,"--page",str(i+1)])
        return steps,pages,first

    def measure(self,mode,readers,label):
        op,opening=self.call("project","open","--json",label=label+"-open")
        require(not opening["exit"] and op.get("revision")==self.revision,"open failed "+str(opening.get("stop")))
        state={"index_verified":op["index_verified"],"ready":op["ready"],"links":op["links"],
               "unresolved":op["links"]["unresolved"]}
        started=time.perf_counter()
        if mode=="separate":
            with ThreadPoolExecutor(max_workers=readers) as executor:
                jobs=[executor.submit(self.separate,label,i,started) for i in range(readers)]
            results=[job.result() for job in jobs]
            steps=[entry for row,_,_ in results for entry in row]
            first=min((mark for _,_,mark in results if mark is not None),default=None)
            packs=[pages for _,pages,_ in results]
        else:
            body=dict(schema=1,requests=[self.question(i) for i in range(readers)])
            dest=self.home/("packets-"+label)
            response,step=self.call("research","prepare","--session","--registered","--json","--into",dest,
                                    body=body,label=label+"-pack")
            steps=[step]
            first=None
            packs=[]
            for i,rec in enumerate(response.get("deliveries",[])):
                name=f"reader-{i+1:04d}.json"
                require(rec["file"]==name,"unexpected output")
                raw=(dest/name).read_bytes()
                require(sha256(raw).hexdigest()==rec["sha256"],"packet changed")
                packet=json.loads(raw)
                require(packet["reader"]==self.question(i)["reader"],"misrouted packet")
                require(packet["plan"]==self.question(i)["plan"],"misrouted question")
                if first is None and not step["exit"]:
                    first=round(time.perf_counter()-started,6)
                packs.append(packet["pages"])
                step["response_bytes"]+=len(raw)
        elapsed=time.perf_counter()-started
        completeness=[]
        evidence=[]
        for pages in packs:
            if len(pages)!=3:
                completeness.append(False)
                continue
            require(all(p["revision"]==self.revision and p["pages"]==3 and p["page"]==i
                        and not p["network_authorized"] and p["repeat_check"]["decision"]=="new"
                        for i,p in enumerate(pages,1)),"changed answer")
            require(len({p["page_sha256"] for p in pages})==3 and
                    len({p["review_sha256"] for p in pages})==1,"mixed page receipts")
            records=[record for p in pages for record in p["local_evidence"]["confirmed_searches"]]
            require(len(records)==11 and len({encode(r) for r in records})==11,"changed evidence")
            evidence.append([{key:p["local_evidence"][key] for key in ("subjects","support","against",
                          "confirmed_searches","unconfirmed_searches","scan_holds")} for p in pages])
            completeness.append(True)
        return dict(mode=mode,readers=readers,open=opening,status=state,first_s=first,all_s=round(elapsed,6),
                    evidence_sha256=sha256(encode(evidence)).hexdigest(),pages=sum(map(len,packs)),
                    completed=sum(completeness),refusals=sum(int(bool(t["exit"])) for t in steps),
                    walks=sum(t["phases"]["workspace"][0] for t in steps) if not self.options.no_profile_metrics else None,
                    steps=steps)


def summarize(report):
    """Cold means the first cycle, never an OS cache flush. Times include process startup."""
    import statistics
    import math
    def aggregate(runs):
        values=[x["all_s"] for x in runs]
        groups=[x["steps"] for x in runs]
        rows=[list(g.values()) if type(g) is dict else g for g in groups]
        return dict(rounds=len(values),first_run_s=values[0],
                    median_repeat_s=statistics.median(values[1:]) if len(values)>1 else None,
                    median_s=statistics.median(values),p95_s=sorted(values)[math.ceil(.95*len(values))-1],
                    calls=sum(map(len,rows)),
                    response_bytes=sum(step["response_bytes"] for group in rows for step in group))
    if "writes" in report:
        report["summary"]={"writes":aggregate(report["writes"])}
    else:
        report["summary"]={f"{m}-{n}":aggregate([row for row in report["runs"]
                               if (row["mode"],row["readers"])==(m,n)])
                           for m,n in sorted({(x["mode"],x["readers"]) for x in report["runs"]})}
    if sys.platform in ("linux","darwin"):
        import resource
        peak=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        report["peak_child_kib_including_setup"]=peak//1024 if sys.platform=="darwin" else peak


def main():
    os.umask(0o077)
    def offline(event,args):
        if event.startswith("socket."):
            raise PermissionError("offline")
    sys.addaudithook(offline)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--documents",type=int,default=1862)
    p.add_argument("--notes",type=int,default=618)
    p.add_argument("--rounds",type=int,default=1)
    p.add_argument("--write-cycle",action="store_true",help="measure import, verify, close preview and confirmation separately")
    p.add_argument("--readers",type=int,nargs="+",default=[1,3])
    p.add_argument("--profile",action="store_true",help="select the test case by its private profile")
    p.add_argument("--mode",choices=("separate","session","both"),default="both")
    p.add_argument("--no-profile-metrics",action="store_true",help="disable cProfile instrumentation")
    opts=p.parse_args()
    require(opts.documents>=0 and opts.notes>=0 and opts.rounds>0 and all(1<=n<=32 for n in opts.readers),
            "invalid benchmark size")
    require(shutil.disk_usage(tempfile.gettempdir()).free>5*1024**3+128*1024**2,"insufficient disk space")
    report=dict(schema=1,platform=platform.system(),machine=platform.machine(),python=platform.python_version(),
                runtime_sha256=runtime(),harness_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                runs=[],metrics="inclusive phase times overlap" if not opts.no_profile_metrics else "wall time only")
    with tempfile.TemporaryDirectory() as name:
        fixture=Fixture(Path(name).resolve(),opts)
        report.update(fixture.setup())
        if opts.write_cycle:
            report["writes"]=[fixture.write_cycle(turn) for turn in range(opts.rounds)]
            require(runtime()==report["runtime_sha256"],"software changed during measurement")
            summarize(report)
            print(json.dumps(report,indent=2))
            return
        for turn in range(opts.rounds):
            for readers in opts.readers:
                modes=["separate","session"] if opts.mode=="both" else [opts.mode]
                for mode in modes[::-1] if turn%2 else modes:
                    load=os.getloadavg()[0] if hasattr(os,"getloadavg") else None
                    result=fixture.measure(mode,readers,f"r{len(report['runs'])}")
                    report["runs"].append(dict(result,load1=load))
                    print(mode,readers,result["completed"],result["refusals"],result["walks"],
                          result["first_s"],result["all_s"],file=sys.stderr,flush=True)
        for n in opts.readers:
            signatures={r["evidence_sha256"] for r in report["runs"] if r["readers"]==n and r["completed"]==n}
            require(len(signatures)<=1,"different evidence returned")
        require(runtime()==report["runtime_sha256"],"software changed during measurement")
        summarize(report)
        print(json.dumps(report,indent=2))
    if any(r["readers"]!=r["completed"] or r["refusals"] for r in report["runs"]):
        raise SystemExit(2)


if __name__=="__main__":
    main()
