# Kinship Research Kit

[Русский](README.ru.md) · [Connect an agent](AGENT-SETUP.md) · [Guide](GUIDE.en.md)

**[Use Kit without a skill or an AI agent](MANUAL.md)** · From your first note to a tested restore.

**Find the record you already have before your agent spends another hour looking for it.**

Use Kit with [ex-ussr-kinship-research](https://github.com/DenisSergeevitch/ex-ussr-kinship-research). The skill guides the investigation and already provides CSV registers, SQLite views and evidence checks. Kit connects them to your local files, GEDCOM citations and search history. Your agent can bring back the relevant page, flag a doubtful reading and leave previously reviewed pages out of the next assignment.

**Start with what you already have.** On an open case, `project migrate --session --json --brief` checks the database, matches files to records and shows which questions still need a person. Preview a batch before changing a single row. [Repair an existing case](MANUAL.md#repair-an-existing-case).

**Spend tokens on the next question.** Send `{"claim":"C1"}` to `investigate --registered` for supporting and conflicting evidence. For related claims use `investigate --visit --registered --ids-only --rollup --claims C1 C2` on a reviewed case. One visit checks up to 100 claims, groups their search history and previews the handoff. Expand the relevant pages only. [Worked example](AGENT-SETUP.md) · [Measurements and limits](#results-on-real-data)

**Check a list before splitting the work.** `research prepare --plans-stdin --json` reads up to 32 [search plans](GUIDE.en.md#coordinated-searches). One compact reply per ID shows remaining pages, contributing event IDs and access holds. Only confirmed intervals under matching conditions count.

> **Ask your agent**
>
> The skill suggests checking pages 1–20 of the birth register. Have we already searched them for this person?
>
> **Example answer**
>
> I found two confirmed searches for this person in the same edition, with the same spelling variants. They cover pages 1–9 and 11–20. **Only page 10 remains.** One other reader has the same task, so we can coordinate before opening the volume again.

## What changes in practice

| Your task | What Kit adds |
|---|---|
| Start with years of unsorted files | Inventory the folder, group related materials and preview a transfer into a new workspace. See which texts were skipped and why. Keep originals and a receipt for recovery. |
| Find a fact | Search names, places, dates and events. Follow a GEDCOM citation to a local copy. Keep family testimony, hypotheses and contradictory readings distinct. |
| Find the right parish | Reuse research about a settlement across families. Check its name, district, parish and registry for the event year. See which pages still need a personal search. |
| Repair a broken link | Compare the cited document with the file behind the old checksum, recover a historical extract or reuse the same verified page. Review changes together and keep a rollback point. |
| Avoid repeating a search | Keep the old log. Use confirmed events to identify reviewed pages and gaps. Save questions about a person, place or fonds even before you know which claim they concern. |
| Avoid asking the archive twice | If you use the [request journal](MANUAL.md#archive-requests), see how many questions still await a reply. Take the journal with your case and keep correspondence out of search results. |
| Work with several readers | [Check up to 32 plans together](GUIDE.en.md#coordinated-searches), catch overlapping assignments and give each reader a separate packet. One writer checks the receipts and records a batch for export to the skill. |
| Keep working after a skill update | Kit checks the installed files offline. A version bump or an update to recognized regional guides can leave local work and data exchange available. It also fixes explicit relationship direction on import and keeps the original. |
| Read a difficult scan | See one image at a time. Save the exact wording and uncertainty. A rejected image stays out of the queue until there is new evidence. Cached print OCR remains a lead. On a Mac, Kit prepares PDFKit automatically for PDFs with searchable text. |
| Correct a mistake | Trace affected claims and review decisions. Compare versions, keep the history and restore a verified snapshot into a separate directory. |

**With a GEDCOM**, Kit catalogs supporting documents and can combine multiple trees in a separate draft. Ambiguous people stay separate. **With loose files**, it extracts leads and can build a draft GEDCOM when the records contain enough structure. Check every proposed family link. With several cases, review the selected scope. With an empty folder, point the agent to local materials or a downloaded export.

**One scan, several people.** A page can support a birth date and contradict a later account. The catalog links the file to both claims, related images and readings. Identical bytes under different names cannot add independent support.

**What happens to old work?** Programs and models are skipped. A journal can preserve a real search even when its temporary file has gone. A failed request never counts as a negative result. Confirmed search coverage stays separate. Historical registers retain their original bytes and each interpretation has a receipt.

**After a transfer**, check `transfer_verified`, `local_work_ready` and `optional_review`. Keep the original folder, independent backup and receipt. After a repair, check the saved revision and index. Kit never writes to the original tree.

## Results on real data

**One archive, 89 material records.** On an isolated copy with skill 1.84.0, a reviewed migration brought verified attachments from 52 to 64. The other 25 records were references without a mandatory local file. Nine decisions came from earlier human review. All 75 exported files matched after reimport. A second review proposed no duplicate edits. Kinship still requires evidence review.

## What goes into the agent’s context

**24 fictional search plans, one short reply.** In a trial with skill 1.84.0, Kit returned the remaining intervals and event IDs in **826 tokens**. The skill’s coverage report used **6,075 tokens** and required a separate calculation. Both workflows found 9 repeats, 3 holds and 12 open searches. For this small log the skill plus that calculation was faster, 0.30 s versus 1.14 s.

**What the whole task cost.** In one blind trial both agents got all 24 answers right. The skill alone took 30 s and 115,196 total tokens. With Kit it took 55 s and 267,399 tokens, including setup checks and a second pass over the log. A shorter reply only helps if the agent can use it without rereading everything. [Method and limits](examples/research-benchmark.md#checking-24-search-plans)

<details>
<summary>Reproduce the file search comparison on 1,000 to 50,000 documents</summary>

We tested a local build based on Kit RC.5 with skill 1.91.0 on a shared Debian x86-64 VM. We ran two known terms in a single pass and five questions in sequence. The first three columns after the file count show response tokens including the same skill output. Times are median milliseconds over two runs, including startup and Kit verification. Each method returned the same matches. Index creation is excluded.

| Files | Full files | Lines | Kit | Scan | Kit batch | 5 scans | Kit session |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1000 | 4951 | 711 | 877 | 63 | 292 | 383 | 438 |
| 10000 | 5071 | 717 | 889 | 397 | 1597 | 2100 | 1580 |
| 50000 | 5071 | 717 | 889 | 1903 | 5655 | 9141 | 6567 |

<!-- KRK benchmark 0.1.0-rc.5 -->

For five follow-up questions across 50,000 files, a verified Kit session took **6.57 s versus 9.14 s** for direct scans, saving 28.2% of the time. At 10,000 files it saved 24.8%. Direct scans won at 1,000 files and for two terms known in advance at every size. Kit used **about 82% fewer response tokens** than sending whole matching files. Returning only matching lines cost even fewer tokens. Kit also reports the revision and checks whether each matching file has changed. Results depend on the machine, load and archive. [Method](GUIDE.en.md) · [Raw measurements](examples/benchmark.json)

</details>

## Before a search

Ask your agent to follow [setup](AGENT-SETUP.md), run `project open --json` and review the local scope. Append the commands below to `python3 -IB -X utf8 toolkit.py --profile "$PROFILE"`. The last column shows illustrative response fields.

### Interactive search

| Task | Command | Response excerpt |
|---|---|---|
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

**RC.5 in local testing** · Register formats for skill versions 1.80.0 through 1.91.0 · Standalone local search · Windows experimental · [Security](SECURITY.md) · [MIT](LICENSE)
