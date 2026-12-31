# Measuring local research retrieval

Command measurements count response tokens. Blind trials with session counters also report total agent tokens. Neither measures billed cost, downloads avoided or time to prove a relationship. Keep private files, paths, names, IDs, hashes of evidence and raw results out of reports.

## Two shifts on one question

Six agents worked in three independent pairs on one synthetic case with ex-ussr-kinship-research 1.91.0. Each pair received the same two assignments, five registers and a note. Each second agent saw its own predecessor’s handoff, without access to their code or conversation. The agents chose the commands. The assignments gave no Kit commands or expected matches. General project instructions mentioned Kit, and a public example included similar index sizes. This limits what the trial says about first-time discovery.

1. Retrieve the first 40 entries of a report index. Extend to 85 and stop. Separate namesakes, flag a difficult reading and preserve the original downloads.
2. Answer the repeated question from local evidence. Complete the remaining 42 entries and review 47 entries in a hospital index. Return reasons, file references, record IDs, archival references and frames.

We used the skill’s collector with a deterministic offline transport. Every pair answered all six tasks, saved 174 distinct entries in four index-page requests with no repeated positions, found all four leads and excluded both namesakes. The unclear entry remained for human reading. Source files and earlier downloads were unchanged. Both Kit workflows also recorded four distinct search events with current receipts, queued a request for the missing original and left four events pending CSV reconciliation. No scan range was marked as read. A completed index search leaves the underlying documents to be checked.

We also replayed the same scripts against a second response that the agents had not seen. The index sizes changed to 153 and 62, and all target, ambiguous and namesake record IDs and frame numbers changed. Each workflow returned 215 distinct entries, four correct references, two exclusions and one human reading request. This check is outside the timing table.

### Time to run the workflows

Each agent wrote one script. The shift pair used `4e9c93a` to draft theirs. After correcting delivery to the coordinator folder, we replayed the same scripts unchanged. We timed each pair’s scripts six times in rotating order on one shared Debian x86-64 VM with Python 3.13.5 and SQLite 3.46.1. Every replay used a fresh case. Times include both scripts, command startup, checks and output. Initial setup, import, independent scoring, agent drafting and the scheduler queue are outside this timer. We measured the separate commands at `f38698d` and the [shift protocol](../SHIFT.md) at `56515f9`.

| Workflow | Median s | Range s | Direct commands | Kit starts | Protocol messages | Operations |
|---|---:|---:|---:|---:|---:|---:|
| Skill alone | 1.72 | 1.41–1.92 | 8 | 0 | 0 | 8 |
| Skill + Kit, separate commands | 53.05 | 52.68–53.88 | 76 | 68 | 0 | 76 |
| Skill + Kit, shift protocol | 30.32 | 27.33–30.73 | 9 | 2 | 20 | 27 |

Direct commands count processes launched by the scripts, including all four offline collector calls. They exclude nested subprocesses. For operations, each protocol message replaces the count of its enclosing process start. This counts explicit preparations, previews and confirmations even when they share one process. Opening a shift runs the self-test and live checks. A write still needs its reviewed digest and a fresh check. An outstanding CSV reconciliation keeps the shift open.

### Agent work to prepare the workflows

Each row sums two agents, once, including all corrections. The six timed replays reused the scripts. The final shift pair completed the main case without a correction turn. Tool calls count the agents’ own actions while preparing the scripts, separately from commands inside those scripts. Active time sums agent turns and excludes time waiting for the test operator. Input includes cached tokens. Output includes reasoning where reported. The last column subtracts cached input. The counts exclude the test operator and the reviewer. Billing and production workload were outside this test.

| Workflow | Agent tool calls | Active s | Input | Cached input | Output | Total | Total less cached input |
|---|---:|---:|---:|---:|---:|---:|---:|
| Skill alone | 25 | 450.312 | 1,412,425 | 1,311,095 | 18,610 | 1,431,035 | 119,940 |
| Skill + Kit, separate commands | 63 | 841.035 | 5,715,108 | 5,476,615 | 32,464 | 5,747,572 | 270,957 |
| Skill + Kit, shift protocol | 52 | 693.174 | 3,988,161 | 3,819,309 | 28,041 | 4,016,202 | 196,893 |

For these two Kit pairs, the shift scripts made 88.2% fewer direct command calls and took 42.8% less time. During preparation the shift pair used 17.5% fewer tool calls and 30.1% fewer total tokens (27.3% excluding cached input). The skill alone had the shortest runtime and the lowest overall token use. One pair per workflow cannot establish typical savings across agents or cases.

In a separate pilot, both agents assumed a hit’s row type must match the requested collection. With their two corrections, the pilot used 4,754,258 tokens. We clarified the distinction between the requested collection and the row type, then used a fresh pair for the shift column. Individual choices and cache reuse affect these results. The [separate retrieval benchmark](benchmark.json) measures response size for a single step.

## Checking 24 search plans

We gave two fresh agents the same 24 fictional plans and identical copies of five CSV registers. The 26-row search log included 25 structured events exported from Kit and one older entry without a subject. Both sides had the same SQLite projection built by the skill, version 1.84.0. The Kit side also had a current index and a checked store. This tests reuse of existing structured research. A directory of unreviewed notes will not give these results.

Each plan asked about pages 1–20. We changed the person, filters, spelling variants, inventory or edition in some earlier searches. We also included missing pages, adjoining ranges, overlaps, partial work, unreadable pages and access blocks. Only complete verified intervals with matching scope earned credit. We scored each result against the expected decision, uncovered pages and IDs of the events contributing coverage or blocking work.

| Workflow | Elapsed | Response tokens | Repeats / holds / open | Pages incorrectly closed |
|---|---:|---:|---:|---:|
| Skill coverage report plus local interval calculation | 0.30 s | 6,075 | 9 / 3 / 12 | 0 |
| Kit `research prepare --plans-stdin --json` | 1.14 s | 826 | 9 / 3 / 12 | 0 |

These are median times over six runs in rotating order on an Intel Mac. Timing included startup, reading the results and computing gaps. We ran `coverage_view.py` with a shared surname and used a separate Python calculation to compare the matching rows against the plans. The skill itself supplies the rows. Kit verified its store and returned the decisions directly. The token counts use `o200k_base` on the original JSON replies. They exclude the input plans, initial setup and agent reasoning. No network lookups took place. [Try a worked plan](../GUIDE.en.md#coordinated-searches).

For the blind comparison we specified the output format and scoring rules and let each agent choose its commands. Both matched all 24 answers, including event IDs. Agents started with fresh contexts on the same model and reasoning setting. One pair on this build cannot predict results for other archives.

| Agent workflow | Seconds | Tool calls | Total tokens | Cached input | Total less cached input |
|---|---:|---:|---:|---:|---:|
| Skill alone | 30.07 | 3 | 115,196 | 106,104 | 9,092 |
| Skill with Kit | 55.20 | 8 | 267,399 | 256,980 | 10,419 |

The second agent switched to a supported Python after the first self-test, found the list command and checked the raw log for the reasons earlier events had been excluded. The summary gives the IDs that contributed coverage or a hold. It omits the reasons for excluding other events. The compact response saved context at that step. This run saw higher total usage across the whole task. Before relying on the summary, check the revision, holds and missing scope. Open the relevant source rows when reviewing a decision.

## Private archive measurements for RC.2

The public numbers are aggregates from an isolated copy on Intel macOS with CPython 3.13 and the reviewed [skill 1.81.0](https://github.com/DenisSergeevitch/ex-ussr-kinship-research/tree/986e8b2a90cc28f6620049997930680280cab94c). The corpus is private. Another archive will give different results. Both sides used the same inputs for each question. We used the original working layout for file search and a fresh migration of the same project for first-visit questions.

Time commands with a monotonic clock through process exit, including interpreter startup, verification and capture. Use an existing index or catalog. Exclude preparation, migration, index builds and tokenization. Count complete UTF-8 stdout including line endings with offline `tiktoken==0.14.0`, `o200k_base`, `encode_ordinary`. For the two filtered controls below, count only the compact JSON array. Use the median of three runs for each timed search. Single migration and recovery observations are labelled separately.

### Same source title and page

1. Select one event in a local GEDCOM with a source title and page citation. Record the event line and check the same tree digest in both workflows.
2. Run the skill's `gedcom_sources.py TREE --review --person @XREF@`. The 12,286-token response covers the person and related context. Restrict its findings to paths passing through the selected event line. Serialize those six findings with `ensure_ascii=False` and compact separators. This takes 570 tokens.
3. Run `fact CAT HASH XREF EVENT --json` on a verified catalog. Compare both the title and page field with the skill findings. The 375-token response included a citation, a missing identity mapping and no verified event copy. The result does not prove the event. The 119-token `lookup --catalog CAT HASH --event XREF EVENT` summary alone omits the citation and was excluded from the comparison.

### Same previous searches

Use `coverage_view.py LOG --person ID` and `store person ID --brief --json`. Compare every selected search ID with the Kit log IDs. Both returned the same seven IDs. The skill included 41 unassigned entries outside this selection. The complete response cost 12,357 tokens. The selected rows alone cost 1,592. The Kit response took 1,452 and also reported claims and gaps. These rows did not establish confirmed page coverage. Check the broader log when the identity is uncertain.

### Agent visits

Three pairs of fresh Astra Medium agents on an Intel Mac worked offline on separate verified copies of the same migrated case. Each agent read the same skill 1.81.0 and received the same questions and instruction to minimize tool calls. The assigned workflow was visible. The answer key was hidden. The order was skill first, Kit first, skill first. Both groups used the same absolute Python 3.13 interpreter. Setup, migration and indexing happened before timing.

The skill group used coverage_view.py, gedcom_sources.py and local file checks. The Kit group used one visit with a pinned catalog and a JSON question. The tasks checked linked log rows, unassigned count, coverage limits, source title, page, support and opposition with primary file hashes for ten claims, and a repeat file check. All agents passed these seven checks. Primary byte matches can coexist with unresolved composite references.

| Pair | Tool calls | Elapsed seconds | Total agent tokens |
|---|---:|---:|---:|
| 1 | 9 → 6 | 90.9 → 58.5 | 267,932 → 151,613 |
| 2 | 12 → 10 | 106.0 → 81.8 | 356,555 → 258,092 |
| 3 | 12 → 6 | 98.9 → 70.8 | 318,351 → 162,398 |

Each column shows skill alone → skill plus Kit. Counts include agent tool calls throughout each turn. Total tokens include cached input and output including reasoning. Excluding cached input gives 88,116 → 78,812 tokens. Cached input accounts for 97.5% of the difference in total tokens. No cost estimate follows from these counts.

In a separate pilot, the agents' default interpreter selected Python 3.9 for Kit, which failed during verification. Agents completed the tasks with custom scripts. Total tokens rose from 917,205 to 952,502. Kit now reports an unsupported runtime before opening the workspace. Reuse the absolute interpreter path verified by doctor. These measurements cover a single prepared case and task set.

### Independent tool selection

Three pairs of fresh agents worked offline on identical verified copies of a migrated case. Each read skill 1.81.0, used the same Python 3.13 path and received a structured question, a required answer format and no suggested command. The assigned toolset was visible and the reference answers hidden. Timing excluded preparation. Agents ran sequentially, with Kit first in the second pair. Figures show skill alone → skill with Kit available.

| Audit | Calls | Seconds | Full agent tokens |
|---|---:|---:|---:|
| Relationships and supporting groups | 8 → 7 | 58.3 → 69.5 | 221,384 → 215,743 |
| Family, reciprocal links and citations | 9 → 8 | 76.4 → 69.6 | 257,457 → 229,254 |
| File hashes, duplicate declarations and search links | 7 → 8 | 61.1 → 96.3 | 199,571 → 246,972 |

All six agents matched the structured reference fields. Recommendations were checked for presence only. Two Kit agents used its CLI. The family agent used the catalog and an internal module directly. That route bypasses CLI safeguards and is unsupported. Across the three pairs, total agent tokens rose from 678,412 to 691,969. Excluding cached input they rose from 92,568 to 95,635. Time rose from 195.8 to 235.4 seconds. For the two pairs using the Kit CLI, elapsed time rose by 38.9% and total tokens by 9.9%. This trial found no overall savings.

An earlier trial during development exposed two failed attempts to send an audit to the visit command. Across those three pairs Kit took 38 calls and 1,154,894 tokens versus 21 calls and 576,998 tokens with the skill alone. The visit command now routes these questions to the same audits. The trials used different agents and cannot isolate a causal effect.

### One branch across 24 families

Each agent received 24 family records connected through shared individuals, followed by a cross-family check. The input was one list of structured questions. Agents had the same answer format, hidden reference answers and no command suggestions. Each worked in a separate prepared copy with the same skill and Python runtime as above. Totals cover the whole agent turn. Preparation and indexing were outside the timed interval.

| Pair and workflow | Tool calls | Seconds | Full tokens | Excluding cached input |
|---|---:|---:|---:|---:|
| First, skill alone | 10 | 86.3 | 262,344 | 17,692 |
| First, skill with Kit available | 10 | 98.4 | 300,377 | 32,789 |
| Second, skill alone | 10 | 91.2 | 293,735 | 32,110 |
| Second, skill with Kit available | 9 | 87.1 | 274,988 | 33,218 |

All four agents matched all 24 family answers and the aggregate check. The first Kit agent tried an individual lookup for a family and completed the analysis in Python. We clarified the CLI diagnostic and guide. In the second pair Kit ran first and the agent selected `investigate` independently. Neither pair saved tokens after subtracting cached input. The changed order, agent choices and documentation limit comparisons between pairs. These offline tasks measure structured record checks, not research in external archives.

Within one batch Kit checks each tree at entry and exit, shares the parsed events of people in multiple families and checks each reciprocal link in its own family. It never uses an earlier visit's tree as a substitute for the live file.

### Mixed requests on a prepared case

Measure the same migrated case using two separate processes (`fact --json`, `store person --brief --json`) and one `lookup --session --catalog CAT SHA` with `detail:true` on both the event and the exact person ID. Take the median of three pairs, reversing order in the second pair. Compare parsed JSON for both answers. Include the session header in the count. The pair took 10.30 s separately and 5.43 s together (1,827 and 1,853 tokens). Selecting `logs:true` instead of person details kept the same seven CSV rows and gaps in 902 tokens including the event and header. It omits person context and card history.

On a separate full copy with imported search history, seven distinct plans took 53.22 s using separate `store check-search --brief --json` processes and 10.49 s as seven `check_search` requests in one session. This was one timed series. All seven answers matched after mapping exit codes to the JSON status field. All were candidates with incomplete coverage. The header and status fields increased response size from 2,106 to 2,167 tokens. Session reuse reduces repeated validation work. Selecting fewer fields reduces context size.

### One hundred known identifiers

Select 68 claim IDs and 32 artifact IDs from one case. Run `store search-session --brief --ready` and submit groups of ten as JSON lines using `term` and `also`, with `limit=1000` and `reply_bytes=65536`. Include the ready message in time and token counts. Repeat with `"locators":true`. Compare the ordered document keys, versions, line numbers and freshness flags for each term. Require complete pages or follow each cursor. Both variants returned 947 term and line pairs. The location-only variant intentionally leaves text for a later `read` request.

For a separate file control, scan the same 578 current files and 1,709 archived members in one Python pass using exact ID boundaries. Count one hit per term, file and line. Compare every file hit and its text with the verified result. A compact list of file and line pairs used 18,999 tokens. Including the complete lines used 400,967. All 936 pairs matched. The remaining 11 Kit matches came from cards. This optimized direct scan is a control available to an agent using the skill, separate from the skill's own commands. It omits store verification, versions and freshness.

For the batching comparison, open a fresh verified session per run, use location-only responses and alternate single-ID requests with batches of 25. Include startup. The medians were 41.62 s for 100 separate requests and 5.75 s for four batches. Token counts were 30,314 and 13,527. Require the exact same ordered hits and version flags for every ID. These timings compare two ways to operate Kit.

### Ten claims against the skill database

Build the skill database with `build_register_db.py` from the same five registers. Query the ready SQLite snapshot read-only. Join `v_claim_evidence` to `artifacts` on both case and artifact ID. For the first ten claims, count each supporting and opposing reference and check the primary file against its SHA-256 once per distinct file.

The 11 references pointed to three distinct files. Full SQL rows with a byte-match flag took 5,277 tokens. Grouping by claim and counting references and matching hashes took 151 tokens and about 4 ms. That is a good choice for a narrow count. A single `lookup --claim ID1 --claim ID2 … --registered` returned 1,868 tokens. It checked the same 11 primary references, one composite set, the current store and local search context. One composite locator was only partially resolved despite matching file bytes. Compare `byte_matches` with `hash_matches` and inspect `local-first --claim ID --registered --json` for each `reference_state`. No kinship or independent corroboration was inferred.

### A claim on a migrated project

We compared `investigate --registered` with a single claim object and `local-first --claim ID --registered --limit 10 --json` on the same revision. Both returned the same two subjects, one supporting ID, no opposing IDs and all seven unconfirmed search IDs. With the default limit of five for the second command, two IDs would have required another page. The short response omits details and flags withheld text and locators. It used 699 response tokens versus 1,008. On one read-only Intel Mac run, times were 13.70 s and 10.81 s respectively, with other local work running. These observations compare two Kit commands, exclude agent reasoning and are insufficient to predict total cost. No search plan was supplied, so repeat detection remained unchecked.

### Blind review of 30 related claims

Five fresh Astra High agents used the same skill 1.80.0 on an Intel Mac. Each saw the same task without an answer key or command hints. The control used the skill and Python. Four agents had access to the matching Kit build and case instructions. The five standard registers matched byte for byte. The internal search register and instructions can differ after migration. The task covered subjects, supporting and opposing records, reused sources, primary file hashes, searches, page coverage and both directions of links, including documents outside the directly cited set.

| Setup | Seconds | Shell commands | Total tokens | Cached input | Total less cached input |
|---|---:|---:|---:|---:|---:|
| Skill alone | 231.7 | 12 | 413,682 | 363,955 | 49,727 |
| Earlier grouped report, current index | 238.5 | 15 | 559,808 | 513,136 | 46,672 |
| Combined backlink totals, current index | 162.3 | 8 | 262,706 | 226,178 | 36,528 |
| Earlier grouped report, refresh pending | 287.5 | 15 | 670,979 | 621,012 | 49,967 |
| Combined backlink totals, refresh pending | 175.9 | 8 | 367,653 | 326,824 | 40,829 |

All 150 returned subject and support rows matched the CSV. All five agents identified 23 forward-only pairs and three reverse-only pairs. One reverse-only pair involved a directly cited document and two involved additional documents. The combined totals include both sets. A count does not verify the additional files. The control and some earlier runs did extra checks on those files. In the 22 direct sources, 13 primary files matched and nine lacked complete pins. Seven of the 48 search entries were partial and linked to the selected people. None established complete page coverage.

One session per setup. The current-index pair ran earlier build first and the pending pair ran in reverse order. For the latter, changing only a file timestamp on both test copies left the file bytes and case revision unchanged. Timing includes instruction reading, tools and the final answer. It excludes installation, migration and index preparation. Other local checks ran concurrently. These observations cannot isolate a single change or predict costs. An earlier pilot missed both additional backlinks in the final answer. The combined report now supplies the full counts by claim. Review the original sources before making a decision.

### Concurrent local reads

On one migrated case, one, two and four concurrent Kit processes each ran the same 30-claim grouped query on an open workspace. All returned byte-identical JSON at the same revision. Wall times for the groups were 10.51, 18.88 and 37.38 s. Summed peak resident sizes were 300, 458 and 750 MiB, sampled approximately every 150 ms. Shared pages may count more than once. This measures the local CLI processes only. It excludes the language model and agent host. Group related checks in one process when possible.

### Five linked claims

On one migrated case, compare five separate single-claim `investigate --registered` requests with one `investigate --registered --claims` request for the same five IDs. Alternate batch first, last, first. Check revision, subject IDs, support and opposition IDs, reuse and log counts. Separate commands took 59.01, 59.53 and 59.49 s in total per round. Batches took 13.72, 12.11 and 12.31 s respectively. Responses took 3,563 versus 732 tokens in every round. The batch summarizes shared history and omits detail. These timings exclude visit startup and agent reasoning.

Four fresh Astra High agents received the same offline questions without command hints or an answer key. The control had the skill and standard Python. Other agents had the skill, access to a trusted Kit installation, local project instructions and permission to verify registered files. They used separate copies with the same registers. Migration was outside the timer. Each row represents one session, including instruction reading, tool use and the final answer.

| Workflow chosen | Seconds | Shell commands | Total tokens | Cached input | Total less cached input |
|---|---:|---:|---:|---:|---:|
| Skill alone | 150.2 | 9 | 276,760 | 237,104 | 39,656 |
| Kit batch, separate startup | 242.4 | 19 | 541,510 | 502,903 | 38,607 |
| Kit batch with `--visit` | 240.6 | 20 | 711,698 | 667,634 | 44,064 |
| Kit batch with `--visit --ids-only` | 202.4 | 15 | 546,556 | 510,492 | 36,064 |

All four identified the same subjects, support and opposition, one source reused across three claims, seven relevant searches and 41 unassigned rows. Tied timestamps did not establish chronology. Partial entries did not prove page coverage. The final agent also checked three file hashes. The control was fastest and used the fewest total tokens. The last workflow used the fewest tokens after subtracting cached input. The agents chose their own steps, so these differences cannot be attributed to a flag alone. Neither token column measures price.

### Blind follow-up on one claim

Independent agents using skill 1.80.0 received the same question about subjects, evidence, searches and whether to repeat the last search. No Kit command was suggested in the prompt. The baseline used the original registers on a private copy. The Kit agents used a migrated copy with registered file access. The baseline took 145.6 s. A first Kit run hit a read-only SQLite counter problem and completed through another command in 342.0 s. A second agent used the existing workflow in 342.1 s. With revised project instructions, a fresh agent chose `investigate`, verified the file, checked a proposed search and finished in 472.0 s. All answers agreed on IDs, the timestamp tie and lack of confirmed page coverage. The wall times include different setup and verification work, with other local activity. Session counters recovered later showed 462,409 total tokens for the baseline and 1,661,029 for the revised instructions, including cached input. This trial demonstrates discovery and repeat warnings, not an end-to-end speedup.

### Register isolation

On a fresh copy Kit transferred seven complete cases and five templates into separate stores and kept eight incomplete and four nonstandard groups as inert data. All 92 CSV files matched the source SHA-256 values after independent verification. A separate recovery pass on a selected historical case checked 27,445 files and staged 46 distinct files for review. Some matched existing files. Protected paths, links, unsafe names, size limits and ambiguous references restrict coverage. No register edits or new kinship decisions followed from these matches.

### First visit and recovery

In an earlier trial, a separate agent first saw the project folder, skill and locally supplied software without a development history. It matched 1,874 transferred files byte for byte. The original, migrated and restored standard exports matched across all five registers. Material backups have a separate scope.

On the complete working copy, a single recovery comparison used `project relink --recover --limit 100 --json` and the same reviewed selections of local materials, backups and print images with `--brief`. Compare decisions by register line, warning categories, scan review counts, incomplete work and the continuation offset. The summary skips underlying documents and candidate details. Open them before making a decision. A session can request individual rows or archive coordinates and refresh after a local change. Cached computations never remove the requirement to check inputs.

Before the six repairs, in one paired run on the same revision, a first `--save-cache` pass took 89.81 s. Rechecking the same inputs with `--reuse-cache` took 65.39 s. The full and brief cached responses cost 60,737 and 755 tokens. All 37 register decisions agreed. A different cache digest was rejected. Other local tests ran concurrently. These are individual observations, not a latency guarantee.

After six agent-reviewed repairs, we compared two calls to `project relink --registered --recover --limit 100 --json` on one unchanged revision with the same eight authorized directories selected through `--evidence-dir` and `--evidence-group`. The second call added `--brief`. We counted complete UTF-8 stdout with `o200k_base` including the trailing newline. The full response used 15,822 tokens and the summary used 583. The decision for each of the 31 register lines agreed, including seven human readings. These response sizes exclude agent prompts, reasoning and follow-up work.

### Offline handoff on the release candidate

A fresh agent selected the working tree and active registers from a private archive. The first proposed scope was blocked. The revised plan transferred 1,441 files into a new workspace. A second agent used the separately retained receipt digest to verify all 1,441 files and continued a document check without repeating migration. Both saw six outstanding review categories and no transfer blockers. The first session took 1,206 s and 2,410,474 total tokens (74,584 excluding cached input). Handoff verification and follow-up took 646 s and 2,108,230 total tokens (77,655 excluding cached input). Concurrent work and agent time are included. These tasks have no skill-only control and are excluded from the 30-claim comparison.

### First-use overhead

Two independent agents received the same research questions on equivalent private copies with skill 1.80.0. The skill-only run took 247 seconds and 38,227 tokens after excluding cached input. The first Kit run took 862 seconds and 78,090 tokens on the same basis. It also performed setup, migration, history import and extra checks. That agent transferred 1,831 files and missed the working tree. After Kit required an explicit scope decision, a fresh agent selected the tree and all 1,874 files. This run took 871 seconds and 62,833 tokens on the same basis. The agents were told to use a verified package if present. They had no development history. Token totals include output and exclude cached input. The respective cached inputs were 670,220, 4,022,827 and 3,194,060 tokens. The runs cover different amounts of work. They cannot establish a saving on an entire investigation or a billing estimate.

## Reproducible release checks

The private examples above are independent of the public, fixed-size file benchmark. For the latter, follow the [benchmark procedure](../GUIDE.en.md) on reviewed code before a release. Record all three sizes, the runtime code digest, the environment and the complete timing data. Update both README tables together. Keep the two workloads separate.
