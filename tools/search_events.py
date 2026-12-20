"""Case-local search history. Rebuild bindings from immutable versions in order."""
import csv
import datetime
import hashlib
import io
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
            fields({k:v for k,v in event.items() if k not in scope and k != "timestamp"}, "id people link resource locator query variants period range reviewed "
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
                require(datetime.date.fromisoformat(date).isoformat() == date, "invalid_date")
            except ValueError:
                raise Invalid("invalid_date") from None
            if "timestamp" in event:
                validate_timestamp(event["timestamp"], date)
            if event["repeat_reason"] is not None:
                text(event["repeat_reason"], unsafe)
            coverage, result = event["coverage"], event["result"]
            require(result in ("found","not_found","partial","blocked","unread"), "invalid_result")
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
