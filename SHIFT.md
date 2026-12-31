# One research shift

Use one authorized writer with an indexed cards-v2 case. Read [SECURITY.md](SECURITY.md), [AGENTS.md](AGENTS.md), the reviewed skill and local restrictions. Start offline in STOP. Nothing here authorizes a source visit, an upload or a tree edit.

**Use the included Python caller.** It starts one `toolkit.py shift --jsonl` process and checks the protocol for you. Kit runs doctor with both self-tests, opens the case, verifies live documents, references, revisions and the index, checks repeat searches and verifies backups. Use the results directly. You decide the scope, read the evidence and approve each change.

## One writer, two searches, one handoff

Run trusted code outside the case with `python3 -IB -X utf8`. Supply trusted absolute paths to the Kit directory, case and a new private reader directory outside any case. For a profile use `Shift(profile=PROFILE)`. The example assumes an authorized assignment and a reviewed GWAR Heroes surname search. Lowercase inputs and the functions `review_*`, `collect`, `describe`, `remember` and `save` belong to your caller. Each review must stop on a blocker.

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
        remember(recorded)
        events.append(recorded["event"])

    tasks = [dict(id="task1", reader="r1", claim="C1", events=events, status="reported")]
    end = s.close(tasks, export=NEW_EXPORT)
    review_handoff(end["handoff"])
    final = s.confirm(end)
    save(s.carry, s.export_sha256, final)
```

- **Open.** Start with `prior=None` and e.g. `intervals=[(1,15),(16,30)]` if approved. Review `compatibility`, `checkpoint_adapter`, `context`, all `deltas`, `queue`, `material_status` and `pending_search_exports`. Use `since=N` for another reviewed starting revision. A held source, a possible repeat or an unresolved assignment needs review. The caller checks digests and page order. Read the actual pages and relevant originals.
- **Collect separately.** Supply `gwar` only with permission. Check the previous count, surname, edition and entity before confirming an extension. Preserve the prior file. Only the returned copy may be extended. The reviewed 1.91.0 collector uses `search --surname NAME --kind reports --max-records END --out FILE`. END is cumulative. Hospitals use `hospitals` and `chelovek_gospital`. Pass the actual exit code. The client checks 0 for complete results or 3 for a limit, the reader, current revision, query, fingerprint, prefix and coverage. A hold stops processing.
- **Interpret.** Read `batch["data"]["hits"]` from index `first-1` through the returned end. Match rows by `(_index, _type, _id)`. A hit of type `report` can belong to `chelovek_donesenie`. Distinguish namesakes. The index alone establishes neither kinship nor a missing original.
- **Describe.** Return a dict with a unique `id`, ISO 8601 `timestamp` with offset, `goal`, `summary`, `next`, a nonempty `gaps` list and `subjects_confirmed=True` after verifying the search target. For a missing original add `questions=[dict(locator=shelf_mark, range=frame, question=text)]`. Send difficult scans to a human. Review the proposed `request.card.searches`, `frames` if present, event, receipt and expected revision. A confirmed index event has partial coverage. Keep the receipt and returned revision privately.
- **Other sources.** Omit `gwar`, use the same page review, then pass `request=` with the [full event](AGENT-SETUP.md) instead of `entry=`. Match branch, reader, shift and plan. Registered evidence needs permission and `registered=True` on both `Shift` and `prepare`.

## Close or continue

Give each task an ID, reader, claim, status and event IDs. For `partial`, `quota`, `interrupted` or `blocked` include a reason. Check task bindings, unassigned events, gaps and pending exports. Omit `export` or select a new external directory outside cases and reader folders. Confirmation verifies the exit and any exported search log against its projection. Code 0 means `closed`. Code 2 with `reconcile_export` leaves CSV exchange pending. Keep the live CSV unchanged. Save the original downloads separately.

For the next authorized shift supply a new shift ID, the same reader and folder, and the saved `s.carry` as `previous`. Check `opened["previous"]["events"]` and any pending exchange. Before preparing or writing, `s.saved_index(surname, locator, edition)` checks that exact saved result, even a complete one. It returns `data` and `file` for local use. A task answered from prior work takes `status="reused", events=[], reason=why, reuse=[ref]`, using that reader’s matching `reuse_sha256` from the previous events.

Catch `Stopped` outside the context. Inspect `exc.reply` privately. Preserve the last successful revision, receipts, backups and any file effects. `outcome_unknown` requires reconciliation. Never retry a confirmation. Earlier writes may survive. Follow [recovery procedures](AGENT-SETUP.md) and end in STOP.

## Raw protocol

For other languages use `toolkit.py --workspace CASE shift --jsonl`. Send one UTF-8 object per line up to 4 MiB. The operation name goes in `op`. Use `open`, `prepare`, `record` and `close`. For raw `record`, pass `packet_sha256`, `seen` and `entry` or `request`. Only `confirm` with the exact `plan_sha256` can apply an extension, record or close preview. Read every `more` page while `delta.incomplete`. On resume send the saved revision as `since`, plus `receipt` and `resume`. To inspect a saved index send `inspect_index` with `identity` and `edition`, or with `packet_sha256` and `file=[basename,sha256]` for a prepared result. Require `index_checked` and match the private file.

Require schema 1, consecutive steps, expected states, code 0 except the final pending exchange, and a constant revision except after a verified `recorded`. Require `network_authorized`, `coverage_complete` and `kinship_verified` to be false. Stop on any inconsistency. Close stdin and verify the exit. Use the [caller](tools/shift_client.py) as the exact validation reference.
