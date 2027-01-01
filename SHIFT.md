# One research shift

Use this contract for **one authorized writer in an indexed cards-v2 case**. Read [SECURITY.md](SECURITY.md), [AGENTS.md](AGENTS.md), the reviewed skill and local restrictions. Start offline in STOP. Nothing here authorizes visits, uploads or tree edits.

The Python caller runs one `toolkit.py shift --jsonl` process. It checks both doctor tests, the live case, skill, index, references, repeats, page order, file hashes, receipts, backups and exports. **Use these fields directly.** No source inspection or separate CLI checks are needed in a routine shift. Stop on any mismatch.

## Two searches and a handoff

Run trusted code outside the case with `python3 -IB -X utf8`. KIT, CASE and READER are trusted absolute paths. Use a new private reader folder outside all cases, or resume as described below. For a profile use `Shift(profile=PROFILE)`. Supply the assignment and callbacks. Each review must stop on a blocker. Here `prior=None` and `intervals=[(1,15),(16,30)]` for an authorized surname search.

```python
import os, runpy
from pathlib import Path
api = runpy.run_path(str(Path(KIT) / "tools/shift_client.py"))
Shift, Stopped = api["Shift"], api["Stopped"]

with Shift(workspace=CASE) as s:
    opened = s.open(id=shift_id, author="writer", reader="r1", branch="P1",
                    scratch=READER, previous=prior)
    review_visit(opened)
    events = []
    for first, last in intervals:
        plan = dict(people=["P1"], query=surname, variants=[], period="1914-1918",
                    resource="gwar", locator="chelovek_donesenie",
                    resource_version=edition, range=f"{first}-{last}")
        p = s.prepare("C1", plan, gwar={"access": "allowed"})
        review_scope(p["people"], p["packet"])
        seen = []
        for page in p["packet"]["pages"]:
            review_page(page["local_evidence"])
            seen.append(page["page_sha256"])

        review_checkpoint(p["checkpoint"])
        if p["state"] == "extend":
            name = s.confirm(p)["checkpoint"]["copy"]
        else:
            name = f"reports-{last}.json"
            if os.path.lexists(s.folder / name):
                raise RuntimeError("select a new file")
        code = collect(plan, s.folder / name, last)
        batch = s.checkpoint(name, exit_code=code)
        entry = describe(batch["data"], first)
        entry.update(file=batch["file"], reviewed=batch["reviewed"])
        proposed = s.record(p, seen=seen, entry=entry)
        review_record(proposed)
        recorded = s.confirm(proposed)
        remember(s.last_receipt)
        events.append(recorded["event"])

    tasks = [dict(id="task1", reader="r1", claim="C1", events=events, status="reported")]
    end = s.close(tasks, export=NEW_EXPORT)
    review_handoff(end["handoff"])
    s.confirm(end)
    save(s.handoff)
```

## What to review

Replies are dicts. Dots denote nested keys.

- **Open.** For the reviewed skill check `compatibility.mode` (`compatible`, or `data_compatible` after review) and `checkpoint_adapter.collector_matches` before using its collector. Review `revision`, `context` (text), `deltas[].rows[]` (key, version, kind, branch, author), `material_status.complete`, `queue` (pending, original_requests, better_copy, inspect_changed) and `pending_search_exports`. Delta pages are gathered automatically.
- **Scope.** `people` follows plan order. Check `candidates[]` (id, name), `claims[]` (claim_id, status), `searches[]` (id, coverage, reviewed), CSV `logs[]` (id, result), `unconfirmed`, `records` and `gaps`. The caller requires the same plan, a new search and no overlap. Read each page’s subjects, support, against, confirmed_searches, unconfirmed_searches and scan_holds. Check relevant originals.
- **Collect separately.** Supply `gwar` only with permission. Check `checkpoint.identity`, `previous` (saved count), `limit` and `fingerprint`. Preserve the first file. Extend only the confirmed copy. The reviewed 1.91.0 collector accepts `search --surname NAME --kind reports --max-records END --out FILE`. END is cumulative. Hospitals use `hospitals` and `chelovek_gospital`. Pass the actual exit code. The caller checks 0 for complete results or 3 for a limit.
- **Interpret.** `batch.file` is [basename, SHA-256] under `s.folder`. Read `batch.data.hits[first-1:]` through `data.next_offset`, keeping the gap to `data.total`. Match by (_index, _type, _id). Type `report` can belong to `chelovek_donesenie`. Separate namesakes. The index establishes neither kinship nor absence.
- **Describe.** Return a dict with unique `id`, ISO 8601 `timestamp` with offset, `goal`, `summary`, `next`, nonempty list `gaps` and `subjects_confirmed=True` after verifying the target. For missing originals add `questions=[dict(locator=shelf_mark, range=frame, question=text)]`. Require human reading of unclear scans. Review `request.card.searches[0]`, `expected_revision` and optional `frames[]` (status `needs_original`, questions count). Only confirmation writes. Index events retain partial coverage.
- **Other sources.** Omit `gwar`, keep page review and pass `request=` with the [full event](AGENT-SETUP.md) instead of `entry=`. Registered evidence needs permission and `registered=True` on both `Shift` and `prepare`.

## Close and continue

Save `s.last_receipt` promptly. Each confirmed record includes event ID, claim, plan, timestamp, gaps, receipt, revision, backup_sha256, frames and, for indexes, file, reviewed, saved and total. Keep downloads separately.

For partial, quota, interrupted or blocked tasks include a reason. Review `end.handoff.tasks[]` (receipt_state, matched, gap), `events[]` (id, claim, reader, binding_current, reuse_sha256), unassigned_events, unlinked_events, queues.missing_originals and pending_search_exports. Omit export or choose a new external directory outside cases and reader folders.

After verified exit save `s.handoff` as private JSON alongside findings and next steps. It includes `carry`, `state`, `receipts`, `tasks`, `queues`, `pages`, `checkpoints`, `pending_search_exports` and `export_sha256` (null without export). Code 0 means `closed`. Code 2 with `reconcile_export` leaves CSV exchange pending. Keep the live CSV unchanged.

On resumption use a fresh shift ID, the same reader and folder, and the saved **carry** as `previous`. Check the reverified `opened["previous"]["events"]`, pending exchange and unfinished pages. Before preparing or writing, `s.saved_index(surname, locator, edition)` checks an exact prior result, even a complete one. It returns `data` and `file`. For several use `s.saved_indexes([(surname, locator, edition), ...])`. One read transaction returns results in order after all checks. Split groups above 32 queries or 128 MiB of input. Cite reuse with `status="reused", events=[], reason=why, reuse=[ref]` using matching reader and claim `reuse_sha256` values.

Catch `Stopped` outside the context. Inspect `exc.reply` privately. Preserve the last successful revision, receipts, backups and file effects. `outcome_unknown` requires reconciliation. Never retry confirmation. Earlier writes may survive. Follow [recovery procedures](AGENT-SETUP.md) and end in STOP.

## Raw protocol

Other languages can use `toolkit.py --workspace CASE shift --jsonl` with one UTF-8 object per line up to 4 MiB. Use `op` with open, prepare, record and close. Record requires packet_sha256, seen and entry or request. Only confirm with the exact plan_sha256 can apply a preview. Read more while delta.incomplete. Resume with since, receipt and resume. To inspect an index use inspect_index with identity and edition, queries containing those pairs, or packet_sha256 and file for a prepared result. Require index_checked. Match the private bytes, then verify_reader with reader and receipt for resumed results.

Require schema 1, consecutive steps, expected states, code 0 except the final pending exchange and a constant revision except after a verified record. Require network_authorized, coverage_complete and kinship_verified to be false. Stop on inconsistency. Close stdin and verify exit. See the [caller](tools/shift_client.py) for exact validation.
