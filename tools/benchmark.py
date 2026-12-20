"""Reproducible, offline, synthetic retrieval benchmark. No existing workspace input."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

KIT = Path(__file__).resolve().parents[1] / "toolkit.py"
TERMS = ("Пётр Тестов", "Мария Тестова")
LOG = ("search_id,target_person_ids,research_goal,query,source_or_domain,filters,result_status,artifact_ids,blocker,next_step\n"
       "S1,P1,Проверить упоминания,Пётр Тестов,Учебная опись,1800-1899,not_found,,,Сверить выписки\n")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def token_counter():
    # Only accept a known synthetic upstream result. Never run third-party code from a case.
    coverage = sys.stdin.buffer.read(4096).replace(b"\r\n", b"\n")
    if digest(coverage) != "d3445282e4f1183ed249bd6bcc90360444b2d0d78c98215fe3cbe6f0d1bb8a33":
        raise ValueError("expected the reviewed synthetic coverage_view output on stdin")
    cache = Path(os.environ["TIKTOKEN_CACHE_DIR"])
    data = cache / "fb374d419588a4632f3f557e76b4b70aebbca790"
    if digest(data.read_bytes()) != "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d":
        raise ValueError("wrong offline vocabulary")
    import tiktoken
    if tiktoken.__version__ != "0.14.0":
        raise ValueError("use tiktoken 0.14.0")
    enc = tiktoken.get_encoding("o200k_base")
    shared = len(enc.encode_ordinary(coverage.decode()))
    return shared, enc.encode_ordinary


def fixture(i, n):
    # Bound directory fan-out for exact path checks on large cases.
    key = f"d{i//10000:02}/b{i//100%100:02}/note{i:05}.md"
    person = TERMS[i % 2] if i % (n//4) in (0, 1) else "Иван Примеров"
    rows = [f"Выписка {i}, лист {j}. {person if j == 10 else 'Свидетель'}. Учебная опись {i%77}, {1800+i%100} год."
            for j in range(20)]
    return key, ("\n".join(rows)+"\n").encode()


def interactive(cli, queries):
    opened = start = time.perf_counter()
    replies = []
    with subprocess.Popen([*cli,"store","search-session"],stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        try:
            for term in queries:
                proc.stdin.write((json.dumps({"term":term})+"\n").encode())
                proc.stdin.flush()
                raw = proc.stdout.readline()
                if not raw:
                    raise ValueError("missing session response")
                replies.append((raw,time.perf_counter()-start))
                start = time.perf_counter()
        finally:
            proc.stdin.close()
        if proc.stdout.read() or proc.wait():
            raise ValueError("session failed or produced extra output")
    return replies, time.perf_counter()-opened

def session_timing(cli, n):
    """Compare equal CLI calls with a live pipe. Send the next question only after the reply."""
    import statistics
    queries = [*TERMS,"Вымышленный отсутствующий",*TERMS,"Вымышленный отсутствующий",TERMS[0]]
    def standalone(term):
        start = time.perf_counter()
        raw = subprocess.check_output([*cli,"store","search",term,"--json"])
        return raw, time.perf_counter()-start

    single, cold, warm, totals = [], [], [], []
    for reverse in (False,True):
        if reverse:
            pages, elapsed = interactive(cli, queries)
        separate = [standalone(t) for t in queries]
        if not reverse:
            pages, elapsed = interactive(cli, queries)
        totals.append(elapsed)
        for term,(plain,_),(response,_) in zip(queries,separate,pages):
            expected, actual = json.loads(plain), json.loads(response)
            if (actual.pop("scope") != "verified memory snapshot"
                    or expected.pop("scope") != "current stored lines" or expected != actual
                    or actual["next_offset"] is not None
                    or len(actual["rows"]) != (4 if term in TERMS else 0)
                    or any(row["live"]!="matches" or term not in row["text"] for row in actual["rows"])):
                raise ValueError("session result mismatch")
        single.extend(t for _,t in separate)
        cold.append(pages[0][1])
        warm.extend(t for _,t in pages[1:])
    print(json.dumps(dict(documents=n, single_seconds=statistics.median(single),
                          first_seconds=statistics.median(cold), next_seconds=statistics.median(warm),
                          single_total=sum(single), session_total=sum(totals))),flush=True)


FILE_SEARCH = """
from pathlib import Path
import sys
root = Path(sys.argv[1])
for path in sorted(root.glob('d*/b*/note*.md')):
    body = path.read_text(encoding='utf-8')
    for term in sys.argv[2:]:
        if term in body:
            for number, line in enumerate(body.splitlines(), 1):
                if term in line:
                    print(f'{path.relative_to(root).as_posix()}:{number}:{line}')
"""


def followups(cli, root):
    """Five successive questions. Compare the same complete (file, line, text) sets."""
    terms = [TERMS[0], "Мария", "Николай Тестов", "Тестова", "Ольга Тестова"]

    def files():
        started = time.perf_counter()
        replies = [subprocess.check_output([sys.executable, "-IB", "-X", "utf8", "-c",
                                            FILE_SEARCH, root, term]) for term in terms]
        return replies, time.perf_counter()-started

    scans, sessions = [], []
    for reverse in (False, True):
        if reverse:
            answers, elapsed = interactive(cli, terms)
        matches, duration = files()
        if not reverse:
            answers, elapsed = interactive(cli, terms)
        scans.append(duration)
        sessions.append(elapsed)
        for raw, (reply, _), count in zip(matches, answers, (4,4,0,4,0), strict=True):
            page = json.loads(reply)
            found = sorted(f"{r['key']}:{r['line']}:{r['text']}" for r in page["rows"])
            if (page["scope"] != "verified memory snapshot" or page["next_offset"] is not None
                    or len(found) != count or found != sorted(raw.decode().splitlines())
                    or any(r["live"] != "matches" for r in page["rows"])):
                raise ValueError("file/session mismatch")
    return dict(scan_series=scans, session_series=sessions)


def run(n, count, profile, session=False, *, release=False):
    cli = [sys.executable, "-IB", "-X", "utf8", KIT]
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        if shutil.disk_usage(base).free < 5 * 1024**3:
            raise ValueError("insufficient free disk")
        root = base / "demo"
        config = base / "profile.json"
        config.write_text(json.dumps({"workspace":str(root)}))
        selector = ["--profile", config] if profile else ["--workspace", root]
        def call(*args):
            return subprocess.check_output(cli + selector + list(args))
        call("init")
        expected = {}
        for i in range(n):
            key, data = fixture(i,n)
            p = root / key
            p.parent.mkdir(exist_ok=True,parents=True)
            p.write_bytes(data)
            expected[key] = digest(data)
        plan = json.loads(call("store","drift","--json"))["manifest"]
        if not plan or plan["files"] != [dict(path=k, sha256=v) for k,v in sorted(expected.items())]:
            raise ValueError("unexpected fixture manifest")
        path = base / "manifest.json"
        path.write_bytes(json.dumps(plan).encode())
        call("store","import","--author","benchmark","--manifest",path,digest(path.read_bytes()))
        del plan
        if session:
            return session_timing(cli+selector,n)
        # Both baselines inspect the same files locally. Only tool replies enter the token totals.
        full, lines, hits = [], [], [[] for _ in TERMS]
        for key in expected:
            text = (root/key).read_text(encoding="utf-8")
            for idx,term in enumerate(TERMS):
                if term in text:
                    full.append(key+"\n"+text)
                    for line_no,line in enumerate(text.splitlines(),1):
                        if term in line:
                            lines.append(f"{key}:{line_no}:{line}\n")
                            hits[idx].append((key,line_no,line))
        def measure(batched):
            start = time.perf_counter()
            if batched:
                replies = [call("store","search",TERMS[0],"--also",TERMS[1],"--json")]
            else:
                replies = [call("store","search",t,"--json") for t in TERMS]
            return replies, time.perf_counter()-start

        def file_search():
            start = time.perf_counter()
            raw = subprocess.check_output(cli[:-1]+["-c",FILE_SEARCH,root,*TERMS])
            elapsed = time.perf_counter()-start
            if raw.decode().splitlines() != "".join(lines).splitlines():
                raise ValueError("plain file search mismatch")
            return elapsed

        # Alternate order, exclude decoding in both arms and require identical repeats.
        single_raw, s1 = measure(False)
        f1 = file_search()
        (batch,), b1 = measure(True)
        repeated_batch, b2 = measure(True)
        f2 = file_search()
        repeated_single, s2 = measure(False)
        if repeated_batch != [batch] or repeated_single != single_raw:
            raise ValueError("unstable results")
        separate = [json.loads(raw) for raw in single_raw]
        obj = json.loads(batch)
        if len(obj["pages"]) != len(TERMS):
            raise ValueError("missing page")
        for single,page,truth in zip(separate,obj["pages"],hits):
            found = sorted((r["key"],r["line"],r["text"]) for r in page["rows"])
            if (single["revision"] != obj["revision"] or any(single[k] != page[k] for k in page)
                    or page["next_offset"] is not None or len(truth)!=4 or found!=sorted(truth)
                    or any(r["live"]!="matches" for r in page["rows"])):
                raise ValueError("retrieval mismatch")
        result = dict(documents=n, hits=sum(map(len,hits)), search_batch_bytes=len(batch),
                      separate_seconds=[s1,s2], batch_seconds=[b1,b2], file_seconds=[f1,f2])
        if count:
            shared, encode = count
            result["o200k_base"] = dict(shared=shared, whole=shared+len(encode("".join(full))),
                                        lines=shared+len(encode("".join(lines))),
                                        kit=shared+len(encode(batch.decode())))
        if release:
            result.update(followups(cli + selector,root))
        else:
            print(json.dumps(result), flush=True)
        return result


def benchmark_code():
    """Bind the synthetic report to the measured CLI, runtime modules and benchmark."""
    sources = [KIT, *sorted(p for p in KIT.parent.joinpath("tools").glob("*.py")
                            if not p.name.startswith("test_"))]
    return digest(json.dumps([(p.name, digest(p.read_bytes())) for p in sources]).encode())


def release_rows(results, version):
    """Render the same measured values for both README tables."""
    from statistics import median
    if [r["documents"] for r in results] != [1000, 10000, 50000]:
        raise ValueError("all three release sizes required")
    rows = []
    for r in results:
        counts = r["o200k_base"]
        if r["hits"] != 8 or counts["shared"] != 371:
            raise ValueError("review changed benchmark inputs")
        ms = [round(1000 * median(r[k])) for k in ("file_seconds", "batch_seconds", "scan_series", "session_series")]
        values = [r["documents"], counts["whole"], counts["lines"], counts["kit"], *ms]
        rows.append("| " + " | ".join(map(str, values)) + " |")
    rows.append(f"\n<!-- KRK benchmark {version} -->")
    return "\n".join(rows)


def main():
    def offline(event, args):
        if event.startswith("socket."):
            raise PermissionError("offline")
    sys.addaudithook(offline)
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", choices=(1000,10000,50000), default=None)
    parser.add_argument("--profile", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--tokens", action="store_true", help="read fixed synthetic skill output from stdin")
    mode.add_argument("--release", action="store_true",
                      help="measure all sizes with tokens and print README rows on stderr")
    mode.add_argument("--check-release", action="store_true", help="check the saved report against the code")
    mode.add_argument("--session", action="store_true", help="time independent searches and interactive sessions")
    parser.add_argument("--log", action="store_true", help="emit the synthetic CSV only")
    a = parser.parse_args()
    if (a.release or a.check_release) and (a.log or a.profile or a.sizes is not None):
        parser.error("--release uses all default release inputs")
    if a.log:
        sys.stdout.buffer.write(LOG.encode())
        return
    info = json.loads(subprocess.check_output([sys.executable,"-IB","-X","utf8",KIT,"doctor","--self-test"]))
    if info["schema"]!=1 or info["problems"] or info["self_test"]!="passed":
        raise ValueError("doctor failed")
    if a.check_release:
        report = json.loads((KIT.parent/"examples/benchmark.json").read_bytes())
        if report["version"] != info["kit_version"] or report["code_sha256"] != benchmark_code():
            raise ValueError("rerun the release benchmark on this code")
        rows = release_rows(report["results"], report["version"])
        for name in ("README.md", "README.ru.md"):
            if rows not in (KIT.parent/name).read_text(encoding="utf-8"):
                raise ValueError("refresh benchmark rows in " + name)
        return
    before = benchmark_code() if a.release else None
    count = token_counter() if a.tokens or a.release else None
    results = [run(n,count,a.profile,a.session,release=a.release)
               for n in ([1000,10000,50000] if a.release else a.sizes or [1000])]
    if a.release:
        if before != benchmark_code():
            raise ValueError("benchmark inputs changed during measurement")
        print(release_rows(results,info["kit_version"]), file=sys.stderr)
        import platform, sqlite3
        print(json.dumps(dict(version=info["kit_version"], code_sha256=before,
                              os=platform.system(), arch=platform.machine(),
                              python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                              results=results), indent=2))


if __name__ == "__main__":
    main()
