# Kinship Research Kit

[Русский](README.ru.md) · [Connect an agent](AGENT-SETUP.md) · [One research shift](SHIFT.md) · [Guide](GUIDE.en.md)

**[Use Kit without a skill or an AI agent](MANUAL.md)** · From your first note to a tested restore.

**Find the record you already have before your agent spends another hour looking for it.**

Use Kit with [ex-ussr-kinship-research](https://github.com/DenisSergeevitch/ex-ussr-kinship-research). The skill guides the investigation and already provides CSV registers, SQLite views and evidence checks. Kit connects them to your local files, GEDCOM citations and search history. Your agent can bring back the relevant page, flag a doubtful reading and leave previously reviewed pages out of the next assignment.

**Start with what you already have.** On an open case, `project migrate --session --json --brief` checks the database, matches files to records and shows which questions still need a person. Preview a batch before changing a single row. [Repair an existing case](MANUAL.md#repair-an-existing-case).

**Spend tokens on the next question.** Send `{"claim":"C1"}` to `investigate --registered` for supporting and conflicting evidence. For related claims use `investigate --visit --registered --ids-only --rollup --claims C1 C2` on a reviewed case. One visit checks up to 100 claims, groups their search history and previews the handoff. Expand the relevant pages only. [Worked example](AGENT-SETUP.md) · [Measurements and limits](#results-on-real-data)

**Hand off a search without repeating it.** Kit can check 32 plans together. During an authorized [research shift](SHIFT.md), one process checks the case, prepares searches, saves reviewed results and verifies the handoff. An authorized successor can resume a saved GWAR search with the same reader ID, private folder and verified receipts. [How to split the work](GUIDE.en.md#a-shift-from-assignment-to-handoff)

> **Ask your agent**
>
> We saved 15 of the 35 hits yesterday. Can you check the next 15 and keep the first download?
>
> **Example answer**
>
> I verified the query and edition, preserved the original file and continued on a copy. **Entries 16–30 are saved.** Five remain, starting at 31. The index points to records we still need to read.

## What changes in practice

| Your task | What Kit adds |
|---|---|
| Start with years of unsorted files | Inventory the folder, group related materials and preview a transfer into a new workspace. See which texts were skipped and why. Keep originals and a receipt for recovery. |
| Find a fact | Search names, places, dates and events. Follow a GEDCOM citation to a local copy. Keep family testimony, hypotheses and contradictory readings distinct. |
| Find the right parish | Reuse research about a settlement across families. Check its name, district, parish and registry for the event year. See which pages still need a personal search. |
| Repair a broken link | Compare the cited document with the file behind the old checksum, recover a historical extract or reuse the same verified page. Review changes together and keep a rollback point. |
| Avoid repeating a search | Recover search details from old notes with a link to the exact line. Review them before they count. Keep gaps, blocked attempts and index hits distinct from pages read in full. |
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

**On 50,000 synthetic files, five questions took 6.72 s in one verified search session versus 9.36 s for five scans.** For a separate two-term search, the Kit response used 889 tokens versus 5,071 for whole matching files, about 82% less. Matching lines alone used 717. These figures measure what the agent reads at that step.

**Two shifts, one interrupted search.** The skill already resumes a saved search. In a six-task trial with skill 1.91.0, both workflows retrieved 174 index entries once, found all four leads and kept two namesakes out. Kit also recorded four search receipts, queued a request for the missing original and flagged the outstanding CSV reconciliation. No index hit counted as a page read.

**What the checks cost.** Across both shifts the scripts launched 8 processes with the skill alone (median 1.49 s) and 9 with Kit (29.38 s). Two Kit processes handled 20 messages. To prepare the scripts, the agents made 25 and 52 tool calls respectively and used 1.43 million and 4.02 million tokens including cached input. [What we counted](examples/research-benchmark.md#two-shifts-on-one-question)

<details>
<summary>Compare search time and response size on 1,000 to 50,000 documents</summary>

We measured RC.6 with the same skill 1.91.0 output on a shared Debian x86-64 VM. We searched for two terms together, then asked five questions in sequence. The first three figures after the file count show response tokens measured with `o200k_base`, including the same 371 tokens from the skill in each total. Times are median milliseconds over two runs including startup and verification. We excluded index creation and checked that the matches agreed.

| Files | Full files | Lines | Kit | Scan | Kit batch | 5 scans | Kit session |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1000 | 4951 | 711 | 877 | 93 | 402 | 412 | 506 |
| 10000 | 5071 | 717 | 889 | 379 | 1242 | 1853 | 1640 |
| 50000 | 5071 | 717 | 889 | 2333 | 5836 | 9362 | 6722 |

<!-- KRK benchmark 0.1.0-rc.6 -->

For five follow-ups, the verified session saved **11% on 10,000 files and 28% on 50,000**. Scanning was quicker on 1,000 files and for two terms together at all three sizes. Kit checks the revision and the matching files. Results vary with hardware, load and archive contents. [Method](GUIDE.en.md) · [Raw measurements](examples/benchmark.json)

</details>

## Before a search

Follow [setup](AGENT-SETUP.md) and check the permitted scope. The [shift protocol](SHIFT.md) includes the self-test and project opening. For separate calls run `doctor --self-test` without a workspace, then `project open --json` on your case. Append the commands below to `python3 -IB -X utf8 toolkit.py --profile "$PROFILE"`. Responses are excerpts.

### Interactive search

| Task | Command | Response excerpt |
|---|---|---|
| [Run one authorized shift](SHIFT.md) on an indexed cards-v2 case | `shift --jsonl` | `"state":"review_record"` before confirmation. `"state":"reconcile_export"` means CSV reconciliation remains open. |
| Check the skill 1.91.0 request journal | `case audit --json` | `"events":4,"questions":2` in the worked example |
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

**RC.6 in local testing** · Skill register formats 1.80.0 through 1.91.0 · Standalone local search · Windows experimental · [Security](SECURITY.md) · [MIT](LICENSE)
