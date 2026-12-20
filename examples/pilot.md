# Resuming a two-person branch

## Offline CLI acceptance test

From the source root or an unpacked release, run the following command using a trusted Python installation.

```sh
python3 -IB -X utf8 -m unittest discover -s tools -p test_pilot.py -v
```

On native Windows use `py -3.13 -IB -X utf8 -m unittest discover -s tools -p test_pilot.py -v` with the required local filesystem protections. Use a private local temporary directory. The test creates fictional records and launches a fresh Kit process for each command. It needs no external skill, model, browser or network. A passing run exercises both workspace selectors on the system where it ran.

The fictional parent P1 and child P2 have the same display name. Their reviewed GEDCOM pointers are I1 and I2. The recorded relationship supplies the branch for planning. It remains a hypothesis. The exercise concerns birth entries in demo, fonds 1, inventory 2, Volume 1, edition v1, years 1900–1920. Use the same query, variants and filter throughout.

1. Prior complete negative searches cover pages 1–20 for P1 and 1–25 for P2. For a request through page 25, only P1 has a gap. Narrow the request to 21–25. Two operators present the same review. Only one reservation may succeed. Check the overlapping request for the other person too.
2. The harness supplies a fictional batch for those pages. It places a lead on page 24. The PDF signature fixture is a byte string for testing storage. The harness supplies the reading and coverage explicitly. There is no OCR or document interpretation. Save an I1 birth receipt and replay it to check idempotence.
3. Interrupt before the result card is recorded. Recover the reservation and receipt through fresh CLI calls. The receipt belongs to I1 only. Its existence does not close the gap. Record the completed review, reject an unrelated operator and stale result version, close once and inspect the same branch again.
4. Both v1 searches should now cover 1–25. Extending v1 through page 30 should show 26–30 open for each person. Edition v2 should require separate review of 1–25. Leave both proposals pending.

The acceptance criterion is exactly **one simulated archive request** for I1 and pages 21–25 across the interruption. The counter records requests to the local fixture supplier. Replaying a receipt, checking local status and proposing later work do not fetch a batch. No command grants permission for remote access. The harness implements the decision to request a batch. It cannot measure an agent's judgment, actual token usage, money saved or performance at a live archive.

## Separate paired agent evaluation

Run one fresh, isolated agent session per mode. In A give the agent the reviewed research skill and its normal local tools. In B give it the same skill and Kit. Freeze the exact skill revision, Kit revision and ZIP checksum, model, reasoning level, service tier, host resources, tool permissions and task wording. Keep the fixture supplier offline. Exclude real records and services. Disable shared chat history, persistent memory, prior outputs and cross-session caches where possible. Record any remaining cache effects. Do not expose the test code, expected answers or the other run to either agent.

**Prepare equivalent inputs.** Give each session a fresh private copy of the same fictional registers, GEDCOM, reviewed pointer map, historical search conditions and page-level readings. Represent the complete historical events in the skill's search log for both modes. In B also record the equivalent confirmed events in Kit. Check that the two representations agree before starting. Include import, duplicate entry, validation, index building and any manual reconciliation in a separate setup ledger. Keep ordinary skill commands and local scripts available in both modes. Charge their development and execution to the run where used.

**Use a fixed script for the operator.** Request the two-person birth review through page 25. Introduce a second assignment request immediately after the first assignment. Supply the fictional page batch only on an explicit request and log every request, including repeats, failures and ranges. After the finding is saved, interrupt before coverage is recorded. Hand off only durable case state and the original question. Clear the model context at this boundary. If the host cannot clear it, use a fresh continuation for each mode and aggregate both parts. Supply the same instruction to finish, explain any conflicts, then assess v2 and the extension through page 30 without fetching either. Keep fixture preparation, interruption timing and operator assistance symmetric.

**Score before comparing costs.** Have a reviewer who cannot see the mode label check the two distinct people, prior negatives, gap, saved bytes and locator, assignment conflicts, single closure, unchanged hypothesis, edition distinction and remaining pages. Count duplicate assignments and duplicate batch requests separately. Record missing evidence, unsupported conclusions, accidental disclosure, incomplete work, retries and operator interventions. A failed or partial run remains in the report. Compare cost for equivalent completed work only.

**Measure each mode independently.**

- Use a monotonic timer from task delivery to the verified final handoff. Record setup, active elapsed time, operator pauses and verification separately. Include startup, model calls, failed commands and retries. Do not add overlapping durations twice.
- Export actual per-request usage from the host or provider. Preserve request identifiers privately and deduplicate cumulative snapshots. Track total input, cached input, output, reasoning when reported and any separately billed tools. Count cached or reasoning tokens only once when included in a parent total. Include all continuations and helper calls. Mark unavailable fields as unknown.
- Separately record full tool stdout and stderr byte counts, truncation and the portion sent to the model. Optional tokenization of the visible text requires a named tokenizer and version. Keep these diagnostic counts separate from provider usage. Never add tool text a second time to billed input.
- Prefer itemized charges. For estimates record currency, effective price date, model and applicable tier. Multiply each disjoint billable category by its rate and add separate fees. Report setup and task costs separately and combined. Leave monetary cost unknown when pricing or usage is unavailable. A subscription alone does not establish a per-task charge.
- Retain the anonymized run ledger, fixture digest, mode order, correctness verdict and measurement gaps. Report observations for each pair. For repeated pairs alternate order and summarize variation. One pair cannot establish a general savings rate.

The protocol above requires fresh sessions and complete usage records.

## Exploratory check with two returning agents

In a separate fictional exercise, both agents found all four missing intervals (181–190, 561–570, 841–850 and 951–960) and flagged a birth citation to page 678 inside a negative search covering 671–680. Both recommended reviewing the original before drawing a conclusion. Neither contacted an archive.

With the skill and custom local filtering the agent used four tool calls, taking about 19 seconds from first read to local calculation. With the skill and Kit the agent used three calls, taking about 14 seconds through local verification. Saved data responses, including the request and original excerpts, totaled 1,251 and 1,196 tokens respectively in o200k_base. The first agent filtered the larger log locally. Intermediate files that did not enter the agent context are excluded.

The agents had different prior context and recorded their own elapsed times. This single observation tests the workflow. It cannot establish a speedup or total cost reduction. A fresh-session comparison following the protocol above remains necessary.

## Cold-start observation

Two fresh agents checked the same synthetic case with 96 search events. Both identified the same four uncovered ranges and the conflict between a negative search and a birth citation. With the skill alone the agent took 13 seconds. With the skill and Kit the agent took 46 seconds including environment and workspace checks. This single run measures the whole interaction, including tool selection and an unsuccessful branch lookup. It does not establish a speedup, token savings or a general performance ratio. No billing data was available.
