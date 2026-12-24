"""Read bounded pages of one verified recovery report. Persist only explicitly pinned, versioned derivations."""
from collections import Counter, defaultdict
from contextlib import closing
import json
import os
import sys
import hashlib
import platform
from pathlib import Path
import shutil


def brief(report):
    """Project after verification. Never echo identifiers, locations or digest pins."""
    keep = ("schema","revision","read_only","ocr_cache_only","network_authorized",
            "kinship_verified","coverage_complete","next_action","counts","file_review",
            "byte_coverage","shared_digest_groups","review_shared_sources","without_complete_pins_by_reference")
    summary = {k:report[k] for k in keep if k in report}
    data = report["recovery"]
    lines = defaultdict(list)
    warnings = defaultdict(list)
    for item in data["items"]:
        lines[item["decision"]].append(item["line"])
        for flag in ("incomplete","shared_source_review","digest_conflict","suffix_mismatch",
                     "multiple_case_codes","invalid_digest","scan_review"):
            if item[flag]:
                warnings[flag].append(item["line"])
        if item["register_people"]["incomplete"]:
            warnings["partial_people"].append(item["line"])
    sources,kinds = Counter(),Counter()
    for source in data.get("sources_checked",()):
        kinds[source["kind"]] += 1
        for key in ("members","read","skipped","digest_hits","partial_text","unreadable_text",
                    "catalog_not_document_snapshot"):
            sources[key] += source["counts"].get(key,0)
    visual = data.get("visual_comparisons",{})
    ocr = data["ocr"]
    summary["recovery"] = dict(
        total=data["total"],returned=len(data["items"]),next_offset=data["next_offset"],
        page_counts=data["page_counts"],material_counts=data.get("material_counts",{}),register_lines=dict(lines),warnings=dict(warnings),
        citation_files_skipped=data.get("citation_files_skipped",0),
        metadata=data["metadata"],sources_by_kind=dict(kinds),source_counts=dict(sources),
        origins=len(data["origin_pins"]),archive_groups=len(data["archive_groups"]),
        extract_scan_links=len(data["extract_scan_links"]),
        extract_scan_links_incomplete=data["extract_scan_links_incomplete"],
        human_review_queue=len(data["human_review_queue"]),
        human_queue_truncated=any(item["incomplete"] for item in data["human_review_queue"]),
        ocr=dict(images=len(ocr),reused=sum(x["reused"] for x in ocr),weak=sum(x["weak"] for x in ocr)),
        visual=dict(requested=bool(visual),complete=visual.get("complete"),
                    counts=dict(Counter(pair["relation"] for pair in visual.get("pairs",())))),
        links_modified=False,details_omitted=True,human_review_required=True,original_verified=False)
    for key in ("derived_cache","visual_scan"):
        if key in data:
            summary["recovery"][key] = data[key]
    return summary


def cache_path(r,app,path,*,new=False):
    target = app.load("materials",r.ROOT).external(path,r,app,new=new)
    if app.load("skill_changes",r.ROOT).protected_output(target,app):
        raise ValueError("keep recovery caches outside skill installations")
    return target


class Cache:
    """Bound serialized, deterministic derivations. Never cache a read or a verdict."""
    def __init__(self):
        self.data = {}
        self.used = 0
        self.visual_sha256 = None
        self.hits = Counter()
        self.misses = Counter()
        self.previous = {}
        self.scope = None

    @staticmethod
    def context(r,app):
        # A restore or engine change must never inherit an earlier projection.
        modules = sorted(p for p in app.TOOLS.glob("*.py") if not p.name.startswith("test_"))
        versions = [(p.name,r.sha(p.read_bytes())) for p in [app.CODE/"toolkit.py",*modules]]
        return dict(schema=1,workspace=r.workspace_id(),kit=app.KIT_VERSION,
                    engine=r.sha(json.dumps(versions).encode()),python=sys.version,os=platform.platform())

    def start(self,r,app,source):
        self.scope = self.context(r,app)
        self.unique = r.unique_object
        if not source:
            return
        path,pin = source
        cache_path(r,app,path)
        raw = r.reviewed_input(path,pin,"recovery cache",limit=16*1024**2)
        try:
            obj = json.loads(raw.decode("utf-8"),object_pairs_hook=r.unique_object)
            entries = obj["entries"]
            if (set(obj)!={"scope","entries"} or obj["scope"]!=self.scope or not isinstance(entries,dict) or len(entries)>16384 or
                    any(len(k)!=64 or not isinstance(v,str) or not v.isascii() for k,v in entries.items())):
                raise ValueError
            self.previous = {k:v.encode("ascii") for k,v in entries.items()}
        except (ValueError,TypeError,KeyError,RecursionError):
            raise ValueError("invalid or outdated recovery cache; rebuild without --reuse-cache") from None

    def finish(self,r,app,target):
        if self.context(r,app)!=self.scope:
            raise ValueError("recovery engine or workspace changed")
        status = dict(reused=dict(self.hits),computed=dict(self.misses),retained=len(self.data),
                      inputs_rechecked=True,workspace_modified=False)
        if target:
            dest = cache_path(r,app,target,new=True)
            data = json.dumps(dict(scope=self.scope,entries={k:v.decode("ascii") for k,v in self.data.items()}),
                              separators=(",",":"),sort_keys=True).encode()
            if len(data)>16*1024**2 or shutil.disk_usage(dest.parent).free<3*1024**3+len(data):
                raise ValueError("recovery cache exceeds storage budget")
            app.write_new(dest,data)
            if r.boundary["read_private"](dest,limit=len(data))!=data:
                raise ValueError("recovery cache verification failed")
            status["saved_sha256"] = r.sha(data)
        return status

    def derive(self,kind,key,compute):
        slot = hashlib.sha256(json.dumps([kind,key],sort_keys=True).encode()).hexdigest()
        if slot in self.data:
            self.hits[kind] += 1
            return json.loads(self.data[slot])
        raw = self.previous.pop(slot,None)
        if raw is not None:
            self.hits[kind] += 1
            try:
                value = json.loads(raw,object_pairs_hook=self.unique)
                if json.dumps(value,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode()!=raw:
                    raise ValueError
            except (TypeError,ValueError,RecursionError):
                raise ValueError("invalid derived entry; rebuild without --reuse-cache") from None
        else:
            self.misses[kind] += 1
            value = compute()
            raw = json.dumps(value,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode()
        # Copy forward only entries actually used in this inventory.
        if len(self.data)<16384 and self.used+len(raw)<=8*1024**2:
            self.data[slot] = raw
            self.used += len(raw)
        return value


class Session:
    def __init__(self,r,app,options,recheck):
        self.r,self.app,self.options,self.recheck = r,app,options,recheck
        self.cache = Cache()

    def bind(self,inventory,baseline,selected,retired,pending,printed,queue,media,receipt_names):
        """Keep only the verified page and inputs for its closing checks."""
        self.inventory,self.baseline,self.selected = inventory,baseline,selected
        self.retired,self.pending,self.printed = retired,pending,printed
        self.receipt_names = receipt_names
        self.by_case,self.by_frame = defaultdict(list),defaultdict(list)
        for line,row,_ in queue:
            codes,frames,many = media.coordinates(
                row.get("archival_reference","")+" "+row.get("source_url_or_path",""))
            if len(codes)==1:
                code, = codes
                self.by_case[code].append(line)
                if len(frames)==1 and not many:
                    self.by_frame[code,next(iter(frames))].append(line)

    def verify_inputs(self,source):
        """Re-read protected bytes before disclosing a saved result. No lock while idle."""
        r,app,a = self.r,self.app,self.options
        root = r.ROOT.lstat()
        with r._sqlite_guard["directory_lock"](r.ROOT/"evidence-v1",root):
            if not os.path.samestat(root,r.ROOT.lstat()):
                raise ValueError("workspace changed")
            source.execute("begin")
            try:
                r.verify_documents(source,self.retired)
                if list(r.review["scan_rows"](source))!=self.pending:
                    raise ValueError("scan review changed")
                catalog,pins = self.inventory()
                receipts = set()
                app.load("local_first",r.ROOT).include_captures(r,app,catalog,receipts=receipts)
                if catalog!=self.baseline or pins!=self.selected or receipts!=self.receipt_names:
                    raise ValueError("materials changed; refresh recovery")
                if a.print_image:
                    current,_ = app.load("link_media",r.ROOT).print_index(r,app,a.print_image)
                    if current!=self.printed:
                        raise ValueError("print evidence changed")
                archive = app.load("link_archive",r.ROOT)
                for name,pin in a.archive:
                    path = archive.source(r,app,name,pin)
                    if path.suffix.casefold()==".zip":
                        if r.sha(r.boundary["read_private"](path,limit=archive.ZIP_LIMIT))!=pin:
                            raise ValueError("selected ZIP changed")
                    else:
                        archive.snapshot_stamp(path,pin,r)
            finally:
                source.rollback()

    def answer(self,query,report):
        data = report["recovery"]
        items = data["items"]
        if set(query)=={"visual"} and ("visual_scan" in data or "visual_comparisons" in data):
            start = query["visual"]
            copies = data.get("byte_duplicates",[])
            if type(start) is not int or not 0<=start<=len(copies):
                raise ValueError("expected a byte-copy offset")
            return dict(schema=1,revision=report["revision"],visual_scan=data.get("visual_scan"),
                        visual_comparisons=data.get("visual_comparisons"),byte_duplicates=copies[start:start+32],
                        next_copy_offset=start+32 if len(copies)>start+32 else None,
                        human_review_required=True,coverage_complete=False,links_modified=False,
                        network_authorized=False,kinship_verified=False)
        if set(query)=={"lines"} or set(query)=={"artifacts"}:
            field = "lines" if "lines" in query else "artifacts"
            which = "line" if field=="lines" else "artifact_id"
            values = query[field]
            if (not isinstance(values,list) or not 1<=len(values)<=32 or
                    not all(type(x) is int and x>0 if field=="lines" else isinstance(x,str) and x.strip()
                            for x in values) or len(set(values))!=len(values)):
                raise ValueError("select up to 32 distinct lines or artifact IDs")
            mapping = {item[which]:item for item in items}
            if not set(values)<=mapping.keys():
                raise ValueError("requested item outside verified recovery page")
            chosen = [mapping[x] for x in values]
        elif set(query) in ({"case"},{"case","frame"}):
            code = query["case"]
            if (not isinstance(code,list) or len(code)!=3 or
                    not all(type(x) is int and 0<=x<10**9 for x in code) or
                    "frame" in query and not (type(query["frame"]) is int and 0<=query["frame"]<10**7)):
                raise ValueError("expected numeric fonds, inventory, case and optional frame")
            selected = (self.by_frame.get((tuple(code),query["frame"]),()) if "frame" in query
                        else self.by_case.get(tuple(code),()))
            chosen = [item for item in items if item["line"] in selected]
        else:
            raise ValueError("expected lines, artifacts, case, or refresh")
        ids = {x["artifact_id"] for x in chosen}
        return dict(schema=1,revision=report["revision"],scope="verified recovery page",items=chosen,
                    page_size=len(items),next_offset=data["next_offset"],total=data["total"],
                    coverage_complete=False,links_modified=False,network_authorized=False,
                    human_review_required=True,kinship_verified=False,
                    human_review_queue=[q for q in data["human_review_queue"] if q["artifact_id"] in ids])

    def run(self,inspect,workspace):
        r,app = self.r,self.app
        sync = app.load("register_sync",r.ROOT)
        media = app.load("link_media",r.ROOT) if self.options.visual or self.options.visual_scan else None
        with closing(r.connect(r.DB)) as source:
            def check():
                self.recheck()
                sync.isolated(r.ROOT,{app.MARK,".research-store",".research-archive",".local-index"})
                if self.cache.visual_sha256 is not None and media.comparison_version(r)!=self.cache.visual_sha256:
                    raise ValueError("comparison helper changed")
                if (r.workspace_id()!=workspace or r.session_stamp(source)!=initial
                        or app.archive_digest(r)!=archive_pin or r.read(app.MARK,exact=True)!=marker):
                    raise ValueError("recovery inputs changed; reopen the project")

            def refresh():
                self.recheck()
                if r.workspace_id()!=workspace:
                    raise ValueError("workspace changed")
                self.cache.hits.clear()
                self.cache.misses.clear()
                result = inspect()
                check()
                summary = brief(result)
                summary.update(ready=True,scope="verified recovery page",
                               reused=dict(self.cache.hits),computed=dict(self.cache.misses))
                print(r.search_json(summary),flush=True)
                return result

            initial = r.session_stamp(source)
            marker = r.read(app.MARK,exact=True)
            archive_pin = app.archive_digest(r)
            report = refresh()
            for raw in iter(lambda:sys.stdin.buffer.readline(65537),b""):
                if len(raw)>65536:
                    raise ValueError("recovery request too large")
                try:
                    query = json.loads(raw.decode("utf-8"),object_pairs_hook=r.unique_object)
                except (ValueError,RecursionError):
                    raise ValueError("invalid recovery request") from None
                if not isinstance(query,dict):
                    raise ValueError("expected a recovery request")
                check()
                if set(query)=={"refresh"} and query["refresh"] is True:
                    report = refresh()
                    continue
                answer = self.answer(query,report)
                self.verify_inputs(source)
                check()
                print(r.search_json(answer),flush=True)
