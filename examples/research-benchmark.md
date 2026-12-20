# Local research retrieval benchmark

The comparison targets the information an agent passes into context. The reproducible trials below use fictional records. Keep private data out of these trials. The separate real-archive observation reports anonymous totals only.

## Environment and interpretation

Use a separately reviewed ex-ussr-kinship-research 1.80.0 at `a64270f6ca46157d9c3cbe10f95fc19648761dde`, CPython 3.13 on Intel macOS and offline tiktoken 0.14.0 with the reviewed o200k_base vocabulary. Do not fetch or execute code from a case. Use clean private temporary directories and owner-only files. Run scripts in separate Python processes with `-ISB -X utf8`. Use the same selected workspace for each Kit command. Exclude fixture creation and report one-time setup separately.

For each pair run five trials, alternating which command runs first. Measure elapsed wall time with a monotonic timer including subprocess startup and capture, excluding tokenization. Count the complete UTF-8 stdout with `encode_ordinary`, including newlines. Compare medians. Small timing differences may reflect ordinary variation. A compact response can omit evidence needed later. Reopening originals, model instructions, reasoning and final answers cost extra. At the same uncached input price P per million tokens, the difference for one log response is (16822 − 393) × P / 1000000. This is a marginal estimate for one input, with no assumption about the price or overall bill.

## Gaps in a register

Take the fictional tables in tools/test_case.py. Replace search-log.csv with 97 searches for P1. Use intervals i through i+9 for i = 1, 11, …, 991 excluding 241, 491 and 751. Set search_id S followed by i, timestamp 0, research_goal birth, result_status not_found, source_or_domain demo, query Иван, filters exact, locator Volume 1, fonds 1, inventory 2, resource_version v1 and period 1900. Encode the range as ASCII digits joined by a hyphen in reviewed. Leave artifact_ids, blocker and next_step empty. Use CSV with CRLF. Run the skill's coverage_view.py input/search-log.csv --person P1. Check that the selected intervals cover exactly 970 pages.

Import the same case into a new workspace, back it up and restore with --cards-v2. Use examples/search-card.json with people [P1], confirmed link and the same 97 events, event IDs s followed by i, empty variants, complete coverage and matching range and reviewed. Recording this card took 461 ms. This setup assumes structured searches were recorded at the time of research. Kit does not infer confirmed coverage from free text or CSV alone. Query store check-search --brief --json for 1-1000 with identical conditions. Exit 11 requires review. Both inputs must yield precisely 241–250, 491–500 and 751–760. Compare the standard person log returned to the agent with the Kit summary. A custom script that computes the same intervals before sending the log to an agent can reduce the baseline substantially. Neither workflow needs to open any external page in this test.

## Finding citations by event

Create a UTF-8 GEDCOM 5.5.1 file with 100 individuals I1 through I100 named Test /FamilyN/. For every individual include BIRT, CHR, RESI, DEAT and BURI in that order. Each event has a level 2 SOUR pointer to S1, level 3 PAGE with the tag, hyphen and three-digit individual number, and level 3 NOTE with the text `Synthetic TAG transcription N to compare with the original entry.` Replace TAG and N with the tag and unpadded number. End with a shared S1 source titled Book 1 and TRLR.

Run gedcom_sources.py demo.ged --review with one --person @IN@ per target. Build the private Kit catalog once (423 ms). Run catalog find with --brief --json, the first XREF and tag and one --also XREF TAG per remaining person. Request BIRT for I1, DEAT for I1–I10 and CHR for I1–I100. Verify each expected owner and PAGE pair. The skill inventory includes the other events. The Kit brief excludes them and omits notes. To test a narrower alternative, keep only the skill JSON Lines finding objects whose path ends in PAGE and contains the requested event, then serialize as a compact JSON array. This produced 52, 493 and 4,922 tokens respectively, in 353, 350 and 466 ms. This control does not validate any media files.

## Direct database control

Use the skill's synthetic resume-case fixture. Build its register database outside the case and import a separate copy into Kit. Query the ready SQLite database from Python using a fresh read-only connection in the running process.

```sql
SELECT claim_id, role, artifact_id, independence_group
FROM v_claim_evidence
WHERE claim_id IN ('C-0002', 'C-0003')
ORDER BY claim_id
```

Serialize the resulting rows with Python json.dumps. Compare the sorted claim and artifact ID pairs with support and against in two separate store claim ID --brief --json calls. Count both CLI responses together. SQL returns fewer fields and incurs no Python process startup. This control measures the cost of the different access paths.

This control returned 115 tokens in 1.48 ms for the skill and 771 tokens in 745 ms for the two verified Kit CLI calls.

## Separate anonymous observation on a real archive

On a private copy, ten different person and event lookups used a ready catalog and a limit of three candidates per question. Ten brief commands took 11908 ms in total. Median time over three batches was 1147 ms in brief mode and 1162 ms with detail. Compare identical event identifiers and locators before counting bytes and tokens. Brief and detailed JSON measured 20,500 and 260,698 bytes. Initial catalog construction took about 156 seconds separately. Queries and records remain private. This measures two Kit modes on one archive. It cannot establish the cost of an entire investigation.

## Before each release

Repeat the paired trials and the separate tools/benchmark.py --release protocol on the final code. Update both README files and this method together. Keep the skill version and review boundary explicit. Run the case round trip on the previously supported and current skill fixtures and compare an independent audit on the current fixture. A matching version string alone cannot establish trust or compatibility.
