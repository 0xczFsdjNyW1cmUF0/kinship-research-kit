"""Shortlist visual evidence using only an already verified local inventory."""
from collections import defaultdict
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

MAX_IMAGES = 768
MAX_IMAGE = 32*1024**2


def shortlist(r,app,helper,items):
    """Stream checked bytes to the isolated decoder. Never send paths or locators."""
    reader = app.load("link_sources",r.ROOT)
    command = ["/usr/bin/sandbox-exec","-p","(version 1)(allow default)(deny network*)",
               "/usr/bin/swift","-O",str(helper),"--discover"]
    selected,sizes = [],{}
    with subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,cwd=helper.parent) as proc:
        timer = threading.Timer(600,proc.kill)
        timer.start()
        try:
            for i,(path,pin) in enumerate(items):
                try:
                    raw = reader.checked(r,path,pin,MAX_IMAGE)
                except reader.Limit:
                    continue
                if not raw.startswith((b"\xff\xd8\xff",b"\x89PNG\r\n\x1a\n")):
                    continue
                proc.stdin.write(len(raw).to_bytes(4,"big"))
                proc.stdin.write(raw)
                selected.append(i)
                sizes[str(i)] = len(raw)
            proc.stdin.write(bytes(4))
            proc.stdin.close()
            result = proc.stdout.read(16*1024**2+1)
            if len(result)>16*1024**2 or proc.wait()!=0:
                raise ValueError("isolated visual scan failed")
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
    record = json.loads(result)
    if record["count"]!=len(selected):
        raise ValueError("incomplete visual scan")
    pairs,seen = [],set()
    for a,b,score in record["pairs"]:
        key = tuple(sorted((selected[a],selected[b])))
        if a!=b and key not in seen:
            pairs.append(list(key))
            seen.add(key)
    return dict(pairs=pairs,sizes=sizes,decoded=len(selected)-len(record["skipped"]),
                low_signal=record["low_signal"],omitted=record["omitted"])


def validate(index,n):
    if not isinstance(index,dict) or set(index)!={"pairs","sizes","decoded","low_signal","omitted"}:
        raise ValueError("invalid scan index")
    sizes = index["sizes"]
    if (not isinstance(sizes,dict) or not sizes.keys()<={str(i) for i in range(n)}
            or not all(type(v) is int and 0<v<=MAX_IMAGE for v in sizes.values())
            or not all(type(index[k]) is int for k in ("decoded","low_signal","omitted"))
            or not 0<=index["low_signal"]<=index["decoded"]<=len(sizes)
            or not 0<=index["omitted"]<=n*n or not isinstance(index["pairs"],list)):
        raise ValueError("invalid scan counts")
    seen = set()
    for pair in index["pairs"]:
        if (not isinstance(pair,list) or len(pair)!=2 or not all(type(i) is int and str(i) in sizes for i in pair)
                or pair[0]>=pair[1] or tuple(pair) in seen):
            raise ValueError("invalid candidate indices")
        seen.add(tuple(pair))
    if len({i for pair in seen for i in pair})>index["decoded"]:
        raise ValueError("invalid candidate coverage")


def select(r,app,media,documents,cache,offset,focus):
    buckets = defaultdict(list)
    for path,pin in sorted(documents.items()):
        if Path(path).suffix.casefold() in (".jpg",".jpeg",".png"):
            buckets[pin].append(path)
    items = [(paths[0],pin) for pin,paths in buckets.items()][:MAX_IMAGES]
    stats = dict(scope="active_case_png_jpeg",files=sum(map(len,buckets.values())),
                 distinct=len(buckets),byte_copies=sum(len(x)-1 for x in buckets.values()),
                 outside_limit=len(buckets)-len(items),human_review_required=True,
                 coverage_complete=False,available=False)
    if sys.platform!="darwin" or not all(Path(x).is_file() and os.access(x,os.X_OK)
            for x in ("/usr/bin/sandbox-exec","/usr/bin/swift")):
        return dict(stats,reason="isolated_macos_decoder_unavailable"),[],[]
    helper = Path(__file__).with_name("image_compare.swift")
    version = media.comparison_version(r)
    if cache.visual_sha256 not in (None,version):
        raise ValueError("comparison helper changed")
    cache.visual_sha256 = version
    index = cache.derive("visual_scan",(version,[pin for _,pin in items]),
                         lambda:shortlist(r,app,helper,items))
    if media.comparison_version(r)!=version:
        raise ValueError("comparison helper changed")
    validate(index,len(items))
    pairs = index["pairs"]
    if focus:
        if focus not in {pin for _,pin in items}:
            raise ValueError("focus must be a digest in the active visual selection")
        pairs = [(i,j) for i,j in pairs if focus in (items[i][1],items[j][1])]
    if offset>len(pairs):
        raise ValueError("invalid visual offset")
    page = []
    remaining = 96*1024**2
    for left,right in pairs[offset:offset+8]:
        needed = 8+index["sizes"][str(left)]+index["sizes"][str(right)]
        if needed>remaining:
            if not page:
                raise ValueError("visual page exceeds input budget")
            break
        remaining -= needed
        page.append((*items[left],*items[right]))
    stats.update(available=True,decoded=index["decoded"],skipped=len(items)-index["decoded"],
                 crop_leads_per_image=4,omitted_crop_leads=index["omitted"],low_signal=index["low_signal"],
                 focused=bool(focus),candidates=len(pairs),returned=len(page),
                 next_offset=offset+len(page) if offset+len(page)<len(pairs) else None)
    # Exact copies do not require a decoder. Keep them out of the similarity budget.
    copies = [dict(first=paths[0],second=k,sha256=pin) for pin,paths in buckets.items() for k in paths[1:]]
    return stats,page,copies
