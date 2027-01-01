# Kinship Research Kit

[Русский](README.ru.md) · [Connect an agent](AGENT-SETUP.md) · [One research shift](SHIFT.md) · [Guide](GUIDE.en.md)

**[Use Kit without a skill or an AI agent](MANUAL.md)** · From your first note to a tested restore.

**Find the record you already have before your agent spends another hour looking for it.**

Use Kit with [ex-ussr-kinship-research](https://github.com/DenisSergeevitch/ex-ussr-kinship-research). The skill guides the investigation and already provides CSV registers, SQLite views and evidence checks. Kit connects them to your local files, GEDCOM citations and search history. Your agent can bring back the relevant page, flag a doubtful reading and leave previously reviewed pages out of the next assignment.

**Start with what you already have.** On an open case, `project migrate --session --json --brief` checks the database, matches files to records and shows which questions still need a person. Preview a batch before changing a single row. [Repair an existing case](MANUAL.md#repair-an-existing-case).

**Spend tokens on the next question.** Send `{"claim":"C1"}` to `investigate --registered` for supporting and conflicting evidence. For related claims use `investigate --visit --registered --ids-only --rollup --claims C1 C2` on a reviewed case. One visit checks up to 100 claims, groups their search history and previews the handoff. Expand the relevant pages only. [Worked example](AGENT-SETUP.md) · [Measurements and limits](#results-on-real-data)

**Hand off a search without repeating it.** Kit can check 32 plans together. For a GWAR surname search, set tasks and limits in the [guided `IndexShift` example](SHIFT.md). The next reader can inspect the saved hits. Kit checks the receipts and files before continuing from the first unseen position. Use the same reader ID and private folder. [How to split the work](GUIDE.en.md#a-shift-from-assignment-to-handoff)

> **Ask your agent**
>
> We saved the first 85 entries in the reports index yesterday. What did we find for our family? Check the rest for the same surname and keep the first download.
>
> **Example answer**
>
> I rechecked the first 85 entries locally. **I fetched only 42 new entries, positions 86–127.** I found three possible matches. One needs your help to read. We still need to check the original records.

## What changes in practice

| Your task | What Kit adds |
|---|---|
| Start with years of unsorted files | Inventory the folder, group related materials and preview a transfer into a new workspace. See which texts were skipped and why. Keep originals and a receipt for recovery. |
| Find a fact | Search names, places, dates and events. Follow a GEDCOM citation to a local copy. Keep family testimony, hypotheses and contradictory readings distinct. |
| Find the right parish | Reuse research about a settlement across families. Check its name, district, parish and registry for the event year. See which pages still need a personal search. |
| Repair a broken link | Compare the cited document with the file behind the old checksum, recover a historical extract or reuse the same verified page. Review changes together and keep a rollback point. |
| Avoid repeating a search | Recover search details from old notes with a link to the exact line. Review them before they count. Reuse a verified zero-hit response without marking any page as read. |
| Compare two copies of a parish register | Keep the [book log](MANUAL.md#how-much-of-a-book-have-i-read) when exchanging cases with the skill. See how many entries flag gaps or difficult readings. |
| Avoid asking the archive twice | If you use the [request journal](MANUAL.md#archive-requests), see how many questions still await a reply. Take the journal with your case and keep correspondence out of search results. |
| Work with several readers | Give each reader a private folder. Check [overlapping plans](GUIDE.en.md#coordinated-searches), unfinished pages and missing reports. Reuse an earlier receipt without recording another search. |
| Keep working after a skill update | Kit checks the installed files offline. A version bump or an update to recognized regional guides can leave local work and data exchange available. It also fixes explicit relationship direction on import and keeps the original. |
| Read a difficult scan | Group questions about the same frame. Request missing originals and route existing images to a person. Keep uncertain readings visible. For printed material, reuse OCR and extract searchable PDF text with PDFKit on a Mac. |
| Correct a mistake | Trace affected claims and review decisions. Compare versions, keep the history and restore a verified snapshot into a separate directory. |

**With a GEDCOM**, Kit catalogs supporting documents and can combine multiple trees in a separate draft. Ambiguous people stay separate. **With loose files**, it extracts leads and can build a draft GEDCOM when the records contain enough structure. Check every proposed family link. With several cases, review the selected scope. With an empty folder, point the agent to local materials or a downloaded export.

**One scan, several people.** A page can support a birth date and contradict a later account. The catalog links the file to both claims, related images and readings. Identical bytes under different names cannot add independent support.

**What happens to old work?** Programs and models are skipped. A journal can preserve a real search even when its temporary file has gone. A failed request never counts as a negative result. Confirmed search coverage stays separate. Historical registers retain their original bytes and each interpretation has a receipt.

**After a transfer**, check `transfer_verified`, `local_work_ready` and `optional_review`. Keep the original folder, independent backup and receipt. After a repair, check the saved revision and index. Kit never writes to the original tree.

## Results on real data

**One archive, 89 material records.** In an earlier migration on a private copy, verified attachments rose from 52 to 64. The other 25 entries were references with no local file required. Nine decisions came from earlier human review. All 75 files matched after export and reimport. A second review proposed no duplicate edits.

## What the agent saves and what it costs

**On 50,000 synthetic files, five questions took 6.1 s in one verified search session versus 9.5 s for five scans.** For a separate two-term search, the Kit response used 889 tokens versus 5,071 for whole matching files, about 82% less. Matching lines alone used 717. These figures measure what the agent reads at that step.

**Two shifts, one interrupted search.** The skill already resumes a saved search. In a six-task trial with skill 1.93.0, all three pairs retrieved 174 index entries once, found four leads and excluded two namesakes. Kit also recorded four search receipts, queued a request for the missing original and flagged the outstanding CSV reconciliation. No index hit counted as a page read.

**Cost across both shifts.** Drafting the two scripts took 17 tool calls and 620,025 tokens with the skill alone, versus 24 calls and 1,101,320 tokens with Kit and `IndexShift`, including cached input. Excluding cached input the totals were 74,155 and 62,284. Median script time was 0.96 s and 15.95 s respectively. Each workflow had one pair of agents. [What we counted](examples/research-benchmark.md#two-shifts-on-one-question)

<details>
<summary>Compare search time and response size on 1,000 to 50,000 documents</summary>

We measured RC.6 with the same skill 1.93.0 output on a shared Debian x86-64 VM. We searched for two terms together, then asked five questions in sequence. The first three figures after the file count show response tokens measured with `o200k_base`, including the same 371 tokens from the skill in each total. Times are median milliseconds over two runs including startup and verification. We excluded index creation and checked that the matches agreed.

| Files | Full files | Lines | Kit | Scan | Kit batch | 5 scans | Kit session |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1000 | 4951 | 711 | 877 | 79 | 362 | 325 | 383 |
| 10000 | 5071 | 717 | 889 | 359 | 1391 | 1804 | 1459 |
| 50000 | 5071 | 717 | 889 | 1687 | 6128 | 9499 | 6115 |

<!-- KRK benchmark 0.1.0-rc.6 -->

For five questions, the verified session saved **19% of the scan time on 10,000 files and 36% on 50,000**. It took 18% longer on 1,000 files. Scanning was quicker for two terms together at all three sizes. Kit checks the revision and the matching files. Results vary with hardware, load and archive contents. [Method](GUIDE.en.md) · [Raw measurements](examples/benchmark.json)

</details>

## Before a search

Follow [setup](AGENT-SETUP.md) and check the permitted scope. The [shift protocol](SHIFT-API.md) includes the self-test and project opening. For separate calls run `doctor --self-test` without a workspace, then `project open --json` on your case. Append the commands below to `python3 -IB -X utf8 toolkit.py --profile "$PROFILE"`. Responses are excerpts.

### Interactive search

| Task | Command | Response excerpt |
|---|---|---|
| [Run one authorized shift](SHIFT-API.md) on an indexed cards-v2 case | `shift --jsonl` | `"state":"review_record"` before confirmation. `"state":"reconcile_export"` means CSV reconciliation remains open. |
| Check the skill 1.93.0 request journal | `case audit --json` | `"events":4,"questions":2` in the worked example |
| Check two spellings together | `lookup Ivanov Ivakov --locators` | `"locators_only":true` |
| Let one answer guide the next | `lookup --follow` and send `{"term":"Ivanov"}` | `"scope":"verified memory snapshot"` |
| Ask about a person and their log in one session | `lookup --session`, then `{"person":"P1"}` and `{"person":"P1","logs":true}` on separate lines | `"scope":"verified memory snapshot"` |
| Check related claims from a reviewed case at entry | `investigate --visit --registered --claims C1 C2` | `"close":"review_close"` |
| Review a claim and its search history | `investigate --registered`, stdin `{"claim":"C1"}` | `"repeat_decision":"not_checked"` |
| [Find gaps in several plans](GUIDE.en.md#coordinated-searches) | `research prepare --plans-stdin --json < plans.json` | `"gaps":[[10,10]]` under matching conditions |
| List questions without inventing a claim | `research questions --brief --json` | `"counts":{"linked":0,"pending":1,"stale":0}` |
| Check a historical copy separately | `sync-registers --all --recover-from OLD --into NEW --json` | `"written":false` |
| Find place research, even without a family tree | `project places --discover --json --brief` | `"automatic_claims":false` |
| Include the active case’s authorized attachments in older folders | `project places --discover --documents --registered --json --brief` | `"include_registered":true` |
| [Check several spellings in one saved survey](MANUAL.md#review-a-large-collection-in-one-pass) | `project places --from-report DIR SHA256 --contains Белое --contains Зимное --json` | `"snapshot_only":true` |
| Check a reviewed parish for a birth | `project places --name Белое --year 1895 --event birth --faith orthodox --json` | `"parish_supported":true` in the [worked example](MANUAL.md) |
| Preview a migration with history | `project migrate --batch --json` | `"written":false` |
| See who shares one document | `project migrate --catalog A1 --json` | `"independent_copies":false` |
| Get the next question for a reader | `project migrate --next --json` | `"review":null` when the queue has no actionable question |
| Check one claim’s files | `lookup --claim C1 --registered` | `"primary_verified":1` |
| Open an event citation | `fact CAT HASH I1 BIRT --json` | `"verified_fact":false` |
| Check for earlier work | `store check-search --brief --json < plan.json` | `"gaps":[[21,25]]` |
| Review missing materials | `project relink --recover --brief --json` | `"details_omitted":true` |
| Ask about a register line | `project relink --recover --session --json` then `{"lines":[2]}` | `"links_modified":false` |

`CAT` and `HASH` are the reviewed catalog and its SHA-256. Batch known terms with `--also`, use `search-session` for follow-ups and plain `search` for one lookup. Follow every `next_offset` and expand the original lines. [Commands, scan review and agent coordination](GUIDE.en.md).

### Check a stored revision

Run `store status --live`. Review differences privately with the writer using the [manifest procedure](GUIDE.en.md). Kit reads a verified skill SQLite snapshot through a read-only connection. Reconcile CSV changes before rebuilding that snapshot. Back up scans, photos and the tree separately.

<details>
<summary>More tools for a growing archive</summary>

- Save a scan obtained by your agent through an authorized source with `catalog capture`. Kit runs offline.
- Check assignments with `store dispatch`, route uncertain readings to `scan-review queue` and review stale decisions with `decisions queue`.
- Exchange standard registers with `case export`. Use `materials pack` for selected files and `store backup` for the database.
- Give a trusted local client read-only access to people and claims in one selected case with `mcp --stdio`.

</details>

**RC.6 in local testing** · Reviewed skill versions 1.80.0 through 1.93.0 · Standalone local search · Windows experimental · [Security](SECURITY.md) · [MIT](LICENSE)
