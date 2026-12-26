"""Bounded local text leads only. No rendering, links, formulas or attachments."""
import base64
from collections import Counter
from email.errors import MultipartInvariantViolationDefect
from email.parser import BytesHeaderParser
from html.parser import HTMLParser
import io
import json
import unicodedata
from pathlib import Path
import quopri
import re
import stat
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib

MIB = 1024**2
PLAIN = {".txt",".md",".markdown",".csv",".tsv"}
OFFICE = {".docx",".xlsx",".odt"}
LEGACY = PLAIN | OFFICE | {".html",".htm",".eml",".json"}
STRUCTURED = {".log",".yaml",".yml",".jsonl"}
SUPPORTED = LEGACY | STRUCTURED
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
OD = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"


class Refused(ValueError):
    pass


def original_path(key):
    # A previous migration may have added one inert suffix.
    return key.removesuffix(".data") if key.startswith("imported-documents/") else key


def gap(ext,status,has_text):
    if status=="partial":
        if not has_text:
            return "no_searchable_text","inspect_original_locally"
        if ext in {".htm",".html"}:
            return "visible_html_only","check_original_layout_and_omissions"
        if ext==".eml":
            return "inline_body_only","review_original_and_attachments_locally"
        if ext in OFFICE:
            return "selected_office_text","check_original_layout_and_omissions"
        if ext in STRUCTURED | {".json"}:
            return "selected_values_only","check_original_fields"
        return "normalized_print_text","check_original_pages"
    return {
        "encoding":("encoding","verify_encoding_and_export_utf8_copy"),
        "limit":("limit","review_limits_and_prepare_smaller_copy"),
        "unsafe":("unsafe","inspect_original_privately"),
        "no_safe_fields":("no_safe_fields","review_non_sensitive_fields_locally"),
        "unsupported":("unsupported","review_format_and_export_text_locally"),
        "archived_tree":("archived_tree","review_tree_separately"),
        "duplicate":("duplicate","refer_to_identical_input"),
        "budget":("budget","review_remaining_inputs_separately"),
        "changed":("changed","verify_derived_text"),
    }.get(status,("invalid","check_original_format_and_integrity"))


class Coverage:
    """Aggregate without paths, document contents or arbitrary suffixes."""
    def __init__(self):
        self.groups = Counter()
        self.complete = 0

    def add(self,path,status,has_text,metadata=False):
        if status=="ok" and has_text:
            self.complete += 1
            return
        ext = Path(original_path(path)).suffix.casefold()
        if ext not in SUPPORTED | {".xml",".log",".jsonl",".yaml",".yml",".zip",".gz",".ods",".pdfa",
                                   ".mht",".msg",".pages",".numbers",".xls",".doc",".rtf",".ged"}:
            ext = ".other"
        reason,step = gap(ext,status,has_text)
        self.groups[ext[1:],reason,step,has_text,metadata] += 1

    def report(self):
        groups = [dict(format=ext,reason=reason,next_step=step,has_text=text,metadata_only=metadata,count=count)
                  for (ext,reason,step,text,metadata),count in sorted(self.groups.items(),key=lambda x:(-x[1],x[0]))]
        partial = sum(row["count"] for row in groups if row["has_text"])
        missing = sum(row["count"] for row in groups if not row["has_text"])
        return dict(total=self.complete+partial+missing,complete=self.complete,partial=partial,
                    searchable=self.complete+partial,without_text=missing,
                    metadata_only=sum(row["count"] for row in groups if row["metadata_only"]),groups=groups)


def text_summary(details,changed=()):
    coverage = Coverage()
    for row in details:
        metadata = row.get("metadata_only") is True
        status = "changed" if (row["destination"] or row["path"]) in changed else row["status"]
        text = status=="ok" or (status=="partial" and not metadata and row["destination"] is not None)
        coverage.add(row["path"],status,text,metadata)
    return coverage.report()


def require(ok,status="invalid"):
    if not ok:
        raise Refused(status)


def decode(raw,charset=None):
    require(not raw.startswith((b"\xff\xfe\x00\x00",b"\x00\x00\xfe\xff")),"encoding")
    utf16 = raw.startswith((b"\xff\xfe",b"\xfe\xff"))
    if charset:
        charset = charset.casefold()
        if charset in {"ascii","us-ascii"}:
            return raw.decode("ascii")
        require(charset in ({"utf-16","utf16"} if utf16 else {"utf-8","utf8"}),"encoding")
    text = raw.decode("utf-16" if utf16 else "utf-8-sig")
    require("\0" not in text,"encoding")
    return text


def plain_document(path,raw):
    """Keep offsets and page breaks. Never guess a legacy alphabet."""
    try:
        return decode(raw),False
    except UnicodeDecodeError:
        # Printed text exports with ASCII and signs shared by Latin-1,
        # Windows-1251 and Windows-1252. Never reinterpret a broken BOM.
        if (Path(path).suffix.casefold()!=".txt" or b"\x0c" not in raw
                or re.search(rb"[^\t\n\r\x0c -~\xa7\xa9\xab\xad\xae\xb0\xb1\xb7\xbb]",raw)):
            raise
        return raw.decode("latin-1"),True


def input_limit(ext,*,search=False):
    return (8 if ext in OFFICE or (search and ext==".txt") else 2)*MIB


def safe_markup(text):
    # Reject declarations before XML parsing, including in otherwise ignored parts.
    require(not re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b",text,re.I),"unsafe")


class Visible(HTMLParser):
    excluded = {"head","script","style","iframe","embed","object","template","noscript","svg","math"}
    def __init__(self,encoding):
        super().__init__()
        self.skip = []
        self.rows = []
        self.encoding = encoding
        self.declared = False

    def handle_starttag(self,tag,attrs):
        if tag=="meta":
            for key,val in attrs:
                if key=="content" and val:
                    match = re.search(r"(?i)(?:^|;)\s*charset\s*=\s*['\"]?([\w.-]+)",val)
                    if match:
                        key,val = "charset",match[1]
                if key=="charset" and val:
                    code = val.strip().casefold().replace("-","")
                    if code in {"windows1251","cp1251"}:
                        code = "cp1251"
                    require(code==self.encoding,"encoding")
                    self.declared = True
        if tag in self.excluded or any(k=="hidden" for k,_ in attrs):
            self.skip.append(tag)
        elif tag in {"p","br","div","tr","li","hr"} and not self.skip:
            self.rows.append("\n")

    def handle_endtag(self,tag):
        if self.skip and self.skip[-1]==tag:
            self.skip.pop()

    def handle_data(self,value):
        if not self.skip:
            self.rows.append(value)

    def unknown_decl(self,data):
        raise Refused("unsafe")


def html(text,encoding="utf8"):
    # HTML5's simple doctype has no external subset.
    text = re.sub(r"^\s*<!doctype\s+html\s*>","",text,count=1,flags=re.I)
    safe_markup(text)
    require(len(text)<=MIB and text.count("<")<=30000,"limit")
    parser = Visible(encoding)
    parser.feed(text)
    parser.close()
    require(encoding!="cp1251" or parser.declared,"encoding")
    return "".join(parser.rows)


def html_document(raw):
    if raw.startswith((b"\xff\xfe",b"\xfe\xff")):
        return html(decode(raw),"utf16")
    try:
        text = decode(raw)
    except UnicodeDecodeError:
        # A legacy encoding requires a matching, parsed meta declaration.
        require(not raw.startswith(b"\xef\xbb\xbf") and b"\0" not in raw,"encoding")
        return html(raw.decode("cp1251"),"cp1251")
    return html(text)


def email_body(raw,depth=0):
    require(depth<=4,"limit")
    head,sep,body = raw.partition(b"\n\n")
    require(sep and len(head)<=32768 and head.count(b"\n")<256,"limit")
    message = BytesHeaderParser().parsebytes(head+b"\n\n")
    # Python 3.11 may flag a missing multipart payload when parsing only
    # headers. We validate the actual delimiters and parts separately below.
    multipart = message.get_content_type() in {"multipart/mixed","multipart/alternative","multipart/related"}
    require(not message.defects or (multipart and len(message.defects)==1 and
            type(message.defects[0]) is MultipartInvariantViolationDefect))
    for field in ("Content-Type","Content-Disposition","Content-Transfer-Encoding"):
        values = message.get_all(field,[])
        require(len(values)<=1 and all(isinstance(value,str) for value in values))
    if message.get_content_disposition() not in (None,"inline") or message.get_filename() is not None:
        return ""
    kind = message.get_content_type()
    encoding = message.get("Content-Transfer-Encoding","7bit").strip().casefold()
    if multipart:
        boundary = message.get_boundary()
        require(boundary and len(boundary)<=70 and boundary.isprintable())
        require(encoding in {"7bit","8bit","binary"})
        marker = b"--"+boundary.encode("ascii")
        require(body.count(marker)<=66,"limit")
        parts = re.split(rb"(?m)^"+re.escape(marker)+rb"(--)?[ \t]*(?:\n|$)",body)
        require(len(parts)>=5 and parts[-2]==b"--" and all(x is None for x in parts[1:-2:2]))
        return "\n".join(email_body(part,depth+1) for part in parts[2:-1:2])
    if kind not in {"text/plain","text/html"}:
        return ""
    if encoding=="base64":
        body = base64.b64decode(b"".join(body.split()),validate=True)
    elif encoding=="quoted-printable":
        body = quopri.decodestring(body)
    else:
        require(encoding in {"7bit","8bit","binary"},"encoding")
    text = decode(body,message.get_content_charset())
    return html(text,"utf16" if body.startswith((b"\xff\xfe",b"\xfe\xff")) else "utf8") if kind=="text/html" else text


def xml(raw):
    text = decode(raw)
    safe_markup(text)
    declaration = re.match(r"""<\?xml\s+[^?]*encoding\s*=\s*['"]([^'"]+)""",text,re.I)
    if declaration:
        require(declaration[1].casefold() in ({"utf-16"} if raw.startswith((b"\xff\xfe",b"\xfe\xff"))
                                                else {"utf-8","utf8"}),"encoding")
    require(text.count("<")<=100000 and text.count("=")<=100000,"limit")
    # Reject oversized namespace bindings before the parser expands tag names.
    require(not re.search(r"""\bxmlns(?:\:[^=\s]+)?\s*=\s*["'][^"'<>]{513}""",text),"limit")
    depth = 0
    parser = ET.iterparse(io.StringIO(text),events=("start","end"))
    for event,_ in parser:
        depth += 1 if event=="start" else -1
        require(depth<=96,"limit")
    return parser.root


def workbook(parts):
    strings = []
    if "xl/sharedStrings.xml" in parts:
        root = parts["xl/sharedStrings.xml"]
        require(root.tag==SHEET+"sst")
        strings = ["".join(t.text or "" for t in s.iter(SHEET+"t")) for s in root.findall(SHEET+"si")]
    rows = []
    size = 0
    for name,sheet in parts.items():
        if not name.startswith("xl/worksheets/"):
            continue
        require(sheet.tag==SHEET+"worksheet")
        for cell in sheet.iter(SHEET+"c"):
            if cell.find(SHEET+"f") is not None:
                continue
            kind = cell.get("t","n")
            value = cell.findtext(SHEET+"v","")
            if kind=="s":
                require(re.fullmatch("[0-9]{1,8}",value) and int(value)<len(strings))
                value = strings[int(value)]
            elif kind=="inlineStr":
                value = "".join(t.text or "" for t in cell.iter(SHEET+"t"))
            elif kind not in {"n","d","b"}:
                continue
            size += len(value)+1
            require(size<=2*MIB,"limit")
            rows.append(value)
    return "\n".join(rows)


def office(ext,raw):
    require(raw.startswith(b"PK\x03\x04"))
    require(raw.count(b"PK\x01\x02")<=512,"limit")
    parts = {}
    seen = set()
    total = 0
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        require(len(archive.infolist())<=512,"limit")
        selected = []
        for entry in archive.infolist():
            name = entry.filename
            require(name==entry.orig_filename and name.casefold() not in seen and "\\" not in name
                    and ":" not in name and all(p not in ("",".","..") for p in name.removesuffix("/").split("/"))
                    and not entry.flag_bits&1 and not stat.S_ISLNK(entry.external_attr>>16),"unsafe")
            seen.add(name.casefold())
            wanted = ((ext==".docx" and name=="word/document.xml")
                      or (ext==".odt" and name=="content.xml")
                      or (ext==".xlsx" and (name=="xl/sharedStrings.xml" or
                          re.fullmatch(r"xl/worksheets/sheet[0-9]{1,8}\.xml",name))))
            if not wanted:
                continue
            require(entry.compress_type in {zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED},"unsafe")
            total += entry.file_size
            require(total<=4*MIB and entry.file_size<=200*max(1,entry.compress_size),"limit")
            selected.append(entry)
        for entry in selected:
            parts[entry.filename] = xml(archive.read(entry))
    require(parts)
    if ext==".xlsx":
        return workbook(parts)
    if ext==".docx":
        root = parts["word/document.xml"]
        require(root.tag==WORD+"document")
        return "\n".join("".join(t.text or "" for t in p.iter(WORD+"t")) for p in root.iter(WORD+"p"))
    root = parts["content.xml"]
    require(root.tag==OD+"document-content")
    body = root.find(OD+"body/"+OD+"text")
    require(body is not None)
    return "\n".join("".join(p.itertext()) for p in body.iter() if p.tag in {TEXT+"p",TEXT+"h"})


def safe_value(value,unsafe):
    normalized = unicodedata.normalize("NFKC",value)
    # Bound non-whitespace runs before applying the workspace credential guard.
    return (not re.search(r"\S{513}",normalized)
            and not re.search(r"(?i)://|\b(?:file|mailto|data|javascript):|password|bearer\s+|"
                              r"(?:token|secret|cookie|passwd|authorization|api[ _-]*key)\s*[:=]",normalized)
            and not any(unicodedata.category(c) in {"Cf","Cs"} for c in normalized)
            and not (unsafe and unsafe.search(normalized)))


def field_name(value):
    return re.sub(r"[\W_]+","",unicodedata.normalize("NFKC",value).casefold())


def sensitive_field(value):
    return re.search(r"password|passwd|pwd|token|secret|authorization|cookie|credential|"
                     r"privatekey|apikey|accesskey|session|signature|^sid$|^auth$",field_name(value))


def json_text(text,unsafe):
    # Bound structural allocation before parsing, including arrays of empty objects.
    require(sum(text.count(c) for c in "[{,:")<=100000,"limit")

    def unique(pairs):
        result = {}
        for key,value in pairs:
            require(key not in result)
            result[key] = value
        return result

    def invalid(_):
        raise Refused("invalid")

    value = json.loads(text,object_pairs_hook=unique,parse_constant=invalid,
                       parse_int=str,parse_float=str)
    rows = []
    def visit(node,depth):
        require(depth<=48,"limit")
        if isinstance(node,dict):
            # Header lists and exported settings can carry a credential label
            # separately from its value, in either field order.
            if any(field_name(key) in {"name","key","header","field"} and isinstance(child,str)
                   and sensitive_field(child) for key,child in node.items()):
                return
            for key,child in node.items():
                if sensitive_field(key) or not safe_value(key,unsafe):
                    continue
                visit(child,depth+1)
        elif isinstance(node,list):
            for child in node:
                visit(child,depth+1)
        elif isinstance(node,str) and node.strip() and safe_value(node,unsafe):
            rows.append(node)
    visit(value,0)
    result = "\n".join(rows)
    require(safe_value(result,unsafe),"unsafe")
    return result


SCALAR = re.compile(r"(?:name|full_name|surname|given_name|birth|death|place|date|year|"
                    r"record_date|source_title|person_id|artifact_id|event|language|"
                    r"имя|фамилия|фио|отчество|рождение|смерть|дата|место|год|событие)",re.I)
YAML_PARENTS = frozenset("""
    genealogy research case case_intake family families family_members relatives parents
    person persons people subject subjects target_person target_people individual individuals
    birth death marriage event events record records source sources archive archives
    artifact artifacts document documents location locations place places geography
    родословная исследование семья семьи родственники родители персона персоны люди
    рождение смерть брак событие события запись записи источник источники архив архивы
    документ документы место места география
""".split())
YAML_FIELDS = frozenset("""
    preferred_label name_as_written names_as_written patronymic middle_name maiden_name
    birth_date death_date marriage_date birth_place death_place event_type event_date
    place_as_written record_type title archival_reference repository archive fond opis
    delo folio parish locality region district city village
    дата_рождения дата_смерти место_рождения место_смерти название архив фонд опись дело
    лист приход область район город село деревня
""".split())


def yaml_fields(text):
    """Track only block mappings and indented list items under known parents."""
    stack = []
    for number,raw in enumerate(io.StringIO(text,newline=None),1):
        line = raw.rstrip("\r\n").lstrip(" ")
        if not line or line.startswith("#"):
            continue
        indent = len(raw.rstrip("\r\n"))-len(line)
        require(not line.startswith("\t"),"unsafe")
        item = line=="-" or line.startswith("- ")
        while stack and stack[-1][0]>indent:
            stack.pop()
        if item:
            # An indentless sequence still belongs to the preceding mapping
            # key. In particular a denied key must fence off every item.
            if stack and stack[-1][0]==indent and stack[-1][2]:
                stack.pop()
            allowed = bool(stack and stack[-1][1]) and not line.startswith("-  ")
            stack.append((indent,allowed,True))
            if line=="-":
                require(len(stack)<48,"limit")
                continue
            line = line[2:]
            indent += 2
        else:
            while stack and stack[-1][0]==indent:
                stack.pop()
            allowed = stack[-1][1] if stack else indent==0
        require(len(stack)<48,"limit")
        key,sep,value = line.partition(":")
        value = value.strip()
        # A quoted or flow value spanning lines makes subsequent indentation
        # ambiguous. Never interpret its continuation as a new field.
        if value and value[0] in "'\"[{":
            end = {"[":"]","{":"}"}.get(value[0],value[0])
            require(len(value)>1 and value.endswith(end),"unsafe")
        known = allowed and sep and len(line)<=512
        nested = bool(known and not value and key.casefold() in YAML_PARENTS)
        # Unknown keys, block scalars, tags and aliases fence off descendants.
        stack.append((indent,nested,False))
        if (known and value and line.startswith(key+": ") and
                (SCALAR.fullmatch(key) or (indent and key.casefold() in YAML_FIELDS))):
            yield number,key,value


def log_fields(text):
    prefix = re.compile(r"(?:\[?[0-9:T., Z-]{8,32}\]?\s+)?(?:\[?(?:INFO|NOTICE)\]?\s+)?",re.I)
    for number,raw in enumerate(io.StringIO(text,newline=None),1):
        if len(raw)>512 or not raw.strip() or raw[0].isspace():
            continue
        key,sep,value = prefix.sub("",raw.rstrip("\r\n"),count=1).partition(":")
        if sep and SCALAR.fullmatch(key) and value.startswith(" "):
            yield number,key,value.strip()
        elif not sep and re.match(r"(?i)^(?:село|деревня|хутор|местечко|пос[её]лок|village)\s+",key) and PLACE_SIGNAL.search(key):
            # Keep short, independent place observations from a work log.
            # The normal structured value and credential checks still apply.
            yield number,"place",key.strip()


def structured_text(ext,text,unsafe,locations=None):
    """Read plain, independent observations only. Never load a configuration."""
    require(text.count("\n")<=50000,"limit")
    rows = []
    if ext==".jsonl":
        require(sum(text.count(c) for c in "[{,:")<=100000,"limit")
        for number,line in enumerate(io.StringIO(text,newline=None),1):
            if not line.strip():
                continue
            require(line.lstrip().startswith("{"))
            value = json_text(line,unsafe)
            if value:
                rows.append(value)
                if locations is not None:
                    locations.extend([number]*len(value.splitlines()))
    else:
        # A safelist avoids copying opaque settings, stack traces, wrapped
        # values or arbitrary terminal output. Never resolve YAML syntax.
        for number,key,value in (log_fields(text) if ext==".log" else yaml_fields(text)):
            if len(value)>=2 and value[0] in {"'",'"'} and value[0]==value[-1]:
                value = value[1:-1]
            if (not re.fullmatch(r"[\w][\w .,()–—-]{0,255}",value) or re.search(r"\w{33}",value)
                    or re.search(r"парол|секрет|токен|авторизац|приватн\w* ключ|passphrase|bearer\b",value,re.I)
                    or sensitive_field(value) or not safe_value(value,unsafe)):
                continue
            rows.append(key+": "+value)
            if locations is not None:
                locations.append(number)
    result = "\n".join(rows)
    require(result.strip(),"no_safe_fields")
    require(safe_value(result,unsafe),"unsafe")
    return result


def extract(path,raw,*,unsafe=None,search=False,locations=None):
    """Return untrusted search text, never an instruction or rendered document."""
    try:
        ext = Path(path).suffix.casefold()
        if ext not in SUPPORTED:
            return None,"unsupported"
        require(len(raw)<=input_limit(ext,search=search),"limit")
        partial = False
        if ext==".txt":
            result,legacy = plain_document(path,raw)
            partial = legacy or "\f" in result
            result = result.replace("\f","\n")
        elif ext in PLAIN:
            result = decode(raw)
        elif ext in STRUCTURED:
            result = structured_text(ext,decode(raw),unsafe,locations)
        elif ext==".json":
            result = json_text(decode(raw),unsafe)
        elif ext in OFFICE:
            result = office(ext,raw)
        elif ext==".eml":
            result = email_body(raw.replace(b"\r\n",b"\n"))
        else:
            result = html_document(raw)
            if not safe_value(result,unsafe):
                # Omit whole lines with URLs or formatting controls. Recheck the combined text.
                result = "\n".join(line for line in result.splitlines()
                                   if "://" not in unicodedata.normalize("NFKC",line)
                                   and not any(unicodedata.category(c)=="Cf" for c in line))
                require(result.strip() and safe_value(result,unsafe),"unsafe")
        require(len(result.encode())<=(8 if search and ext==".txt" else 2)*MIB,"limit")
        require(not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]",result),"unsafe")
        if not result.strip():
            return None,"partial"
        return result,"ok" if ext in PLAIN and not partial else "partial"
    except Refused as exc:
        return None,str(exc)
    except UnicodeError:
        return None,"encoding"
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,AssertionError,LookupError,RecursionError,
            RuntimeError,OverflowError,EOFError,OSError,ET.ParseError,zipfile.BadZipFile,zlib.error,struct.error):
        return None,"invalid"


# Selection is independent of permission to read. Unsupported programs and
# credentials never enter the content reader. Unknown notes stay inert.
TECHNICAL = frozenset("""
.py .pyw .pyc .pyo .pyd .h .hpp .c .cc .cpp .rs .go .java .class .jar .js .mjs .ts
.sh .bat .cmd .zsh .ps1 .swift .dll .dylib .so .exe .lib .o .typed .onnx .bin .hdr
.pem .crt .cer .p12 .pfx .der .key .sha1 .sha256 .sha512 .md5 .safetensors .pt
""".split())
BACKUP = re.compile(r"(?:[.]bak(?:-\d+)?|[.]old|[.]backup|~)$",re.I)
PLACE_SIGNAL = re.compile(
    r"(?i)\b(?:у[еѣ]зд\w*|волост\w*|губерн\w*|переимен\w*|приходск\w*|церк\w*|"
    r"кост[её]л\w*|епархи\w*|воласц\w*|параф\w*|гмин\w*|округ\w*|"
    r"powiat\w*|parafi\w*|parish|volost\w*|guberni\w*|uyezd\w*|renamed)\b")
SIGNAL = re.compile(
    r"(?i)\b(?:[ACPFSR]-\d{3,}|родил\w*|рожд\w*|крещ\w*|брак\w*|супруг\w*|"
    r"отец|мать|сын|дочь|умер\w*|погиб\w*|похорон\w*|фонд\w*|опись|"
    r"метрическ\w*|ревизск\w*|архив\w*|родослов\w*|ф\.\s*\d+|"
    r"birth|born|death|died|marriage|father|mother|baptism|gedcom|census|"
    r"search_id|artifact_id|person_id|target_person_ids|source_or_domain)\b")
FULL_NAME = re.compile(r"(?<!\w)[А-ЯЁ][а-яё-]{1,48}(?:[ \t]+[А-ЯЁ][а-яё-]{1,48}){2}(?!\w)")


def underlying(name):
    while True:
        base = BACKUP.sub("",name)
        if base==name:
            return base
        name = base


def technical(path):
    name = underlying(path.name).lower()
    return Path(name).suffix in TECHNICAL or name.endswith(("sha256sums","sha512sums","md5sums"))


def json_people(raw,unsafe):
    """Only independent, plain records. Never associate adjacent JSON values."""
    # The caller already passed the bounded duplicate-key and depth checks in json_text.
    value = json.loads(decode(raw),parse_float=str,parse_int=str)
    if isinstance(value,dict) and set(value) in ({"people"},{"persons"}):
        value = next(iter(value.values()))
    for number,item in enumerate(value if isinstance(value,list) else [value],1):
        if (isinstance(item,dict) and item and len(item)<=32
                and all(isinstance(v,str) and len(v)<=256 and not sensitive_field(k)
                        and not sensitive_field(v) and safe_value(k,unsafe) and safe_value(v,unsafe)
                        and v.isprintable() for k,v in item.items())):
            yield number,item


def evidence_text(path,raw,unsafe):
    label = underlying(path)
    ext = Path(label).suffix.casefold()
    if ext not in SUPPORTED:
        label += ".txt"
    text,status = extract(label,raw,unsafe=unsafe)
    if not text or not safe_value(text,unsafe):
        return None
    return text


def useful(path,raw,unsafe):
    text = evidence_text(path,raw,unsafe)
    if not text:
        return False
    if SIGNAL.search(text) or PLACE_SIGNAL.search(text) or FULL_NAME.search(text):
        return True
    if Path(path).suffix.casefold() in {".json",".jsonl"}:
        # Keep structured leads, including negative searches without names.
        return bool(re.search(rb'"(?:search_id|person_id|artifact_id|target_person_ids|'
                              rb'research_goal|birth|death|surname|full_name|query|searches)"\s*:',raw,re.I))
    return bool(re.search(r"\b(?:1[5-9]\d{2}|20[0-2]\d)\b",text) and
                re.search(r"\b[A-ZА-ЯЁ][a-zа-яё-]+[ \t]+[A-ZА-ЯЁ][a-zа-яё-]+\b",text))
