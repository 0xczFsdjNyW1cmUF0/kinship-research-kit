# Kinship Research Kit

[Русский](README.ru.md) · [Connect an agent](AGENT-SETUP.md) · [Guide](GUIDE.en.md)

**[Use Kit without a skill or an AI agent](MANUAL.md)** · From your first note to a tested restore.

**Find the record you already have before your agent spends another hour looking for it.**

Use Kit with [ex-ussr-kinship-research](https://github.com/DenisSergeevitch/ex-ussr-kinship-research). The skill guides the investigation and already provides CSV registers, SQLite views and evidence checks. Kit connects them to your local files, GEDCOM citations and search history. Your agent can bring back the relevant page, flag a doubtful reading and leave previously reviewed pages out of the next assignment.

**One question before another archive visit.** Send `{"claim":"C1"}` to `investigate --registered` in a prepared case. See who is involved, what supports or contradicts the claim, which searches mention them and which scans need human eyes. Add `check_search` to check a proposed repeat. [Worked example](AGENT-SETUP.md) · `investigate --schema`

**Five claims, one check of the case.** In an open case, `investigate --registered --claims C1 C2` groups shared sources and search IDs by person. Add up to 100 IDs in total. For a previously reviewed case, `--visit` also runs the self-test, opens the case and previews closing it. No handoff is committed. Add `--ids-only` on every page for short IDs and fixed states. Verify `ids_only=true` and keep the result private. [When to use it](AGENT-SETUP.md).

Two ways to save time and context on 100 known IDs, with the same 947 matches.

- **72% fewer response tokens** when the agent requests line locations without excerpts. It can read the original lines on demand.
- **7.2× faster and 55% fewer tokens** when it sends those location requests in four batches of 25 instead of one ID at a time.

[See the measurements and trade-offs](#results-on-real-data).

> **Ask your agent**
>
> What supports the date in this tree? Check my files and earlier searches first. Show me the source and page. Tell me what still needs checking.
>
> **Example answer**
>
> The tree cites book 1, page 25. I found two identical copies of the scan. They count as one source. The date is legible, but one letter in the surname is unclear. Please check the line on the scan before we rule this person out.

## What changes in practice

| Your task | What Kit adds |
|---|---|
| Start with years of unsorted files | Inventory the folder, group related materials and preview a transfer into a new workspace. See which texts were skipped and why. Keep originals and a receipt for recovery. |
| Find a fact | Search names, places, dates and events. Follow a GEDCOM citation to a local copy. Keep family testimony, hypotheses and contradictory readings distinct. |
| Find the right parish | Reuse research about a settlement across families. Check its name, district, parish and registry for the event year. See which pages still need a personal search. |
| Repair a broken link | Compare archive and frame numbers, verify multi-file references and recover a scan from an earlier case copy using its original SHA-256. [Preview or undo a repair](MANUAL.md#restore-a-missing-document-path). |
| Avoid repeating a search | Bring in the old log once. See reviewed ranges and gaps from confirmed search events, reserve work across agents and return a linked attempt to the skill’s follow-up list. |
| Keep working after a skill update | Kit checks the installed files offline. A version bump or an update to recognized regional guides can leave local work and data exchange available. It also fixes explicit relationship direction on import and keeps the original. |
| Review difficult scans | Reuse local print OCR. On macOS, find possible crops and resized copies across the case. Reuse a verified analysis across visits. A flagged reading needs human review before a negative result. |
| Correct a mistake | Trace affected claims and review decisions. Compare versions, keep the history and restore a verified snapshot into a separate directory. |

**With a GEDCOM**, Kit catalogs supporting documents and can combine multiple trees in a separate draft. Ambiguous people stay separate. **With loose files**, it extracts leads and can build a draft GEDCOM when the records contain enough structure. Check every proposed family link. With several cases, review the selected scope. With an empty folder, point the agent to local materials or a downloaded export.

**Find a citation when its path is stale.** Kit checks pinned copies and multi-file sources first. It groups identical files by SHA-256, flags conflicting hashes and suggests related records by person, archive reference and frame. A lead points back to the file, page or line for verification.

**Old exports and notes.** On first use, Kit skips software and models, screens logs and JSON for research leads and checks backup contents for duplicates. It can repair unambiguous child–family backlinks in a separate copy. Earlier exports stay in history. Kit keeps them out of the selected tree and does not ask you to reconsider old hypotheses.

**Recovery in a blind trial.** A transcript can sit beside an incomplete search log. Compare all authorized folders together to find the best match. On a private copy, an agent recovered six more file links, raising the verified count from 52 to 58 of 89. All six stayed research leads. For a scan from an earlier copy of the same case, Kit checks the saved digest and source references. If the hash and filename point to different images, Kit preserves both and stops the repair.

**One village, several families.** Kit located all 474 event-place mentions in the selected GEDCOM, with 164 distinct spellings. Use [a place card](MANUAL.md#historical-geography) to record changes in name, district or parish once, with dates and source pages. A page checked for one family stays open for the others.

**Ready for local work?** After migration, check `transfer_verified` and `local_work_ready`. You can work on the verified subset while `optional_review` lists outstanding items. Keep both folders and the original receipt until review is complete. A successful import refreshes an existing index. If that step fails after the write, keep the reported revision and check the index before continuing.

**Recover legacy registers.** On a project copy, Kit separated 24 groups and preserved all 92 CSV files byte for byte. It compared eight incomplete snapshots with their local cases and extracted 84 entries from four legacy logs, setting aside seven lines for review. One converted case passed import, audit and export. The other three groups contained only a log.

## Results on real data

**Five separate Kit queries took 59.49 s. One grouped review took 12.31 s** and returned 732 response tokens instead of 3,563. Medians of three runs on an open case. The compact report omits detailed histories.

**30 linked claims in a blind review.** The skill alone took 232 s and 413,682 total tokens. With Kit the agent took 162 s and 262,706 tokens on a current index, or 176 s and 367,653 tokens with a refresh pending. All three identified 23 forward-only and three reverse-only pairs. Use `--ids-only --rollup` for the combined counts. One run per setup. [Scope and limitations](examples/research-benchmark.md).

**Budget for the first visit.** In an earlier blind trial with skill 1.80.0, an agent using Kit took 14 min 31 s and 62,833 tokens excluding cached input. The agent using the skill alone took 4 min 07 s and 38,227 tokens. The Kit run also migrated and checked the case. The savings below apply to specific lookups once the case is ready.

**Four checks in one call.** On a migrated case, `lookup --session --visit --registered` checked a person’s log, a GEDCOM citation and ten claims, then rechecked the files by ID. Across three pairs of fresh agents using skill 1.81.0, total tool calls fell from 33 to 22 and time from 295.8 to 211.1 seconds. **39.3% fewer total tokens** (942,838 → 572,103), or **10.6% fewer** excluding cached input. All seven answer checks matched. Agents knew the required tools and used the same Python 3.13 path. Reference answers were hidden. These results exclude migration and indexing. [Trial details and failed pilot](examples/research-benchmark.md).

**When agents chose their own commands**, three more complex audits took 195.8 seconds and 678,412 tokens with the skill alone, versus 235.4 seconds and 691,969 tokens with Kit available. All structured answers matched. Two of three agents used the Kit CLI. [Method and limits](examples/research-benchmark.md).

We compared skill 1.81.0 on its own with the same questions using Kit on a private copy. These are **response tokens** and elapsed command times on one Intel Mac. They exclude model reasoning, setup and indexing.

| Question | Skill alone | With Kit | What matched |
|---|---:|---:|---|
| Where is the citation for one GEDCOM event? | 12,286 tokens · 0.44 s | 375 tokens · 5.24 s | Same source title and page reference |
| Which searches mention this person? | 12,357 tokens · 0.33 s | 1,452 tokens · 3.30 s | Same seven search IDs |

The skill returned more context, including other events and 41 unassigned log entries. Filtering its responses locally brought them down to 570 and 1,592 tokens respectively. Kit spent more time checking the store, references and review status. Keep the full report for broader questions.

**A session for mixed questions.** On a migrated case, two separate commands for a GEDCOM citation and a person took 10.30 s. One `lookup --session` took 5.43 s for the same answers (1,853 response tokens including the header, up from 1,827). Asking for just the person’s CSV log alongside the citation took **902 tokens** and kept all seven log entries. Other person details were omitted.

**Search across 100 IDs.** Ten batches in one verified session returned the same 947 locations in 59,996 tokens with excerpts or **16,643** with locations only. Both took about 8 seconds, including startup. A direct scan of 2,287 files took 0.60 s and returned 936 file locations in 18,999 tokens. Kit also found 11 card matches and reported versions and freshness.

**When the IDs are known in advance**, four groups of 25 took 5.75 s and 13,527 tokens. Sending each ID separately took 41.62 s and 30,314 tokens. Both used location-only replies in one session and returned all 947 matches.

**Review the 31 remaining links.** After six repairs, the full Kit response used 15,822 tokens and the summary used 583. All row decisions matched. Seven items still required human reading. Check the details before writing. These counts cover Kit responses only. [Method, limits and SQL comparison](examples/research-benchmark.md).

<details>
<summary>Reproduce the file search comparison on 1,000 to 50,000 documents</summary>

On an Intel Mac, we measured two known terms in one pass and five successive questions. The first three numbers after file count are response tokens including the same skill output. Times are median milliseconds over two runs, including startup and Kit verification. Each method returned the same matches. Index creation is excluded.

| Files | Full files | Lines | Kit | Scan | Kit batch | 5 scans | Kit session |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1000 | 4951 | 711 | 877 | 239 | 483 | 1208 | 531 |
| 10000 | 5071 | 717 | 889 | 785 | 1153 | 3880 | 1462 |
| 50000 | 5071 | 717 | 889 | 7079 | 4654 | 17030 | 5091 |

<!-- KRK benchmark 0.1.0-rc.3 -->

One verified session answered five successive questions **2.3–3.3× faster** than five scans. For two known terms, scanning won at 1,000 and 10,000 files. At 50,000, the Kit batch took 4.65 s. The two file scans took 6.01 and 8.15 s. This small, variable sample cannot predict which will win a single search on your disk. Kit used about **82% fewer response tokens** than sending whole matching files. A line filter returned fewer tokens still. Kit also reports the revision and checks whether each matching file has changed. [Method](GUIDE.en.md) · [Raw measurements](examples/benchmark.json)

</details>

## Before a search

Ask your agent to follow [setup](AGENT-SETUP.md), run `project open --json` and review the local scope. Append the commands below to `python3 -IB -X utf8 toolkit.py --profile "$PROFILE"`. The last column shows illustrative response fields.

### Interactive search

| Task | Command | Response excerpt |
|---|---|---|
| Check two spellings together | `lookup Ivanov Ivakov --locators` | `"locators_only":true` |
| Let one answer guide the next | `lookup --follow` and send `{"term":"Ivanov"}` | `"scope":"verified memory snapshot"` |
| Ask about a person and their log in one session | `lookup --session`, then `{"person":"P1"}` and `{"person":"P1","logs":true}` on separate lines | `"scope":"verified memory snapshot"` |
| Check related claims from a reviewed case at entry | `investigate --visit --registered --claims C1 C2` | `"close":"review_close"` |
| Review a claim and its search history | `investigate --registered`, stdin `{"claim":"C1"}` | `"repeat_decision":"not_checked"` |
| Check a historical copy separately | `sync-registers --all --recover-from OLD --into NEW --json` | `"written":false` |
| Find place research, even without a family tree | `project places --discover --json --brief` | `"automatic_claims":false` |
| Include the active case’s authorized attachments in older folders | `project places --discover --documents --registered --json --brief` | `"include_registered":true` |
| [Check several spellings in one saved survey](MANUAL.md#review-a-large-collection-in-one-pass) | `project places --from-report DIR SHA256 --contains Белое --contains Зимное --json` | `"snapshot_only":true` |
| Check a reviewed parish for a birth | `project places --name Белое --year 1895 --event birth --faith orthodox --json` | `"parish_supported":true` in the [worked example](MANUAL.md) |
| Preview local matches for unbound records | `project reconcile --brief --json` | `"written":false` |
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

**Local RC.3 candidate** · Checked against skill releases 1.80.0 through 1.84.0 · Standalone local search · Windows experimental · [Security](SECURITY.md) · [MIT](LICENSE)
