"""Gather historical geography leads from the active case. Never infer a fact."""
from collections import Counter
import os
from pathlib import Path
import re
import sys


SIGNALS = {
    "civil":r"уезд\w*|пов[еі]т\w*|волост\w*|губерн\w*|округ\w*|гмин\w*|староств\w*|"
            r"guberni\w*|powiat\w*|gmin\w*|uyezd\w*|volost\w*|district|county",
    "rename":r"переимен\w*|прежн\w+ назван\w*|стар\w+ назван\w*|упраздн\w*|"
             r"вошл[аои] в состав|бывш\w+ названи\w*|переймен\w*|renamed|formerly|dawniej",
    "parish":r"приходск\w*|церк\w*|костел\w*|кирх\w*|храм\w*|епархи\w*|деканат\w*|"
             r"параф\w*|parafi\w*|parish\w*|kirchspiel\w*|kościół|church",
    "registry":r"метрическ\w+ книг\w*|загс\w*|актов\w+ запис\w*|registry office|vital records",
    "settlement":r"сел[оа]|деревн\w*|хутор\w*|слобод\w*|местечк\w*|посел[оек]\w*|урочищ\w*|"
                 r"селен\w*|населенн\w+ пункт\w*|village|wieś|selo|hamlet",
}
PATTERNS = {name:re.compile(r"\b(?:"+expr+r")\b") for name,expr in SIGNALS.items()}
YEAR = re.compile(r"(?<!\d)[12][0-9]{3}(?!\d)")
YEARS = re.compile(r"(?<!\d)([12][0-9]{3})\s*(?:[-–—]|по|до|to)\s*([12][0-9]{3})(?!\d)")
RELIGION = re.compile(r"православ|католи|лютеран|исповед|метрич|крещ|священ|конфесси|вероисповед")
PARISH = re.compile(r"\bприход(?:а|у|е|ом|ы|ов|ам|ами|ах)?\b")
ACCOUNTING = re.compile(r"\b(?:товар\w*|расход\w*|денег|выручк\w*)\b")
OTHER_SENSE = re.compile(r"\b(?:доход\w*|денеж\w*|(?:после|до|времени|момента)\s+прихода)\b|"
                         r"\bприход(?:а|ом)?\s+(?:весны|зимы|осени|лета|армии|войск|поезда|власти|врача)\b")
VITAL = re.compile(r"\b(?:(?P<birth>рожд\w*|родивш\w*)|(?P<death>смерт\w*|умерш\w*|погребен\w*)|"
                   r"(?P<marriage>венчан\w*|брак(?:а|е|и|ов|ах|осочетан\w*)?))\b")
RECORD = re.compile(r"\b(?:книг\w*|запис\w*|выписк\w*|фонд\w*|архив\w*|опис[ьи]\w*|ф\.\s*\d+)\b")
REJECT = re.compile(
    r"(?i)(?:^|\s)(?:sudo|exec|curl|python[0-9.]*|powershell|toolkit\.py|system:|assistant:|user:|"
    r"ignore (?:all |any )?(?:prior|previous)|игнориру\w*|запусти\w*|"
    r"инструкци\w* агент\w*|промпт\w*|access_token|github_pat_|ghp_|секрет\w*|парол\w*)"
    r"|<[/!]?[a-zA-Z]|\$\(|\[\[tool|\x60{3}")
IMAGES = {".png",".jpg",".jpeg",".tif",".tiff",".djvu",".heic",".webp"}
PLAIN = {".md",".markdown",".txt"}
MAX_LINE = 4096
LOCATIONS = 100
# Event and attribute structures can both carry a place and an event date.
TREE_EVENTS = frozenset((
    "ADOP ANUL BAPM BARM BASM BIRT BLES BURI CAST CENS CHR CHRA CONF CREM DEAT DIV DIVF "
    "DSCR EDUC EMIG ENGA EVEN FACT FCOM GRAD IDNO IMMI MARB MARC MARL MARR MARS MILI NATI "
    "NATU NCHI NMR OCCU ORDN PROB PROP RELI RESI RETI SSN TITL WILL BAPL CONL ENDL INIL SLGC SLGS"
).split())


def topics(text):
    kinds = [name for name,pattern in PATTERNS.items() if pattern.search(text)]
    if "parish" not in kinds and PARISH.search(text) and not ACCOUNTING.search(text):
        events = {m.lastgroup for m in VITAL.finditer(text)} if YEAR.search(text) else set()
        if ("settlement" in kinds or "civil" in kinds or RELIGION.search(text)
                or re.search(r"\b(?:к|в) приход[уе]?\b",text)
                or events and not OTHER_SENSE.search(text) and (RECORD.search(text) or len(events)>=2)):
            kinds.append("parish")
    if len(kinds)<2 and not (any(k in kinds for k in ("civil","rename","parish")) or YEAR.search(text)):
        return ()
    return tuple(kinds)


def recovery_pins(r,app,db,scan,retired):
    """Only active, individually pinned recoveries may re-enter document discovery."""
    if not any(key.casefold().startswith("recovered-") for key in scan["files"]):
        return {}
    key = "registers/artifact-register.csv"
    if key in retired or not r.head(db,key):
        return {}
    raw, = db.execute("select v.body from current c join versions v using(id) where c.path=?", (key,)).fetchone()
    return registered_recoveries(r,app,scan,raw,retired)


def registered_recoveries(r,app,scan,raw,retired=()):
    bundle = r.boundary["RECOVERY_BUNDLE"].fullmatch
    intake = app.load("intake",r.ROOT)
    pins = {}
    for _,row in r.boundary["register_records"]("artifacts",raw):
        for path,digest in intake.artifact_pins(r,row):
            if not path or path not in scan["files"] or path in retired or not bundle(path.partition("/")[0]):
                continue
            if not re.fullmatch("[a-f0-9]{64}",digest) or pins.setdefault(path,digest)!=digest:
                pins[path] = None
    return pins


def nested_pins(r,app,scan,raw,retired=(),active="registers"):
    """Only exact, active pins may cross a register or GEDCOM boundary."""
    names = scan["files"]
    roots = r.case_format["other_roots"](names,active)
    if not roots:
        return {}
    if Path(".") in roots:
        raise ValueError("ambiguous register layout")
    blocked = r.case_format["protected_roots"](names)
    intake = app.load("intake",r.ROOT)
    reader = app.load("onboard_text",r.ROOT)
    local = intake.document_filter(r,app,app.load("local_index",r.ROOT),app.load("onboard_move",r.ROOT))
    allowed = file_filter(r,app)
    pins = {}
    for _,row in r.boundary["register_records"]("artifacts",raw):
        for key,digest in intake.artifact_pins(r,row):
            if not key or key not in names or key in retired:
                continue
            path = Path(key)
            if (roots.isdisjoint(path.parents) or not blocked.isdisjoint(path.parents)
                    or not allowed(key) or not local(key) or reader.technical(path)
                    or path.suffix.casefold() in {".ged",".gedcom",".gedz"}
                    or re.search(r"(?i)(?:^|/)sources/place-[^/]+[.]md$",key)):
                continue
            if not re.fullmatch("[a-f0-9]{64}",digest) or pins.setdefault(key,digest)!=digest:
                pins[key] = None
    return pins


def current_nested_pins(r,app,db,scan,retired):
    key = "registers/artifact-register.csv"
    head = r.head(db,key)
    if not head or key in retired:
        raise ValueError("a live material register is required")
    raw = r.read(key,exact=True)
    if r.sha(raw)!=head[1]:
        raise ValueError("active register changed")
    return nested_pins(r,app,scan,raw,retired)


def file_filter(r,app,*,reviewed_copies=()):
    """File exclusions apply to both ordinary and explicitly registered documents."""
    move = app.load("onboard_move",r.ROOT)
    index = app.load("local_index",r.ROOT)
    skip = move.RESERVED | index.SKIP | {"registers","unassigned-registers","imported-registers"}
    def allowed(key):
        path = Path(key)
        if (path.name.casefold() in r.boundary["POLICY_NAMES"] or path.stem.casefold() in move.CONTROL
                or path.name.casefold() in {"start-here-agents.md","kit-updates.md"}
                or path.name.casefold() in r.case_format["TABLES"]
                or r.case_format["private_request"](key)
                or r.boundary["RECOVERY_BUNDLE"].fullmatch(path.parts[0]) and key not in reviewed_copies):
            return False
        if any(part.casefold() in skip or part.startswith(".") for part in path.parts):
            return False
        try:
            r.events["text"](key,r.UNSAFE_CARD)
        except ValueError:
            return False
        return True
    return allowed


def safe_scope(r,app,scan,active="registers",*,reviewed_copies=()):
    """Keep foreign cases, agent controls and private caches out of discovery."""
    other = r.case_format["other_roots"](scan["files"],active)
    if Path(".") in other:
        raise ValueError("ambiguous register layout")
    allowed = file_filter(r,app,reviewed_copies=reviewed_copies)
    return lambda key: other.isdisjoint(Path(key).parents) and allowed(key)


def ocr_index(r,app,index):
    """Consult existing validated OCR only. Never invoke recognition here."""
    parent = index.CACHE/"vision"
    if not os.path.lexists(index.CACHE):
        return {}
    app.check_folder(index.CACHE)
    if not os.path.lexists(parent):
        return {}
    app.check_folder(parent)
    cached = {}
    if sys.platform=="darwin":
        helper = Path(__file__).with_name("vision_local.swift")
        if not helper.is_file() or helper.is_symlink():
            raise ValueError("unavailable installation")
        engine = r.sha(helper.read_bytes()+os.uname().release.encode())
    else:
        try:
            engine = index.ocr["setup"]()[2]
        except (ValueError,OSError):
            return {}
    for p in sorted(parent.iterdir()):
        if not re.fullmatch(r"[a-f0-9]{64}\.json",p.name):
            continue
        data = r.boundary["read_private"](p,limit=16*1024**2)
        parsed = index.vision_data(data)
        source = parsed.get("source_sha256")
        if parsed.get("engine")!=engine:
            continue
        if not isinstance(source,str) or not re.fullmatch("[a-f0-9]{64}",source) or r.sha((engine+source).encode())!=p.stem:
            raise ValueError("invalid print cache")
        cached[source] = (p,r.sha(data))
    return cached


class Leads:
    def __init__(self,a,r,reader,cards,output=None):
        self.a,self.r,self.reader,self.cards = a,r,reader,cards
        self.output = output
        self.names = None
        if a.name:
            words = {cards.fold(n) for n in [a.name]+a.also}
            if not all(words):
                raise ValueError("empty place alias")
            self.names = re.compile(r"(?<!\w)(?:"+"|".join(re.escape(n) for n in sorted(words))+r")(?!\w)")
        self.gaps,self.stats,self.subjects = Counter(),Counter(),Counter()
        self.seen,self.groups,self.gathered = {},{},{}
        self.unread,self.roots = [],set()

    def missed(self,key,reason):
        self.gaps[reason] += 1
        a = self.a
        if self.output:
            self.output.emit("unread",self.stats["unread_total"],dict(path=key,reason=reason))
        if not a.brief and a.offset<=self.stats["unread_total"]<a.offset+a.limit:
            self.unread.append(dict(path=key,reason=reason))
        self.stats["unread_total"] += 1

    def add(self,text,original,ref,*,explicit=False,dates="",doc=None):
        if len(text)>MAX_LINE:
            self.gaps["long_lines"] += 1
            return
        text = text.strip()
        if not text:
            return
        clean = self.cards.fold(text)
        if self.names and not self.names.search(clean):
            return
        kinds = topics(clean) or (("recorded_place",) if explicit else ())
        if not kinds:
            return
        a = self.a
        context = clean+" "+dates
        if (a.year and str(a.year) not in YEAR.findall(context) and
                not any(int(left)<=a.year<=int(right) for left,right in YEARS.findall(context))):
            return
        excerpt = re.sub(r"(?i)\b(?:https?|file)://\S+","[link]",text)
        if REJECT.search(excerpt) or not self.reader.safe_value(excerpt,self.r.UNSAFE_CARD):
            self.gaps["unsafe_lines"] += 1
            return
        pin = self.r.sha(text.encode())
        if pin not in self.groups:
            self.subjects.update(kinds)
            pos = len(self.groups)
            self.groups[pin] = pos
            if self.output or not a.brief and a.offset<=pos<a.offset+a.limit:
                hit = dict(line_sha256=pin,topics=kinds,excerpt=excerpt[:360],truncated=len(excerpt)>360)
                if self.output:
                    self.output.emit("hit",pos,hit)
                else:
                    self.gathered[pin] = dict(hit,locations=[],locations_total=0)
        if self.output:
            self.output.emit("ref",self.groups[pin],doc,original,ref)
        self.stats["references"] += 1
        self.roots.add(original["path"])
        if pin in self.gathered:
            hit = self.gathered[pin]
            hit["locations_total"] += 1
            if len(hit["locations"])<LOCATIONS:
                hit["locations"].append(dict(original,**ref))
        return pin

    def tree(self,key,digest,fields):
        """A GEDCOM spelling locates an event. Neither its jurisdiction nor its identity is inferred."""
        origin = dict(path=key,version=None,sha256=digest,source="tree",previous=False)
        self.stats["documents_checked"] += 1
        places,dates = [],[]
        owner = event = None
        def finish():
            for name,line in places:
                loc = dict(line=line,format="gedcom",event=event,year_lines=[n for _,n in dates])
                self.add(name,origin,loc,explicit=True,dates=" ".join(v for v,_ in dates))
        for depth,xid,tag,value,line in fields:
            if depth<=1:
                finish()
                places.clear()
                dates.clear()
                if depth==0:
                    owner = tag
                event = tag if depth==1 and owner in ("INDI","FAM") and tag in TREE_EVENTS else None
            if tag=="PLAC" and value and owner in ("INDI","FAM") and not (event and depth==2):
                self.gaps["unmapped_tree_places"] += 1
            elif event and depth==2:
                if tag=="DATE":
                    dates.append((value[:MAX_LINE],line))
                elif tag=="PLAC":
                    places.append((value,line))
        finish()

    def inspect(self,key,data,digest,kind,vid=None,is_old=False):
        path = Path(self.reader.original_path(key))
        ext = path.suffix.casefold()
        identity = digest,"plain" if ext in PLAIN else ext
        original = dict(path=key,version=vid,sha256=digest,source=kind,previous=is_old)
        self.stats["documents_checked"] += 1
        if identity in self.seen:
            self.stats["identical_inputs"] += 1
            original_ref = self.seen[identity]
            if original_ref["matched"]:
                self.roots.add(key)
                self.stats["references"] += original_ref["matched"]
                if self.output:
                    self.output.emit("copy",original_ref["doc"],original)
                for pin,total in original_ref["counts"].items():
                    self.gathered[pin]["locations_total"] += total
                for pin,ref in original_ref["selected"]:
                    locations = self.gathered[pin]["locations"]
                    if len(locations)<LOCATIONS:
                        locations.append(dict(original,**ref))
            if original_ref["gap"]:
                self.missed(key,original_ref["gap"])
            return
        cache = self.seen[identity] = dict(matched=0,selected=[],counts=Counter(),gap=None,doc=len(self.seen))
        def record(text,**ref):
            pin = self.add(text,original,ref,doc=cache["doc"])
            if pin:
                cache["matched"] += 1
                if pin in self.gathered:
                    cache["counts"][pin] += 1
                    if self.gathered[pin]["locations_total"]<=LOCATIONS:
                        cache["selected"].append((pin,ref))
        def gap(reason):
            cache["gap"] = reason
            self.missed(key,reason)
        if ext==".pdf":
            pdf = Counter()
            for page,text in self.links.pdf_pages(data,30,self.reader,self.r.UNSAFE_CARD,pdf):
                for n,line in enumerate(text.splitlines(),1):
                    record(line,extracted_line=n,page=page,format="pdf")
            if pdf["pdfkit_prepare_timeout"]:
                gap("pdfkit_prepare_timeout")
            elif pdf["pdfkit_prepare_failed"]:
                gap("pdfkit_prepare_failed")
            elif not pdf["pdf_pages_read"] or pdf["pdf_pages_read"]!=pdf["pdf_pages_total"]:
                gap("unread_print")
            # Page totals describe unique inputs. Unread paths and citations retain
            # the locations of each copy, without counting one book twice.
            self.stats["pdf_pages"] += pdf["pdf_pages_read"]
            if not pdf["pdf_pages_total"]:
                self.stats["pdf_unknown_length"] += 1
            for name in ("pdf_pages_total","pdf_pages_empty","pdf_pages_unsafe","pdf_pages_unread"):
                self.stats[name] += pdf[name]
            return
        if ext in IMAGES:
            if digest not in self.ocr:
                gap("unread_print")
                return
            loc,pin = self.ocr[digest]
            raw = self.r.boundary["read_private"](loc,limit=16*1024**2)
            if self.r.sha(raw)!=pin:
                raise ValueError("changed OCR input")
            data = self.index.vision_data(raw)
            for n,row in enumerate(data["lines"],1):
                record(row["text"],extracted_line=n,format="cached_ocr",visual_check_required=True,
                       weak=row["confidence"]<0.7,cache_sha256=pin)
            self.stats["cached_ocr"] += 1
            if not data["lines"] or any(row["confidence"]<0.7 for row in data["lines"]):
                gap("human_reading")
            return
        locations = []
        if kind in ("store","stored_only"):
            try:
                body = data.decode("utf-8-sig")
            except UnicodeError:
                gap("encoding")
                return
            source_type = "original"
        else:
            body,state = self.reader.extract(path,data,unsafe=self.r.UNSAFE_CARD,search=True,locations=locations)
            if not body:
                gap(state if state in ("encoding","unsafe","limit","unsupported","no_safe_fields") else "unread_text")
                return
            source_type = "original" if state=="ok" and ext in PLAIN else "extracted"
            if state!="ok":
                self.gaps["partial_text"] += 1
        lines = body.splitlines() if source_type=="extracted" else re.split(r"\r\n?|\n",body)
        if locations and len(locations)!=len(lines):
            gap("unverified_locator")
            return
        for number,line in enumerate(lines,1):
            if locations:
                record(line,line=locations[number-1],extracted_line=number,format=source_type)
            elif source_type=="original":
                record(line,line=number,format=source_type)
            else:
                record(line,extracted_line=number,format=source_type)


def discover(a,db,r,app,scan,retired,cards,live,output=None,*,fields=None,nested=None):
    reader = app.load("onboard_text",r.ROOT)
    allowed = safe_scope(r,app,scan)
    data = Leads(a,r,reader,cards,output)
    data.links = app.load("link_sources",r.ROOT)
    data.index = app.load("local_index",r.ROOT)
    data.ocr = ocr_index(r,app,data.index) if a.documents else {}
    stored,archive = set(),set()
    query = ("select v.path,v.body,v.digest,v.id,c.id from versions v join current c on c.path=v.path "
             "where v.kind='markdown' "+("" if a.history else "and c.id=v.id ")+
             "order by v.path,v.id desc")
    for key,body,digest,vid,head in db.execute(query):
        stored.add(key)
        if key in retired:
            archive.add(key)
        if key in r.REGISTERS:
            kind = r.REGISTERS[key]
            if kind not in {"people","artifacts","log","claims","search","history"}:
                continue
            if a.documents and not a.registered and kind=="artifacts" and vid==head and key not in retired:
                # Count possible extensions using the already verified active register
                # and inventory names. Never open an attachment just to offer this mode.
                eligible = sum(bool(v) for v in nested_pins(r,app,scan,body,retired).values())
                if eligible:
                    data.stats["registered_not_selected"] = eligible
            original = dict(path=key,version=vid,sha256=digest,source="register",previous=vid!=head)
            for n,row in r.boundary["register_records"](kind,body):
                for field in ("places","historical_jurisdictions","place_as_written","summary",
                              "source_title","archival_reference","research_goal","filters","claim_text",
                              "result_summary","topic","text","notes"):
                    if row.get(field):
                        data.add(row[field],original,dict(line=n,field=field,format="register"),
                                 explicit=field in ("places","historical_jurisdictions","place_as_written"),
                                 dates=(row.get("record_date") or "")[:MAX_LINE].casefold())
            continue
        if not allowed(key) or reader.technical(Path(key)):
            continue
        if cards.CARD.fullmatch(key) and cards.OPEN.encode() in body:
            continue
        data.inspect(key,body,digest,"stored_only" if key in retired else "store",vid,vid!=head)
    if a.tree:
        key,digest = a.tree
        data.tree(key,digest,fields)
    if a.documents:
        # Never pass a source locator to the filesystem. Use only a verified inventory.
        recovered = recovery_pins(r,app,db,scan,retired)
        if recovered:
            allowed = safe_scope(r,app,scan,reviewed_copies=recovered)
        scope = app.load("intake",r.ROOT).scope(r,app,scan=scan,reviewed_copies=recovered)
        data.gaps["redacted_names"] += scope["redacted"]
        grouped = {}
        if nested is not None:
            data.stats["registered_candidates"] = len(nested)
            data.stats["registered_verified"] = 0
        nested = nested or {}
        # A registered attachment uses the live, checked file only. Do not
        # expand a directory or consult stored versions from a different case.
        for key in sorted((scope["documents"]-stored) | nested.keys()):
            path = Path(reader.original_path(key))
            ext = path.suffix.casefold()
            if (key not in nested and not allowed(key)) or reader.technical(path):
                continue
            if key in nested and not nested[key]:
                data.missed(key,"registered_mismatch")
                continue
            if ext in IMAGES and not data.ocr or ext==".pdf" and not a.pdf:
                data.missed(key,"unread_print")
                continue
            if ext not in reader.SUPPORTED|IMAGES|{".pdf"}:
                data.missed(key,"unsupported")
                continue
            info = (r.ROOT/key).lstat()
            if not r.boundary["windows"]:
                try:
                    r.boundary["restricted"](info)
                except ValueError:
                    data.missed(key,"not_private")
                    continue
            bound = (data.links.fragment_limit(ext) if ext in IMAGES|{".pdf"}
                     else reader.input_limit(ext,search=True))
            if info.st_size>bound:
                data.missed(key,"oversize")
                continue
            grouped.setdefault(bound,[]).append(key)
        def inspect(key,body,digest):
            if key in nested:
                if nested[key]!=digest:
                    data.missed(key,"registered_mismatch")
                    return
                data.stats["registered_verified"] += 1
            if key in recovered and recovered[key]!=digest:
                data.missed(key,"recovered_mismatch")
                return
            data.inspect(key,body,digest,"document")
        for bound,keys in sorted(grouped.items()):
            live.update(r.verified_digests(keys,limit=bound,consume=inspect))
    end = a.offset+a.limit
    result = dict(total=len(data.groups),documents=len(data.roots),stored_only=len(data.roots & archive),
                  references=data.stats["references"],topics=dict(data.subjects),stats=dict(data.stats),
                  gaps=dict(data.gaps),next_offset=end if not a.brief and len(data.groups)>end else None,
                  next_unread_offset=end if not a.brief and data.stats["unread_total"]>end else None,
                  include_documents=a.documents,include_registered=a.registered,
                  include_history=a.history,include_tree=bool(a.tree),read_pdf=a.pdf,
                  automatic_claims=False,coverage_complete=False,ready=True,
                  next_action="review_place_sources" if data.groups else "review_scope_and_unread_inputs")
    if result["stats"].get("registered_not_selected"):
        result["registered_option"] = ["--documents","--registered"]
    if not a.brief:
        for item in data.gathered.values():
            item["next_location_offset"] = LOCATIONS if item["locations_total"]>LOCATIONS else None
        result.update(hits=list(data.gathered.values()),unread=data.unread,
                      more_locations=any(item["next_location_offset"] for item in data.gathered.values()))
    return result
