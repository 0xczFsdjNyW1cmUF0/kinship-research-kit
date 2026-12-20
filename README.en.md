# Kinship Research Kit

**Spend fewer tokens rereading files. Get from a surname to the record faster.**

**We recommend pairing Kit with [ex-ussr-kinship-research](https://github.com/DenisSergeevitch/ex-ussr-kinship-research).** The skill helps you choose sources and weigh evidence. Kit puts the research you already have to work. You can also search your own notes without the skill.

Kinship Research Kit (KRK) is a local toolkit for genealogy research with AI agents. Your agent searches saved material, gets the matching lines with their file paths and document versions, and reads surrounding passages as needed. You can trace the answer back to the transcript and check the original record.

**81% fewer tokens** to retrieve eight mentions from 50,000 documents. The agent received 984 tokens with Kit versus 5,071 when reading matching files in full. In a separate test, **five successive searches took 5.17 s with Kit versus 16.52 s for repeated Python file scans**.

[Try 1,000 files](#example-with-1000-files) · [Compare results](#how-many-tokens-can-you-save) · [Connect an agent](AGENT-SETUP.md) · [Русский](README.md)

## When Kit helps most

| Your task | What Kit does | What you get |
|---|---|---|
| Look up a surname and three spellings | Searches all variants in one batch at a single revision | File paths, line numbers and a clear indication of more results |
| Resolve a discrepancy between transcripts | Retrieves earlier versions and checks a matching document against the file on disk | A way to distinguish the old reading from a recent correction |
| Hand work to another agent | Shows changes since a revision and rejects a write based on a stale card | Another agent cannot silently overwrite your edits to that card |
| Revisit an inventory | Compares a proposed search with recorded search events | Overlapping ranges, including searches that turned up nothing |

The v1.80.0 skill already provides evidence audits, a search log and a rebuildable SQLite database for registers. Kit adds full-text search across stored transcripts, document history and conflict checks on writes. If two agents open a card and one edits it, the store rejects a second write based on the old version even if the agent forgets to check.

**Without the skill**, start with a copy of your Markdown transcripts. Ask your agent to find two spellings of a surname, show one line on either side of each match and flag documents that have changed on disk. Kit works locally and preserves a history you can check independently of the chat.

**With the skill**, start with a copy of an existing case. Kit checks cross-register links and helps you decide what to reread before your next archive visit. [See the parish register example](#why-pair-kit-with-the-skill).

## How many tokens can you save?

**50,000 documents, eight mentions, 984 tokens with Kit.** Reading all eight matching files in full with the skill took 5,071 tokens. Kit cut tool response volume by **81%** in this task.

The [reproducible task](tools/benchmark.py) uses skill v1.80.0 and Kit. Check the search log, find Pyotr Testov and Maria Testova in fictional transcripts and cite the source of each line. All three methods found the same eight matches. Each document contained 20 lines.

The first three results count tool response tokens for the skill with whole files, matching lines or Kit. The next columns time a single pass for two known names and a separate series of five questions, including two with no matches.

| Files | Full text | Lines | With Kit | Files, ms | Kit, ms | 5 scans, ms | Kit session, ms |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1000 | 4951 | 711 | 972 | 264 | 446 | 1255 | 495 |
| 10000 | 5071 | 717 | 984 | 762 | 1189 | 3808 | 1347 |
| 50000 | 5071 | 717 | 984 | 3373 | 4636 | 16521 | 5171 |

<!-- KRK benchmark 0.1.0-beta.9 -->

**When is a plain file search enough?** For the text of a line alone, direct search was faster and used fewer tokens in this test. At 50,000 documents, the extra 267 tokens in Kit’s reply carry the database revision, document versions, checks against files on disk and pagination details. Those details matter when several people or agents edit the same material. For follow-up questions Kit verifies a snapshot once at startup and uses it for all five queries. In this scenario direct search reads the files again for each query.

<details>
<summary>What we measured and how to repeat it</summary>

Every token count includes the same 371-token reply from the skill’s `coverage_view.py`. The skill supports both file-reading strategies. We counted tool response text with `o200k_base`, excluding instructions, conversation history, reasoning and final answers.

Times are medians of two runs in opposite order on an Intel Mac. We compare a Python line search with one Kit `--also --json` batch including integrity checks. Timing includes process startup and excludes the shared skill step, import and token counting. It covers local retrieval only. Total investigation time depends on the agent and sources. [Reproduce the measurements](#reproduce-the-comparison). The series issues five predefined terms one at a time. We time five script launches against one Kit session from startup to shutdown, including the first answer. The skill does not prescribe a search tool. Faster file scanners or a custom index can change these results.

</details>

## How much text reaches the agent?

> Which transcripts mention Pyotr Testov (Пётр Тестов)? Show the lines and where they came from.

| Local collection | Query | What the agent received |
|---|---|---|
| 1,000 files, 40,000 lines, 5.74 MB | `store search "Пётр Тестов"` | **4 matches, 697 bytes** including source references |

One match points to line 20 of `test0750.md`. To check the identity, the agent can read lines 19–21 of that document version. The other transcripts stay on disk.

This [synthetic example](#example-with-1000-files) measures the output of one command. Token savings depend on the model, the number of matches and how much the agent would otherwise read.

## Interactive search

1. **Known queries.** Group surnames, spelling variants and IDs with `store search` and `--also`. Kit verifies the index once for the batch.
2. **Each answer suggests the next question.** Keep one `store search-session` open. Look up a surname, spot a spelling variant and check that variant in one transcript.
3. **One lookup.** Use plain `store search`.

### Checks before the first reply

**The first question costs more.** Kit creates and verifies a SQLite snapshot in memory before returning results. No disk transaction stays open between questions. Allow memory for the snapshot throughout the session.

Kit checks the full-text index, documents, lines and digests on one snapshot. With thread support and SQLite’s `memdb` shared memory backend, checks run in parallel for databases up to 1,024 MiB. Otherwise Kit runs the same checks sequentially. A failed check stops the session.

Each agent keeps its own snapshot. If memory is tight, close finished sessions and limit concurrent searches.

Kit verifies the contents of the initial ZIP when opening a session. For ZIPs up to 64 MiB, it keeps the SHA-256 digest of the verified bytes in memory and hashes the entire file before and after each search. This avoids repeated decompression. Larger ZIPs retain full content checks. During verification, Kit temporarily loads compressed ZIPs up to 64 MiB into memory.

If `doctor.search_session_options` includes `--max-scratch-mib`, you can lower the threshold for parallel checks. Set it to `0` for sequential checks. The threshold covers the total size of database pages. Process memory can exceed that size even in sequential mode.

Check `doctor.search_session`, launch `ledger store search-session` and send one JSON object per line. These examples use the 1,000-file demo below while its temporary directory still exists.

```jsonl
{"term":"Пётр Тестов"}
{"term":"учебной описи","path":"test0750.md","limit":3}
```

**If a session is already open**, send known variants in one message. Check that `doctor.search_session_batch` is `true` first. If `doctor.search_session_options` includes `--ready`, you can start `ledger store search-session --ready`. After snapshot verification, Kit emits a separate line with `ready: true` and the revision. Preparation takes time and memory even before the first query.

```jsonl
{"term":"Пётр Тестов","also":["Петр Тестов","Мария Тестова"],"limit":4}
```

The `pages` array starts with the reply to `term`, followed by each item in `also`. Filters and limit apply to every query. Continue each query separately using its own `next_offset`. Guards run before and after the entire batch. An error ends the session without sending partial batch results. For large batches, choose a small per-query `limit`. Kit holds all pages of the batch in memory before sending them.

Wait for a reply before sending another question. For more results, pass `next_offset` as `offset` with the same filters. You can filter by `path` and `person` and choose either `literal` or `unordered`. Check `revision` and `scope`. Each `live` flag covers only the matching document. Changes to the database, profile or protected files can end the session with an error. Stop and review the cause. Close stdin and check the exit code when finished. Use `store verify --live` to check the full workspace.

## Why pair Kit with the skill?

[ex-ussr-kinship-research](https://github.com/DenisSergeevitch/ex-ussr-kinship-research) gives agents a research method, guidance on weighing evidence and a case format. Kit adds local search across accumulated records and revision history. Start with a copy of an existing case and share standard registers with colleagues who use the skill alone.

| Research question | How the skill helps | What Kit adds |
|---|---|---|
| What do we know about this person? | Connects people, claims and sources through registers. | Assembles a brief by ID. Retrieve specific lines and distinguish confirmed search links from uncertain ones. |
| Where have we looked already? | Logs queries, conditions and outcomes, including searches that found nothing. | Compares a proposed query with recorded events before opening a source. Flags repeats and partial matches. |
| What did other agents change? | Sets rules for maintaining case files and justifying conclusions. | Shows changes since a chosen revision and rejects a write based on a stale card version. |

**A parish register example.** Following the skill, an agent notes that a search of leaves 1–20 found no entry. If the search was saved on a Kit card, a new request for leaves 10–30 will flag the overlap. The agent can start with **leaves 21–30** or document why an earlier section warrants a second look, such as a clearer scan. [See the search comparison tests](tools/test_review.py).

## Three more reasons to try Kit

- **Keep your case format.** Kit checks links across the five registers in the skill’s v1.80.0 format and preserves original bytes, extra columns and optional claim history. [Import and export](#exchange-with-ex-ussr-kinship-research-v1800).
- **Reuse recognized text.** Kit caches local OCR results for printed Russian and English pages. Review manuscripts visually. [OCR requirements](#local-ocr-for-agents).
- **Check changes before handoff.** Compare stored versions with files on disk and restore a snapshot to a separate directory. Back up scans, photos and GEDCOM files separately. [Recovery and export test](tools/test_case.py).

## Try it without family data

Give your agent the [setup guide](AGENT-SETUP.md) and this task. You need an agent that can run local commands safely. No dedicated server or particular model is required.

> Check the installation offline. Run the 1,000-file example in the README. Show the matching lines, their sources and the response size. Keep my case closed.

Kit sends no research materials over the network and never edits your tree. Check your agent’s privacy settings and use an encrypted disk before working with personal data. [Security](SECURITY.md) · [Agent contract](AGENTS.md)

If Kit helps your research, star the project on GitHub and [tell us which task got easier](https://github.com/0xczFsdjNyW1cmUF0/kinship-research-kit/issues/new?template=feedback.yml). Use fictional examples in public discussions.

## Example with 1000 files

<details>
<summary>Run on macOS or Linux from a trusted copy with Python 3.11+ and private temporary storage</summary>

```sh
python3 -IB -X utf8 - <<'PY'
import hashlib, json, os, subprocess, sys, tempfile
from pathlib import Path

os.umask(0o077)
kit = [sys.executable, "-IB", "-X", "utf8", "toolkit.py"]
info = json.loads(subprocess.check_output(kit + ["doctor", "--self-test"]))
if info["schema"] != 1 or info["problems"] or info["self_test"] != "passed":
    raise SystemExit("Check doctor output")
with tempfile.TemporaryDirectory() as tmp:
    case = Path(tmp).resolve() / "demo"
    def run(*args):
        return subprocess.check_output(kit + ["--workspace", str(case), *args])
    run("init")
    rev = run("store", "status").decode().split()[1]
    files, size = [], 0
    for i in range(1000):
        name = f"test{i:04}.md"
        rows = []
        for j in range(40):
            person = "Пётр Тестов" if i % 250 == 0 and j == 19 else "Иван Примеров"
            rows.append(f"Документ {i}, лист {j}. {person}. Проверена запись за {1800+i%100} год в учебной описи {i%77}.\n")
        data = "".join(rows).encode("utf-8")
        (case / name).write_bytes(data)
        size += len(data)
        files.extend(["--file", name, hashlib.sha256(data).hexdigest()])
    run("store", "import", "--author", "tester", "--base", rev, *files)
    result = run("store", "search", "Пётр Тестов")
    print(result.decode("utf-8"))
    print(size, "bytes in documents /", len(result), "bytes in search output")
PY
```

</details>

## How to limit the response size

Check `store search --help` for the options in your installed build.

- `store search "Пётр Тестов" --also "Мария Тестова" --json` verifies the index once for both queries at the same revision. Each entry in `pages` corresponds to a query in order. Follow each query’s own `next_offset` separately, checking the revision.
- `store context sample --max-bytes 4096` caps the entire reply at 4 KiB including metadata. The same option works for `store person`, `store summary` and `store search --json`. The minimum is 256 bytes. Kit builds the full command response internally and limits the text sent to the agent.
- While `next_cursor` is present, repeat the same arguments with `--cursor VALUE`. Concatenate the `content` fields without separators before parsing any embedded JSON. Restart if results change. A null cursor with `incomplete=true` means you still need to check search offsets or missing handoff information.

### Reproduce the comparison

Run from a trusted source tree on macOS or Linux. The benchmark creates temporary fictional documents, checks all eight matching lines and their sources, verifies repeatability and times separate and batched calls in both orders. Add `--profile` to exercise profile selection.

```sh
python3 -IB -X utf8 tools/benchmark.py --sizes 1000 10000 50000
```

For token counts, use a separate environment with `tiktoken==0.14.0` and a preloaded `o200k_base` vocabulary. Export `TIKTOKEN_CACHE_DIR` as the absolute cache directory. Set `SKILL` to the absolute path of a reviewed skill v1.80.0 installation (`a64270f`). This example runs the skill’s local selection on a synthetic search log. Kit downloads no dependencies.

```sh
(
  set -eu
  umask 077
  root="$PWD"
  tmp="$(mktemp -d)"
  cd "$tmp"
  python3 -IB -X utf8 "$root/tools/benchmark.py" --log > search-log.csv
  python3 -ISB -X utf8 "$SKILL/scripts/coverage_view.py" search-log.csv --person P1 > coverage.json
  python3 -IB -X utf8 "$root/tools/benchmark.py" --release < coverage.json
)
```

Before every release, rerun this benchmark on the candidate. Replace the three rows and version marker in both READMEs with stderr output, refresh the conclusions and verify all links. Save stdout JSON as [examples/benchmark.json](examples/benchmark.json). Run `python3 -IB -X utf8 tools/benchmark.py --check-release` to verify the code digest and both tables. The release test checks the version and matching tables. `file_seconds` measures file search and `batch_seconds` measures Kit retrieval.

`shared` is included in each of `whole`, `lines` and `kit`. `search_batch_bytes` covers the search response alone. Times in seconds include CLI startup and integrity checks and exclude import and token counting. Compare on the same machine. The test does not measure total investigation time.

## Agent startup

1. Read AGENTS.md and SECURITY.md. Start in STOP. Check the trusted runtime yourself before opening data. Never download dependencies implicitly.
2. From trusted code run the command for this OS. Require SQLite FTS5. On Windows use a separate trusted environment with pywin32 311. If authorized to provision from reviewed local wheels, use the commands below.

| OS | doctor |
|---|---|
| Windows · Python 3.13+ · experimental | `py -3.13 -IB -X utf8 toolkit.py doctor --self-test` |
| Linux / macOS · Python 3.11+ | `python3 -IB -X utf8 toolkit.py doctor --self-test` |

3. Require exit 0 and JSON with `schema=1`, `problems=[]`, `self_test=passed`. Select only advertised `commands`. Verify skills and permissions separately. Windows lacks `pace`, `disk`, `library`, `transfer` and `--agent-policy` checks. Stop dependent actions if a required guard is missing.
4. In examples `ledger` and `krk` mean the checked interpreter with `-IB -X utf8 toolkit.py --workspace WORK` or `--profile PROFILE`. Pass paths as individual arguments. Keep data outside Git and synced folders. Modes 0700/0600 apply to POSIX. Check ACLs on Windows.
5. Start incoming cases with `case inspect INPUT --json` and the exchange section. Resume with `store status`, `store context BRANCH` and `store delta REV` from the last known revision. Reread conflicts. Close with `store verify --live` and `store backup`. Report revision, coverage, gaps and next action. Keep paths and reports private.

### Offline version diagnostics

Without a profile or workspace, run `python3 -IB -X utf8 toolkit.py versions --offline --json`. On Windows use `py -3.13 -IB -X utf8 toolkit.py versions --offline --json`. This reports the Kit version, tested exchange formats and a payload SHA-256 over a sorted compact JSON map of file hashes. The Git commit and ZIP have separate identifiers. `doctor.case_format` denotes the latest tested contract.

To inspect skills, append absolute installation roots and `--expected SHA256` using an independently reviewed four-file digest. No skill code runs. A missing or ambiguous x.y.z version in the SKILL.md header yields `null`. Compare file hashes to distinguish revisions. Without a trusted digest, `trust=unchecked`. A `matched` result applies only to the inspected skill files. Stop on `mismatch`, `unavailable` or errors. Keep preflight, local policy checks and actual skill invocation separate. Remote freshness remains unknown. There are no network checks or automatic updates.

GitHub Actions runs native source and ZIP tests only on pushes to `main`. Test `stage` locally. Earlier results for other revisions cannot establish acceptance of a new candidate.

### Authorized Windows PowerShell provisioning

Use a fresh external `$venv` and trusted wheel directory `$wheels`. Check each exit code. Keep using the same interpreter.

```powershell
py -3.13 -m venv "$venv"
& "$venv\Scripts\python.exe" -m pip install --no-index --find-links "$wheels" --only-binary=:all: pywin32==311
& "$venv\Scripts\python.exe" -IB -X utf8 toolkit.py doctor --self-test
```

## Local OCR for agents

Reuse existing text first. For authorized print run `ledger index ocr frames.tsv 1 10`. Each TSV row contains a one-based number, relative PNG/JPEG path and literal `print`. Inspect handwriting visually. macOS requires Apple Vision, Swift, sandbox-exec and ru-RU/en-US. Windows and Linux require local Tesseract with rus and eng models. The kit provides no network sandbox for Tesseract. Apply SECURITY.md.

Treat `ocr.status=probe-on-use` as preliminary. Read JSON lines. Exit 2, `ocr_unavailable`, `ocr_failed` or missing frames mean incomplete coverage. Report gaps without cloud fallback. Check hits and weak lines against originals. No absence claims from OCR.

- Windows — `%ProgramFiles%\Tesseract-OCR\tesseract.exe`, `tessdata`
- Linux — `/usr/bin/tesseract`, `/usr/share/tesseract-ocr/5/tessdata`, `/usr/share/tesseract-ocr/4.00/tessdata` or `/usr/share/tessdata`

Native Linux and Windows integration tests check a synthetic page, cache behavior and model loss on temporary copies. They require trusted Tesseract with both models, Pillow and DejaVu Sans (Linux) or Arial (Windows). Run from the kit root as shown below to fail on missing dependencies. Verify both `NativeTesseract` tests passed without skips.

```sh
KRK_TEST_TESSERACT=1 python3 -IB -X utf8 -m unittest discover -s tools -p test_print_ocr.py -v
```

```powershell
$env:KRK_TEST_TESSERACT = '1'
& "$venv\Scripts\python.exe" -IB -X utf8 -m unittest discover -s tools -p test_print_ocr.py -v
```

## Exchange with ex-ussr-kinship-research v1.80.0

A KRK snapshot covers managed data only. Keep separate backups of scans, GEDCOM, photos, attachments and every excluded item.

Use an owner-only copy outside Git and cloud folders (directories 0700, files 0600, no symlinks). Set `source_dir` to the input directory and `workspace` and `output_dir` to two new sibling paths. Use absolute paths with existing parents. Do not initialize the destination first.

```sh
umask 077
krk() { python3 -IB toolkit.py --workspace "$workspace" "$@"; }
krk case inspect "$source_dir" --json
```

Review the included and excluded files, counts and hashes locally. Set `approved_sha256` to the final digest only after reviewing the report. Keep file names private.

```sh
krk case import "$source_dir" "$approved_sha256"
krk case audit --json
krk index refresh --initialize
krk store backup
krk case export "$output_dir"
```

Place `person-register.csv`, `relationship-register.csv`, `artifact-register.csv`, `claims-register.csv`, `search-log.csv` and optional `claims-history.csv` (keyed by claim_id and seq) together at the case root or under `registers/`. Empty templates, additional columns, multiple subjects and negative searches retain their UTF-8 bytes. Export places these files at the root and leaves the separate KRK search-register.csv in the workspace.

Exchange also covers `case-intake.yaml`, `research-state.md`, `final-report.md`, `photos/README.md`, `sources/index.csv`, `interview-note.md`, dated drafts such as `previous-draft-2026-01-01.md` and Markdown directly under `sources/` with letters, digits, underscores or hyphens in the stem. YAML is inert text. No external link is opened. Export omits database history, private KRK cards, arbitrary reports and originals. Retain the source and snapshot.

`case audit` checks IDs, structure and references. It cannot establish kinship or source independence. Submit related edits in one `store import` with repeated `--file` options. Failure leaves the database unchanged. Correct or revert edited files before verifying again. For an older workspace restore a snapshot to a new location first and reconcile reviewed data before importing. Plain `init` retains the minimal KRK layout.

## Check a stored revision

After selecting a workspace, run `store status --live`. Plain `store status` leaves disk freshness `unchecked`. For managed documents and registers, expect exit 0 for `clean`, 1 with `changes`, or 2 with `incomplete`. Stop on errors or partial output. Require successful `store verify --live` before claiming complete coverage and again at handoff.

1. Capture `store drift --json` privately. It contains paths, check time, revision and scope. Exit 0 allows `changed`, `new` and `missing`. Exit 2 with `unsafe` or `unreadable` indicates incomplete coverage. Never change permissions to override a refusal.
2. When a `manifest` object is available, review each change and SHA-256 with the author. Save just that object, removing unapproved entries from `files`. Create a new private UTF-8 file outside the workspace, repositories and sync folders (POSIX 0600 in 0700, private DACL on Windows). Pin the final bytes separately by SHA-256. Missing files and incomplete checks suppress the draft.
3. The designated writer runs `store import --author editor --manifest ABS_PATH SHA256` in place of `--base` and `--file`. Reconcile conflicts manually and repeat verification. Never accept changes automatically.

`read`, `search` and `locate` show stored revisions. Per-file warnings provide limited coverage. `read --raw` sends diagnostics to stderr. For a stale handoff, `store context BRANCH --no-handoff` returns only cards marked as incomplete context. This grants no authority to proceed.

Check a pointer with `store reference document KEY [--version N]`, `store reference card @ID` or `store reference archive CODE`. JSON distinguishes the stored head (`current`), a past version (`historical`) and a `card`. Archive codes remain `unverified`. For `missing` (exit 1), try `store locate TEXT`. A resolved pointer cannot establish kinship.

## Search events and batch recording

[Legacy cards](examples/card.json) remain supported. For [event cards](examples/search-card.json), use `init --cards-v2` in a fresh workspace. For an existing case, run `store verify --live` and `store backup`. Retain the original case, snapshot and separately verified SHA-256. Select a **new** destination, run `restore SNAPSHOT SHA256 --cards-v2` and verify again. There is no in-place upgrade. Beta.3 rejects the new schema even before the first write. For rollback, restore the original snapshot separately. Retain the upgraded copy and reconcile later work using `store delta REV`. The old snapshot omits those changes.

- Optional event field `timestamp` records the actual local search time with a UTC offset, for example `"2026-01-02T00:01:02.321+05:45"`. The local calendar day must match `date`, here `2026-01-02`. Include seconds and `Z` or an offset from −14:00 through +14:00, with up to six fractional digits for seconds. Unknown offset `-00:00` is rejected. Omit the field for date-only events. Never infer it from the card write time. Old records remain intact. Before rolling back, check that the target version supports `timestamp`.
- With `schema=2`, card participants come from the stored person register. Each event selects its own subset of `people`. Use `link=unconfirmed` for uncertain matches and an empty list if no candidates are known. A `confirmed` link requires a participant. Each event ID belongs to one card. Submit a complete replacement with its latest `base`, retaining relevant events. That card cannot revert to eight fields.
- Results are `found`, `not_found`, `partial`, `blocked` and `unread`. Coverage is `complete`, `partial`, `unknown` or `none`. Supply the reviewed portion in `reviewed` for the first two, otherwise null. Only complete coverage permits `not_found`. A block never authorizes a retry. Each `evidence` entry such as `{"key":"WORKLOG.md","version":1}` must identify a matching version already stored before the batch. A reference cannot prove kinship.
- Define every used resource once per card. When stored `sources/index.csv` includes `key,name,aliases,collection,locator_format`, a known key must match its row (semicolon-separated aliases). Update descriptions through a reviewed index revision. The collection bound to a key stays fixed. The index is optional and never edited automatically. Distinct keys do not establish independence.

One writer can submit either format with `store record --author writer --revision REV --jsonl ABS_PATH SHA256`. Prepare a new private file outside the workspace and Git under the manifest rules. Supply one UTF-8 JSON object per line, with unique object keys and card IDs. BOM and CRLF are accepted. Review the selected workspace, revision, each card's `base` and the SHA-256 of exact file bytes. Keep URLs and secrets out. A row error reports `line` and `code` and cancels the entire batch. After commit, JSON reports the final revision and acknowledgements in `records`. If interrupted, inspect revision and history before proceeding. Never replay a batch automatically.

## Before a search

With 1.80.0, record the fonds, inventory and reviewed range separately. Limit negative findings to the descriptions examined. Verify both years using dated pages in the same section. Separate birth from residence, arrival from continuous residence, and each witness's observation period. Compare both sides of census cards. Related sheets from one census can share one source. Preserve competing links and contradictions.

1. After `store status --live`, run `store person ID --brief --json` or supply a quoted name. Omit `--brief` for details. Resolve ambiguous names by ID. Cards provide context. Only events with a confirmed participant appear under `searches`. Check `unconfirmed`, coverage gaps, references and the separate access journal.
2. Before assigning work and again before access, run `store check-search --json` with one UTF-8 object on stdin. The example uses a fictional register. Include optional `fonds`, `inventory`, `filters` and `resource_version` in the plan and the recorded event when known.

```json
{"people":["P1"],"resource":"demo","locator":"Volume 1","query":"Иван","variants":["Ivan"],"period":"1900","range":"1-20","fonds":"1","inventory":"2","filters":"birth","resource_version":"v1"}
```

3. Exit 0 means no matching event, 10 an exact repeat with or without a find, 11 a candidate, overlap, unknown person or access limitation. Exit 2 indicates an invalid plan. Stop on errors. This check grants no authority and opens no sources. For simple numeric intervals, `uncovered` is relative to each prior event. Review complex ranges manually.
4. For an exact repeat provide `repeat_reason` and a current prior card reference in `evidence`. Writes recheck inside the transaction. Preserve the event ID for a correction. Review reordered terms manually, including dates, numbers, negation and exact filters.
5. Resume with `store delta REV --limit 50`, `store summary --since REV --json` and `store person ID`. The summary counts current research cards changed after REV. `store search "Иван Петров" --unordered --person P1 --json` matches all words on a confirmed event line. The default remains phrase search. `--literal` matches substrings folding е/ё. Pass `next_offset` to `--offset` on the same revision.
6. `store person-backfill --dry-run --json` previews card history, register references and two separate logs. Names and internal references produce candidates. No automatic application, GEDCOM access or WORKLOG parsing. Cards marked `cancelled`, `withdrawn`, `superseded` or `retracted` remain in history.

On a block, immediately run `pace block`. On POSIX, `pace incidents` shows history and unknown legacy details. End the active action following SECURITY.md. Only after a separate owner decision in STOP, use `pace review-block --incident 1 --source-class unknown --reason captcha --owner-approved` with verified values. The block stays in force. These operations remain unavailable on Windows.

## Work cycle

- Run `store status` for the database revision. Use `store context BRANCH`, `store cards BRANCH`, `store delta REV`, `store locate TEXT` and `store read KEY --start 1 --end 3`. Document keys are relative paths. Card keys have an @ prefix. A branch section in CHECKPOINT-DETAILS.md begins with a level-two heading matching the branch. For large branches use paginated cards.
- Search current text using `store search TERM --also TERM`. FTS uses quoted phrases. Add `--literal` for substring search with case folding and Russian yo normalization. Respect INCOMPLETE markers and pass the next offset. A match is a lead. Keep source images and citations separately.
- Copy the JSON shape in examples/card.json. Use an anonymous local author and a unique stable ID. A new card uses base 0. An update uses its latest version ID, obtainable from `store history @ID`. Kinds are check, hypothesis, finding, handoff and blocker. Status is descriptive. Review conflicts manually. No automatic merges.
- Review changed local documents before import. Allowed inputs are visible Markdown and managed case files and CSV paths under registers. WORKLOG.md is append-only. Preserve CSV headers. Use the global revision from status and each file's independent SHA-256. Repeat the file flag for a transaction. Example: `ledger store import --author editor --base "$rev" --file RESEARCH-PLAN.md "$digest"`. Do not pass an unreviewed digest automatically.
- The secondary catalog indexes paths and selected register fields. Use plan rows like `| A1 | Examine source | owner |`. Optional reports under reports/ use README.md, result.md or index-card.tsv with five nonempty fields separated by tabs. Run `index refresh`, then `index card A1`, `index find TEXT` or `index delta REV`. Catalog revisions are independent from store revisions.
- Verify and back up after edits. Use `gedcom relative.ged` for read-only UTF-8 structural checks, including ancestry cycles. This is a conservative validator, not a standards certification or proof of identity.

## Optional skills

Install ex-ussr-kinship-research and genealogy-analyzer separately from trusted upstream sources. They are not bundled. For the combined workflow run `python3 -IB toolkit.py preflight SKILL_ROOT [OTHER_ROOT ...] --expected review` for all installations. This deliberately fails and prints a candidate digest. Independently review both SKILL.md files and the research skill's references/research-coordination.md and references/browser-and-captcha.md. Compare to trusted versions. Pin the approved aggregate SHA-256 outside the repository and repeat with that value. Pin and review any additional dependencies separately. Never let a skill relax SECURITY.md. Windows rejects package links and reparse points. Preflight checks four skill files, matching copies and the bundled agent and security policy hashes. On POSIX a skill directory alias must point to the same named package in another explicitly supplied canonical root. It never invokes a skill or grants access.

For local agent policy checks, append `--agent-policy "$project" --restrictions "$rules" --restrictions-sha256 "$approved_sha256"` to preflight. Keep the private JSON file (0600) in an owner-only directory (0700) outside Git, the source tree and the workspace. Use exactly four keys, `AGENTS.md`, `AUTONOMOUS-RESEARCH.md`, `NETWORK-CONTROL.md` and `roles`. Each holds a nonempty array of required text fragments. The last applies to every role. Review the file and pin its SHA-256 independently before use. Stop on any mismatch. This checks literal markers and cannot control browser actions. Never ship private rules.

## Development

Run `python3 -IB -m unittest discover -s tools` from the source directory. Tests create disposable synthetic workspaces. Before redistribution run `python3 -IB release.py check` and inspect the release list manually. Verify that [LICENSE](LICENSE) at the project root matches `kinship-research-kit/LICENSE` in the ZIP byte for byte.

## One codebase for private and public use

Keep only this source tree. Put private settings in an owner-only JSON file (0600) inside a private directory (0700) outside Git, the data directory and this distribution. Its minimal shape is `{"workspace":"/absolute/private/case"}`. Invoke `python3 -IB toolkit.py --profile "$profile" store status` instead of specifying --workspace. Both entry paths use the same commands, schemas, tests and security checks. A profile cannot load code or change permissions. Keep all registers and managed documents owner-only. Move no live case into Git. Use separate backups for source material and access journals.

For compatible snapshots containing a retired-path registry, add archived_paths_sha256 to the external profile with the original independently trusted registry digest. This is separate from the snapshot digest. Use restore into a new path only. Incompatible historical path layouts and schema variants may be rejected. This is not an in-place migration tool. Do not copy unreviewed archive files to a live case.

For each release, update both READMEs. Explain how new features help researchers, test a fresh example with the skill on synthetic data and show what Kit adds. Remove outdated commands and version comparisons. Keep current compatibility, migration and rollback guidance.

Each change goes into the shared core with synthetic regression tests. Run tests both from source and from a clean unpacked ZIP. Distribute only the verified output of release.py build. Never use an existing private Git history for distribution. Run `python3 -IB release.py staged` before committing. Check the exact public commit, its history and metadata separately before publishing.

### Legacy search migration

In a disposable private workspace, stage a 0600 copy as legacy-search.csv. Use `ledger normalize-search "$sha256"` with the verified original digest. This creates normalized-search.csv exclusively. Review migration_status (including inferred missing queries), legacy_status and original_columns_json before staging registers/search-register.csv for the normal revision-checked import. Keep the original. Duplicate IDs remain distinct by row number. Unknown layouts fail closed. Historical work-tmp notes stay database-only on pinned restores.

For an existing nested library, append `--collection RELATIVE_DIRECTORY` to the library command. Every path component must be a private directory without links. Live verification of a pinned migration accepts only byte-identical existing copies of the four standard ZCode roles outside the retired set. Restore never installs these roles.

## Synthetic POSIX agent fixture

```sh
umask 077
case_dir="$(mktemp -d)/demo"
case_dir="$(cd "$(dirname "$case_dir")" && pwd -P)/demo"
ledger() { python3 -IB toolkit.py --workspace "$case_dir" "$@"; }
ledger init
ledger index refresh --initialize
ledger store record --author reviewer < examples/card.json
ledger store context sample
ledger store search synthetic --also parentage --literal
cp examples/sample.txt "$case_dir/demo.ged"
ledger gedcom demo.ged
ledger store verify --live
ledger store backup
```

This demo uses temporary space. For lasting work choose a private permanent directory instead. The last line of backup output contains the snapshot path and SHA-256. Save both securely. Test a restore into another **nonexistent** sibling using those values.

```sh
python3 -IB toolkit.py --workspace "$case_dir-restored" restore "$snapshot" "$sha256"
python3 -IB toolkit.py --workspace "$case_dir-restored" store verify --live
python3 -IB toolkit.py --workspace "$case_dir-restored" index refresh --initialize
```

Snapshots cover versioned cards, managed documents and the CSV registers listed at backup. Separately protect untracked evidence, GEDCOM, scans, custom TSV, index history, OCR cache, security journal and policies. Restored indexes start a new revision sequence. A snapshot on the same disk is not disaster recovery.

## License

Kinship Research Kit code and documentation are available under the [MIT License](LICENSE). Include the copyright notice and license text when distributing copies or substantial portions of the project.

External skills are distributed separately under their own terms. The project license does not cover private research materials.
