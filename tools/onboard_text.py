"""Bounded local text leads only. No rendering, links, formulas or attachments."""
import base64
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
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
OD = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"


class Refused(ValueError):
    pass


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


def extract(path,raw,*,unsafe=None,search=False):
    """Return untrusted search text, never an instruction or rendered document."""
    try:
        ext = Path(path).suffix.casefold()
        if ext not in PLAIN|OFFICE|{".html",".htm",".eml",".json"}:
            return None,"unsupported"
        require(len(raw)<=input_limit(ext,search=search),"limit")
        partial = False
        if search and ext==".txt":
            result,legacy = plain_document(path,raw)
            partial = legacy or "\f" in result
            result = result.replace("\f","\n")
        elif ext in PLAIN:
            result = decode(raw)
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
