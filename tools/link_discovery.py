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
    decoded = sorted(set(selected)-{selected[i] for i in record["skipped"]})
    return dict(pairs=pairs,sizes=sizes,decoded=decoded,
                low_signal=[selected[i] for i in record["low_signal"]],omitted=record["omitted"])


def validate(index,n):
    if not isinstance(index,dict) or set(index)!={"pairs","sizes","decoded","low_signal","omitted"}:
        raise ValueError("invalid scan index")
    sizes = index["sizes"]
    if (not isinstance(sizes,dict) or not sizes.keys()<={str(i) for i in range(n)}
            or not all(type(v) is int and 0<v<=MAX_IMAGE for v in sizes.values())
            or any(not isinstance(v,list) or not all(type(i) is int and str(i) in sizes for i in v)
                   or v!=sorted(set(v)) for v in (index["decoded"],index["low_signal"]))
            or not set(index["low_signal"])<=set(index["decoded"])
            or type(index["omitted"]) is not int or not 0<=index["omitted"]<=n*n
            or not isinstance(index["pairs"],list)):
        raise ValueError("invalid scan counts")
    seen = set()
    for pair in index["pairs"]:
        if (not isinstance(pair,list) or len(pair)!=2 or not all(type(i) is int and str(i) in sizes for i in pair)
                or pair[0]>=pair[1] or tuple(pair) in seen):
            raise ValueError("invalid candidate indices")
        seen.add(tuple(pair))
    if not {i for pair in seen for i in pair}<=set(index["decoded"]):
        raise ValueError("invalid candidate coverage")


def selection(buckets,focus,window):
    """Cover every pair of blocks without exceeding the native memory limit."""
    items = [(paths[0],pin) for pin,paths in buckets.items()]
    if focus and focus not in buckets:
        raise ValueError("focus must be a digest in the active visual selection")
    if len(items)<=MAX_IMAGES:
        if window:
            raise ValueError("unknown visual window")
        return items,1
    if focus:
        others = [p for p in items if p[1]!=focus]
        size = MAX_IMAGES-1
        if window*size>=len(others):
            raise ValueError("unknown visual window")
        return [(buckets[focus][0],focus),*others[window*size:(window+1)*size]],(len(others)+size-1)//size
    size = MAX_IMAGES//2
    blocks = (len(items)+size-1)//size
    total = blocks*(blocks-1)//2
    if window>=total:
        raise ValueError("unknown visual window")
    left = 0
    while window>=blocks-left-1:
        window -= blocks-left-1
        left += 1
    right = left+1+window
    return items[left*size:(left+1)*size]+items[right*size:(right+1)*size],total


def select(r,app,media,documents,cache,offset,focus,window):
    buckets = defaultdict(list)
    for path,pin in sorted(documents.items()):
        if Path(path).suffix.casefold() in (".jpg",".jpeg",".png"):
            buckets[pin].append(path)
    items,total = selection(buckets,focus,window)
    copies = [dict(first=paths[0],second=k,sha256=pin) for pin,paths in buckets.items()
              if not focus or pin==focus for k in paths[1:]]
    stats = dict(scope="active_case_png_jpeg",files=sum(map(len,buckets.values())),
                 distinct=len(buckets),byte_copies=len(copies),window=window,windows=total,
                 next_window=window+1 if window+1<total else None,focused=bool(focus),
                 outside_limit=len(buckets)-len(items),human_review_required=True,
                 coverage_complete=False,available=False)
    if sys.platform!="darwin" or not all(Path(x).is_file() and os.access(x,os.X_OK)
            for x in ("/usr/bin/sandbox-exec","/usr/bin/swift")):
        return dict(stats,reason="isolated_macos_decoder_unavailable",focus_state="unavailable" if focus else None),[],copies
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
        pos = next(i for i,(_,pin) in enumerate(items) if pin==focus)
        stats["focus_state"] = ("skipped" if pos not in index["decoded"] else
                                "low_signal" if pos in index["low_signal"] else "decoded")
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
    stats.update(available=True,decoded=len(index["decoded"]),skipped=len(items)-len(index["decoded"]),
                 crop_leads_per_image=4,omitted_crop_leads=index["omitted"],low_signal=len(index["low_signal"]),
                 candidates=len(pairs),returned=len(page),
                 next_offset=offset+len(page) if offset+len(page)<len(pairs) else None)
    return stats,page,copies
