"""Case-local search history. Rebuild bindings from immutable versions in order."""
import csv
import datetime
import hashlib
import io
import json
import re
import unicodedata


class Invalid(ValueError):
    """Fixed diagnostic codes safe to return with a JSONL line number."""


def require(condition, code="invalid_search"):
    if not condition:
        raise Invalid(code)


def fields(obj, names):
    require(isinstance(obj, dict) and set(obj) == set(names.split()))


def sequence(value):
    require(isinstance(value, list))
    return value


def text(value, unsafe):
    require(isinstance(value, str) and value.strip())
    normalized = unicodedata.normalize("NFKC", value)
    require(not unsafe.search(normalized) and not re.search(r"(?i)\b(?:https?|ftp|file|mailto|data):", normalized)
            and not any(unicodedata.category(c) in ("Cc","Cs","Cf") for c in value), "unsafe_content")
    return value


def strings(values, unsafe):
    result = {text(item, unsafe) for item in sequence(values)}
    require(len(result) == len(values), "duplicate_value")
    return result


def identifier(value, unsafe):
    require(re.fullmatch(r"[\w.-]+", text(value, unsafe)), "invalid_identifier")
    return value


def validate_timestamp(value, date):
    # Explicit local date and numeric offset. RFC 3339 -00:00 means unknown.
    if (not isinstance(value,str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
            r"(?:Z|[+-](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00))",value)
            or value.endswith("-00:00") or value[:10] != date):
        raise Invalid("invalid_timestamp")
    try:
        datetime.datetime.fromisoformat(value)
    except ValueError:
        raise Invalid("invalid_timestamp") from None


def index_rows(data, check_quotes):
    """Only a recognized, unambiguous CSV contract can constrain a resource."""
    if not data:
        return {}
    try:
        decoded = data.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(decoded, newline=""), strict=True)
        headers = reader.fieldnames or []
        names = [name.strip().casefold() for name in headers]
        required = {"key","name","aliases","collection","locator_format"}
        if not required.issubset(names):
            return {}
        require(len(headers) == len(set(names)) and all(names) and "\0" not in decoded, "invalid_index")
        check_quotes(decoded)
        reader.fieldnames = names
        result = {}
        for row in reader:
            require(None not in row and None not in row.values() and re.fullmatch(r"[\w.-]+",row["key"])
                    and row["key"] not in result, "invalid_index")
            resource = {k: row[k] for k in required}
            resource["aliases"] = [s.strip() for s in row["aliases"].split(";") if s.strip()]
            result[row["key"]] = resource
        return result
    except (ValueError, csv.Error):
        raise Invalid("invalid_index") from None


LOG_PATH = "registers/search-log.csv"
LOG_PREFIX = "krk-log-v2-"


def log_id(row):
    return LOG_PREFIX + hashlib.sha256(row["search_id"].strip().encode()).hexdigest()


def log_digest(row):
    return hashlib.sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()


def log_warning(row, line):
    status = row["result_status"].strip().casefold()
    if status=="partial":
        # A skill CSV can be the only remaining copy of a Kit receipt.
        # This marker adds a review hold, never any evidence or coverage.
        try:
            scope=json.loads(row.get("filters") or "{}")
        except (ValueError,TypeError,RecursionError):
            scope=None
        if isinstance(scope,dict) and scope.get("reading")=="unread":
            status="unread"
    if status in ("blocked","unread"):
        return dict(line=line,original_status=status,query_present=bool(row.get("query","").strip()),
                    unassigned=not any(s.strip() for s in re.split("[;,]",row["target_person_ids"])))


def log_card(row, line, version, unsafe, *, legacy_hold=False):
    """An immutable lead. The referenced CSV retains every original field and result."""
    def safe(value, fallback):
        try:
            return text(value, unsafe)
        except Invalid:
            return fallback
    key = log_id(row)
    people = sorted({s.strip() for s in re.split("[;,]", row["target_person_ids"]) if s.strip()})
    resource = row.get("source_or_domain","").strip()
    resource_key = "krk-origin-" + hashlib.sha256((resource or key).encode()).hexdigest()
    name = safe(resource, resource_key)
    query = safe(row.get("query",""), "withheld-" + key)
    date = row["timestamp"][:10]
    try:
        if datetime.date.fromisoformat(date).isoformat()!=date:
            date = "unknown"
    except ValueError:
        date = "unknown"
    # Only verification of already stored projections can request the earlier encoding.
    result = "historical"
    if legacy_hold:
        result = row["result_status"].strip().casefold()
        require(result in ("blocked","unread"), "invalid_historical_status")
    event = dict(id=key, people=people, link="unconfirmed", resource=resource_key,
                 query=query, variants=[], period="unknown", locator="unknown", range="unknown",
                 reviewed=None, coverage="unknown", date=date, operator="unknown", shift="unknown",
                 result=result, evidence=[dict(key=LOG_PATH,version=version)], repeat_reason=None)
    return dict(schema=2,id=key,base=0,kind="check",branch="search-log",status="historical",
                source=f"{LOG_PATH}#{version}:{line}",summary="Historical CSV row "+log_digest(row),
                next="Review the original row before relying on any result or person link",
                people=people, searches=[event], resources=[dict(key=resource_key,name=name,
                    aliases=[],collection=resource_key,locator_format="unknown")])


def log_projection(card):
    """Recognize the generated shape, never a user card sharing a prefix or label."""
    key = card.get("id","")
    searches = card.get("searches")
    return bool(card.get("schema")==2 and re.fullmatch(LOG_PREFIX+r"[a-f0-9]{64}",key)
                and card.get("branch")=="search-log" and card.get("kind")=="check"
                and card.get("status")=="historical" and card.get("base")==0
                and re.fullmatch(r"Historical CSV row [a-f0-9]{64}",card.get("summary",""))
                and re.fullmatch(re.escape(LOG_PATH)+r"#[0-9]{1,19}:[0-9]{1,19}",card.get("source",""))
                and isinstance(searches,list) and len(searches)==1
                and isinstance(searches[0],dict) and searches[0].get("id")==key
                and searches[0].get("link")=="unconfirmed" and searches[0].get("coverage")=="unknown"
                and searches[0].get("result") in ("historical","blocked","unread")
                and searches[0].get("reviewed") is None)


LOG_COLUMNS = ("search_id timestamp target_person_ids research_goal query language_locale "
               "source_or_domain filters result_status artifact_ids blocker captcha_attempts next_step").split()


def log_state(card,row,db,headers):
    # Call only on a verified snapshot. History.validate has already reconstructed
    # every projection from the log version in effect when the card was recorded.
    if not log_projection(card) or card["id"]!=log_id(row):
        return "occupied_card_id"
    if card["summary"]!="Historical CSV row "+log_digest(row):
        # Only accept the exact blank suffix produced by the standard exporter.
        version = int(card["source"].split("#")[1].split(":")[0])
        if version not in headers:
            original = db.execute("select body from versions where id=? and path=?",
                                  (version,LOG_PATH)).fetchone()
            if not original:
                return "changed_log_row"
            headers[version] = next(csv.reader(io.StringIO(original[0].decode("utf-8-sig"),
                                                          newline=""),strict=True),[])
        before = headers[version]
        added = [name for name in LOG_COLUMNS if name not in before]
        if (not added or list(row)!=before+added or any(row[name]!="" for name in added)
                or card["summary"]!="Historical CSV row "+log_digest({name:row[name] for name in before})):
            return "changed_log_row"
    return "verified_log_row"


def bind_log_candidates(db, reg, result, review, resource):
    """Expose the originating card only while its full row still matches."""
    candidates = result["register_candidates"] + result["unassigned_candidates"]
    lines = {item["line"]:item for item in candidates if item["key"]==LOG_PATH}
    result["historical_warnings"] = []
    names = None
    headers = {}
    for _,_,line,row in reg.get("log",[]):
        # Resource warnings do not depend on a lexical query or a person link.
        warning = log_warning(row,line)
        if warning:
            if names is None:
                names = review["resource_scope"](db,resource)
            source = review["resource_names"](row.get("source_or_domain",""))
            if not source or source & names or line in lines:
                result["historical_warnings"].append(warning)
        if line not in lines:
            continue
        key = "@"+log_id(row)
        current = db.execute("select v.id,v.body from versions v join current c using(id) "
                             "where v.path=?",(key,)).fetchone()
        if current:
            state = log_state(json.loads(current[1]),row,db,headers)
            if state=="verified_log_row":
                lines[line]["historical_card"] = dict(key=key,version=current[0])
            elif state=="changed_log_row":
                lines[line]["historical_card_changed"] = True
            else:
                lines[line]["historical_card_conflict"] = state


class History:
    def __init__(self):
        self.events = {}
        self.resources = {}
        self.extended = set()
        self.snapshots = {}

    def snapshot(self, db, path, before, parse):
        row = db.execute("select id,digest,body from versions where path=? and id<? "
                         "order by id desc limit 1", (path,before)).fetchone()
        if not row:
            return {}
        version, digest, body = row
        if version not in self.snapshots:
            require(hashlib.sha256(body).hexdigest() == digest, "damaged_reference")
            self.snapshots[version] = parse(body)
        return self.snapshots[version]

    def validate(self, db, card, before, unsafe, boundary, *, structure_only=False):
        owner = card["id"]
        if "schema" not in card:
            require(owner not in self.extended, "card_downgrade")
            return
        historical = log_projection(card)
        if historical:
            match = re.fullmatch(re.escape(LOG_PATH)+r"#([0-9]{1,19}):([0-9]{1,19})",card["source"])
            require(match and not structure_only, "invalid_historical_source")
            version,line = map(int,match.groups())
            require(0 < version < before, "invalid_historical_source")
            rows = self.snapshot(db,LOG_PATH,before,
                lambda data:dict(boundary["register_records"]("log",data)))
            legacy = card["searches"][0]["result"] in ("blocked","unread")
            require(version in self.snapshots and rows is self.snapshots[version] and line in rows
                    and card==log_card(rows[line],line,version,unsafe,legacy_hold=legacy),
                    "invalid_historical_row")
        self.extended.add(owner)
        people = strings(card["people"], unsafe)
        if people and not structure_only:
            def persons(data):
                return {row["person_id"].strip() for _,row in boundary["register_records"]("people",data)}
            known = self.snapshot(db, "registers/person-register.csv", before, persons)
            require(people.issubset(known), "unknown_person")
        resources = set()
        if sequence(card["resources"]):
            index = {} if structure_only else self.snapshot(db, "sources/index.csv", before,
                                  lambda data: index_rows(data, boundary["check_quotes"]))
            for item in card["resources"]:
                fields(item, "key name aliases collection locator_format")
                key = identifier(item["key"], unsafe)
                strings(item["aliases"], unsafe)
                for k in ("name","collection","locator_format"):
                    text(item[k], unsafe)
                previous = self.resources.get(key, item)
                require(key not in resources and index.get(key, previous) == item
                        and previous["collection"] == item["collection"], "resource_conflict")
                self.resources[key] = item
                resources.add(key)
        used, seen = set(), set()
        for event in sequence(card["searches"]):
            require(isinstance(event,dict))
            scope = set(event) & {"filters","resource_version","fonds","inventory"}
            for k in scope:
                text(event[k],unsafe)
            observation=set(event)&{"method","gaps","sampling_step"}
            if observation:
                method=event.get("method")
                require(method in ("pages","sample","index","ocr","transcript","unknown"),"invalid_method")
                gaps=strings(event.get("gaps",[]),unsafe)
                if method=="sample":
                    require(type(event.get("sampling_step")) is int and event["sampling_step"]>1,"invalid_sample_step")
                else:
                    require("sampling_step" not in event,"unexpected_sampling_step")
                require(event.get("coverage")!="complete" or method=="pages" and not gaps,"incomplete_page_review")
            fields({k:v for k,v in event.items() if k not in scope|observation and k != "timestamp"}, "id people link resource locator query variants period range reviewed "
                          "coverage date operator shift result evidence repeat_reason")
            eid = identifier(event["id"], unsafe)
            require(eid not in seen and self.events.setdefault(eid,owner) == owner, "event_conflict")
            seen.add(eid)
            participants = strings(event["people"], unsafe)
            require(participants <= people and event["link"] in ("confirmed","unconfirmed")
                    and (participants or event["link"] == "unconfirmed"), "invalid_participants")
            key = identifier(event["resource"], unsafe)
            require(key in resources, "unknown_resource")
            used.add(key)
            for field in ("locator","query","period","range"):
                text(event[field], unsafe)
            for field in ("operator","shift"):
                identifier(event[field], unsafe)
            strings(event["variants"], unsafe)
            date = text(event["date"], unsafe)
            try:
                require((historical and date=="unknown") or
                        datetime.date.fromisoformat(date).isoformat() == date, "invalid_date")
            except ValueError:
                raise Invalid("invalid_date") from None
            if "timestamp" in event:
                validate_timestamp(event["timestamp"], date)
            if event["repeat_reason"] is not None:
                text(event["repeat_reason"], unsafe)
            coverage, result = event["coverage"], event["result"]
            require(result in ("found","not_found","partial","blocked","unread")
                    or historical and result=="historical", "invalid_result")
            require(coverage in ("complete","partial","unknown","none"), "invalid_coverage")
            if coverage in ("complete","partial"):
                text(event["reviewed"], unsafe)
            else:
                require(event["reviewed"] is None, "invalid_coverage")
            require((result != "not_found" or coverage == "complete")
                    and (result not in ("blocked","unread") or coverage != "complete")
                    and (result != "partial" or coverage in ("partial","unknown"))
                    and (result != "found" or coverage != "none"), "invalid_coverage")
            refs = set()
            for ref in sequence(event["evidence"]):
                fields(ref, "key version")
                name, vid = text(ref["key"], unsafe), ref["version"]
                require(type(vid) is int and 0 < vid < before and vid < 2**63
                        and vid not in refs, "invalid_reference")
                if not structure_only:
                    row = db.execute("select digest,body from versions where path=? and id=?", (name,vid)).fetchone()
                    require(row and hashlib.sha256(row[1]).hexdigest() == row[0], "invalid_reference")
                refs.add(vid)
        require(used == resources, "unused_resource")
