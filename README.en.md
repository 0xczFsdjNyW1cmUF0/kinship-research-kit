# Kinship Research Kit

[Русский](README.md) · [Connect an agent](AGENT-SETUP.md) · [Guide](GUIDE.en.md)

**Search your own archive before spending time and tokens finding the same record again.** We recommend pairing Kit with [ex-ussr-kinship-research](https://github.com/DenisSergeevitch/ex-ussr-kinship-research). The skill guides source selection and evidence review. Kit searches saved files, checks GEDCOM citations and identifies pages that still need attention. You can also search your transcripts without the skill.

**One entry point for new and existing cases.** After checking the environment, run `project open --json --brief`. Kit checks the installed skill and proposes a migration or reconciles existing registers. Before searching again, `research prepare --claim C1 --json` shows local records, counterevidence and prior searches. [Review and close a case](GUIDE.en.md).

> “Find the birth record for I1. Check my archive first. Show me the page if the spelling is uncertain. Assign only the remaining gaps to other agents.”

## Point the agent at a folder. Kit chooses how to start

**With multiple cases**, `start --json --into NEW_DIRECTORY` compares registers and copies, proposes one set and shows the scope for review. After migration, `local-first --with-document --json` looks for a claim with a local SHA-256 match and reports objections, earlier searches and outstanding human readings. A file match alone cannot establish kinship.

**With a GEDCOM**, Kit preserves the tree, builds a catalog and collects separate leads from documents. Follow a person ID back to a source line. A supported SHA-256 note in the tree can recover identical files after a rename.

**With loose files only**, Kit extracts what it can from notes and tables. It builds a review database and, when there is enough information, a GEDCOM draft. Expect gaps. Namesakes stay separate, uncertain dates await review and difficult scans need a human reader.

**With an empty folder**, the agent asks where to find materials. Combine copies from multiple directories, including local cloud exports and downloaded GEDCOM files. Kit never signs into accounts or reinitializes an existing store. With multiple trees, Kit looks for people in common and combines compatible GEDCOM files into a separate draft.

**Two versions of one tree.** When one has dates and the other only names and relationships, Kit compares family members and their roles. If the entire sparse tree maps uniquely, you get a single set of records with dates. Record numbers can differ. For other trees, a second pass checks duplicates by UID. Only unambiguous pairs with the same stable ID, matching name, full birth date and compatible family links can merge in the draft. Kit keeps both citations and a pre-merge copy. Disputed pairs stay separate.

**Two clean starts with the same material.** From 1,348 randomly named files Kit extracted 89 mentions of couples. It found no parent links and held 20 possible dates for review. After adding only that GEDCOM to a fresh copy, the agent traced all 178 individual records to source lines across 30 files. This checks links. A family can appear more than once. [Run and verify both workflows](GUIDE.en.md).

## What Kit adds to the skill

The skill already includes SQLite, registers and evidence review procedures. Kit adds checks at three points.

- **Before opening an archive**, `fact` displays citations and available copies. Linking claims and counterevidence requires a reviewed person mapping. In one `cards-v2` database, agents using consistent source identifiers cannot reserve overlapping numeric ranges concurrently.
- **During a search**, Kit checks for duplicate files by content and keeps doubtful readings open for a human.
- **After a correction**, Kit identifies conclusions affected by the changed source. If another agent updated the card first, your saved draft remains available for reconciliation.

**Record each search once.** Kit exports the result to the skill’s regular `search-log.csv`, including scope and pages reviewed. Kit can attach a checked SQLite snapshot read-only and compare it with the selected case. The skill can still work independently from CSV files. [How to reconcile changes](GUIDE.en.md).

## What Kit saves

**393 tokens instead of 16,822** in command output when locating three gaps across 1,000 pages. We counted response text using `o200k_base`.

On a copy of a real archive with 27,000+ files, ten `catalog find --limit 3` queries against a ready catalog took **1.483 s in one batch** versus 13.724 s separately. Brief mode cut the same batch from 100,134 to 8,629 tokens. The deeper `fact` check also reads originals, including candidates beyond the first page.

| Fictional case | Tokens, skill → with Kit | Time, skill → with Kit |
|---|---:|---:|
| Locate 30 unread pages | 16,822 → 393 | 370 → 459 ms |
| Find one birth citation | 1,410 → 181 | 646 → 708 ms |
| Collect 10 death citations | 11,886 → 1,814 | 502 → 434 ms |
| Find 100 christening citations | 120,523 → 17,924 | 517 → 436 ms |

We compared standard skill 1.80.0 output with brief Kit responses on prepared data. Gap calculation needs confirmed `cards-v2` events. A narrow SQL query or line filter can be faster and smaller. Measurements cover command time and response tokens. Total research costs remain unknown. [Method](examples/research-benchmark.md) · [Two-agent pilot](examples/pilot.md).

<details>
<summary>Search across 1,000, 10,000 and 50,000 files</summary>

The first three measurements are tokens. The rest time one batch and five queries on an Intel Mac. Direct scans read files each time. Kit verifies the snapshot at session startup.

| Files | Full text | Lines | Kit | Files, ms | Kit, ms | 5 scans, ms | Session, ms |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1000 | 4951 | 711 | 972 | 236 | 435 | 1173 | 486 |
| 10000 | 5071 | 717 | 984 | 781 | 1169 | 3754 | 1345 |
| 50000 | 5071 | 717 | 984 | 9259 | 5307 | 22330 | 5771 |

<!-- KRK benchmark 0.1.0-rc.1 -->

At 50,000 files, five questions in one session took 5.77 s versus 22.33 s for five scans. Direct reads were faster for a single batch at 1,000 and 10,000 files. One scan of 50,000 files varied from 8.04 to 10.48 s. These are two runs on one machine. Storage performance can change the outcome.

</details>

## Questions to ask your agent

Here `krk` runs Kit for a verified case. `CAT` and `HASH` stand for the catalog path and its SHA-256. The last column shows excerpts from separate fictional examples.

| Question | Short command | Example response |
|---|---|---|
| Do the registers agree? | `krk sync-registers --json` | `"next_action":"case_audit"` |
| Where is the birth citation? | `krk fact CAT HASH I1 BIRT --json` | `"locator":"Book 1 p25"` |
| Which pages remain? | `krk store check-search --brief --json < plan.json` | `"gaps":[[21,25]]` |
| Is the volume already assigned? | `krk store dispatch PLAN SHA --json` | `"decision":"in_progress"` |
| Where should this branch start? | `krk branch PLAN SHA --json` | `"state":"review_new_copy"` |
| Is this scan saved under another name? | `krk duplicates CAT HASH FILE SHA --json` | `"verified_count":2` |
| Which scans need human eyes? | `krk scan-review queue --json` | `"status":"unclear"` |
| Whose names could be confused? | `krk identity queue CAT HASH --json` | `"ambiguous":true` |
| Which source contradicts the claim? | `krk store claim C1 --brief --json` | `"against":["A3"]` |
| What needs a new review? | `krk decisions queue --json` | `"state":"recheck"` |
| What did the other agent change? | `krk draft inspect FILE SHA --json` | `"conflicting_fields":["summary"]` |

When handwriting or spelling is uncertain the agent must show the original to a human. After `scan-review flag`, Kit blocks a negative result until the issue is resolved. Always verify kinship independently.

<details>
<summary>7 more commands and responses</summary>

| Task | Command | Example response |
|---|---|---|
| Keep a downloaded scan | `krk catalog capture FILE RECEIPT SHA --json` | `"state":"saved"` |
| Check five-register references | `krk case audit --json` | `"references_valid":true` |
| Reuse OCR for print | `krk index ocr frames.tsv 1 1` | `"reused":true` |
| Preview a GEDCOM edit | `krk identity diff CAT HASH I1 P1 BIRT RECEIPT --json` | `"tree_written":false` |
| Check space for a package | `krk materials inspect LIST NEW --json` | `"space_available":true` |
| Inspect a source correction | `krk store impact --since 7 --json` | `"kind":"document"` |
| Connect local MCP | `krk mcp --stdio` | `tools/list → claim, person` |

</details>


## Before a search

Ask your agent to follow [setup](AGENT-SETUP.md) and try the [fictional case](GUIDE.en.md). With a verified profile, define `krk() { python3 -IB -X utf8 toolkit.py --profile "$PROFILE" "$@"; }` in a POSIX shell in the Kit directory. Follow the [planning and human review procedure](GUIDE.en.md) before assignment. Claim review requires one imported case with all five registers. Use `onboard --json` for the first inventory and `case readiness --discover --json` for a legacy store.

### Interactive search

Batch known variants with `krk store search Ivanov --also Ivakov`. Use `krk store search-session` for follow-up questions and `krk store search Ivanov` for a single query.

### Check a stored revision

Run `krk store status --live`. Review differences privately with the writer using [the manifest procedure](GUIDE.en.md). Kit runs offline and leaves your tree untouched. Windows is experimental. [Security](SECURITY.md) · [MIT](LICENSE)
