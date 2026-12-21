# Kinship Research Kit

[Русский](README.ru.md) · [Connect an agent](AGENT-SETUP.md) · [Guide](GUIDE.en.md)

**Local RC.2 candidate** supports reviewed skill versions 1.80.0 and 1.81.0.

**Why send an AI agent back to the archive for a record you already have?**

Pair Kinship Research Kit with [ex-ussr-kinship-research](https://github.com/DenisSergeevitch/ex-ussr-kinship-research). The skill guides source selection and evidence review. Kit checks your files and search history first. Your agent gets the relevant lines and can see which pages still need a look. Local search also works without the skill.

**71% fewer response tokens** with excerpts instead of full lines. **9.5× faster** when looking up 100 known IDs in batches instead of one at a time in Kit. [See the real archive tests](#results-on-real-data).

> **Ask your agent**
>
> What supports my great-grandfather’s birth date? Check the tree and saved scans first. Show me the page and tell me what still needs checking.
>
> **Example reply using fictional records**
>
> The GEDCOM cites book 1, page 25. I found the same scan in two folders. The files are identical, so they count as one source. The date is clear, but one letter in the surname is hard to read. I’ll show you the line on the scan. We can skip the download.

[Try a lookup](#questions-to-ask-your-agent) · [Get started](#before-a-search)

## What changes in practice

| Situation | What Kit does |
|---|---|
| You know a name, place, date or event | Finds biographical entries across registers and local notes, including leads without a scan. Shows which details match the same GEDCOM event. |
| An agent is about to repeat a search | Compares archive references. Shows gaps and reviewed ranges from confirmed `cards-v2` events. Similar names alone never establish coverage. |
| Two agents choose the same pages | Checks numeric ranges for overlaps when reserving work in one store. Preserves conflicting drafts. |
| Scans were renamed or copied | Matches SHA-256 and distinguishes a file match from a fully checked multi-file citation. |
| A source path is missing | Searches selected backups and compares citations. On macOS, it can also compare a crop or compressed image with a suspected original. Preview a repair, then apply or undo the reviewed batch. |
| You correct a surname reading | Identifies affected decisions and keeps their history. The agent brings doubtful scans to a human reader. |

**Record each search once.** Kit exports results to the standard `search-log.csv` and attaches a verified skill SQLite snapshot read-only. The agent reconciles CSV changes and rebuilds the snapshot after edits. [How it works](GUIDE.en.md).

<details>
<summary><strong>First run with a GEDCOM, loose documents or multiple cases</strong></summary>

Point your agent at a folder. `project open --json` checks skill compatibility, local instructions and case contents. The first migration plan shows people, places, dates and events before copying anything. The agent reviews the scope and selects a new destination. After interruption, `project recover` helps resume verification or repeat migration separately.

Family testimony, hypotheses and contradictory accounts keep their wording and status. A person can be in the register without a scan. Kit checks declared files separately and shows how each source relates to the person.

- **With GEDCOM.** Kit catalogs material and connects citations to tree records. Multiple trees can be combined in a separate draft. Ambiguous pairs remain distinct.
- **Loose files only.** Kit extracts mentions, suggests links and builds a GEDCOM draft when enough information survives. Missing generations and unclear handwriting need human attention.
- **Multiple cases or an empty folder.** The agent shows the selected scope or asks where to find materials. Local cloud exports work too. Installing optional skills requires consent.

In a shuffled copy of a real case, Kit preserved **all 76 randomly named files**. Of 89 entries, 17 matched local bytes. Two multi-file references remained incomplete. Text or tree evidence suggested leads for 48 of the 74 entries awaiting review. A lead does not establish kinship.

</details>

## Results on real data

We tested a local build of Kit 0.1.0-rc.1 on a copy of one archive using an Intel Mac. Token counts cover tool responses in `o200k_base`. We did not measure total agent usage or research costs.

| 100 known IDs | One at a time | Batches of 10 |
|---|---:|---:|
| Search time | 36.09 s | **3.79 s** |
| Response tokens | 81,677 | **57,935** |
| Matching locations | 914 | 914 |

Batching saved **29% of response tokens** in an open session. Both modes returned the same documents, versions, line numbers and freshness flags. Medians cover ten paired trials with alternating order and a 64 KiB limit per reply. When the next question depends on the answer, use `python3 -IB -X utf8 toolkit.py --profile "$PROFILE" lookup --follow`.

**Keep the context small.** In a separate five-ID lookup, the agent received all 52 hits in **3,861 tokens** with excerpts or 13,509 with full lines. It can request the exact line in the same session.

<details>
<summary>How Kit compares with direct scans of files and skill registers</summary>

First ten claims in one case, 69 local documents. We counted supporting and opposing references and SHA-256 matches. Median of three runs on an Intel Mac, output tokens in `o200k_base`.

| Method | Time | Output tokens |
|---|---:|---:|
| Script reading skill CSVs, checking hashes and returning rows | 0.039 s | 6,501 |
| Kit, ten separate summaries | 9.41 s | 4,162 |
| **Kit, one batch summary** | **1.61 s** | **2,053** |

A focused CSV lookup was faster. Kit also verifies the store and reports gaps and prior searches. The summary was 68% shorter than the full rows. Filtering CSV output can also save tokens.

- Two independent agents found 11 supporting references and no opposing ones. One of the 11 had a matching file but an incomplete set. Commands took about 1.7 s with the skill and about 23 s with Kit including startup checks. This was one pair of runs. Neither used the network.
- Ten birth events took **11.16 s separately or 1.12 s in one batch**. Both modes rechecked the evidence before returning identical detailed reports. A compact batch took 1.15 s and returned 1,254 tokens with counts, gaps and next steps. Medians of three runs while other tests were running.
- The five-ID search covered 572 current and 1,708 archived text files. All 52 hits across 49 distinct lines were checked against the source text. The following figures are medians from three repeat trials on an Intel Mac.
- A Python scan including the ZIP returned full lines in 0.74 s and 12,172 tokens, excerpts in 0.76 s and 3,518 tokens. Kit with store verification returned full lines in 4.17 s and 13,509 tokens, excerpts in 4.17 s and 3,861 tokens. Direct filtering was faster.
- Five follow-up questions in one Kit session with one full line requested for each took 7.28 s and 5,909 response tokens. Reviewing original documents remains essential.

</details>

<details>
<summary>Trials on training data with skill 1.80.0</summary>

| Fictional case | Tokens, skill → with Kit | Time, skill → with Kit |
|---|---:|---:|
| Locate 30 unread pages | 16,822 → 424 | 329 → 402 ms |
| Find one birth citation | 1,410 → 191 | 343 → 361 ms |
| Collect 10 death citations | 11,886 → 1,914 | 353 → 363 ms |
| Find 100 christening citations | 120,523 → 18,924 | 485 → 414 ms |

We compared standard skill 1.80.0 output with brief Kit responses on prepared data. Gap calculation needs confirmed `cards-v2` events. A narrow SQL query or line filter can be faster and smaller. Measurements cover command time and response tokens. Total research costs remain unknown. [Method](examples/research-benchmark.md) · [Two-agent pilot](examples/pilot.md).

</details>

<details>
<summary>Search across 1,000, 10,000 and 50,000 files</summary>

The first three measurements are tokens. The rest time one batch and five queries on an Intel Mac. Direct scans read files each time. Kit verifies the snapshot at session startup.

| Files | Full text | Lines | Kit | Files, ms | Kit, ms | 5 scans, ms | Session, ms |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1000 | 4951 | 711 | 877 | 238 | 437 | 1190 | 505 |
| 10000 | 5071 | 717 | 889 | 755 | 1148 | 3703 | 1342 |
| 50000 | 5071 | 717 | 889 | 3259 | 4440 | 16095 | 5112 |

<!-- KRK benchmark 0.1.0-rc.1 -->

On 50,000 files, five questions in one Kit session took 5.11 s versus 16.10 s for five direct scans. Two runs per mode on one Intel Mac. A single scan, a batch and a session answer different needs. [Benchmark report](examples/benchmark.json).

</details>

## Questions to ask your agent

Append each command below to `python3 -IB -X utf8 toolkit.py --profile "$PROFILE"`. `CAT` and `HASH` stand for the catalog path and its SHA-256. The last column shows excerpts from separate fictional examples.

| Question | Short command | Example response |
|---|---|---|
| Where do both spellings occur? | `lookup Ivanov Ivakov` | `"excerpts_only":true` |
| What do we already know about this person? | `store person P1 --biography --json` | `"direct_person_link":true` |
| Which claims have local files? | `lookup --claim C1 --claim C2` | `"details_omitted":true` |
| Where can I find a missing link? | `project relink --investigate --json` | `"suggestions_only":true` |
| Do the registers agree? | `sync-registers --json` | `"next_action":"case_audit"` |
| Where is the birth citation? | `fact CAT HASH I1 BIRT --json` | `"locator":"Book 1 p25"` |
| Which pages remain? | `store check-search --brief --json < plan.json` | `"gaps":[[21,25]]` |
| Is the volume already assigned? | `store dispatch PLAN SHA --json` | `"decision":"in_progress"` |
| Where should this branch start? | `branch PLAN SHA --json` | `"state":"review_new_copy"` |
| Is this scan saved under another name? | `duplicates CAT HASH FILE SHA --json` | `"verified_count":2` |
| Which scans need human eyes? | `scan-review queue --json` | `"status":"unclear"` |
| Whose names could be confused? | `identity queue CAT HASH --json` | `"ambiguous":true` |
| Which source contradicts the claim? | `store claim C1 --brief --json` | `"against":["A3"]` |
| What needs a new review? | `decisions queue --json` | `"state":"recheck"` |
| What did the other agent change? | `draft inspect FILE SHA --json` | `"conflicting_fields":["summary"]` |

When handwriting or spelling is uncertain the agent must show the original to a human. After `scan-review flag`, Kit blocks a negative result until the issue is resolved. Always verify kinship independently.

<details>
<summary>More commands and responses</summary>

| Task | Command | Example response |
|---|---|---|
| Keep a downloaded scan | `catalog capture FILE RECEIPT SHA --json` | `"state":"saved"` |
| Check five-register references | `case audit --json` | `"references_valid":true` |
| Reuse OCR for print | `index ocr frames.tsv 1 1` | `"reused":true` |
| Preview a GEDCOM edit | `identity diff CAT HASH I1 P1 BIRT RECEIPT --json` | `"tree_written":false` |
| Check space for a package | `materials inspect LIST NEW --json` | `"space_available":true` |
| Inspect a source correction | `store impact --since 7 --json` | `"kind":"document"` |
| Connect local MCP | `mcp --stdio` | `tools/list → claim, person` |

</details>


## Before a search

Ask your agent to follow [setup](AGENT-SETUP.md) and try the [fictional case](GUIDE.en.md). Follow the [planning and human review procedure](GUIDE.en.md) before assignment. Claim review requires one imported case with all five registers. Use `onboard --json` for the first inventory and `case readiness --discover --json` for a legacy store.

### Interactive search

Batch variants with `python3 -IB -X utf8 toolkit.py --profile "$PROFILE" lookup Ivanov Ivakov` (uses `--also`). For follow-ups, run `python3 -IB -X utf8 toolkit.py --profile "$PROFILE" lookup --follow` (brief `store search-session`). For one question use `python3 -IB -X utf8 toolkit.py --profile "$PROFILE" lookup Ivanov`. [Expand a line and follow incomplete pages](GUIDE.en.md).

### Check a stored revision

Run `python3 -IB -X utf8 toolkit.py --profile "$PROFILE" store status --live`. Review differences privately with the writer using [the manifest procedure](GUIDE.en.md). Kit runs offline and leaves your tree untouched. Windows is experimental. [Security](SECURITY.md) · [MIT](LICENSE)
