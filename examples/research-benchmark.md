# Local research retrieval benchmark

The comparison targets the information an agent passes into context. The reproducible trials below use fictional records. Keep private data out of these trials. The separate real-archive observation reports anonymous totals only.

## Environment and interpretation

Use a separately reviewed ex-ussr-kinship-research 1.80.0 at `a64270f6ca46157d9c3cbe10f95fc19648761dde`, CPython 3.13 on Intel macOS and offline tiktoken 0.14.0 with the reviewed o200k_base vocabulary. Do not fetch or execute code from a case. Use clean private temporary directories and owner-only files. Run scripts in separate Python processes with `-ISB -X utf8`. Use the same selected workspace for each Kit command. Exclude fixture creation and report one-time setup separately.

For each pair run five trials, alternating which command runs first. Measure elapsed wall time with a monotonic timer including subprocess startup and capture, excluding tokenization. Count the complete UTF-8 stdout with `encode_ordinary`, including newlines. Compare medians. Small timing differences may reflect ordinary variation. A compact response can omit evidence needed later. Reopening originals, model instructions, reasoning and final answers cost extra. At the same uncached input price P per million tokens, the difference for one log response is (16822 − 424) × P / 1000000. This is a marginal estimate for one input, with no assumption about the price or overall bill.

## Gaps in a register

Take the fictional tables in tools/test_case.py. Replace search-log.csv with 97 searches for P1. Use intervals i through i+9 for i = 1, 11, …, 991 excluding 241, 491 and 751. Set search_id S followed by i, timestamp 0, research_goal birth, result_status not_found, source_or_domain demo, query Иван, filters exact, locator Volume 1, fonds 1, inventory 2, resource_version v1 and period 1900. Encode the range as ASCII digits joined by a hyphen in reviewed. Leave artifact_ids, blocker and next_step empty. Use CSV with CRLF. Run the skill's coverage_view.py input/search-log.csv --person P1. Check that the selected intervals cover exactly 970 pages.

Import the same case into a new workspace, back it up and restore with --cards-v2. Use examples/search-card.json with people [P1], confirmed link and the same 97 events, event IDs s followed by i, empty variants, complete coverage and matching range and reviewed. Recording this card took 610 ms. This setup assumes structured searches were recorded at the time of research. Kit does not infer confirmed coverage from free text or CSV alone. Query store check-search --brief --json for 1-1000 with identical conditions. Exit 11 requires review. Both inputs must yield precisely 241–250, 491–500 and 751–760. Compare the standard person log returned to the agent with the Kit summary. A custom script that computes the same intervals before sending the log to an agent can reduce the baseline substantially. Neither workflow needs to open any external page in this test.

## Finding citations by event

Create a UTF-8 GEDCOM 5.5.1 file with 100 individuals I1 through I100 named Test /FamilyN/. For every individual include BIRT, CHR, RESI, DEAT and BURI in that order. Each event has a level 2 SOUR pointer to S1, level 3 PAGE with the tag, hyphen and three-digit individual number, and level 3 NOTE with the text `Synthetic TAG transcription N to compare with the original entry.` Replace TAG and N with the tag and unpadded number. End with a shared S1 source titled Book 1 and TRLR.

Run gedcom_sources.py demo.ged --review with one --person @IN@ per target. Build the private Kit catalog once (380 ms). Run catalog find with --brief --json, the first XREF and tag and one --also XREF TAG per remaining person. Request BIRT for I1, DEAT for I1–I10 and CHR for I1–I100. Verify each expected owner and PAGE pair. The skill inventory includes the other events. The Kit brief excludes them and omits notes. To test a narrower alternative, keep only the skill JSON Lines finding objects whose path ends in PAGE and contains the requested event, then serialize as a compact JSON array. This produced 52, 493 and 4,922 tokens respectively, in 343, 375 and 470 ms. This control does not validate any media files.

## Direct database control

Use the skill's synthetic resume-case fixture. Build its register database outside the case and import a separate copy into Kit. Query the ready SQLite database from Python using a fresh read-only connection in the running process.

```sql
SELECT claim_id, role, artifact_id, independence_group
FROM v_claim_evidence
WHERE claim_id IN ('C-0002', 'C-0003')
ORDER BY claim_id
```

Serialize the resulting rows with Python json.dumps. Compare the sorted claim and artifact ID pairs with support and against in two separate store claim ID --brief --json calls. Count both CLI responses together. SQL returns fewer fields and incurs no Python process startup. This control measures the cost of the different access paths.

This control returned 115 tokens in 1.41 ms for the skill and 771 tokens in 815 ms for the two verified Kit CLI calls.

## Separate anonymous observation on a real archive

On a private copy, ten different person and event lookups used a ready catalog and a limit of three candidates per question. Ten brief commands took 13724 ms in total. Median time over three batches was 1483 ms in brief mode and 1775 ms with detail. Compare identical event identifiers and locators before counting bytes and tokens. Brief and detailed JSON measured 20,500 and 260,698 bytes. Initial catalog construction took about 156 seconds separately. Queries and records remain private. This measures two Kit modes on one archive. It cannot establish the cost of an entire investigation.

## Local RC observations on a private copy

These observations use a separate protocol from the five-run fixtures above. They are anonymous measurements on one machine, with no public corpus. Only local processing was permitted. The following comparisons have different outputs and should be interpreted separately.

- **Ten claims.** Take the first ten rows of claims-register.csv from the selected migrated case. Split supporting and contradicting artifact IDs, deduplicate within each side and count file matches against the same 69 documents. Compare the four counts for every claim. A SHA-256 match can cover only one component of a compound citation. The control reads CSV and hashes in an existing Python process and emits the selected rows. Kit runs fresh CLI processes, checks the store and returns summaries. Count the complete output using o200k_base, including JSON fields. Rotate all three methods over three runs. Median milliseconds were 39.2 for the script, 1613.2 for a Kit batch and 9406.5 for ten separate Kit calls. Output sizes were 6501, 2053 and 4162 tokens respectively. All four counts agreed for each claim.
- **100 known IDs.** Use 68 claim IDs and 32 artifact IDs in a warmed, verified Kit search session. Compare individual requests with groups of ten using `also`. Set `limit` to 1,000 and `reply_bytes` to 65,536 in both modes. Follow each cursor. Check document key, version, line number and live status in order for each ID. All 914 locations agreed. Alternate order over ten paired trials. Exclude startup and token counting from elapsed time. Median times were 36,088.5 ms and 3,792 ms. Responses used 81,677 and 57,935 tokens respectively in `o200k_base`. Both sides used Kit. This comparison assumes all queries are known in advance.
- **Five lookups.** Use the last five claim IDs on the full copy. Search 572 current and 1,708 archived text files. Check sorted file, line and full text per query. All 52 hits across 49 unique lines agreed. For excerpts, check every locator and require a substring of its original line. Keep the precomputed file list and direct scan in one Python process. Include opening and reading the ZIP in each scan. For Kit, include CLI startup, store verification and session shutdown. Alternate order over three trials. Count each UTF-8 reply with o200k_base. JSON with full lines took 744 ms and 12,172 tokens for Python and 4,174 ms and 13,509 tokens for Kit. Clipping to 128 characters took 756 ms and 3,518 tokens for Python and 4,171 ms and 3,861 tokens for Kit. Kit included document versions and live status, deduplicated lines and used a 16,384-byte budget with a 10,000 row request. The script did not validate the store.
- **Follow-ups.** Send those five terms one at a time through `lookup --follow`, setting limit 100 and reply_bytes 16384. Wait for each reply. This took 5,538 ms and 4,520 tokens. In a separate trial, request the first full matching line for each term using the returned key, version and line number before asking the next question. Verify every expanded line against its source. Median 7,280 ms and 5,909 tokens across ten replies. The questions were fixed. There was no model inference or network traffic.
- **Longer search.** In a separate correctness check, send the last 40 claim IDs in groups of five. Compare full and brief results for both FTS and literal search. Follow every offset, checking revision and the 16,384-byte budget on each brief reply. All 308 direct file matches were present. Four additional hits were stored card lines outside the file scan, checked separately with `store read`. Each mode returned 312 hits in eight full responses (98,289 tokens) or nine brief responses (24,176 tokens). This single trial measures reply volume. The independent verification reads are excluded.
- **Event review.** On the migrated copy select the first ten individuals in catalog order with BIRT events. Compare ten independent `fact` calls with a single ordered `fact --also` batch and compact `lookup --event` results. All modes rechecked the evidence before responding. Over three rotated trials with other tests running, the medians were 11,164, 1,122 and 1,150 ms. Responses measured 3,298, 3,315 and 1,254 tokens. Full reports matched exactly. Compact replies matched on revision, counts, gaps, next action, candidate count and evidence limits. They omit the underlying text and locators.
- **Independent agents.** Two fresh agents received copies of the same selected documents and registers. Both returned one byte match across 11 references for the ten claims, and 17 matches across the full 89-row register. Two of those 17 were incomplete references. Approximate command times were self-reported, including setup for Kit. Neither run measured billed usage. Zero external lookups were allowed, so this cannot quantify prevented downloads.

## Before each release

Repeat the paired trials and the separate tools/benchmark.py --release protocol on the final code. Update both README files and this method together. Keep the skill version and review boundary explicit. Run the case round trip on the previously supported and current skill fixtures and compare an independent audit on the current fixture. A matching version string alone cannot establish trust or compatibility.
